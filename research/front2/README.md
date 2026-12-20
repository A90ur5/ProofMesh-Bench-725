# `research/front2/` — 战线 II 数学工具与 `#830` 快照复查治理（Phase 3）

本目录承接 `ProofMesh-Bench-725#9`（v4.2）**Phase 3** 战线 II 三个零外部依赖 Python 引擎，以及配套的只读 `#830` 上游快照漂移审计规范。所有模块均遵守：

- **零外部依赖、零网络、零隐式浮点漂移**（模块 C/D 全程使用 `fractions.Fraction` 精确有理数）；
- **统一 `runner-v1` 出口**（`front2_cegis`、`front2_dual_rep`、`front2_tensor_sandbox`），输出规范 `config_sha256`、`result_sha256` 与单调 `dependency_tier`；
- **工程验收与数学发现分两本账**：高质量阴性结果（如张量沙盒 `status: "negative_result"`）与函数域→整数缺失定理定位均视为有效结项，**绝不将有限投影或已知答案回归冒充为破除奇偶墙**。

---

## 1. 模块一览

### 1.1 模块 C：CEGIS 对偶障碍证书引擎（`cegis_barrier.py`）
- **定位**：在 `pm-parity-lab/src/cegis_v12.rs` 审计基础上升级为独立精确有理数引擎，支持两类对偶分离证书：
  - `equality`（超平面零化子）：精确 Gauss–Jordan RREF 零空间求解 $\langle y, a_i \rangle = 0$ 且 $\langle y, b \rangle = 1$（或输出精确原始线性表出见证 $x$）；
  - `cone`（Farkas 锥对偶）：精确有理数 Phase-I Bland 规则单纯形法求解 $\langle y, a_i \rangle \le 0$ 且 $\langle y, b \rangle = 1$（或输出精确非负原始见证 $x \ge 0, \sum x_i a_i = b$）。
- **独立确定性校验**：每次合成均经 `verify_barrier_certificate()` 独立核验。
- **防 Goodhart 与门 3 前置筛选**（`#9` §3.1 C / XiaoFeng7418 #4）：
  - 区分 `obstructed`、`rejected_goodhart_complexity`（超过 AST 深度/节点/自由参数预算、缺人类可读公式或折算得分过低）、`rejected_gate3_unreachable`（仅记账投影或处于 `R2`/`insufficient_evidence`）与 `admissible_candidate`。

```bash
python3 research/front2/cegis_barrier.py --preset selberg_9cell
python3 research/front2/cegis_barrier.py --preset farkas_cone
python3 contracts/runner-v1/adapter.py --job contracts/runner-v1/examples/front2-cegis-job.json --out /tmp/cegis-res.json
```

### 1.2 模块 D：双重表示与指数损耗追踪器（`dual_rep_tracker.py`）
- **定位**：承接 `pm-parity-lab/src/{dual_rep,ineq_tracker}.rs`，以精确有理数 `(theta, log_power)` 追踪多表示分解、每步 Cauchy–Schwarz / 大筛 / 双线性色散指数损耗与互补控制联合包络。
- **锚定冻结基准**：默认校验 `rust/crates/pm-parity-lab/tests/fixtures/lichtman_2612_01398v1.json` 字节 SHA-256（`ca64653c62a6608cda227a95f3fbba4181abd30e42c9ebcfcb3b02e31a53b2e3`），同时对照运行 `function_field` 与 `integers` 两域：
  - 函数域 $\mathbb{F}_q[T]$：`spectral_trace (4/5)` + `bilinear_matrix (9/10)` 互补联合达 `3/5`（已知答案回归）；
  - 整数域 $\mathbb{Z}$：精确定位 `poincare_sheaf_trace` 为首个受阻步骤，列出 3 条缺失定理（`positive_char_derivative_fiber`、`pellet_formula`、`frobenius_deligne_etale_cohomology`），诚实回落至 `9/10`（缺口 `3/10`）。

```bash
python3 research/front2/dual_rep_tracker.py --lichtman
python3 contracts/runner-v1/adapter.py --job contracts/runner-v1/examples/front2-dual-rep-job.json --out /tmp/dual-rep-res.json
```

### 1.3 模块 E：非 Beurling 整数算术张量刚性沙盒（`tensor_sandbox.py`）
- **定位**：在有限窗口上实现 `openai/math` `382-1`（`thm:robust-cut-rank` 稳定秩 + 有限域 $\mathbb{F}_q$ 代数秩）与 `382-2`（局部缩放算子 $T = \mathrm{diag}(1, p^m)$ 局部缺口），对比**反射张量**（$a + b = N$）与**加性-乘性张量**（$a \cdot b + h$）。
- **多正交对抗对照**：同时对照真 $\Lambda(n)$、粗糙偶 $\Omega$ 奇偶对抗权重 $\tilde{\Lambda}_-$（$z_1$）与正交粗糙度对抗族 `twisted_liouville_rough`（$z_2$），并做跨尺度外推保持率检查。
- **诚实阴性结项**：`lite` 与 `standard` 档位下如实记录 `status: "negative_result"`（`completed: true`），验证有限反射切面在当前机制下不构成奇偶墙突破。

```bash
python3 research/front2/tensor_sandbox.py --tier lite
python3 contracts/runner-v1/adapter.py --job contracts/runner-v1/examples/front2-tensor-sandbox-job.json --out /tmp/tensor-res.json
```

---

## 2. `#830` 上游快照漂移与墓碑失效只读治理（`kb/scripts/audit_snapshot_drift.py`）

严格遵循 `Issue #9` §4.2 安全威胁模型：

- **只读、零网络、零代码执行**：绝不修改任何 KB 文件、绝不自动 `git revert`、绝不触碰写权限 token；禁止符号链接与路径穿越。
- **检测项**：
  1. `upstream_commit_drift` / `upstream_blob_sha_drift` / `missing_upstream_path` / `unknown_upstream_source`：比对 `kb/snapshots/*.json` 与 `kb/entries/{auto_data.d,reviewed.d,lean_kits.d}` 钉死的 commit/blob SHA 与路径；
  2. `slot_mismatch`：核查 Lean 工具包目录名、meta `slot_id`/`mathlib_rev` 与上游快照槽位一致；
  3. `downstream_tombstone_invalidation`：沿 `depends_on` / `references` / `evidence_refs` / `statement_scope_audit_ref` 传递追踪被 `retracted` / `refuted` 墓碑或 `refutes` 反例否定的下游活跃条目。
- **幂等输出**：生成含稳定 `finding_id`（`#830` 去重键）、`affected_canonical_ids` 与 `needs-review` 建议标签/Issue 标题的确定性 JSON / Markdown 报告。

```bash
python3 kb/scripts/audit_snapshot_drift.py --fail-on-drift
python3 kb/scripts/audit_snapshot_drift.py --format markdown
```
