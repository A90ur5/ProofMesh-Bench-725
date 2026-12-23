# #36 · 30 题真实数学盲测集与独立评分流程

> 本文描述盲测集的**分类计划、保管与封存流程、泄漏检查、评分口径和复跑命令**。
> 正式题目、答案、盐与可反推答案的索引**不在本仓**；仓内只有 schema、工具、合成示例与本文。

## 1. 边界

- 工具与评分器在 `benchmarks/blind/`，只用 Python 标准库，不 import `research.amplifier` 或任何被测系统代码（测试里有 AST 检查）。
- 评分器只认冻结后的候选作答与封存答案；它不调用模型、不联网、不读搜索实现。
- 合成示例（`benchmarks/blind/examples/synthetic/`）标 `split: synthetic` / `profile: synthetic-demo`，只用于演示与校准，**不得混入正式盲测**。
- 正式题集（`split: formal` / `profile: formal-30`）的封存包由 `seal` 拒绝写入任何 Git 工作树。

## 2. 目录

| 路径 | 内容 | 谁能看 |
| --- | --- | --- |
| `benchmarks/blind/schema/` | 题目、候选可见题、作答、承诺、各阶段文档的 JSON Schema | 所有人 |
| `benchmarks/blind/blindlib/` | 规范化、校验、封存、发布、泄漏检查、冻结、评分、复算 | 所有人 |
| `benchmarks/blind/tools/blind.py` | CLI 入口 | 所有人 |
| `benchmarks/blind/examples/synthetic/` | 合成母版、候选作答、候选侧索引/缓存、`expected/` 全流程产物、`for_issue40/` | 所有人（合成、非保密） |
| 正式母版 `master.json` | 题目 + 答案 + 判据 + 核验 + 复核记录 | 出题人、第二复核人、保管人 |
| 封存包 `sealed_bundle.json` | 题目 + 答案 + 每题盐 + 顺序种子 | 保管人 |
| 公开承诺 `commitment.json` | 只含摘要（每题承诺、盐的摘要、集合承诺、顺序承诺、分布） | 所有人 |
| 候选可见包 `public_pack.json` | 题面、许可、来源版本（题序由封存的顺序种子决定） | 候选 |
| 冻结回执 `frozen.json` | 候选作答与可见包的摘要 | 评测方 |

## 3. 30 题分类计划（`formal-30`）

| 家族 | 题数 | 子类 | 说明 |
| --- | --- | --- | --- |
| `hidden_step` 隐藏真实引理或中间步 | 10 | `hidden_lemma`（隐藏引理）、`hidden_intermediate_step`（隐藏中间步） | 目标定理真实存在；被隐藏的声明不在可见上下文里，候选须给出它的全部前提与结论 |
| `transfer` 迁移题 | 10 | `condition_change`、`parameter_change`、`range_change` | 在真实声明上改变条件、参数或范围；须先确认变体本身可证 |
| `negative` 负例 | 10 | `missing_premise`、`equivalence_bypass`、`circular`、`cross_version`、`invalid_generalization` | 期望判为不可导并给出正确原因代码；五类各至少 1 题 |

每题在母版里记录：来源（`family_id`、`slot_id`、`repo`、`commit`、`path`、`decl`、`line`）、许可、来源版本、
判据（`criterion`）、核验方式（`verification`：Lean 内核 / 人工推导 / 反例检查）、出题人与第二复核记录（`review`）。
无法定性的题标 `status: unqualified`，单列且不计分（评分时记 `unmeasurable: item_unqualified`）。

`validate-master --profile formal-30` 强制：合格题恰好 10/10/10；五类负例都覆盖；每题 `status: reviewed`
且第二复核 `approved`、复核人 ≠ 作者、核验方式不是 `not_verified`；同一来源声明在同一子类下只用一次；
至少 5 个来源族、单一来源族最多 6 题。

## 4. 去重与隔离

- **去重**：`(repo, commit, path, decl, subtype)` 在合格题里唯一；同一声明跨子类复用只给警告。
- **隔离**：`check_split_isolation` 要求同一 `source.family_id` 不同时出现在校准集与正式集（公开 ATG 案例只做校准）。
- **来源族上限**：避免一套语料主导 30 题的结果。
- **题面统一**：所有题目共用同一段题面（`bridge-v1`），候选无法从措辞区分隐藏步、迁移题与负例。

## 5. 流程与命令

```sh
# 0) 保管端：校验母版（分布 / 去重 / 隔离 / 复核）
python3 benchmarks/blind/tools/blind.py validate-master --master master.json --profile formal-30

# 1) 保管端：封存（正式题集的输出目录必须在 Git 工作树之外；工具会拒绝仓内路径）
python3 benchmarks/blind/tools/blind.py seal --master master.json --out-dir /path/outside/git/custodian

# 2) 发布候选可见包（公开承诺 + 可见包）
python3 benchmarks/blind/tools/blind.py publish \
  --bundle /path/outside/git/custodian/sealed_bundle.json \
  --commitment /path/outside/git/custodian/commitment.json --out public/public_pack.json

# 3) 保管端：泄漏检查（可见包 + 候选可见目录，含检索索引与缓存）
python3 benchmarks/blind/tools/blind.py leak-check \
  --bundle /path/outside/git/custodian/sealed_bundle.json \
  --commitment /path/outside/git/custodian/commitment.json \
  --pack public/public_pack.json --dir public --out /path/outside/git/custodian/leak_report.json

# 4) 评测方：候选作答冻结后才可以评分
python3 benchmarks/blind/tools/blind.py freeze --responses candidate/responses.json \
  --pack public/public_pack.json --out frozen/frozen.json

# 5) 评分（独立评分器）
python3 benchmarks/blind/tools/blind.py score \
  --bundle /path/outside/git/custodian/sealed_bundle.json \
  --commitment /path/outside/git/custodian/commitment.json \
  --pack public/public_pack.json --frozen frozen/frozen.json \
  --responses candidate/responses.json --out /path/outside/git/custodian/score_report.json

# 6) 复算与承诺核对
python3 benchmarks/blind/tools/blind.py verify \
  --bundle /path/outside/git/custodian/sealed_bundle.json \
  --commitment /path/outside/git/custodian/commitment.json \
  --pack public/public_pack.json --frozen frozen/frozen.json \
  --responses candidate/responses.json --report /path/outside/git/custodian/score_report.json
```

退出码：`0` 通过；`1` 输入或流程错误；`3` 完整性失败（泄漏、篡改、复算不一致、profile 不合格）。
Windows 上把 `python3` 换成 `python`。

### 封存承诺

- 每题承诺 = `sha256(盐 ‖ "\n" ‖ 规范化题目)`，盐为 256 位随机数；集合承诺 = 全部单题承诺排序后的摘要；
  顺序承诺 = `sha256(顺序种子 ‖ 排序后的题号)`。公开承诺里只有盐的摘要，没有盐。
- 候选可见包的题序由顺序种子决定，候选不能按题号位置推断题型。
- 保管人凭封存包可逐题重算承诺；改答案、改盐、删题、加题都会被 `check-commitment` / `verify` 发现。

## 6. 泄漏检查项

`leak-check` 从封存包派生每题的禁止词，再扫描可见包与候选可见目录：

| 类别 | 检查内容 |
| --- | --- |
| `decl_name` / `decl_name_token` | 被隐藏声明的全名，以及未在该题可见文本中出现的名字词元 |
| `source_locator` | `路径:行号`、源文件路径与文件名 |
| `answer_text` | 答案结论（题面已给出的目标除外）、反例、判据说明的长句 |
| `proof_body` | 被隐藏证明正文的逐行文本 |
| `salt` / `order_seed` | 任何盐或顺序种子 |
| `sealed_key` | 可见题里出现答案、判据、复核、来源定位等只应存在于保管端的键 |
| `projection` / `pack_digest` / `item_set_or_order` | 可见包被改、题序或题集与封存包不一致 |

提示、证明正文、声明名、检索索引、缓存都在扫描范围内；发现项带文件名、行号、题号与类别。
名字词元有一张通用词停用表（常见数学词与本工具词表）；命中通用词之外的发现项须由保管人逐条判断。

## 6a. 公开包必须来自本份封存母版（复审修复）

- 公开包带 `include_unqualified`（发布策略，随包摘要承诺），可追溯“未定题是否发布”。
- `freeze`（给出 `--bundle/--commitment` 时）、`score`、`verify` 都按承诺与固定发布策略从封存包**重建**候选可见投影与题序，逐项核对实际包：题面、题集、题序、`commitment_sha256`、`item_count`、`pack_sha256` 任一不符即判 `pack_mismatch`（冻结拒绝；评分整包 `integrity_ok=false`、逐题 `tampered`；复算 `pack_projection_ok=false`、`ok=false`）。即使重算 `pack_sha256`，换目标或反转题序仍被拒绝。
- 评分与复算不再只比较公开包自身与冻结摘要。

## 7. 评分口径

逐题判定（互斥）：

| 判定 | 含义 |
| --- | --- |
| `correct` | 正例：结论一致且前提不多不少；负例：判为不可导且原因代码正确 |
| `missing_premise` | 正例结论一致但漏列前提（不计正确） |
| `false_accept` | 误收：负例被判为可导 |
| `wrong` | 其它错误：结论不符、多余前提、漏收、原因代码错 |
| `refused` | 候选明确拒答 |
| `tampered` | 冻结后作答被改、作答未冻结、可见包被换、封存答案与承诺不符 |
| `unmeasurable` | 不可测，附原因：`timeout`、`missing_usage`、`no_response`、`item_unqualified`、`error_status`、`malformed_response`、`duplicate_response`、`unknown_item` |

- 缺 usage 的作答仍记录 `content_verdict`（内容本应得什么），但不计入任何比率；实测 token 与估算 token 分列。
- 汇总只给分项比率（可测题正确率、正例漏前提率、负例误收率、拒答率、不可测率），**不汇总单一总分**。
- 陈述判等是记号级归一化（Unicode NFC、空白折叠、纯记号别名、剥最外层括号），**不做 α-改名、交换律或比较方向翻转**；
  等价写法由复核人写进 `accepted_answers`。这是已知局限：判据要求候选按上下文里的写法逐条列前提。

## 8. 独立保管安排

| 角色 | 职责 | 不做的事 |
| --- | --- | --- |
| 出题人 | 写母版（题目、答案、判据、核验方式） | 不复核自己的题 |
| 第二复核人 | 逐题核对来源、判据与答案；填 `review.second_review` | 不改题（退回给出题人） |
| 保管人 | 保管母版与封存包；发布可见包与公开承诺；跑泄漏检查 | 不把封存包、盐或母版放进 Git、issue 或评论 |
| 评测方 | 收集候选作答、冻结、评分、复算 | 不在冻结前评分；不向候选透露家族或子类 |

冻结顺序：发布可见包 → 候选作答 → `freeze` → `score` → `verify`。评分报告在复算通过后才对外发布。

## 9. 局限

- 公开语料（仓内 Lean 工具包、Mathlib、公开快照）可能已被模型见过；盲测集只能降低同题泄漏，不能排除记忆。
  迁移题与负例的作用是检验“变体是否真可证、假变体是否被误收”，这部分记忆帮不上忙。
- 记号级判等对写法敏感；正式题入库前，第二复核人须确认参考答案与题面上下文写法一致，或补 `accepted_answers`。
- 合成示例只证明流程与判据可区分，不代表任何真实增益；正式测量结果允许为零增益。

## 10. 复跑与自检

```sh
# 合成示例的离线全流程（封存 → 发布 → 泄漏检查 → 冻结 → 评分 → 复算 + 两类篡改探针）
python3 benchmarks/blind/tools/blind.py demo \
  --example-dir benchmarks/blind/examples/synthetic --out-dir /tmp/pm-blind-demo

# 单测（离线；与 CI 同一发现方式）
python3 -m unittest discover -s tests -p "test_*.py" -v
```

合成示例的预期产物在 `benchmarks/blind/examples/synthetic/expected/`（固定时间戳与顺序种子，可逐文件比对）。
给 #40 的“一条合成输入与评分输出示例”在 `benchmarks/blind/examples/synthetic/for_issue40/`。

## 11. 与其它单的关系

- #35（语义提取）：盲测题按声明名与来源整理；母版 `source` 字段与 #35 的声明名、源码定位、slot 口径一致，
  判据只依赖题面文本，不依赖 #35 的抽取结果。
- #40（同预算对照）：候选作答格式（`response.schema.json`）与评分报告即其输入/输出；正式测量等封存与预算授权。
- #34（计分与拦截原因）：本流程的评分器与 #34 的 E1 判据相互独立，不共享代码。
