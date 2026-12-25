# #35 · 从 Lean 声明提取可核对的前提、结论与关系（语义旁路 + 独立适配层）

> 交付：`pm-atlas` 语义旁路（`--semantic-out`）、Tier-2 内核抽取脚本、独立适配层 `research/amplifier/semantic_adapter.py`、
> 固定语料清单、人工核对表、Tier-2 内核记录、版本化样例与可复跑报告。
> 本 PR 不改变 `pm-atlas` atlas schema 与 `entries_sha256`（仍为 `e3fed6fde722…`），语义结果写在独立旁路文件里。

## 1. 两层抽取与一个适配层

| 层 | 位置 | 产出 | 用途 |
| :--- | :--- | :--- | :--- |
| Tier-1 静态 | `rust/crates/pm-atlas/src/semantic.rs`（`pm-atlas index --semantic-out FILE`） | `pm-atlas/semantic-index/v1` | 声明名、源码定位、slot、kind、绑定变量（名称/绑定方式/类型/角色/角色依据）、前提、let 绑定、量词、结论、关系与原因、结构摘要、`legacy_signature_diverges`；文件级 `records_sha256` = 对 `records` 规范化 JSON（`serde_json::to_vec` 紧凑序列化）的 SHA-256，绑定语义载荷本身 |
| Tier-2 内核 | `kb/scripts/extract_semantic_record.lean`（`lean --run`） | `pm-atlas/semantic-kernel-record/v1` | 在已编译模块上沿类型 telescope 读绑定变量（`Meta.isProp` 判前提/参数）、let、结论与公理；用于与 Tier-1 逐条对照 |
| 适配层 | `research/amplifier/semantic_adapter.py` | `pm-amplifier/semantic-graph/v1`、`pm-amplifier/semantic-report/v1` | 把旁路接到 #34 基础图上，构建可搜索节点（前提=声明自身假设，结论=声明结论），并跑 E1 / 走通 / 对照 |

关系只有三类：`explicit_implication`（有前提且结论头非 `iff`）、`equivalence`（结论头 `iff`）、`unknown`（无前提的已证陈述或非命题/非语句）。证明引用（`referenced_decls`）单独保留为 `proof_reference` 边，**不是**蕴含关系，不进入任何节点的前提。

**载荷绑定（复审修复）**：适配层 `validate_semantic_binding` 不只校验位置字段与 atlas 摘要，还复算 `records_sha256` 与 `records` 实际内容比对——只改结论、删一个并列前提、替换关系或改绑定变量/量词/let 都会拒绝（fail-closed）。`report` 命令另从固定语料清单重新运行 pm-atlas 抽取，把重提取的 `records_sha256` 与旁路比对（`semantic_source_recheck`），即使载荷与摘要一起被改也会被固定源比对拦下。`walkthrough_declaration` 遇到同名声明跨槽时要求显式 `slot_id`（`--slot`），不再按顺序取第一个。

## 2. 固定语料与结果

固定语料清单：`research/amplifier/semantic/corpus.json`（`kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5`，4 个 Lean 文件，MIT）。复跑：

```sh
cargo build --locked --manifest-path rust/Cargo.toml --release -p pm-atlas
python -m research.amplifier.semantic_adapter report \
  --corpus research/amplifier/semantic/corpus.json \
  --pm-atlas-bin rust/target/release/pm-atlas.exe \
  --declaration Parity725.HeathBrownKit.heath_brown_k3_identity --slot v4.36.0_mathlib-fc4f59e5 \
  --kernel research/amplifier/semantic/kernel_records.json \
  --manual research/amplifier/semantic/manual_check.json \
  --out research/amplifier/semantic/report.json
python -m unittest discover -s tests -p "test_m35*.py" -v
```

已提交报告：`research/amplifier/semantic/report.json`（`report_sha256` 见文件内，自洽校验在测试里；`semantic_records_sha256` 与 `semantic_source_recheck` 记录固定源重提取比对结果）。

| 计数 | 值 |
| :--- | :--- |
| 声明总数 | 50 |
| 语句声明（theorem/lemma） | 40 |
| 非语句声明（def/structure） | 10 |
| 可解析 `parsed` | 40 |
| `partial` | 0 |
| `unparsed` | 10（全部 `kind_not_a_statement`） |
| 关系 `explicit_implication` | 19 |
| 关系 `equivalence` | 1（`sub_eq_zero_iff`） |
| 关系 `unknown` | 20（无前提已证陈述） |
| 进入搜索图节点 / 排除节点 | 40 / 10（`kind_def_not_a_statement` 9、`kind_structure_not_a_statement` 1） |
| `legacy_signature_diverges` | 2（`heath_brown_k3_identity`、`heath_brown_k4_identity`：旧 `exact_signature` 在 `: let t1` 截断，旁路给出完整结论） |

### 2.1 自动抽取 vs 内核对照 vs 人工核对

- **Tier-1 vs Tier-2 内核**（`kernel_records.json`，31 条可本地编译定理）：`match` 31、`false_accept` 0、`static_conservative` 0、`kernel_unavailable` 9（`PrimitiveBridgeSample.lean` 依赖 Mathlib，未编译）。形状比较做了 pretty-printer 归一（前缀 `Eq`/`And`/`Not`、实例算子 `Int.instLEInt.le`/`instHAdd.hAdd`、`∀ (a : V), …`、投影 `.fst/.snd`、cast、类型标注、有界全称）；不做交换律/结合律归一，宁可判不等。
- **自动抽取 vs 人工核对表**（`manual_check.json`，40 条语句）：`agree` 40、`disagree` 0。人工列是**作者自检**（读源码声明头判读），不是独立复核；`independent_review` 一律为空，待第二复核人填写。
- **E1（`E1_real_atlas`，同一评分函数/V4/V5/轨迹审计）**：23 个用例、23 个可评；`reconstruction_rate_top1 = 0.0`；`measurement_status = measured_offline_synthetic`，**不是** `measured_real_corpus`。原因如实写在 `downgrade_reason`：关系来自程序抽取，不是带独立复核的 `human_curated` 标注（#34 的 `relation_provenance` 规则），且本报告未重跑来源核验。自动抽取结果与人工标注结果在报告里分开列（`auto_extracted` / `human_annotated`）。

## 3. 真实多前提声明走通：`heath_brown_k3_identity`

`walkthrough_declaration` 对 `Parity725.HeathBrownKit.heath_brown_k3_identity`（slot `v4.36.0_mathlib-fc4f59e5`，行 222）走通：

1. **提取**：`explicit_implication`，两个前提 `h_lam_zeta : D.mul lam zeta = bigL`、`h_trunc : D.mul (D.mul (sub D D.one (D.mul mu_le zeta)) (…)) lam = D.zero`，三个 let 绑定 `t1/t2/t3`，结论 `lam = D.add (sub D (D.add (D.add t1 t1) t1) (D.add (D.add t2 t2) t2)) t3`；关系来源 `program_extracted_static`。
2. **遮蔽**：隐藏节点从搜索宇宙去掉，其余 39 个节点 α-去标识化，隐藏声明名进入禁词表，21 个叶事实可用。
3. **重建**：5 条候选路线均被 V4 以 `v4_hollow_bridge` 拦截，无完整重建命中（`full_reconstruction_hits = 0`）；轨迹审计通过。
4. **核对（对照候选，直接送 `check_full_reconstruction`）**：11 项全部符合预期——`full_match → full_reconstruction`；`reverse_inference`、`equivalence_rewrite → conclusion_mismatch`；`circular_premise`、`extra_premise → premise_mismatch`；`missing_first_premise`、`missing_second_premise → partial_premise_match`；`premise_source_removed → unsupported_premise_source`；`v4_trivial_bridge`、`v5_cross_slot_unaligned`、`trajectory_leak → invalid_derivation`。

对照候选是手工构造、直接送判据的，不是搜索结果；用于证明判据在真实多前提数据上分得开。V4/V5 检查保留。

**同名跨版本未对齐**：固定语料只有一个槽位，`same_name_cross_slot_probe` 为空；`walkthrough_declaration` 的 `v5_cross_slot_unaligned` 对照与 `tests/test_m35_semantic_adapter.py` 验证了判据会阻断跨槽未对齐候选，真实跨槽反例需多槽位语料（如 `openai_math_v4.34.1` / `goldbach_proofs_v4.36.0` 快照）——列为未完成项。

## 4. 给 #45 / #42 的版本化样例

`research/amplifier/semantic/sample_heath_brown_k3.json`（`pm-amplifier/semantic-declaration-sample/v1`）：声明名、源码定位、slot、atlas 绑定摘要、绑定变量、两个前提、let 绑定、量词、完整结论、关系及来源、Tier-2 内核复核字段，以及 `field_origins`（哪些字段由程序抽取、哪些仍需人工判读）与 `manual_judgment_needed`。

## 5. 已知局限与未完成

- 关系判定是句法规则（有前提且结论头非 `iff`），不证明前提确实被用于推出结论；需要人工复核。`unknown` 是保守结果，不猜方向。
- 静态抽取按行扫描，遇到无法解析的结构会记 `partial`/`unparsed` 及原因；固定语料上 40 条语句全部 `parsed`，10 条非语句声明明确标 `kind_not_a_statement`。
- 未做 Mathlib 语料（`PrimitiveBridgeSample.lean` 需 Mathlib，Tier-2 不可用；`openai/math`、`goldbach-proofs` 快照不在本机）。
- 独立复核记录为空；E1 仍不记 `measured_real_corpus`（按 #34 规则，需人工标注 + 独立复核 + 来源核验）。
- 真实同名跨槽反例未覆盖（单槽位语料）。
