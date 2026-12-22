# #26 v2.1 · M1 两级混合签名图谱与人机闭环说明

本文件记录 `feat/725-26-m1-signature-atlas` 交付的 **M1 核心工程能力**、CLI 用法、跨槽与反退化边界，以及在本机真实 Lean 4 语料上的实测数据（外部语料与索引产物均不提交进 git）。

## 1. 新增组件

- **纯 Rust 作用域感知签名图谱 crate：`rust/crates/pm-atlas`**（仅依赖工作区既有的 `serde` / `serde_json` / `sha2` 与标准库 `std::thread::scope`，零新第三方 crate）：
  - `src/lexer.rs`：单遍 Lean 4 词法清理器，支持 CRLF 归一化、行注释、嵌套块注释、字符串/字符字面量、法式引号 `«...»` 与异常诊断（绝不 panic）。
  - `src/scope.rs`：轻量作用域栈，维护 `namespace` / `section` / `end`、`variable` 多行绑定器、`open` / `open scoped`、`universe`、以及区分 `omit ... in` / `include ... in`（仅作用于紧随单个声明）与区块级 `omit` / `include`；组装图谱三元组 `[精确类型签名 | 全展开隐式与传递假设 | 底层原语类型层]`。
  - `src/index.rs`：`std::thread::scope` 并发扫描、Windows 长路径前缀 `\\?\`、拒绝符号链接、增量缓存（`byte_len` + `mtime_secs` + `content_sha256`）与严格确定性排序（`entries_sha256`）。
  - `src/eval.rs`：隐含假设识别准确率评测器（Precision / Recall / F1 / 精确匹配率 / 原语层准确率，逐条输出 FN/FP）。
- **Tier-2 `.olean` 权威签名三元组抽签脚本：`kb/scripts/extract_signature_triple.lean`**（保留 M0 的 `extract_transitive_deps.lean` 原样不动）：
  - 在可信、已构建的 Lean 工具链槽位运行，通过 `Meta.MetaM` / `PrettyPrinter.ppExpr` 导出完整展开类型 `type_pretty`、仅类型表达式常量 `type_constants`、传递闭包 `dependencies` 与全部 `.axiomInfo` 公理。
  - 已在本机 `lean4-v4.36.0` 下验证可正常编译启动。
- **零依赖 Python 科研放大器闭环模块：`research/amplifier/`**：
  - `ir.py`：`Proposal IR` 与分离不可变 `claim`（含 `claim_sha256`）/ `verifier_receipt` 的 `GoldbachRoute IR`；四态 `arbiter_state`（允许“不确定”，`STRUCTURAL_LIMIT_EVIDENCED` 强校验非空实证依据）；`V4` 反退化检测拦截 `F => G` 空心桥接；`L0`–`L4` 分级放行与 3%（2%–5% 区间）随机抽查/申诉护栏。
  - `zero_form.py`：零表单人类入口，将 3–5 句自然语言/LaTeX 转译为 `Proposal IR` 并最多追问 3 个数学澄清问题（对 `T3` Frey 曲线显式校核参数化 `y^2 = x(x-a)(x+(N-a))`）。
  - `tier2_audit.py`：受控环境清理密钥后调用 `extract_signature_triple.lean`，并实现 **`V5` 跨槽原语边界核验**（仅稳定原语层 `Nat`/`Int`/`Rat`/`Real`/`Nat.Prime` 允许跨槽桥接，含 `vonMangoldt` / `DirichletCharacter` / `LSeries` / `WeierstrassCurve` 等非原语定义一律打标 `cross_slot_unaligned` 并阻断自动装配）。
  - `decision_brief.py`：单屏一页纸决策卡渲染（JSON + Markdown，含最多 5 条图谱三元组与 2–3 个一键决策动作）。
  - `cli.py`：统一 CLI（`intake`、`brief`、`check-cross-slot`、`eval-assumptions`），按 `--pm-atlas-bin` → `PM_ATLAS_BIN` → Cargo release/debug → `PATH` 自动探测，零个人硬编码路径。

## 2. 常用命令

```sh
# 建图（支持多槽位与增量缓存）
pm-atlas index \
  --root openai_math_v4.34.1=/path/to/openai-math \
  --root goldbach_proofs_v4.36.0=/path/to/goldbach-proofs \
  --threads 4 --cache atlas_cache.json --out atlas.json

# 查询三元组
pm-atlas query --atlas atlas.json --assumption ERH --limit 10
pm-atlas query --atlas atlas.json --unconditional-only --primitive-only

# 隐含假设识别准确率评测
pm-atlas eval-assumptions --atlas atlas.json --truth truth.json --out eval_report.json

# 零表单转译与决策卡渲染
python -m research.amplifier.cli intake --text "尝试用 Frey 曲线结合 BSD 与 ABC 路线..." --atlas atlas.json
python -m research.amplifier.cli brief --route route.json --markdown-out brief.md
python -m research.amplifier.cli check-cross-slot --a entry_a.json --b entry_b.json
```

## 3. 本机真实 Lean 4 语料实测（仅作性能基线校准）

使用 `pm-atlas` release 二进制在本机 Windows 环境扫描两个真实本地仓（`toolkit-r6-base` 868 文件 + `goldbach-work` 3,769 文件）：

| 指标 | 冷缓存 (`threads=4`) | 热缓存 (`threads=1`) |
| :--- | ---: | ---: |
| 扫描文件数 / 字节数 | 4,637 / 98,258,508 B | 4,637 / 98,258,508 B |
| 解析声明总数 | 100,592 | 100,592 |
| 显式或证明体条件声明 | 266（`100,592 - 100,326`） | 266 |
| 无条件声明 | 100,326 | 100,326 |
| 原语层 (`primitive_only`) / 非原语 (`non_primitive`) | 64,108 / 36,484 | 64,108 / 36,484 |
| 含 `sorry` 文件 / 诊断警告文件 | 1 / 401 | 1 / 401 |
| 不可读 / 超大跳过 | 0 / 0 | 0 / 0 |
| 缓存命中 / 未命中 | 0 / 4,637 | 4,637 / 0 |
| 耗时 | **20,108 ms（20.1 s）** | **2,855 ms（2.9 s）** |
| `entries_sha256` 前缀 | `4c74ae0a38c7` | `4c74ae0a38c7`（完全一致） |

### 诚实边界与后续 M2 校准项
1. **性能目标校准**：按本机 4 线程冷扫 `4,637` 文件（98.3 MB）耗时 `20.1 s` 估算，未开缓存直接冷扫 `70,000+` 文件（~1.5 GB）预计需数分钟而非 `10–40 s`；后续需实测更高并发度、Defender 排除项与增量缓存策略。
2. **诊断警告收口**：401 个文件触发轻量作用域/词法警告（均未崩溃或丢文件），主要来自 `noncomputable section` / `mutual ... end` / 局部结构等语法变体，将在 M2 对齐 `eval-assumptions` 真实 Tier-2 `.olean` 抽签样本时继续精细化。
3. **跨槽桥接硬约束**：`pm-atlas` 的静态原语分类是快筛；跨槽装配放行前仍须在可信槽位用 `extract_signature_triple.lean` 做 Tier-2 `.olean` 权威抽签与双槽烟测。
