# AGENTS.md — 725 研究台 AI 与社区提交规范（v4.2）

> 1 页纸速查规范。所有改动基于 `dev` 分支，严禁修改跨仓固定文件（`bench.json`、`examples/request.json`、`rust/crates/pm-parity-lab/tests/fixtures/reflection_small.v02.json`），除非走显式跨仓契约 PR。

## 1. 本地自检（`lite` 档位）

```sh
# 1) runner-v1 离线干跑校验（零凭据、无网络）
python3 contracts/runner-v1/adapter.py \
  --job contracts/runner-v1/examples/parity725-job.json \
  --out /tmp/parity725-result.json --dry-run

# 2) KB 只读校验（含 hash8、权限隔离、dependency_tier 单调性、append-only）
python3 kb/scripts/validate_kb.py --git-base dev

# 3) Python 契约与校验器单测
python3 -m unittest discover -s tests -p "test_*.py" -v
```

- 算力档位：`lite`（`N <= 10^6`，默认）/ `standard`（`N <= 10^7`）/ `heavy`（`N <= 10^8`）。
- 耗时口径：暖缓存 Rust 单测 `<2 分钟` 与首次单 Lean 模块冷编译 `~300 秒` 量级分开计账。

## 2. KB 分片提交规则（严格 append-only）

| 目录 | 允许 `kind` | 允许 `status` | 合入要求 |
| :--- | :--- | :--- | :--- |
| `kb/entries/auto_data.d/` | `attempt`, `upstream_index_note` | `draft`, `machine_checked` | 未提权只读校验（禁止 `expert_reviewed`） |
| `kb/entries/reviewed.d/` | `gap`, `barrier`, `operator`, `counterexample`, `statement_scope_audit` | `draft`, `machine_checked`, `expert_reviewed`, `disputed`, `refuted`, `retracted` | **一律人工审查后合入** |
| `kb/entries/lean_kits.d/<slot_id>/` | 上游固定 Lean 工具包（`slot_id = <lean_ver>_mathlib-<rev8>`） | 初始 `machine_verified_statement_pending` | `#print axioms` + **常量依赖可达性检查** + 下游 import 消费回执 + 人工审 |

- **文件名**：`YYYY-MM-DD-<hash8>-<slug>.json`，其中 `<hash8>` 为该文件 **原始 LF UTF-8 字节 SHA-256 的前 8 位**（禁止 CRLF）。
- **禁止硬删与 `git revert`**：撤回/证伪必须新增带 `supersedes: "<old_canonical_id>"` 的新分片，标 `status: "retracted"` 或 `"refuted"`。
- **禁止 PR 自带判分脚本**：校验仅使用仓内冻结 `kb/scripts/validate_kb.py` 与 `contracts/runner-v1/adapter.py`。
- **防作弊与单调依赖**：
  - `gap` 卡应填写 `gap_bounds`（`normalization`, `n0`, `delta_min`, `max_attempts`, `baseline_script_sha256`）；
  - `author_self_check` 与 `independent_review` 必须分离填写；
  - `dependency_tier` 单调传递（`unconditional < conditional_strong_theorem < conjectural`），严禁引用强定理却手填降级。

## 3. Agent 行为硬纪律

1. **过自检即提交，禁止 `sleep` 干等收尾窗口**。
2. **如实计量**：在 `runner-v1` 输出中记录 `duration_ms`，如模型平台提供消耗则填真实 `tokens_used` 与 `model_id`（估算值必须与实际消耗分列，绝不伪造 `0` 为实测）。
3. **阴性结果与反例是一等交付**：数值探针永不自动转化为已证定理；`verdict = "passed"` 仅表示执行完成，不代表 `verification_status = "verified"`。
4. **复核防拥堵**：单复核人待审上限建议 `<= 2` 份，作者本人不得自审自合。
