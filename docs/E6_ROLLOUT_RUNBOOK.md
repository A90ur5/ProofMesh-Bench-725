# E6 三步接入与回滚手册（`dry-run → sandbox → real`）

## 1. 三步切换清单

| 阶段 | 命令 / 前提 | 验收标准 |
| :--- | :--- | :--- |
| **Step 1 · `dry-run`** | `python3 contracts/pm-bridge/e6_handoff.py --stage dry-run --report <parity-report.json>` | 零网络请求；校验严格 11 键 `EXCERPT_KEYS`、LF UTF-8 `content_sha256`、`config_sha256` |
| **Step 2 · `sandbox`** | 本地或临时 PostgreSQL 16 + Mock/Sandbox PM Host，`--stage sandbox --base-url http://127.0.0.1:<port> --outbox-dir <dir>` | 完成 `claim → pre-write outbox → submit → 断网幂等重放 → 异人 review` 全流程，无 `409` 键轮换 |
| **Step 3 · `real`** | 必须显式传 `--confirm-real` + 环境变量 `PM_BASE_URL` + `PM_BRIDGE_TOKEN`（禁止传 `DATABASE_URL`） | 仅投递经门 1–3 与人工确认的候选；`verification_status` 保持 `unverified` |

## 2. 失败与撤回回滚规程

1. **网络超时 / 响应丢失**：严格保留本地 `outbox_dir` 记录，使用**原 `request_id`** 幂等重放；绝不换键重提。
2. **遇 `409 request_id_conflict`**：立即停机，人工 `GET` 回读 PM 侧当前版本与交付状态，排查是否发生并发修改或字段篡改。
3. **已接受交付事后被证伪/撤回**：严禁删除 PM 历史交付或直接 `git revert`；在 `kb/entries/reviewed.d/` 追加 `refutes` / `supersedes` 墓碑分片，并在下游 PM / Lean4 工单挂 `needs-review` 标签或开 Issue。
4. **紧急止损**：在 PM 项目中暂停 `parity-725` 绑定（`enabled=false`），已落盘的 `outbox` 与 `0.1.0` 历史回执保留可审计。
