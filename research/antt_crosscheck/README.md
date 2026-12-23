# Issue #55：可选 Rattle / AnTT 跨系统复核实验

本目录是 **P1、默认关闭** 的独立实验适配层。现有 Rust、Python、runner-v1、KB 与主证明流程均不导入它；它不新增构建依赖，不自动升级 KB，不覆盖原 Lean 回执，也不提供 V4 实质降难证据。

只使用固定 Rattle 提交 `3237c1496bb7566637d2bacf51c67d8c984d4e56`、可信公开输入和本目录列出的公开声明。不得接入生产凭据或不受信任投稿，不得读取 E1/E2 封存题，不得提交 Lean/Mathlib/AnTT 整库缓存。

## 文件

- `public_20.json`：先冻结的 20 条公开声明，五类各四条；记录完整类型、来源提交、相对 POSIX 路径、源文件摘要、定义依赖和公理。
- `controls.json`、`controls/`：等价改名、删除必要前提、量词变化、同名定义替换四个对照。
- `adapter.py`：只校验和汇总外部真实回执；**不执行** Lean、翻译器或 AnTT。
- `replay_source.py`：只执行显式指定的 Lean，复放源端 `#check` 与 `#print axioms`；目标端始终记 `missing/not_run`。
- `receipts.jsonl`、`summary.json`：包含真实 AnTT 结果的逐样本回执及确定性汇总。
- `source_only_receipts.jsonl`、`source_only_summary.json`：仅源端 Lean 的固定对照，供干净复放逐字节比较。
- `control_results.json`、`evidence/`：原始日志、目标语句、哈希清单和资源计量；双内核通过本身不是语义等价证明。
- `licenses/`：固定上游及实际 Lean/Mathlib 输入的 LICENSE、COPYRIGHT、NOTICE 原文，逐字节复制并附独立 SHA-256 清单。

## 1. 校验冻结清单

从仓库根目录运行：

```sh
python3 -m research.antt_crosscheck validate \
  --manifest research/antt_crosscheck/public_20.json
```

canonical manifest SHA-256 是 canonical UTF-8 JSON（排序键、紧凑分隔符）的 SHA-256，覆盖清单所有字段。回执必须同时绑定该摘要与样本源文件摘要；修改任一项后，旧回执会被拒绝。

## 2. 在干净目录复放源端 Lean

准备与清单一致的 Lean 4.36.0 和 Mathlib `fc4f59e577feb1a4956671bc04ac18aaaf8cd842`，并用 `LEAN_PATH` 或重复的 `--lean-path` 提供已构建依赖的 `lib/lean` 路径。`--lean` 必须显式给出；`--out-dir` 必须不存在或为空。

```sh
python3 -m research.antt_crosscheck.replay_source \
  --manifest research/antt_crosscheck/public_20.json \
  --source-root "$PWD" \
  --lean /path/to/lean-4.36.0/bin/lean \
  --out-dir /tmp/proofmesh-725-issue55-source-replay \
  --timeout-secs 600
```

复跑器先验证全部源文件 SHA-256，再把临时副本写入新输出目录并追加检查指令，不改原源文件。输出包括每组原始 stdout/stderr、逐声明类型与公理、20 条 JSONL、稳定 `summary.json` 和单独的 `timing.json`。源端失败、缺工具、超时或解析失败均保留在 20 条分母内，不会变成通过。

纯源端复跑应与冻结的源端汇总逐字节一致；它不是包含真实 AnTT 的 `summary.json`：

```sh
cmp research/antt_crosscheck/source_only_summary.json \
  /tmp/proofmesh-725-issue55-source-replay/summary.json
```

## 3. 汇总真实跨系统回执

`replay_source.py` 只产生源端回执。`bridge_slot` 的真实翻译结果与 `verifier_slot` 的真实 AnTT 结果必须由外部可信命令产生，再由调用方用 `build_receipt` 合并为每个样本的一条完整回执。不要根据“Lean 与 AnTT 都通过”自动填写语义一致。

```sh
python3 -m research.antt_crosscheck summarize \
  --manifest research/antt_crosscheck/public_20.json \
  --receipts research/antt_crosscheck/receipts.jsonl \
  --out /tmp/proofmesh-725-issue55-summary.json
```

四个阶段的语义如下：

| 字段 | 可接受状态 | 不能推导出的结论 |
| --- | --- | --- |
| `source_lean` | `passed/failed/missing/timeout` | 源端通过不代表可翻译 |
| `translation` | `translated/unsupported/failed/missing/timeout` | 可翻译不代表目标端通过 |
| `antt` | `passed/failed/missing/timeout/unsupported` | 目标端通过不代表语义等价 |
| `semantic` | `consistent/difference/unknown` | 非 `unknown` 必须有 `formal_proof` 或 `manual_review`；`none` 只能配 `unknown` |

缺回执、未支持、失败、超时与缺工具分别保留。汇总不含耗时、内存、命令和日志摘要等非确定字段；这些留在回执或 `timing.json` 中。

## 4. 复放四个对照

```sh
LEAN=/path/to/lean-4.36.0/bin/lean
for name in Rename Quantifier DefinitionReplacement; do
  "$LEAN" "research/antt_crosscheck/controls/${name}.lean"
done
# 此负例必须非零退出；若成功则对照失效。
if "$LEAN" research/antt_crosscheck/controls/MissingPremise.lean; then
  echo 'ERROR: missing-premise control was accepted' >&2
  exit 1
fi
```

`Rename.lean` 用 `Iff.rfl` 固定改名前后的类型一致。`DefinitionReplacement.lean` 中两个 `headline` 都能编译，但 `definitions_differ` 用 `Witness 4 1 3` 给出底层定义不等价的形式化反例。对照中的形式证明只证明所注明的源端命题，不是跨系统语义等价的自动证明。

## 5. 回归与关闭适配器

先重算所有入库文本证据的哈希（319 项）：

```sh
cd research/antt_crosscheck/evidence/upstream
sha256sum -c logs/SHA256SUMS.txt
sha256sum -c logs/SHA256SUMS_PM20.txt
sha256sum -c logs/SHA256SUMS_PM20_STATEMENTS.txt
cd ../../../..
cd research/antt_crosscheck/licenses
sha256sum -c SHA256SUMS
cd ../../..
```

再运行适配器、复跑器、证据完整性与主流程回归：

```sh
python3 -m unittest \
  tests.test_antt_crosscheck \
  tests.test_antt_replay_source \
  tests.test_antt_public_experiment -v
python3 -m unittest discover -s tests -p 'test_*.py' -v
cargo fmt --manifest-path rust/Cargo.toml --all -- --check
cargo test --locked --manifest-path rust/Cargo.toml --workspace
```

删除或不调用整个 `research/antt_crosscheck/` 可选目录即可关闭实验；现有模块不引用它。实际结论、目标端覆盖、成本与未验证项见本目录 `REPORT.md`。
