# 新 725 底层架构说明（PM 底座接入层 + `pm-math-core` 数学引擎算核）

> 定位：在严格不碰 ProofMesh L0/L1 固定面、不改既有 4 个 Rust crate 的前提下，把新 725 的**最底层两层基础**一次铺稳，让后续战线 I（绕过奇偶墙）与战线 II（探索破墙）所有高级数学模块都能干净地向上叠加。

## 1. 整体分层（自底向上）

```text
[上层数学模块 · 按需叠加，绝不反向污染底层]
  ├── 战线 I · Harman–Buchstab 演化权 / 次弧能量与扩张图 / 强定理降维 (Track-B/R)
  └── 战线 II · 真实解析 CEGIS / 双重表示真实求值 / 算术张量刚性沙盒 (Track-B/F)
                         ▲ 统一调用 JSON / Rust lib API
┌────────────────────────┴──────────────────────────────────────────────┐
│ 底层 B · pm-math-core（rust/crates/pm-math-core，零新增外部依赖）       │
│  • arithmetic.rs : 6B/整数分段筛 (spf/μ/λ/Ω/ω/Λ/d/φ) + 精确 Vaughan 四项│
│  • adversary.rs  : 门 1 正交对抗族 (Λ/θ/Λ̃₋/Λ̃₊/χ_qλ/小素因子盲对照)     │
│  • correlate.rs  : 纯 Rust Radix-2 FFT + O(N log N) 反射卷积 + Type II  │
│                    双线性反射 + S_f/G₂ 主弧次弧能量谱 (Parseval 守恒)   │
│  • exact.rs      : checked i128 Rational + 精确零空间 + Farkas 校验器   │
│  • main.rs       : 确定性 JSON CLI (带 content_sha256)                 │
└────────────────────────▲──────────────────────────────────────────────┘
                         │ 规范化 config_sha256 / result_sha256
┌────────────────────────┴──────────────────────────────────────────────┐
│ 底层 A · PM 底座接入层（contracts/ + kb/，零外部 Python 依赖）          │
│  • contracts/runner-v1/adapter.py : 双模式 (parity_725 / math_core)     │
│  • contracts/pm-bridge/client.py  : /api/v4/projects 薄 HTTP 客户端     │
│    (dry-run / 预写 outbox / 幂等重放不轮换 request_id / 禁自审)         │
│  • kb/                            : auto_data.d / reviewed.d /          │
│    lean_kits.d/<slot_id>/ + 只读 validate_kb.py                        │
└────────────────────────▲──────────────────────────────────────────────┘
                         │ HTTPS /api/v4/projects (bench.json 0.1.0 锁定)
              [ProofMesh 主控面 + 独立 Verifier + Lean4 正式证明图]
```

## 2. 底层每一块负责什么、不负责什么

| 模块 | 职责与核心数学不变量 | 严禁越界事项 |
| :--- | :--- | :--- |
| **`pm-math-core::arithmetic`** | 精确分段筛（最高 `10^8`）、光滑/粗糙判定、Dirichlet 卷积、精确 Vaughan 恒等式 `Λ = Λ₁ + Λ₂ - Λ₃ + Λ₄`（残差 `< 1e-11`） | 不做启发式打分，不接触网络/数据库 |
| **`pm-math-core::adversary`** | 统一归一化口径（`raw` / `mass_matched`），输出完整门 1 对抗族（防止 mod-`k` 伪影与小素因子欺骗） | 禁止在对比中混用不同归一化 |
| **`pm-math-core::correlate`** | `O(N log N)` 反射卷积、精确 `reflected_dot`、Type II 双线性反射、FFT 指数和 `S_f` 与短移位 `G₂` 主/次弧能量切分（Parseval 守恒） | 数值谱仅作有限证据（`evidence_level="numerical"`），永不伪装证明 |
| **`pm-math-core::exact`** | 零浮点 `i128` 有理数、Gauss–Jordan 精确零空间、Farkas 分离障碍证书验证 | 溢出必须显式返回 `CoreError::Overflow`，严禁静默截断 |
| **`contracts/runner-v1/adapter.py`** | 统一封装 `pm-parity-lab` 与 `pm-math-core`，输出确定性 `result.json`（`--dry-run` 永远 `not_run`） | 绝不把 `verdict="passed"` 升级为 `verified` |
| **`contracts/pm-bridge/client.py`** | `/api/v4/projects` 最小 HTTP 接入（预写 outbox、64 KiB 上限、LF `content_sha256`、`409` 不轮换键、禁自审） | 不持数据库凭据，不直写 PM 表 |

## 3. 向上叠加路线（后续无需再改底层）

1. **叠加层 1 · 战线 I（绕过奇偶墙）**：直接基于 `arithmetic::vaughan_decomposition` + `correlate::compute_minor_arc_energy` + `exact::Rational` 实现高维 Harman–Buchstab 权优化与短移位 Linnik 次弧能量分析。
2. **叠加层 2 · 战线 II（探索破墙）**：用 `correlate::bilinear_type2_reflected` + `adversary::ParityControlSuite` 取代过去 `cegis_v12.rs` 的 9-cell bookkeeping projection，接入真实解析评估与 `exact::verify_farkas_separator` 障碍证书闭环。
3. **叠加层 3 · 形式化回流**：候选经门 1–3 后，按 `kb/entries/lean_kits.d/<slot_id>/` 的 `#828` 式流程完成独立下游 Lean 消费验证、`#print axioms` 与常量依赖可达性检查，再经 `pm-bridge` 提交 PM 转交 `ProofMesh-Bench-Lean4`。
