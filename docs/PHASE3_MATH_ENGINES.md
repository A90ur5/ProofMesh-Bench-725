# Phase 3 战线 II 真实数学引擎与 `#830` 治理闭环说明

本阶段在 `pm-math-core` 上叠加了 3 个真实数学引擎（零新增外部 crate，彻底告别旧 9-cell 记账投影与硬编码玩具），并落地了 `#830` 只读巡检与派生索引生成器：

## 1. 三个战线 II 算核（`rust/crates/pm-math-core/src/`）

| 模块 | CLI 子命令 | 核心能力与严格不变量 |
| :--- | :--- | :--- |
| `cegis.rs` | `pm-math-core cegis-eval --n <N> --rough-z <Z> --u <U> --v <V>` | 精确 `i128` Farkas 分离向量校验 + 真实整数反射卷积评估（对 `Λ̃₋` 分离度与 `χ₅λ` 泄漏）+ 防 Goodhart AST 复杂度惩罚（欺骗项即使代数突破 `y` 也会被实数评估拒绝） |
| `dual_rep.rs` | `pm-math-core dual-rep-eval --n <N> --u <U> --v <V> --q-max <Q> --rough-z <Z>` | 同一反射和 `E(N) = Σ Λ(a) λ(N-a)` 的 4 套表示真实数值求值（Direct / Fourier 主+次弧 / Vaughan 小+Type I+Type II / 精确 Ramanujan 局域投影），校验 `|Fourier - Direct| < 1e-8` 与 `|Vaughan - Direct| < 1e-8`，追踪损耗比瓶颈 |
| `tensor_sandbox.rs` | `pm-math-core tensor-sandbox --n <N> --dim <D> --rough-z <Z>` | 纯 Rust 循环 Jacobi 特征值求解（零 BLAS/LAPACK），计算 Hankel 与双线性反射矩阵的 Frobenius 范数、谱范数、稳定秩、熵有效秩、交替 `±1` 割范数下界与 Frobenius 守恒误差（`< 1e-9`） |

所有 3 个模式均已接入 [`contracts/runner-v1/adapter.py`](../contracts/runner-v1/adapter.py) 的 `runner_kind = "math_core"`（黄金样例：[mathcore-phase3-job.json](../contracts/runner-v1/examples/mathcore-phase3-job.json)）。

## 2. `#830` 只读巡检与派生索引（`kb/scripts/audit_kb.py`）

- 工作流：`.github/workflows/kb-audit.yml`（`permissions: contents: read`，零写权限、零自动 `git revert`）。
- 功能：
  1. 反向依赖图 BFS 追踪 `retracted` / `refuted` 墓碑与 `refutes` 关系，输出 `needs_review_targets[]`；
  2. 防洪水检查（同作者单日 `auto_data.d/` 分片配额 + 重复 `runner_result_sha256`）；
  3. 导出按置信级排序的只读派生索引 `--emit-index`。
