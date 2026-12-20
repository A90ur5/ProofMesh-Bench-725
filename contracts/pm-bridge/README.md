# PM v4 HTTP 薄桥接（`contracts/pm-bridge/`）

本目录提供零外部依赖（Python 3.11+ 标准库）的 ProofMesh `/api/v4/projects` 薄 HTTP 客户端，严格对齐 [`ProofMesh/docs/PROJECT_WORKBENCHES.md`](https://github.com/ProofMesh-org/ProofMesh/blob/dev/docs/PROJECT_WORKBENCHES.md)：

- 支持 **`dry_run=True`**（默认安全模式，零网络请求，只生成规范化 payload 与 `content_sha256`）与真实 HTTP（`Bearer` 令牌，严禁携带任何数据库凭据）；
- 实现：`list_projects`, `get_project`, `list_work`, `get_work`, `claim_work`, `prepare_delivery`, `submit_delivery`, `list_deliveries`, `get_delivery`, `review_delivery`；
- **安全与幂等不变量**：
  1. `prepare_delivery` 强校验 `len(content_bytes) <= 65_536`、UTF-8 LF `content_sha256`、64 位小写 hex `config_sha256`，并在发网前**原子落盘本地 outbox**；
  2. `submit_delivery` 重试时严格复用原 `request_id` 与原正文，**绝不轮换请求号**；遇 `409 request_id_conflict` 停机并原样抛出冲突；
  3. `review_delivery` 客户端前置拒绝 `reviewer_id == author_id`（服务端同样强拒）；
  4. **永不自动设置 `verification_status="verified"` 或自动接受交付**。
