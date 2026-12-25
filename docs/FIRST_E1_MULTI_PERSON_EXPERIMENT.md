# 第一次数学可行性多人实验（10 题离线单轮 E1）启动与分工手册

> 依据：`#48` V2.2 总架构、`#36` 盲测封存规范（`docs/BLIND_SET.md`）、`#60` 冻结复算（`research/ranked_replay/README.md`）、`#61` 三组适配与 `#62` 总装清单（`docs/INT4_ASSEMBLY_CHECKLIST.md`）。  
> 范围说明：**本手册启动的是“离线单轮 E1 盲测”（验证隐藏关键引理后的自主替代与排名能力）**，**不需要线上 Host（`#38`）权限，也不涉及未授权付费调用（`#40`）**。  
> 命令校验：以下 `blind.py`、`research.ranked_replay`、`research.blind_three_arm.cli` 命令均已通过双子 Agent（Custodian + 隔离 Runner）端到端实测校验。

---

## 1. 当前工程就绪状态

截至本手册合入 `dev`：

- **核心工程 PR 已全部合入 `dev`**：
  - `#35` 语义提取与固定源复核（PR `#58`，已修复 `source_recheck=None` 绕过漏洞并补全回归）；
  - `#37` 两轮反馈回放与断点恢复（PR `#43`）；
  - `#55` 可选 Rattle/AnTT 跨系统对照（PR `#57`，默认关闭，不计入首测）；
  - INT-1 `#59`（PR `#76`）、INT-2 `#60`（PR `#63`）、INT-3 `#61`（PR `#75`）、INT-4 `#62`（PR `#77`、`#78`）。
- **外部 `goldbach-atg` 相关内容已清理完毕**（Issue `#31/#32/#39` 与 `dev` 下 29 个文件及文档引用已移除）。
- **开测前仅剩人工独立门禁（工程代码已无法替代）**：
  1. `#62` 独立复跑者（≠ 总装负责人）在干净环境复跑并回传 `report_sha256`；
  2. `#36` 题库保管人与独立第二复核人（≠ 出题人）复核并封存首测 **10 题**、发布无答案公开题包；
  3. 候选生成与对照组执行人（严格与题库保管人隔离）。

---

## 2. 四角色严格分离分工

| 角色 | 建议人选 | 核心职责 | 硬性禁止 |
|---|---|---|---|
| **① 题库保管人** | `@YufeiV`（`#36` 既有认领） | 维护仓外正式母版、优先从草稿筛选 10 道首测题、执行 `seal` / `publish` / `leak-check`、在候选冻结后独立 `score` / `verify` | 不得兼任第二复核人；不得向 GitHub/群聊泄漏题面答案、盐、可逆映射或完整 `score_report.json` |
| **② 独立第二复核人** | **待认领（≠ `@YufeiV`）** | 逐题复核首测 10 题的陈述、来源版本、许可、判据、真假与去泄漏状态，签署 `review.status = approved` | 不得兼任出题人或该题候选生成执行人 |
| **③ `#62` 独立复跑者** | **待认领（≠ 总装负责人）** | 在干净环境检出与总装完全相同的 `dev` SHA，自行编译三件套，运行 `research.assembly.cli run --role rerunner`，交回脱敏报告与 `report_sha256` | 不得复用总装负责人的输出目录、二进制或环境变量 |
| **④ 候选生成 / 基线执行人** | 1–3 名参与者（可按 A/B/C 或单组 725 + 固定简单基线分工） | 仅读取保管人发布的公开可见包，在预设预算和候选数 `k` 下生成有序候选列表并**先冻结摘要** | 严禁访问答案、同源证明、可逆索引、评分缓存或其他组输出 |

> **首测建议**：优先跑 **10 题离线单轮 E1（系统 vs 固定简单基线）**；同预算三组（A 单 Agent / B 普通多 Agent / C 725 多 Agent）若需真实付费模型调用，须另在 `#40` 获书面预算授权后再开。

---

## 3. 逐环节标准操作命令

以下均在仓根目录运行，且 **所有正式封存包、答案与输出目录必须放在 Git 工作树之外**。

### 环节 A：`#62` 独立复跑（角色 ③，与角色 ①/② 并行）

```sh
git fetch origin
git checkout <FINAL_DEV_SHA>
git status --porcelain   # 必须为空

# 在仓外目录自行编译 release 三件套（Windows 可加 +stable-x86_64-pc-windows-gnu）
export CARGO_TARGET_DIR=/path/outside/repo/pm-target-725
cargo build --release --manifest-path rust/Cargo.toml -p pm-atlas -p pm-math-core -p pm-parity-lab

export PM_ATLAS_BIN="$CARGO_TARGET_DIR/release/pm-atlas"
export PM_MATH_CORE_BIN="$CARGO_TARGET_DIR/release/pm-math-core"
export PM_PARITY_LAB_BIN="$CARGO_TARGET_DIR/release/pm-parity-lab"

python3 -m research.assembly.cli run --role rerunner --out-dir /path/outside/repo/int4-rerun
```

完成后将脱敏的 `assembly-report.json` 摘要（`head_sha`、`deterministic_sha256`、`report_sha256`、步骤统计、失败/跳过原因）回传至 `#62`，由维护者执行对齐与门禁判定：

```sh
python3 -m research.assembly.cli compare \
  --a /path/to/assembler/assembly-report.json \
  --b /path/to/rerunner/assembly-report.json \
  --out /path/outside/repo/int4-compare.json

python3 -m research.assembly.cli decide \
  --report /path/to/assembler/assembly-report.json \
  --rerun-report /path/to/rerunner/assembly-report.json \
  --gates /path/to/confirmed-gates.json \
  --out-dir /path/outside/repo/int4-decision
```

### 环节 B：首测 10 题校对、封存与发布（角色 ① + ②）

注意：`seal` 会在 `--out-dir` 下生成**两个文件**：私有 `sealed_bundle.json`（严禁公开）和可公开的 `commitment.json`；`publish` **不会自动复制 `commitment.json`**，需保管人手动复制到公开目录。

```sh
# 1) 校验母版（10 题校准/首测可先用 calibration，正式 30 题使用 formal-30）
python3 benchmarks/blind/tools/blind.py validate-master \
  --master /path/outside/git/master-10.json --profile calibration

# 2) 保管端封存（输出目录必须在 Git 工作树之外；生成 sealed_bundle.json 与 commitment.json）
python3 benchmarks/blind/tools/blind.py seal \
  --master /path/outside/git/master-10.json \
  --out-dir /path/outside/git/custodian-10

# 3) 生成公开可见包，并手动将 commitment.json 复制到公开目录供候选方核对
python3 benchmarks/blind/tools/blind.py publish \
  --bundle /path/outside/git/custodian-10/sealed_bundle.json \
  --commitment /path/outside/git/custodian-10/commitment.json \
  --out /path/outside/git/public-10/pack.json
cp /path/outside/git/custodian-10/commitment.json /path/outside/git/public-10/commitment.json

# 4) 泄漏检查（--bundle 必须传私有 sealed_bundle.json，--pack 传公开 pack.json）
python3 benchmarks/blind/tools/blind.py leak-check \
  --bundle /path/outside/git/custodian-10/sealed_bundle.json \
  --commitment /path/outside/git/custodian-10/commitment.json \
  --pack /path/outside/git/public-10/pack.json \
  --dir /path/outside/git/public-10 \
  --out /path/outside/git/custodian-10/leak_report.json
```

> **分发提示**：若候选方与仓库完全隔离，除 `pack.json` 与 `commitment.json` 外，请同时分发两份 schema 文件：`benchmarks/blind/schema/documents.schema.json`（外层包装 `ResponsesDoc`：`pm-blind/responses/v1`）和 `benchmarks/blind/schema/response.schema.json`（单题作答字段）。  
> **防泄漏提示**：`#60` 复跑发现合成图里简单基线 3/3 命中暴露了结构线索；复核首测 10 题时请重点检查匿名题面、声明名和拓扑是否直接泄漏目标。

### 环节 C：候选生成与先冻结（角色 ④）

1. 生成侧**只读** `/path/outside/git/public-10/` 与两份作答 schema。
2. 作答文件 `responses.json` 须符合 `documents.schema.json#/$defs/ResponsesDoc`（无 `empty` 状态值；显式弃答用 `refused`、`timeout` 或 `error`）。
3. **真实用量门禁**：`usage.tokens_used` 为 `null` 时评分端会直接判 `unmeasurable`（`missing_usage`），不会拿 `tokens_estimated` 凑数；如需统计有效命中率，请如实填报实测用量。
4. 在接触任何评分前运行 `freeze` 冻结作答，并向保管端公布 `frozen.json` 的文件 SHA-256 及内部 `responses_sha256`：

```sh
python3 benchmarks/blind/tools/blind.py freeze \
  --responses /path/outside/git/runner-10/responses.json \
  --pack /path/outside/git/public-10/pack.json \
  --out /path/outside/git/runner-10/frozen.json
```

### 环节 D：独立评分与复算（角色 ①）

```sh
# 1) 正式评分（注意：防篡改失败时仍会写出报告文件留痕，务必同时检查退出码 == 0 且 integrity_ok == true）
python3 benchmarks/blind/tools/blind.py score \
  --bundle /path/outside/git/custodian-10/sealed_bundle.json \
  --commitment /path/outside/git/custodian-10/commitment.json \
  --pack /path/outside/git/public-10/pack.json \
  --frozen /path/outside/git/runner-10/frozen.json \
  --responses /path/outside/git/runner-10/responses.json \
  --out /path/outside/git/custodian-10/score_report.json

# 2) 独立复算校验
python3 benchmarks/blind/tools/blind.py verify \
  --bundle /path/outside/git/custodian-10/sealed_bundle.json \
  --commitment /path/outside/git/custodian-10/commitment.json \
  --pack /path/outside/git/public-10/pack.json \
  --frozen /path/outside/git/runner-10/frozen.json \
  --responses /path/outside/git/runner-10/responses.json \
  --report /path/outside/git/custodian-10/score_report.json \
  --out /path/outside/git/custodian-10/verify_report.json
```

> **保密提醒**：完整 `score_report.json` 含诊断性 `content_verdict` 与 `missing_premises` 字段，**保管端严禁直接公开完整报告**，对外只应发布脱敏聚合 `summary`。

### 演练注意事项（来自双子 Agent 实测）

- **两套 SHA-256 口径**：CLI 输出的 `pack_sha256`、`report_sha256`、`frozen_sha256` 以及 `research.ranked_replay` 的规范 JSON 摘要均基于**去末尾换行的规范化 JSON**，不同于磁盘文件的原始字节 SHA-256；交接核对时请注明口径。
- **`unqualified` 题的分母说明**：`publish` 默认排除 `unqualified` 题，但 `score` 总分母 `items_total` 仍包含封存母版中的 `unqualified` 题（记为 `unmeasurable / no_response`），对外汇报时应与公开包题数分开说明。
- **泄漏报告显示**：`leak_report.json` 中 `files_scanned` 会固定包含 `"public_pack.json"`（表示对 `--pack` 参数内容的检查），与目录扫描条目并列，并非目录中多出了文件。
- **Windows PowerShell 查看 UTF-8**：PowerShell 5.1 下查看报告中文内容时请使用 `Get-Content -Encoding UTF8`。

---

## 4. 报告主表与结案判据

每次公开汇报只发布脱敏聚合表，**禁止在未满足门禁时宣布自主增益**：

- 固定分母主表须保留：总题数、可评题数、首选命中（Top-1）、固定 `Top-k` 命中、固定简单基线命中、错答/误收、空答/超时、拒答、不可测/证据不足、实测用量（无真实用量记 `not_measured`）。
- **零命中或证据不足可以正常结案**；但若连已知正确的公开校准输入都不能通过，先停下修接口。
- 泄漏题永久退出盲测池，不得再次作为新盲题使用。
- 正式 30 题（10 隐藏引理 / 10 迁移 / 10 负例，至少 5 个来源族，单族最多 6 题）单独用 `--profile formal-30` 验收；10 题首测不得宣称完整 30 题验收。

### 关联接口（供后续三组对照与演练）

- 合成盲测一键演练：`python3 benchmarks/blind/tools/blind.py demo --example-dir benchmarks/blind/examples/synthetic --out-dir /path/outside/git/blind-demo`；
- 三组离线适配演练：`python3 -m research.blind_three_arm.cli run --out-dir /path/outside/git/int3-demo`（仅合成样例）；
- 有序候选冻结四阶段演示：`python3 -B -m research.ranked_replay --help`（见 `research/ranked_replay/README.md`）。
