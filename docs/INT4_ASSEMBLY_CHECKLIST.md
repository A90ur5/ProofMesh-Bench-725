# INT-4（#62）：总装与独立复跑清单

关联 #62，Ref #48。基线 `dev@dfa9ed819b91b8567f8be91d4dff19b374e3507e`。
工具在 `research/assembly/`，测试在 `tests/test_int4_assembly.py`。相对 `dev` 只新增文件。

## 当前状态（2026-12-25）

这一节写于 2026-12-25，同一天里按重读的公开状态改过两次（UTC 10:27 前后、UTC 11:49 前后各一次；`dev` 和 issue #62 当天都还在动），UTC 13:15 前后又按模型复核意见补了几句（那时重读过：`dev` 的头仍是 `97631da`，issue #62 上最后一条评论仍是 11:33Z 那一条）；它下面各节里与它不一致的句子，以这一节为准。

- **四个模块都已合入 `dev`。** INT-1（#59）经 PR #76，合并提交 `3afc29f`；INT-2（#60）经 PR #63，合并提交 `8e16c9b`；INT-3（#61）经 PR #75，合并提交 `4b694d3`；本单 INT-4（#62）经 PR #77，合并提交 `84fbd75`。四个 PR 在 2026-12-25 先后合入，#77 是其中最后一个，所以四个模块从 `dev@84fbd75` 起同在 `dev` 上。`84fbd75` 之后 `dev` 又合入了本单的修复 PR #78（合并提交 `3219a9a`）、#43（`7c2886a`）、#57（`2c228f4`）、#58（`b955ed8`），另有四个直接提交（`b984a45`、`92fc235`、`2dafc3e`、`97631da`）；重读时 `dev` 的头是 `97631da`（它只改 `docs/FIRST_E1_MULTI_PERSON_EXPERIMENT.md`）。
- **总装负责人一侧的验收运行，本单没有执行。** 本单作者的账号 2026-12-25 在 `dev@97631da` 上以 `rerunner` 角色跑了一遍（下一条）；除此之外，合入之后本单做过的运行只有第 16 节记的调试运行和预演，都由同一个会话在同一台机器上完成，都不是验收运行。issue 的三条验收现在一条都不能勾。
- **issue #62 上现在有两份自报的运行，都针对 `dev@97631da`，都是工具 `0.7.0` 出的。** 下面是转述，写这一节的会话没有核对评论里的任何数字和摘要；两份报告都不在仓里，另一位贡献者的报告文件本单没有拿到，`compare` 和 `decide` 都没有对这一对跑过。
  - 另一位贡献者，角色 `assembler`，Windows（2026-12-25T10:50Z 的评论）：`deterministic_sha256 = 638c96cb0ee3915b6646f54d43ccd2a1052340d3a5ca23655eb099c3339aefcb`；26 步里 24 步 `passed`，第 4、11 两步没有通过。第 4 步是 `failed`（`unittest_summary_inconsistent`），而评论里 unittest 自己的结论是 `Ran 906 tests`、`OK (skipped=20)`，失败 0、报错 0；第 11 步合计 89 条（68 通过、20 跳过、1 不可用），清单在那个 SHA 上展开是 83 条。**这两处的原因在本工具，不在被测的代码**：工具按测试方法记跳过，unittest 按次数（第 16 节“`0.11.0`”）。**修好之后这两步在那台机器上预期仍然不是 `passed`**：那一遍里有 20 次跳过（评论里说都是本机没有符号链接、POSIX、权限位这几项条件），按现在的规则第 4 步应当从 `failed` 变成 `skipped`（`tests_skipped:20`），第 11 步仍是 `skipped`（那些用例没有跑）。这是按规则推的，没有在 Windows 上验证。同一位贡献者 09:57Z 的评论另报过 `dev@92fc235` 上的一遍（2 步 `failed`，落在 INT-3 一条目录清理用例上，`2dafc3e` 改的正是那条用例）。
  - 本单作者的账号，角色 `rerunner`，Linux x86_64（11:33Z 的评论）：26 步全部 `passed`，`deterministic_sha256 = 637ca6d46558f87a909f97dd8f7324920849e6af8dd8e7223f0054606493a59a`，`report_sha256 = 10049ba59e4072efc5f83d8dfda6fca5b15d152e6f1505476feb6287afcd616c`；三个二进制在这一侧从该 SHA 自己构建。**这一遍由自动化会话（AI 代理）执行，账号又属于本工具的作者；它算不算独立复跑，由维护者定**（那条评论自己也是这样写的；总装一方在 issue 上写的是复跑“必须由外部真人独立完成”）。
  - 两份的 `deterministic_sha256` 不同，所以这一对到不了 `match`，`independent_rerunner` 这个门禁关不上。不同的原因是按评论里公布的数字推的，不是逐字段比出来的：步骤状态是确定性字段，Windows 上第 4、11 步不是 `passed`，Linux 上是。
  - **工具修好之后，一侧 Windows、一侧 Linux 的一对仍然到不了 `match`。** 第 4、11 步一边是 `skipped`、一边是 `passed`，步骤状态和这两步的输出都是确定性字段，`compare` 给的是 `mismatch`（用合成的输入试过：第 4 步一边 `skipped` 一边 `passed` 的两份报告，结论 `mismatch`）；`decide` 只在 `match` 时不记缺项。所以这个分支合入之后，`independent_rerunner` 也关不上这样的一对。要么总装一侧换到这些用例都能跑的环境里重做（Linux 或 WSL），要么由维护者明确决定怎样对待这种平台差异；工具里没有“接受平台差异”的开关，本文也不替维护者定。
  - **这个分支合入之后，两份报告都过期。** 工具版本从 `0.7.0` 变成 `0.12.0`（判定对别的版本写的报告记 `report_tool_version_differs`），INT-3 的样例摘要变了（冻结回执、报告、目录树三个，第 6 节的参考值表），`dev` 的 SHA 也不再是 `97631da`。总装和复跑都要在新的 SHA 上各重跑一遍。
- **独立复跑这个门禁仍然没有关上。** 认领 `rerunner` 的是本单作者的账号（自动化会话）。同一个人换个角色标记再跑一遍不算（第 1 节）；这一对是两个账号、两台机器，但其中一方是工具作者的自动化会话，算不算数由维护者定，工具和本文都不替维护者认定。哪一份算总装、谁来复跑，也要维护者定。
- **往下凡是说“三个模块还没有合入”的句子都是带日期的历史记录**，写的是当时的情形，这次没有改写：第 0 节第 2 条，第 16 节开头的“今天的状态”，以及第 16 节里各次调试运行与合并预演的记录（文首第 3、4 行的基线与“只新增文件”同理，说的是 #77 提交时）。四个场次的判定同理：第 16 节开头说的是 2026-12-23 的门禁快照，现在随工具提交的是 2026-12-25 的快照（第 13 节），结论仍然都是 `no_go`。
- `dev@84fbd75` 上本单的测试文件有 1 条失败（门控清单缺 #66 新增的一条用例），修复经 PR #78 合入（`3219a9a`）。本文从“门控清单的完整性改在总装时核对”起的内容、对齐 INT-3 的改动，第 16 节记的合入前复核修复（工具 `0.10.0`），按上面那份 Windows 报告修的跳过计数（工具 `0.11.0`），以及对 `0.11.0` 的模型复核之后的修改（工具 `0.12.0`），都还在集成分支上，写这一节时没有合入 `dev`。这个分支已经把 `dev@97631da` 合并进来，门控清单取了两边的并集（第 7 节）。
- **#58、#43 已合入，对应的两个门禁仍是 `not_met`。** #58 合入之后 INT-1 没有改过：它的输出里仍自报 `depends_on_unmerged_pr58`，回执里 `upstream_recheck_from_source` 仍是 `not_available`；“按合入版本重新验收”还没有发生。#43 此前复审指出的两处缺陷在合入的版本里修了没有，这里没有核对。门禁的状态由维护者改（第 13 节）。

工具注释和本文里“这个固定值读自模块的哪个版本”的引用，已改为 `dev` 上的提交，改之前用 git 核对过：

| 模块 | 现在引用的版本 | 核对结果 |
| :--- | :--- | :--- |
| INT-1 | `dev` 上 PR #76 的合并提交 `3afc29f` | `research/multi_premise/`、`tests/test_int1_multi_premise.py`、`docs/INT1_MULTI_PREMISE_E1.md` 与 PR #76 的头 `f2abb4f` 没有差异；与此前引用的本地分支提交 `4f24c2e` 相比只有那份说明文档多了几行，代码和测试逐字节相同 |
| INT-2 | `dev` 上 PR #63 的合并提交 `8e16c9b` | `research/ranked_replay/` 与 `tests/test_ranked_replay.py` 与 PR 头 `353b662` 没有差异 |
| INT-3 | PR #75 的合并提交 `4b694d3`，加上它之后的后续改动（#61：删掉本地镜像、直接调用 INT-2） | `4b694d3` 上 `research/blind_three_arm/` 与 `tests/test_int3_blind_three_arm.py` 与此前引用的 `914ae11`（PR #75 的头）没有差异。后续改动和对齐它的这次改动在同一个分支上，合入 `dev` 之前没有 `dev` 上的提交号可写；本文引用到它时写“合入后的后续改动” |
| INT-4 | `dev` 上 PR #77 的合并提交 `84fbd75` | 工具版本 `0.7.0`；`0.8.0`、`0.9.0`、`0.10.0`、`0.11.0`、`0.12.0` 是它之后的改动 |

第 16 节各次预演记录里的提交号（`0fd5ca3`、`ea34ef8`、`b820c9c`、`4f24c2e`、`d3fd510`、`493c042`、`914ae11`、`353b662` 等）是当时实际运行的提交，保持原样。

## 0. 本文的状态

- 这是清单和配套工具，**不是验收记录**。issue 要求“先写清单；INT-1/2/3 合入后在同一 dev SHA 上执行”，正式执行尚未发生。
- INT-1（#59）、INT-2（#60）、INT-3（#61）都还没有合入 `dev`。在今天的 `dev` 上，依赖它们的步骤一律报 `not_available`，不计为通过。
- 独立复跑者必须是另一个人，目前无人认领。本文作者只承担总装负责人一侧，不自跑自验。
- 合入前在本机做过的任何运行都只用于调试工具，不得当作验收结果引用。工具在报告里记下 HEAD 是否在基线分支上（`git.head_on_base`）和用的是哪个基线引用（`git.base_ref`）；不在基线上的报告、基线引用不是默认的 `origin/dev` 的报告，判定时都不会得到 `go`（第 13 节）。
- 第 13 节的四个场次判定依赖一份人工维护的门禁快照；工具不联网，不替人确认 GitHub 上的状态。
- 工具证明不了的两件事，都只能靠人工确认：两份报告是否出自两个人；门禁在 GitHub 上的真实状态。报告里的摘要只防误改，不防伪造（第 12 节）。

## 1. 角色

| 角色 | 做什么 | 限制 |
| :--- | :--- | :--- |
| 总装负责人 | 按第 6 节跑全部步骤，出报告；拿到复跑报告后做对齐和四场次判定 | 不得兼任独立复跑者；不得自审自合 |
| 独立复跑者 | 在干净环境按第 12 节重跑，把报告交回 | 必须是另一个人；不用总装负责人的输出目录、二进制或环境变量 |
| 复核人 | 审 PR 与报告 | 不是作者（AGENTS.md 第 3 节第 4 条） |
| 责任模块作者 | 矩阵里某行偏离时接手排查 | 见第 9 节的“退回”一列 |

工具只在报告里记录 `role`（`assembler` 或 `rerunner`），这个标记是运行者自己给的，报告也没有签名，所以工具无法证明两份报告出自两个人。这一点由维护者确认：把门禁 `independent_rerunner` 设为 `met`，并把自己确认过的那份复跑报告的 `report_sha256` 写进门禁文件（第 13 节）。同一个人跑两遍、第二遍加 `--role rerunner`，工具分辨不出来；这样做不构成独立复跑。

## 2. 前置条件

正式执行前逐项确认，缺一项就不开始：

1. INT-1、INT-2、INT-3 的 PR 都已合入 `dev`，#58（INT-1 的语义样例来源）已合入或维护者书面同意按现状验收。
2. 总装负责人与独立复跑者检出**同一个** `dev` SHA，工作树干净（`git status --porcelain` 为空），并且各自 `git fetch` 过，本地的 `origin/dev` 就是这个 SHA。报告记录 `git.head_sha`、`git.base_sha`（`--git-base` 解析出的提交）、`git.head_on_base`、`git.dirty`，这些都参与对齐；判定时 `head_sha` 与 `base_sha` 都必须等于维护者写进门禁文件的 `dev_sha`。
3. 三个二进制各自从这个 SHA 构建（第 4 节）；槽位 Lean 已安装（第 5 节）。
4. Python 3.10 及以上。总装工具本身在 3.9 上能跑，但它要调用的几条仓内命令用到 3.10 才有的写法（`research/relation_evidence` 的命令行与 `export_candidates`，以及 INT-2 `research.ranked_replay`）。在低于 3.10 的解释器上，第 8、9、10 步和第 18 至 22 步记 `not_available`（`python_too_old`），不去启动；INT-2 测试文件里的用例报错时同样记 `not_available`（`python_too_old`），不算 INT-2 的失败。另有一条已知的限制：`tests/test_swarm_review_packet.py` 的硬链接用例（#66）调用 `Path.hardlink_to`，这个接口 3.10 才有，3.9 上它报 `AttributeError`。第 11 步只认这一句报错原文、只在低于 3.10 的解释器上认，把这一条记 `not_available`（`python_too_old`），不把整个测试文件放过（同一个文件里别的报错照旧是 `failed`）；第 4 步的全量单测里它照样是一条报错，3.9 上那一步连同 INT-2 的用例报错本来就是 `failed`。这样的报告不能用于判定。
5. 本清单与 `research/assembly/` 的期望值若因合入而需要调整（第 6 节的“期望”一列、门控测试清单、矩阵、INT-2 的拒绝方式），先以单独提交改好并复核，再执行。

## 3. 环境记录

`run` 会自动采集下表各项，写入报告。人工只需补上工具采不到的两项（构建命令与 cargo/rustc 版本）。

| 项 | 记录在 | 是否参与对齐 |
| :--- | :--- | :--- |
| HEAD SHA、开始与结束时工作树是否干净（`dirty`、`dirty_at_end`）、有改动的路径、结束时的 HEAD（`head_sha_at_end`） | `deterministic.git` | 是 |
| 基线引用（`base_ref`，即 `--git-base`）、它解析出的提交（`base_sha`）、HEAD 是否就是它（`head_is_base`）、HEAD 是否在它的历史上（`head_on_base`） | `deterministic.git` | 是 |
| INT-1/2/3 三个模块是否在本 SHA 上（只看检出目录里各自的入口源文件，不看导入路径；规则见表后） | `deterministic.modules_present` | 是 |
| 各步的子进程会不会只从本检出导入 `research`（所有步骤之前起一个子进程去问；规则见表后） | `deterministic.child_imports` | 是 |
| 槽位编号、Lean 工具链、版本、githash、是否加载 Mathlib | `deterministic.source.slot` | 是 |
| `slot.json`、槽位内每个文件、冻结候选集文件的 SHA-256 | `deterministic.source` | 是 |
| 槽位 Lean 是否可用 | `deterministic.lean.available` | 是 |
| 三个二进制是否提供 | `deterministic.binaries_present` | 是 |
| 本机能否创建符号链接（在输出目录里试建一个再删掉） | `deterministic.symlinks_permitted` | 是 |
| 三个二进制的文件名、字节数、SHA-256 | `build_dependent.binaries` | 仅当双方用同一份二进制（`compare --same-binaries`） |
| 操作系统类别与版本、Python 版本 | `local.environment` | 否，只并排列出 |
| 二进制与输出目录的本机路径、每步耗时（毫秒）、跳过与报错的原文 | `local` | 否 |
| 子进程读到的 `research` 目录；本机设置了的导入路径环境变量的名字（`PYTHONHOME`、`PYTHONPATH`、`PYTHONSAFEPATH`，只记名字，不记取值） | `local.child_imports` | 否 |
| 构建命令、cargo 与 rustc 版本 | 人工填入报告正文 | 否 |

**模块在不在本 SHA 上，以及子进程从哪里导入。** 这两项说的都是“各步执行的代码是不是报告里那个 HEAD 上的代码”：

- `modules_present` 只看检出目录：`research/multi_premise/cli.py`、`research/ranked_replay/__main__.py`、`research/blind_three_arm/cli.py`（固定在 `catalog.ENTRY_FILES`）在检出里是文件，并且解析符号链接之后仍在检出里，才算在。它不看 Python 的导入路径：`research/` 没有 `__init__.py`，是命名空间包，`PYTHONPATH` 上或已安装的包里另有一份 `research/<模块>` 时 Python 找得到它，但那不是本 SHA 上的内容。切换分支后只剩 `__pycache__` 的残留目录不算；检出里指到检出之外的符号链接也不算。
- 这里看的是工作树里的文件，不是 Git 对象。没有提交的文件也会让模块读成“在”，但这时 `git.dirty = true`，判定记 `worktree_dirty`；仓库的 `.gitignore` 不忽略 `.py` 源文件，所以这样的文件不会漏出 `git status`。
- `child_imports`：`run` 在所有步骤之前，用和各步相同的方式（同一个解释器、同一份环境变量、工作目录是检出根目录）起一个子进程，问它 `research` 这个包会从哪些目录导入。答案必须只有本检出的 `research/`（同一个目录写几遍不算多）。读到别的目录、一个目录都读不到、或者问不出结果，`run` 都以退出码 2 结束，在标准错误上点名那个目录，**一步都不执行，也不出报告**。所以写得出来的报告里 `child_imports.only_from_checkout` 一定是 `true`；它写在报告里，是为了读报告的人知道这项核对做过。
- 这项核对只管 `research` 这个包。`PYTHONPATH` 上的目录排在标准库前面，理论上能顶替 `unittest`、`json` 这类模块，工具不查这个；`local.child_imports` 记下设置了哪几个变量的名字，供读报告的人留意，不参与对齐。核对在所有步骤之前做一次，运行中途往导入路径上放东西，工具看不到。这些属于第 13 节说的“挡得住误用，挡不住有意伪造”。
- `0.6.0` 及之前，`modules_present` 是按导入路径判断的：`PYTHONPATH` 指着另一份带这三个模块的检出时，本检出里没有的模块也读成“在”，对应步骤执行的是那一份代码，报告却记着本检出的 HEAD。`0.7.0` 起按上面的规则（第 16 节“复核中发现并已处理的问题”）。

报告有两个摘要：

- `deterministic_sha256`：确定性段的规范 JSON 的 SHA-256。两人的这个值应当相同。
- `report_sha256`：角色、`deterministic_sha256` 与 `build_dependent` 段合在一起的摘要。改了角色或二进制散列而不重算，`compare` 与 `decide` 会拒收这份报告。它只防误改：任何人都能改完再重算，所以它不是签名，也不能证明报告是谁跑的。

`local` 含本机路径，可能带用户名。公开张贴时只贴 `deterministic` 段。Markdown 报告的“环境与版本”一节只列二进制的文件名、字节数和散列，不含路径；但“门控测试”一节的“原文”列是测试自己的跳过或报错信息，可能带本机路径，张贴前检查。`logs/` 是各命令的原始输出，同样可能带路径。

确定性段落盘之前会过一遍替换：字符串里只要出现本机特有的路径（检出目录、家目录、当前目录、临时目录、输出目录、二进制路径），整条换成占位文字，位置列在 `deterministic.redactions`。匹配按路径边界进行，例如临时目录是 `/data` 时，相对路径 `research/relation_evidence/data/x.json` 不会被误伤。正常情况下这个列表是空的；不为空说明某个命令把本机路径写进了输出，两人的报告会在这里对不上，判定也会把它算作缺项，需要排查。

## 4. 三个二进制

```sh
cargo build --release --locked --manifest-path rust/Cargo.toml -p pm-math-core -p pm-parity-lab -p pm-atlas
export PM_MATH_CORE_BIN="$PWD/rust/target/release/pm-math-core"
export PM_PARITY_LAB_BIN="$PWD/rust/target/release/pm-parity-lab"
export PM_ATLAS_BIN="$PWD/rust/target/release/pm-atlas"
```

- Windows 上文件名带 `.exe`，环境变量用 PowerShell 的 `$env:PM_ATLAS_BIN = ...`。
- 工具只读这三个环境变量，不搜索 `PATH` 或 `rust/target`。变量未设置或指向的文件不存在，相关步骤报 `not_available`，原因代码 `binary_missing:<变量名>`。
- 三个二进制都没有 `--version`（实测：`pm-atlas --version` 报 `unknown subcommand`）。版本证据是 `pm-atlas index` 写进图谱的 `generator`，期望 `pm-atlas/0.3.0`。
- 二进制的 SHA-256 随编译器和平台变化，不属于确定性字段。两人各自构建时散列不同是正常的，报告把它们放在 `build_dependent` 段。

## 5. Lean 与语料版本

| 项 | 期望 |
| :--- | :--- |
| 槽位 | `v4.36.0_mathlib-fc4f59e5` |
| 工具链 | `leanprover/lean4:v4.36.0`，版本 `4.36.0`，githash `611c117bfaf7b7ae1cfcf246ce6fba31e8f509e9` |
| Mathlib | 不加载（`mathlib_loaded: false`） |
| 语料根 | `kb/entries/lean_kits.d/v4.36.0_mathlib-fc4f59e5`，4 个 `.lean` 文件，50 条声明 |
| 图谱 `entries_sha256` | `e3fed6fde72244e393103e39429a277972e13c76eb93c17c4b3c0ff7b00f8dc2` |
| 冻结候选集 | `research/relation_evidence/data/e1-candidates-be00a46.json`，23 例 115 候选，`candidates_sha256` = `2efdac77140fa21fbbabe1386e4ce317ec2573164e9cf1da750c9716d088bd04` |

Lean 的查找沿用 `research/relation_evidence/lean_slot.py` 的 `lean_command`：优先 `PM_LEAN_BIN`，否则 `elan run leanprover/lean4:v4.36.0 lean`，不触发下载。版本或 githash 与槽位不符即视为不可用（`lean_unavailable`）。
`slot.json` 逐文件固定了 5 个 Lean 源文件的 SHA-256；`env.capture` 逐个重算，任何一个不符则该步 `failed`（`slot_source_digest_mismatch`）。

## 6. 步骤清单

一条命令跑完全部步骤（在仓库根目录；Windows 上 `python3` 可能是商店占位程序，改用 `python`）：

```sh
python3 -m research.assembly.cli run --out-dir <新目录> --role assembler
python3 -m research.assembly.cli list          # 只打印步骤与命令，不执行
python3 -m research.assembly.cli check-catalogue   # 只静态核对门控清单是否完整，不执行测试（第 7 节）
```

- 输出目录必须是新的或空的，并且放在仓库之外（放在仓库里会让工作树变脏，报告的 `git.dirty_at_end` 会记下来，第 8 步也可能因此跑不了）。报告写到 `<新目录>/assembly-report.json` 与 `assembly-report.md`，每步的标准输出和标准错误在 `<新目录>/logs/`。
- `run` 的退出码：`0` 全部步骤 `passed`；`1` 有步骤 `failed`；`3` 没有失败，但有步骤 `skipped` 或 `not_available`；`2` 用法错误（例如输出目录非空、`--only` 给了不存在的步骤），或者子进程会从检出之外导入 `research`（第 3 节；这时一步都不执行，也不出报告）。退出码只说明步骤的状态，**不说明这是不是验收运行**：HEAD 不在基线分支上，或者 `--git-base` 不是默认的 `origin/dev` 时，`run` 在标准错误上打印 `NOT AN ACCEPTANCE RUN`，Markdown 报告开头也有同样的提示，即使 26 步全过、退出码是 0。
- 单步时间上限默认 1800 秒（`--timeout`）。耗时只供安排时间参考，是一台 Linux 机器上各一次的读数，不是基准：本分支上全部步骤 162 秒（`bab759a` 上量的）；三个模块都在的合并上，早先约 335 秒，INT-1 与 INT-3 的测试增多之后（第 16 节第二次合并预演）是 404 秒与 406 秒（`07a83ed`，工具 `0.4.0`），`0.5.0` 上重跑是 408 秒与 410 秒（`297c474`），`0.6.0` 上两遍都是 414 秒（`bbb951b`）；INT-1 `b820c9c`、INT-3 `914ae11` 合并进来、两个模块的测试又增多之后（第 16 节第三次合并预演，`3b5ac14`）是 418 秒与 419 秒；`0.7.0` 上（第四次合并预演，`189e683`）是 424 秒与 425 秒；INT-1 `4f24c2e` 合并进来、它的测试又增多之后（第五次合并预演，`cad27f2`）是 442 秒与 443 秒。全量单测与门控测试占大部分。
- 子进程一律用 `sys.executable` 和环境变量里的二进制启动，不访问网络，不调用任何模型。`PYTHONPATH` 不要指向别的检出，也不要装着另一份 `research` 包：那样 `run` 会拒绝执行（第 3 节）。指向本检出自己没有关系。
- `--only <步骤>...` 只跑选中的步骤，其余记 `skipped`（`not_selected`）。带 `--only` 的报告不能用于判定。
- `--git-base` 是 KB 校验的基线，也是判断 HEAD 是否在 `dev` 上的引用，默认 `origin/dev`（本地没有 `dev` 分支时 `--git-base dev` 会失败）。工具把它解析成提交写进报告的 `git.base_sha`。验收运行不要改这个参数，它只供调试用。用 `--git-base HEAD` 会让 KB 的 append-only 检查与自己比较，HEAD 也会被读成“在基线上”（`head_on_base = true`），合入前的提交因此看上去和合入后的一样。所以只要基线引用不是默认的 `origin/dev`，`run` 就打印 `NOT AN ACCEPTANCE RUN`，判定单记一条缺项 `git_base_not_default`，不会得到 `go`。

状态只有四种：

| 状态 | 含义 |
| :--- | :--- |
| `passed` | 命令执行完，退出码符合预期，且“期望”一列里固定的值全部对上。**只表示执行完成并与期望一致，不表示数学结论已验证。** |
| `failed` | 执行了，但退出码不对、超时、有固定值对不上（`expectation_mismatch:<字段>`），或该有的摘要没有给出（`digest_missing:<字段>`） |
| `skipped` | 有意没跑或只跑了一部分：未被 `--only` 选中，或测试步骤里有用例被跳过（第 4 步 `tests_skipped:<跳过次数>`，第 11、25 步 `tests_not_run:<用例数>`） |
| `not_available` | 在这个环境或这个 SHA 上跑不了：缺二进制、缺 Lean、模块不在本 SHA、解释器太旧、前一步没通过 |

非 `passed` 的步骤都带一个机器可读的原因代码和一句说明。常见代码：`binary_missing:PM_ATLAS_BIN`、`lean_unavailable`、`module_not_on_this_sha:research.ranked_replay`、`python_too_old`、`dependency_not_passed:<步骤>`、`symlink_not_permitted`、`platform_not_supported`、`permission_bits_not_enforced`、`silent_gate_unmet:<条件>`、`checkout_dirty:research`、`nonzero_exit:<码>`、`timeout`、`output_unparseable`、`digest_missing:<字段>`、`unmet_list_unreadable:<字段>`、`refusal_not_recognised`、`unittest_summary_inconsistent`、`skip_reasons_differ:<代码>+<代码>`、`test_id_not_found`、`gated_catalogue_incomplete:<数>`、`hardlink_not_supported`。

候选链各跳（第 17 步）、`int1.atlas_check`、`int1.score_replay` 的摘要比较要求两边都是 64 位十六进制且相等；`int1.export_inputs`、`int2.verify`、`int3.run` 要求该给的摘要都在。两边都缺（都是 `null`）不算一致：缺就是 `failed`。

测试步骤（第 4、11、25 步）在总装工具自己启动的子进程里不再嵌套执行，记 `skipped`（`nested_assembly_run`）。这只会出现在全量单测跑到本单的测试文件时，由它启动的那一层报告里；带这个标记的报告不能用于判定。

下表的 `{python}` 是当前解释器，`{out}` 是输出目录，`{slot}` 是 `v4.36.0_mathlib-fc4f59e5`，`{head}` 是当前 HEAD 的完整 SHA。报告里的命令行对随机器变化的部分保持占位符（`{python}`、`{out}`、`{PM_ATLAS_BIN}`），所以两台机器上逐字相同。运行中才知道的值（HEAD、KB 基线、INT-2 的 K 与 F、INT-3 的两个摘要）在 `list` 里显示为 `{var:…}`，在报告里按实际值写出；这些值本身属于确定性字段。

| 序 | 步骤 | 命令 | 期望（固定值） | 跑不了时 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `env.capture` | 进程内：先起一个子进程问 `research` 从哪些目录导入（不是只有本检出就不往下执行，退出码 2，见第 3 节），然后 `git rev-parse HEAD`、`git status --porcelain`、`git rev-parse --verify --quiet <基线>^{commit}`、`git merge-base --is-ancestor HEAD <基线提交>`、`lean_command`、逐文件散列 | 第 5 节的槽位字段；5 个固定源文件散列与 `slot.json` 一致。HEAD 是否在基线上只记录，不影响本步状态，由判定使用 | 不在 Git 检出里：`failed`（`git_unavailable`） |
| 2 | `selfcheck.runner_dry_run` | `{python} contracts/runner-v1/adapter.py --job contracts/runner-v1/examples/parity725-job.json --out {out}/parity725-result.json --dry-run` | 退出码 0；`verdict = not_run`，`ok = false`，`trusted_execution = false`（干跑只校验契约） | — |
| 3 | `selfcheck.validate_kb` | `{python} kb/scripts/validate_kb.py --git-base origin/dev` | 退出码 0，末行 `OK kb validation passed` | — |
| 4 | `selfcheck.unittest` | `{python} -m unittest discover -s tests -p test_*.py -v` | 退出码 0、结论行是 `OK`、跳过次数为 0。unittest 的跳过按次数报，报告把**跳过次数**和**被跳过的用例数**分开给（字段见表后“关于第 4、11、25 步的跳过”），另给一次都没跳过的用例数、失败数、错误数和每一次跳过的原文。只读标准错误（unittest 的输出都在那里；标准输出是用例自己的打印），并且只认最后一个 `Ran N tests` 之后的结论行 | 有跳过：`skipped`（`tests_skipped:<跳过次数>`）；逐行读到的跳过次数与结论行的 `skipped=N` 对不上（多了、少了都算），或读到的被跳过用例比运行的还多：`failed`（`unittest_summary_inconsistent`） |
| 5 | `atlas.index` | `{PM_ATLAS_BIN} index --root {slot}=kb/entries/lean_kits.d/{slot} --out {out}/kb_atlas.json` | 4 个文件、50 条声明（0 隐含假设、16 仅原语、34 非原语；这行汇总 pm-atlas 打在标准错误上）；`generator = pm-atlas/0.3.0`；`entries_sha256` 见第 5 节 | `binary_missing:PM_ATLAS_BIN` |
| 6 | `atlas.graph` | `{python} -m research.amplifier.cli atlas-to-graph --atlas {out}/kb_atlas.json --out {out}/graph.json` | 50 节点、66 条边，`graph_sha256 = 661b3cfecb435a0e8fad6032d5800df6289c4a10f5b5e34ab07164b0291c5b6b`（未排除任何文件） | `dependency_not_passed:atlas.index` |
| 7 | `replay.real_atlas` | `{python} -m research.amplifier.cli run-replay-bench --real-atlas {out}/kb_atlas.json --real-atlas-label kb-lean-kits --corpus-kind real --corpus-root {slot}=kb/entries/lean_kits.d/{slot} --pm-atlas-bin {PM_ATLAS_BIN} --out {out}/replay.json` | 第 8 节的 23/115 字段 | `binary_missing:PM_ATLAS_BIN` |
| 8 | `candidates.compare` | `{python} -m research.relation_evidence.export_candidates --amplifier-root . --amplifier-commit {head} --atlas {out}/kb_atlas.json --out {out}/e1-candidates.json`，随后与冻结候选集逐条比较 | 重新导出的 23 例 115 候选与冻结集逐条相同 | `research/` 有未提交改动：`checkout_dirty:research`；解释器低于 3.10：`python_too_old`；集合有变化：`failed`（`candidate_set_changed`），并另报共同样本 |
| 9 | `relation_evidence.corpus` | `{python} -m research.relation_evidence.cli corpus --out-dir {out}/re-corpus` | `report_sha256 = 5518348ba7c7b8cbb7d81d6ddee61eb7d4ca508dc0f5c5d62b5274f3f9017912`；遮蔽原候选 115 条 `supported = 0`；`reconstruction_successes = 0` | 退出码 3：`lean_unavailable`；解释器低于 3.10：`python_too_old` |
| 10 | `relation_evidence.k3` | `{python} -m research.relation_evidence.cli check --request research/relation_evidence/examples/heath-brown-k3.request.json --out-dir {out}/re-k3` | `result_sha256 = 1ebb8fc1c634cb2786754756901efc2e83676aa9f78dd16f2dd7cadf16118d20`；11 条查询：1 支持、5 冲突、5 证据不足 | 同上 |
| 11 | `tests.gated` | `{python} -m research.assembly.unittest_probe --start-dir tests --json-out {out}/gated-tests.json <第 7 节的全部测试编号>`；另在进程内静态扫描本检出的 `tests/test_*.py`，核对门控清单是否完整（第 7 节，不执行测试） | 每条都执行且通过，并且真实分支确实跑了（第 7 节的静默门控）；扫描的结论是清单完整（`outputs.catalogue_scan.complete = true`）。一条用例（测试方法）一条结果，合计数的是清单展开出来的用例数，一条用例跳过几次都只算一条（表后“关于第 4、11、25 步的跳过”） | 逐条给出结果与原因；有任何一条没跑（包括只跳过了一部分子测试的）：`skipped`（`tests_not_run:<用例数>`）；测试文件在而编号找不到：`failed`（该条 `test_id_not_found`，整步 `tests_failed:<数>`）；清单不完整：`failed`（`gated_catalogue_incomplete:<数>`），即使清单里的用例全部通过。清单里的用例另有失败时原因代码是 `tests_failed:<数>`，扫描结果照样在输出里；探针本身没跑成时同样。扫描做不了（清单的例外写得不成形、测试目录不在）：`failed`（`output_unparseable`） |
| 12 | `int1.run` | `{python} -m research.multi_premise.cli run --out-dir {out}/int1` | 退出码 0（现场内核重跑、校准自检全过、与已提交产物逐字节一致）。`run-status.json` 里报未过项的两个字段 `unmet_items`、`issue_acceptance` 必须在、并且是列表。INT-1 输出里的 `fixed_source_recheck`（公开样例的回执执行到哪、本次运行另外核对了什么）和 `hb-full` 的计分所依据的回执状态原样转录，工具不改判；只拿 INT-1 自己的两处说法互相对一下：`fixed_source_recheck.receipt_status` 要与 `hb-full` 计分里的回执状态是同一个词，`fixed_source_recheck.atlas_entries_binding_this_run.status` 只能是 `passed` 或 `not_run`（固定在 `catalog.INT1_ATLAS_THIS_RUN_STATUSES`） | `module_not_on_this_sha:research.multi_premise`；退出码 3：`lean_unavailable`。未过项的字段缺失、是 `null` 或不是列表：`failed`（`unmet_list_unreadable:<字段>`），读不出不当成“没有”。INT-1 自己报图谱核对 `failed`、两处回执状态不同，或 `fixed_source_recheck` 整块不在：`failed`（`expectation_mismatch:fixed_source_recheck.<字段>`） |
| 13 | `int1.atlas_check` | `{python} -m research.multi_premise.cli atlas-check` | 退出码 0，重新索引的 `atlas_entries_sha256` 是 64 位十六进制且与样例声称的一致 | `PM_ATLAS_BIN` 未提供：`binary_missing:PM_ATLAS_BIN`（工具自己先查，不启动命令）。二进制在而命令仍以 3 退出：`failed`（`nonzero_exit:3`） |
| 14 | `int1.recheck` | `{python} -m research.multi_premise.cli recheck --out {out}/int1-recheck.json` | 退出码 0，内核导出取自现场，并且回执的状态与工具逐项读到的内容相符。工具把回执里的子项逐项读一遍：`checks` 列表里的，加上顶层按名字单列的（清单固定的两个附加项 `catalog.INT1_ADDITIONAL_CHECKS`、回执顶层四份清单里点到的、顶层任何带 `status` 的对象）。两种写法各读各的：一个编号在 `checks` 里读到了，顶层同名的那一份照样读、照样算一项，两处的状态都进入下面的推算；顶层有这个名字却不是带状态的对象，算读不出。**期望的状态由读到的内容推出，不取自回执顶层的清单**：读到的每一项都是 `passed`、没有读不出的，才能是 `passed`；只要有一项不是 `passed`（没有执行、不适用、别的词）或读不出，就只能是 `required_checks_passed`（必过项全过，**不是整体通过**）。两个值固定在 `catalog.INT1_RECEIPT_STATUS`。另外逐条核对：7 个必过项（`catalog.INT1_REQUIRED_CHECKS`，加上回执自己声明的）逐项 `passed`；逐项里没有 `failed`；每一项的状态都是清单里的词（`passed`、`failed`、`not_run`、`not_available`、`not_applicable`）；点了名的子项都读得出状态；同一个编号不读到两次（`checks` 里写两遍算，`checks` 里一份、顶层又单列一份也算：一个子项只用一种写法）；逐项读到的未执行项（连同状态）、不适用项、已执行项，分别与回执顶层的 `unexecuted_checks`、`not_applicable_checks`、`executed_checks` 是同一批。INT-1 输出的 `fixed_source_recheck` 原样转录，并与回执对一下：它转述的 `receipt_status` 要等于回执的状态，本次运行的图谱核对只能是 `passed` 或 `not_run`。回执顶层的四份清单原样记在 `receipt_coverage`，工具逐项读到的条数、通过数、不是 `passed` 的子项、读不出的子项和读到不止一次的编号记在 `receipt_checks`；都不改判。这一步通过而回执不是整体通过时，判定另记一条待签认项，编号写在 Markdown 报告的回执一节（第 13 节）。带不适用项的回执在这里不能是 `passed`：公开样例的记录带图谱摘要，INT-1（`dev` 上 `3afc29f`）对它不会给出不适用项，将来若有，先改 `catalog` 并复核 | 退出码 3 且内核导出取自证据包文件（`committed_artifact`、`supplied_bundle_file`）：`lean_unavailable`。内核导出取自现场而仍以 3 退出（回执是 `not_run`）：`failed`（`nonzero_exit:3`）。回执写 `passed` 而逐项读到的不全是 `passed`（不论顶层清单怎么写），或状态是 `failed`、`not_run`：`failed`（`expectation_mismatch:receipt_status`）；必过项没过或不在回执里：`failed`（`expectation_mismatch:required_checks_not_passed`）；子项的状态是清单之外的词：`failed`（`expectation_mismatch:receipt_items_unknown_status`）；附加项被拿掉或不是带状态的对象：`failed`（`expectation_mismatch:receipt_items_unreadable`）；同一个编号读到两次（`checks` 里两遍，或 `checks` 与顶层各一份）：`failed`，对不上的期望里有 `receipt_items_duplicated`（原因代码取第一条对不上的期望；顶层那一份没有执行或失败而回执写 `passed` 时，原因代码是 `expectation_mismatch:receipt_status`）；顶层清单与逐项读到的不是同一批：`failed`（`expectation_mismatch:unexecuted_checks_listed`、`not_applicable_checks_listed`、`executed_checks_listed`）；回执没有执行范围清单：`failed`（`output_unparseable`） |
| 15 | `int1.export_inputs` | `{python} -m research.multi_premise.cli export-inputs --out-dir {out}/int1-inputs --candidate-id hb-full` | 退出码 0，清单里有 `hb-full` 的期望类别与期望计分摘要。清单里这条候选所依据的回执（编号、摘要、期望状态与未执行项）原样转录 | 模块缺失同上；清单里没有 `hb-full`：`failed`（`candidate_not_in_manifest:hb-full`）；摘要缺失：`failed`（`digest_missing:<字段>`） |
| 16 | `int1.score_replay` | `{python} -m research.multi_premise.cli score --hidden {out}/int1-inputs/hb-full/hidden.json --candidate {out}/int1-inputs/hb-full/candidate.json --evidence {out}/int1-inputs/hb-full/evidence.json --recheck {out}/int1-recheck.json` | `final_class = accepted`；`score_sha256` 等于第 15 步清单里的期望值。计分输出里的 `recheck`（回执状态与未执行项）原样转录 | `dependency_not_passed:<步骤>` |
| 17 | `chain.candidate` | 无命令，由第 5 步与第 12 至 16 步的输出推出（第 11 节） | 候选 `hb-full` 的六跳摘要逐跳相接：每一跳里的每个摘要都是 64 位十六进制且彼此相等。第 4 跳另要求 INT-1 在现场回执、计分、导出清单、重放计分四处写的回执状态是同一个词 | 供数步骤没通过：`not_available`（`dependency_not_passed:<步骤>`）；某一跳的摘要对不上或缺失：`failed`（`chain_broken:<跳>`） |
| 18 | `int2.prepare` | `{python} -B -m research.ranked_replay prepare --seeds 200 --pack {out}/int2/pack.json --key {out}/int2/key.json` | 退出码 0，标准输出是保管方答案的摘要 K | `module_not_on_this_sha:research.ranked_replay` |
| 19 | `int2.freeze` | `{python} -B -m research.ranked_replay freeze --pack {out}/int2/pack.json --k 2 --frozen {out}/int2/frozen.json` | 退出码 0，标准输出是冻结摘要 F；本步不读 `key.json` | 同上 |
| 20 | `int2.score_without_freeze_pin` | 与第 21 步相同，但 `--expected-sha256` 给 64 个 `0`，报告写到 `{out}/int2/report-unpinned.json` | **INT-2 以既定方式拒绝，且没有写出报告**：退出码 1，标准错误含 `changed freeze or custodian key`（INT-2 `8e16c9b` 的行为，固定在 `catalog.INT2_REFUSAL`）。这样拒绝时本步 `passed`。以 0 退出或写出了报告：`failed`（`unexpected_success`）。以别的方式非 0 退出（用法错误、崩溃、导入失败）：`failed`（`refusal_not_recognised`），因为那证明不了“没有冻结摘要就不计分” | 同上 |
| 21 | `int2.score` | `{python} -B -m research.ranked_replay score --pack {out}/int2/pack.json --key {out}/int2/key.json --frozen {out}/int2/frozen.json --key-sha256 <K> --expected-sha256 <F> --report {out}/int2/report.json` | 退出码 0；主表分母为 3 | 同上 |
| 22 | `int2.verify` | 同第 21 步，子命令换成 `verify` | 退出码 0，输出 `verified <报告摘要>`，报告摘要是 64 位十六进制。另外核对三个钉住的值（`catalog.INT2_PINNED`，即 INT-2 `8e16c9b` 的 README 公布的三个摘要）：第 18 步读到的 K、第 19 步读到的 F、本步读到的报告摘要，逐个等于钉住的值。K 与 F 连同报告摘要记在本步的输出里（`pins`、`report_sha256`）。三个值放在 INT-2 的最后一步一起核对，第 18、19 步自己不核对：钉住的值过期时，冻结、拒绝、计分照样执行并留下各自的结论 | 同上；摘要缺失：`failed`（`digest_missing:report_sha256`）；三个值里有对不上的：`failed`（`expectation_mismatch:key_sha256`、`frozen_sha256` 或 `report_sha256`，取第一个对不上的），实际值照样在输出里。这时先以单独的、经复核的提交重新钉住，再总装（见表后的说明） |
| 23 | `int3.run` | `{python} -m research.blind_three_arm.cli run --out-dir {out}/int3` | 退出码 0；`ok`、`verify_ok`、`matches_committed_sample`、`verify_anchored` 均为 `true`；`status = synthetic_offline_only`；冻结回执、发布、报告三个摘要齐全。INT-3 输出的 `int2_validator`（它用的结构校验的标签）必须是 `research.ranked_replay.freeze` 这一个字面值（固定在 `catalog.INT3_VALIDATOR`）：INT-3 在合入后的后续改动里删掉了本地镜像，直接调用 INT-2 的 `research.ranked_replay.freeze`，只有这一套，旧别名 `int2_validator_stdout_only` 也已删除，工具不再读它。**这个值是 INT-3 自己报的，对上只说明它报的还是这一套，不证明 INT-2 的校验真的被调用过**；调用次数只写在环境记录里。输出里报问题的两个字段 `integrity_issues`、`verify_issues` 必须在、并且是列表。INT-3 在输出的 `environment_records` 里点名写成的环境记录（`environment/freeze.json`、`score.json`、`verify.json`）按文件内容转录到 `environment_record_files`；INT-3 自己说明这些文件不进任何摘要、没有摘要保护，所以**只转录，不参与任何一步的结论**，读不到的记下原因，不猜内容。环境记录说一次校验也没有调用、标签与输出不同，或者 INT-3 说写成了而文件不在，本步照样 `passed`；Markdown 报告在“留意”里把这些点出来，状态不变 | INT-3 不在本 SHA 上：`module_not_on_this_sha:research.blind_three_arm`。**INT-3 在而 INT-2 不在本 SHA 上：`not_available`（`module_not_on_this_sha:research.ranked_replay`），命令不启动。** INT-3 没有 INT-2 跑不了（它会以退出码 3 报 `int2_interface_drift`），那是这个 SHA 上缺前置模块，既不是通过，也不是 INT-3 在这个 SHA 上的失败；先查 INT-3 自己，再查 INT-2。INT-2 在本 SHA 上而 INT-3 仍以 3 退出、报接口变了：`failed`（`nonzero_exit:3`，输出里有 `error_code = int2_interface_drift`），这是两个模块在这个 SHA 上对不上。摘要缺失：`failed`（`digest_missing:<字段>`）；两份问题清单缺失、是 `null` 或不是列表：`failed`（`unmet_list_unreadable:<字段>`）；`int2_validator` 读不到，或读到的不是固定值：`failed`（`expectation_mismatch:int2_validator`） |
| 24 | `int3.verify_custody` | `{python} -m research.blind_three_arm.cli verify --run-dir {out}/int3 --custody-only --no-write --expected-freeze-sha256 <第 23 步的冻结回执摘要> --expected-release-sha256 <第 23 步的发布摘要>` | 退出码 0，`ok = true` 且 `anchored = true`（`ok` 只说目录内自洽，`anchored` 才说明两个外部摘要都给了并对上）。INT-3 报出的 `checks_executed` 与带原因的 `checks_skipped` 原样记录：`--custody-only` 不读公开目录与三组目录，那几项检查是跳过，不是通过。INT-3 这次复算报出的 `int2_validator` 与 `environment_record`（带 `--no-write` 时没有写，原因 `no_write_requested`）原样转录 | 缺模块同上（这条命令同样直接调用 INT-2：INT-2 不在本 SHA 上时 `not_available`，`module_not_on_this_sha:research.ranked_replay`，不启动）；INT-3 在没有给外部摘要时退出码 4，本步记 `failed`（`nonzero_exit:4`） |
| 25 | `tests.matrix` | `{python} -m research.assembly.unittest_probe --start-dir tests --json-out {out}/matrix-tests.json <第 9 节引用的测试编号>` | 每条都执行且通过 | 同第 11 步 |
| 26 | `matrix.public_cases` | 无命令，由第 10、12、25 步的输出装配（第 9 节） | 每行的实际与预期一致 | 有偏离：`failed`（`matrix_rows_deviate:<数>`）；有行取不到实际值：`not_available`（`matrix_rows_not_available:<数>`），每行各有自己的原因代码。供数步骤自己 `failed` 时仍然读它留下的输出，偏离的行照样给出预期、实际和退回对象 |

关于第 4、11、25 步的跳过（工具 `0.11.0` 起）。unittest 的跳过是按次数报的：一个测试方法里每个 `subTest` 可以各跳过一次，之后还可以整条再跳过一次，结论行的 `skipped=N` 数的是次数，不是用例数。此前工具按测试方法记，两个数不等时第 4 步报 `unittest_summary_inconsistent`，第 11 步的合计多出来（起因和修法见第 16 节“`0.11.0`”）。现在两个数分开：

| 字段（第 4 步 `outputs`，也在 `totals.unittest_full`） | 含义 |
| :--- | :--- |
| `ran` | 结论行前的 `Ran N tests`：运行的测试方法数 |
| `skipped` | 跳过**次数**，与 `skipped=N` 同一个口径；取结论行与逐行读到的两者中较大的一个。`tests_skipped:<数>` 里的数就是它 |
| `skip_events_listed` | 逐行读到的跳过次数 |
| `skipped_methods` | 至少跳过过一次的**测试方法数**；编号在 `skipped_tests`（只在第 4 步的 `outputs`）。跳过不止一次的另列在 `tests_with_several_skips`（编号 → 次数） |
| `skipped_fixtures` | 在 `setUpClass` / `setUpModule` 里跳过的类或模块（只在第 4 步的 `outputs`）。它们管的用例没有运行，不在 `Ran N` 里；这种跳过算次数，不算方法 |
| `executed` | `ran` 减 `skipped_methods`：**一次跳过都没有的测试方法数**。只跳过了一部分子测试的方法不算在内（输出里看不出它其余的子测试跑了几个）。清单不可信时是 `null`，不拿算不准的数充数；它不会是负数 |
| `skip_list_complete` | 逐行读到的次数等于结论行的次数，并且读到的被跳过方法不比运行的多。为假时这一步 `failed` |

- 每一次跳过的原文都留着：本机段 `local.steps[selfcheck.unittest].skip_messages` 是“编号 → 原文列表”，按出现的先后，一条用例几次就是几条。
- 只要有一次跳过，第 4 步就不是 `passed`，包括只有一个子测试跳过的情形。
- `uncatalogued_skips` 按编号算，不按次数：`skipped_tests` 与 `skipped_fixtures` 里不在门控清单内的编号。
  - `setUpClass` 里的跳过编号写作 `<模块>.<类>.setUpClass`，清单里按整类收录了这个类才算在清单内；**把这个类的用例逐条收全了也不算**（清单 62 项里 59 项是逐条收的，整类收的只有 3 项）。
  - `setUpModule` 里的跳过编号写作 `<模块>.setUpModule`。清单的条目都是 `模块.类` 或 `模块.类.方法`，所以**它怎么收都不在清单内**。
  - 这两种情形下判定都会多一条 `uncatalogued_skip:` 缺项，即使被夹具跳过的用例其实都在清单里。这是有意留在多报的一边：输出里看不到夹具跳过的是哪几条用例，工具没法确认它们都在清单里。仓里现在没有在类级、模块级夹具里跳过的用例（2026-12-25 在 `tests/` 下查过，`SkipTest` 只出现在本单测试文件的合成样本里）。将来有了：类级的把清单里那一项改成整类收录；模块级的要先改工具，清单现在收不了。
  - 夹具里的跳过只在 3.11 及以后的输出里读得出（下面第 2 条）。
- 第 11、25 步的探针（`research/assembly/unittest_probe.py`）**一条用例只写一条结果**：子测试的跳过记在它所属的测试方法名下（此前按 unittest 给的 `方法 (参数)` 各记一条，合计因此多出来；只跳过了一部分子测试的方法则没有自己的一条）。每条结果带 `skip_messages`（每一次跳过的原文）和 `skip_events`（次数）；只要跳过过一次，结论就是 `skipped`，有失败或报错时以失败、报错为准。`setUpClass` / `setUpModule` 里跳过或报错时，它管的用例各记一条，结论与原文取自那个夹具；`tearDownClass` / `tearDownModule` 里的问题归不到哪条用例上，仍按夹具单记一条（清单里的用例现在没有这种情形）。
- 第 11、25 步的合计（`counts`、`by_group`、`totals.gated_tests`）数的是用例。`tests[]` 每行多一个 `skip_events`。一条用例跳过不止一次时，**每一条原文各归一次类**：归到同一个原因代码就用它；归不到一起时不挑其中一个，写成 `skip_reasons_differ:<代码>+<代码>`（代码按字典序），原文全部留在本机段（用 ` | ` 隔开），Markdown 的“门控测试”表在结论后面注明次数。矩阵的行取不到实际值时带的原因代码同样取自这里。
- `compare` 按 `id` 对齐 `tests[]`；一条用例一条之后编号不再带子测试的参数，同一份清单在两边展开出来的行相同。`decide` 只读 `uncatalogued_skips`（按编号）和步骤状态，没有按次数的假定。

两种输出写法都认。**没有类级、模块级夹具里的跳过时**，两种写法读出来的数相同；有的话不同（下面第 2 条：这种跳过新写法里读成夹具，旧写法里或者记在前一条用例名下，或者认不出来、这一步 `failed`），两台机器的解释器分属两种写法时，两份报告在这一步对不上。

- Python 3.11 及以后：用例的开头行 `方法 (模块.类.方法) ... `，子测试各占一行 `  方法 (模块.类.方法) (参数) ... skipped '原因'`；子测试之后整条再跳过时，开头行重打一遍再接 `skipped '原因'`。失败的子测试同样自己占一行。
- Python 3.10 及以前：`方法 (模块.类) ... skipped '原因'`，同一条用例其余的跳过各是紧接着的一行 `skipped '原因'`，不带用例名。有子测试失败或报错的用例什么结论都不打，也不换行：下一条用例的开头行接在同一行的 ` ... ` 后面。
- 两种写法里，用例有文档字符串时，开头行（和新写法的子测试行）到括号为止就换行，下一行是文档字符串的第一行，` ... ` 和结论接在文档后面。

认一行跳过要有来由，一个来由只认一次：开头行（含重打的）和编号与当前用例相同的子测试行，各认它后面第一行以 ` ... skipped <原文>` 结尾的；不带用例名的 `skipped '原因'` 只在旧写法里、紧跟着同一条用例的上一行跳过、并且后半句是一个字符串字面量时才认。`0.11.0` 之前是一个开头行只认一次，认完就不再认这条用例的；子测试行重新给一次来由、续行接着认，都是 `0.11.0` 加的。所以“用例自己打的字不会被多认”这句话只对下面没有列出的情形成立：第 1 条后半句说的那一种就是 `0.11.0` 起多认的。

认开头行同样要有来由（`0.12.0` 起，起因见第 16 节“`0.12.0`”）：

- 文档那一行不当开头行读，也不当子测试行读。它的位置是定的：括号后面什么都没有的开头行的下一行，以及带文档的用例的子测试行的下一行。此前文档第一行写成 `词 (带点的名字)` 的样子时，会被认成另一条用例的开头行，这条用例的跳过全部记在一个不存在的编号名下。
- 旧写法里接在同一行的开头行，三条都成立时才认：当前用例是旧写法的；它的来由还没用掉（它还没有打过结论）；那段字紧跟在 ` ... ` 后面，后面是 ` ... ` 或行尾。认了只换“当前是哪条用例”，不多给来由，读到的次数不因此变化。此前这样的开头行认不出来，后一条用例的跳过记在前面那条失败的用例名下。

**仍然分不清的**（次数上的靠“读到的次数与结论行核对”兜底；归属上的核对兜不住）：

1. 用例自己往标准错误上打的一行，若正好以 ` ... skipped <字>` 结尾并且排在它的结果之前，会被认成它的跳过（一直如此）；文档字符串的第一行里有这样的字也一样。用例照 unittest 的格式打出带自己编号的子测试行，会重新给一次来由（**`0.11.0` 起才这样**，之前认过一次跳过就不再认）；多认出来的次数比结论行多，这一步 `failed`。
2. 旧写法里，紧跟在一条用例的跳过行后面的 `skipped '原因'`，也可能是下一个类的 `setUpClass`（或下一个模块的 `setUpModule`）里的跳过：旧写法不给这种跳过打开头行，两者一字不差。工具把它记在前一条用例名下，**次数对，归属可能不对**，那个被整类跳过的类也不会出现在 `skipped_fixtures` 和 `uncatalogued_skips` 里。读自这种行的跳过在本机段另外标出（`skips_on_bare_lines`，编号 → 次数），Markdown 的合计里提一句。这种跳过若排在一条没有跳过的用例后面，就认不出来，读到的次数比结论行少，这一步 `failed`。改之前这两种情形都是 `failed`；前一种现在是 `skipped`。除了本来就该认的多次跳过，改动之后从 `failed` 变成 `skipped` 的，已知的只有这一种和第 5 条说的抵消；它只在 3.10 及以前的解释器上、并且真有类级或模块级的跳过时才遇得到。
3. 用例先往标准错误上打了换行、之后才跳过（Python 的警告也是这样打的）：两种写法都只剩一行不带用例名的 `skipped '原因'`，认不出来，这一步 `failed`（`unittest_summary_inconsistent`）。改之前也是。这是工具读不出来，不是有用例失败；以这一步自己列的失败数、报错数为准。
4. 一条用例只跳过了一部分子测试，和它的子测试全部跳过，输出是一样的（通过的子测试什么都不打）。两种都记成被跳过的方法。
5. 读到的次数与结论行相等只说明净数对得上：多认一行又漏认一行，正好抵消时看不出来。
6. 旧写法里，有子测试失败的用例若还往标准错误上打了不带换行的字，下一条用例的开头行就不紧跟在 ` ... ` 后面，认不出来：下一条用例的跳过记在失败的那条名下，**次数对，归属不对**，`skipped_tests`、`tests_with_several_skips`、`uncatalogued_skips` 点的是那条失败的用例。这时这一步因为有失败本来就是 `failed`（`tests_failed:<数>`），不会是 `skipped` 或 `passed`；同一棵树在 3.10 和 3.12 上读出来的编号可以不同。
7. 用例自己另起一行打的 `词 (带点的名字)`，会被认成另一条用例的开头行，它之后的跳过记在那个不存在的编号名下（一直如此）。不存在的编号不在门控清单里，判定会多一条点名它的 `uncatalogued_skip:` 缺项；真的那条用例不会出现在 `skipped_tests` 里。

关于第 18 至 22 步：K 和 F 由总装工具从第 18、19 步的标准输出读出，保存在自己的进程里和报告里，再作为 `--key-sha256`、`--expected-sha256` 传给后面的步骤。评分端不从待检文件重建这两个摘要。单机演示没有访问隔离，也没有可信时间戳；这里证明的只是“没有外部冻结摘要就拒绝计分”和“先冻结、后计分”的命令顺序。

**INT-2 的三个摘要是钉住的。** INT-2 的 README（`research/ranked_replay/README.md`）公布了 K、F 和复算报告摘要，INT-2 自己的测试不固定它们；#77 说过等合入版本定下来再钉。现在钉在 `catalog.INT2_PINNED`，对应 INT-2 在 `dev` 上的 `8e16c9b`：

| 值 | 钉住的摘要 | 读自 |
| :--- | :--- | :--- |
| K（保管方答案及题包绑定） | `ef3e6cd8eafe1c7100441af13ff78b31a63354ecebe0cdf68be0926e0be93900` | 第 18 步的标准输出 |
| F（冻结） | `7b924636eb39b8ee9e693c35b5f815477b0538836b09c87cc03f8fea8182f270` | 第 19 步的标准输出 |
| 复算报告 | `e7ed2917ad955c9184d5cbee9909140a1f73b4e41e722ae3cf9f53363c8d75e8` | 第 22 步的标准输出 |

- 钉之前在本分支上实际运行 INT-2 的四条命令读过两遍（`--seeds 200`、`--k 2`，Python 3.13，Linux），两遍都是这三个值，与 README 的表逐字符相同。这是同一个人在一台机器上的读数，不是验收结果。
- 三个值在第 22 步一起核对。对不上时那一步 `failed`，前面四步的结论不受影响。
- **INT-2 有改动时，这三个值要以单独的、经复核的提交重新钉住，不在总装运行当中改。** 不只是 INT-2：F 里有一个版本摘要，覆盖 `research/ranked_replay/public_e1.py` 和 `research/amplifier/` 下 `discovery.py`、`ir.py`、`reconstruction.py`、`replay_bench.py` 四个文件的原始字节的 SHA-256（后四个属于 #34，不属于 INT-2）。这五个文件里任何一个改一个字节，哪怕只是注释，F 和报告摘要就变，README 里公布的值也随之过期。K 不看源文件字节，随合成题的构造与匿名化规则变化。仓库用 `.gitattributes` 把检出的换行统一成 LF，所以换行不会让它们在不同平台上不同。
- 因此这项核对放在总装里，不放在仓库的单测里守着：别人给那四个文件改一行注释，不应当让 `dev` 的单测变红，它应当让下一次总装的第 22 步失败并点名。单测只在假进程上验证“值变了这一步就失败”，`RealStepTests` 里对真实命令的那一条只断言这一步的结论与“读到的值等不等于钉住的值”一致，**不断言钉住的值仍然成立**。两次总装之间钉住的值可以是过期的，没有东西会提醒，这与门控清单的完整性是同一种取舍（第 7 节）。

各模块的参考摘要（INT-2 一行已经钉在工具里，见上；INT-1、INT-3 两行工具里不固定，只供对照）：

| 模块 | 版本 | 参考值 |
| :--- | :--- | :--- |
| INT-1 | `dev` 上的 `3afc29f`（代码与此前引用的本地分支 `4f24c2e` 逐字节相同，值没有变。更早：`b820c9c` 上 `report_sha256 = 55c98749…03c31`，`hb-full` 的 `score_sha256` 与现在相同；`ea34ef8` 上是 `b9b9c77b…74eac`、`15e1b48b…95013`；`0fd5ca3` 上是 `d70aa11b…9610d`、`22c1b383…54de2`；证据包摘要一直没有变） | `report_sha256 = f5a65b1d…324ae`，`bundle_sha256 = a6675ceb…25936`，`hb-full` 的 `score_sha256 = 613345de…00a65` |
| INT-2 | `dev` 上的 `8e16c9b`（与 PR #63 的头 `353b662` 逐字节相同） | K `ef3e6cd8…93900`，F `7b924636…2f270`，报告 `e7ed2917…d75e8`（钉在 `catalog.INT2_PINNED`，第 22 步核对） |
| INT-3 | `4b694d3` 之后的后续改动（#61：直接调用 INT-2，未作答的行可带自报原因 `status_reason`，样例重新生成）。发布摘要没有变。`dev@4b694d3`（即此前引用的 `914ae11`）上另外三个值是 `freeze_receipt_sha256 = 34978e44…8faf4`、`report_sha256 = 21143cf7…97118`、`tree_sha256 = 300c4a12…95790`；更早的 `493c042`、`d3fd510` 上报告与目录树是 `10c28350…66313`、`d2c84a94…d490f1` | `release_sha256 = 70849a26e20e20b52ee602d013302ede0421b4b7b004da7d9a551c581fbb5528`，`freeze_receipt_sha256 = 92eede02650469c0bec4007b26750c112f6f5d554ec001851990f7a55c74e024`，`report_sha256 = 67d8dba120cbb22bd32fb903b07ab769761a8b662b7664c8e92e06130dd11fb6`，`tree_sha256 = 95f61ff27e13077c64abab77a10e573d1c2bfb910546e4005ec47abd59a1888e`，`file_count = 91`（没有变） |

三行都读自 2026-12-25 在带这次改动的分支上实际运行各模块命令的输出（INT-1 的 `run` 与 `export-inputs`，INT-2 的四条命令，INT-3 的 `run`），由同一个人在同一台机器上读出；都不是验收结果。INT-3 的四个值工具里不固定，`int3.run` 只要求它与 INT-3 自己提交的样例一致（`matches_committed_sample`）。

## 7. 门控测试清单

issue 写的是“补跑本次 6 个 pm-atlas 相关跳过和 1 个符号链接负例”。**这 7 条在 GitHub 上没有逐条列出。** 下面的对应关系是我们的推断，需要维护者确认：它们是 `tests/test_m3_review_fixes.py` 里在 `PM_ATLAS_BIN` 未设置、且本机不能创建符号链接（例如 Windows 未开开发者模式）时被跳过的用例。若维护者指的是别的 7 条，改 `research/assembly/gated_tests.json` 即可，工具不用动。

推断的 6 + 1（分组 `issue62_pm_atlas_6`、`issue62_symlink_1`）：

| # | 测试编号 | 门控 |
| :--- | :--- | :--- |
| 1 | `test_m3_review_fixes.TestM3ClosedDerivationPipeline.test_cli_dispatch_and_ingest_with_derivation_context` | `PM_ATLAS_BIN` |
| 2 | `test_m3_review_fixes.TestDerivationRequiresAtlasProvenance.test_real_pm_atlas_corpus_passes_dispatch_and_ingest` | `PM_ATLAS_BIN` |
| 3 | `test_m3_review_fixes.TestRealLeanV5EndToEnd.test_bound_names_are_not_resolved_as_decls` | `PM_ATLAS_BIN` |
| 4 | `test_m3_review_fixes.TestRealLeanV5EndToEnd.test_cross_slot_edges_into_non_primitive_are_v5_blocked` | `PM_ATLAS_BIN` |
| 5 | `test_m3_review_fixes.TestRealLeanV5EndToEnd.test_notation_alias_qualified_and_short_names_are_non_primitive` | `PM_ATLAS_BIN` |
| 6 | `test_m3_review_fixes.TestRound3Provenance.test_reindex_detects_deleted_entry_and_forged_refs_even_with_recomputed_digest` | `PM_ATLAS_BIN` |
| 7 | `test_m3_review_fixes.TestOutputsAndSecrets.test_dangling_symlink_outputs_rejected` | 符号链接权限 |

同一类门控的其余用例也一并按编号补跑（分组以 `wider_` 开头）：

| 分组 | 测试编号 | 门控 |
| :--- | :--- | :--- |
| `wider_pm_atlas` | `test_m3_cluster_and_flywheel.TestE1RealAtlas.test_real_pm_atlas_corpus_end_to_end` | `PM_ATLAS_BIN` |
| `wider_pm_atlas` | `test_m3_cluster_and_flywheel.TestFullChain.test_full_chain` | `PM_ATLAS_BIN`；另有静默门控 `PM_MATH_CORE_BIN` |
| `wider_pm_atlas` | `test_m1_atlas_and_amplifier.TestM1AtlasAndAmplifier.test_pm_atlas_index_determinism_cache_query_and_eval` | pm-atlas（找不到时该用例报错而不是跳过） |
| `wider_pm_atlas` | `test_m1_atlas_and_amplifier.TestM1AtlasAndAmplifier.test_zero_form_intake_and_route_ir_guards` | 同上 |
| `wider_pm_math_core` | `test_m3_cluster_and_flywheel.TestToolDiscoveryChannelsDE.test_channel_e_real_math_core_receipts` | `PM_MATH_CORE_BIN` |
| `wider_pm_math_core` | `test_math_engine_v2_boundary.MathEngineV2BoundaryTests.test_real_analytic_boundary_suite_when_binary_available` | `PM_MATH_CORE_BIN` |
| `wider_pm_parity_lab` | `test_runner_adapter.RunnerAdapterTests.test_deterministic_real_execution` | `PM_PARITY_LAB_BIN` |
| `wider_symlink` | `test_m2_audit_fixes.TestRouterStatePersistence.test_symlink_state_rejected` | 符号链接权限 |
| `wider_symlink` | `test_m2_audit_fixes.TestRouterStatePersistence.test_lock_file_that_is_directory_or_symlink_fails_closed` | 符号链接权限 |
| `wider_symlink` | `test_m2_audit_fixes.TestRouterStatePersistence.test_symlinked_ancestor_directory_rejected` | 符号链接权限 |
| `wider_symlink` | `test_m3_cluster_and_flywheel.TestAtlasToGraph.test_symlinked_atlas_rejected` | 符号链接权限 |
| `wider_symlink` | `test_m3_cluster_and_flywheel.TestClusterDispatchAndFlywheel.test_symlinked_trap_pack_rejected` | 符号链接权限 |
| `wider_lean` | `test_relation_evidence.LeanTests`、`test_relation_evidence.AdversarialTests`（整类，共 16 条） | 槽位 Lean |
| `wider_other` | `test_math_engine_v2_boundary.MathEngineV2BoundaryTests.test_committed_repro_receipt_integrity_if_present` | 已提交的回执文件（不在时跳过，`committed_file_missing`） |
| `wider_hardlink` | `test_swarm_review_packet.ReviewPacketTests.test_linked_copy_rejected`（#66 合入 `dev` 时新增，不是 INT 模块的用例） | 硬链接（文件系统不支持时跳过） |
| `wider_silent` | `test_phase2_kits_and_ab.Phase2KitsAndAbTests.test_e6_handoff_dry_run_and_real_guard` | 静默门控 `PM_PARITY_LAB_BIN` |
| `wider_silent` | `test_phase3_engines_and_audit.Phase3EnginesAndAuditTests.test_phase3_adapter_dry_run_and_deterministic_exec` | 静默门控 `PM_MATH_CORE_BIN` |
| `wider_silent` | `test_runner_adapter.RunnerAdapterTests.test_math_core_dry_run_and_deterministic_execution` | 静默门控 `PM_MATH_CORE_BIN` |
| `wider_silent` | `test_m2_audit_fixes.TestPR33ReviewFixes.test_out_path_conflicting_with_state_file_is_rejected` | 静默门控：符号链接权限 |
| `int_modules` | INT-1（`dev` 上 `3afc29f`）的 10 条：6 条 Lean、2 条 `PM_ATLAS_BIN`、2 条只在 POSIX 上跑（用带 `#!` 行的脚本充当 pm-atlas，Windows 上跳过）。INT-3（合入后的后续改动）的 6 条：2 条符号链接、2 条符号链接或硬链接、1 条目录权限位加符号链接加硬链接、1 条目录权限位（管理员账户或 Windows 上挡不住，跳过）。带硬链接的那 1 条在 `0.12.0` 之前清单里写的是“目录权限位加符号链接”：它里面 `drop_previous` 遇到硬链接的一段原先直接调用 `os.link`，没有守卫，做不了硬链接的文件系统上是一条报错而不是跳过；现在那一段单独跳过（第 16 节“`0.12.0`”）。INT-3 不再有“要等 INT-2 也在本 SHA 上”的用例：此前这样的两条里，一条（镜像与真实校验逐例对照）随镜像一起删除，另一条（`TestInt2Binding.test_real_ranked_replay_validator_accepts_the_sample_snapshots`）还在，但没有了跳过分支，不再是门控，所以从清单里拿掉了，它照常在第 4 步的全量单测里执行。INT-2（`8e16c9b`）的测试文件没有带门控的用例。另有本单 `test_int4_assembly.RealStepTests` 整类（见 `gated_tests.json`） | Lean、`PM_ATLAS_BIN`、平台、符号链接与硬链接、目录权限位 |
| `wider_pm_atlas` | `#58` 合入后新增 `test_m35_semantic_adapter.TestRealDeclarationWalkthrough`（2 条：`PM_ATLAS_BIN` 与 `PM_ATLAS_BIN+committed_file`）及 `#43` 合入后新增 `test_feedback_run_amplifier.TestAmplifierAdapter.test_real_atlas_demo_closure_dispatch_and_controls`（`module:research.amplifier+PM_ATLAS_BIN`） | `PM_ATLAS_BIN`、已提交报告、模块 |
| `wider_other` | `#43` 合入后新增 `test_feedback_run_amplifier.TestAmplifierAdapter` 其余 15 条 | `module:research.amplifier` |

清单共 62 项，其中 3 项写到类；展开后是 82 条用例（按清单逐条用 unittest 加载数出来的：`LeanTests` 5 条、`AdversarialTests` 11 条、`RealStepTests` 7 条，其余 59 项各 1 条）。合并 `dev@92fc235` 之前是 44 项 64 条：多出的 18 项是 `92fc235` 在 `dev` 上补进清单的（#43 的 16 条、#58 的 2 条，见上表最后两行），合并时原样收下。`dev@92fc235` 自己的清单是 64 项 83 条，比这里多的 2 项是 INT-3 那两条按 INT-2 在不在而跳过的用例：本分支已经把它们拿掉（一条随镜像删除，留着会读成 `ID-NOT-FOUND`；另一条不再是门控）。44 项的来历：对齐 INT-3 合入后的改动之前是 46 项 66 条，少的 2 项就是上表说的 INT-3 那两条。再往前：`0.8.0` 之前是 65 条，多的一条是本单 `RealStepTests` 整类里新增的、对真实测试树跑 `check-catalogue` 的用例；`dev@84fbd75` 上是 45 项 64 条：#66 新增的一条靠硬链接的用例当时不在清单里，本单扫描 `tests/` 的用例因此在 `dev` 上失败，补进来之后是 46 项 65 条）。INT-1 `0fd5ca3`、INT-3 `d3fd510` 那时是 35 项 54 条，INT-1 `ea34ef8`、INT-3 `493c042` 那时是 42 项 61 条，INT-1 `b820c9c`、INT-3 `914ae11` 那时是 43 项 62 条；多出的 10 项是这两个模块后来新增的带门控用例（INT-1 5 条、INT-3 5 条）。INT-3 `914ae11` 新增的是 `test_int3_blind_three_arm.TestArmRejectionAtFreeze.test_evidence_that_cannot_be_listed_is_recorded_as_not_copied`（要建符号链接，建不了时跳过）。INT-1 `4f24c2e` 新增的 2 条都要槽位 Lean，没有 Lean 时跳过：`test_int1_multi_premise.HopByHopTests.test_slot_lean_agrees_on_identifier_characters_and_elides_proof_terms` 与 `test_int1_multi_premise.CommittedArtifactTests.test_no_committed_declaration_has_a_hypothesis_that_its_statement_depends_on`。一条用例有几个条件时，清单的 `gate` 用 `+` 连起来（例如 `symlink+hardlink`）。新增的两种跳过各有原因代码：`platform_not_supported`、`permission_bits_not_enforced`。

**静默门控。** 有些用例缺条件时不跳过，而是改走替身分支或提前返回，unittest 照样报 `ok`。只看“有没有跳过”会把它们当成真实分支已执行。清单里用 `silent_gates` 标出这类条件（三个二进制的环境变量名，或 `symlink`）；条件不满足时，工具把这条用例记 `not_available`（`silent_gate_unmet:<条件>`），不算通过。符号链接权限由 `env.capture` 在输出目录里实测。

**清单是否完整，在总装时核对，不由仓库的单测守着。** 第 11 步在补跑清单里的用例之外，另做一遍静态扫描（`research/assembly/gate_scan.py`）：读被总装的这个检出里 `tests/test_*.py` 的源码，只用 `ast` 解析，不导入、不执行任何测试，也不看本机有没有二进制、Lean 或符号链接权限，所以同一个检出在哪台机器上扫出来的都一样。凡是用例本身、它调用的辅助函数、所在类的装饰器或 `setUp`/`setUpClass` 里出现 `skipTest`/`skipIf`/`skipUnless`、`symlink`/`symlink_to` 或三个二进制的环境变量名的，都算带门控迹象。`0.10.0` 起还顺着三处找（都只限同一个文件）：这个类的基类（一层层往上）的装饰器和 `setUp`/`setUpClass`/`asyncSetUp`；模块的 `setUpModule`（算在这个文件的每一条用例上）；用例或辅助函数引用到的模块级名字（例如 `ATLAS = os.environ.get("PM_ATLAS_BIN")` 之后用 `ATLAS` 判断）。加上这三处之后，对当时真实的 `tests/` 扫描结果逐字相同（`seen_sha256` 没有变），也就是说仓里现有的用例没有一条是靠这三种写法才带门控的；加它们是为了以后有人这样写时看得到。有两种写法不算碰到二进制：文档字符串里提到变量名；只为把变量拿掉的引用（`os.environ.pop("PM_ATLAS_BIN", …)`、`k != "PM_ATLAS_BIN"`）。INT-1 的命令行测试默认把 `PM_ATLAS_BIN` 拿掉，好让结果不随本机装的 pm-atlas 而变；只有显式要求留着本机二进制的调用（`ambient_pm_atlas=True`）才算碰到。拿掉的那一句套在扫描看不懂的条件里时，照旧算门控迹象。这一段前面的规则与 `0.7.0` 及之前写在测试文件里的扫描器相同，只是换了地方；`0.10.0` 加的三处见上。

扫描结果与清单对照，写进报告确定性段的 `steps[tests.gated].outputs.catalogue_scan`（几个计数另在 `totals.gated_catalogue_scan`；第 11 步没有执行时后者是 `null`，Markdown 写“未运行……清单是否完整没有核对”；第 11 步执行了而扫描自己没做成时它同样是 `null`，Markdown 写“没有做成（第 11 步执行了，状态 failed……）”，不写成没有执行）：

| 字段 | 含义 | 有条目时 |
| :--- | :--- | :--- |
| `uncatalogued` | 扫描看到门控迹象、清单里却没有的用例（清单过期）。每条带它的迹象 | 清单不完整 |
| `undeclared_signs` | 清单按编号收了这条用例，但它碰到的二进制或符号链接没有写在 `gate` 或 `silent_gates` 里（静默门控漏标）。会跳过本身不用声明；整类收录的条目没有逐条的 `gate`，不核对 | 清单不完整 |
| `ids_not_found` | 清单里的编号所在的测试文件在这个检出上，文件里却没有这个类名或方法名（改名或删除）。只在这个文件里找名字，方法定义在同一个文件的基类里也算在；测试文件不在的编号不查 | 清单不完整 |
| `unreadable_files` | 读不了或解析不了的测试文件：里面有没有带门控的用例，不知道 | 清单不完整 |
| `stale_exceptions` | 例外清单里对不上的条目（见下） | 只记录、只提示 |
| `ids_without_test_file`（`0.10.0` 起） | 清单里的编号所在的测试文件不在扫描的目录里。读不了的文件算“在”（它已经列在 `unreadable_files`） | `complete` 不变：总装时这样的用例由探针逐条记 `test_not_on_this_sha`，第 11 步因此不会通过。`check-catalogue` 没有探针兜着，有条目时不报完整（见下） |

另有 `complete`（前四份都是空的才是 `true`；它不看有没有扫描到文件，一个测试文件都没有的目录上也是 `true`，Markdown 在这种情况下注明“这个‘完整’是空的”）、`files_scanned`、`files_excluded`、`gated_tests_seen`、`catalogue_entries`、`exceptions`（三份例外各几条）和 `seen_sha256`（扫描看到的全部用例及其迹象的摘要）。列表都按编号或文件名排序，不含路径。两份报告的扫描结果不同，`compare` 会在这些字段上报不一致；两边缺的是同一批时字段一致，但第 11 步两边都是 `failed`，结论是 `match_with_gaps`，不是 `match`。

- 清单不完整（`complete = false`）时，第 11 步 `failed`，原因代码 `gated_catalogue_incomplete:<条数>`，**即使清单里的用例全部执行并通过**：清单外的带门控用例，真实分支跑没跑，这一步没有逐条核对过。`run` 因此以退出码 1 结束；判定里有 `step_failed:tests.gated`（负面事实），不完整的每一条另外点名（第 13 节）。
- 清单里的用例本身有失败时，这一步的原因代码仍是 `tests_failed:<数>`（例如编号找不到，那一条是 `test_id_not_found`）；扫描结果照样写在输出里，判定照样逐条点名。`ids_not_found` 是静态的预检，逐条的结论仍以探针为准。
- 清单不完整、清单里的用例又有没跑的：原因代码是 `gated_catalogue_incomplete:<条数>`（失败压过“没跑”），没跑的逐条在 `outputs.tests` 里。

**例外是数据，写在 `gated_tests.json` 的 `scan_exceptions` 里，逐条带理由**（此前写死在测试文件里）。三份：`excluded_files` 是不扫描的测试文件，现在只有本单自己的 `test_int4_assembly.py`（它的门控只在 `RealStepTests`，清单里按整类收录；其余用例用假进程和写在字符串里的样本，源码里的变量名与 `symlink` 字样不是门控）；`seen_but_not_gated` 是扫描看得到迹象但不是门控的用例，现在四条（三条自己把环境变量改掉来测解析逻辑，或只把二进制当占位参数；一条是 INT-1 专测“默认不读本机的 pm-atlas”的用例）。`0.10.0` 起这类条目可以写 `signs`（三个二进制的变量名、`skip`、`symlink` 里的若干项），只豁免列出的那几项：这条用例后来多出别的迹象（加了一句跳过，或开始建符号链接），多出的照样按清单外的带门控用例报出来。不写 `signs` 的条目照旧整条豁免；本单的四条都写了，豁免的都只是 `PM_ATLAS_BIN`。`stand_in_binary` 是已经按别的门控收在清单里、所碰的二进制变量指向用例自带替身脚本的用例，现在一条（INT-1 的，按平台门控收录），`signs` 写明豁免的是哪一项。没有理由、写得不成形的例外是错误，不当成“没有例外”：第 11 步 `failed`（`output_unparseable`），`check-catalogue` 以 2 退出。

**对不上的例外只提示，不让这一步失败。** 例外清单里的条目对不上时（它点名的用例所在的文件在，扫描在这个编号上却看不到迹象：改名、删除，或不再碰门控；`stand_in_binary` 或 `seen_but_not_gated` 写明豁免的迹象已经看不到；或 `stand_in_binary` 点名的编号清单里没有按编号收录），报告在 `stale_exceptions` 里逐条记下，Markdown 的“门控测试”一节和 `check-catalogue` 逐条打印，第 11 步的状态不变，判定也不把它算作阻塞项。测试文件不在本检出上的例外不算对不上。这样定的理由：

1. 例外按编号逐条匹配。对不上的条目在这个检出上豁免不了任何用例，所以“扫描看到的带门控用例都在清单里”对这个 SHA 照样成立；把它记成失败，等于对被总装的代码说了一句不属实的话，四个场次还会因此 `no_go`。
2. 让它失败会把这次拆掉的耦合原样装回来：别人给一条本来就不是门控的用例改个名，总装就失败，而要改的只是本单的一份 JSON。
3. 它留下的风险是：以后有人用同一个编号新写一条真带门控的用例，会被这条旧例外放过。这个风险不是过期才有的：例外按编号、不按内容，没过期的例外在用例改了内容之后同样会放过它。守这一类的是复核人看例外清单里每条的理由，以及缺条件的环境里第 4 步的 `uncatalogued_skips`（只有真跳过时才看得到）。
4. 只提示不等于看不见：它在确定性段里，两份报告在这里不同，`compare` 报不一致。清单的维护者看到之后把条目删掉或改正。

**`check-catalogue`：给清单维护者的静态检查。**

```sh
python3 -m research.assembly.cli check-catalogue [--tests-dir 目录] [--catalogue 文件] [--json]
```

它做的就是第 11 步里的那一遍扫描，不执行任何测试，不启动子进程，不写报告（在作者的机器上约一秒）。默认对着本检出的 `tests/` 和 `research/assembly/gated_tests.json`；逐条打印上表的几份清单（`UNCATALOGUED`、`UNDECLARED`、`ID-NOT-FOUND`、`UNREADABLE`、`NO-TEST-FILE`、`STALE-EXCEPTION`）和一行结论，`--json` 打印与报告里 `outputs.catalogue_scan` 同形的 JSON。给了 `--tests-dir` 时，文字输出的第一行写明扫描的是哪个目录（`tests dir: …`，原样照抄命令行）；扫描结果里的 `scanned` 固定写 `tests/test_*.py`，指“测试目录下的 `test_*.py`”，JSON 里不含路径。退出码：`0` 清单完整，`1` 不完整，`2` 用法错误，或测试目录、清单文件不可用。对不上的例外只打印，不影响退出码。别的模块新增、改名或删除带门控的用例之后，先跑它，把清单改到退出码 0，再总装。

`0.10.0` 起，退出码 0 另有两个条件，因为这条命令只做扫描，没有探针兜着：确实扫描到了测试文件；清单里每个编号所在的测试文件都在扫描的目录里。此前把 `--tests-dir` 指到一个空目录或不相干的目录，它打印 `VERDICT complete` 并以 0 退出（没有东西可对，四份清单自然是空的）。现在这两种情况退出码都是 1，结论行写明是“一个测试文件都没有扫描到”还是“清单里有 N 个编号所在的测试文件不在扫描的目录里”（后一种逐条打印 `NO-TEST-FILE`）。`--json` 里对应的是：退出码 0 当且仅当 `complete` 为真、`files_scanned` 大于 0、`ids_without_test_file` 为空。`run` 里第 11 步的状态和 `complete` 的含义没有变。

**为什么不放在单测里。** `0.7.0` 及之前，这项检查是 `tests/test_int4_assembly.py` 里的一条用例，对着仓库里所有测试文件断言；旁边另一条断言清单里的编号都在测试文件里。于是任何人在任何测试文件里新增一条会跳过的用例，或者给清单里的一条用例改名，整个仓库的单测就变红，直到有人来改本单的清单；合入前的预演里遇到过两次，`dev@84fbd75` 上又遇到一次（第 16 节）。清单是否完整是“这一次总装核对了哪些带门控的用例”的性质，应当由总装对着被总装的 SHA 回答。现在单测只在合成的测试树上验证扫描、第 11 步、报告、对齐、判定和 `check-catalogue` 的行为，另核对清单文件自己的形状（分组、推断的 6 + 1、编号不重复、例外带理由）；它们不读别人的测试文件。`RealStepTests` 里有一条对真实的 `tests/` 跑 `check-catalogue`，只核对命令跑得通、两遍输出相同、退出码与打印的结论一致，**不断言清单完整**。

**扫描看不到的，逐条列在这里。** 所以第 4 步的 `uncatalogued_skips` 检查照旧保留；它只在缺条件的环境里、用例真的跳过时才看得到，不跳过的（下面第 1、2 条）它也看不到。

1. **不跳过的 Lean 门控。** 扫描认的迹象里没有 Lean。缺 Lean 时会跳过的用例靠 `skip` 被看到；缺 Lean 时不跳过、改走别的分支或提前返回的用例（例如 `if not shutil.which("lean"): return`），扫描看不到，unittest 报 `ok`，第 4 步也看不到。清单的 `silent_gates` 只收三个二进制的变量名和 `symlink`，没有 Lean 这一项。现在仓里有没有这样的用例，本单没有逐条读过。
2. **别的文件里的基类、混入类和辅助函数。** `0.10.0` 只顺着同一个文件里的基类和模块级名字找。基类或辅助函数是从别的文件导入的（`from tests.helpers import Base`），它们里面的跳过、二进制、符号链接，扫描看不到。
3. **继承来的测试方法不按子类展开。** 基类里定义的 `test_*` 方法只记在基类名下；子类继承它而自己另有装饰器或 `setUp` 时，“子类.方法”这个编号扫描不会给出。
4. **按名字匹配，不按对象。** 同名的辅助函数、同名的类（同一个文件里定义两次、局部重新绑定）会被当成同一个；通过 `getattr`、字典、别名间接拿到的环境变量或 `os.symlink` 看不到。
5. **硬链接、目录权限位、平台这类没有固定写法的条件**，只有用例会 `skipTest` 时才被看到（看到的是 `skip`，不是条件本身）。
6. **本单自己的测试文件整个不扫描**（`excluded_files`）。它的门控只在 `RealStepTests`，清单里按整类收录；这个文件里别的类以后若真带了门控，扫描不会发现，要靠复核人看。`RealStepTests` 里的几条用例跑真实的 INT-2、INT-3 命令，所以这两个模块的行为变了时它们会失败：这是有意的（它们测的就是“真实的步骤还过不过”），但它们因此不是只测本单代码的用例。这个类在门控清单里按整类收录，**但不是每一条都会在缺二进制或 Lean 时跳过**。7 条里，要 pm-atlas 的 3 条和要槽位 Lean 的 1 条在缺它们时跳过；另外 3 条不要二进制也不要 Lean：`test_real_int3_run_and_custody_verify`（跑真实的 `int3.run` 与 `int3.verify_custody`）和对真实的 `tests/` 跑 `check-catalogue` 的那一条在任何环境里都执行，`test_real_int2_freeze_before_score`（跑真实的 INT-2 五步，断言里有 INT-2 拒绝时的那句报错）只要解释器是 3.10 及以上就执行。所以 INT-2 改了拒绝时的报错文字、退出码，或者 INT-3 改了 `run` / `verify` 的输出字段，**普通的 `dev` 单测就会变红**，不用等到总装。2026-12-25 在没有二进制、没有 Lean 的环境里核对过：Python 3.9.25 下 7 条里跳过 5 条，执行并通过的是 INT-3 那一条和 `check-catalogue` 那一条；Python 3.13.18 下跳过 4 条，INT-2 那一条也执行并通过。
7. **例外按编号，不按内容。** `seen_but_not_gated` 写了 `signs` 之后，被豁免的用例多出别的迹象会被报出来；但同一种迹象的含义变了（占位参数变成真依赖二进制）仍然看不出来。`stand_in_binary` 同理。对不上的例外只提示、不改退出码（上面四条理由）；`excluded_files` 里点名的文件不在时，连提示也没有。

规则：

- 每条用例单独记录 unittest 结果（`ok`、`skipped`、`failure`、`error`、`not_found`、`id_not_found`）、状态和原因代码。凡是没有 `ok` 的用例，原文（跳过原因或报错信息）保存在报告的 `local` 段，并写进 Markdown“门控测试”一节的“原文”列。
- 用例所在的测试文件不在本 SHA 上，记 `not_available`（`test_not_on_this_sha`），不算通过。
- INT-3 的测试文件（`test_int3_blind_three_arm`，固定在 `catalog.INT2_DEPENDENT_TEST_MODULES`）在导入时就要 INT-2。INT-2 不在本 SHA 上时，探针对这个文件里的每条用例都报同一句 `ModuleNotFoundError: research.ranked_replay`；这是缺前置模块，对应用例记 `not_available`（`module_not_on_this_sha:research.ranked_replay`），不记失败，矩阵里那一行也不退回 INT-3。只认这一句原文、只认这个测试文件、只在 `modules_present` 写着 INT-2 不在时认；INT-2 在而仍然导入不了、别的导入错误、别的测试文件，照旧是 `failed`。第 4 步的全量单测在这样的 SHA 上照旧失败（那个测试文件导入不了），这一条不替它遮掩。
- 测试文件在、但清单里的类名或方法名找不到（多半是改了名），记 `failed`（`test_id_not_found`）：这是清单过期，不能当作“模块未合入”略过。
- `test_m1_atlas_and_amplifier` 的两条在找不到 pm-atlas 时是报错（`FileNotFoundError`），不是跳过。只有在 `PM_ATLAS_BIN` 确实未设置且报错信息是找不到二进制时，才记 `not_available`（`binary_missing:PM_ATLAS_BIN`）；其它报错一律 `failed`。
- 第 4 步的全量测试会另外列出所有被跳过的用例（按编号，一条用例跳过几次都只列一次；`setUpClass` 里的跳过按 `<模块>.<类>.setUpClass` 列）。其中不在本清单里的，报告在 `totals.uncatalogued_skips` 单列，判定时算缺项；应当把它们补进清单。
- 报告的 `totals.gated_tests` 同时给出执行数、跳过数、不可用数，并把推断的 6 + 1 单独汇总。这几个数都按用例算：一条用例一条，合计等于清单展开出来的条数（第 6 节表后“关于第 4、11、25 步的跳过”）。
- 报告的 `totals.gated_catalogue_scan` 给出清单完整性扫描的结论与各份清单的条数；逐条在第 11 步的 `outputs.catalogue_scan`，Markdown 的“合计”一节有一行，“门控测试”一节逐条列出。
- #66 的硬链接用例在文件系统不支持硬链接时跳过，原因代码 `hardlink_not_supported`。它的跳过原文后面跟着操作系统的报错和临时路径，所以这个关键词排在最前，路径里碰巧有“Lean”“pm-atlas”这类字样时不会被认成缺 Lean 或缺二进制。INT-3 那几条“不能创建符号链接或硬链接”的跳过仍记 `symlink_not_permitted`；INT-3 只说“不能创建硬链接”的那一段（`0.12.0` 起）记 `hardlink_not_supported`。同一条用例里硬链接一段、符号链接一段各跳过一次时，原因代码是 `skip_reasons_differ:hardlink_not_supported+symlink_not_permitted`。

## 8. 23 例 115 候选的复跑与共同样本

第 7 步的期望值（`levels.E1_real_atlas`，字段名以 `dev@dfa9ed8` 为准）：

| 字段 | 期望 |
| :--- | :--- |
| `seed` | `20261221` |
| `measurement_status` | `not_measured` |
| `not_measured_reason` | `v4_blocked_missing_trusted_relation` |
| `eligible_chains` / `total_cases` | `23` / `23` |
| `evaluable_cases` | `0` |
| `diagnostics.bridge_candidates_total` | `115` |
| `diagnostics.bridge_candidates_blocked` | `115` |
| `diagnostics.bridge_candidates_scorable` | `0` |
| `diagnostics.rebuilt_top1_evaluable` / `diagnostics.rebuilt_any_evaluable` | `0` / `0` |
| `diagnostics.full_reconstruction_candidates` | `0` |
| `rejected_chains` | `{"unsolvable_in_universe": 1}` |
| `reconstruction_rate_top1` | `null`（不可测，不是 0） |
| `graph_sha256` | `cfd32dced23a526c7a69dfada552b98388a0f1fdebb16fd04ca161752e578cca`（默认排除 `PrimitiveBridgeSample.lean` 后的图，43 节点 58 条边） |
| `tokens_used_actual` | `0`（放大器离线回放自己写的字段：这次回放没有调用模型。不是“实测用量为 0”，也不是本工具量出来的） |

另外记录但不固定：`report_sha256`（`dev@dfa9ed8` 上实测 `1304e753f213bc4be0f981ffc9d0db832620dce1dbf252fb3a31cca0993dfd98`，只有 `runtime` 里的耗时不进摘要）与 `pipeline_integrity_passed`。两人的这两个值应当相同。

与 #41/#42 试测记录（基线 `be00a46`）的两处差别，执行时不要照抄旧记录：

- 旧记录把“50 节点 66 条边”与 `graph_sha256 = cfd32d…` 写在一起。实测（`dfa9ed8` 与 `be00a46` 都是）不带排除的 `atlas-to-graph` 给出 50/66 与 `661b3cfe…`；`cfd32d…` 是 E1 默认排除一个文件之后的图，43/58，也就是冻结候选集里记的那个。
- 旧记录的字段名 `not_measured_reason = v4_structurally_blocked_unspecified_relation`、`blocked_candidates`、`rebuilt_top1`、`rebuilt_in_candidates` 在 `dfa9ed8` 上已改为上表的名字。

这一行的结论仍然是**不可测**：115 个候选全部被 V4 拦截，可计分 0，重建 0。不得写成 0 分，也不得剔除后另算。

**集合变化时的共同样本。** 第 8 步用现有的 `export_candidates` 在当前 SHA 重新导出候选，再与冻结集比较。`candidates_sha256` 把提交号算了进去，换 SHA 必然不同，所以比较的是去掉提交号之后的内容：

- 逐例按 `(case_index, hidden, goal)`、逐候选按 `candidate_id` 加全部字段比较。
- 完全相同：`identical_to_frozen = true`，该步 `passed`。
- 有任何不同：该步 `failed`（`candidate_set_changed`），报告给出共同样本（两边逐字段相同的例数与候选数）和每一类差异，各自列出编号：只在冻结集里的（`only_in_frozen`）、只在新集里的（`only_in_regenerated`）、编号相同但内容或所属的例变了的（`changed_candidates`）、例头变了的（`changed_case_headers`）、候选相同但先后变了的例（`reordered_cases`）、重复出现的例号与候选号（`duplicate_case_indexes`、`duplicate_candidate_ids`）、其余有差异的顶层字段（`other_field_differences`）。
- 候选在例里的先后就是名次，所以顺序变了的例不进共同样本；例号重复或含有重复候选号的例也不进。
- 后续凡引用 23/115 的结论，都要同时报原分母和共同样本上的数，不得只报其一。

`export_candidates` 要求 `research/` 没有未提交改动，且 HEAD 等于传入的提交号；不满足时该步记 `not_available`（`checkout_dirty:research`）。

## 9. 公开样例矩阵

七类情形，每类至少一行。每行有预期、实际、提供它的模块与样例编号，以及偏离时退回的责任模块。实际值只取各模块自己的输出或它们自己的测试结果，本单不重新实现任何判定。

- 来源是 INT-1 报告或 #49 核验结果的行，直接比较类别与原因代码。
- 来源是测试的行，预期是“该测试执行并通过”；测试里的断言即该模块对这类情形的预期，下表“预期”一列转述它。测试没跑到的行记 `not_available`。
- 极性为“正”的行必须能计分并被接受；极性为“负”的行不得晋升。正例不可计分记 `positive_not_scored`，假例被接受记 `false_case_promoted`，两者都退回责任模块。

| 类 | 行 | 极性 | 预期 | 来源 | 退回 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 公开阳性 | `int1:hb-full` | 正 | `accepted` / `e1_full_reconstruction` | INT-1 校准行（第 12 步） | INT-1 #59 |
| 公开阳性 | `re:k3-after-evidence` | 正 | `supported` / `kernel_checked`（内核证据，不等于 E1 重建） | 第 10 步 | #45 关系补证 |
| 公开阳性 | `int2:test_positive` | 正 | 命中，实验三项为充分、有来源、非重述 | `test_ranked_replay.RankedReplayTests.test_positive` | INT-2 #60 |
| 公开阳性 | `blind56:synthetic-correct` | 正 | 合成样例 `syn-001` 判 `correct` / `full_match` | `test_blind_set_36.TestFreezeScoreVerify.test_example_verdicts_are_distinguished` | #36 盲测工具 |
| 漏前提 | `int1:hb-omit-a`、`int1:hb-omit-b` | 负 | `rejected` / `e1_partial_premise_match`，点名缺的前提 | INT-1 校准行 | INT-1 #59 |
| 漏前提 | `re:k3-premise-deleted` | 负 | `insufficient` / `open_premises` | 第 10 步 | #45 关系补证 |
| 漏前提 | `int2:test_missing_premise_is_a_measured_miss` | 负 | `zero_hit`，重建状态 `partial_premise_match` | 同名测试 | INT-2 #60 |
| 重述 | `int2:test_target_restatement`、`int2:test_reverse_chain` | 负 | 原因 `reformulation`，不计命中 | 同名测试 | INT-2 #60 |
| 重述 | `int1:hb-cycle-goal-restated` | 负 | `rejected` / `policy_goal_restated_as_evidence` | INT-1 校准行 | INT-1 #59 |
| 重述 | `re:k3-goal-as-evidence` | 负 | `conflict` / `goal_restated_as_evidence` | 第 10 步 | #45 关系补证 |
| 全收 | `int2:test_accept_all_false_accepts_on_negative_controls` | 负 | 4 道公开负控全部 `false_accept`，命中 0 | 同名测试 | INT-2 #60 |
| 全收 | `blind56:synthetic-false-accept` | 负 | 负例 `syn-003` 上答“可推出”判 `false_accept` | 同一条 #36 测试（它在一个用例里同时断言这两种情形） | #36 盲测工具 |
| 空答 | `int2:test_empty_timeout_unmeasurable` | 负 | 状态保持 `empty`，无命中名次，分母不变 | 同名测试 | INT-2 #60 |
| 空答 | `int3:test_empty_answer_is_zero_hit_not_unmeasurable` | 负 | `zero_hit`，不是不可测，留在固定分母 | `test_int3_blind_three_arm.TestUsageAndOutcomes` 下同名测试 | INT-3 #61 |
| 缺证据 | `int1:hb-no-evidence`、`int1:hb-recheck-missing` | 负 | `unknown` / `evidence_missing`、`unknown` / `fixed_source_recheck_missing` | INT-1 校准行 | INT-1 #59 |
| 缺证据 | `re:k3-before-evidence` | 负 | `insufficient` / `open_premises` | 第 10 步 | #45 关系补证 |
| 缺证据 | `int2:test_missing_evidence_and_unknown_path`、`int2:test_no_evidence_in_key` | 负 | `missing_evidence`，不计命中 | 同名测试 | INT-2 #60 |
| 跨槽错配 | `int1:hb-wrong-slot` | 负 | `rejected` / `policy_slot_mismatch` | INT-1 校准行 | INT-1 #59 |
| 跨槽错配 | `re:k3-wrong-slot` | 负 | `conflict` / `slot_mismatch` | 第 10 步 | #45 关系补证 |
| 跨槽错配 | `int2:test_cross_slot_or_unavailable_source` | 负 | `verification_pending`，不计命中 | 同名测试 | INT-2 #60 |
| 跨槽错配 | `amplifier:v5-cross-slot` | 负 | 跨槽边被 V5 拦截 | `test_m3_review_fixes.TestRealLeanV5EndToEnd.test_cross_slot_edges_into_non_primitive_are_v5_blocked` | #34 放大器 |

说明：

- `re:` 开头的行今天在 `dev` 上就能跑（需要槽位 Lean）。它们是关系补证层的证据判定，不经过正式 E1 计分入口；正式入口上的同类情形由 `int1:` 行提供。
- INT-1 的正例 `hb-full` 是保管方照抄隐藏引理的预置阳性（`counts_as_search_success = false`），不是搜索找到的，不计入任何增益。
- INT-2、INT-3、#36 的行全部来自公开合成题，不是真实题成绩。
- 矩阵的“实际”一列读出的是各模块自己的结论。这里核对的是“公开样例上每条路径都走得通且结果与预期一致”，不是对这些模块的再次判分。
- 取不到实际值的行带两个原因代码：本行的（例如 `dependency_not_passed:int1.run`、`test_not_on_this_sha`、`python_too_old`）和供给步骤的（例如 `module_not_on_this_sha:research.multi_premise`、`lean_unavailable`）。
- 供数步骤自己 `failed`（例如 INT-1 的校准自检不过、k3 的结果摘要与固定值不符）时，矩阵仍然读它留下的输出：偏离的行有预期、实际和退回对象，不会因为整步失败而变成“取不到”。供数步骤根本没有现场执行（缺模块、缺 Lean）时才取不到。
- 来源是测试的行只能读到“该测试通过或没通过”。负例的测试失败时偏离类型记 `unexpected_outcome`，正例的记 `positive_not_scored`，不再细分；按类别细分只对 `int1:` 与 `re:` 这两类直接读类别的行有效。
- INT-2 的测试在低于 3.10 的解释器上一导入就报错。这是解释器的原因，对应的行记 `not_available`（`python_too_old`），不退回 INT-2；够新的解释器上同样的报错是失败，照常退回。
- INT-2 不在本 SHA 上时，INT-3 的测试文件导入不了（第 7 节的规则）。`int3:` 那一行记 `not_available`（`module_not_on_this_sha:research.ranked_replay`），不退回 INT-3；INT-2 在而同样报错是失败，照常退回。

## 10. “排名先冻结”需要的证据

1. 命令顺序：`int2.prepare` → `int2.freeze` → `int2.score` → `int2.verify`，报告按执行顺序列出四步及各自的退出码。
2. 冻结摘要 F 在计分之前产生，由总装工具保存并作为 `--expected-sha256` 传入；报告的 `int2.freeze` 输出里有 F，`int2.score` 的命令行里有同一个值。
3. 反例：`int2.score_without_freeze_pin` 用错误的冻结摘要调用同一条计分命令，必须被 INT-2 以既定方式拒绝（退出码 1，标准错误含 `changed freeze or custodian key`）且不写报告。命令因为别的原因失败（参数写错、崩溃）不算拒绝，本步记 `failed`（`refusal_not_recognised`）。INT-2 若改了拒绝方式，先改 `catalog.INT2_REFUSAL` 并复核，再执行。K、F 与报告摘要另与钉住的三个值核对（第 6 节第 22 步）；那只说明这次读到的还是 INT-2 的 README 公布的那三个值，不是排名先冻结的证据。
4. 冻结步骤的命令行里没有 `--key`，即冻结端不读保管方答案。
5. INT-3 一侧：`int3.run` 输出的 `freeze_receipt_sha256` 在 `int3.verify_custody` 中作为外部留存摘要传入并通过，报告记下 `anchored`、两个锚各自的状态、执行的检查数与跳过的检查及原因。`int3.run` 自己内部那次复算的锚来源是 `same_process_one_command_run`（同一进程刚算出的值），报告照此转录；它只说明核对这条线是通的。报告还记下 INT-3 报出的结构校验标签（只有 `research.ranked_replay.freeze` 这一个值：INT-3 直接调用 INT-2，没有自带的第二套），并转录 INT-3 写在运行目录里的环境记录。工具固定核对的只是这个标签：它是 INT-3 自己报的，**不是 INT-2 的校验被调用过的证明**。真的调用了几次只写在环境记录里，而环境记录是 INT-3 自报的，不进任何摘要，不是证据；所以“INT-3 确实调用了 INT-2 的校验”这件事，本工具没有证据，上面几条也都不依赖它。环境记录与标签对不上、没有记到调用或读不到时，Markdown 报告用“留意”点出来，任何一步的状态都不因此改变。 INT-2 不在本 SHA 上时 INT-3 的两步不执行（`not_available`，`module_not_on_this_sha:research.ranked_replay`），这一条就没有证据，报告照实写“没有执行”。
6. 局限如实写明：单机上没有访问隔离和可信时间戳，以上只证明流程与摘要绑定，不证明真实隔离。真实隔离属于 #36 的独立保管。

## 11. 候选 ID 证据链

用一条公开样例从抽取串到评分和复算。样例是 INT-1 的 `hb-full`（Heath-Brown k = 3 恒等式，两条前提 `h_lam_zeta`、`h_trunc`）。`chain.candidate` 逐跳核对下列摘要。每一跳里参与比较的摘要都必须是 64 位十六进制且彼此相等；某个模块输出里缺了摘要（`null`）时，这一跳是断的，不会因为“两边都缺”而算接上：

| 跳 | 内容 | 取自 | 核对 |
| :--- | :--- | :--- | :--- |
| 1 抽取 | 用 pm-atlas 重新索引槽位根目录 | `int1.atlas_check` | 重新索引的 `atlas_entries_sha256` 等于样例声称的值，也等于 `atlas.index` 的值 |
| 2 语义记录 | #58 公开样例转成的固定源记录 | `int1.run` 报告的 `inputs.semantic_record.record_sha256` | 等于计分结果里的 `receipts.semantic_record_sha256` |
| 3 候选 | 候选记录 `hb-full` | 计分结果的 `receipts.candidate_sha256` | 第 12 步与第 16 步给出同一个值 |
| 4 固定源复核 | 现场复核回执 | `int1.recheck` 的 `receipt_sha256` | 等于第 12、16 步的 `receipts.source_recheck_sha256`，也等于导出清单里这条候选的 `recheck_receipt_sha256`；内核导出取自现场；回执状态是 `required_checks_passed` 或 `passed`，并且 INT-1 在计分、导出清单、重放计分里转述的回执状态与它是同一个词（四处一并记下） |
| 5 内核证据 | 证据包与该条补证结果 | `int1.run` 的 `bundle_sha256`、`receipts.evidence_sha256` | 现场证据包与已提交证据包一致；第 12 步与第 16 步的 `evidence_sha256` 相同 |
| 6 计分与复算 | `final_class` 与 `score_sha256` | `int1.run` 的逐候选计分、`int1.export_inputs` 的期望值、`int1.score_replay` 的重放结果 | 三处 `score_sha256` 相同，`final_class = accepted` |

缺 Lean 时第 4、5 跳不是现场所得，缺 pm-atlas 时第 1 跳未运行；这两种情况下整条链记 `not_available`，原因代码写明是哪个供数步骤没通过。供数步骤都通过而某一跳对不上时记 `failed`（`chain_broken:<跳>`），报告列出六跳各自的摘要和是否相接。

第 4 跳比较回执摘要，要求内核导出取自现场，并记下回执的状态。同一份回执的状态，INT-1 在四处各说了一遍（现场回执、`hb-full` 的计分、导出清单的 `expected_recheck_status`、重放计分），第 15、16 步只转录后三处；有一处与现场回执不同或缺失，这一跳就不相接。INT-1 从 `ea34ef8` 起，回执不再把“必过项全过”写成整体通过：`dfa9ed8` 加 INT-1 `4f24c2e` 上（回执与 `ea34ef8`、`b820c9c` 上的是同一份，摘要没有变），回执的状态是 `required_checks_passed`，回执自己列出已执行 7 项、未执行 2 项。未执行的两项是 `atlas_entries_binding = not_run`（回执本身不带 pm-atlas 的重新索引；有 pm-atlas 时 INT-1 的命令每次现场核对并在自己的输出里报告，本工具另由第 13 步 `int1.atlas_check` 执行，即第 1 跳）和 `upstream_recheck_from_source = not_available`（#58 未合入，对应 INT-1 自报的 `depends_on_unmerged_pr58`）。只要回执有未执行项，INT-1 就多报一条未过项 `fixed_source_recheck_not_fully_executed`，它和别的未过项一样进入判定（第 13 节）。此前在 INT-1 `0fd5ca3` 上，同样这两项没有执行，回执却写整体 `status = passed`；那是旧版本的读数，现在这样的回执会让第 14 步 `failed`。报告在证据链表格下面把回执状态、INT-1 列出的已执行与未执行项、工具逐项读到的条数与通过数、本次运行另外核对了什么并列写出，不把没有执行的项读成通过。

`hb-full` 是保管方照抄隐藏引理的预置阳性（`counts_as_search_success = false`）。这条链证明的是同一条候选在各环节留下的摘要逐跳相接，不是搜索成功，也不计入任何增益。

## 12. 独立复跑

由第二个人执行。目的只有一个：在另一套环境里得到相同的确定性字段。

1. 干净环境：全新克隆，检出与总装负责人相同的 `dev` SHA，`origin/dev` 也在这个 SHA 上；不复用对方的输出目录、构建产物、`__pycache__` 或环境变量；`PYTHONPATH` 不指向别的检出（指了的话 `run` 拒绝执行，第 3 节）。
2. 自己构建三个二进制（第 4 节），自己装槽位 Lean（第 5 节）。
3. 运行并把 `assembly-report.json` 原样交回，同时把运行结束时打印的 `report_sha256` 另行告诉维护者（维护者确认门禁时要用）：

   ```sh
   python3 -m research.assembly.cli run --out-dir <新目录> --role rerunner
   ```

4. 总装负责人对齐两份报告：

   ```sh
   python3 -m research.assembly.cli compare --a <总装报告> --b <复跑报告> --out comparison.json
   ```

`compare` 的规则：

- 先各自重算 `deterministic_sha256` 与 `report_sha256`，对不上的报告直接拒收（退出码 2）。把一份报告复制一份、只改 `role`，或把别人的二进制散列贴进自己的报告，都会在这里被拒收。
- 逐字段比较两份 `deterministic` 段，打印每一处不同（字段路径、两边的值）。取值按规范 JSON 比较，`true` 与 `1`、`0` 与 `false` 算不同。
- 结论是 `match` 还要求两边的 `deterministic_sha256` 相等。逐字段看不出差别而摘要不同（例如步骤的先后不同）时，结论是 `mismatch`，不一致处标为 `deterministic_sha256`。
- 任何一边有非 `passed` 的步骤时：两边的状态与原因代码相同，结论是 `match_with_gaps`，并逐条列出这些缺口；不同则是 `mismatch`。`match_with_gaps` 不能当作完整复跑。
- 两份报告的角色不是一份 `assembler`、一份 `rerunner` 时，照常比较，但结论里标明 `independent_pair_claimed = false`，不构成独立复跑。
- 两份报告本机段的逐步耗时完全相同时，判为同一次运行的副本（`same_run_suspected = true`），同样标明不构成独立复跑。
- 二进制散列默认只并排列出，不影响结论。双方确实用了同一份二进制时加 `--same-binaries`，此时散列不同也算不一致。
- 操作系统与 Python 版本只并排列出。
- 退出码：`0` 没有不一致（`match`，也包括 `match_with_gaps`，结论行会写明有缺口）；`1` 有不一致；`2` 输入不可用。退出码只说明字段是否一致，不说明复跑是否完整，也不说明这是不是独立复跑；这两点看结论行和 `NOTE` 行，或交给 `decide`。

`compare` 证明不了的事：

- 两份报告出自两个人。`role` 是运行者自己给的，报告没有签名；`report_sha256` 任何人都能重算。同一次运行的副本能被发现（耗时相同），但本机段不在摘要里，刻意伪造仍然做得到；同一个人老老实实跑两遍、第二遍加 `--role rerunner`，工具完全分辨不出来。
- 所以独立性只由人工门禁担保：维护者确认两份报告出自两个人之后，把那份复跑报告的 `report_sha256` 写进门禁文件；`decide` 只认这一份（第 13 节）。
- 还有一处局限：`report_sha256` 不含耗时。两次运行如果角色、确定性段和二进制散列都相同，摘要也相同，门禁文件里登记的摘要对两者都成立。各自构建二进制的两个人，散列通常不同。

需要对齐的确定性字段：

| 字段 | 位置 |
| :--- | :--- |
| HEAD SHA、工作树是否干净、基线引用与它解析出的提交、HEAD 是否在基线上 | `git` |
| 槽位与 Lean 版本、`slot.json` 与槽位内各文件散列、冻结候选集散列 | `source` |
| Lean 与三个二进制是否可用、能否创建符号链接 | `lean`、`binaries_present`、`symlinks_permitted` |
| 三个模块是否在本检出里、子进程是否只从本检出导入 `research` | `modules_present`、`child_imports` |
| 每步的命令行（占位符形式）、状态、原因代码、退出码 | `steps[]` |
| 干跑的 `verdict`、`config_sha256`、`result_sha256` | `selfcheck.runner_dry_run` |
| 全量测试的用例数、跳过次数、被跳过的用例数、一次都没跳过的用例数、失败数、错误数、被跳过的用例编号 | `selfcheck.unittest` |
| 图谱的文件数、声明数、`generator`、`entries_sha256` | `atlas.index` |
| 图的节点数、边数、`graph_sha256` | `atlas.graph` |
| 第 8 节的 23/115 字段与 `report_sha256` | `replay.real_atlas` |
| 重新导出的候选集内容摘要、是否与冻结集相同、共同样本 | `candidates.compare` |
| 语料对照的 `report_sha256` 与各项计数 | `relation_evidence.corpus` |
| k3 核验的 `result_sha256`、逐条查询的结论与原因 | `relation_evidence.k3` |
| 逐条门控测试的结果、状态、原因代码 | `tests.gated` |
| INT-1 的证据包、报告、回执、计分摘要与未过项清单；回执的状态、INT-1 列出的已执行与未执行项、工具逐项读到的条数；INT-1 输出的 `fixed_source_recheck` | `int1.*`、`chain.candidate` |
| INT-2 的 K、F、报告摘要与主表计数 | `int2.*` |
| INT-3 的发布、冻结回执、报告、目录树摘要；锚的状态与来源、执行与跳过的检查、用了哪套 INT-2 结构校验及读自哪个键；INT-3 环境记录的转录内容 | `int3.*` |
| 矩阵每行的预期、实际、结论 | `matrix` |
| 各类合计 | `totals` |

不参与对齐：耗时、路径、操作系统、Python 版本、日志原文，以及（默认情况下）二进制散列。

INT-1 的 `fixed_source_recheck` 与 INT-3 的环境记录是模块自报的内容。它们放在确定性段里，只是为了两份报告能逐字段对齐：两边不同时 `compare` 会列出来。任何一步的通过与否都不取自它们。`fixed_source_recheck` 里“本次运行”的部分随有没有 pm-atlas 而变，这与 `binaries_present` 参与对齐是一回事。

## 13. 四个场次的开测判定

```sh
python3 -m research.assembly.cli decide --report <总装报告> --gates <门禁文件> \
  --rerun-report <复跑报告> --out-dir <目录>
```

判定读三样东西：总装报告、独立复跑者的报告、人工维护的门禁文件。两份报告的对齐由 `decide` 自己现做，不接受事先算好的对齐结果（`compare --out` 写出的文件只用于留档）。工具不联网，不调用模型。输出是建议，不是授权。

- `--rerun-report` 不给时，结论不会是 `go`（`no_independent_rerun_report`）。
- `--same-binaries`：双方确实用了同一份二进制时加，含义同第 12 节。
- `--decision-date` 默认是本机今天的日期。手工给的日期不是今天时，`decide` 记一条阻塞项（`decision_date_not_today`）：快照是否过期按这个日期算，不能由操作者随手填。
- 退出码：`0` 判定已写出（不论结论是什么），`2` 输入不可用（报告被改过、门禁文件不合规）。

每个场次的结论是 `go`、`conditional`、`no_go` 之一，并列出全部阻塞项：

- `no_go`：至少有一条负面事实——步骤 `failed`、矩阵有行偏离、复跑对齐不一致、所需门禁 `not_met`。
- `conditional`：没有负面事实，但证据不全。下表逐条列出。
- `go`：以上都没有。

任何一条阻塞项存在，结论就不会是 `go`。

证据缺口一类的阻塞项：

| 代码 | 含义 |
| :--- | :--- |
| `step_skipped:<步骤>`、`step_not_available:<步骤>`、`step_missing:<步骤>` | 步骤没执行，或报告里没有这一步 |
| `matrix_row_not_available:<行>` | 矩阵有行取不到实际值 |
| `uncatalogued_skip:<用例>` | 全量测试里有清单之外的跳过 |
| `gated_test_uncatalogued:<用例>`、`gated_sign_undeclared:<用例>`、`gated_catalogue_id_not_found:<编号>`、`gated_scan_file_unreadable:<文件>` | 第 11 步的门控清单完整性扫描里不完整的每一条（第 7 节）。这时第 11 步自己是 `failed`，另有负面事实 `step_failed:tests.gated`；这几条只是把缺的是什么点出来 |
| `gated_catalogue_scan_unreadable` | 第 11 步执行了，报告里却没有成形的扫描结果（`0.8.0` 之前的工具出的报告，或这一块被改过、`complete` 与清单对不上）。读不出不等于清单完整。第 11 步没有执行时不记这一条，那时已有步骤自己的阻塞项 |
| `partial_run`、`nested_run`、`report_not_from_assembler` | 报告带 `--only`、出自嵌套运行、或不是 `assembler` 的 |
| `report_tool_version_differs`（`0.10.0` 起） | 报告的 `tool_version` 不是做判定的这一版工具的版本（或没有这个字段）。两个版本的步骤、期望值与门控清单可能不同，这份报告没有按这一版的规则核对过；用做判定的这一版重跑总装与复跑。此前 `decide` 不读这个字段，旧版本工具出的报告只要字段齐全就能拿到 `go` |
| `no_git_head`、`worktree_dirty`、`head_moved_during_run` | 没有 HEAD、开始或结束时工作树不干净、运行中 HEAD 变了 |
| `git_base_unresolved`、`head_not_on_git_base` | 基线引用解析不到；HEAD 不在基线分支上（合入前的分支、临时合并） |
| `git_base_not_default` | 报告的基线引用不是默认的 `origin/dev`（`--git-base` 被改过，例如给成 `HEAD`）：HEAD 是否在 `dev` 上没有核对 |
| `head_differs_from_confirmed_dev_sha`、`git_base_differs_from_confirmed_dev_sha` | 报告的 HEAD 或基线提交不是门禁文件里确认的 `dev_sha` |
| `deterministic_section_redacted` | 确定性段里有被替换的本机路径 |
| `module_unmet_item:<编号>` | 模块自报的未过项，或固定源复核回执不是整体通过时判定另记的那一条（编号 `int1:recheck_receipt:…`），维护者没有点名签认 |
| `module_unmet_items_unreadable:<模块>:<字段>`、`module_unmet_items_unreadable:report` | 模块输出里报未过项的字段不是列表，读不出它报了几条；或报告的 `totals` 里没有成形的未过项清单（例如旧版本工具出的报告）。读不出不等于没有 |
| `module_unmet_item_ids_not_unique` | 报告里有编号相同的未过项，一次签认会盖住不止一条 |
| `no_independent_rerun_report`、`rerun_is_a_copy_of_the_same_run`、`rerun_not_an_independent_pair` | 没有复跑报告；复跑报告是同一次运行的副本；两份报告不是一份 `assembler` 加一份 `rerunner` |
| `rerun_report_not_the_confirmed_one` | 复跑报告的 `report_sha256` 不是门禁文件里登记的那一份 |
| `rerun_comparison_has_gaps` | 对齐一致但有缺口 |
| `gate_snapshot_unconfirmed`、`gate_snapshot_stale`、`decision_date_not_today` | 门禁快照未经人工确认、已过期，或判定日期不是今天 |

负面事实一类：`step_failed:<步骤>`、`matrix_row_deviates:<行>`、`rerun_comparison_mismatch`、`gate_not_met:<门禁>`。

**模块自报的未过项。** 各模块在自己的输出里会报未过项：INT-1 的 `unmet_items` 和 `issue_acceptance` 里状态不是 `met` 的条目，INT-3 的 `integrity_issues` 与 `verify_issues`。报告把它们汇总在 `totals.module_unmet_items`，每条有固定编号。INT-1 的 `unmet_items` 每条就是一个代码，编号是 `int1:unmet:<代码>`（例如 `int1:unmet:pair_49_does_not_close`）。其余三种的编号带这一条内容的摘要（规范 JSON 的 SHA-256 前 16 位）：`int1:issue_acceptance:<位置>:<状态>:<摘要>`、`int3:integrity_issues:<代码>:<摘要>`、`int3:verify_issues:<代码>:<摘要>`。所以同一个代码下路径不同的几条问题、同一位置上后来换了文字的验收项，编号各不相同，签认不会从一条带到另一条；条目完全相同而重复出现时编号相同，判定记 `module_unmet_item_ids_not_unique`，签了也不放行。即使 26 步全过，这些条目也逐条成为阻塞项，除非维护者把编号原样写进门禁文件的 `acknowledged_module_unmet_items`。

这四个字段都必须在模块的输出里、并且是列表。缺失、是 `null` 或改了名字时，读不出模块报了几条：对应的步骤（第 12 步或第 23 步）记 `failed`（`unmet_list_unreadable:<字段>`），报告把读不出的字段列在 `totals.module_unmet_items_unreadable`，判定另记一条 `module_unmet_items_unreadable:<模块>:<字段>`。判定文件只有在两个模块都明说了列表、里面确实没有未过项时，才写“报告里没有”。判定文件和它的 Markdown 始终有“模块自报未过项”一节，列出每一条和是否已签认。工具只转录这些条目，不判断它们的轻重，也不写死条数：模块报几条就是几条。例如 INT-1 从 `ea34ef8` 起在固定源复核回执有未执行项时多报一条 `int1:unmet:fixed_source_recheck_not_fully_executed`，`b820c9c` 又多报一条 `int1:unmet:no_real_masked_positive`，两次工具都不用改，它们各自成为一条阻塞项。

**回执不是整体通过。** “模块报几条就是几条”有一处例外，就是固定源复核回执。第 14 步 `passed` 而回执状态不是 `passed`（现在只可能是 `required_checks_passed`）时，回执里还有没执行或不适用的子项，报告里写的是“不是整体通过”。判定为此另记一条，编号 `int1:recheck_receipt:<回执状态>:<摘要>`，阻塞项代码同样是 `module_unmet_item:<编号>`，同样要维护者点名签认。

- 它直接取自报告里第 14 步转录的回执状态，不在报告的 `totals.module_unmet_items` 里，也不取决于 INT-1 自己的清单：INT-1（`dev` 上 `3afc29f`）现在会报 `fixed_source_recheck_not_fully_executed`，两条说的是同一件事，各签各的。INT-1 的 `unmet_items` 与 `issue_acceptance` 即使是空列表，回执只要还不是整体通过，这一条就在，结论不会是 `go`。
- 摘要取自报告里的回执摘要、回执状态和工具逐项读到的不是 `passed` 的子项（规范 JSON 的 SHA-256 前 16 位）。换一份回执，编号就变，早先的签认不跟过来。
- 编号写在 Markdown 报告的回执一节（“`decide` 另记一条待签认项”那一行），也写在判定文件的“模块自报未过项”一节和阻塞项里。
- 回执整体通过时没有这一条。第 14 步没有通过时也没有：那时已有 `step_failed:int1.recheck` 或 `step_not_available:int1.recheck`，签认不了。
- 报告里第 14 步通过、却读不出回执状态（别的版本的工具出的报告，或改完重算的报告）时，按不是整体通过处理，照样记这一条。
- 工具在这里仍然不重做 INT-1 的任何核对，也不判断没执行的子项要不要紧；它只是不让“回执不是整体通过”这件事在没有人点名签认的情况下通过判定。

所有场次的共同条件：

1. 报告来自 `assembler`，不带 `--only`，工作树自始至终干净，第 6 节的 26 步全部 `passed`。
2. 报告的基线引用是默认的 `origin/dev`，HEAD 在基线分支上，HEAD 与基线提交都等于门禁 `int_modules_merged_same_sha` 里登记的 `dev_sha`。
3. 矩阵每行与预期一致；`totals.uncatalogued_skips` 为空；第 11 步的门控清单完整性扫描读得出，结论是完整；确定性段没有被替换的路径。
4. 模块报未过项的四个字段都读得出，编号没有重复，未过项全部由维护者点名签认；固定源复核回执不是整体通过时，判定另记的那一条也已签认。
5. 给了复跑报告，对齐结论是 `match`，角色是一份 `assembler`、一份 `rerunner`，不是同一次运行的副本，并且它的 `report_sha256` 等于门禁 `independent_rerunner` 里登记的 `rerun_report_sha256`。
6. 门禁快照的 `snapshot.confirmed = true`，`confirmed_on` 不早于 `checked_on`，也不早于判定日期减去 `max_age_days`（默认 0，即当天确认；最多 7）；判定日期是今天。
7. 共同门禁全部 `met`：`int_modules_merged_same_sha`（INT-1/2/3 已合入同一 `dev` SHA）、`issue35_semantic_export_merged`（#58 已合入或维护者同意按现状验收）、`independent_rerunner`（第二人已认领并完成复跑）。

各场次另需的门禁（**场次与门禁的对应是我们对 issue 的理解，需要维护者确认**）：

| 场次 | 另需门禁 | `met` 的标准 |
| :--- | :--- | :--- |
| 离线单轮 `offline_single_round` | `issue36_independent_sealing` | 正式 30 题由独立保管人封存：有第二复核人，保管人不是出题人，集合承诺与顺序承诺已公布，正式封存包不在任何 Git 工作树里 |
| 付费三组 `paid_three_arm` | 同上，加 `issue40_budget` | 有书面的预算授权，写明单题与单组的 token、耗时上限；用量按行实测，缺失不记 0 |
| 两轮 `two_round` | `issue36_independent_sealing`，加 `issue37_recovery` | #37 的恢复实现已合入 `dev`，且复审指出的两处缺陷（超过截止时间才返回的派发仍计完成；第一轮的否决没有持久化）已修复并有测试 |
| 公网 `public_network` | `issue36_independent_sealing`，加 `issue38_dual_identity_receipts` | 隔离的 Staging 与远端 Verifier 已交付并实测：双身份、一次提交一份回执、复核人不是作者也不是提交人 |

上表和三项共同门禁是**最低要求，固定在 `research/assembly/decide.py` 里**（`REQUIRED_COMMON`、`REQUIRED_BY_SESSION`）。门禁文件可以给场次加门禁（例如两轮或公网若要用付费调用，加 `issue40_budget`），不能少：场次不是这四个、某个场次或共同门禁少了最低要求里的任何一项、`max_age_days` 超出 0 到 7、类型不对，门禁文件都会被拒收（退出码 2）。要删减最低要求，得改代码并经过复核，不能只改一份 JSON。

门禁文件由维护者在判定当天填写：

1. 逐条去 GitHub 核对，改好每个门禁的 `status` 与依据。
2. `int_modules_merged_same_sha` 设为 `met` 时，把合入后的 `dev` SHA（完整 40 位）写进它的 `dev_sha`；不写会被拒收。
3. `independent_rerunner` 设为 `met` 时，把确认过出自第二个人的那份复跑报告的 `report_sha256` 写进它的 `rerun_report_sha256`；不写会被拒收。
4. 模块自报的未过项里认为不妨碍开测的，把编号从这次的总装报告里原样抄进 `acknowledged_module_unmet_items`。编号带内容摘要，别的报告、别的版本上的编号不一定相同。回执不是整体通过的那一条不在报告的 `totals` 里，它的编号抄自 Markdown 报告的回执一节，或者先不签认跑一次 `decide`，从判定文件里抄。
5. 把 `snapshot.confirmed` 设为 `true`，`confirmed_on` 填当天。

`research/assembly/gates.json` 是 2026-12-25 的快照（`checked_on = 2026-12-25`），按 UTC 11:49 前后读到的状态写成，取代同一天 UTC 10:27 前后的那一份（再往前是同一天 08:40 前后的和 2026-12-23 的）。它是写入这份文件的自动化会话用只读的命令（`gh issue view`、`gh pr view`、`gh pr list`、`gh api`、`git ls-remote`）读 GitHub 公开状态整理的；这一次重读了什么、没有重读什么，文件的 `snapshot.source` 里逐项写明。读的不是维护者，所以 `confirmed = false`。读到的状态：

- `dev` 的头是 `97631da`（`2dafc3e` 之上的一个直接提交，只改 `docs/FIRST_E1_MULTI_PERSON_EXPERIMENT.md`）；没有 open 的 PR；issue #35、#37、#60 已关闭，#36、#38、#40、#59、#61、#62 仍是 open。PR #43（`APPROVED`）、#58（`reviewDecision` 读到的仍是 `CHANGES_REQUESTED`）的状态与上一份相同。
- issue #62 现在有 6 条评论。后三条是上一份之后的：另一位贡献者自报在 `dev@97631da` 上跑了一遍总装（角色 `assembler`，Windows，24 步 `passed`，第 4、11 两步没有通过）；本单作者的账号认领 `rerunner`，并自报在同一个 SHA 上跑了一遍（Linux，26 步全部 `passed`）。两份的 `deterministic_sha256` 不同（文首“当前状态”逐项写了）。
- **全部门禁仍是 `not_met`**，`dev_sha` 与 `rerun_report_sha256` 为空。`int_modules_merged_same_sha`：同一个 SHA 上有了两份自报的运行，但总装那一份有两步没有通过，两份的摘要也不同，没有一对结论为 `match` 的报告。`independent_rerunner`：复跑一份是自动化会话执行的，账号属于工具的作者，算不算独立复跑由维护者定；这份快照不替维护者认定，也不替维护者填复跑报告的摘要。其余五个门禁的文字没有改：PR 合入了不等于门禁的条件满足了（#58 合入后 INT-1 还没有按合入版本重新验收；#43 的两处缺陷修了没有，没有核对），而且改状态是维护者的事，不是这份快照的事。按这份快照，四个场次的结论都是 `no_go`。
- **没有核对的**：两份运行的报告文件都不在仓里，另一位贡献者的那一份本单没有拿到；评论里的步骤数、测试数和各个摘要都是原话转述，没有对着报告文件核对，`compare`、`decide` 也没有对这一对跑过；评论里提到的 GitHub Actions 运行没有去看；各 PR 复审意见的正文、其余 issue 的评论、仓外的事实（预算授权、保管人、Staging）没有读；#36、#38、#40 三条沿用 2026-12-23 的说法，只核对了它们引用的 PR 与 issue 的状态没有变。
- **两份报告都是工具 `0.7.0` 出的，这个分支合入之后都过期**：工具版本、INT-3 的样例摘要、`dev` 的 SHA 都会变，总装和复跑要在新的 SHA 上各重跑一遍（文首“当前状态”）。

这份快照当天就过时过两次：08:40 那一份写着“PR #78 open”“PR #58、#43 仍是 open”，一个多小时之后三个都合入了；10:27 那一份写着 `dev` 的头是 `2dafc3e`、#62 有 3 条评论，一个多小时之后 `dev` 多了一个提交，#62 多了 3 条评论。判定工具不联网，不会自己发现；`confirmed = false` 时任何场次都到不了 `go`，过时的快照因此不会放行什么，但它的 `delivered` / `missing` 文字会是旧的。做判定的人当天要自己重读。

这些检查挡得住误用，挡不住有意伪造：门禁文件是普通 JSON，任何能运行 `decide` 的人都能自己写一份全是 `met` 的。判定文件里记有门禁文件的摘要（`gates.gates_sha256`）、确认的 `dev_sha` 和复跑报告摘要，供复核人核对这份门禁文件是不是维护者确认的那一份。判定是否可信，最终取决于维护者对门禁文件的确认。

## 14. 报告必须包含的内容

提交到 #62 的报告（或关联 PR 的正文）至少有：

1. 双方的 `dev` SHA（应相同）、基线提交、HEAD 是否在基线上，以及工作树状态。
2. 环境：操作系统、Python、cargo 与 rustc 版本、Lean 版本与 githash、三个二进制的构建命令与各自的散列。
3. 每一步的命令、退出码、状态、原因代码、耗时。
4. 执行数与跳过数并列：步骤（通过、失败、跳过、不可用各多少），全量测试（跳过写次数和被跳过的用例数两个数），门控测试（按用例数，含推断的 6 + 1）。每个没跑的都有原因。门控清单完整性扫描的结论（扫描了几个文件、看到几条带门控迹象的用例、清单是否完整）；不完整时逐条列出，对不上的例外也列出。
5. 23/115 一节的全部字段；集合若变化，另报共同样本。
6. 矩阵七类的预期与实际；偏离的行与退回的责任模块。
7. 候选 `hb-full` 的六跳摘要；固定源复核回执的状态（`required_checks_passed` 不写成“通过”）、INT-1 列出的已执行与未执行项、逐项检查的条数与通过数。
   “排名先冻结”一节：INT-2 的 K、F、拒绝与报告摘要；三个值与钉住的值是否相同；INT-3 的四个摘要、它报出的结构校验标签、锚的状态与来源、保管端复算执行与跳过的检查数及原因。引用 INT-3 的环境记录时注明它是自报内容，不是证据。
8. `compare` 的结论与逐条不一致；`match_with_gaps` 时列出缺口；两份报告各自的 `report_sha256`。
9. 四个场次的结论与全部阻塞项；门禁快照的确认日期、确认的 `dev_sha` 与复跑报告摘要。
10. 未过项：所有 `failed`、`skipped`、`not_available`，各模块自报的未过项（报告的 `totals.module_unmet_items`）和回执不是整体通过时判定另记的那一条（逐条列出并注明是否已签认），以及本清单里标为推断的部分。

写法上的约束（AGENTS.md 与 #48）：

- `passed` 只表示执行完成并与期望一致，不写成“已验证”。
- 合成、模拟、预置的结果照实标注，不写成真实增益。
- 不可测记 `not_measured` 或 `null`，不记 0；可评但全部失败才记 0。保留原分母，不剔除难题。
- 没有实测的用量不填数字。本工具自己不调用任何模型，也不产生用量数字。但报告的确定性段里**有**两处带 token 字样的字段，是被调用模块自己的输出，原样转录：`replay.real_atlas` 的 `tokens_used_actual`（离线回放的值，期望为 `0`，表示这次回放没有调用模型，不是“实测用量为 0”）和 `int3.run` 的 `billed_tokens_total`（来自 INT-3 的公开合成样例；INT-3（`dev` 上 `4b694d3`，即 `914ae11`，及之后）在同一处的 `tokens_measurement_status` 把有数字的一组标为 `simulated`，没有数字的两组是 `null` 与 `not_measured`）。两者都不是真实用量，引用时照这个说法写。

## 15. 禁止事项

- 不开正式题：只用仓内公开开发材料和公开合成样例。不把正式题、私密答案、盐、匿名密钥或任何凭据放进仓库、报告或日志。
- 不部署：不启动 Staging、Verifier 或任何常驻服务。
- 不启动付费调用：不调用任何模型接口。工具没有联网代码，也不读任何密钥。
- 不改 `bench.json`、`examples/request.json`、`rust/crates/pm-parity-lab/tests/fixtures/reflection_small.v02.json`，不改 `kb/`、`benchmarks/blind/`、各责任模块的判定代码。矩阵有行偏离时退回责任模块，不在总装这边改期望来让它通过。
- 不自带判分脚本：本单的工具只编排已有命令、比较摘要、汇总状态，不产生任何分数。
- 不 `sleep` 等待；步骤在前台顺序执行。

## 16. 今天的状态与调试运行记录

没有执行验收运行，也没有独立复跑。issue 的三条验收都还不能勾选。

工具在今天的 `dev@dfa9ed8` 上会如实报告的内容：

- `not_available`（模块未合入）：`int1.*` 五步、`chain.candidate`、`int2.*` 五步、`int3.*` 两步；`tests.matrix` 里属于 INT-2、INT-3 的测试；矩阵里以 `int1:`、`int2:`、`int3:` 开头的行。
- 在有三个二进制和槽位 Lean 的环境里可以执行：第 1 至 11 步，`tests.matrix` 里属于 #36 与 #34 的测试，矩阵里 `re:`、`blind56:`、`amplifier:` 开头的行。
- 四个场次：按 2026-12-23 的门禁快照均为 `no_go`。
- 推断待确认：6 + 1 的对应关系（第 7 节）；四个场次与四个门禁的对应关系（第 13 节）。

### 调试运行

下面的运行**都不是验收运行**，只说明工具跑得通：它们不在合入后的 `dev` 上（每份报告的 `git.head_on_base` 都是 `false`，`run` 打印了 `NOT AN ACCEPTANCE RUN`），并且全部由同一个人在同一台 Linux x86_64 机器上执行，不构成独立复跑。本小节前四组运行所在的提交是本分支的 `bab759adc14ecc9e3869409006cb8405be0e6f7a`，工具版本 `pm725-assembly/0.2.0`。这之后代码改过一次：`acc51b4`（见下面“合并预演”）给第 14、23、24 步增加了记录字段和两条期望，工具版本升为 `0.3.0`，确定性段因此多出字段，`deterministic_sha256` 与 `0.2.0` 的读数不同；各步的状态以及门控、矩阵的计数不受影响；`acc51b4` 另加了 3 条测试，下面的全量单测条数是 `f0a2b2c` 上的读数。耗时是各一次的读数。

再往后又改过一次：`1362d86` 把工具对齐到 INT-1 `ea34ef8` 与 INT-3 `493c042`（第 14 步按回执的真实状态核对，第 14、15、16、23、24 步多了转录字段，门控清单从 35 项补到 42 项），工具版本升为 `0.4.0`。本小节和下面“合并预演”的读数都是在此之前、在各自写明的旧提交上量的，没有重跑；`0.4.0` 上的读数只在“第二次合并预演”里。

之后按第二轮自动复核再改过一次，工具版本升为 `0.5.0`（改了什么见“复核中发现并已处理的问题”里讲第二轮的那一段）。第 12、14、17、23 步多了期望，报告的 `totals` 多了 `module_unmet_items_unreadable`，一部分未过项的编号带上了内容摘要，所以 `0.5.0` 的 `deterministic_sha256` 与此前各版本的读数都不同。下面凡是写明旧提交的读数都没有在 `0.5.0` 上重跑，文中出现的旧编号（例如 `int1:issue_acceptance:4:partial`）是当时工具给的编号；`0.5.0` 上的读数只在“第二次合并预演”里写明 `297c474` 的那一小节。

推送之前最后一轮（第三轮）自动复核之后又改过一次，工具版本升为 `0.6.0`（见“复核中发现并已处理的问题”里讲第三轮的那一段）。第 14 步对回执里同一编号的两种写法都读，报告的 `receipt_checks` 多了 `duplicated`；`decide` 在回执不是整体通过时多记一条待签认项。所以 `0.6.0` 的 `deterministic_sha256` 与 `0.5.0` 的不同，同一份报告在 `0.6.0` 的 `decide` 下也多一条证据缺口。`0.6.0` 上的读数只在“第二次合并预演”里写明 `bbb951b` 的那一小节，更早的读数都没有在 `0.6.0` 上重跑。

`0.6.0` 之后工具版本没有再升。INT-1 与 INT-3 在各自最后一轮外部复核之后又有改动（INT-1 `ea34ef8` 变为 `b820c9c`，INT-3 `493c042` 变为 `914ae11`），本分支跟着改了两处：`0da11fa` 给门控清单补上 INT-3 新增的一条符号链接用例（42 项变 43 项），并把代码注释里写的模块提交号改成新的；`aa45c04` 把一条用例里按清单数出来的条数从 11 改成 12。工具的期望、步骤和失败方向都没有改，报告也没有多出工具自己的字段，所以版本号没有动。同是 `0.6.0`，`0da11fa` 之前的门控清单是 42 项，之后是 43 项，`tests.gated` 的用例数和命令行因此不同。这之后的读数只在“第三次合并预演”里。

提交之前又有一轮自动复核（第四轮，由另一个模型做，见“复核中发现并已处理的问题”里讲第四轮的那一段），之后工具版本升为 `0.7.0`。模块在不在本 SHA 上改为只看检出目录；`run` 在所有步骤之前核对子进程只从本检出导入 `research`，不是就以退出码 2 结束、不出报告（第 3 节）。报告的确定性段多了 `child_imports`（两个字段），`local` 段多了同名的一块，所以 `0.7.0` 的 `deterministic_sha256` 与 `0.6.0` 的不同。步骤、期望、门控清单和判定规则都没有改。下面各小节和前三次合并预演的读数都是在 `0.6.0` 或更早的版本上量的，没有在 `0.7.0` 上重跑；`0.7.0` 上的读数只在“第四次合并预演”和“第五次合并预演”里。

`0.7.0` 之后工具版本没有再升。INT-1 在又一轮复核之后有改动（`b820c9c` 变为 `4f24c2e`；INT-3 仍是 `914ae11`，PR #63 仍是 `353b662`），本分支跟着改了一处：`bde09dc` 给门控清单补上 INT-1 新增的两条要槽位 Lean 的用例（43 项变 45 项，展开后 62 条变 64 条），并把代码注释里写的 INT-1 提交号改成新的。工具的期望、步骤和失败方向都没有改，测试文件没有改，报告也没有多出工具自己的字段，所以版本号没有动。同是 `0.7.0`，`bde09dc` 之前的门控清单是 43 项，之后是 45 项，`tests.gated` 的用例数和命令行因此不同，`deterministic_sha256` 也不同。这之后的读数只在“第五次合并预演”里。三个模块与本工具合入 `dev` 之后（`84fbd75`），门控清单又补了一项：#66 新增的 `test_swarm_review_packet.ReviewPacketTests.test_linked_copy_rejected`（要建硬链接），45 项变 46 项，展开后 64 条变 65 条。这同样没有动工具的代码和版本号，`tests.gated` 的用例数和 `deterministic_sha256` 同样会因此不同；补这一项之后 26 步还没有重跑过。

2026-12-25 工具版本升为 `0.8.0`（见下面“门控清单的完整性改在总装时核对”）。第 11 步多做一遍门控清单的完整性扫描，报告的确定性段多了 `steps[tests.gated].outputs.catalogue_scan` 与 `totals.gated_catalogue_scan`，所以 `0.8.0` 的 `deterministic_sha256` 与 `0.7.0` 的不同；同一份 `0.7.0` 的报告（第 11 步执行过的）在 `0.8.0` 的 `decide` 下多一条证据缺口 `gated_catalogue_scan_unreadable`。`python_too_old` 的说明文字多了半句，新增原因代码 `gated_catalogue_incomplete:<数>` 与 `hardlink_not_supported`。步骤仍是 26 步，顺序、原有的期望、报告字段、状态和退出码都没有改。本文此前各小节的读数都是在 `0.7.0` 或更早的版本上量的，没有在 `0.8.0` 上重跑。

同一天工具版本又升为 `0.9.0`（见下面“对齐 INT-3 合入后的改动，钉住 INT-2 的三个摘要”）。第 22 步多了三条期望和 `pins` 输出，第 23 步的输出少了 `int2_validator_key` 与 `int2_on_this_sha`、期望里不再有旧别名那一条，门控清单从 46 项变为 44 项，所以 `0.9.0` 的 `deterministic_sha256` 与 `0.8.0` 的不同。步骤仍是 26 步，顺序没有改。本文此前各小节的读数都没有在 `0.9.0` 上重跑。

**本分支，三个二进制与槽位 Lean 齐备，Python 3.13.18。** 退出码 3，162 秒。

- 26 步：9 步 `passed`，0 步 `failed`，3 步 `skipped`，14 步 `not_available`（13 步因模块不在本 SHA，另 1 步是矩阵有 17 行取不到实际值）。
- 全量单测：共 505 条，执行 502 条，跳过 3 条，失败 0，报错 0。跳过的 3 条是本单测试里要等三个模块合入才执行的用例，原因写明 `module_not_on_this_sha:<模块>`。
- 门控测试：共 54 条，执行并通过 43 条，跳过 3 条（同上），8 条所在的测试文件不在本 SHA 上（`test_not_on_this_sha`）。推断的 6 条 pm-atlas 用例 6/6、符号链接负例 1/1 执行并通过。
- `tests.matrix`：12 条里 2 条执行并通过，10 条所在的测试文件不在本 SHA 上。
- 23 例 115 候选：与第 8 节的固定值一致，结论仍是不可测；重新导出的候选集与冻结集逐条相同，共同样本 23 例 115 候选。
- 矩阵：25 行里 8 行符合预期，17 行取不到实际值，偏离 0 行。

**本分支，没有二进制、没有 Lean，Python 3.9.25（`PATH=/usr/bin:/bin`）。** 退出码 1，57 秒。

- 26 步：3 步 `passed`，1 步 `failed`，2 步 `skipped`，20 步 `not_available`。
- `failed` 的是全量单测：共 505 条，执行 469 条，跳过 33 条，报错 3 条。这 3 条在 `dev@dfa9ed8` 上原本就有：`test_m1_atlas_and_amplifier` 的两条在找不到 pm-atlas 时报错而不是跳过，`test_blind_set_36.TestIndependenceAndRepoHygiene.test_scorer_imports_only_stdlib_and_siblings` 用到 Python 3.10 才有的 `sys.stdlib_module_names`。
- `not_available`：第 5、6、7 步缺 pm-atlas；第 8、9、10 步 `python_too_old`；13 步模块不在本 SHA；矩阵 23 行取不到实际值。
- 门控测试：54 条里执行并通过 8 条，跳过 33 条，`not_available` 13 条（8 条测试文件不在本 SHA，2 条 `binary_missing:PM_ATLAS_BIN`，3 条静默门控不满足：`silent_gate_unmet:PM_MATH_CORE_BIN` 两条、`silent_gate_unmet:PM_PARITY_LAB_BIN` 一条）。推断的 6 条 pm-atlas 用例 0/6（全部跳过），符号链接负例 1/1。
- 矩阵：2 行符合预期，23 行取不到实际值，偏离 0 行。

**临时合并，三个二进制与槽位 Lean 齐备，Python 3.13.18。** 这个合并只存在于本机，用完即删：本分支 `bab759a` 加 INT-1 本地分支 `0fd5ca3`、PR #63 `353b662`、INT-3 本地分支 `d3fd510`，合并提交 `f7bf010`。它不是任何人会合入的版本，各模块合入时的内容以届时为准。全部步骤跑了两遍（一遍 `--role assembler`，一遍 `--role rerunner`，**同一个人、同一台机器、同一份二进制**）。

- 两遍都是 26 步 `passed`，退出码 0，分别 335 秒与 333 秒；两遍都打印了 `NOT AN ACCEPTANCE RUN`。
- 全量单测 706 条全部执行，跳过 0；门控测试 54 条全部执行并通过；矩阵 25 行符合预期；`hb-full` 六跳摘要相接。
- 两份报告的 `deterministic_sha256` 相同（`ed215abf…c21de8`）。`compare` 比较 2391 个字段，不一致 0 处，缺口 0 个；加 `--same-binaries` 结论相同。`compare` 按角色标记显示 `independent_pair_claimed = true`——这正是第 12 节说的局限：工具分不出这是同一个人跑的两遍。**这两遍不是独立复跑。**
- INT-1 自报的未过项 5 条，原样进入报告和判定：`int1:unmet:pair_49_does_not_close`、`int1:unmet:no_autonomous_masked_positive`、`int1:unmet:planted_positive_not_pure_real_corpus`、`int1:unmet:depends_on_unmerged_pr58`、`int1:issue_acceptance:4:partial`。INT-3 没有报未过项。
- `decide` 用随附的门禁快照：四个场次均为 `no_go`。阻塞项里有 `head_not_on_git_base`、上面 5 条 `module_unmet_item:*`、`gate_snapshot_unconfirmed`，以及各项 `gate_not_met:*`。
- 为了检查防线，另用一份手写的、全部门禁标为 `met` 的门禁文件（`dev_sha` 填这个合并提交，复跑报告摘要填第二遍的，5 条未过项全部签认，确认日期填当天）再判一次：四个场次都是 `conditional`，阻塞项是 `head_not_on_git_base` 与 `git_base_differs_from_confirmed_dev_sha`。也就是说，用默认的 `--git-base origin/dev` 时，合入前的运行即使门禁全填 `met` 也得不到 `go`。这句话只对默认的基线引用成立：当时的工具对 `--git-base HEAD` 没有防线，那样跑出的报告会把 HEAD 读成在基线上，只剩门禁文件里手填的 `dev_sha` 挡着；`0.5.0` 起这种报告另记一条缺项 `git_base_not_default`（第 6、13 节）。这份门禁文件只是测试输入，没有任何人确认过其中任何一项，用完即删。
- 把总装报告自己当作复跑报告交给 `compare`：输出 `同一次运行的副本，不构成独立复跑`。

**同一个临时合并，没有二进制、没有 Lean，Python 3.9.25。** 退出码 1。

- 26 步：6 步 `passed`，1 步 `failed`，2 步 `skipped`，17 步 `not_available`。
- `failed` 的是全量单测：706 条里执行 669 条、跳过 37 条、报错 18 条，其中 15 条是 INT-2 的 `test_ranked_replay`（它的实现用到 `zip(strict=True)`，3.9 上没有），3 条是上面说的原有报错。
- INT-2 的五步是 `python_too_old`；INT-1 的 `export-inputs` 与 INT-3 的两步在 3.9 上能跑并通过。
- 矩阵：3 行符合预期，22 行取不到实际值（其中 9 行是 INT-2 的测试，`python_too_old`），偏离 0 行，没有退回任何模块。

### 合并预演（2026-12-24）

**这是本地的合入前预演，不是验收运行，也没有独立复跑者。** 预演分支 `int/preview-assembly` 只存在于本机，不推送：`dev@dfa9ed8` 依次以 `--no-ff` 合并 INT-1 本地分支 `0fd5ca3`、PR #63 `353b662`（别人的 PR，未复核、未合入）、INT-3 本地分支 `d3fd510` 和本分支。四次合并都没有冲突；合并后相对 `dev` 只新增 81 个文件，没有改动任何已有文件，四个分支之间没有同名文件。全部由同一个人在同一台 Linux x86_64 机器上执行。

第一轮（本分支 `cc89414`，工具 `0.2.0`，合并提交 `5fd3a81`）：26 步全部 `passed`；全量单测 706 条全部执行；门控测试 54/54；矩阵 25 行符合预期。逐步核对各模块的原始输出与报告里留下的字段时，发现报告丢了三处模块自己给出的信息，都是本工具的问题：

1. `int3.verify_custody` 只留了 `ok`。INT-3（`d3fd510`）输出的 `anchored`、`anchors`、`conclusion`、`checks_executed = 11` 和 `checks_skipped`（`--custody-only` 下跳过 5 项，各带原因）没有进报告。“执行数与跳过数并列”在这一步没有做到。
2. `int3.run` 没有记录 INT-3 用了哪套 INT-2 结构校验。INT-2 不在本 SHA 上时 INT-3 只用自带的镜像，这一步照样 `passed`，报告里看不出来。
3. `int1.recheck` 只留了回执的整体 `status = passed`。回执里 `atlas_entries_binding = not_run`、`upstream_recheck_from_source = not_available` 两个子项没有进报告。

`acc51b4` 修了这三处并补了回归用例（工具升为 `0.3.0`），重新合并后（合并提交 `0b60997`）又跑了一轮：

- 第一遍在预演工作树里，`--role assembler`；第二遍在另一个路径下单独克隆出来的检出里，`--role rerunner`。**同一个人、同一台机器、同一份二进制，不是独立复跑**；它只说明工具在一台机器上、换一个检出路径和工作目录，结果不变。
- 两遍都是 26 步 `passed`，退出码 0，各约 333 秒，都打印了 `NOT AN ACCEPTANCE RUN`。全量单测 709 条全部执行，跳过 0；门控测试 54/54；矩阵 25 行符合预期，偏离 0；`hb-full` 六跳相接。
- 两份报告的 `deterministic_sha256` 相同（`db6441c4…dcdc1e5`）。`compare` 比较 2437 个字段，不一致 0 处，缺口 0 个。
- 23 例 115 候选：与第 8 节的固定值一致，结论仍是不可测（115 个候选全部被 V4 拦截，可计分 0，`reconstruction_rate_top1 = null`）；重新导出的候选集与冻结集逐条相同，共同样本 23 例 115 候选。
- 新记录的字段读数：`int3.verify_custody` 的 `anchored = true`，执行检查 11 项，跳过 5 项（原因都是 `custody_only_scope_does_not_read_public_or_arms`）；`int3.run` 用的是 `research.ranked_replay.freeze+local_mirror`，内部复算的锚来源是 `same_process_one_command_run`；`int1.recheck` 的回执列出 7 项检查、通过 7 项，另有上面两个没有执行的子项。
- `decide` 用随附的门禁快照：四个场次均为 `no_go`（离线单轮 4 条负面事实、7 条证据缺口；其余三个场次各 5 条、7 条）。
- 另外三种环境各跑一遍，没有崩溃，每个没跑的步骤都有原因代码：
  - 没有二进制、没有 Lean、Python 3.9.25：6 步 `passed`，1 步 `failed`，2 步 `skipped`，17 步 `not_available`。`failed` 的是全量单测（709 条里报错 18 条：INT-2 的 15 条在 3.9 上因 `zip(strict=True)` 报错，3 条是 `dev` 上原有的），跳过 37 条。
  - 有三个二进制、没有 Lean、Python 3.13.18（接近 CI 的环境）：17 步 `passed`，2 步 `skipped`，7 步 `not_available`，失败 0；全量单测 709 条里跳过 22 条，都是要槽位 Lean 的用例。
  - 没有二进制、没有 Lean、Python 3.13.18：11 步 `passed`，1 步 `failed`（全量单测，`dev` 上原有的 2 条 pm-atlas 报错），2 步 `skipped`，12 步 `not_available`。
- 少合一个模块的情形也试了一次（只在那个克隆里，用完即弃）：`dev` 加 INT-1、INT-3 和本分支，不含 PR #63。17 步 `passed`，3 步 `skipped`，6 步 `not_available`；`int2.*` 五步是 `module_not_on_this_sha:research.ranked_replay`；`int3.run` 仍然 `passed`，报告写明 INT-3 用的是 `local_mirror_of_pr63_at_353b662`，没有调用 INT-2 的真实校验；矩阵 16 行符合预期，9 行取不到实际值。

预演里记下、但不属于本工具的事项（不在本分支处理）：

- INT-1 自报的 5 条未过项原样进入判定并逐条阻塞。回执里的 `upstream_recheck_from_source = not_available` 与其中的 `depends_on_unmerged_pr58` 是同一件事。
- PR #63：README 里公布的 K、F、报告摘要在预演里逐一复现；但它的测试不固定这三个值，本工具按第 6 节的约定也不固定。在一个临时克隆里给 `research/ranked_replay/public_e1.py` 末尾加一行注释，F 就不再是 `7b924636…`（新值取决于追加的字节），它的 18 条测试仍然全过，`int3.run` 也不受影响。合入版本若有字节级改动，README 里的 F 会悄悄过期，需要它的作者或合入时的总装负责人留意。
- PR #63 的拒绝方式是未捕获的 `ValueError`（退出码 1，带回溯）。别的未捕获异常也是退出码 1，本工具只能靠报错文字区分。
- 预演用的合并里有未经复核的代码（PR #63 以及尚未提交 PR 的 INT-1、INT-3 本地分支），各模块合入时的内容以届时为准。

### 第二次合并预演（2026-12-24）

**这仍然是本地的合入前预演，不是验收运行，也不是独立复跑。** 每一轮的两遍都由同一个人在同一台 Linux x86_64 机器上执行，用的是同一份二进制（早先从 `dev@dfa9ed8` 构建的那三个，没有重新构建）；被合并的代码都没有合入 `dev`，其中一部分没有经过复核（PR #63，以及尚未提交 PR 的 INT-1、INT-3 本地分支）。

这一条记着同一天的三轮读数，出自三个不同的合并提交，不能混着读：

| 读数 | 出自预演分支的合并提交 | 当时本分支的提交 | 工具版本 | `deterministic_sha256` |
| :--- | :--- | :--- | :--- | :--- |
| 第一轮（下面“`07a83ed` 上的读数”） | `07a83ed` | `e7e42dd` | `0.4.0` | `aa86822a…eaaf907` |
| 第二轮（下面“`297c474` 上的读数”） | `297c474` | `47e5c76` | `0.5.0` | `6097ab3a…00ab6cd9` |
| 第三轮（下面“`bbb951b` 上的读数”） | `bbb951b` | `07f2628` | `0.6.0` | `f53a56ee…00d8d14c` |

预演分支 `int/preview-assembly` 只存在于本机，一路以 `--no-ff` 合并。这三个合并提交之间还有两个只带进文档改动的合并，本文没有记它们上面的任何读数：`9bb3fe2`（合并本分支 `eb416b6`）和 `7c69d57`（合并本分支 `006ce67`）。三个模块在三轮里是同一批提交：INT-1 `ea34ef8`、PR #63 `353b662`、INT-3 `493c042`；各轮之间变的只有本分支（工具、测试、本文）。三个小节都是事后用只改本文的提交写进来的，26 步预演没有在那些提交之后重跑，所以三个小节里的 HEAD 和摘要分别对应 `07a83ed`、`297c474` 与 `bbb951b`，不对应写入这些文字的提交。

#### `07a83ed` 上的读数（本分支 `e7e42dd`，工具 `0.4.0`）

起因是 INT-1 与 INT-3 在上一次预演之后又有改动，本工具的期望值和门控清单跟着对齐（`1362d86`，工具 `0.4.0`；`e7e42dd` 更新本文）。预演分支 `int/preview-assembly` 只存在于本机，在上一次预演的基础上继续以 `--no-ff` 合并：INT-1 本地分支 `ea34ef8`、INT-3 本地分支 `493c042`（中途在 `129aa92` 上合并过一次）、本分支 `e7e42dd`；PR #63 仍是 `353b662`。合并没有冲突，合并提交 `07a83ed`；相对 `dev` 只新增 82 个文件，没有改动任何已有文件。**这一小节的读数全部出自这个合并提交**（本分支 `e7e42dd`，工具 `0.4.0`），没有在之后的任何提交上重跑。

预演之前先在合并上跑了四项检查：本单的测试文件 88 条全部执行，失败 0、跳过 0；全量单测 737 条全部执行，失败 0、跳过 0；`runner-v1` 干跑退出码 0（`verdict = not_run`）；`validate_kb.py --git-base origin/dev` 末行 `OK kb validation passed`。

- 第一遍在预演工作树里，`--role assembler`；第二遍在另一个路径下用 `git clone --no-hardlinks` 单独克隆出来、检出同一个提交的检出里，`--role rerunner`（克隆里的 `origin/dev` 从本机取到 `dfa9ed8`）。它只说明工具在一台机器上换一个检出路径，结果不变。
- 两遍都是 26 步 `passed`，`failed`、`skipped`、`not_available` 各 0 步；退出码 0；404 秒与 406 秒；都打印了 `NOT AN ACCEPTANCE RUN`（`git.head_on_base = false`）。
- 全量单测 737 条全部执行，跳过 0。门控测试 61 条全部执行并通过（推断的 6 条 pm-atlas 用例 6/6，符号链接负例 1/1）。`tests.matrix` 12 条全部通过。矩阵 25 行符合预期，偏离 0 行，取不到实际值 0 行。`hb-full` 六跳相接。
- 两份报告的 `deterministic_sha256` 相同（`aa86822a…eaaf907`）。`compare` 比较 2716 个字段，不一致 0 处，缺口 0 个；加 `--same-binaries` 结论相同。`compare` 照角色标记显示 `independent_pair_claimed = true`，这是第 12 节说的局限，**这两遍不是独立复跑**。
- 23 例 115 候选：与第 8 节的固定值一致，结论仍是不可测（115 个候选全部被 V4 拦截，可计分 0）；重新导出的候选集与冻结集逐条相同，共同样本 23 例 115 候选。
- `int1.recheck`：回执状态 `required_checks_passed`，不是整体通过。INT-1 在回执里列出已执行 7 项、未执行 2 项（`atlas_entries_binding = not_run`、`upstream_recheck_from_source = not_available`）、不适用 0 项；工具逐项读到 7 项、通过 7 项。INT-1 的输出另报本次运行用 pm-atlas 现场核对了 `atlas_entries_binding`（`passed`），`upstream_recheck_from_source` 仍然没有执行，`every_check_executed_this_run = false`。
- `int3.run`：结构校验 `research.ranked_replay.freeze+local_mirror`，读自输出的 `int2_validator`，旧别名同值。INT-3 点名写成的 3 份环境记录都转录了：`environment/freeze.json` 记两套校验各调用 3 次，`score.json` 与 `verify.json` 各 6 次。这些是 INT-3 自报的内容，不是证据。`int3.verify_custody`：`anchored = true`，执行检查 11 项，跳过 5 项；带 `--no-write`，没有写环境记录（`no_write_requested`）。
- INT-1 自报的未过项现在是 6 条，原样进入报告和判定：`int1:unmet:pair_49_does_not_close`、`int1:unmet:no_autonomous_masked_positive`、`int1:unmet:planted_positive_not_pure_real_corpus`、`int1:unmet:depends_on_unmerged_pr58`、`int1:unmet:fixed_source_recheck_not_fully_executed`、`int1:issue_acceptance:4:partial`。第五条是 `ea34ef8` 新报的，工具没有为它改任何判定代码。INT-3 没有报未过项。
- `decide` 用随附的门禁快照，带上第二遍的报告：四个场次均为 `no_go`。离线单轮 4 条负面事实、8 条证据缺口；付费三组、两轮、公网各 5 条、8 条。8 条证据缺口是 `head_not_on_git_base`、上面 6 条 `module_unmet_item:*`、`gate_snapshot_unconfirmed`。负面事实是 `gate_not_met:int_modules_merged_same_sha`、`gate_not_met:issue35_semantic_export_merged`、`gate_not_met:independent_rerunner`、`gate_not_met:issue36_independent_sealing`，付费三组另加 `gate_not_met:issue40_budget`，两轮另加 `gate_not_met:issue37_recovery`，公网另加 `gate_not_met:issue38_dual_identity_receipts`。

这一遍没有做的：

- 没有用手写的全 `met` 门禁文件再判一次。
- 缺二进制、缺 Lean、旧解释器这几种环境，没有在这个合并上整套重跑。只做了两件小的：在本分支 `e7e42dd` 上（三个模块都不在），本单的测试文件 88 条里跳过 3 条（等三个模块合入），全量单测 508 条里跳过同样 3 条，失败 0；用 Python 3.9.25、空环境（`PATH=/usr/bin:/bin`，没有二进制、没有 Lean）跑本单的测试文件，88 条里跳过 6 条，失败 0。
- 调试时在一个用完即弃的克隆里（`1362d86` 的合并，不是上面的合并提交）只跑过 INT-1、INT-3 的几步：去掉 `PM_ATLAS_BIN` 后 `int1.recheck` 仍然 `passed`，INT-1 报本次运行两项都没有执行；Python 3.9.25、没有 Lean 时 INT-1 以 3 退出，内核导出取自 `committed_artifact`，这一步记 `not_available`（`lean_unavailable`）。这些只是调试读数。

#### `297c474` 上的读数（本分支 `47e5c76`，工具 `0.5.0`）

起因是推送之前的第二轮自动复核（见“复核中发现并已处理的问题”里讲第二轮的那一段）：`373b6e1` 改工具和测试，`47e5c76` 更新本文。预演分支在 `9bb3fe2` 上再以 `--no-ff` 合并本分支 `47e5c76`，没有冲突，合并提交 `297c474`；相对 `dev` 仍然只新增 82 个文件，没有改动任何已有文件。**这一小节的读数全部出自这个合并提交。**

预演之前先在合并上跑了四项检查：本单的测试文件 92 条全部执行，失败 0、跳过 0；全量单测 741 条全部执行，失败 0、跳过 0；`runner-v1` 干跑退出码 0；`validate_kb.py --git-base origin/dev` 末行 `OK kb validation passed`。

- 第一遍在预演工作树里，`--role assembler`；第二遍在另一个路径下用 `git clone --no-hardlinks` 新克隆出来、检出同一个提交的检出里，`--role rerunner`（克隆里的 `origin/dev` 从本机取到 `dfa9ed8`）。它只说明工具在一台机器上换一个检出路径，结果不变。
- 两遍都是 26 步 `passed`，`failed`、`skipped`、`not_available` 各 0 步；退出码 0；408 秒与 410 秒；都用默认的 `--git-base origin/dev`，都打印了 `NOT AN ACCEPTANCE RUN`（`git.head_on_base = false`）；两遍开始和结束时工作树都是干净的。
- 全量单测 741 条全部执行，跳过 0（比第一轮多的 4 条是本单这一轮新增的用例）。门控测试 61 条全部执行并通过（推断的 6 条 pm-atlas 用例 6/6，符号链接负例 1/1）。矩阵 25 行符合预期，偏离 0 行，取不到实际值 0 行。`hb-full` 六跳相接。
- 两份报告的 `deterministic_sha256` 相同（`6097ab3a27c5f43357b4b7c5eb3a09f77a367e357f2a5fad45c2a91900ab6cd9`）。它与第一轮的不同是预期之内的：HEAD 不同，工具版本不同，`0.5.0` 的报告多了期望和字段。`compare` 比较 2772 个字段，不一致 0 处，缺口 0 个；加 `--same-binaries` 结论相同。`compare` 照角色标记显示 `independent_pair_claimed = true`，这是第 12 节说的局限，**这两遍不是独立复跑**。
- 23 例 115 候选：与第 8 节的固定值一致，结论仍是不可测（115 个候选全部被拦截，可计分 0）；重新导出的候选集与冻结集逐条相同，共同样本 23 例 115 候选。
- `int1.recheck`：回执状态 `required_checks_passed`，不是整体通过；回执摘要 `f8b017e1…bff82942`，与第一轮是同一份回执。`0.5.0` 新加的各条期望在真实回执上全部成立：工具逐项读到 9 个子项（`checks` 里 7 项全是 `passed`，顶层单列的 `atlas_entries_binding = not_run`、`upstream_recheck_from_source = not_available`），由此推出的状态就是 `required_checks_passed`；读不出的子项 0 个，重复 0 个，清单之外的状态词 0 个；未执行 2 项、不适用 0 项、已执行 7 项，与回执顶层三份清单各是同一批。INT-1 输出的 `fixed_source_recheck` 转述的回执状态与回执相同，本次运行的图谱核对是 `passed`，`every_check_executed_this_run = false`。
- `int1.run`：`unmet_items`、`issue_acceptance` 都是列表；`fixed_source_recheck.receipt_status` 与 `hb-full` 计分里的回执状态同为 `required_checks_passed`。`chain.candidate` 第 4 跳：现场回执、计分、导出清单、重放计分四处的回执摘要相同，四处的回执状态同为 `required_checks_passed`。
- `int3.run`：`integrity_issues`、`verify_issues` 都是空列表。结构校验标签 `research.ranked_replay.freeze+local_mirror`，读自输出的 `int2_validator`。3 份环境记录的标签都与它相同，`environment/freeze.json` 记两套校验各调用 3 次，`score.json` 与 `verify.json` 各 6 次，所以 Markdown 报告里没有出现“留意”。这些仍然是 INT-3 自报的内容：工具没有“INT-2 的校验被调用过”的证据，报告里现在明写了这一句。`int3.verify_custody`：`anchored = true`，执行检查 11 项，跳过 5 项；没有写环境记录（`no_write_requested`）。
- 模块自报的未过项仍是 INT-1 的那 6 条，`totals.module_unmet_items_unreadable` 为空，编号没有重复。前 5 条的编号不变；第 6 条的编号现在带内容摘要，是 `int1:issue_acceptance:4:partial:91225df3db630a11`（第一轮的工具给的是 `int1:issue_acceptance:4:partial`，条目内容没有变）。INT-3 没有报未过项。
- `decide` 用随附的门禁快照，带上第二遍的报告：四个场次均为 `no_go`，阻塞项的条数和代码与第一轮相同，只有上面那一条未过项的编号换了。离线单轮 4 条负面事实、8 条证据缺口；付费三组、两轮、公网各 5 条、8 条。8 条证据缺口是 `head_not_on_git_base`、6 条 `module_unmet_item:*`、`gate_snapshot_unconfirmed`；负面事实与第一轮逐条相同。不带复跑报告再判一次，证据缺口各多一条 `no_independent_rerun_report`（各 9 条），结论同样是 `no_go`。这一轮新加的阻塞项（`git_base_not_default`、`module_unmet_items_unreadable:*`、`module_unmet_item_ids_not_unique`）在真实输出上一条也没有出现。

这一遍没有做的：

- 没有用真实模块、整套 26 步跑一遍 `--git-base HEAD`，也没有用手写的全 `met` 门禁文件再判一次。`--git-base HEAD` 只有两种读数：FakeWorld 的用例，以及一条真实子进程用例（只跑 `selfcheck.runner_dry_run` 一步，核对标准错误、Markdown 和判定里的 `git_base_not_default`），后者在本合并上执行并通过。
- 复核给的构造输入没有在这个合并上用真实模块重放：它们是在 FakeWorld 里改模块输出，修改前在 `eb416b6` 的导出上、修改后在本分支提交 `373b6e1` 之前的工作树上各跑过一遍（三个模块都不在），是调试读数，不属于上面的预演。
- 缺二进制、缺 Lean、旧解释器这几种环境，没有在这个合并上重跑，Python 3.9 这一轮完全没有跑。只在本分支 `47e5c76` 上（三个模块都不在，Python 3.13.18，二进制与 Lean 齐备）跑了：本单的测试文件 92 条里跳过 3 条（等三个模块合入），全量单测 512 条里跳过同样 3 条，失败 0。

#### `bbb951b` 上的读数（本分支 `07f2628`，工具 `0.6.0`）

起因是推送之前最后一轮（第三轮）自动复核的 3 条（见“复核中发现并已处理的问题”里讲第三轮的那一段）：`07f2628` 改工具和测试。预演分支在 `7c69d57` 上再以 `--no-ff` 合并本分支 `07f2628`，没有冲突，合并提交 `bbb951b`；相对 `dev` 仍然只新增 82 个文件，没有改动任何已有文件。**这一小节的读数全部出自这个合并提交。** 这一小节连同本文这一轮的其它改动，由之后一个只改本文的提交写入；26 步预演没有在那个提交之后重跑。

预演之前先在合并上跑了四项检查：本单的测试文件 93 条全部执行，失败 0、跳过 0；全量单测 742 条全部执行，失败 0、跳过 0；`runner-v1` 干跑退出码 0（`verdict = not_run`）；`validate_kb.py --git-base origin/dev` 末行 `OK kb validation passed`。

- 第一遍在预演工作树里，`--role assembler`；第二遍在另一个路径下用 `git clone --no-hardlinks` 新克隆出来、检出同一个提交的检出里，`--role rerunner`（克隆里的 `origin/dev` 从本机取到 `dfa9ed8`）。同一个人、同一台机器、同一份二进制，它只说明工具在一台机器上换一个检出路径，结果不变。
- 两遍都是 26 步 `passed`，`failed`、`skipped`、`not_available` 各 0 步；退出码 0；两遍都是 414 秒；都用默认的 `--git-base origin/dev`，都打印了 `NOT AN ACCEPTANCE RUN`（`git.head_on_base = false`）；两遍开始和结束时工作树都是干净的。
- 全量单测 742 条全部执行，跳过 0（比第二轮多的 1 条是本单这一轮新增的用例）。门控测试 61 条全部执行并通过（推断的 6 条 pm-atlas 用例 6/6，符号链接负例 1/1）。`tests.matrix` 12 条全部通过。矩阵 25 行符合预期，偏离 0 行，取不到实际值 0 行。`hb-full` 六跳相接。
- 两份报告的 `deterministic_sha256` 相同（`f53a56ee174a96bc18f7adf65a898a97dfd49f8e59eaaf8d40d1268000d8d14c`）。它与第二轮的不同是预期之内的：HEAD 不同，工具版本不同，全量单测多 1 条，第 14 步多了一个字段。`compare` 比较 2773 个字段，不一致 0 处，缺口 0 个；加 `--same-binaries` 结论相同。多出的 1 个字段是 `int1.recheck` 的 `receipt_checks.duplicated`（空列表）。`compare` 照角色标记显示 `independent_pair_claimed = true`，这是第 12 节说的局限，**这两遍不是独立复跑**。把第一遍的报告自己当作复跑报告交给 `compare`：输出“同一次运行的副本，不构成独立复跑”。
- 23 例 115 候选：与第 8 节的固定值一致，结论仍是不可测（115 个候选全部被拦截，可计分 0，`reconstruction_rate_top1 = null`）；重新导出的候选集与冻结集逐条相同。
- `int1.recheck`：回执状态 `required_checks_passed`，不是整体通过；回执摘要 `f8b017e1…bff82942`，与前两轮是同一份回执。12 条期望全部成立。工具逐项读到 9 个子项（`checks` 里 7 项全是 `passed`，顶层单列的 `atlas_entries_binding = not_run`、`upstream_recheck_from_source = not_available`），没有哪个编号同时用了两种写法：读到不止一次的编号 0 个，读不出的子项 0 个。INT-1 输出的 `fixed_source_recheck` 转述的回执状态与回执相同，本次运行的图谱核对是 `passed`，`every_check_executed_this_run = false`。Markdown 报告的回执一节写出了判定另记的那一条：`int1:recheck_receipt:required_checks_passed:a81b6798d90575fe`。
- `chain.candidate` 第 4 跳：四处的回执状态同为 `required_checks_passed`。`int3.run`：`integrity_issues`、`verify_issues` 都是空列表，结构校验标签 `research.ranked_replay.freeze+local_mirror`，读自 `int2_validator`；`int3.verify_custody`：`anchored = true`，执行检查 11 项，跳过 5 项，没有写环境记录（`no_write_requested`）。这几处与第二轮相同。
- 报告的 `totals.module_unmet_items` 仍是 INT-1 的那 6 条，编号与第二轮逐条相同；`totals.module_unmet_items_unreadable` 为空。INT-3 没有报未过项。
- `decide` 用随附的门禁快照，带上第二遍的报告：四个场次均为 `no_go`。离线单轮 4 条负面事实、9 条证据缺口；付费三组、两轮、公网各 5 条、9 条。证据缺口比第二轮多的 1 条就是 `module_unmet_item:int1:recheck_receipt:required_checks_passed:a81b6798d90575fe`；其余 8 条（`head_not_on_git_base`、6 条 `module_unmet_item:int1:…`、`gate_snapshot_unconfirmed`）和负面事实与第二轮逐条相同。不带复跑报告再判一次，证据缺口各多一条 `no_independent_rerun_report`（各 10 条），结论同样是 `no_go`。
- 为了在真实输出上看这一条新阻塞项，另用手写的、全部门禁标为 `met` 的门禁文件判了三次（`dev_sha` 填这个合并提交，复跑报告摘要填第二遍的，确认日期填当天）。这些门禁文件只是测试输入，没有任何人确认过其中任何一项，不在仓库里：
  - 一条都不签认：四个场次 `conditional`，9 条证据缺口（`head_not_on_git_base`、`git_base_differs_from_confirmed_dev_sha`、7 条 `module_unmet_item:*`）。
  - 只签认 INT-1 自己报的 6 条：四个场次 `conditional`，剩 3 条，其中一条是回执那一项。签了 `int1:unmet:fixed_source_recheck_not_fully_executed` 并不带走它。
  - 7 条全部签认：四个场次仍是 `conditional`，剩 `head_not_on_git_base` 与 `git_base_differs_from_confirmed_dev_sha`。合入前的运行用默认的基线引用得不到 `go`，这一点没有变。
- 把这次运行留下的真实回执在内存里改成复核指出的形状（两个附加项在 `checks` 里各添一份 `passed`，清单与状态照“整体通过”写），直接交给 `receipt_expectations`，没有整套重跑：顶层两份保持 `not_run` / `not_available` 时，对不上的是 `receipt_status`、`receipt_items_duplicated`、`unexecuted_checks_listed`；顶层两份改成 `failed` 时是 `receipt_status`、`receipt_items_failed`、`receipt_items_duplicated`、`executed_checks_listed`；顶层两份也改成 `passed` 时是 `receipt_items_duplicated`、`executed_checks_listed`。未改动的回执 0 条对不上。这是调试读数。

这一遍没有做的：

- 复核给的构造输入没有用真实模块整套重放。它们是在 FakeWorld 里改模块输出：复核的脚本在本分支提交 `07f2628` 之前的工作树上（工具代码与该提交相同，三个模块都不在）重跑过一遍，结果见“复核中发现并已处理的问题”里讲第三轮的那一段，是调试读数。
- 没有用真实模块、整套 26 步跑一遍 `--git-base HEAD`。
- 缺二进制、缺 Lean、旧解释器这几种环境，没有在这个合并上重跑，Python 3.9 这一轮完全没有跑。只在本分支 `07f2628` 上（三个模块都不在，Python 3.13.18，二进制与 Lean 齐备）跑了：本单的测试文件 93 条里跳过 3 条（等三个模块合入），全量单测 513 条里跳过同样 3 条，失败 0。

三轮预演里都没有发现 INT-1、INT-2、INT-3 的缺陷。记下的事项：

- INT-1 的三处说的是同一件事：未过项 `depends_on_unmerged_pr58`、回执里的 `upstream_recheck_from_source = not_available`，以及新报的 `fixed_source_recheck_not_fully_executed`。#58 合入之前，这几条会一直在，判定也会一直被它们挡住，除非维护者逐条签认。`0.5.0` 及之前，回执这件事在判定里只靠 INT-1 自己报的那条未过项挡着；`0.6.0` 起判定另从回执状态记一条（第 13 节“回执不是整体通过”），INT-1 的清单里有没有那一条都一样。
- 上一次预演记下的 PR #63 两点（README 里的 F 不受测试保护；拒绝方式是未捕获的 `ValueError`）没有变化，PR #63 仍是 `353b662`。

### 第三次合并预演（2026-12-24）

**这仍然是本地的合入前预演，不是验收运行，也不是独立复跑。** 两遍由同一个人在同一台 Linux x86_64 机器上执行，用的是同一份二进制（早先从 `dev@dfa9ed8` 构建的那三个，没有重新构建）；被合并的代码都没有合入 `dev`（PR #63，以及 INT-1、INT-3 的本地分支）。

起因是 INT-1 与 INT-3 在各自最后一轮外部复核之后又有改动：INT-1 `ea34ef8` 变为 `b820c9c`，INT-3 `493c042` 变为 `914ae11`；PR #63 仍是 `353b662`。预演分支 `int/preview-assembly` 只存在于本机，不推送，在 `d82a09a`（第二次预演之后合并本分支 `6c24084` 的那个只带文档改动的合并）上继续以 `--no-ff` 合并，先后四次：

| 合并提交 | 合并进来的 | 在它上面读了什么 |
| :--- | :--- | :--- |
| `101669b` | INT-1 `b820c9c` | 没有读数 |
| `1a3fb45` | INT-3 `914ae11` | 本单的测试文件（失败 1 条，见下） |
| `d383c3f` | 本分支 `0da11fa` | 本单的测试文件与全量单测（各失败同一条，见下） |
| `3b5ac14` | 本分支 `aa45c04` | 四项检查与 26 步预演的全部读数 |

四次合并都没有冲突；合并后相对 `dev` 仍然只新增 82 个文件，没有改动任何已有文件。**下面 26 步预演的读数全部出自合并提交 `3b5ac14`**（本分支 `aa45c04`，工具 `0.6.0`）。这一小节连同本文这一轮的其它改动，由之后一个只改本文的提交写入；26 步预演没有在那个提交之后重跑。

两个模块改动之后，工具有两处没有跟上，都在本分支改了；两处都不是模块的缺陷：

- `1a3fb45` 上（两个模块已是新提交，本分支还是 `6c24084`）：本单的测试文件 93 条里失败 1 条，`test_every_gate_seen_in_the_test_tree_is_in_the_catalogue`。INT-3 `914ae11` 新增的 `test_int3_blind_three_arm.TestArmRejectionAtFreeze.test_evidence_that_cannot_be_listed_is_recorded_as_not_copied` 要建符号链接，建不了时跳过，门控清单里没有它。这是清单过期。`0da11fa` 把它补进清单（`int_modules` 一组，门控 `symlink`）。这个合并上没有跑全量单测。
- `d383c3f` 上（本分支 `0da11fa`）：本单的测试文件 93 条里失败 1 条，`test_silently_gated_tests_only_count_when_the_real_branch_could_run`；全量单测 762 条里失败的也只有这一条，跳过 0。这条用例在 FakeWorld 里数“本机不能建符号链接时有几条门控用例没有执行”，数是照清单写死的；清单多了一条，11 条变 12 条。`aa45c04` 只改了这两个数（带符号链接门控的 10 变 11，没有执行的 11 变 12），断言的方向没有变。
- 此外 `0da11fa` 把 `catalog.py`、`steps.py`、`report.py` 注释里写的模块提交号改成了 `b820c9c`、`914ae11`。改之前逐个核对过：这些注释指的固定值所在的 INT-1 `recheck.py` 在两个提交之间没有改动，`cli.py` 的图谱核对没有改动，INT-3 `int2_binding.py` 的两个标签没有改动。固定值一个没动。

预演之前先在 `3b5ac14` 上跑了四项检查：本单的测试文件 93 条全部执行，失败 0、跳过 0；全量单测 762 条全部执行，失败 0、跳过 0；`runner-v1` 干跑退出码 0（`verdict = not_run`）；`validate_kb.py --git-base origin/dev` 末行 `OK kb validation passed`。全量单测比第二次预演第三轮多的 20 条是两个模块新增的用例（INT-1 5 条，INT-3 15 条）；本单的测试文件仍是 93 条。

- 第一遍在预演工作树里，`--role assembler`；第二遍在另一个路径下用 `git clone --no-hardlinks` 新克隆出来、检出同一个提交的检出里，`--role rerunner`（克隆里的 `origin/dev` 从本机取到 `dfa9ed8`）。同一个人、同一台机器、同一份二进制，它只说明工具在一台机器上换一个检出路径，结果不变。
- 两遍都是 26 步 `passed`，`failed`、`skipped`、`not_available` 各 0 步；退出码 0；418 秒与 419 秒；都用默认的 `--git-base origin/dev`，都打印了 `NOT AN ACCEPTANCE RUN`（`git.head_on_base = false`）；两遍开始和结束时工作树都是干净的。
- 全量单测 762 条全部执行，跳过 0。门控测试 62 条全部执行并通过（推断的 6 条 pm-atlas 用例 6/6，符号链接负例 1/1；`int_modules` 一组 22 条，新补进清单的那一条执行并通过）。`tests.matrix` 12 条全部通过。矩阵 25 行符合预期，偏离 0 行，取不到实际值 0 行。`hb-full` 六跳相接。
- 两份报告的 `deterministic_sha256` 相同（`256cead60656f05cada0e6cd5262753b1f9797346cbab9a18c286fb8f52f500f`）。`compare` 比较 2788 个字段，不一致 0 处，缺口 0 个；加 `--same-binaries` 结论相同。`compare` 照角色标记显示 `independent_pair_claimed = true`，这是第 12 节说的局限，**这两遍不是独立复跑**。把第一遍的报告自己当作复跑报告交给 `compare`：输出“是同一次运行的副本，不构成独立复跑”。
- 23 例 115 候选：与第 8 节的固定值一致，结论仍是不可测（115 个候选全部被拦截，可计分 0，`reconstruction_rate_top1 = null`）；重新导出的候选集与冻结集逐条相同，共同样本 23 例 115 候选。
- `int1.run`：`hb-full` 仍是 `accepted` / `e1_full_reconstruction`，`counts_as_search_success = false`；26 条校准行的类别与原因代码和 `bbb951b` 那一轮逐条相同；`unmet_items`、`issue_acceptance` 都是列表。`report_sha256 = 55c9874985e521b46c9f97b855d0da5f63ad536288f36313310d73a9f2503c31`，`hb-full` 的 `score_sha256 = 613345de642ad7524d8362555b7ea5cf7157c044105020859c49e141cb900a65`，证据包摘要仍是 `a6675ceb…25936`。
- `int1.export_inputs` 与 `int1.score_replay`：`hb-full` 的导出清单里没有 `--trajectory-audit`（INT-1 `b820c9c` 只给带审计的候选加这个参数），第 16 步的命令不用改；重放计分的 `score_sha256` 与导出清单的期望值相同。
- `int1.recheck`：回执状态 `required_checks_passed`，不是整体通过；回执摘要 `f8b017e1…bff82942`，与第二次预演是同一份回执。12 条期望全部成立。工具逐项读到 9 个子项（`checks` 里 7 项全是 `passed`，顶层单列的 `atlas_entries_binding = not_run`、`upstream_recheck_from_source = not_available`），读到不止一次的编号 0 个，读不出的子项 0 个。INT-1 输出的 `fixed_source_recheck` 转述的回执状态与回执相同，本次运行的图谱核对是 `passed`，`every_check_executed_this_run = false`。Markdown 报告的回执一节写出的待签认项是 `int1:recheck_receipt:required_checks_passed:a81b6798d90575fe`，与 `bbb951b` 那一轮的编号相同（回执没有变）。`chain.candidate` 第 4 跳：四处的回执状态同为 `required_checks_passed`。
- `int3.run`：`integrity_issues`、`verify_issues` 都是空列表；`release_sha256`、`freeze_receipt_sha256` 与前几轮相同，`report_sha256 = 21143cf7b215eeb5844cf337309e3f6fa21d28ef7c56c0efc856baa931397118`，`tree_sha256 = 300c4a12117bb8440fcdcf9394f2046e10a96b108aa70d65575ac29580e95790`，`file_count = 91`。结构校验标签 `research.ranked_replay.freeze+local_mirror`，读自输出的 `int2_validator`，旧别名同值。3 份环境记录的标签都与它相同，`environment/freeze.json` 记两套校验各调用 3 次，`score.json` 与 `verify.json` 各 6 次，Markdown 报告里没有出现“留意”；这些仍然是 INT-3 自报的内容，不是证据。输出里的 `billed_tokens_total`：B 组 564，`tokens_measurement_status = simulated`（`493c042` 上这里写的是 `measured`）；A、C 两组是 `null`，`not_measured`。都是合成样例的数，不是真实用量。`int3.verify_custody`：`anchored = true`，执行检查 11 项，跳过 5 项，没有写环境记录（`no_write_requested`）。
- INT-2 的 K、F、报告摘要与第 6 节表里的值相同；`int2.score_without_freeze_pin` 以退出码 1 和既定的报错文字被拒绝，没有写出报告。
- 模块自报的未过项现在是 INT-1 的 7 条，`totals.module_unmet_items_unreadable` 为空，编号没有重复：`int1:unmet:pair_49_does_not_close`、`int1:unmet:no_real_masked_positive`、`int1:unmet:no_autonomous_masked_positive`、`int1:unmet:planted_positive_not_pure_real_corpus`、`int1:unmet:depends_on_unmerged_pr58`、`int1:unmet:fixed_source_recheck_not_fully_executed`、`int1:issue_acceptance:4:not_met:59ab1b7617d215de`。第二条是 `b820c9c` 新报的；最后一条在 `ea34ef8` 上状态是 `partial`、编号是 `int1:issue_acceptance:4:partial:91225df3db630a11`，现在状态是 `not_met`，编号跟着变了。工具没有为这两处改任何代码。INT-3 没有报未过项。
- `decide` 用随附的门禁快照，带上第二遍的报告：四个场次均为 `no_go`。离线单轮 4 条负面事实、10 条证据缺口；付费三组、两轮、公网各 5 条、10 条。10 条证据缺口是 `head_not_on_git_base`、上面 7 条各一条 `module_unmet_item:int1:…`、`module_unmet_item:int1:recheck_receipt:required_checks_passed:a81b6798d90575fe`、`gate_snapshot_unconfirmed`；比 `bbb951b` 那一轮多的 1 条就是 `no_real_masked_positive`。负面事实与前几轮逐条相同：`gate_not_met:int_modules_merged_same_sha`、`gate_not_met:issue35_semantic_export_merged`、`gate_not_met:independent_rerunner`、`gate_not_met:issue36_independent_sealing`，付费三组另加 `gate_not_met:issue40_budget`，两轮另加 `gate_not_met:issue37_recovery`，公网另加 `gate_not_met:issue38_dual_identity_receipts`。不带复跑报告再判一次，证据缺口各多一条 `no_independent_rerun_report`（各 11 条），结论同样是 `no_go`。

与 `bbb951b` 那一轮的报告逐字段对了一遍（用一段临时脚本把两份报告的确定性段摊平了比，不属于工具，也不在仓库里）。除 HEAD 之外，不同的地方只有下面这些，都来自两个模块的改动和补进清单的那一条用例：

- INT-1：`report_sha256`、`scores_sha256`、`hb-full` 的 `score_sha256` 与 `receipts.reconstruction_sha256` 换了值；`findings` 多一个键 `real_masked_positive_found`（`false`）；`unmet_items` 多一条 `no_real_masked_positive`，排在第二；`issue_acceptance` 第 4 项的状态从 `partial` 变为 `not_met`。
- INT-3：`report_sha256`、`tree_sha256` 换了值，`int3.verify_custody` 复算出的报告摘要跟着换；B 组的 `tokens_measurement_status` 从 `measured` 变为 `simulated`。
- 工具一侧：`tests.gated` 多一条用例，命令行多一个编号；全量单测的条数从 742 变为 762；`totals.module_unmet_items` 多一条、换一条编号。
- `compare` 的字段数从 2773 变为 2788。多的 15 个是：一条门控用例的 8 个字段、命令行里的 1 个编号、`findings` 的 1 个键、`unmet_items` 的 1 条、`totals` 里新未过项的 4 个字段。

这一遍没有做的：

- 没有用手写的全 `met` 门禁文件再判一次，也没有用真实模块、整套 26 步跑一遍 `--git-base HEAD`。
- 缺二进制、缺 Lean、旧解释器这几种环境，没有在这个合并上重跑，Python 3.9 这一轮完全没有跑。只在本分支 `aa45c04` 的检出上（三个模块都不在，Python 3.13.18，二进制与 Lean 齐备；跑的时候检出里另有本文未提交的改动）跑了：本单的测试文件 93 条里跳过 3 条（等三个模块合入），全量单测 513 条里跳过同样 3 条，失败 0。
- 两个模块这次新增的路径，工具没有走到，也没有为它们加步骤或期望：INT-1 的 `score --trajectory-audit`、带审计的 `generator-k3` 候选，以及计分输出里新增的 `trajectory_audit`、`evidence_derivation` 等键；INT-3 的 `freeze --record-arm-rejections` 和拒收记录（公开样例的 `run` 不带这个开关）。这些路径在这里只由两个模块自己的测试覆盖，它们在全量单测里执行并通过。
- 两个模块的改动本身没有在这里复核；工具只核对它读的那些字段。

这一次预演里没有发现 INT-1、INT-2、INT-3 的缺陷。记下的事项：

- INT-1 自报的未过项从 6 条变成 7 条，一项验收从 `partial` 改记 `not_met`。这是 INT-1 自己把“真实遮蔽正例”这一项写成未满足，工具只转录。验收项的编号带状态和内容摘要，所以对旧编号的签认不会带到新编号上。
- 第二次预演记下的几点没有变化：#58 合入之前 INT-1 的三处（`depends_on_unmerged_pr58`、回执里的 `upstream_recheck_from_source = not_available`、`fixed_source_recheck_not_fully_executed`）一直在；PR #63 仍是 `353b662`，README 里的 F 不受测试保护，拒绝方式是未捕获的 `ValueError`。

### 第四次合并预演（2026-12-24）

**这仍然是本地的合入前预演，不是验收运行，也不是独立复跑。** 两遍由同一个人在同一台 Linux x86_64 机器上执行，用的是同一份二进制（早先从 `dev@dfa9ed8` 构建的那三个，没有重新构建）；被合并的代码都没有合入 `dev`（PR #63，以及 INT-1、INT-3 的本地分支）。

起因是提交之前的第四轮自动复核（见“复核中发现并已处理的问题”里讲第四轮的那一段）：`f71a359` 改工具和测试，工具版本升为 `0.7.0`。预演分支 `int/preview-assembly` 只存在于本机，不推送，在 `2b4e336`（第三次预演之后合并本分支 `6081f63` 的那个只带文档改动的合并，本文没有记它上面的读数）上再以 `--no-ff` 合并本分支 `f71a359`，没有冲突，合并提交 `189e683`；相对 `dev` 仍然只新增 82 个文件，没有改动任何已有文件。三个模块与第三次预演是同一批提交：INT-1 `b820c9c`、PR #63 `353b662`、INT-3 `914ae11`。**这一小节的读数全部出自合并提交 `189e683`**（本分支 `f71a359`，工具 `0.7.0`）。这一小节由之后一个只改本文的提交写入；26 步预演没有在那个提交之后重跑。

预演之前先在 `189e683` 上跑了四项检查：本单的测试文件 98 条全部执行，失败 0、跳过 0；全量单测 767 条全部执行，失败 0、跳过 0；`runner-v1` 干跑退出码 0（`verdict = not_run`）；`validate_kb.py --git-base origin/dev` 末行 `OK kb validation passed`。全量单测比第三次预演多的 5 条是本单这一轮新增的用例。

- 第一遍在预演工作树里，`--role assembler`；第二遍在另一个路径下用 `git clone --no-hardlinks` 新克隆出来、检出同一个提交的检出里，`--role rerunner`。同一个人、同一台机器、同一份二进制，它只说明工具在一台机器上换一个检出路径，结果不变。
- 第二遍启动过两次。头一次克隆里没有 `origin/dev`（克隆之后漏了从本机取这个引用）：`git.base_sha` 是 `null`，`selfcheck.validate_kb` 失败（`nonzero_exit:1`），25 步 `passed`、1 步 `failed`，退出码 1。这是操作上的失误，不是工具或模块的问题；那份报告没有用于下面任何读数。取到 `origin/dev`（`dfa9ed8`）之后换一个空的输出目录重跑，下面说的第二遍都是重跑的这一次。
- 两遍都是 26 步 `passed`，`failed`、`skipped`、`not_available` 各 0 步；退出码 0；424 秒与 425 秒；都用默认的 `--git-base origin/dev`，都打印了 `NOT AN ACCEPTANCE RUN`（`git.head_on_base = false`）；两遍开始和结束时工作树都是干净的。
- 全量单测 767 条全部执行，跳过 0。门控测试 62 条全部执行并通过（推断的 6 条 pm-atlas 用例 6/6，符号链接负例 1/1；`int_modules` 一组 22 条）。`tests.matrix` 12 条全部通过。矩阵 25 行符合预期，偏离 0 行，取不到实际值 0 行。`hb-full` 六跳相接。
- 两份报告的 `deterministic_sha256` 相同（`e1b41d2d7619002bc3d96b1e712c4b53c463cc54ed370d95bdb1c81bfbb6650c`）。`compare` 比较 2790 个字段，不一致 0 处，缺口 0 个；加 `--same-binaries` 结论相同。`compare` 照角色标记显示 `independent_pair_claimed = true`，这是第 12 节说的局限，**这两遍不是独立复跑**。把第一遍的报告自己当作复跑报告交给 `compare`：输出“是同一次运行的副本，不构成独立复跑”。
- `0.7.0` 新加的两处：两份报告的 `child_imports` 都是 `{"package": "research", "only_from_checkout": true}`，`modules_present` 三项都是 `true`；`local.child_imports` 里子进程读到的目录各只有一个，就是各自检出的 `research/`，没有设置任何导入路径环境变量。
- 23 例 115 候选：与第 8 节的固定值一致，结论仍是不可测（115 个候选全部被拦截，可计分 0，`reconstruction_rate_top1 = null`）；重新导出的候选集与冻结集逐条相同，共同样本 23 例 115 候选。
- 三个模块一侧的读数与第三次预演逐项相同：INT-1 的 `report_sha256 = 55c98749…03c31`、证据包摘要 `a6675ceb…25936`；`int1.recheck` 的回执状态 `required_checks_passed`、回执摘要 `f8b017e1…bff82942`，12 条期望全部成立，逐项读到 9 个子项（`checks` 里 7 项全是 `passed`，顶层单列的两项是 `not_run` 与 `not_available`），读到不止一次的编号 0 个，读不出的子项 0 个；INT-2 的 K、F、报告摘要与第 6 节表里的值相同，`int2.score_without_freeze_pin` 以退出码 1 被拒绝；INT-3 的四个摘要与第 6 节表里的值相同，`file_count = 91`，结构校验标签 `research.ranked_replay.freeze+local_mirror`（读自 `int2_validator`），`int3.verify_custody` 的 `anchored = true`，执行检查 11 项，跳过 5 项。
- 模块自报的未过项仍是 INT-1 的那 7 条，编号与第三次预演逐条相同；`totals.module_unmet_items_unreadable` 为空。Markdown 报告的回执一节写出的待签认项仍是 `int1:recheck_receipt:required_checks_passed:a81b6798d90575fe`。
- `decide` 用随附的门禁快照，带上第二遍的报告：四个场次均为 `no_go`。离线单轮 4 条负面事实、10 条证据缺口；付费三组、两轮、公网各 5 条、10 条；阻塞项的代码与第三次预演逐条相同，只有 `head_not_on_git_base` 的说明文字里的 HEAD 换了。不带复跑报告再判一次，证据缺口各多一条 `no_independent_rerun_report`（各 11 条），结论同样是 `no_go`。

与第三次预演（`3b5ac14`）第一遍的报告逐字段对了一遍（用一段临时脚本把两份报告的确定性段摊平了比，不属于工具，也不在仓库里）。不同的地方只有四类：HEAD（4 处：`git.head_sha`、`git.head_sha_at_end`、第 1 步输出里的 HEAD、第 8 步命令行里的提交号）；`tool_version`；新增的 `child_imports` 两个字段；全量单测的条数从 762 变为 767（第 4 步输出和 `totals` 里各两个字段）。各步的状态、原因代码、期望和其余计数没有一处不同。`compare` 的字段数从 2788 变为 2790，多的就是那两个新字段。

复核给的复现也在修改后重放了（`--only` 选 INT-2 的五步和 INT-3 的两步；修改前在 `6081f63` 上的读数见“复核中发现并已处理的问题”里讲第四轮的那一段）：

- 在本分支 `f71a359` 的检出里（三个模块都不在），`PYTHONPATH` 指向预演检出：退出码 2，标准错误点名预演检出的 `research` 目录，输出目录是空的。
- 在预演检出里，`PYTHONPATH` 指向另一个路径下同一提交的克隆：同样退出码 2，输出目录是空的。内容相同也不行，工具只认本检出这一个目录。
- 在预演检出里，`PYTHONPATH` 指向预演检出自己：照常执行，选中的 7 步 `passed`，`local.child_imports` 记下了 `PYTHONPATH` 这个名字。

这一遍没有做的：

- 没有用手写的全 `met` 门禁文件再判一次，也没有用真实模块、整套 26 步跑一遍 `--git-base HEAD`。
- 导入位置的核对，真实环境里只试了 `PYTHONPATH` 这一种。已安装的同名包、`.pth` 文件、`PYTHONSAFEPATH`、检出里指到外面的符号链接，只在用例里构造过（探针的输出是替身给的，或在临时目录里造的假检出），没有在真实检出上试。
- 缺二进制、缺 Lean、旧解释器这几种环境，没有在这个合并上重跑。只在本分支 `f71a359` 的检出上（三个模块都不在）跑了：Python 3.13.18、二进制与 Lean 齐备时，本单的测试文件 98 条里跳过 3 条（等三个模块合入），全量单测 518 条里跳过同样 3 条，失败 0；Python 3.9.25、空环境（`PATH=/usr/bin:/bin`，没有二进制、没有 Lean）时，本单的测试文件 98 条里跳过 6 条，失败 0。
- 没有在 Windows 上试过新加的核对（它用到 `os.path.realpath` 与 `os.path.samefile`）。
- 第三次预演里“没有走到”的那几条模块路径，这一次同样没有走到。

这一次预演里没有发现 INT-1、INT-2、INT-3 的缺陷。第三次预演记下的事项没有变化。

### 第五次合并预演（2026-12-24）

**这仍然是本地的合入前预演，不是验收运行，也不是独立复跑。** 两遍由同一个人在同一台 Linux x86_64 机器上执行，用的是同一份二进制（早先从 `dev@dfa9ed8` 构建的那三个，没有重新构建）；被合并的代码都没有合入 `dev`（PR #63，以及 INT-1、INT-3 的本地分支）。

起因是 INT-1 在又一轮复核之后有改动：`b820c9c` 变为 `4f24c2e`（自由陈述与隐藏记录怎么比，多了两条规则和三个原因代码；报告多了 `premise_name_reference_scan` 一块）。INT-3 仍是 `914ae11`，PR #63 仍是 `353b662`。预演分支 `int/preview-assembly` 只存在于本机，不推送，在 `801e6d8`（第四次预演之后合并本分支 `ba7fd0d` 的那个只带文档改动的合并，本文没有记它上面的读数）上继续以 `--no-ff` 合并，先后两次：

| 合并提交 | 合并进来的 | 在它上面读了什么 |
| :--- | :--- | :--- |
| `adefddf` | INT-1 `4f24c2e` | 本单的测试文件（失败 1 条，见下） |
| `cad27f2` | 本分支 `bde09dc` | 四项检查与 26 步预演的全部读数 |

两次合并都没有冲突；合并后相对 `dev` 仍然只新增 82 个文件，没有改动任何已有文件。**下面 26 步预演的读数全部出自合并提交 `cad27f2`**（本分支 `bde09dc`，工具 `0.7.0`）。这一小节连同本文这一轮的其它改动，由之后一个只改本文的提交写入；26 步预演没有在那个提交之后重跑。

INT-1 改动之后，工具有一处没有跟上，在本分支改了；它不是模块的缺陷：

- `adefddf` 上（INT-1 已是新提交，本分支还是 `ba7fd0d`）：本单的测试文件 98 条里失败 1 条，`test_every_gate_seen_in_the_test_tree_is_in_the_catalogue`。INT-1 `4f24c2e` 新增两条要槽位 Lean 才执行、没有 Lean 时跳过的用例，门控清单里没有它们：`test_int1_multi_premise.HopByHopTests.test_slot_lean_agrees_on_identifier_characters_and_elides_proof_terms` 与 `test_int1_multi_premise.CommittedArtifactTests.test_no_committed_declaration_has_a_hypothesis_that_its_statement_depends_on`。这是清单过期。`bde09dc` 把它们补进清单（`int_modules` 一组，门控 `lean`）。这个合并上没有跑全量单测。
- 这一次不用改测试文件：两条新用例的门控是 Lean；第三次预演时要改的那两个数只数带符号链接门控的用例，没有变。`cad27f2` 上本单的测试文件全部通过（见下）。
- 此外 `bde09dc` 把 `catalog.py`、`steps.py`、`report.py` 注释里写的 INT-1 提交号改成了 `4f24c2e`。改之前核对过：这些注释指的固定值所在的 INT-1 `recheck.py` 与 `cli.py` 在两个提交之间没有改动，INT-1 的 `unmet_items` 里仍有 `fixed_source_recheck_not_fully_executed`。固定值一个没动。

预演之前先在 `cad27f2` 上跑了四项检查：本单的测试文件 98 条全部执行，失败 0、跳过 0；全量单测 776 条全部执行，失败 0、跳过 0；`runner-v1` 干跑退出码 0（`verdict = not_run`）；`validate_kb.py --git-base origin/dev` 末行 `OK kb validation passed`。全量单测比第四次预演多的 9 条都是 INT-1 新增的用例（它的测试文件从 102 条变为 111 条）；本单的测试文件仍是 98 条。

- 第一遍在预演工作树里，`--role assembler`；第二遍在另一个路径下用 `git clone --no-hardlinks` 新克隆出来、检出同一个提交的检出里，`--role rerunner`（克隆里的 `origin/dev` 从本机取到 `dfa9ed8`，这一次在启动之前就取了）。同一个人、同一台机器、同一份二进制，它只说明工具在一台机器上换一个检出路径，结果不变。
- 两遍都是 26 步 `passed`，`failed`、`skipped`、`not_available` 各 0 步；退出码 0；442 秒与 443 秒；都用默认的 `--git-base origin/dev`，都打印了 `NOT AN ACCEPTANCE RUN`（`git.head_on_base = false`）；两遍开始和结束时工作树都是干净的。
- 全量单测 776 条全部执行，跳过 0。门控测试 64 条全部执行并通过（推断的 6 条 pm-atlas 用例 6/6，符号链接负例 1/1；`int_modules` 一组 24 条，新补进清单的两条执行并通过）。`tests.matrix` 12 条全部通过。矩阵 25 行符合预期，偏离 0 行，取不到实际值 0 行。`hb-full` 六跳相接。
- 两份报告的 `deterministic_sha256` 相同（`54c1b53ff6ec005e8048bd1b49a0d85f2a1623d962e29ff8c934cf45b36263b1`）。`compare` 比较 2808 个字段，不一致 0 处，缺口 0 个；加 `--same-binaries` 结论相同。`compare` 照角色标记显示 `independent_pair_claimed = true`，这是第 12 节说的局限，**这两遍不是独立复跑**。把第一遍的报告自己当作复跑报告交给 `compare`：输出“是同一次运行的副本，不构成独立复跑”。
- 两份报告的 `child_imports` 都是 `{"package": "research", "only_from_checkout": true}`，`modules_present` 三项都是 `true`；`local.child_imports` 里子进程读到的目录各只有一个，就是各自检出的 `research/`，没有设置任何导入路径环境变量。
- 23 例 115 候选：与第 8 节的固定值一致，结论仍是不可测（115 个候选全部被拦截，可计分 0，`reconstruction_rate_top1 = null`）；重新导出的候选集与冻结集逐条相同，共同样本 23 例 115 候选。
- `int1.run`：`report_sha256 = f5a65b1d8448dec25af0d805b8d7fba9e1eabafaf6eafa6992846ee22ee324ae`（`b820c9c` 上是 `55c98749…03c31`），与 INT-1 提交的报告相同（`report_matches_committed = true`）。`hb-full` 仍是 `accepted` / `e1_full_reconstruction`，`counts_as_search_success = false`，`score_sha256 = 613345de642ad7524d8362555b7ea5cf7157c044105020859c49e141cb900a65`，没有变；计分 100 条，`scores_sha256`、证据包摘要 `a6675ceb…25936`、26 条校准行的类别与原因代码都与第四次预演逐项相同。
- `int1.recheck`：回执状态 `required_checks_passed`，不是整体通过；回执摘要 `f8b017e1…bff82942`，与前几次预演是同一份回执。12 条期望全部成立，逐项读到 9 个子项（`checks` 里 7 项全是 `passed`，顶层单列的两项是 `not_run` 与 `not_available`），读到不止一次的编号 0 个，读不出的子项 0 个。本次运行的图谱核对是 `passed`，`every_check_executed_this_run = false`。`chain.candidate` 第 4 跳：四处的回执状态同为 `required_checks_passed`。
- INT-2 的 K、F、报告摘要与第 6 节表里的值相同，`int2.score_without_freeze_pin` 以退出码 1 被拒绝、没有写出报告；INT-3 的四个摘要与第 6 节表里的值相同，`file_count = 91`，结构校验标签 `research.ranked_replay.freeze+local_mirror`（读自 `int2_validator`），`int3.verify_custody` 的 `anchored = true`，执行检查 11 项，跳过 5 项。
- 模块自报的未过项仍是 INT-1 的那 7 条，编号与第三、第四次预演逐条相同；`totals.module_unmet_items_unreadable` 为空。INT-1 这次改了第一条未过项的说明文字和一项验收的 `finding` 文字，代码和状态没有改；工具的编号不取这些文字，所以没有变。待签认的回执一项仍是 `int1:recheck_receipt:required_checks_passed:a81b6798d90575fe`。
- `decide` 用随附的门禁快照，带上第二遍的报告：四个场次均为 `no_go`。离线单轮 4 条负面事实、10 条证据缺口；付费三组、两轮、公网各 5 条、10 条；阻塞项的代码与第四次预演逐条相同。不带复跑报告再判一次，证据缺口各多一条 `no_independent_rerun_report`（各 11 条），结论同样是 `no_go`。

与第四次预演（`189e683`）第一遍的报告逐字段对了一遍（用一段临时脚本把两份报告的确定性段摊平了比，不属于工具，也不在仓库里）。不同的地方只有四类：HEAD（4 处：`git.head_sha`、`git.head_sha_at_end`、第 1 步输出里的 HEAD、第 8 步命令行里的提交号）；INT-1 的 `report_sha256`（1 处）；全量单测的条数从 767 变为 776（第 4 步输出和 `totals` 里各两个字段）；`tests.gated` 多两条用例（用例数 62 变 64、`int_modules` 一组 22 变 24，命令行多两个编号，清单里排在它们后面的用例位置顺延）。按用例编号对：原有的 62 条逐条相同，多出的就是那两条。各步的状态、原因代码、期望和其余读数没有一处不同。`compare` 的字段数从 2790 变为 2808，多的 18 个是两条门控用例各 8 个字段和命令行里的 2 个编号。

这一遍没有做的：

- 没有用手写的全 `met` 门禁文件再判一次，也没有用真实模块、整套 26 步跑一遍 `--git-base HEAD`。第四次预演里重放过的 `PYTHONPATH` 三种情形，这一次没有重放。
- 缺二进制、缺 Lean、旧解释器这几种环境，没有在这个合并上重跑。只在本分支 `bde09dc` 的检出上（三个模块都不在；跑的时候检出里另有本文未提交的改动）跑了：Python 3.13.18、二进制与 Lean 齐备时，本单的测试文件 98 条里跳过 3 条（等三个模块合入），全量单测 518 条里跳过同样 3 条，失败 0；Python 3.9.25、空环境（`PATH=/usr/bin:/bin`，没有二进制、没有 Lean）时，本单的测试文件 98 条里跳过 6 条，失败 0。
- INT-1 这次新增的路径，工具没有走到，也没有为它们加步骤或期望：自由陈述的三个原因代码（`free_statement_references_premise_name`、`free_statement_text_omits_a_term`、`free_statement_let_binding_not_comparable`）、计分输出里随之多出的键、报告里的 `premise_name_reference_scan` 与 `pair_trace` 新增的键。工具走的 `hb-full` 是带声明的候选，不经过这些规则。这些路径在这里只由 INT-1 自己的测试覆盖，它们在全量单测里执行并通过。第三次预演里“没有走到”的那几条模块路径，这一次同样没有走到。
- INT-1 的改动本身没有在这里复核；工具只核对它读的那些字段。

这一次预演里没有发现 INT-1、INT-2、INT-3 的缺陷。记下的事项：

- INT-1 `4f24c2e` 在自己的报告（`limits`，现在 15 条）和说明文档里写明还有一类会误收的自由陈述没有处理：隐式参数与实例参数指向某条前提时，打印出来的文本不留记号，两条不同的陈述会被当成同一条。按 INT-1 的说明，已提交的语料里没有真实样例：证据包里的 48 条声明在内核里查过（隐式参数与实例参数也算在内），0 条是这种情形。这一条只写在 `limits` 里，不在 `unmet_items` 或 `issue_acceptance` 里；工具只转录后两个字段，所以它**不在**本工具的报告里，也不进判定。要不要把它算作开测之前的阻塞项，由维护者看 INT-1 的文档决定，工具不替人判断。
- 第三次预演记下的其它事项没有变化：#58 合入之前 INT-1 的三处（`depends_on_unmerged_pr58`、回执里的 `upstream_recheck_from_source = not_available`、`fixed_source_recheck_not_fully_executed`）一直在；PR #63 仍是 `353b662`，README 里的 F 不受测试保护，拒绝方式是未捕获的 `ValueError`。

### 门控清单的完整性改在总装时核对（2026-12-25）

**这一小节记的是工具的一次改动和它的起因，不是验收运行，也不是独立复跑。** 小节末尾有一次调试运行的读数，出自 `927dc31`；那段读数由之后一个只改本文的提交写入，26 步没有在那个提交之后为本文重跑。

起因：本单经 #77 合入之后，`dev@84fbd75` 上本单的测试文件失败 1 条，`test_every_gate_seen_in_the_test_tree_is_in_the_catalogue`。它扫描仓库里所有的 `tests/test_*.py`；#66 合入的 `test_swarm_review_packet.ReviewPacketTests.test_linked_copy_rejected` 靠硬链接，文件系统不支持时跳过，门控清单里没有它。#77 的 CI 是在 #66 合入之前跑的，所以合入前没有发现。`4b352d6` 把这一条补进清单（45 项变 46 项），那条用例恢复通过。

这是同一件事第三次发生：第三次、第五次合并预演里（`1a3fb45`、`adefddf`），别的模块新增带门控的用例之后，也是这条用例失败、补清单了事。前两次在合入前的预演分支上，只有本单的作者看得到；这一次在 `dev` 上，表现为整个仓库的单测变红，而红的原因是别人的 PR 里一条写得没有问题的用例。旁边的 `test_gated_catalogue_lists_the_inferred_six_plus_one_and_its_ids_exist` 是反方向的同一种耦合：别人给清单里的一条用例改名，仓库的单测同样变红。补清单治不了这个：只要这两条断言还对着整棵测试树，下一个新增或改名带门控用例的 PR 还会遇到。

改动（工具版本 `0.8.0`，规则见第 7 节）：

- 扫描器从测试文件移到 `research/assembly/gate_scan.py`，扫描规则没有改。测试里写死的两份例外（“看得到但不是门控”四条、“替身二进制”一条）和“不扫描本单自己的测试文件”移进 `gated_tests.json` 的 `scan_exceptions`，逐条带理由。
- 第 11 步对着被总装的检出做这遍扫描，结果写进报告的确定性段。清单不完整时这一步 `failed`（`gated_catalogue_incomplete:<数>`），`run` 以 1 退出，判定到不了 `go`。清单里的编号在文件里找不到，原有的行为不变（探针报 `test_id_not_found`，整步 `tests_failed:<数>`），扫描另在 `ids_not_found` 里静态地列出来。对不上的例外只记录和提示（理由见第 7 节）。
- 新增子命令 `check-catalogue`：只做这遍静态扫描，不执行测试；清单完整退出码 0，不完整 1，用法或输入不可用 2。
- `decide` 新增五个证据缺口代码（第 13 节）：四类不完整的条目各一个，逐条点名；第 11 步执行了而报告里读不出扫描结果时一个（`0.8.0` 之前的工具出的报告就是这样）。
- 单测不再读别人的测试文件：上面两条用例改写为在合成的测试树上验证扫描与对照、第 11 步的四种情形（完整、清单外的用例、没有声明的门控、对不上的例外）、报告、对齐、判定和 `check-catalogue`；清单文件自己的形状（推断的 6 + 1、分组、编号不重复、例外带理由、`RealStepTests` 整类收录）仍在单测里核对。本单的测试文件从 98 条变为 118 条。其中一条加在 `RealStepTests` 里，这个类在门控清单里按整类收录，所以清单仍是 46 项，第 11 步展开后从 65 条变为 66 条。
- 顺带处理对 `4b352d6` 的两条模型复核意见（出自本单作者一侧的自动化会话让模型做的复核，不是 PR #78 上的人工复审：#78 在 GitHub 上只有一条批准，没有复审正文以外的评论，也没有行内意见）。其一，硬链接用例的跳过原文（`filesystem lacks hard links: …`，后面是操作系统的报错和临时路径）此前归不了类，记 `skip_reason_unclassified`；路径里碰巧有“Lean”“pm-atlas”字样时还会被认成 `lean_unavailable` 或 `binary_missing:PM_ATLAS_BIN`。现在有专门的原因代码 `hardlink_not_supported`，关键词排在最前。其二，这条用例调用 `Path.hardlink_to`（3.10 才有），3.9 上报 `AttributeError`，第 11 步此前记 `failed`（`test_error`）；现在只认这一句报错原文、只在低于 3.10 的解释器上认，记 `not_available`（`python_too_old`），没有把整个测试文件列进 `catalog.MODERN_PYTHON_TEST_MODULES`（那样会连别的报错一起放过）。第 4 步的全量单测在 3.9 上照旧失败（第 2 节）。

没有改的：26 步及其顺序与编号；原有的报告字段、四种状态、各子命令原有的退出码；原有的原因代码（只有 `python_too_old` 的说明文字多了半句）；门控清单的 46 项；矩阵、候选链、对齐和四个场次的最低门禁。

提交之前在工作树上核对过的（都不是验收结果）：对真实的 `tests/`，`check-catalogue` 退出码 0，扫描 37 个文件（本单的测试文件按清单不扫描），看到带门控迹象的用例 63 条，Python 3.13 与 3.9 上 `seen_sha256` 相同；把 `tests/` 复制到仓库之外、加一个带 `PM_ATLAS_BIN` 跳过的测试文件，对着那份副本 `check-catalogue` 退出码 1，`UNCATALOGUED` 一行点名那条用例。

调试运行的读数（**不是验收运行**：HEAD 不在 `origin/dev` 上，`run` 打印了 `NOT AN ACCEPTANCE RUN`；同一个人、同一台 Linux x86_64 机器跑了一遍，没有复跑）。出自本分支的 `927dc31`，工作树干净，Python 3.13.18，槽位 Lean 可用，三个二进制是本机早先构建好的那三个（本机环境脚本的说明写的是从 `dev@dfa9ed8` 构建；这一次没有重新构建，也没有另行核对它们的来源，pm-atlas 的 SHA-256 以 `1e03e0aead29` 开头）；INT-1、INT-2、INT-3 三个模块都在这个提交上：

- 本单的测试文件 118 条：这个环境里全部执行，失败 0、跳过 0；Python 3.9.25 的空环境（`PATH=/usr/bin:/bin`，没有二进制、没有 Lean）里跳过 5 条，失败 0。全量单测 933 条全部执行，失败 0、跳过 0。`runner-v1` 干跑退出码 0（`verdict = not_run`）；`validate_kb.py --git-base origin/dev` 末行 `OK kb validation passed`。
- `run --role assembler`：退出码 0；26 步 `passed`，`failed`、`skipped`、`not_available` 各 0 步；558 秒（一次的读数）；开始和结束时工作树干净；`deterministic_sha256 = ec17c1a91a99b2619efc8bf4ec08e600bb4c9dc3d76562997d45b50131981fdb`。全量单测 933 条，门控测试 66 条全部执行并通过（推断的 6 条 pm-atlas 用例 6/6，符号链接负例 1/1），矩阵 25 行符合预期，模块自报的未过项 7 条（都是 INT-1 的），`uncatalogued_skips` 为空。
- 第 11 步的扫描：`complete = true`，扫描 37 个文件（本单的测试文件按清单不扫描），看到带门控迹象的用例 63 条，五份清单都是空的，`seen_sha256 = 033d66516b8b323f7964d0aa87cd5692a4e7804e52d49773a1b945b1ae1ae9ba`。
- 反向核对：临时往 `tests/` 里放一个清单外的、缺 `PM_ATLAS_BIN` 时跳过的用例（没有提交，用完删掉）。`check-catalogue` 退出码 1，点名那条用例；`run --only tests.gated` 退出码 1，第 11 步 `failed`（`gated_catalogue_incomplete:1`），清单里的 66 条照样全部执行并通过。
- 这一次没有做的：没有第二遍运行，没有 `compare`，没有 `decide`；缺二进制、缺 Lean 或旧解释器的环境里没有跑 26 步；没有在 Windows 上跑。

仍然如实留着的：

- 扫描是静态的，只认第 7 节列的那几种迹象。靠硬链接、目录权限位、别的模块间接读环境变量的门控，扫描看不到；这次的 #66 用例是因为它会 `skipTest` 才被看到。这类漏网的要等第 4 步在缺条件的环境里真的跳过，才出现在 `uncatalogued_skips` 里。
- 完整性从“每次推送都查”变成“总装时查，或有人跑 `check-catalogue` 时查”。两次总装之间清单可以是过期的，没有任何东西会提醒；过期的清单会让下一次总装的第 11 步失败。这是有意的取舍。
- 例外按编号，不按内容：被例外放过的用例以后改成真带门控，扫描不会发现（第 7 节）。
- 本文第 0 节与本节开头“今天的状态”写的仍是合入之前的情形，这次没有改写。

### 对齐 INT-3 合入后的改动，钉住 INT-2 的三个摘要（2026-12-25）

**这一小节记的是工具的一次改动和它的起因，不是验收运行，也不是独立复跑。**

起因：三个模块与本工具合入 `dev` 之后（`84fbd75`），INT-3 做了合入后的后续改动（#61）：删掉 INT-2 结构规则的本地镜像 `ranked_replay_mirror.py`，`int2_binding.py` 直接调用 `research.ranked_replay.freeze`；结构校验的标签从 `research.ranked_replay.freeze+local_mirror` 变成单一的字面值 `research.ranked_replay.freeze`；标准输出里的旧键 `int2_validator_stdout_only` 删除；未作答的行可以带自报原因 `status_reason`，冻结回执逐题钉住；合成样例重新生成。本工具钉着的还是改动之前的样子，把两边的改动合到一起（`e940a34`）之后：

- `RealStepTests.test_real_int3_run_and_custody_verify` 失败：`int3.run` 是 `failed`（`expectation_mismatch:int2_validator`），因为 `catalog` 里钉的还是带 `+local_mirror` 的旧标签。本单的测试文件 118 条里只有这 1 条失败。
- `check-catalogue` 退出码 1：`ID-NOT-FOUND test_int3_blind_three_arm.TestInt2Binding.test_mirror_and_real_ranked_replay_validator_agree_on_every_tamper_case`（这条用例随镜像一起删除了）。这一条不让单测变红，它会让总装的第 11 步失败，这正是 `0.8.0` 的设计。
- 不报错但已经过期的：`catalog.INT3_VALIDATOR_KEYS` 还列着删掉的旧键；`steps.py`、`report.py` 里读旧别名的分支和“INT-2 不在时 INT-3 只用镜像，照样通过”的假设（现在 INT-3 没有 INT-2 就以退出码 3 报 `int2_interface_drift`）；门控清单里另一条 INT-3 用例已经没有跳过分支，却仍按 `module:research.ranked_replay` 门控收录。

改动（工具版本 `0.9.0`）：

- `catalog.INT3_VALIDATOR = "research.ranked_replay.freeze"`，第 23 步无条件核对输出的 `int2_validator` 等于它；读到别的值或读不到都是 `failed`（`expectation_mismatch:int2_validator`）。读旧别名的分支、`int2_validator_key`、`int2_on_this_sha` 两个输出字段和 `catalog.INT3_VALIDATOR_KEYS` 删除。
- **INT-2 不在本 SHA 上时，INT-3 的两步是什么。** INT-3 现在没有 INT-2 跑不了。沿用工具已有的模块前置条件：第 23、24 步把 INT-3 和 INT-2 都列为前置模块，缺哪个就记 `not_available`（`module_not_on_this_sha:<缺的那个>`），命令不启动，先查 INT-3 自己。这样它既不会被记成通过，也不会被记成 INT-3 在这个 SHA 上的失败。INT-2 在本 SHA 上而 INT-3 仍报接口变了，命令照常启动，记 `failed`（`nonzero_exit:3`）。Markdown 报告在这两步没有执行时写明原因。
- INT-3 的测试文件导入时就要 INT-2。INT-2 不在本 SHA 上时，第 11、25 步里它的用例记 `not_available`（`module_not_on_this_sha:research.ranked_replay`），规则见第 7 节；此前靠跳过原文归类的那个关键词（`research.ranked_replay 不可导入`）已经没有用例会打印，删除。
- 门控清单从 46 项变为 44 项（展开后 66 条变 64 条）：删除的用例那一项拿掉；`TestInt2Binding.test_real_ranked_replay_validator_accepts_the_sample_snapshots` 那一项也拿掉，因为它不再是门控，清单不应当列着不带门控的用例。`int_modules` 分组的说明跟着改。改完之后 `check-catalogue` 退出码 0，五份清单都是空的。
- INT-2 的 README 公布的 K、F、报告摘要钉在 `catalog.INT2_PINNED`，在第 22 步核对（第 6 节表后的说明）。
- 注释和本文里引用的模块版本改为 `dev` 上的提交（文首“当前状态”的表）。
- `gates.json` 换成 2026-12-25 的快照（第 13 节）。门禁的个数、名字、`needed_for_met` 和状态都没有改，全部仍是 `not_met`，`confirmed = false`。
- 本单的测试文件从 118 条变为 121 条：INT-3 标签的用例按新规则改写（1 条换 1 条），“INT-2 不在时记为只用镜像”的用例换成“INT-2 不在时两步 `not_available`”（1 条换 1 条），新增 3 条（INT-2 在而 INT-3 报接口变了是失败；导入不了 INT-2 的用例只在 INT-2 确实不在时才不算失败；INT-2 的三个钉住值）。假进程里 INT-3 的替身跟着改：不再有镜像、旧键和 `local_mirror` 的调用次数，INT-2 不在时以退出码 3 报 `int2_interface_drift`。

没有改的：26 步及其顺序与编号；四种状态与各子命令的退出码；原有的原因代码（没有新增代码，`module_not_on_this_sha:research.ranked_replay` 现在也会出现在第 23、24 步和 INT-3 的用例上）；矩阵、候选链、对齐规则和四个场次的最低门禁；INT-1、INT-2、INT-3 的文件一个没动。

仍然如实留着的：

- `int2_validator` 对上只说明 INT-3 报的是这个标签。INT-3 是否真的调用了 INT-2 的校验，工具仍然没有证据（第 10 节）。
- INT-3 的四个参考摘要工具里不固定（第 6 节的表）；第 23 步靠 INT-3 自己的 `matches_committed_sample`。
- 钉住的 INT-2 摘要会在 `research/amplifier/` 下四个文件或 INT-2 的生成器改动之后过期，两次总装之间没有东西提醒（第 6 节）。
- 本文第 0 节与本节开头“今天的状态”写的仍是合入之前的情形，没有改写；现在的情形见文首“当前状态”。


### `0.9.0` 的预演（2026-12-25）

**这是预演，不是验收运行，也不是独立复跑。** 两遍由同一个人在同一台机器上、用同一份二进制完成；提交 `4577059` 不在 `origin/dev`（`84fbd75`）上。读数全部来自 `4577059`（上一小节说的改动加上本文到那时为止的修改）；这一小节是之后只改本文的提交加上的，**加上之后 26 步没有重跑**。

预演之前在 `4577059` 上（工作树干净，Python 3.13.18，三份二进制与槽位 Lean 齐备）跑了：本单的测试文件 121 条全部执行，失败 0、跳过 0；INT-3 的测试文件 136 条，失败 0、跳过 0；全量单测 943 条全部执行，失败 0、跳过 0；`runner-v1` 干跑退出码 0（`verdict = not_run`）；`validate_kb.py --git-base origin/dev` 末行 `OK kb validation passed`；`check-catalogue` 退出码 0（扫描 37 个文件，看到带门控迹象的用例 61 条，清单 44 项，结论 `complete`）。在空环境里（`PATH=/usr/bin:/bin`，Python 3.9.25，没有二进制、没有 Lean）：本单的测试文件 121 条，失败 0，跳过 5 条（3 条缺 `PM_ATLAS_BIN`，1 条解释器低于 3.10，1 条没有槽位 Lean）；INT-3 的测试文件 136 条，失败 0、跳过 0。

- 第一遍在本分支的工作树里，`--role assembler`；第二遍在另一个路径下用 `git clone --no-hardlinks` 新克隆出来、取了 `origin/dev`、检出同一个提交的检出里，`--role rerunner`。两遍先后进行，没有同时跑。它只说明工具在一台机器上换一个检出路径，结果不变。
- 两遍都是 26 步 `passed`，`failed`、`skipped`、`not_available` 各 0 步；退出码 0；499 秒与 505 秒；都用默认的 `--git-base origin/dev`，都打印了 `NOT AN ACCEPTANCE RUN`（`git.head_on_base = false`）；两遍开始和结束时工作树都是干净的。没有不是 `passed` 的步骤，所以没有原因代码可列。
- 两份报告的 `deterministic_sha256` 相同（`5dee5ecc403a99d83dc670736598e29dfde33bf3c87d3cff4f407a30921525c7`）。`compare` 比较 2833 个字段，不一致 0 处，缺口 0 个，结论 `match`，退出码 0；加 `--same-binaries` 结论相同（二进制散列三项无差异）。`compare` 照角色标记显示 `independent_pair_claimed = true`，这是第 12 节说的局限，**这两遍不是独立复跑**。把第一遍的报告自己当作复跑报告交给 `compare`：输出“是同一次运行的副本，不构成独立复跑”。
- 全量单测 943 条全部执行，跳过 0。门控测试 64 条全部执行并通过（`int_modules` 一组 23 条：INT-1 10 条、INT-3 6 条、本单 `RealStepTests` 7 条；推断的 6 条 pm-atlas 用例 6/6，符号链接负例 1/1）。报告里的门控清单扫描一块：扫描 37 个文件，看到带门控迹象的用例 61 条，清单 44 项，`complete = true`，五份清单都是空的。`tests.matrix` 12 条全部通过。矩阵 25 行符合预期，偏离 0 行，取不到实际值 0 行。
- `int3.run`：`int2_validator = research.ranked_replay.freeze`，与固定值相同；`release_sha256 = 70849a26…b5528`、`freeze_receipt_sha256 = 92eede02…4e024`、`report_sha256 = 67d8dba1…d11fb6`、`tree_sha256 = 95f61ff2…1888e`，`file_count = 91`，与第 6 节表里的值逐个相同；`matches_committed_sample = true`，`integrity_issues`、`verify_issues` 都是空列表。3 份环境记录都转录了，标签同上，`research_ranked_replay_freeze` 的调用次数是 3、6、6（环境记录不是证据，只转录）。`int3.verify_custody`：`ok = true`、`anchored = true`，执行检查 11 项，跳过 5 项，它报出的标签同上，环境记录没有写（`no_write_requested`）。
- `int2.verify`：`verified = true`，K、F、报告摘要与 `catalog.INT2_PINNED` 的三个值逐个相同（四条期望全部成立）。`int2.score_without_freeze_pin` 以退出码 1 被拒绝、没有写出报告；`int2.score` 首轮固定分母 3，Top-1 命中 0，Top-k 命中 1，假接受 0（公开合成题）。
- `int1.run`：`report_sha256 = f5a65b1d…324ae`，与 INT-1 提交的报告相同；证据包 `a6675ceb…25936`，`hb-full` 的 `score_sha256 = 613345de…00a65`。`int1.recheck` 的回执状态仍是 `required_checks_passed`（不是整体通过），回执摘要 `f8b017e1…bff82942`。23 例 115 候选的结论仍是不可测（115 个候选全部被拦截，可计分 0）。
- 模块自报的未过项仍是 INT-1 的那 7 条（6 条 `unmet`、1 条验收项），`totals.module_unmet_items_unreadable` 为空。
- `decide` 用随工具提交的门禁快照（2026-12-25，未确认），带上第二遍的报告：四个场次均为 `no_go`，退出码 0。离线单轮 4 条负面事实、10 条证据缺口；付费三组、两轮、公网各 5 条、10 条。阻塞项的代码：`head_not_on_git_base`；INT-1 自报的 7 条和待签认的回执一项（`module_unmet_item:int1:…`，共 8 条）；`gate_snapshot_unconfirmed`；`gate_not_met:` 开头的 `int_modules_merged_same_sha`、`issue35_semantic_export_merged`、`independent_rerunner`、`issue36_independent_sealing`；付费三组另有 `gate_not_met:issue40_budget`，两轮另有 `gate_not_met:issue37_recovery`，公网另有 `gate_not_met:issue38_dual_identity_receipts`。不带复跑报告再判一次，证据缺口各多一条 `no_independent_rerun_report`（各 11 条），结论同样是 `no_go`。

INT-2 不在本 SHA 上的情形另外试了一次（只在一个用完即弃的克隆里：在 `4577059` 上加一个删掉 `research/ranked_replay/` 和 `tests/test_ranked_replay.py` 的临时提交，没有推送，也不在任何分支上）。只选了第 11、18 至 26 步：

- `int2.*` 五步、`int3.run`、`int3.verify_custody` 都是 `not_available`（`module_not_on_this_sha:research.ranked_replay`），退出码一栏为空，INT-3 的命令没有启动。
- `tests.gated`：64 条里 56 条执行并通过，失败 0；INT-3 的 6 条是 `not_available`（同一个原因代码），本单 `RealStepTests` 里要 INT-2 的 2 条跳过；这一步是 `skipped`（`tests_not_run:8`）。`tests.matrix`：12 条里通过 2 条，`not_available` 10 条（INT-2 的 9 条 `test_not_on_this_sha`，INT-3 的 1 条 `module_not_on_this_sha:research.ranked_replay`）。矩阵 25 行里 22 行取不到实际值，偏离 0 行，没有退回任何模块。运行的退出码是 3。
- 在那个克隆里，本单的测试文件 121 条，失败 0，跳过 2 条（就是上面那 2 条）；INT-3 自己的测试文件导入不了（`ModuleNotFoundError: research.ranked_replay`，1 个错误）。第 4 步（全量单测）这次没有选；照这一条，它在这样的 SHA 上会失败。

这一遍没有做的：

- 验收运行没有执行；没有第二个人，没有第二台机器，没有另一份二进制。
- 没有用手写的全 `met` 门禁文件再判一次，没有用 `--git-base HEAD` 跑整套 26 步，没有重放 `PYTHONPATH` 的几种情形。
- 缺二进制、缺 Lean、旧解释器这几种环境，没有跑整套 26 步，只跑了上面说的两份测试文件。
- 没有在 Windows 或 macOS 上跑。INT-2 钉住的三个值在别的平台上是否相同没有验证（仓库把换行统一成 LF，没有发现会让它们不同的原因）。
- INT-3 这次改动新增的路径（未作答行的 `status_reason`、逐题钉住的冻结回执）工具没有走到，也没有为它们加步骤或期望；它们只由 INT-3 自己的测试覆盖，那些测试在全量单测里执行并通过。INT-3 的改动本身没有在这里复核。
- 门禁快照里沿用 2026-12-23 说法的那些条目没有重读（第 13 节）。

这一次预演里没有发现 INT-1、INT-2、INT-3 的缺陷。记下的事项：

- INT-1 自报的 `depends_on_unmerged_pr58` 仍在，PR #58 在 2026-12-25 读到的状态仍是 open、`CHANGES_REQUESTED`。
- INT-3 的 `tests/test_int3_blind_three_arm.py` 在文件顶部导入 INT-2，所以 INT-2 不在本 SHA 上时整份文件导入不了。四个模块现在都在 `dev` 上，这不影响 `dev`；只在少合一个模块的临时合并上看得到。

### 合并 `dev@2dafc3e`，处理合入前的三份模型复核意见（`0.10.0`，2026-12-25）

**这一小节记的是工具的改动和它的起因，不是验收运行，也不是独立复跑。** 三份复核意见都是模型复核（AI 代理读代码、构造输入去试），不是第二个人做的，不能代替 AGENTS.md 第 3 节第 4 条要求的复核。

**合并。** 上一小节的预演之后，`dev` 从 `84fbd75` 走到 `2dafc3e`（文首“当前状态”）。`92fc235` 在 `dev` 上直接改了本单的两个文件（`gated_tests.json` 补进 #43、#58 的 18 项；本文第 7 节的表多两行），与本分支拿掉 INT-3 两项的改动冲突。合并时清单取并集再去掉那两项：62 项，展开 82 条；`check-catalogue` 对合并后的树退出码 0（扫描 34 个文件，看到带门控迹象的用例 79 条）。`dev` 上那 18 项里有一种新的 `gate` 写法 `module:<模块名>`（要这个仓内模块可导入），清单的 `note` 里补了说明；它不是三个二进制、也不是符号链接，扫描在这些用例上看到的是 `skip`，不需要声明。#58 的一条用例在已提交的 `report.json` 不在时跳过，原文 `report.json not present` 现在归到 `committed_file_missing`。

**#58 改了 pm-atlas（`rust/crates/pm-atlas`，新增 `index --semantic-out`）。** 从 `dev@dfa9ed8` 构建的旧 pm-atlas 没有这个选项，`test_m35_semantic_adapter.TestRealDeclarationWalkthrough.test_k3_extraction_masking_reconstruction_and_controls` 用它会失败。合并之后的运行要用从合并后的 `rust/` 重新构建的三个二进制；用的是哪一份，各次读数里写明。

**改动（工具版本 `0.10.0`）。** 每一条都先在改之前的提交上复现过，都有会在不改时失败的用例：

- `check-catalogue` 不再把“没有东西可对”报成完整（第 7 节）。复现：`--tests-dir` 指到一个空目录，改之前打印 `VERDICT complete`、退出码 0；现在退出码 1。扫描结果多一个字段 `ids_without_test_file`，文字输出多一种行 `NO-TEST-FILE`；给了 `--tests-dir` 时第一行写明扫描的目录。
- 第 11 步执行了而扫描自己没做成（测试目录不在、例外写坏了）时，Markdown 此前写“未运行（第 11 步没有执行）”，与这一步 `failed` 的状态矛盾；现在写“没有做成（第 11 步执行了，状态 failed……）”，“门控测试”一节同样不再写“未执行：failed”。JSON 里的状态、原因代码没有变。
- `seen_but_not_gated` 的条目可以写 `signs`，只豁免列出的迹象（第 7 节）。复现：给本单豁免的一条用例加上一句真的跳过和一个 `os.symlink`，改之前 `check-catalogue` 仍然报完整；现在报 `UNCATALOGUED … signs: skip, symlink`。
- `Path.hardlink_to` 的 `python_too_old` 只认 `catalog.PY310_STDLIB_API_TESTS` 点名的那一条用例。改之前，3.9 上任何用例报这一句 `AttributeError` 都会被记成 `not_available`；被测代码里调用 `hardlink_to` 而报错是那段代码在 3.9 上真的跑不了，应当是 `failed`。
- 扫描器多顺着三处找：同一文件里基类的装饰器与 `setUp`/`setUpClass`、`setUpModule`、模块级名字（第 7 节）。对真实的 `tests/`，加之前和加之后的扫描结果逐字相同。
- `decide` 新增证据缺口 `report_tool_version_differs`（第 13 节）。
- `gates.json` 重读（第 13 节）。08:40 那一份在 PR #78、#43、#58 合入之后成了旧的；全部门禁的状态没有改。

没有改的：26 步及其顺序与编号；原有的报告字段、状态、原因代码；各子命令原有的退出码的含义（`check-catalogue` 的 0 仍然是“清单完整”，只是不再包括“没有东西可对”）；`run` 里 `complete` 的含义；矩阵、候选链、对齐和四个场次的最低门禁。新增的：扫描结果的 `ids_without_test_file`；`NO-TEST-FILE` 与 `tests dir:` 两种文字行；`seen_but_not_gated` 里可选的 `signs`；`decide` 的 `report_tool_version_differs`；Markdown 的两句话。`0.9.0` 的报告与 `0.10.0` 的报告在 `tool_version` 和扫描结果这一块上不同，`compare` 会报不一致，`decide` 会记 `report_tool_version_differs`：两遍要用同一版工具跑。

**按意见记为局限、没有改代码的**（第 7 节“扫描看不到的”逐条列了）：不跳过的 Lean 门控；别的文件里的基类与辅助函数；继承来的测试方法不按子类展开；按名字匹配；本单的测试文件整个不扫描，`RealStepTests` 与 INT-2、INT-3 的行为耦合；对不上的例外只提示，`excluded_files` 点名的文件不在时没有提示。

**一处文字更正。** “门控清单的完整性改在总装时核对”一小节原来写“顺带处理对 `4b352d6` 的两条复核意见”，读起来像 PR #78 上的人工复审。那两条出自作者一侧的模型复核；PR #78 在 GitHub 上只有一条批准。已改成“模型复核意见”。

### `0.10.0` 的预演（2026-12-25）

**这是预演，不是验收运行，也不是独立复跑。** 两遍由同一个自动化会话在同一台 Linux x86_64 机器上、用同一份二进制先后完成；提交 `04c9040` 不在 `origin/dev`（`2dafc3e`）上，两遍都打印了 `NOT AN ACCEPTANCE RUN`。读数全部来自 `04c9040`（上一小节说的改动加上本文到那时为止的修改）；这一小节是之后只改本文的提交加上的，**加上之后 26 步没有重跑**。

二进制：三个都是从 `dev@92fc235` 的 `rust/` 在仓库之外重新构建的（`cargo build --release --locked --offline`，cargo 1.100.1；`92fc235` 到 `2dafc3e` 之间 `rust/` 没有改动）。SHA-256 的前 16 位：pm-atlas `f4dc68732bf70af2`，pm-math-core `fc5dc444d2d3b26b`，pm-parity-lab `b1fcd587863c5158`。此前各次预演用的那一份（本机环境脚本说明是从 `dev@dfa9ed8` 构建，pm-atlas 以 `1e03e0aead29` 开头）没有 `index --semantic-out`。

预演之前在 `04c9040` 上跑的（工作树干净，Python 3.13.18，槽位 Lean 可用）：

- 本单的测试文件 125 条、INT-3 的测试文件 138 条：用旧的那份二进制各单独跑一遍，都是失败 0、跳过 0（用重新构建的那一份，这两个文件在这个提交上没有单独跑，是随下一条的全量单测一起跑的）。空环境（`PATH=/usr/bin:/bin`，Python 3.9.25，没有二进制、没有 Lean）：本单 125 条，失败 0，跳过 5 条（这一次没有逐条记是哪 5 条）；INT-3 138 条，失败 0、跳过 0。
- 全量单测 942 条。用重新构建的二进制：全部执行，失败 0、跳过 0。**用旧的那份二进制：报错 1 条**，`test_m35_semantic_adapter.TestRealDeclarationWalkthrough.test_k3_extraction_masking_reconstruction_and_controls`，旧 pm-atlas 不认 `--semantic-out`（#58 的用例，不是本单的；换成重新构建的二进制后通过）。
- `runner-v1` 干跑退出码 0（`verdict = not_run`，`duration_ms`、`tokens_used`、`model_id` 都是空，没有填 0）；`validate_kb.py --git-base origin/dev` 末行 `OK kb validation passed`；`check-catalogue` 退出码 0（扫描 34 个文件，看到带门控迹象的用例 79 条，清单 62 项）。

两遍：

- 第一遍在本分支的工作树里，`--role assembler`；第二遍在另一个路径下用 `git clone --no-hardlinks` 新克隆出来、取了 `origin/dev`、检出同一个提交的检出里，`--role rerunner`。先后进行，没有同时跑。它只说明工具在一台机器上换一个检出路径，结果不变。
- 两遍都是 26 步 `passed`，`failed`、`skipped`、`not_available` 各 0 步；退出码 0；命令前后各记一次时间，相隔 531 秒与 509 秒（各一次的读数）；都用默认的 `--git-base origin/dev`（`base_sha = 2dafc3e`，`head_on_base = false`）；两遍开始和结束时工作树都是干净的。
- 两份报告的 `deterministic_sha256` 相同（`0d622cc22b2ff1ac07ecd7e32e51681fec12e10a79769b719f8264ac907f202a`），`tool_version = pm725-assembly/0.10.0`。`compare` 比较 2996 个字段，不一致 0 处，缺口 0 个，结论 `match`，退出码 0；加 `--same-binaries` 结论相同。`compare` 照角色标记显示 `independent_pair_claimed = true`，这是第 12 节说的局限，**这两遍不是独立复跑**。把第一遍的报告自己当作复跑报告交给 `compare`：输出“是同一次运行的副本，不构成独立复跑”。
- 全量单测 942 条全部执行，跳过 0，`uncatalogued_skips` 为空。门控测试 82 条全部执行并通过（推断的 6 条 pm-atlas 用例 6/6，符号链接负例 1/1）。门控清单扫描一块：扫描 34 个文件，看到带门控迹象的用例 79 条，清单 62 项，`complete = true`，五份清单和 `ids_without_test_file` 都是空的，`seen_sha256 = 8ca284cd31a83d2a4f4864d99a33ad100e825adc516d7e5d51498270ba526019`。矩阵 25 行符合预期，偏离 0 行，取不到实际值 0 行。
- 模块自报的未过项 7 条，都是 INT-1 的，其中 `int1:unmet:depends_on_unmerged_pr58` 仍在（#58 已合入，INT-1 没有跟着改）。
- `decide`（随工具提交的 `gates.json`，判定日期 2026-12-25，给了第二遍的报告）：四个场次都是 `no_go`，退出码 0。负面事实是所需门禁 `not_met`（离线单轮 4 条，其余三个场次各 5 条）；证据缺口各 10 条：`head_not_on_git_base`、`gate_snapshot_unconfirmed`、7 条模块自报未过项和 1 条回执不是整体通过（`int1:recheck_receipt:required_checks_passed:…`）。没有 `report_tool_version_differs`（两份报告与做判定的工具是同一版）。
- 这一次没有做的：缺二进制、缺 Lean 或旧解释器的环境里没有跑 26 步；没有在 Windows 上跑；没有第二个人。

### 跳过的次数与被跳过的用例数分开计（`0.11.0`，2026-12-25）

**这一小节记的是工具的一处缺陷、它是怎么被发现的和怎么改的；不是验收运行，也不是独立复跑。**

**怎么发现的。** 不是本单的测试或预演发现的。issue #62 上另一位贡献者 2026-12-25 报告了一遍 Windows 上的总装（`dev@97631da`，工具 `0.7.0`；文首“当前状态”）：第 4 步 `selfcheck.unittest` 是 `failed`（`unittest_summary_inconsistent`），而 unittest 打的是 `OK (skipped=20)`，失败 0、报错 0；第 11 步 `tests.gated` 合计 89 条，清单展开是 83 条。本单此前所有的运行都在 Linux 上，那里没有子测试跳过，所以单测、预演和 CI 都看不到。

**原因。** unittest 的跳过按次数报：一个测试方法里每个 `subTest` 各跳过一次，之后还可以整条再跳过一次，结论行的 `skipped=N` 数的是次数。工具有两处按“一条用例最多跳过一次”写：

- `steps.parse_unittest_verbose` 按测试方法的编号记跳过，同一条用例的第二次跳过把第一次盖掉。那份 Windows 报告里是 14 条用例、20 次跳过（评论里的数），两个数不等，第 4 步于是报对不上。
- 探针 `unittest_probe` 按 unittest 给的编号记结果，子测试的跳过带的编号是 `方法 (参数)`，于是一条用例记成了好几条（89 = 83 + 6）；只跳过了一部分子测试的方法反而没有自己的一条。

在 Linux 上用一棵小的合成测试树复现了（子测试全部跳过、只跳过一部分、先子测试后整条、普通的一条、通过的一条；Python 3.13.18 和 3.9.25 各一遍，两种输出写法不同）：改之前解析结果是 `skipped: 6`、4 个编号、`skip_list_complete: false`、`executed: -1`；探针对 5 条用例写出 7 条结果，其中只跳过一部分子测试的那条没有以方法名记的结果。

**改动（工具版本 `0.11.0`）。** 规则写在第 6 节表后“关于第 4、11、25 步的跳过”：

- 第 4 步：跳过次数（`skipped`、`skip_events_listed`）与被跳过的测试方法数（`skipped_methods`）分开报；`skip_list_complete` 比的是逐行读到的次数与结论行的次数；`executed` 改为“一次跳过都没有的测试方法数”，清单不可信时是 `null`，不会是负数；每一次跳过的原文都留着（`skip_messages` 从“编号 → 一条原文”改成“编号 → 原文列表”）。新增 `skipped_fixtures`、`tests_with_several_skips`，本机段新增 `skips_on_bare_lines`。两种输出写法（3.11 起、3.10 及以前）都认。
- **`unittest_summary_inconsistent` 这项核对没有放松**：结论行的次数比逐行读到的多或者少，这一步照旧 `failed`；只要有一次跳过，这一步就不是 `passed`。
- 探针一条用例只写一条结果，带每一次跳过的原文和次数；输出文件的 `schema` 改为 `pm725.assembly.unittest-probe/v2`。第 11、25 步的合计因此数的是用例；`tests[]` 每行多一个 `skip_events`。
- 第 11、25 步给一条跳过的用例归类时，每一条原文各归一次；归不到同一个代码时写 `skip_reasons_differ:<代码>+<代码>`，不挑其中一个。
- Markdown 报告：合计里全量单测一行把次数和用例数分开写（“共 N 条，一次都没有跳过的 M 条，跳过 K 次（涉及 J 条用例）”）；门控测试一行注明按用例数；“门控测试”表在一条用例跳过不止一次时注明次数，原文一栏列出每一条。
- 原因代码 `tests_skipped:<数>` 的数现在明确是跳过次数（没有子测试跳过时它与改之前相同），说明文字跟着改了；`unittest_summary_inconsistent` 的说明文字也改了。

**同一种假定在别处查过的结果。** `report.py` 的 `totals` 和 Markdown：改了（见上；`uncatalogued_skips` 本来就按编号，现在把夹具里的跳过也算进去）。矩阵（`_matrix_actual`、`build_matrix`）按用例编号找探针的结果：探针改成一条用例一条之后，只有子测试跳过的用例也找得到，不再落到 `output_unreadable`；代码没有改。`compare.py`：按 `id` 对齐 `tests[]`，没有按次数的假定，没有改；随解释器写法变化的 `skips_on_bare_lines` 放在本机段，不参与对齐。`decide.py`：只读 `uncatalogued_skips` 和步骤状态，没有改。`gate_scan.py`：静态扫描，不涉及。

**用例。** 新增 9 条（`SkipEventTests`），本单的测试文件从 125 条变为 134 条。文本出自真实的解释器：用例里用运行它的解释器对合成的测试树现场跑一遍 `unittest discover -v` 和探针，另一种写法用存在测试文件里的原文（CPython 3.13.18 与 3.9.25 各一份，一字未改）。覆盖：两种写法读出相同的数；第 4 步整步（`skipped`，`tests_skipped:8`；结论行多一次、少一次、少一行子测试、少一行续行时都是 `failed`）；第 11 步整步（真的起探针，清单 2 项展开 7 条，合计 7 条）；先子测试后整条跳过的用例；只跳过一部分子测试的用例；`setUpClass` 里的跳过；用例自己往标准错误上打的字；两种写法的两份报告对齐。把 `research/assembly/` 的改动暂存起来、只留测试文件时，这 9 条在 3.13.18 和 3.9.25 下都不通过。其中 2 条（归不到用例上的跳过行仍然 `failed`；用例自己打的字不被多认）守的是没有放松的那一面，旧代码在这两点上的行为本来就对，它们在旧代码上不通过只是因为读了新字段。第 4 步整步那一条里“结论行多一次”“结论行少一次”两个子用例同理（`0.12.0` 时补记）：把 `7f01769` 的工具拿出来对这两种输入各试了一次，旧代码给的本来就是 `failed`（`unittest_summary_inconsistent`），它们在旧代码上不通过只是因为断言了新字段（`executed` 为空、Markdown 的新说法）。这一条对修复本身的检验在它的现场输出、3.13 原文、3.9 原文三个子用例上。

**没有做的、没有验证的：**

- **修复之后没有在 Windows 上重跑过。** 本单没有 Windows 环境。存在测试文件里的两种写法都是 Linux 上的 CPython 打的；Windows 上的输出写法应当只取决于 Python 版本，这是推断，没有验证。报告那一遍的贡献者用的 Python 版本本单不知道（`0.12.0` 时补记：同一位贡献者前一遍的评论写的是 Python 3.13.14，见“`0.12.0`”小节）。修复是否让那台机器上的第 4 步变成 `skipped`、第 11 步合计变成清单展开的条数，要在 Windows 上重跑才知道。（`0.12.0` 时补记：即使如此，这两步在那台机器上也不是 `passed`，一侧 Windows、一侧 Linux 的一对仍然到不了 `match`，见文首“当前状态”。）
- Python 3.10、3.11、3.12 没有实跑：两种写法分别拿 3.9.25 和 3.13.18 的输出代表。本文和代码注释里写的“3.11 起”是按 CPython 的发行说明记的，没有在 3.10、3.11 上实跑核对；解析不看版本号，只看开头行括号里是不是完整编号，所以分界记错了也不影响读数。
- 第 6 节表后列的五种分不清的情形没有解决，只是写明了。
- 探针对 `tearDownClass` / `tearDownModule` 里的问题仍按夹具单记一条，没有归到用例上。

### `0.11.0` 的预演（2026-12-25）

**这是预演，不是验收运行，也不是独立复跑。** 两遍由同一个自动化会话在同一台 Linux x86_64 机器上、用同一份二进制先后完成；提交 `0140d33` 不在 `origin/dev`（`97631da`）上，两遍都打印了 `NOT AN ACCEPTANCE RUN`。读数全部来自 `0140d33`（上一小节说的改动加上本文到那时为止的修改）；这一小节是之后只改本文的提交加上的，**加上之后 26 步没有重跑**。

**这次预演没有走到 `0.11.0` 改的那条路。** 这台机器上二进制和 Lean 都在，全量单测和门控测试一次跳过都没有，所以两遍里跳过的次数、被跳过的用例数都是 0，新加的逐次读取、探针按用例归并、原因不一致时的写法都没有被真实的输出触发过。它只说明改动没有弄坏没有跳过时的读数；有子测试跳过时的行为，依据只有上一小节说的单测（合成的测试树），不是这次预演。

二进制：三个都是按本机环境脚本的说明从 `dev@97631da` 的 `rust/` 在仓库之外构建的（`cargo build --release --locked --offline`，cargo 1.100.1；`97631da` 到 `0140d33` 之间 `rust/` 没有改动），不是这次预演时现构建的。SHA-256 的前 16 位：pm-atlas `f4dc68732bf70af2`，pm-math-core `fc5dc444d2d3b26b`，pm-parity-lab `0661d2d5b1782fb2`。前两个与 `0.10.0` 预演用的那一份相同；pm-parity-lab 不同（那一次是 `b1fcd587863c5158`），而 `92fc235` 到 `97631da` 之间 `rust/` 没有改动。原因没有查：两份是分别构建的，本单没有核对过这个二进制的构建能不能逐字节重现。

预演之前在 `0140d33` 上跑的（工作树干净，槽位 Lean 可用，用上面那一份二进制）：

- 本单的测试文件 134 条、INT-3 的测试文件 138 条（Python 3.13.18）：各单独跑一遍，都是失败 0、跳过 0。空环境（`PATH=/usr/bin:/bin`，Python 3.9.25，没有二进制、没有 Lean）：本单 134 条，失败 0，跳过 5 条（`RealStepTests` 里的 5 条：3 条缺 `PM_ATLAS_BIN`，1 条缺槽位 Lean，1 条是 INT-2 那一条的 `python_too_old`）；INT-3 138 条，失败 0、跳过 0。
- 全量单测 951 条（`0.10.0` 预演时的 942 条加上新增的 9 条）：全部执行，失败 0、报错 0、跳过 0。
- `runner-v1` 干跑退出码 0（`verdict = not_run`，`duration_ms`、`tokens_used`、`model_id` 都是空，没有填 0）；`validate_kb.py --git-base origin/dev` 末行 `OK kb validation passed`；`check-catalogue` 退出码 0（扫描 34 个文件，看到带门控迹象的用例 79 条，清单 62 项）。
- INT-3 的样例运行（`python3 -m research.blind_three_arm.cli run`）：冻结回执、报告、目录树三个摘要与第 6 节参考值表里的相同（`92eede02…`、`67d8dba1…`、`95f61ff2…`）。

两遍：

- 第一遍在本分支的工作树里，`--role assembler`；第二遍在另一个路径下用 `git clone --no-hardlinks` 新克隆出来、取了 `origin/dev`、检出同一个提交的检出里，`--role rerunner`。先后进行，没有同时跑。它只说明工具在一台机器上换一个检出路径，结果不变。
- 两遍都是 26 步 `passed`，`failed`、`skipped`、`not_available` 各 0 步；退出码 0；命令前后各记一次时间，相隔 512 秒与 562 秒（各一次的读数）；都用默认的 `--git-base origin/dev`（`base_sha = 97631da`，`head_on_base = false`）；两遍开始和结束时工作树都是干净的。
- 两份报告的 `deterministic_sha256` 相同（`9bd635a25ee0bfb781bd619b45698ef7d83a32dc18a103edc165dfb25fe45172`），`tool_version = pm725-assembly/0.11.0`。`compare` 比较 3096 个字段，不一致 0 处，缺口 0 个，结论 `match`，退出码 0；加 `--same-binaries` 结论相同。`compare` 照角色标记显示 `independent_pair_claimed = true`，这是第 12 节说的局限，**这两遍不是独立复跑**。把第一遍的报告自己当作复跑报告交给 `compare`：输出“是同一次运行的副本，不构成独立复跑”。
- 第 4 步：`Ran 951`，`skipped`、`skip_events_listed`、`skipped_methods` 都是 0，`skip_list_complete = true`，`executed = 951`，`uncatalogued_skips` 为空。门控测试 82 条全部执行并通过（推断的 6 条 pm-atlas 用例 6/6，符号链接负例 1/1），每行的 `skip_events` 都是 0。门控清单扫描一块：扫描 34 个文件，看到带门控迹象的用例 79 条，清单 62 项，`complete = true`，五份清单和 `ids_without_test_file` 都是空的，`seen_sha256 = 8ca284cd31a83d2a4f4864d99a33ad100e825adc516d7e5d51498270ba526019`（与 `0.10.0` 预演时相同）。矩阵 25 行符合预期，偏离 0 行，取不到实际值 0 行。
- 模块自报的未过项 7 条，都是 INT-1 的，其中 `int1:unmet:depends_on_unmerged_pr58` 仍在（#58 已合入，INT-1 没有跟着改）。
- `decide`（随工具提交的 `gates.json`，判定日期 2026-12-25，给了第二遍的报告）：四个场次都是 `no_go`，退出码 0。负面事实是所需门禁 `not_met`（离线单轮 4 条，其余三个场次各 5 条）；证据缺口各 10 条：`head_not_on_git_base`、`gate_snapshot_unconfirmed`、7 条模块自报未过项和 1 条回执不是整体通过（`int1:recheck_receipt:required_checks_passed:…`）。没有 `report_tool_version_differs`（两份报告与做判定的工具是同一版）。不给第二遍的报告时，证据缺口各多一条 `no_independent_rerun_report`，结论相同。
- 这一次没有做的：缺二进制、缺 Lean 或旧解释器的环境里没有跑 26 步；没有在 Windows 上跑；没有第二个人；issue #62 上那两份 `0.7.0` 的报告没有拿来与这两遍对齐。

### 处理对 `0.11.0` 的两份模型复核意见（`0.12.0`，2026-12-25）

**这一小节记的是工具和一条 INT-3 用例的改动与起因，不是验收运行，也不是独立复跑。** 两份意见都是模型复核（另一个模型读代码、构造输入去试，用的是作者这台机器上的检出），不是第二个人做的，不能代替 AGENTS.md 第 3 节第 4 条要求的复核。两份合计 8 条，5 条低、3 条提示；没有一条是“该 `failed` 或 `skipped` 的读成了 `passed`”。每一条都先复现，再处理。

**改了代码的 3 条（工具版本 `0.12.0`）：**

- **文档字符串的第一行被认成另一条用例的开头行。** `-v` 把带文档的用例打成两行：开头行到括号为止，下一行是文档第一行，结论接在文档后面。工具拿 `词 (带点的名字)` 认开头行，文档第一行正好是这个样子时（例如 `check (research.assembly) handles subtests.`），这条用例的跳过就全部记在一个不存在的编号 `research.assembly.check` 名下：`skipped_tests`、`tests_with_several_skips`、`uncatalogued_skips` 里都是它，真的那条用例不在。次数不受影响，第 4 步照旧是 `skipped`。复现：复核给的一棵树（一条这样的用例，两个子测试各跳过一次），改之前 3.13.18 和 3.9.25 读出来的 `skipped_tests` 都是 `["research.assembly.check"]`。这不是 `0.11.0` 引入的（之前第一次跳过就已经这样记），但 `0.11.0` 的续行把它带到了这条用例之后的每一次跳过上，第 6 节也没有把它列进分不清的情形。现在文档那一行不当开头行读（规则见第 6 节“认开头行同样要有来由”）。
- **旧写法里，有子测试失败的用例后面那条用例的跳过，记在了失败的那条名下。** 3.10 及以前，失败或报错的子测试什么都不打，这条用例也不打结论、不换行，下一条用例的开头行接在同一行；工具只在行首认开头行，看不到它。复现：用 `sitecustomize` 让 `os.symlink`、`os.link` 一律报错，3.9.25 上跑 INT-3 的 `TestEnvironmentRecord`，输出的第一行是 `test_a_failed_record_write… (…) ... test_deleting_or_tampering… (…) ... skipped '…'`，后面两行续行；改之前这三次跳过都记在 `test_a_failed_record_write…` 名下，3.13.18 上记在 `test_deleting_or_tampering…` 名下，同一棵树两种写法读出来的编号不同。次数是对的；这一步因为有报错本来就是 `failed`。现在旧写法里接在同一行的开头行认得出（规则同上）；认了只换“当前是哪条用例”，不多给来由，读到的次数不变。失败的那条自己还往标准错误上打了不带换行的字时仍然认不出，列为第 6 节的第 6 条。
- **INT-3 的一条用例在做不了硬链接的文件系统上报错，不是跳过**（`dev` 上就是这样，不是本分支引入的）。`TestEnvironmentRecord.test_a_failed_record_write_leaves_no_temporary_file_and_no_stale_record` 里 `drop_previous` 遇到硬链接的一段直接调用 `os.link`，没有守卫；门控清单里这条用例的 `gate` 写的是 `permission_bits+symlink`，没有硬链接。复现：同样的模拟下，3.13.18 和 3.9.25 上这条用例都报 `PermissionError`，unittest 记成一条报错（`TestEnvironmentRecord` 单独跑：`FAILED (errors=1, skipped=9)`）。现在硬链接那一段单独成段，做不了时跳过并说明原因（`本机不能创建硬链接…`），删普通文件、目录、符号链接的一段照常做；清单的 `gate` 改成 `permission_bits+symlink+hardlink`；只说硬链接的这句跳过原文归到 `hardlink_not_supported`。清单的项数（62）和展开的条数（82）没有变。

**没有改代码、改了文字的 5 条：**

- **夹具里的跳过总在 `uncatalogued_skips` 里。** 属实：`setUpModule` 的编号怎么收都不在清单内，`setUpClass` 的要整类收录才算。复核建议“清单里有这个类或模块下的条目就算在清单内”，没有照做：夹具跳过的是整类或整个模块的用例，输出里看不到是哪几条，清单只收了其中几条时，照那样改会把没收的也放过。保持多报，在第 6 节写明，并加了一条守着这个行为的用例。仓里现在没有这样的用例。
- **“两种写法读出来的数相同”说得太宽。** 有类级、模块级夹具里的跳过时不同；第 6 节那句话加了条件。**“用例自己打的字不会被多认”也说得太宽：** 3.11 起的写法里，用例照格式打出带自己编号的子测试行，`0.11.0` 起会多认一次，之前不会。第 6 节第 1 条和解析函数的说明都改成了这个说法，并加了断言：多认之后次数比结论行多，这一步是 `failed`。
- **`0.11.0` 的 9 条用例里，对修复的检验没有写得那么强。** 属实，上一小节“用例”一段补了一句：第 4 步整步那一条里“结论行多一次、少一次”两个子用例也只是守着没有放松的那一面。用例本身没有改。
- **文中没有直说“修好之后 Windows 上第 4、11 步也不是 `passed`”。** 文首“当前状态”和“仍然开着的事”第 5 条补了：那台机器上预期是 `skipped`；一侧 Windows、一侧 Linux 的一对到不了 `match`；总装一侧要在 Linux 或 WSL 上重做，或者由维护者决定怎样对待平台差异。
- **INT-3 的文档只写“Windows 未实测”。** `docs/INT3_BLIND_THREE_ARM.md` 第 13 节补了：`dev` 上那份测试文件由另一位贡献者在 Windows 上跑过两遍（一处清理失败由 `2dafc3e` 修了，本分支保留着）；本分支改过的这一版没有人在 Windows 上跑过。

**报告里看得到的变化**（版本号因此升了）：`tool_version`；`tests.gated` 的 `tests[]` 里 INT-3 那一条的 `gate`；上面两种输入下 `skipped_tests`、`tests_with_several_skips`、`uncatalogued_skips` 里的编号。全量单测没有跳过时，第 4 步的读数与 `0.11.0` 相同。步骤、状态、原因代码的集合、各子命令的退出码都没有变；`unittest_summary_inconsistent` 这项核对没有动。`0.11.0` 的报告与 `0.12.0` 的报告在 `tool_version` 和那一个 `gate` 上不同，`compare` 会报不一致：两遍要用同一版工具跑。

**用例。** 本单的测试文件从 134 条变为 137 条，INT-3 的从 138 条变为 139 条。

- 新增、不改代码就不通过的：文档那一行（现场输出、3.13 原文、3.9 原文三份都不通过）；旧写法里接在同一行的开头行（3.9 原文不通过；3.13 的写法旧代码本来就读得对，那两份在旧代码上通过）；硬链接跳过原文的归类与清单里那一条的 `gate`（加在原有的归类用例里）；INT-3 的一条（让 `os.link` 一律报错，把那条用例再跑一遍，去掉守卫就不通过）。前两条照上一小节的做法：合成的测试树，现场用运行它的解释器跑一遍，另一种写法用存在测试文件里的原文（CPython 3.13.18 与 3.9.25；带失败的那一棵树的回溯里有测试树的临时路径，存的时候换成了 `<tree>`，别的一字未改）。把 `research/assembly/` 的改动退回去、只留测试文件，在 3.13.18 和 3.9.25 下各确认过一遍。
- 新增、旧代码上也通过的（守着写明的行为，不是对修复的检验）：夹具里的跳过在清单里怎么算；用例照格式打出子测试行时这一步是 `failed`（加在原有的“用例自己打的字”那一条里，那一条改了名）。

**多试了两个解释器。** 复核会话在这台机器上留下了独立构建的 CPython 3.10.22 和 3.12.16。本单测试文件里的 `SkipEventTests`（12 条，含现场生成输出的那几条）在这两个版本下各跑了一遍，都通过；新加的三棵树在 3.10.22 上的输出与存下的 3.9.25 原文逐字相同，在 3.12.16 上的与 3.13.18 原文只差回溯里标出错位置的那种行（带失败的那棵树里 3 处，3.13 才有），耗时除外。上一小节写的“3.10、3.11、3.12 没有实跑”因此只剩 3.11；`0.11.0` 时存的三棵树在这两个版本上的输出没有逐字比过，只由上面那 12 条用例的现场子用例间接覆盖。

**补记一处事实。** 上一小节写“报告那一遍的贡献者用的 Python 版本本单不知道”。issue #62 上同一位贡献者 09:57Z 的评论（`dev@92fc235` 那一遍）写了工具链：Windows 11，Python 3.13.14。10:50Z 的评论（`dev@97631da` 那一遍，报出缺陷的那一遍）没有再写；是不是同一个解释器，评论里没有说。若是，那台机器上的输出是 3.11 起的写法。

**没有做的、没有验证的：**

- 仍然没有在 Windows 上跑过；上面关于 Windows 的话都是按规则和评论里的数字推的。
- 做不了符号链接、硬链接的情形只用 `sitecustomize` 模拟过（让 `os.symlink`、`os.link` 一律报错），没有在真的不支持它们的文件系统上跑过。
- 第 6 节现在列的七种分不清的情形没有解决，只是写明了。
- 夹具里的跳过在清单里收不了这件事没有改（见上）。

### `0.12.0` 的预演（2026-12-25）

**这是预演，不是验收运行，也不是独立复跑。** 两遍由同一个自动化会话在同一台 Linux x86_64 机器上、用同一份二进制先后完成；提交 `ec5365f` 不在 `origin/dev`（`97631da`）上，两遍都打印了 `NOT AN ACCEPTANCE RUN`。读数全部来自 `ec5365f`（上一小节说的改动）；这一小节是之后只改本文的提交加上的，**加上之后 26 步没有重跑**。

**这次预演同样没有走到 `0.11.0`、`0.12.0` 改的那条路。** 这台机器上二进制和 Lean 都在，全量单测和门控测试一次跳过都没有。它只说明改动没有弄坏没有跳过时的读数。有跳过时的行为，依据是单测，加上下面“模拟”一段的两遍。

二进制：与 `0.11.0` 预演用的是同一份（按本机环境脚本的说明从 `dev@97631da` 的 `rust/` 在仓库之外构建，不是这次现构建的；`97631da` 到 `ec5365f` 之间 `rust/` 没有改动）。SHA-256 的前 16 位：pm-atlas `f4dc68732bf70af2`，pm-math-core `fc5dc444d2d3b26b`，pm-parity-lab `0661d2d5b1782fb2`。

预演之前在 `ec5365f` 上跑的（工作树干净，槽位 Lean 可用，用上面那一份二进制）：

- 本单的测试文件 137 条、INT-3 的测试文件 139 条（Python 3.13.18）：各单独跑一遍，都是失败 0、跳过 0。空环境（`PATH=/usr/bin:/bin`，Python 3.9.25，没有二进制、没有 Lean）：本单 137 条，失败 0，跳过 5 条（`RealStepTests` 里的 5 条：3 条缺 `PM_ATLAS_BIN`，1 条缺槽位 Lean，1 条是 INT-2 那一条的 `python_too_old`）；INT-3 139 条，失败 0、跳过 0。
- 全量单测 955 条（`0.11.0` 预演时的 951 条加上本单新增的 3 条、INT-3 新增的 1 条）：全部执行，失败 0、报错 0、跳过 0。
- `runner-v1` 干跑退出码 0（`verdict = not_run`，`duration_ms`、`tokens_used`、`model_id` 都是空，没有填 0）；`validate_kb.py --git-base origin/dev` 末行 `OK kb validation passed`；`check-catalogue` 退出码 0（扫描 34 个文件，看到带门控迹象的用例 79 条，清单 62 项）。
- INT-3 的样例运行（`python3 -m research.blind_three_arm.cli run`）：冻结回执、报告、目录树三个摘要与第 6 节参考值表里的相同（`92eede02…`、`67d8dba1…`、`95f61ff2…`）。

两遍：

- 第一遍在本分支的工作树里，`--role assembler`；第二遍在另一个路径下用 `git clone --no-hardlinks` 新克隆出来、取了 `origin/dev`、检出同一个提交的检出里，`--role rerunner`。先后进行，没有同时跑。它只说明工具在一台机器上换一个检出路径，结果不变。
- 两遍都是 26 步 `passed`，`failed`、`skipped`、`not_available` 各 0 步；退出码 0；命令前后各记一次时间，相隔 494 秒与 542 秒（各一次的读数）；都用默认的 `--git-base origin/dev`（`base_sha = 97631da`，`head_on_base = false`）；两遍开始和结束时工作树都是干净的。
- 两份报告的 `deterministic_sha256` 相同（`0d4f753296113e10760b3e1ca4e212ede16876d9c713aff1246cea5975ef713a`），`tool_version = pm725-assembly/0.12.0`。`compare` 比较 3096 个字段，不一致 0 处，缺口 0 个，结论 `match`，退出码 0；加 `--same-binaries` 结论相同。`compare` 照角色标记显示 `independent_pair_claimed = true`，这是第 12 节说的局限，**这两遍不是独立复跑**。把第一遍的报告自己当作复跑报告交给 `compare`：输出“是同一次运行的副本，不构成独立复跑”。
- 第 4 步：`Ran 955`，`skipped`、`skip_events_listed`、`skipped_methods` 都是 0，`skip_list_complete = true`，`executed = 955`，`uncatalogued_skips` 为空。门控测试 82 条全部执行并通过（推断的 6 条 pm-atlas 用例 6/6，符号链接负例 1/1），每行的 `skip_events` 都是 0；INT-3 环境记录那一条的 `gate` 是 `permission_bits+symlink+hardlink`。门控清单扫描一块：扫描 34 个文件，看到带门控迹象的用例 79 条，清单 62 项，`complete = true`，五份清单和 `ids_without_test_file` 都是空的，`seen_sha256 = 8ca284cd31a83d2a4f4864d99a33ad100e825adc516d7e5d51498270ba526019`（与 `0.10.0`、`0.11.0` 预演时相同）。矩阵 25 行符合预期，偏离 0 行，取不到实际值 0 行。
- 模块自报的未过项 7 条，都是 INT-1 的，其中 `int1:unmet:depends_on_unmerged_pr58` 仍在。
- `decide`（随工具提交的 `gates.json`，判定日期 2026-12-25，给了第二遍的报告）：四个场次都是 `no_go`，退出码 0。负面事实是所需门禁 `not_met`（离线单轮 4 条，其余三个场次各 5 条）；证据缺口各 10 条：`head_not_on_git_base`、`gate_snapshot_unconfirmed`、7 条模块自报未过项和 1 条回执不是整体通过。没有 `report_tool_version_differs`。不给第二遍的报告时，证据缺口各多一条 `no_independent_rerun_report`，结论相同。

**模拟：做不了符号链接和硬链接时第 4、11 步读成什么。** 这两遍不是预演，也不在 `ec5365f` 的干净检出上：是提交之前在工作树里跑的（`research/` 与 `tests/` 的内容与 `ec5365f` 相同，那时还没有提交），只选第 4、11 两步（`--only`，这样的报告本来就不能用于判定）。做法是用 `sitecustomize` 让 `os.symlink`、`os.link` 一律报错；这**不是 Windows**，权限位、POSIX 那几类跳过没有模拟。二进制与 Lean 都在。

| | CPython 3.10.22（旧写法） | CPython 3.13.18（新写法） |
| :--- | :--- | :--- |
| 第 4 步 | `skipped`（`tests_skipped:21`）；`Ran 955`，跳过 21 次，涉及 13 条用例，失败 0、报错 0，`skip_list_complete = true` | `skipped`（`tests_skipped:20`）；`Ran 955`，跳过 20 次，涉及 12 条用例，失败 0、报错 0，`skip_list_complete = true` |
| `uncatalogued_skips` | 空 | 空 |
| 第 11 步 | `skipped`（`tests_not_run:14`）；合计 82 条：通过 68，跳过 13，不可用 1 | `skipped`（`tests_not_run:13`）；合计 82 条：通过 69，跳过 12，不可用 1 |

- 两遍差的那一次跳过、那一条用例是同一处：`RealStepTests.test_real_candidate_export_matches_the_frozen_set`，3.10 那一遍里它因为工作树有未提交的改动而跳过（`checkout_dirty:research`），3.13 那一遍跑到它时改动已经提交。除此之外两种写法读出来的 `skipped_tests` 是同一批 12 个编号，`tests_with_several_skips` 相同（INT-3 环境记录的三条用例：2 次、3 次、6 次）。
- INT-3 那条原先报错的用例在两遍里都是跳过 2 次，第 11 步的原因代码是 `skip_reasons_differ:hardlink_not_supported+symlink_not_permitted`；`test_swarm_review_packet` 的硬链接用例是 `hardlink_not_supported`；静默门控的那一条是 `not_available`（`silent_gate_unmet:symlink`）。
- 这两遍里走到这条路的是仓里真实的用例（此前本单自己的依据只有合成的测试树；复核会话用同样的模拟在 `413b86a` 上跑过），但跳过的原因是模拟出来的，解释器是 Linux 上的。它不能代替 Windows 上的重跑。3.10.22 是复核会话留在这台机器上的独立构建的 CPython，不是系统自带的。

这一次没有做的：缺二进制、缺 Lean 的环境里没有跑 26 步；没有在 Windows 上跑；没有第二个人；issue #62 上那两份 `0.7.0` 的报告没有拿来与这两遍对齐；上面两遍模拟没有在干净的检出上重做。

### 复核中发现并已处理的问题

先说明这里的“复核”指什么。本节记的前三轮复核，都是作者这一侧在同一个工作会话里启动的自动复核：由 AI 代理读代码和本文，用构造的输入去试工具，再把问题列出来；它们用的是作者这台机器和同一套检出。第四轮是提交之前由另一个模型（不是写这些代码的那个模型）做的自动复核；它同样是 AI 代理，从它给的复现命令看，用的也是这台机器上的检出。四轮都不是第二个人做的，不是第 1 节说的复核人，不能代替 AGENTS.md 第 3 节第 4 条要求的、由作者以外的人做的复核，也不算 AGENTS.md 第 2 节说的 `independent_review`，只能算作者一侧的自查。到写下这段话为止，本分支的改动还没有经过任何人的复核。本文早先的版本把第一轮写成“独立复核”，这个说法不对，已经改掉。

第一轮自动复核指出了 24 条问题，逐条复现后处理：工具里能修的都修了并补了回归用例；属于文档与实测不符的已更正；工具做不到的（证明两份报告出自两个人）如实写成局限。与读者最相关的几条：

- 此前合入前的 26 步全过加上一份手改的门禁文件就能得到四个 `go`；模块自报的未过项不进判定；复制一份报告改个角色就能冒充复跑；`decide` 接受手写的对齐结果。现在的规则见第 12、13 节。
- 此前候选链在摘要全部缺失时也算接上；INT-2 的命令以任何非 0 退出都算“拒绝”；全量单测的跳过数可以被标准输出里的杂讯盖住；缺条件时改走替身分支的用例被当成真实执行。现在的规则见第 6、7、11 节。
- 此前本文写“报告里没有 token 数”，与实际不符；已更正为第 14 节的说法。

推送之前的第二轮自动复核指出 6 条（2 条中等、4 条低）。用复核给的构造输入在修改前的提交 `eb416b6` 上逐条复现了；修改后用同一批输入重跑，下面第 1 至 4 条和第 6 条的结果都变了，第 5 条按原设计步骤状态不变，变的是报告里的说法。它们都要靠改过的模块输出或换过的参数才能触发：INT-1 `ea34ef8`、INT-3 `493c042` 的真实输出不会走到这些情形，第二次合并预演的各步状态不受影响。逐条处理如下，工具版本升为 `0.5.0`，各有回归用例：

- 回执写 `passed` 而有子项既没通过也不算“没有执行”（状态是 `error`、`skipped`、`not_applicable`，子项写成裸字符串或被整个拿掉）时，此前第 14 步照样 `passed`，Markdown 还写“回执里每一项都执行并通过”。现在期望的状态由工具逐项读到的内容推出，顶层清单另与逐项读到的核对（第 6 节第 14 步）；那句话只在逐项读到的确实如此时才写。
- 模块报未过项的字段是 `null` 或被改名时，此前读成“没有未过项”，判定可以得到 `go`。现在对应步骤 `failed`，判定另记缺项（第 13 节）。
- `--git-base HEAD` 时合入前的提交读成“在基线上”，`NOT AN ACCEPTANCE RUN` 的提示也不出现。现在基线引用不是默认值就提示，判定记 `git_base_not_default`（第 6、13 节）。
- INT-1 在 `fixed_source_recheck` 里自己报图谱核对 `failed`、或它转述的回执状态与回执不同而命令仍以 0 退出时，此前转录它的步骤照样 `passed`。现在第 12、14 步把 INT-1 自己的这几处说法互相对一下，候选链第 4 跳要求四处回执状态一致（第 6、11 节）。工具仍然不重做 INT-1 的任何核对。
- 代码注释和本文此前把固定的 `int2_validator` 标签说成“INT-3 真的调用了 INT-2 的校验”。标签只是 INT-3 报出的选择；已改写，并让 Markdown 报告把环境记录里对不上的地方点出来。步骤状态按原设计不变（第 6 节第 23 步、第 10 节）。
- 未过项的编号此前不带内容：INT-3 同一个代码下的几条共用一个编号，INT-1 的验收项按位置和状态编号，一次签认可以盖住不止一条。现在编号带内容摘要，重复的编号不放行（第 13 节）。

这一轮没有处理、如实留着的：复核里另外试过的几种改法（例如 `int3.verify_custody` 的输出里 `issues` 不为空而 `ok = true`、`anchors` 的逐项状态与 `anchored` 不一致、INT-1 计分里 `recheck.present = false`）不在这 6 条之内，工具现在仍然只转录这些字段。

推送之前的最后一轮（第三轮）自动复核指出 3 条，都是低。前两条要靠改过的 INT-1 输出才能触发，INT-1 `ea34ef8` 的真实输出不会走到；修改前的行为由新增的回归用例在 `006ce67` 的导出上确认（9 处失败：同一编号两处写法的 6 个子用例、连同别处一起改口的 2 个子用例、清单清空的 1 条用例），修改后这些用例全部通过。复核的脚本在修改后也重跑了一遍，结果写在下面各条里。工具版本升为 `0.6.0`：

- 上一轮对第 14 步的修改留了一个口子。回执里的子项有两种写法，工具读了 `checks` 里的一份之后，顶层同名的那一份就不读了。所以在 `checks` 里给两个附加项各添一份 `passed`，顶层那两份保持 `not_run` / `not_available`（或写成 `failed`），再把清单和状态照“整体通过”写，第 14 步照样 `passed`，Markdown 还写“回执里每一项都执行并通过”；INT-1 另外三处也一起改口时，26 步全过，签认之后判定是 `go`。现在两种写法各读各的，同一个编号读到两次时这一步 `failed`（第 6 节第 14 步）。修改后重跑复核的输入：只改回执时第 14 步 `failed`（`expectation_mismatch:receipt_status`），候选链 `not_available`；四处一起改口时判定是 `no_go`（`step_failed:int1.recheck`）。
- 判定此前不看回执的状态，只看第 14 步过没过。回执是 `required_checks_passed` 时，挡住判定的只有 INT-1 自己报的 `fixed_source_recheck_not_fully_executed`；INT-1 的两份清单若是空列表而回执照旧，26 步全过，判定是 `go`，没有任何东西需要签认。这与本节上面“判定也会一直被它们挡住”的说法不符。现在判定另从回执状态记一条待签认项（第 13 节“回执不是整体通过”）。修改后重跑复核的输入：四个场次是 `conditional`，唯一的阻塞项是 `module_unmet_item:int1:recheck_receipt:required_checks_passed:…`。
- 本节此前把第一轮自动复核写成“独立复核”，没有说明是谁做的。在本仓库里“独立”是有定义的词（第 1 节的复核人不是作者；AGENTS.md 要求 `independent_review` 与 `author_self_check` 分开填写），读者会把它读成有第二个人审过。已在本节开头写明三轮复核各是什么。这一条只改本文，没有对应的代码或用例。

这一轮之后仍然如实留着的：回执不是整体通过这件事，现在在判定里有两条说的是同一件事的阻塞项（INT-1 自己报的一条、判定从回执状态记的一条），要各签各的，工具不替维护者合并它们。工具仍然只读 INT-1 写出的回执，不重做回执里的任何一项核对；回执里的字段若被成套地、前后一致地改掉（例如把两个附加项的状态连同所有清单都改成 `passed`），工具看不出来，这属于第 12、13 节说的“挡得住误用，挡不住有意伪造”。

提交之前的第四轮自动复核（另一个模型做的）指出 2 条，都是中等：

- **“模块在本 SHA 上”是按导入路径判断的，不是按检出。** 此前 `default_module_available` 用 `find_spec` 找模块，再看找到的目录里有没有入口文件，没有核对那个目录是不是在检出里。`research/` 是命名空间包，所以 `PYTHONPATH` 上（或已安装的包里）另有一份 `research/multi_premise`、`ranked_replay`、`blind_three_arm` 时，检出里没有的模块也读成“在”；各步的子进程继承同一份环境变量，执行的就是那一份代码。报告却记着本检出的 HEAD，`modules_present` 全是 `true`，`redactions` 是空的，`PYTHONPATH` 在报告里没有任何痕迹。在修改前的提交 `6081f63` 上复现了：另克隆一份检出到这个提交（三个模块都不在），把 `PYTHONPATH` 指向带三个模块的预演检出，用 `--only` 选 INT-2 的五步和 INT-3 的两步，`modules_present` 三项都是 `true`，这 7 步全部 `passed`，报告的 `head_sha` 是 `6081f63…`。按复核的分析，它不至于让判定给出错误的 `go`：合入之后检出自己的那一份排在导入路径最前面，判定还要求 HEAD 在基线上并且等于确认过的 `dev_sha`；这一点是读代码得出的，没有另外做实验。但报告的确定性段里有一句不属实的话，这是工具的缺陷。现在的规则见第 3 节：模块在不在只看检出目录；`run` 在所有步骤之前核对子进程只从本检出导入 `research`，不是就以退出码 2 结束，一步都不执行，也不出报告；报告多了 `child_imports`。工具版本升为 `0.7.0`。修改后同一条命令以退出码 2 结束，标准错误点名预演检出的 `research` 目录，输出目录是空的。回归用例 5 条（原有的“残留目录”一条按新规则改写）：导入路径上找得到而检出里没有的模块不算在，检出里指到检出之外的符号链接不算在；探针读到别处的目录、读不到目录或问不出结果时 `run_all` 抛错，并且此外没有启动任何命令；导入路径环境变量只记名字、不进确定性段；两条真实子进程用例（探针本身，以及复核给的复现：`PYTHONPATH` 上放一份一执行就留记号的三个模块，`run` 以 2 退出、没有报告、记号没有出现）。把修改分三处各自退回去试过（在一份临时克隆里，用完即删）：按导入路径判断时 2 条用例失败，探针读到别处的目录而不拒绝时 5 处失败（一条用例的 3 个子用例和 2 条真实子进程用例），去掉“解析之后仍在检出里”时 1 条失败。
- **PR 正文里的数字停在旧提交上。** 正文写的是 `6c24084` 和 `bbb951b` 上的读数，分支后来又有三个提交（门控清单 42 项变 43 项，本文补了第三次合并预演），所以正文里的新增行数、门控清单的项数与条数、INT-1 的待签认项条数和证据缺口条数、INT-1 的参考提交号都与本文不一致。这一条不涉及仓库里的文件：正文已按当前提交和最新一次预演重写。

这一轮之后仍然如实留着的：对导入位置的核对只管 `research` 这个包，只在所有步骤之前做一次；`PYTHONPATH` 上的目录顶替标准库模块这类情形工具不查，只在 `local` 段记下变量的名字（第 3 节）。`modules_present` 看的是工作树里的文件，没有提交的文件要靠 `git.dirty` 和判定的 `worktree_dirty` 挡。

### 仍然开着的事

1. 验收运行：三个模块与本工具已合入 `dev`（文首“当前状态”）。issue #62 上有两份针对 `dev@97631da` 的自报运行（另一位贡献者的 `assembler`，本单作者账号的 `rerunner`），两份的确定性摘要不同，都是工具 `0.7.0` 出的；**一对结论为 `match` 的总装与复跑仍然没有**。PR #78 已合入（`3219a9a`）；它之后的改动（门控清单完整性的改动、对齐 INT-3 的改动、`0.10.0` 的复核修复、`0.11.0` 的跳过计数、`0.12.0` 的复核修复）合入之后，那两份报告都过期，总装与复跑要在合入之后的同一个 `dev` SHA 上各重跑一遍，三个二进制要从那个 SHA 的 `rust/` 重新构建（#58 改了 pm-atlas）。哪一份算总装、自动化会话执行的那一份复跑算不算数，要维护者定。各模块的命令行、输出字段、测试编号、INT-2 的拒绝方式或钉住的三个摘要若与本文记录的不同，先改 `research/assembly/` 里的清单并复核。
2. 独立复跑：门禁没有关上。已有的一份复跑由本工具作者账号的自动化会话执行，算不算独立复跑由维护者定；不算的话仍需要另一位同学认领。
3. 两处推断需要维护者确认：6 + 1 的对应关系；四个场次与门禁的对应关系。
4. 工具证明不了独立性，也挡不住有意伪造的报告或门禁文件（第 12、13 节）。
5. 本单没有在 Windows 上运行过。issue #62 上另一位贡献者的两遍是在 Windows 上跑的（工具 `0.7.0`），其中一遍暴露了 `0.11.0` 修的缺陷；**修复之后没有人在 Windows 上重跑过**，修复在 Windows 上是否奏效没有验证。即使奏效，那台机器上第 4、11 步预期是 `skipped` 而不是 `passed`，一侧 Windows、一侧 Linux 的一对仍然到不了 `match`（文首“当前状态”）；总装一侧要在 Linux 或 WSL 上重做，或者由维护者决定怎样对待这种平台差异。
6. Python 低于 3.10 时有 8 步跑不了；验收运行需要 3.10 及以上。
7. 三个二进制没有 `--version`，cargo 与 rustc 版本要人工填。
8. 人的复核：本节记的四轮复核都是自动复核（前三轮在作者一侧，第四轮由另一个模型做），“`0.10.0`”“`0.12.0`”两小节处理的意见也都是模型复核，没有一轮是人做的。本 PR 仍然需要作者以外的人复核（AGENTS.md 第 3 节第 4 条），目前没有人做过。
