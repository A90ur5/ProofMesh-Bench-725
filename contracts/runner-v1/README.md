# Lab Runner Contract v1 薄适配层（`parity_725`）

本目录提供零外部依赖（Python 3.11+ 标准库）的 `runner-v1` CLI 薄适配层，将 ProofMesh v4 `job.json` 桥接至 `pm-parity-lab run`（candidate JSON v02），并输出严格符合 [`ProofMesh/docs/LAB_RUNNER_CONTRACT.md`](https://github.com/ProofMesh-org/ProofMesh/blob/dev/docs/LAB_RUNNER_CONTRACT.md) 规范的 `result.json`。

## 用法

```sh
# 离线干跑（永远输出 verdict="not_run"、ok=false、trusted_execution=false）
python3 contracts/runner-v1/adapter.py \
  --job contracts/runner-v1/examples/parity725-job.json \
  --out /tmp/parity725-result.json --dry-run

# 调用 pm-parity-lab 实跑（支持 --lab-bin 或环境变量 PM_PARITY_LAB_BIN）
PM_PARITY_LAB_BIN=/path/to/pm-parity-lab \
python3 contracts/runner-v1/adapter.py \
  --job contracts/runner-v1/examples/parity725-job.json \
  --out /tmp/parity725-result.json \
  --artifacts-dir /tmp/parity725-artifacts

# 独立校验作业与结果摘要
python3 contracts/runner-v1/adapter.py --validate-job contracts/runner-v1/examples/parity725-job.json
python3 contracts/runner-v1/adapter.py --validate-result /tmp/parity725-result.json
```

## 安全与规范化不变量

1. **规范化哈希**：UTF-8 紧凑 JSON（`sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False`）。
   - `config_sha256`：`{"params": job.params, "runner_kind": job.runner_kind, "schema_version": job.schema_version}`（失败退化为原始输入字节 SHA-256）；
   - `result_sha256`：剔除顶层 `result_sha256` 与 `metrics.duration_ms`、并将 `artifacts` 按 `name` 升序排列后的摘要。
2. **禁止离线伪造通过**：`--dry-run` 永远输出 `verdict="not_run"`、`ok=false`、`trusted_execution=false`；即使真实执行返回 `verdict="passed"`，也**不代表** PM `verification_status="verified"` 或自动接受交付。
3. **路径与算力约束**：`params.candidate_path` 与 `artifacts[].name` 严禁 `..`、绝对路径、反斜杠与符号链接越界；`compute_tier="lite"` 强制 `max_n <= 1_000_000`。
4. **退出码**：`0`（`passed` / `not_run`）、`1`（`failed` / `proof_rejected`）、`2`（`infra_fault` / `invalid_input`）、`3`（`infra_fault` / `environment` 或 `resource_limit`）、`124`（`infra_fault` / `timeout`）。
5. **计量透传**：`metrics.duration_ms` 始终为非负整数；如作业 `params` 提供 `tokens_used` 或 `model_id`，将如实透传（估算值须在 `summary.tokens_estimated` 单独标注）。
