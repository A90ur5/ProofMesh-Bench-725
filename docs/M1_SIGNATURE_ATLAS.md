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

## 4. M3-1 附注：作用域告警收口、`referenced_decls` 与 Tier-2 实测（schema v2）

### 4.1 作用域解析修复（`scope.rs` / `lexer.rs`）

- 告警口径：Lean 4 允许文件末尾不关闭 `section` / `namespace`，因此这类情况不再计为告警，改为在 `stats.files_with_eof_open_scopes` 中单独统计。
- 当前计为告警（`ScopeDiagnostic::has_warning`）的只有：词法未闭合、找不到可关闭帧的 `end`、名称不匹配但可恢复的 `end`（`end_name_mismatch_count`）、未闭合的 `mutual`。诊断最多记录 8 个行号（`issue_lines`）。
- 修复：
  - `namespace A.B` 按名称分量压帧，`end A.B` 和 `end B` 后接 `end A` 两种写法都能正确匹配。
  - 新增 `public` / `meta` / `nonrec` 修饰符的剥离。
  - `open … in`、`set_option … in`、`include/omit … in` 只作用于紧随其后的一条命令，同行写法也支持。
  - 无体 `axiom` 不再吞掉下一行声明。
  - 新增 `inductive`、`instance`、`opaque`、`class inductive` 的索引；匿名 `instance` 不建条目。
  - 声明名中的 `.{u}` 会被截去。
  - 屏蔽注释和字符串时保持字节长度不变，避免多字节字符引起切片错位；新增原始字符串 `r#"…"#` 的处理。
  - 工作线程 panic 时显式报错，不再静默丢弃整块文件。
- 增量缓存 schema 升至 3，旧缓存整体作废。

### 4.2 `AtlasEntry.referenced_decls`

- 来源：只从已屏蔽注释和字符串的签名与证明体中提取标识符，结果去重并排序。
- 保留：限定名（`Nat.succ_ne_zero`）和 `«…»` 转义名。
- 近似排除：
  - Lean 关键字与常见 tactic 名；
  - 单字符名；
  - 签名绑定名、作用域 `variable` 名与 universe 名；
  - 证明体中的局部绑定，包括 `fun` / `∀` / `∃` / `intro` / `obtain` / `have` / `let` / `rcases` / `match` 分支 / `where` 字段等；
  - 点号后的投影（`.mp` 之类）、`?x`、命名实参 `(x := e)` 的形参名，以及声明自身的名字。
- 已知边界：
  - 这是纯词法近似，不做名称解析，不按 `open` / 命名空间展开为全名；
  - 记号、宏和后缀记号（如 `Gᵈᵐᵃ`）可能被误收；
  - 未识别的局部绑定写法可能漏排除。
- 兼容性：新字段带 `#[serde(default)]`，Python 消费方按字段名读取，不受影响。
- 确定性：集成测试 `tests/index_cli_determinism.rs` 断言 `--threads 1` 与 `--threads 4` 的 `entries_sha256` 和条目字节级一致；在下文的真实语料上两种线程数的 `entries_sha256` 也一致。

### 4.3 修复前后对比（本机只读 Mathlib v4.36.0 rev `fc4f59e5` + Batteries，`--threads 8` 冷缓存）

语料路径通过 `--root` 传入，不写入仓库。

| 指标 | 修复前（0.1.0） | 修复后（0.2.0） |
| :--- | ---: | ---: |
| 扫描文件数 | 8,898 | 8,898 |
| 含告警文件数 | 1,268 | **0** |
| 告警分布 | 文件末尾未关闭作用域 1,147；`end` 未匹配 223（多分量 `end A.B`） | 无；文件末尾仍开着的作用域 8,521 个文件，仅作信息统计（大多是 `public section`） |
| 声明数 | 235,689 | 249,648（新增 inductive 362、instance 12,179、opaque 5） |
| 有 `referenced_decls` 的声明数 | — | 244,385（共 1,327,308 个引用） |
| 耗时 `elapsed_ms` | 4,693 | 6,234 |
| `--threads 1` / `--threads 4` 墙钟 | — | 43.8 s / 17.0 s（`entries_sha256` 一致：`324d98cf7865…`） |

另一份更“野”的本机语料（研究台的 Lean 项目，6,668 文件，未编译，只读）：

- 含告警文件数由 91 降到 0（这 91 个均为文件末尾未关闭作用域）；
- 声明数由 350,174 增至 350,685；
- 耗时由 11,961 ms 增至 19,466 ms，增加的部分主要来自 `referenced_decls` 的提取。

### 4.4 Tier-1 与 Tier-2 隐含假设实测

- 方法：用 `kb/scripts/extract_signature_triple.lean`（Lean 4.36.0 `--run`）生成真值，规则是对 `type_constants` 与非标准公理，用同一标签表逐名称分量精确匹配。
- 样本：
  - 仓内 `kb` 的 3 个 Lean kit，在临时目录编译，抽取 31 条定理；
  - Mathlib 中按 seed=725 抽取 40 个模块，共 142 条定理。
- 结果：`pm-atlas eval-assumptions` 给出 FP=0、FN=0、`exact_match_rate`=1.0（`tokens_used_actual = 0`；按 `core_metrics.MEASUREMENT_STATUSES` 的合法枚举，Mathlib 子样本记为 `measured_real_corpus`，仓内 kb 子样本是本仓自建工具包，不能单独作为真实语料增益证据）。早先文稿写的 `offline_deterministic_measured` 不是合法枚举值，已更正（#26 M3 复审 P2-4）。
- 正类覆盖与空真：两个样本中具名假设的真值正类均为 0。kb 子样本的预测正类也为 0，因此其 FP=0/FN=0 是空真，既没有测到召回，也没有在“存在可误报的预测”意义上测到误报率；它只说明在这 31 条定理上未产生任何具名假设预测。Mathlib 子样本同样没有正类，recall 为空真；FP=0 只说明 142 条无正类定理上没有误报，样本量与正类覆盖都不足以支撑一般性的准确率结论。
- 抽取失败：私有定理（`_private.*` 混淆名）有 4 条无法由 Tier-2 解析。
- 原语层准确率：没有同口径的真值，本次未测。
- 作用域变量绑定（近似）：Tier-1 绑定的变量名中，Mathlib 样本有 396/519 出现在 Tier-2 类型里，kb 样本有 46/50。说明 Tier-1 会多绑定变量，因为 Lean 4 只纳入签名中提到的变量。这是后续需要校准的项。
