# INT-3（#61）：#56 盲测包与 #47 三组运行回执的适配

把 #56 的盲测包（封存、发布、冻结、评分、复算）和 #47 的三组运行回执（预算、用量、三组汇总）接起来。
代码在 `research/blind_three_arm/`，改动只在这个包、它的测试和本文之内；`benchmarks/blind/`、`research/three_arm_replay.py`、`research/ranked_replay/`、`bench.json` 与跨仓契约都没有改。

- 基线：最初做在 `dev@dfa9ed819b91b8567f8be91d4dff19b374e3507e` 上。本文现在说的是 PR #63（INT-2）合入 dev 之后的状态，做在 `dev@84fbd7510e3f1ec08fb3ea07f3d423ee3fa0e6ba` 之后（2026-12-25）。
- 范围：只做适配。封存、发布、泄漏检查、冻结、判分、复算调用 `benchmarks/blind/blindlib`；上限校验、三组汇总和成对计数调用 `research/three_arm_replay.py`。
- 本单新增的东西：匿名题号、三份隔离输入、有序输出的冻结回执、计费口径、脱敏报告，以及保管端对这些新增部分的复算。
- 仓内样例是 #56 的 10 道合成题加规则模拟臂的冻结输出，标记为 `synthetic_offline_only`。没有调用任何模型，样例数字不代表任何模型或系统的能力。
- INT-2（#60）由他人认领，实现在 PR #63，已合入 dev（合并提交 `8e16c9b`）。本层从它取冻结格式、绑定元组和信任锚规则（`int2_binding.py`），快照的组装和结构校验直接调用它的 `research.ranked_replay.freeze`，本层不再带镜像。不取判分：#36 桥接题的判定仍由 #56 的 `score_run` 做。对接细节、#63 作者对接口问题的答复和仍然开着的几条见第 9 节。

## 1. 复跑

在仓库根目录执行。只用 Python 标准库（本次在 Linux 上用 Python 3.13.18 和系统自带的 3.9.25 各跑过），不需要 Lean、Rust 二进制、网络或密钥。Windows 上把 `python3` 换成 `python`。

```sh
# 一条命令：发布 → 三份隔离输入 → 导入三组有序输出 → 冻结 → 评分 → 保管端复算
python3 -m research.blind_three_arm.cli run --out-dir /tmp/int3-run

# 保管端复算：输入只用 custodian/ 与 frozen/，比对对象是 report/；带上冻结时、发布时另行留存的摘要
# （不带 --expected-freeze-sha256 时最好的结果是退出码 4：只是目录内自洽，不算通过）
python3 -m research.blind_three_arm.cli verify --run-dir /tmp/int3-run --custody-only --no-write \
  --expected-freeze-sha256 92eede02650469c0bec4007b26750c112f6f5d554ec001851990f7a55c74e024 \
  --expected-release-sha256 70849a26e20e20b52ee602d013302ede0421b4b7b004da7d9a551c581fbb5528

# 测试
python3 -m unittest tests.test_int3_blind_three_arm -v
```

`run` 的输出目录必须是新的或空的。默认参数下，它打印的摘要应当是：

| 字段 | 值 |
| --- | --- |
| `ok` / `verify_ok` / `matches_committed_sample` | `true` |
| `verify_anchored` / `verify_conclusion` | `true` / `consistent_with_supplied_freeze_digest` |
| `verify_anchor_origin` | `same_process_one_command_run` |
| `tree_sha256`（运行目录里进摘要的 91 个文件；另有 3 份环境记录不进，见下） | `95f61ff27e13077c64abab77a10e573d1c2bfb910546e4005ec47abd59a1888e` |
| `release_sha256` | `70849a26e20e20b52ee602d013302ede0421b4b7b004da7d9a551c581fbb5528` |
| `freeze_receipt_sha256` | `92eede02650469c0bec4007b26750c112f6f5d554ec001851990f7a55c74e024` |
| `report_sha256` | `67d8dba120cbb22bd32fb903b07ab769761a8b662b7664c8e92e06130dd11fb6` |
| `int2_pack_sha256`（题包视图） | `fcc77ac99ef74d68bd14dd732016929d998c4e2fe89df696375e5096aaf457f5` |
| `int2_frozen_sha256.A` | `709f00207cba4fa51a84cf3a03e892e38fdd25e7aafd08b3ad0b9fa60cb9e27c` |
| `int2_frozen_sha256.B` | `f1f04b729bf9f6b89fa29c74a8a7a8862f88479c1f8cd61cfd1d377770311d2e` |
| `int2_frozen_sha256.C` | `e836ee32f24c8950360e3a11ddbddb060b193458d669c2e91257ba6981919dff` |
| `int2_validator` | `research.ranked_replay.freeze` |

`verify_anchor_origin` 说的是：`run` 里复算用的两个摘要，是同一个进程里发布、冻结两步刚返回的值，不是另行留存的。它只说明核对这条线是通的。真正的信任锚要由操作者在冻结当时把 `freeze_receipt_sha256` 记到运行目录之外，复算时用 `--expected-freeze-sha256` 给回来（上面第二条命令就是这样用的；对仓内样例来说，本文这张表就是那份另行留存的记录）。

`int2_frozen_sha256` 是三份 INT-2 冻结快照的摘要，也就是绑定元组的第一项（第 9 节）。

输出里的 `int2_validator` 是结构校验的标签，固定是 `research.ranked_replay.freeze`：INT-2 的 `freeze` 模块随仓提交，本层直接调用它，没有第二套（9.5）。#63 合入之前它随环境而变（只有镜像时是 `local_mirror_of_pr63_at_353b662`，那个包可导入时是 `research.ranked_replay.freeze+local_mirror`）；这两个标签都已经没有了。它的接口变了、问不到时，命令在写出任何东西之前以 `int2_interface_drift` 停下。除了打印，冻结、评分、复算三个阶段各自把标签连同实际的调用次数写进运行目录的 `environment/<阶段>.json`（环境记录，第 2.1 节），输出里的 `environment_records` 说明写在哪、写成没有。这几个文件不进 `tree_sha256`，也不进任何别的摘要。`run` 最后算 `tree_sha256`、与仓内样例比对时，也不打开它们（2.1 第 2 条）。所以默认 `run` 之后运行目录里一共是 94 个文件，`file_count` 报的 91 是进了摘要的文件数。

旧键 `int2_validator_stdout_only` 已经删除（2026-12-25）。它是 `int2_validator` 的同值别名，加环境记录之前标签只用它打印；之后为了不让 INT-4（#62）的装配步骤读空，在 `run` 和 `freeze` 的输出里并排留过一段时间。现在四个子命令都只给 `int2_validator`（已测）。INT-4 的装配工具（`research/assembly/`）已经在同一个集成分支上对齐（提交 `6847343`，工具版本 `0.9.0`）：它只读 `int2_validator`，不再把旧键当备用的读法，要求标签等于字面值 `research.ranked_replay.freeze`。这一句此前写的是“它先读 `int2_validator`、读不到才读旧键……要另行对齐”，那说的是 `dev@84fbd75` 上的 INT-4，对齐之后不再成立（第 13 节）。

退出码：

| 退出码 | 含义 | `error_code` |
| --- | --- | --- |
| 0 | 通过 | 无 |
| 1 | 命令没有开始做事就被挡下：本入口的预检（运行目录或输入文件不存在、输出目录非空、开关搭配不对），或 pm-blind 工具拒收了输入（母版不合规、时间标签格式不对） | `usage_run_dir_missing`、`usage_input_file_missing`、`usage_out_dir_not_empty`、`usage_needs_simulate`；`blind_error` |
| 2 | 参数写错（argparse 自己的退出码） | 无 JSON 输出 |
| 3 | 本层拒收或完整性未过：任何带检测代码的拒收、被判 `tampered`、复算不一致；`freeze --record-arm-rejections` 把一组的拒收记进了回执（冻结写成了，但不算通过） | 第 10 节各表和 10.1 的检测代码（两处合起来是全部，有测试守着）；读到形状不对的文档时是 `malformed_document`；记了拒收的冻结是 `arm_rejected_at_freeze` |
| 4 | 只有 `verify` 会给：做了的检查都过了，但没有给 `--expected-freeze-sha256`。结论是 `internally_consistent_only_not_anchored`（目录内自洽），不算通过 | 无；输出里 `ok = true`、`anchored = false` |

退出码 3 不等于“有人篡改”：例如运行目录在、但里面缺 `public/`，也是 3（`directory_missing`）。具体原因看 `error_code`。

`freeze` 的退出码 3 有两种，要分开读（第 3 节第 6 步）：

- 默认：一组的输出没过冻结前的检查，整次停下，**什么都没有冻结**，三组都一样。输出里的 `error_code` 是那项检查的检测代码，另有 `arm_level_rejection`，写明是哪一组、什么都没冻结、以及下面这个开关。
- 带 `--record-arm-rejections`：其余的组照常冻结，没过的那一组作为“被拒收”连同检测代码记进回执。**冻结写成了**，输出里照常有 `freeze_receipt_sha256`，另有 `arm_rejections`；`ok = false`、`error_code = arm_rejected_at_freeze`，退出码仍是 3。之后的 `score`、`verify` 照常出报告，被拒收的组不判分；这两步的退出码也是 3，带齐摘要的 `verify` 也不给 0。

**`--expected-freeze-sha256` 是可选参数，这是有意的，与 PR #63 不同。** PR #63 的命令行把预期摘要（`--expected-sha256`）设成必填，不给就不运行。本层的 `verify` 不给这个参数也会运行，结果是退出码 4、`anchored = false`、`conclusion = internally_consistent_only_not_anchored`。这是分支负责人定下的口径，不是没做完。理由有两条：

- 它仍然是“不给就不算过”：不带摘要时退出码不是 0，结论不是通过。`verify` 给 0 的路只有一条，就是做了的检查都过、而且给了的冻结摘要与留存回执的摘要相同（`cli.verify_exit_code`；给了但对不上是 3）。两种范围、写不写盘、带不带发布摘要，都是这样（已测）。
- 保管人手头没有摘要时，仍然看得到“目录内自洽”这一步的结果（哪些检查做了、哪些跳过了、有没有不一致），同时被明白告知这个结果没有锚。必填的做法下这一步根本跑不了。

读输出时注意：退出码 4 的输出里 `ok = true`。`ok` 只说明做了的检查都过了，单看它不能当作通过；要连同 `anchored` 和 `conclusion` 一起读，或者直接看退出码。另外，只有 `verify` 的 0 表示“对着给定的冻结摘要核对通过”。`run` 的 0 表示整条流程走通，它复算时用的摘要是同一个进程刚算出来的（`verify_anchor_origin = same_process_one_command_run`）；`score` 的 0 表示评分完成且完整性检查没有发现问题，有没有给摘要另记在 `out_of_band_freeze_digest`。
退出码 4 的原因：连保管端留存的回执一起被重做的运行，在目录内同样自洽（第 12 节第 4 条，已测：这样伪造出的运行多一个 Top-1 命中，不带摘要的复算各项检查全部为真）。所以不带摘要的复算不能和带摘要的通过读成一回事。`verify` 的输出和写出的两份复算报告里都有 `anchored`、`conclusion`、`anchors`（每个摘要是 `matched`、`mismatch` 还是 `not_supplied`，以及给的值）、`checks_executed` 和 `checks_skipped`（跳过的每一项及原因）。`anchored` 只看冻结摘要：留存回执里带着 `release_sha256`，它与重建的发布不符时另有 `release_mismatch`。工具分辨不了调用方给的摘要是不是真的另行留存过，报告只记“给了没有、对上没有”。
耗时只打印在标准输出的 `elapsed_ms_stdout_only` 里，不进入任何文件和摘要。

哪些摘要在哪一轮变过：

- **2026-12-25（#63 合入之后的这一轮）**：`freeze_receipt_sha256`、`report_sha256`、`tree_sha256` 变了（上表是新值；此前是 `34978e44…faf4`、`21143cf7…7118`、`300c4a12…5790`），回执里三组的 `arm_freeze_sha256` 也都变了。原因有两处：
  - 冻结回执和两份报告里的 `int2_binding.interface_pin` 由 PR 头 `353b662`（`open_unreviewed_unmerged`）改成合并提交 `8e16c9b`（`merged`）。
  - 没有作答的行多了可选的自报原因 `status_reason`（第 5 节）：样例里 A 组两行、B 组一行带了它，这两组的 `arm_output.json` 变了，C 组的没变；冻结回执逐题多一项 `status_reason_sha256`，保管端报告逐题行多一项 `status_reason`。
  - 没变的：`release_sha256`、`int2_pack_sha256`、三份 `int2_frozen_sha256`、`public/`、三组输入、三份快照和题包视图。删掉镜像、改成直接调用 INT-2 的 `freeze`，没有改变快照的任何一个字节（有用例钉着这四个摘要删镜像之前的值）。脱敏报告里变了的只有 `arm_freeze_sha256`、`interface_pin`、`freeze_receipt_sha256`、`report_sha256` 这几个值，各组的计数、计费和逐题部分一个字没变。进摘要的文件仍是 91 个。
  - **上一版冻结的运行目录，用现在的代码评分、复算不会通过**：留存回执里钉的接口提交不同，三组各报 `int2_binding_mismatch`，退出码 3（已测，另拿删镜像之前跑出的一棵样例目录试过）；保管端复算（`verify`，两种范围都是）的问题清单里，这 3 条后面还跟着由同一处差别带出来的 `recompute_mismatch`（两份报告各一条）和 `recompute_unexpected_file`（`custodian/blind/` 下三组逐名次的文件，样例是 48 条），`score_recompute_ok` 也因此不过，它们不是另外的问题。三组在脱敏报告里因此是 `tampered`，虽然谁也没有改过什么；这和绑定真被改过时报的是同一个代码，工具不区分（第 13 节）。那样的目录要用当时的代码复算。
- 此前的一轮外部复核之后，`report_sha256` 和 `tree_sha256` 变过一次（由 `10c28350…6313`、`d2c84a94…90f1` 变成 `21143cf7…7118`、`300c4a12…5790`）。原因有三处，都在两份报告里：脱敏报告的逐题部分不再给对错与首个正确名次，这些挪到了保管端报告，脱敏报告另多一项范围说明 `per_item_scope`（第 8 节）；合成样例的用量状态由 `measured` 改成 `simulated`（第 6 节）；每组多一项 `freeze_rejection`（第 3 节第 6 步）。那一轮 `release_sha256`、`freeze_receipt_sha256`、`int2_pack_sha256`、三份 `int2_frozen_sha256`、三组输入、三组输出、三份快照没有变：改动没有碰发布和冻结的内容，没有一组被拒收时冻结回执逐字节不变（已测）。
- 更早的一轮复核改过保管端报告（每条判定多一个 `int2_candidate_state`）和两份复算报告（多了锚与跳过项的字段），`tree_sha256` 那时变过一次。加环境记录没有改变任何摘要，仓内样例里只有清单文件 `expected/tree_manifest.json` 多了一项 `not_in_tree_sha256`（这一项不在 `tree_sha256` 的计算范围内）。

`verify --custody-only` 不带 `--no-write` 时，会把结果写到 `custodian/verify_report_custody_only.json` 和 `report/verify_summary_custody_only.json`，不覆盖全范围复算的两份报告；但运行目录会多出这两个文件，与仓内样例的清单不再逐文件相同。上面的命令因此带了 `--no-write`。不带 `--no-write` 时还会写一份环境记录 `environment/verify_custody_only.json`（全范围是 `environment/verify.json`）；带了 `--no-write` 就不写，输出里记 `environment_record.written = false`、`reason = no_write_requested`。

中途失败的 `run` 或 `publish` 不清理已经写出的文件，留着供排查；修好之后换一个新目录重跑。发布因泄漏被拒时，目录里只有一份 `custodian/leak_report.json`（第 3 节第 2 步），同样要换新目录。

真实运行时三组作答发生在发布与冻结之间，所以各阶段另有子命令：

```sh
python3 -m research.blind_three_arm.cli publish --run-dir DIR --master master.json --run-config run_config.json [--include-unqualified] [--demo]
#   …三组各自只读 DIR/arms/<组>/input/，把结果写到 DIR/arms/<组>/output/ …
python3 -m research.blind_three_arm.cli freeze  --run-dir DIR --expected-release-sha256 <保管端告知的发布摘要> [--now 2026-12-23T00:00:00Z] [--record-arm-rejections]
#   …把 freeze 打印的 freeze_receipt_sha256 记到运行目录之外…
python3 -m research.blind_three_arm.cli score   --run-dir DIR --expected-freeze-sha256 <冻结时留存的摘要>
python3 -m research.blind_three_arm.cli verify  --run-dir DIR --expected-freeze-sha256 <冻结时留存的摘要> --expected-release-sha256 <发布摘要>
```

`publish` 默认生成随机盐和随机匿名密钥，所以两次发布的摘要不同；`--demo` 改用公开的演示盐与演示密钥，只允许合成题集。

`freeze` 不带 `--now` 时，把当前的 UTC 时间写进回执的 `frozen_at`。这个字段在 `freeze_receipt_sha256` 的摘要范围之内，也会进两份报告的 `bindings`，所以对同一批输出冻结两次，得到的 `freeze_receipt_sha256` 不同；要逐字节复现就给 `--now`（样例固定用 `2026-12-23T00:00:00Z`）。时间标签进摘要是沿用 #56 `freeze_responses(now=...)` 的做法；它是调用方给的标签，不是可信时间戳（第 12 节第 5 条）。`publish` 的 `--now`、`--order-seed` 同理。

`score` 的 `--expected-freeze-sha256` 是可选的：给了而对不上，不评分（`expected_freeze_digest_mismatch`，退出码 3）；没给时照常评分，输出里 `out_of_band_freeze_digest = not_supplied`。评分报告本身不记“给没给摘要”（它必须能由保管端材料和冻结产物逐字节重建），但它的 `bindings.freeze_receipt_sha256` 写明了是对着哪一份回执评的，拿自己留存的摘要去比这个字段即可。

其它开关：`run --simulate` 不导入仓内冻结输出，改让规则模拟臂读各自的输入现场生成（改了发布策略或运行配置时用，例如 `run --simulate --exclude-unqualified`；不带 `--simulate` 也不带 `--arm-outputs` 就改这两项，预检直接以退出码 1 挡下）；规则模拟臂只回答合成发布，在别的发布上报 `simulation_forbidden`；`refresh-sample` 是维护入口，用来重新生成仓内样例。

## 2. 目录与角色

一次运行是一棵目录树，按角色分目录。单机上它们在同一棵树里，隔离体现为“每个阶段不读别人的目录”；真实运行时它们在不同机器上。

| 目录 | 谁持有 | 内容 |
| --- | --- | --- |
| `custodian/` | 保管端 | `sealed_bundle.json`、`commitment.json`、`public_pack.json`（#56 的三件产物，带原题号）；`anon_key.json`、`anon_map.json`；`release_policy.json`、`run_config.json`、`custody_record.json`（含发布时算出的 `int2_pack_sha256`）；`leak_report.json`；`freeze_receipt.json`（留存副本）；`blind/<组>/rank<r>/`（逐名次的 pm-blind 作答、冻结回执、评分报告、复算报告）；`custodian_report.json`（含逐题的对错类别与首个正确名次，这些不进脱敏报告）、`verify_report.json`（`--custody-only` 的结果另写 `verify_report_custody_only.json`） |
| `public/` | 公开 | `arm_pack.json`（匿名题号的可见包）、`run_config.json`、`release.json`（发布回执） |
| `arms/<组>/input/` | 各组 | `public/` 的逐字节副本，三组相同 |
| `arms/<组>/output/` | 各组 | `arm_output.json`，可选 `cache/`。`arms/` 下只能有三个组目录，组目录下只能有 `input/` 和 `output/` |
| `frozen/` | 评测方 | `arms/<组>/`（三组输出的冻结副本；冻结时被拒收的组，这里是它当时那份输出的原样副本，留作证据，留不了时是空目录）、`int2/<组>.json`（INT-2 冻结快照，格式 `pm725.ranked-replay/frozen/v1`）、`int2/pack.json`（快照对应的题包视图）、`freeze_receipt.json`。这棵目录是封闭的：多出任何文件或目录，评分和复算都报出来（9.5） |
| `report/` | 公开（范围见第 8 节） | `deidentified_report.json`（脱敏三组报告：各组的汇总数；逐题只有各组自己交上来的状态与用量，没有逐题的对错和名次）、`verify_summary.json`（复算结论，只含检测代码） |
| `environment/` | 不属于哪个角色；哪个阶段跑的，哪个阶段写 | `freeze.json`、`score.json`、`verify.json`、`verify_custody_only.json`：环境记录，各阶段报的 INT-2 结构校验标签和实际调用次数。不进任何摘要，没有哪个阶段读它，算样例清单时也不打开它（2.1） |

各阶段读写：

| 阶段 | 角色 | 读 | 写 |
| --- | --- | --- | --- |
| `publish` | 保管端 | 母版、运行配置 | `custodian/`、`public/`、`arms/<组>/input/`（泄漏检查先过，才写后两处） |
| 三组作答 | 各组 | 仅 `arms/<组>/input/` | `arms/<组>/output/` |
| `freeze` | 评测方 | `public/`、`arms/` | `frozen/`；把回执交存为 `custodian/freeze_receipt.json` |
| `score` | 保管端 | `custodian/`、`frozen/` | `custodian/blind/`、`custodian/custodian_report.json`、`report/deidentified_report.json` |
| `verify` | 保管端 | 输入：`custodian/`、`frozen/`；比对对象：`report/deidentified_report.json`（必须在）；默认另核对 `public/`、`arms/` | `custodian/verify_report.json`、`report/verify_summary.json`；`--custody-only` 时文件名带 `_custody_only` |

#56 的 `commitment.json` 按设计是公开文档，但它按原题号列出每题状态，所以这里不交给三组；公开侧只带它的两个摘要（集合承诺、顺序承诺）。

### 2.1 环境记录 `environment/<阶段>.json`

INT-2 冻结快照的组装和结构校验现在只有一套：直接调用随仓提交的 `research.ranked_replay.freeze`（9.5）。#63 合入 dev 之前有两套（本地镜像；那个包可导入时再加上它的 `freeze`），用哪一套取决于运行环境，不取决于输入，这份记录当初是为了让只拿到运行目录的人看得到这一项。镜像已经删除（2026-12-25），标签成了常量。记录留了下来，记的是别的产物里没有的一件事：INT-2 的校验函数在这一阶段实际被调用了几次。`freeze`、`score`、`verify` 写完自己的产物之后，各自另写一份记录（代码在 `envrecord.py`）：

```json
{
  "schema": "pm-int3/environment-record/v1",
  "stage": "verify",
  "int2_validator": "research.ranked_replay.freeze",
  "int2_structural_check_calls": {"research_ranked_replay_freeze": 6},
  "int2_interface_pin": {"issue": 60, "pull_request": 63, "commit": "8e16c9b2…", "state_when_pinned": "merged"},
  "about_freeze_receipt_sha256": "92eede02…",
  "recorded_at": "not_recorded",
  "in_tree_sha256": false, "in_any_digest": false, "read_by_any_stage": false, "authenticated": false,
  "tool_version": "pm-int3-bridge/0.1.0", "note": "…"
}
```

- `int2_validator` 是标签，固定是 `research.ranked_replay.freeze`。镜像时代的两个字段 `int2_validator_choices`、`int2_real_package_present` 已经没有了，`int2_structural_check_calls` 里镜像那一项（`local_mirror`）也没有了；剩下那一项的键名 `research_ranked_replay_freeze` 没有改。格式名仍是 `pm-int3/environment-record/v1`，键集合有用例钉着。
- `int2_structural_check_calls` 是这一阶段里 INT-2 的 `validate` / `freeze_ranked` 实际被调用的次数，是计数，不是推断：干净的样例运行里，冻结是 3 次（三组各建一次快照），评分和复算各 6 次（三组各重建一次，再各校验一次盘上的快照）。快照对不上留存的锚时不会走到盘上快照的结构校验，次数会相应变少（已测：三份快照都被删时，评分是 3 次）。每次调用之前的接口自检（9.5）不计在内。
- `about_freeze_receipt_sha256` 只为对上这是哪一次运行，不是绑定。
- 不记时间：时间同样随运行而变，本层也没有可信时间戳。

这份记录和其余产物分开对待，五条规矩：

1. **不进任何摘要。** 发布回执、冻结回执、两份报告、两份复算报告都不引用它，`tree_sha256` 也不含它。原因：它记的是这一次运行里发生了什么，不是输入的函数（同一份输入，快照对不上锚时调用次数就不同）；它又是自报的、没有摘要保护的记录（见本节末）。放进摘要不会让它变得可信，只会让别的产物的摘要跟着它变。#63 合入之前另有一条理由：记录里的标签在“只有镜像”和“那个包可导入”两种环境下不同，放进任何一个摘要，样例就只能对上其中一种环境。现在标签是常量，干净的默认运行里这三份记录两次运行逐字节相同（已测），这一条理由不再成立；规矩没有因此放松。样例清单 `expected/tree_manifest.json` 里的 `not_in_tree_sha256` 列出了被排除的四个确切路径和原因。排除按路径逐个比，不是整个目录：`environment/` 下多出别的文件，照样进清单，样例比对会报 `unexpected`。
2. **没有哪个阶段读它，算样例清单时也不打开它。** `envrecord.py` 只写、只删（删的是本阶段自己上一次的记录，第 5 条），不读内容。评分和复算读的仍然只有 `custodian/`、`frozen/`、作为比对对象的 `report/`，以及全范围复算时的 `public/` 与 `arms/`；任何结论都不取自这份记录（已测：评分和两种范围的复算过程中，没有打开过 `environment/` 下的任何文件来读）。
   - 样例清单这一步不是阶段，但它扫的是整棵运行目录：`run` 最后算 `tree_sha256`，默认参数时再与仓内样例比对（`sample.tree_manifest`、`compare_with_expected`）。被排除的四个路径在求摘要之前就跳过（`common.tree_files` 的 `skip` 参数），不打开，也不顺着符号链接去查另一头；对它只看目录项本身是不是一个真目录（是的话照常进去，见下面“跳过的只是这四个确切的路径”那一条）。记录是普通文件、乱码、读不了的文件、硬链接、符号链接、悬空的符号链接，或者根本不在，清单和 `tree_sha256` 都一样，比对结果都是一致；符号链接的另一头在进不去的目录里，或者名字长过系统上限，也一样（已测，九种情况；探针确认整条 `run` 没有打开过 `environment/` 下的任何文件来读，清单打开的恰好是进摘要的 91 个文件）。
   - 复核指出过这一处：先前的写法是把整棵目录的文件都读出来求摘要，再把这四条丢掉。那时摘要里同样没有它们，但 `run` 确实读过这三份记录；记录被换成符号链接时，样例比对以 `symlink_rejected` 结束，读不了时抛 `PermissionError`。评分和复算不走这一步，结论从来不受影响；改的是“没人读它”这句话在 `run` 的汇总里也成立。
   - 跳过的只是这四个确切的路径。`environment` 本身被换成符号链接时，清单和树里别的符号链接一样拒收（`symlink_rejected`），不顺着进去；某个路径被换成目录时，目录里的文件不在排除之列，照样进清单，比对报 `unexpected`（都已测）。别的调用（三组输入输出、`public/`、`frozen/`）用的 `tree_files` 不带 `skip`，一个路径都不跳。
   - 那之后的一次复核又指出，上面这些在 Python 3.9 上有一种情况不成立。那时 `tree_files` 用 `Path.rglob` 列目录，3.9 的 `rglob` 会顺着每个目录项去查类型。被排除的路径是符号链接、另一头在一个进不去的目录里时，它不报错，而是把 `environment/` 里排在链接后面的子目录丢掉：子目录里的文件不进清单，样例比对报一致（同一棵目录在 3.13 下报 `unexpected`）。另一头的名字长过系统上限时，3.9 下直接抛 `OSError`。现在 `tree_files` 用 `os.scandir` 逐层列目录，只看目录项本身的类型，不顺着链接查（已测，就是九种情况里的后两种；3.9.25 和 3.13.18 下结果相同）。这个问题只在事后改过的运行目录上直接调用 `tree_manifest` / `compare_with_expected` 时碰得到：`run` 只往空目录里写，评分和复算不走清单这一步。
   - 同一个根源还有一面，两个版本都有：`rglob` 碰到列不出来的目录（例如权限位全清）也不报错，当它是空的。`tree_files` 是三组输入输出、`public/`、冻结目录共用的，所以改之前在这些目录里放一个列不出来的子目录，里面的文件评分和复算都看不见，结论照样是通过（改之前实测如此）。现在哪一层目录列不出来，就以 `directory_unreadable` 拒收，不当作里面没有文件（已测：清单拒收；冻结之前出在一组的输入或输出里，冻结拒收；冻结目录里的，评分时该组整组 `tampered`；三组输入、输出和 `public/` 里的，全范围复算各记一条、不通过；`custodian/blind/` 里的，命令行退出码 3）。泄漏扫描自己的遍历没有改（本层 `arm_io` 里两处，#56 的 `scan_dir` 一处，仍是 `rglob`）：它们扫的目录在同一阶段都另外过一遍 `tree_files`，有符号链接或列不出来的目录时那一遍会拒收或记问题，但扫描本身不会说“有一部分没扫到”。
3. **删改它不改变任何结论。** 把记录删掉、改成说用了另一套校验的标签、写成乱码、把目录换成文件、把记录换成目录、符号链接或硬链接：评分与复算的输出、报告字节、退出码都和没动过时相同（已测，十种改法）。反过来，记录里写什么也不能让没过的复算通过、让没有锚的复算退出 0。
4. **写不出来不算失败。** 路径不是普通目录或普通文件时不写，也不顺着符号链接写（否则把记录换成指向保管端文件的链接，就能借本层的手改掉那个文件）。这时输出里 `environment_record.written = false`，`reason` 写原因，阶段照常结束。写的时候不在原文件上就地改写：先写同目录下的临时文件（`.<阶段>.json.<进程号>.tmp`），再改名到位。所以把记录换成保管端文件的硬链接也改不到那个文件。临时文件创建之后任何一步失败（磁盘写满、改名失败），都把它删掉，不留在目录里：留下的话它会进样例清单（比对报 `unexpected`），同一个进程下一次写入也会因为独占创建而失败（已测）。同名文件若是别人先放在那里的，不是本次创建的，不删；本次写入记 `write_failed_FileExistsError`。临时文件自己也删不掉时，`reason` 末尾加 `_temporary_file_left`。
5. **尽量不留过期的记录，但保证不了。** 记录不带时间，也不带运行标识，所以一份旧记录躺在一批新产物旁边，从目录里看不出来。#63 合入之前的一次复核复现过这样一种情况：记录是在只有镜像的环境里写的，后来在 `research.ranked_replay` 可导入的环境里重跑 `verify`，复算报告重写了，记录没写成，盘上那份仍然写着只有镜像。那时新旧记录至少标签不同；现在标签是常量，旧记录与新记录最多差在调用次数上，可能一字不差，更看不出来。现在的做法：
   - 阶段在动手写自己的产物之前，先把本阶段上一次的记录删掉，产物写完再写新的；新记录写不成时再删一次。所以通常情况下，盘上有一份记录，它就是在同阶段那批产物最后一次写完之后写的。产物写到一半阶段就中断的，留下的是“没有记录”，不是上一次的记录（已测，冻结、评分、复算各一次）。
   - 只删普通文件，不顺着符号链接删。删的是目录项，记录若是别的文件的硬链接，那个文件不受影响（已测）。
   - `verify --no-write` 不写产物，上一次的记录也不动。
   - 例外：删也删不掉。例如 `environment/` 被设成只读目录，新记录写不进去，旧记录也删不了，它留在原处，说的是更早的一次运行（已测，用的就是复核时的复现步骤）。这时输出里 `environment_record.older_record = left_in_place`。这个提示只在标准输出里，目录里没有。

   所以要这样读：**一份记录只和它最后一次成功写入时一样新。** 它和旁边的产物是不是同一次运行写的，目录本身证明不了。

   输出里 `environment_record.older_record` 的四个取值：`replaced_or_absent`（新记录写成了，原来有的话已被换掉）、`not_touched`（没要求写，或路径不是普通目录、普通文件，原处的东西没动）、`removed_or_absent`（新记录没写成，原处没有留下更早的记录）、`left_in_place`（新记录没写成，更早的那份还在）。

它的局限要说清楚：**这是工具自报的记录，没有摘要保护。** 谁能写运行目录谁就能改它，本层也查不出它被改过。它回答的是“工具当时自己说调用了什么、调用了几次”，不是证据。要核实，就在自己的环境里重跑 `verify`：结论不取决于这份记录，重跑时会重写本阶段的记录。INT-2 的 `freeze` 模块变了、对不上钉住的接口时，流程以 `int2_interface_drift` 停下（9.5），停下的阶段不写记录。

## 3. 流程与摘要绑定

1. **封存与承诺**：`blindlib.seal.build_bundle`，原样调用。
2. **发布**：`blindlib.publish.build_public_pack`，发布策略显式给出（`release_policy.json`）。#56 唯一的发布开关是 `include_unqualified`；本层另外固定两项：题号用匿名题号、呈现顺序按匿名题号升序。
   - 泄漏检查在写出任何三组可见文件之前做：待发布的三个文件先放进临时目录，用第 4 节的同一套检查扫描。有发现就拒绝发布（`leak_detected`），运行目录里只留下 `custodian/leak_report.json`，没有 `public/`，没有三组输入，也没有封存包，后面的冻结、评分、复算都无从进行。
   - 评分和复算不信发布当时的结论：它们每次都由保管端材料重建这三个文件再扫一遍（`release_leak_check`、`release_leak_ok`）。所以即使有人绕过发布时的检查手工拼出一棵目录，评分也不会给出 `integrity_ok = true`。
3. **匿名题号**：`anon_id = "q-" + HMAC-SHA256(key, "pm-int3/anon-id/v1\n" + 集合承诺 + "\n" + 原题号)` 的前 20 位十六进制，落在 #56 的题号正则之内。
   - 密钥只在 `custodian/anon_key.json`。没有密钥不能由匿名题号反推原题号，也不能验证猜测。集合承诺进了输入，所以换一份封存母版，同一密钥给出的题号也不同。
   - 映射承诺 `anon_map_commitment_sha256 = HMAC-SHA256(key, canonical(映射对))` 公开，映射本身不公开。
   - 呈现顺序与母版顺序、#56 的发布顺序（由 `order_seed` 决定）都无关。
   - 三组不拿 `pack_sha256`：原题号熵低，带原题号的包摘要可以用来验证猜测。公开侧用集合承诺、顺序承诺和发布策略绑定母版，`pack_sha256` 只写在保管端。
   - 合成样例用公开的演示密钥 `sha256("pm-int3-demo-anon-key:" + set_id)`，只为逐字节复现。非合成题集不允许用演示密钥和演示盐（`demo_key_forbidden`），运行目录也不允许落在 Git 工作树内（`custodian_dir_in_git`）；这比 #56 只限制 `formal` 更严一档，因为保管端目录里多了匿名密钥。
4. **发布回执** `release.json`：绑定发布策略及其摘要、集合承诺与顺序承诺、映射承诺、`arm_pack_sha256`、`run_config_sha256`、每组的缓存命名空间和模型与版本摘要，整体摘要是 `release_sha256`。
5. **三组输入**：把 `public/` 的三个文件逐字节写进三份 `input/`。文件内容不含组标签，所以三份目录的摘要相同（`arm_input_sha256`）。
6. **冻结**（评分之前）：`freeze_receipt.json` 对每组绑定
   匿名题号及其顺序、逐条候选摘要（有序）、用量摘要、没有作答的行自报原因的摘要（`status_reason_sha256`，第 5 节；没给原因的行记的是 `null` 的摘要）、`k`、`seed`、模型与版本摘要、`run_config_sha256`、`arm_pack_sha256`、发布策略及其摘要、`release_sha256`、缓存命名空间、输出目录文件清单、`int2_binding`。
   回执写两份：评测方一份，保管端留存一份。一轮只能冻结一次（`already_frozen`、`freeze_already_deposited`）。
   - **一组的输出没过冻结前的检查时。** 这里说的是只看这一组输出的检查（输出目录里的文件种类与缓存命名空间、输出文档读不读得了、输出格式、预算上限、INT-2 快照建不建得出），以及跨组检查点了名的情形（两组同一份字节、整份重放）。有两种做法：
     - 默认整次停下，三组都不冻结。这是保守的默认值：一轮只能冻结一次，先让操作者看到是哪一组、什么原因。这时**不要去改或删那一组的输出再重跑**：冻结之前改输出不留任何记录，而“冻结之前输出被动过”正是本层查不到的事（第 12 节第 1 条）。
     - `freeze --record-arm-rejections`：过了检查的组照常冻结；没过的组在回执里记一条拒收（`schema = pm-int3/arm-freeze-rejected/v1`）：检测代码 `rejection_code`、它当时那份输出目录的文件清单 `output_files`，以及发布、运行配置、模型与版本的摘要。那份输出原样拷进 `frozen/arms/<组>/` 作证据，不建 INT-2 快照。拒收条目和别的组条目一样进 `arm_freeze_sha256` 与 `freeze_receipt_sha256`，所以它和原因都钉在回执里，冻结之后撤不掉（已测）。回执里只记检测代码，不记报错原文（原文可能带这一组自己写的文本）；原文只打印在 `freeze` 的标准输出里。
     - 分不出是谁的问题时两组都记：两组同一份字节（`cross_arm_shared_artifact`）、两组逐题内容整份相同（`cross_arm_replayed_output`）。分得出时只记一组：别组命名空间的缓存出现在哪一组的目录里，就记哪一组，被拷走缓存的那一组照常冻结（已测）。
     - 证据留不了的情形：输出目录带符号链接、有一层列不出来、或文件名编不成 UTF-8。这时不往冻结目录里拷任何东西（不顺着链接去读别处的文件），回执里记 `evidence_copied = false`，`frozen/arms/<组>/` 是空目录。
     - 仍然整次停下、不记到哪一组头上的：`public/` 不对、`arms/` 的布局不对、三组输入与发布不同（一组看到的材料变了，这一轮的可比性已经没有了）、给错了发布摘要、INT-2 接口变了（`int2_interface_drift`）、已经冻结过。
     - 没有一组被拒收时，带不带这个开关，写出的东西逐字节相同（已测）。
   - `int2_binding` 记的是该组 INT-2 冻结快照的摘要 `frozen_sha256`、题包视图摘要 `pack_sha256`、`run_id`、`model_id`、`version_sha256`、`k`，以及每一条候选的元组索引（`rows[].candidate_ids`，与同一份回执的 `items[].candidate_sha256s` 逐条并列）。快照和题包视图写在 `frozen/int2/`。
7. **评分**（保管端）：留存回执里记着冻结时被拒收的组不判分：整组记 `tampered`，`tamper_code` 就是回执里的检测代码，命中数是 0，固定分母不变，用量合计是 `null`；另两组照常评分，数字与没有这一组时相同（已测）。保管端不照单全收这条拒收：先核对冻结目录里的证据还是不是回执钉住的那些字节（不是则报 `rejection_evidence_changed_after_freeze`），再在证据上把冻结时的检查重做一遍，做不出回执里的那个代码就报 `freeze_rejection_not_reproduced`。两种情况下这一组都仍然不判分。结果写在两份报告每组的 `freeze_rejection` 里。有一组被拒收的运行，`integrity_ok = false`（`arm_rejected_at_freeze` 加拒收的代码），评分和复算的退出码都是 3。
   其余的组：先按留存回执逐项核对冻结目录里的输出，不一致的题或组记 `tampered`；再对冻结目录重做一遍跨组缓存隔离检查（保管端不假定评测方做过），违反的组整组记 `tampered`。然后把每组“名次 r 的候选”投影成一份严格符合 `response.schema.json` 的 pm-blind 作答文件（题号换回原题号），依次调用 `freeze_responses`、`score_run`、`verify_run`。r 从 1 到 `max_candidates`。
   - `frozen/int2/` 下的三份快照和题包视图是待检文件：评分时拿保管端留存回执里的 `frozen_sha256`、保管记录里的 `int2_pack_sha256` 去比，对不上就报 `int2_frozen_mismatch` / `int2_pack_mismatch`，整份报告 `integrity_ok = false`。`frozen/` 下多出来的文件、被按另一种排版重写过的快照也在这一步报（`frozen_unexpected_file`、`int2_unexpected_file`、`int2_file_rewritten`）。
   - 一组冻结后的输出里有编不成 UTF-8 的文本（JSON 里写成转义的孤立代理项）：该组整组记 `tampered`（`arm_output_not_encodable`），另两组照常评分。冻结之前出现则在冻结时拒收，报错里带组和匿名题号。
   - pm-blind 的 `run_id` 形如 `int3/<study_id>/<组>/rank<r>/<freeze_receipt_sha256 前 16 位>`，两份报告里都有完整的 `freeze_receipt_sha256`。所以这份评分只能产生在冻结之后，冻结后的改动也对不上。
8. **复算**（保管端）：`verify` 用保管端持有的材料加冻结产物重建全部发布产物、冻结核对结果、逐名次的 pm-blind 文档和两份报告，再与盘上现存文件逐字节比对；另外对盘上每份逐名次文档直接调用 pm-blind 自带的 `verify_run`。评分与复算走同一个纯函数 `scoring.derive_scores`，它的入参里没有 `public/`、`arms/` 或 `report/`。`report/deidentified_report.json` 是复算的比对对象，必须在；`public/` 与 `arms/` 可以已经不在（`--custody-only`）。

## 4. 隔离检查（验收 1）

| 要求 | 做法 | 检测代码 |
| --- | --- | --- |
| 三组只见相同公开材料 | 三份输入目录与 `public/` 逐字节相同，三份目录摘要相同；输入目录里多一个文件拒收；`arms/` 下除三个组目录、组目录下除 `input/` 与 `output/` 之外的任何东西也拒收 | `arm_input_mismatch`、`arm_inputs_differ`、`arm_input_unexpected_file`、`arm_input_missing_file`；`arms_unexpected_entry`、`arm_dir_unexpected_entry` |
| 无答案、无同源证明 | 发布前对待发布的三个文件调用 `blindlib.leakcheck.leak_report`（隐藏声明名、来源定位、答案文本、证明正文、盐、顺序种子），过了才写出；写出后对三份输入目录各查一次；评分和两种范围的复算由保管端材料重建后再查，全范围复算另查三份真实的输入目录 | `leak_detected`、`leak_in_arm_input` |
| 无可逆映射 | 匿名题号是带密钥的 HMAC；本层追加禁止词：原题号、匿名密钥；每道可见题里不得出现 `answer`、`family`、`subtype`、`item_id` 等保管端键 | 同上（类别 `original_item_id`、`anon_key`、`sealed_key`） |
| 无跨组缓存 | 每组一个缓存命名空间 `cache_namespace(run_config_sha256, 组)`；检查见下，评测方冻结时做一次，保管端评分和复算时对冻结目录再做一次 | `cross_arm_cache_namespace`、`cross_arm_shared_artifact`、`cross_arm_replayed_output`、`arm_output_unexpected_file`、`cache_unreadable`、`symlink_rejected` |
| 三组产出里不带泄漏 | 评分前扫描冻结目录里每组的产出与缓存：#56 的禁止词（去掉答案文本）加原题号、匿名密钥；每个文件按原始字节扫一遍，再按 JSON 解码后的字符串扫一遍 | `leak_in_arm_output` |
| 保管端独立复算 | `verify --custody-only` 的输入只有 `custodian/` 与 `frozen/`；`report/` 是比对对象 | 第 10 节 |

跨组缓存的具体检查（`arm_io.check_arms_layout`、`check_arm_output_tree`、`shared_artifacts`、`check_no_replay`）：

1. `arms/` 下只能有三个组目录，每个组目录下只能有 `input/` 与 `output/`。放在组目录里但不在这两处的文件，别的检查都不会去看，所以直接拒收。
2. 输出目录里只允许 `arm_output.json` 和 `cache/` 下的文件；符号链接一律拒收。
3. `cache/` 下每个文件必须是带 `cache_namespace` 的 JSON 对象，取值必须是本组的命名空间；输出文档自报的命名空间也必须是本组的。
4. 任何文件的字节摘要不得同时出现在两组的输出目录里。同一组内两个相同的文件不算。
5. 两组的逐题有序候选与用量数字不得整份相同（不比 `model_id`，改标签重放时它一定会被改掉）。

第 2 到 4 条，保管端在评分和复算时对 `frozen/arms/<组>/` 重做，违反的组整组记 `tampered`，复算里单列一项 `frozen_outputs_isolated_ok`。评测方跳过检查、交存一份自洽的回执，不能让这些检查失效。别组命名空间的缓存出现在哪一组的目录里，就算在哪一组头上；被拷走缓存的那一组不受牵连。第 1 条只有评测方冻结时和全范围复算时能做（它看的是 `arms/`）。

另有一项只计数、不拒收的信号 `cross_arm_overlap`（脱敏报告里）：每一对组在同一题上有序候选相同的题数，分“候选内容相同（不比说明文字和用量）”和“连说明文字、用量数字都相同”两档，外加“两组都给了候选的题全部相同”的标记。容易的题上，各自独立作答的两组也会写出相同的候选，所以它不能当拒收依据，只交给复核人看。

输出侧不查答案文本：答对的候选本来就会写出答案里的结论。输出侧查的是一组自己推不出来的东西。

一组的冻结产出里扫到泄漏时，本层不改它的命中数，也不把它记成 `tampered`（产出和冻结时一样，没有被改）：整份报告 `integrity_ok = false`，该组条目里 `output_leak.flagged = true` 并按类别计数，逐条发现（文件、禁止词）只在保管端报告里。这一组的成绩作废与否，要由维护者定。

## 5. 三组输出格式 `pm-int3/arm-output/v1`

键是封闭的，多一个或少一个都拒收（`arm_output_schema`、`candidate_schema`、`usage_schema`）。唯一的可选键是没有作答的行上的 `status_reason`（见下）。

```json
{
  "schema": "pm-int3/arm-output/v1",
  "arm": "B",
  "system_id": "…", "model_id": "…",
  "status": "synthetic_offline_only",
  "release_sha256": "…", "run_config_sha256": "…", "arm_input_sha256": "…",
  "cache_namespace": "int3-cache-…",
  "k": 3, "seed": 400725,
  "items": [
    {
      "anon_id": "q-…",
      "status": "answered",
      "candidates": [
        {"verdict": "derivable", "bridge": {"premises": ["P", "Q"], "conclusion": "R"}, "reason_code": null, "explanation": ""}
      ],
      "usage": {
        "model_id": "…", "tokens_used": 50, "tokens_estimated": null, "duration_ms": 28, "attempts": 1,
        "overhead": {"scheduler_tokens": 6, "retry_tokens": 0, "review_tokens": 0, "scheduler_ms": 4, "retry_ms": 0, "review_ms": 0}
      }
    },
    {
      "anon_id": "q-…",
      "status": "error",
      "status_reason": "（可选）这一组自己写的原因，例如原始的报错信息",
      "candidates": [],
      "usage": null
    }
  ]
}
```

- `items` 必须恰好覆盖已发布的匿名题号，顺序与可见包相同。一题一行；没产出也要出行，状态写 `timeout`、`error` 或 `refused`。
- `candidates` 有序，最多 `max_candidates` 条；每条的四个键与 #56 作答同名，并借 `response.schema.json` 校验。非 `answered` 的行不得带候选。
- `status_reason`（可选，2026-12-25 加）：没有作答的行（`timeout`、`error`、`refused`）可以带一条自己写的原因，例如原始的报错信息。加它是为了对上 #63 作者的答复“报错行要留着原来的报错原因”（9.7 第 3 条）；INT-2 快照的键集合是封闭的，没有放原因的位置，所以它留在本层的输出里。
  - 只许出现在没有作答的行上。作答了的行带了就拒收（`status_reason_inconsistent`）；一条候选都没有的空答，状态也是 `answered`，同样不许带。
  - 必须是非空白的字符串，UTF-8 编码后不超过 1024 字节（按字节算，不按字符数；违反时是 `arm_output_schema`）。编不成 UTF-8 的文本与候选里的同类文本一样，报 `arm_output_not_encodable`。
  - 不写这个键和写成 `null` 等价，都表示没给原因，哪一行都可以这样写。加这个键之前写出的输出因此照样合规；格式名没有变，仍是 `pm-int3/arm-output/v1`。
  - 它是这一组自报的自由文本。本层不解释它，不核实它，也不拿它做任何判断：判分、分母、计费、上限校验、跨组整份重放的比较都不看它（已测：把三组的原因全部去掉或全部改写，各组的命中、类别计数、计费、脱敏报告的逐题部分、三份 INT-2 快照都不变）。
  - 冻结回执逐题钉住它（`items[].status_reason_sha256`）。冻结之后改掉、去掉，或给原先没有原因的行加上一条，那一题记 `tampered`（`status_reason_changed_after_freeze`），别的题不受影响（已测）。
  - 和输出里别的文本一样过输出侧的泄漏扫描（第 4 节；已测，包括写成 `\uXXXX` 转义的）。
  - 原文只进保管端报告的逐题行，不进脱敏报告，也不进 INT-2 快照（第 8 节、9.4）。
  - 1024 字节的上限是本层定的：放得下一条报错信息，放不下整段日志。超了要这一组自己截断，本层不替它截（截了，冻结的就不是它交的那份字节）。
  - 仓内样例里，规则模拟臂给超时、报错、拒答的三行各写了一条，文字明说是脚本排好的事件、没有调用模型（第 11 节）。
- `usage` 可以整体为 `null`；数字字段可以是 `null`，表示没有实测值。`null` 永远不会被当成 0。用量是各组自报的，本层核对不了它的真假（见第 12 节）。
- `k`、`seed` 必须是整数：`3.0` 会被拒收（`k_mismatch`、`seed_mismatch`）。
- `status`（文档级）必须等于发布回执里的状态；合成发布下固定是 `synthetic_offline_only`。
- 可见包里的题面原样取自 #56，其中“作答格式见 response.schema.json”一句指的是单条候选的写法；一组交的整份文档以本节为准。

## 6. 计费口径 `pm-int3/billing/v1`

```
billed_tokens = tokens_used + scheduler_tokens + retry_tokens + review_tokens
billed_ms     = duration_ms + scheduler_ms     + retry_ms     + review_ms
```

- 调度、重试、复核与模型用量一并计费。任何一项是 `null`，该行的合计就是 `null`，状态 `not_measured`，并列出缺的是哪几项。
- 组合计：只要有一行未实测，`billed_tokens_total`（或 `billed_ms_total`）就是 `null`，状态 `not_measured`；另列有数的那些行的小计、各类开销的小计、未实测行数。一项数都没有的小计是 `null`，不写 0。估算值单列在 `tokens_estimated_separate`，不与别的数相加。小计落在“已实测”还是“模拟”一边，看下面“用量的来历”一条。
- 尝试次数同一规则：有一行不知道（整个 `usage` 缺失），`attempts_total` 就是 `null`，`attempts_measurement_status = not_measured`，另列 `attempts_measured_subtotal` 和 `rows_attempts_not_measured`；`retried_rows_measured` 只数已知尝试次数的行。
- 超时、报错、拒答的行照常计费。被重试的尝试计在 `retry_*` 里；重试只增加用量，一题仍只有一行、一个结果，不会多出一次命中。`attempts == 1` 却报了重试用量会被拒收（`usage_inconsistent`）。
- 上限校验调用 `three_arm_replay.validate_budgets`，四个上限字段与 #47 的 `CONFIG` 同名。喂给它的是每行的已知下界：下界超限即确定超限（`budget_exceeded`，带原函数的报错文本）；下界未超但存在未实测行时，`cap_check` 是 `not_measured`，不是 `within_caps`。正好等于上限允许。
- 一行里任何一项未实测（token 或耗时，模型用量或开销），整行按未实测处理：进入 pm-blind 的 `usage.tokens_used` 填 `null`，pm-blind 据此把该题判为 `unmeasurable/missing_usage` 并保留内容判定，本层照搬，不计入命中。整行都实测时，填的是 `billed_tokens`（含开销）。
  - 这样定的原因：pm-blind 只凭 `tokens_used` 判断有没有实测用量，而单题上限同时管 token 和耗时。只缺耗时的行证明不了在耗时上限之内；如果它照样算命中，不报耗时就能绕开耗时上限。
  - 已实测的那部分数字不丢：逐行的 `billed_tokens` / `billed_ms` 和组的已实测小计照常给出。
- **用量的来历分两种，状态不同**（合计里的 `usage_basis`）：
  - `simulated_not_measured`：输出文档或运行配置标着 `synthetic_offline_only`。这样的运行里没有任何真实用量，三组输出里的数字是模拟臂按规则算出来的。数字齐全的行和合计，状态是 `simulated`，不是 `measured`；名字里带 `measured` 的小计与行数（`billed_tokens_measured_subtotal`、`rows_tokens_measured`、`overhead_measured_subtotal` 等）一律是 `null` 或 0，模拟的数另列在同名的 `*_simulated_*` 键里；上限校验过了记 `cap_check = within_caps_simulated`。缺数的行和合计仍是 `not_measured`，`simulated` 不会把缺的盖过去。仓内样例就是这种。
  - `reported_by_arm`：其余运行。齐全的行记 `measured`，`*_simulated_*` 一边是 `null` 或 0。这里的 `measured` 指“这一组自报为实测”，本层核对不了真假（第 12 节第 11 条）。
  - 两种状态在判分上一样对待：数字齐全的行照常交给 pm-blind，缺数的行按 `unmeasurable/missing_usage` 处理。
  - 没有改到的地方：三组输出格式和 pm-blind 的作答格式里，数字只有 `tokens_used`、`duration_ms` 这些字段可填，模拟的数也填在那里。区分靠的是输出文档的 `status = synthetic_offline_only` 和本层报告里的状态，不是字段名。
- 超限的输出在冻结阶段被拒收：默认整次停下；带 `--record-arm-rejections` 时只拒收超限的那一组，记进回执（第 3 节第 6 步）。拒收的是整组，没有“只去掉超限的那一行”的路径。真实运行里超限的行该拒收、截断还是记超时，要由 #40 定；这里先按 #47 的做法拒收。

## 7. 字段映射

### 7.1 逐行

最后一列是 INT-2 冻结快照里的位置（格式取自 #63，合并提交 `8e16c9b`，见第 9 节）。写“无位置”的数据留在本层自己的文档里，靠摘要绑定（9.4）。

| #47 三组行（`outputs.json` / 报告行） | 本层三组输出 / 输入 | #56 pm-blind | INT-2 冻结快照 |
| --- | --- | --- | --- |
| `case_id` | `anon_id`（匿名题号） | `item_id`（原题号，只在保管端的投影里） | `rows[].item_id`（值是匿名题号） |
| `arm` | `arm`，另有 `system_id`、`model_id` | 无组字段：每组每名次一份作答文件，`system_id` = 该组的 `system_id`，`run_id` 带组、名次和冻结摘要 | 无组字段：每组一份快照，`run_id = int3/<发布状态>/<study_id>/<组>` |
| `answer = solve` | `status = answered`，候选 `verdict = derivable` + `bridge` | `status`、`verdict`、`bridge.premises[]`、`bridge.conclusion` | `rows[].status = answered`；`candidates[].premises`、`candidates[].conclusion` |
| `answer = reject` | 候选 `verdict = not_derivable` + `reason_code` | `verdict`、`reason_code` | 无位置：该名次用保留标记占位（9.3），判定与原因代码靠 `candidate_id` 回到本层输出取 |
| `answer = abstain` | `status = refused` | `status = refused` | `rows[].status = refused`，候选为空 |
| `answer = timeout` | `status = timeout` | 同名 | `rows[].status = timeout`，候选为空 |
| `answer = error` | `status = error` | 同名 | 词表里没有 `error`：写 `unmeasurable`，候选为空；原状态留在本层输出里（9.4） |
| 无 | 没有作答的行的 `status_reason`（可选，自报的原因；报错行的原始报错信息放这里） | 无位置（不进投影出的作答文件） | 无位置（9.4） |
| `answer = unmeasurable` | 无对应输入值；不可测由评分得出 | `verdict = unmeasurable` + `unmeasurable_reason` | 无（缺用量、未定题是评分时的结论，不进快照） |
| 无（一题一个答案） | `candidates[]` 的次序即名次 | 无名次字段：名次 r 投影成第 r 份作答文件 | `candidates[]` 的数组下标（从 1 起），没有名次字段 |
| 无 | 已作答但一条候选都没有 | 名次 1 投影为 `verdict = null` 的空答 | `rows[].status = empty` |
| 无 | 文档级 `k`、`seed` | 无 | `k`；`rows[].seed`（每题一个试次，取运行配置的 `seed`） |
| `tokens`（含开销的总数） | `usage.tokens_used` + 三项 token 开销 = `billed_tokens` | `usage.tokens_used` = `billed_tokens`；整行只要有一项未实测就填 `null` | 无位置（#63 明说不替 #40 填用量） |
| `duration_ms`（含开销的总数） | `usage.duration_ms` + 三项耗时开销 = `billed_ms` | `usage.duration_ms` = `billed_ms` | 无位置 |
| `scheduler_retry_tokens`（总数内的子集） | `overhead.scheduler_tokens + overhead.retry_tokens` | 无位置 | 无位置 |
| `review_ms`（总数内的子集） | `overhead.review_ms` | 无位置 | 无位置 |
| 无 | `overhead.review_tokens`、`scheduler_ms`、`retry_ms`、`attempts` | 无位置 | 无位置 |
| 无 | `usage.tokens_estimated` | `usage.tokens_estimated` | 无位置 |
| 无 | 候选的 `explanation` | `explanation` | 无位置 |
| `CONFIG.model_version`（全局一个） | `run_config.arms.<组>.{system_id, model_id}` | `usage.model_id` | `model_id`、`version_sha256` |
| `citation`（仅 C 组） | 无对应字段，见第 12 节 | 无 | 无位置（`path_node_ids` 引用的是图节点，不是参考材料；本层一律为空列表） |

### 7.2 配置与数据集绑定

| #47 | 本层 | #56 |
| --- | --- | --- |
| `per_case_token_cap`、`per_case_time_cap_ms`、`total_arm_token_cap`、`total_arm_time_cap_ms`、`parallelism`、`seed` | `run_config.json` 同名字段，另加 `k`、`max_candidates`、`arms`、`paid_model_calls`（必须为 `false`） | 无预算字段 |
| `dataset_sha256`（四个文件的清单摘要） | `release_sha256`（发布回执）与 `arm_pack_sha256` | `pack_sha256`（只在保管端）、`set_commitment_sha256` |
| `questions.json` 的 `prompt` | `arm_pack.items[].task`（`question`、`goal`、`context`） | 可见题的 `task`，原样 |
| `labels.json`（与题目同目录） | 不存在：真值只在 `custodian/sealed_bundle.json` | 封存包 |
| `cache_id`（字面标签） | `cache_namespace`，由运行配置摘要与组标签派生并核对 | 无 |
| `manifest.json` + `--expected-manifest-sha256` | `release.json` + `--expected-release-sha256`；`freeze_receipt.json` + `--expected-freeze-sha256` | `frozen.json` |

INT-2 一侧对应的是 `pack_sha256`（题包视图的摘要，视图里带 `release_sha256`、`arm_pack_sha256`、`run_config_sha256`）和 `frozen_sha256`（快照摘要，记在冻结回执里，由 `--expected-freeze-sha256` 一并盖住）。

### 7.3 语义差异与处理

| 差异 | #47 | #56 | 本层怎么处理 |
| --- | --- | --- | --- |
| 超时、报错是否留在分母 | 留，记 0 分 | 记 `unmeasurable`，不进 `correct_rate_measurable` 的分母 | 主报用固定分母（已发布题数），超时、报错各自单列，都不算命中，都留在固定分母里：全部超时的一组 `rate_fixed = 0.0`。另并列给出两种分母下的比率：`*_blind_measurable`（#56 口径）与 `*_three_arm_observed`（#47 口径，只排除不可测） |
| #47 的比率、差值、置信区间 | `summarize` 的 `success_rate`、`wilson95`，`paired` 的 `difference`，分母是“观察到的行” | 无 | 进脱敏报告时标明 `denominator_rule` 和状态；`synthetic_offline_only` 下只留计数，这三项不出现（`rates_and_intervals = omitted_for_synthetic_offline_only`） |
| 缺用量 | 整包拒收 | `unmeasurable/missing_usage`，保留内容判定；只看 `tokens_used` | 不拒收：行与组合计记 `not_measured`（`null`）；评分按 #56，内容本来对的题单列计数 `content_correct_at_rank1_but_unmeasured`，不计入命中。比 #56 多一条：只缺耗时或某项开销的行也算缺用量（第 6 节） |
| 判定词表 | `valid_solution`、`false_accept`、`wrong_rejection`、`refusal`、`timeout`、`error`、`unmeasurable` | `correct`、`missing_premise`、`false_accept`、`wrong`、`refused`、`tampered`、`unmeasurable` | 本层类别 `hit`、`zero_hit`、`refused`、`timeout`、`error`、`unmeasurable`、`tampered`，互斥。给 #47 的 `summarize` / `paired` 用时：`hit → valid_solution`；`zero_hit` 按名次 1 的 pm-blind 判定分成 `false_accept`、`wrong_rejection` 或扩展值 `invalid_solution`（#47 没有“给了解但不对”）；`tampered` 是扩展值，留在分母 |
| 模拟出来的用量 | 无此概念（回放的是预先写好的数） | 无此概念：只有 `tokens_used` 一个位置 | 合成模拟运行里数字齐全的行记 `simulated`，不记 `measured`；模拟的数与“已实测”的小计分列（第 6 节） |
| 一组没过冻结前的检查 | 整包拒收 | 无此概念 | 默认整次停下；`--record-arm-rejections` 时只拒收这一组并记进回执，另两组照常（第 3 节第 6 步） |
| 拒答 | 留在分母 | 留在可测分母 | 单列，留在三种分母里 |
| 未定题（`unqualified`） | 无此概念 | `unmeasurable/item_unqualified` | 照搬；是否发布由发布策略决定 |
| 可见包被换 | 靠清单摘要 | 每行 `tampered/pack_mismatch` | 照搬 #56 的逐行判定 |
| 冻结后改动 | 靠整份重建比对 | 逐题 `tampered` | 候选次序、候选内容、状态、自报原因、用量改动逐题记 `tampered`；组级字段改动或换组，整组记 `tampered` |
| 核验未决 | 无 | 无 | #63 的 `verification_pending` 是它对有限蕴含图做核验时的状态。本层的判定是 #56 的记号级文本比对，没有未决状态：`verification_unresolved.count = null`，`status = not_applicable_in_standin`；快照里也不会出现 `verification_pending` |

## 8. 脱敏三组报告

`report/deidentified_report.json` 含匿名题号、各组的汇总数，以及各组自己交上来的逐题状态与用量。**逐题的对错、原因和首个正确名次不在里面**，只在保管端报告里：

- `bindings`：`release_sha256`、发布策略及其摘要、集合承诺与顺序承诺、映射承诺、`arm_pack_sha256`、`arm_input_sha256`、`run_config_sha256`、`freeze_receipt_sha256`、`frozen_at`。
- 每组：`top1`（主报）与 `topk`（固定 k，辅报），各含命中数、固定分母、七类结果计数、不可测原因计数、三种分母下的比率；`topk` 另有两个对冲计数（见第 9 节）；`answer_selected_diagnostic`（看过答案后在全部已冻结候选里挑对的那条，标明仅诊断、不计成绩）；名次 1 的 pm-blind 判定计数（误收数在这里，只给汇总）；`output_leak`（该组冻结产出的泄漏标记与类别计数）；计费合计与各项小计；`arm_freeze_sha256`；`int2_binding`（该组 INT-2 快照的 `frozen_sha256`、`pack_sha256`、`run_id`、`model_id`、`version_sha256`、`k`、钉住的接口提交，以及 `judging = pm_blind_score_run_not_int2`；不含逐条索引；冻结时被拒收的组是 `null`）；`freeze_rejection`（冻结时有没有被拒收，没有就是 `null`，第 3 节第 6、7 步）；#47 的 `summarize` 输出（模拟回放下只留计数）。
- `three_arm_paired_top1`：#47 的 `paired` 输出（成对计数；模拟回放下不给差值）。
- `release_leak_check`：由保管端材料重建的三组输入有没有泄漏，按类别计数。
- `cross_arm_overlap`：每一对组有序候选相同的题数（第 4 节），只供复核，不影响 `integrity_ok`。
- `integrity_issues`：只有 `检测代码`、`检测代码: 组`、`检测代码: 组/匿名题号` 或 `检测代码: 组/rank<r>` 四种写法。完整文本可能带一组自己起的文件名或它写在输出里的字符串，只留在保管端报告和命令的标准输出里。
- `per_item_scope`：逐题部分给什么、不给什么的说明（就是下面这一条），以及一句“汇总数仍是关于答案的部分信息”（`aggregates = partial_information_about_answers`）。
- 逐题（`items`）：每组只有七项，`status`、`billed_tokens`、`billed_ms`、`tokens_estimated`、`attempts`、`usage_measurement_status`、`not_measured_fields`。它们全部取自该组自己的冻结输出，按第 6 节的计费口径算出，算的时候不看封存的答案：只拿冻结输出和公开的运行配置就能把这一部分逐字重算出来；只让对错变、各组自报的东西不变，这一部分一个字都不变（都已测）。
- 没有作答的行自报的原因 `status_reason` **不在这七项里**，脱敏报告里没有它。它是一组自己写的自由文本，公开侧不回显任何由三组控制的文本（与 `integrity_issues` 只给代码是同一条规矩）：一组可以往里面写任何东西，包括它猜到的答案或别组的内容，原样登在公开报告上就成了一条通道。原文只在保管端报告里；公开侧能看到的只是那一行的状态（`timeout`、`error`、`refused`）。冻结后原因被改时，公开侧只出现 `status_reason_changed_after_freeze: 组/匿名题号`。
- `rate_fixed = 命中数 / 固定分母`。超时、报错、拒答、`tampered` 都是观察到的结果，按非命中留在分母里，全错或全部超时都记 0.0。只有一题结果都没观察到（全部不可测）时记 `null`（`not_measured`）。分母不随删题、超时、拒答而变。

**为什么逐题不给对错和名次。** 每一组都知道自己每一题每个名次写的是什么，评测方的 `frozen/arms/` 里更是三组的都有。报告只要逐题说出“第 r 名是对的”（`first_correct_rank`、`int2_first_correct`，或者 `top1 = hit`），拿它去对那一组的候选，得到的就是这道题的答案：桥的结论与前提，或者“不可推出”加原因代码。有了答案也就知道这题是正例还是负例、负例属于哪个子类。逐题说“都不对”同样是在排除答案。外部复核在一次默认 `run` 上这样拼，10 题里拼出了 9 题（剩下一题是未定题）。先前版本的脱敏报告逐题给了这些字段，本文当时写“报告里没有答案、题型、子类”，那句话只对字段名成立，对内容不成立。现在这些字段只在保管端报告里；同一个拼法用在保管端报告上仍然拼得出 9 题，用在脱敏报告上一题都拼不出（已测）。脱敏报告也不给 `candidate_id`（候选内容的摘要，内容只有几种取值时可以反查）和逐题的对冲标记（误收只会发生在负例上）。

**脱敏报告仍然带着的、关于答案的信息**（去不掉，读的人和决定把它交给谁的人要知道）：

- 汇总数本身就是关于答案的部分信息。一组拿到“Top-1 命中 3 / 10”，就知道自己的第 1 名候选里恰好有 3 条是对的，只是不知道是哪 3 条。
- 极端情形下汇总数能定位到题。全部命中时，每一题的第 1 名候选就是答案；零命中时，每一条交上去的候选都被排除；某个计数只有一题对得上时，那一题也就定了。题数越少、各组交的候选越规整，这种情形越容易出现。
- **仓内样例里就有一例，没有修掉**：B 组“任一已冻结名次有正确候选”是 8 题，Top-3 命中是 7 题，差的那一题正确候选排在第 3 名之后；而 B 组只有一题交了第 4 名候选。B 组只凭脱敏报告里自己的这两个数和自己的输出，就能确定那一题的答案是它的第 4 名候选（有用例守着这句话：`test_known_limit_aggregate_counts_still_pin_one_answer_in_the_sample`）。所以在这份样例上，逐题拼法拼不出答案，汇总数却还能推出 10 题里的 1 题。把这个诊断计数拿掉并不能堵住这一类：Top-1 与 Top-k 的差、类别计数同样会在别的输出形状下定位到题。
- 手里有三组输出的一方（评测方）可以把三组的汇总数、成对计数和三组的候选放在一起推：两组在同一题上写了同样的第 1 名，那一题对两组的对错必然相同。这样能缩小范围，本层没有估计能缩小到什么程度。
- 所以这份报告不是“对着它无论怎么算都得不到答案信息”的材料。封存题集如果还要再用，把哪些汇总数交给被测的三组、什么时候交，要由保管人定；本层没有按接收方分档出报告的功能，只保证逐题的对错与名次不出保管端。
- 未定题：发布策略含未定题时，汇总数里有 `item_unqualified` 的计数，逐题不再标出是哪一题（第 12 节第 8 条）。

报告里没有答案字段、题型、子类和原题号，也没有逐题的对错与名次；这些只在 `custodian/custodian_report.json` 里（原题号与匿名题号的对应、逐名次逐题的 pm-blind 判定、每组逐题的对错类别与原因与首个正确名次（`arms.<组>.items`；同一行里另有 `status_reason`，是该组自报的原因原文，没给就是 `null`，它与旁边的 `reason` 不是一回事：`reason` 是判分一侧给出的，例如不可测原因或篡改代码）、每组留存与重算的 `frozen_sha256`、#47 行形状的逐行数据、输出侧泄漏发现）。保管端报告逐题行里的 `int2_first_correct` 是首个正确候选在 INT-2 快照里的位置，写作 `{frozen_sha256, item_id, seed, slot, candidate_rank}`，即绑定元组的前四项加名次；没有正确候选或该题记 `tampered` 时为 `null`。这里的 `item_id` 是匿名题号。

保管端报告里每条逐名次判定带两个字段：`int2_candidate`（完整的 INT-2 元组，或 `null`）和 `int2_candidate_state`。判定是对冻结目录里现存的输出做的，元组指的是留存回执里冻结时的那条候选；只有两者是同一条时才挂元组：

| `int2_candidate_state` | 含义 | `int2_candidate` |
| --- | --- | --- |
| `anchored` | 所判候选按 `candidate_id` 的算法重算出的标识，等于留存回执里该名次的标识 | 元组 |
| `no_candidate_at_this_rank` | 冻结时该名次没有候选（拒答、超时、报错、空答，或候选不足这么多条） | `null` |
| `item_changed_after_freeze` | 该题在评分时被判为冻结后改动过（换序、换候选、改状态、改自报原因、改用量）。判定照记，但它判的不是冻结时的那条候选，或者判定本身受改动影响（改用量会改变“缺用量”的结论） | `null` |
| `not_the_frozen_candidate` | 上面一项没有拦下、但重算的标识对不上（正常流程到不了，是第二道检查） | `null` |
| `item_not_in_release` | 发布策略没有发布的题（不含未定题时的那道未定题）。pm-blind 的评分报告对封存包里每道题都出行，这一行没有对应的冻结试次 | `null` |

样例里三组分别有 8、25、24 条判定是 `anchored`，其余 32、15、16 条是 `no_candidate_at_this_rank`（每组 10 题 × 4 个名次 = 40 条）。复核指出的问题是：改这一处之前，冻结后把一题的第 3 名（正确）换到第 1 名，保管端报告会把“正确”挂到留存元组的第 1 名上，而那个元组在留存快照里指的是一条误收的候选。现在这种题的四条判定都不挂元组（已测）。

合成样例的结果如下。**这是规则模拟臂的冻结输出回放，不是测量，三组之间的数字不能比较。**

| 组 | Top-1 命中 / 固定分母 | Top-3 命中 / 固定分母 | 其中排在误收之后 / 前 3 名判定不一致 | 任一已冻结名次有正确候选（诊断） | Top-1 其余类别 | 计费 token 合计（全是模拟的数，没有实测） | 计费耗时合计（同左） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | 3 / 10 | 3 / 10 | 0 / 0 | 3 | 零命中 4，超时 1，报错 1，不可测 1（未定题） | `not_measured`（有数的 9 行，模拟用量小计 364） | `not_measured`（模拟用量小计 287 ms） |
| B | 3 / 10 | 7 / 10 | 2 / 3 | 8 | 零命中 5，拒答 1，不可测 1（未定题） | 564，状态 `simulated`（其中调度 60、重试 20） | 360 ms，状态 `simulated` |
| C | 6 / 10 | 7 / 10 | 0 / 4 | 7 | 零命中 2，不可测 2（未定题 1，缺用量 1） | `not_measured`（模拟用量小计 594，估算值 46 单列） | 463 ms，状态 `simulated`（其中复核 120） |

用量两列里没有一个数是测出来的：它们是模拟臂由题面长度算出的假数。三组的 `usage_basis` 都是 `simulated_not_measured`，名字里带 `measured` 的小计全是 `null`；B 组的 `cap_check` 是 `within_caps_simulated`，A、C 两组是 `not_measured`。

三组 `tampered` 都是 0，`freeze_rejection` 都是 `null`，`output_leak.flagged` 都是 `false`，`release_leak_check.ok` 是 `true`。C 组缺用量的那一题内容其实是对的，按 #56 的规则不计入命中，单列在 `content_correct_at_rank1_but_unmeasured = 1`。A 组有一行整个 `usage` 缺失，所以 `attempts_total` 是 `null`，已知小计 9。

B 组的 7 个 Top-3 命中里，有 2 个是负例：前两名都写了“可推出”（误收），第 3 名才写“不可推出”。暂定的 Top-k 规则把它们算作命中，见第 9 节。

## 9. 与 INT-2（#60）的对接

#60 由另一位贡献者认领，实现在 PR #63：包 `research/ranked_replay/`。**PR #63 已合入 dev**，合并提交 `8e16c9b26cf35914ff2b3155e83e4154dfff3cca`。合入的这个包与本层此前钉住的 PR 头 `353b662f27813138d7ca23ffbe23e670967dfe74` 逐字节相同（`git diff 353b662 8e16c9b -- research/ranked_replay` 为空），之后在 dev 上也没有再动过。本层的对接现在钉在合并提交上，冻结回执和报告的 `int2_binding.interface_pin` 里写着它（`state_when_pinned = merged`）。#63 的作者在 PR #63 的评论里（2026-12-24）答复了本层提的一部分接口问题，答复和本层的对应做法记在 9.7。

### 9.1 取了什么，没取什么

| | #63 的内容 | 本层的做法 |
| --- | --- | --- |
| 取 | 冻结格式 `pm725.ranked-replay/frozen/v1` | 每组一份快照 `frozen/int2/<组>.json`，由它的 `freeze_ranked` 组装、它的 `validate` 校验（9.5）；键集合、状态词表、题目清单规则因此就是它的。名次就是 `candidates` 的数组下标（从 1 起），快照里没有自报的名次或分数 |
| 取 | 绑定元组 `(frozen_sha256, item_id, seed, "candidates" 或 "simple", candidate_id)`，`frozen_sha256 = digest_obj(快照)` | 冻结回执逐条列出元组索引；保管端报告里每条 pm-blind 判定都挂着完整元组，逐题行另给“前四项加名次”的写法；脱敏报告逐题两种都不给（第 8 节） |
| 取 | 信任锚规则：评分端要外部给的预期摘要，不能从待检文件重建信任锚 | `frozen_sha256` 记在保管端留存的冻结回执里；快照不带自摘要字段；评分和复算拿保管端的记录去比 `frozen/int2/` 下的文件（9.5）。与 #63 有意不同的一点：它的命令行把 `--expected-sha256` 设成必填；本层的 `--expected-freeze-sha256` 保持可选，不给时 `verify` 以退出码 4 结束并写明 `anchored = false`，不会报成通过。这是定下来的口径，理由见第 1 节 |
| 不取 | 判分 `score.py` | 它只接受 schema 为 `pm725.ranked-replay/synthetic-e1/v1` 的合成 E1 蕴含图题包，在可见节点上做闭包和轨迹审计。#36 桥接题不是这种图。逐名次的判定仍由 `blindlib.score.score_run` 做；本层没有导入也没有重写 `score.py`，有测试守着。#63 的作者在答复里也说了：带保留标记的快照不能交给 E1 的 `score.py`（9.7 第 1 条） |
| 不取 | 简单基线 `simple` | 它的基线规则是“取没有消费者的可导事实作前提、唯一缺口作结论”，只对可见蕴含图有定义。桥接题逐行 `simple = null`，所以本层没有可比的简单基线 |
| 不取 | U/S 实验（充分性、支持性、反查重述）与 `verification_pending` | 同样依赖有限蕴含图。本层的判定是 #56 的记号级文本比对，没有内核核验，也没有未决状态 |
| 不取 | Top-1 / Top-k 的汇总口径 | #63 的汇总写在 `score.py` 里，随判分一起只对合成 E1 有定义。桥接题的汇总仍是本层暂定的（9.6） |

### 9.2 题包视图

#63 的规则：`pack_sha256 = digest_obj(pack)`；题目清单是 `pack["items"]` 逐项的 `(item_id, seed)`，`seed` 必须是整数；快照的行必须与清单逐项相同，不能缺、不能多、不能换序。

#56 的可见包没有种子，而且带原题号，在本层只留在保管端。本层的三组可见包用的键是 `anon_id`，也没有种子。这两份文档都没有改。本层另出一份题包视图 `pm-int3/int2-pack-view/v1`：

```json
{
  "schema": "pm-int3/int2-pack-view/v1",
  "status": "synthetic_offline_only",
  "release_sha256": "…", "arm_pack_sha256": "…", "run_config_sha256": "…",
  "seed_rule": "run_config_seed_one_trial_per_item",
  "items": [{"item_id": "q-…", "seed": 400725}]
}
```

- `items` 按三组可见包的呈现顺序列出匿名题号。每题一个试次，`seed` 统一取运行配置的 `seed`。
- 题面不在视图里重复，靠 `arm_pack_sha256` 和 `release_sha256` 绑定。视图不带自摘要字段。
- 视图只由公开材料算出。评测方冻结时由 `public/` 算，写到 `frozen/int2/pack.json`；保管端在发布时由封存材料另算一份，把摘要记进 `custodian/custody_record.json` 的 `int2_pack_sha256`。两边各算各的，评分时比对。三组拿到的输入没有变，`public/` 仍是三个文件。

### 9.3 快照各字段的取值

| #63 字段 | 取值 |
| --- | --- |
| `schema` | `pm725.ranked-replay/frozen/v1` |
| `pack_sha256` | `digest_obj(题包视图)`，三组相同 |
| `run_id` | `int3/<发布状态>/<study_id>/<组>`，每组一个。合成发布下是 `int3/synthetic_offline_only/…` |
| `model_id` | `run_config.arms.<组>.model_id` |
| `version_sha256` | 本层的模型与版本摘要：`{组, system_id, model_id}` 的规范摘要 |
| `k` | `run_config.k` |
| `rows[].item_id`、`rows[].seed` | 匿名题号、运行配置的 `seed`，顺序与题包视图相同 |
| `rows[].status` | 见下表 |
| `candidates[].candidate_id` | `digest_obj({"schema": "pm-int3/int2-candidate-id/v1", "ordinal": 名次序号, "candidate": 本层候选})`。序号进摘要只为同一题里两条相同的候选不重名；名次不从标识里读 |
| `candidates[].premises`、`conclusion` | 见下表 |
| `candidates[].path_node_ids` | 空列表。桥接题没有可引用的图节点；#63 的说明是“路径证据缺失用空列表” |
| `candidates[].v4_trivial_bridge`、`cross_slot_unaligned` | `false`。本层不做这两项审计；这两个字段只能是布尔值，这里的 `false` 是“没有否决”，不是“审过了” |
| `rows[].simple` | `null` |

行状态：

| 本层的行 | 快照行状态 |
| --- | --- |
| `answered`，至少一条候选 | `answered` |
| `answered`，一条候选都没有 | `empty` |
| `refused` | `refused` |
| `timeout` | `timeout` |
| `error` | `unmeasurable`（#63 的词表里没有 `error`） |

`verification_pending` 本层不会产生。`tampered` 不是冻结时的状态，是评分时对着留存回执得出的结论，不进快照。缺用量也不影响快照状态。同一个词在两处含义不同：快照里的 `unmeasurable` 指报错行；本层报告类别里的 `unmeasurable` 指缺用量或未定题，报错行在报告里另记 `error`。

候选：

| 本层候选 | 快照里的 `premises` / `conclusion` |
| --- | --- |
| `derivable`，桥的结论非空白 | 结论照抄；前提照抄，但去掉空白的和逐字重复的（按首次出现保留） |
| `not_derivable` | `premises = []`，`conclusion = "pm-int3/no-statement/v1:not_derivable"` |
| 没有判定、桥为空或结论空白 | `premises = []`，`conclusion = "pm-int3/no-statement/v1:unrepresentable"` |

- #63 的候选只能写一条陈述，结论必须非空白，没有“不可推出”的位置。这样的候选仍要占住自己的名次（否则数组下标就不是名次了），所以结论处填保留标记。**保留标记不是陈述。** 用 #63 的判分去读，会把它当成一条被断言的陈述，在负例上判成误收；所以不能那样用。它的 `score.py` 也不接受本层的题包视图（schema 不是合成 E1）。
- 真的结论不许以 `pm-int3/no-statement/` 开头（`candidate_reserved_marker`，冻结时拒收）。
- 第三行那几种写法在 #56 下都不会判为正确（已测），所以占位不会遮住一个命中。
- 去掉空白和重复的前提不改变 #56 的判定：`statement_set` 判分时本来就去重、丢空串（已测：改成重复写法的命中仍是命中，快照里的前提与原先相同）。#63 的格式不接受这两种写法。

合成样例的三份快照（规则模拟输出的投影，不是测量）：

| 组 | 行状态（共 10 行） | 候选总数 | 其中是陈述 | 其中是 `not_derivable` 占位 | 其中是 `unrepresentable` 占位 |
| --- | --- | --- | --- | --- | --- |
| A | `answered` 8，`timeout` 1，`unmeasurable` 1（报错行） | 8 | 8 | 0 | 0 |
| B | `answered` 9，`refused` 1 | 25 | 20 | 5 | 0 |
| C | `answered` 9，`empty` 1 | 24 | 19 | 5 | 0 |

三份快照每行的 `simple` 都是 `null`，`path_node_ids` 都是空列表。`unrepresentable` 占位在样例里没有出现，只在测试里构造过。

### 9.4 #63 的外形里没有位置的数据放在哪

都留在本层自己的文档里，靠摘要绑定，没有往快照里加键。

| 数据 | 放在哪 | 靠什么绑定 |
| --- | --- | --- |
| 候选的 `verdict`、`reason_code`、`explanation`、原样的 `bridge` | `frozen/arms/<组>/arm_output.json` 的候选 | `candidate_id` 本身就是该候选连同序号的摘要，由元组可以找回并核对原候选（`int2_binding.arm_candidate`）；回执的 `items[].candidate_sha256s[r-1]` 与 `int2_binding.rows[].candidate_ids[r-1]` 逐条并列；整份有 `arm_output_sha256` |
| 用量与计费（token、耗时、尝试次数、调度/重试/复核开销、估算值） | `arm_output.json` 的 `usage`；计费行由它算出，在两份报告里 | 回执的 `items[].usage_sha256`、`arm_output_sha256` |
| 行状态 `error` | `arm_output.json`，回执的 `items[].status` | 同上 |
| 没有作答的行自报的原因 `status_reason`（报错行的原始报错信息在这里） | `arm_output.json` 的行；原文另进保管端报告的逐题行 | 回执的 `items[].status_reason_sha256`、`arm_output_sha256` |
| 组标签、`system_id`、缓存命名空间、每题候选上限、预算上限 | 冻结回执的组条目、运行配置 | `arm_freeze_sha256`；题包视图里的 `run_config_sha256` |
| 题面 | `public/arm_pack.json` | 题包视图里的 `arm_pack_sha256`、`release_sha256`，进而是快照的 `pack_sha256` |
| 原题号 | `custodian/anon_map.json` | 公开的映射承诺 |
| 合成/模拟标签 | `run_id`、题包视图的 `status`、回执绑定里的 `status` | `frozen_sha256`、`pack_sha256` |
| 逐条判定 | `custodian/blind/<组>/rank<r>/score_report.json`；`custodian_report.json` 的 `verdicts[].int2_candidate` 给出所判候选的完整元组，前提是所判候选就是冻结时的那一条（`int2_candidate_state = anchored`，见第 8 节） | pm-blind 的 `run_id` 里带 `freeze_receipt_sha256` 前 16 位 |

### 9.5 信任锚与结构校验

- 锚的链条：另行留存的 `freeze_receipt_sha256` → `custodian/freeze_receipt.json` → 其中每组的 `int2_binding.frozen_sha256` → `frozen/int2/<组>.json`。题包一侧：封存材料 → `custody_record.json` 的 `int2_pack_sha256` → `frozen/int2/pack.json`。#63 的说明是“生产隔离需要保管方独立保存 key、两次输出的摘要和时间顺序”；在本层，答案由 #56 的封存和集合承诺保管，题包视图与快照的摘要分别是 `int2_pack_sha256` 和留存回执里的 `frozen_sha256`，时间顺序见第 12 节第 5 条（不是可信时间戳）。
- `freeze` 和 `run` 会打印三份 `frozen_sha256`，供另行留存。
- 这条链的起点 `freeze_receipt_sha256` 必须来自运行目录之外。`verify` 不带 `--expected-freeze-sha256` 时，链条从 `custodian/freeze_receipt.json` 起算，那是评测方的 `freeze` 自己写进同一棵目录的文件；这时复算结论是 `internally_consistent_only_not_anchored`，退出码 4（第 1 节）。
- 评分和复算时，`frozen/int2/` 下的文件对不上保管端的记录，报 `int2_frozen_mismatch: <组>` 或 `int2_pack_mismatch`（文件被删也是这两个代码），`integrity_ok = false`，复算的 `int2_binding_ok = false`。这时各组的计数不变：判分读的是冻结目录里的三组输出，它们另由留存回执逐题钉住。报告里的元组始终指向保管端留存的那个摘要，按元组去解析一份被改过的快照会被 `int2_binding.resolve` 拒绝。
- 快照对得上留存的锚之后还要再过一遍结构校验；过不了报 `int2_snapshot_invalid: <组>`。两种情形会走到这里，原因不同（都已测）：
  - 留存回执是围着一份坏快照做的（回执不是本工具的 `freeze` 做出来的）。这时由冻结输出重建的快照 INT-2 照样接受，对不上的是回执里的绑定，所以同时还有 `int2_binding_mismatch`。
  - INT-2 的规则在冻结之后变严了，或本层组行的写法变了，而接口自检的小样没有碰到（9.5）。这时被拒收的是由冻结输出重建的快照本身。这不是哪一组的问题，工具按下一条区分。
- **INT-2 拒收的是“留存回执钉住的那份输出”重建的快照**（冻结目录里这一组的输出摘要等于回执里的 `arm_output_sha256`，题包视图摘要等于回执里绑定的 `pack_sha256`）：同一份输入在冻结时组出了快照，现在却被拒收，变的是 INT-2 或本层，不是这一组。怎么收场看留存回执有没有对上另行留存的摘要：
  - 给了 `--expected-freeze-sha256` 并且对上了：以 `int2_interface_drift` 整次停下（退出码 3），不写报告，不把三组记成 `tampered`；细节里有 INT-2 的原话、钉住的提交，并写明另一种工具分辨不了的可能（回执不是本工具的 `freeze` 做的）。`score` 和两种范围的 `verify` 都一样。
  - 没有给：工具分辨不了“接口变了”和“留存回执连同输出一起被重做了”，照旧记到各组头上（`int2_snapshot_invalid: <组>`，整组 `tampered`）。保管端报告的原文后面多一句，说明冻结输出就是回执钉住的那一份、没有给另行留存的摘要所以工具分辨不了；公开侧只有代码和组。**所以没有锚的评分里看到三组同时 `int2_snapshot_invalid`，先带上摘要重跑一次，再下结论。**
  - 冻结之后被改过的输出不是回执钉住的那一份：照旧记到那一组头上，有没有锚都不说成接口变了。
- 冻结目录是封闭的（`pipeline.frozen_layout_issues`）：`frozen/` 下只能有 `arms/`、`int2/`、`freeze_receipt.json`；`frozen/arms/` 下只能有三个组目录；`frozen/int2/` 下只能有三份快照和 `pack.json`，而且字节就是本层写盘的排版（键排序、缩进 2、LF）。冻结时被拒收的组没有快照（第 3 节第 6 步），给它放一份同样报 `int2_unexpected_file`。多出来的东西报 `frozen_unexpected_file` 或 `int2_unexpected_file`，被重写过字节的快照报 `int2_file_rewritten`（对象没变也报）；符号链接按多出来的东西报。`int2_*` 两个归在复算的 `int2_binding_ok` 下，`frozen_unexpected_file` 归在 `frozen_outputs_untampered_ok` 下。这些都不改各组计数：多放的一份快照解析不到留存的锚；报它是因为它躺在元组所指的目录里。脱敏报告里只给代码，不回显文件名。三组输出的文件另由留存回执的 `output_files` 逐个钉住字节，回执副本与留存的那份逐字节比对，所以整棵 `frozen/` 都是按字节钉住的。
- 留存回执里的绑定不是冻结目录现存输出给出的那一份（输出没变，绑定被单独改过，或回执是按别的格式版本做的）：`int2_binding_mismatch`，该组全部记 `tampered`；复算里它归在 `int2_binding_ok` 下，`frozen_outputs_untampered_ok` 仍为真（已测）。
- 保管端报告里的逐条判定只在所判候选就是冻结时那一条时才挂元组（第 8 节的 `int2_candidate_state`）。冻结后被改过的题，判定照记，不挂留存的元组。
- `int2_binding.resolve(snapshot, *, expected_sha256, item_id, seed, slot, candidate_id)` 的外部摘要是必填参数，没有“从文件里取摘要”这条路。
- 评测方那份回执连同快照一起被改并重算自洽，仍然对不上保管端留存的那份（已测）。连保管端留存的回执也被换掉时，只有另行留存的 `freeze_receipt_sha256` 能发现（第 12 节第 4 条）。
- 快照的组装和结构校验：直接调用 `research.ranked_replay.freeze` 的 `freeze_ranked` 和 `validate`（`int2_binding.build_snapshot`、`validate_snapshot`）。本层不再带镜像：`ranked_replay_mirror.py` 已删除（2026-12-25），包里没有第二套结构规则。
  - 它拒收一份快照时，本层报 `int2_snapshot_invalid`（冻结之前是拒收，细节带组名；评分、复算时是 `int2_snapshot_invalid: <组>`），不以回溯结束。它按自己的规则拒收时抛 `ValueError`；输入的形状不对到它的代码走不下去时，抛的是 `KeyError`、`TypeError` 或 `AttributeError`（镜像在的时候，这类输入由镜像先拦下）。这四种本层都接住，后三种的细节里带异常类名；别的异常不接。
  - 每次调用之前先做接口自检（`int2_binding.ranked_replay_freeze`）。不过就报 `int2_interface_drift` 并整次停下（退出码 3），不把三组记成 `tampered`，细节里写着钉住的提交。三种情况：
    - 模块导入不了：改了名、被删、它自己的导入失败、这个解释器读不了它的语法。
    - `SCHEMA` 不是 `pm725.ranked-replay/frozen/v1`，或者 `validate`、`freeze_ranked` 有一个不在、不可调用。
    - 对一份写死在本层的小样（5 行，覆盖 `answered`、`empty`、`refused`、`timeout`、`unmeasurable` 五种行状态；3 条候选里一条是陈述、两条是保留标记）结论变了：本层自己的组行函数（`int2_binding.snapshot_rows`）由小样组出的行不是写死的那几行，`freeze_ranked` 给出的不是钉住的那个外形，`validate` 拒收了它，或者 `validate` 接受了题包摘要被改成全零的那一份。
  - 小样的行不是手写了直接交给 INT-2 的：先写一份小的组输出，交给本层真正用来组快照的那个函数，再把结果与写死的预期逐字比较。所以本层组行的写法变了（状态映射、保留标记、每行的键），同样在自检这里停下，不会等到冻结时把三组都拒收、或评分时算到三组头上（已测）。此前小样的行是手写的，不经过本层的组行代码，这一类变动自检看不到。
  - 小样自检补的是镜像留下的空缺。镜像在的时候，“镜像接受而真实校验函数拒收”被认成接口变了；没有镜像之后，校验函数改了规则而拒收本层的快照，不另做区分的话就会报成 `int2_snapshot_invalid`，在评分时算到三组头上。小样只覆盖本层会写出的那几种外形，它没碰到的规则变化自检发现不了。评分和复算时另有一道（9.4）：留存回执对上了另行留存的摘要、被拒收的又正是回执钉住的那份输出时，同样以 `int2_interface_drift` 停下。两道都没接住的情形见第 12 节第 23 条。
  - 自检每次调用都做，不缓存结果（缓存了就看不到进程中途换掉的模块）。它的调用不计入环境记录里的次数。
  - `run` 和 `freeze` 在写出任何东西之前先问一次，所以接口不对时运行目录不会留下半截产物（已测）。
  - `research/ranked_replay/` 现在随仓提交。路径上排在前面的地方另有一个只剩 `__pycache__` 的同名目录时，Python 取的仍是带 `__init__.py` 的真包，流程照常（已测）。#63 合入之前，这种残留目录要靠本层自己的判据（`real_package_present`）认出来；那个判据已随镜像删除。
  - 本层从那个包里只导入 `freeze` 一个模块（语法树检查；另在一个干净的解释器里核对过，走完命令行入口的导入和接口自检之后，被加载的只有 `research.ranked_replay` 和 `research.ranked_replay.freeze`）。
  - 每个阶段实际调用了几次，记在运行目录的 `environment/<阶段>.json` 里（2.1）。那是自报的环境记录，不进任何摘要，评分和复算都不读它。以 `int2_interface_drift` 停下的阶段不写记录（它什么都不写）。
- **2026-12-25 的核对记录：删镜像之前和之后。** 都在本分支上做（`dev@84fbd75` 之后），不再是一次性的合并；除注明的之外用的是 Python 3.13.18。
  - 删之前（镜像与真实校验函数并排跑的最后一版）：本模块 129 个用例全部执行并通过，没有跳过；3.9.25 下同样是 129 个通过。两个对照用例（真实的 `freeze.validate` 接受样例快照；58 种篡改 × 三组，镜像与真实校验函数结论一致）第一次是在 dev 的代码上、而不是在一次性合并上执行并通过的。默认 `run` 退出码 0，与当时的仓内样例逐字节相同（`tree_sha256 = 300c4a12…5790`），新旧两个键打印的都是 `research.ranked_replay.freeze+local_mirror`；环境记录里两套校验在冻结、评分、复算里的调用次数都是 3 / 6 / 6。
  - 删之后：同一份合成输入上，直接调用给出的 `int2_pack_sha256` 和三份 `int2_frozen_sha256` 与删之前逐字相同，就是第 1 节表里的四个值（有用例按字面钉着）。#63 的作者在答复里要的就是这一步对照（9.7 第 13 条）。原先由镜像守着的 58 种篡改，现在逐条先直接交给真实的 `validate`、再经适配层交一遍，× 三组：结论与预期表一致（52 种拒收、6 种接受），经适配层时拒收的一律是 `int2_snapshot_invalid`。
  - 没有做的：没有另找一个与本层无关的实现来对照 INT-2 的校验函数。它自己的用例在 `tests/test_ranked_replay.py`，由 #60 的贡献者维护。
- **#63 合入之前的核对记录**（原样保留。其中说的“镜像”“两个键”“跳过”“一次性合并”都是当时的状态，现在都已不成立；用例数是当时的数）：
  - 在本地的一次性合并上核对过三次（本分支合入 `origin/pr-63` @ 353b662，没有推送，核对后已删除；按复核意见改完之后又照样做了一次，加环境记录之后又做了一次）：真实的 `freeze.validate` 接受三份样例快照；58 种篡改 × 三组，镜像与真实校验函数的接受/拒收结论全部一致；真实校验函数在场时默认的 `run` 仍与仓内样例逐字节相同。那时这两个对照用例在 dev 上因 `research.ranked_replay` 不可导入而跳过。
  - 加环境记录之后的那一次：本模块 110 个用例全部执行并通过，没有跳过。默认 `run` 进摘要的 91 个文件与只有镜像时逐字节相同，`tree_sha256` 相同；整棵目录里不同的只有 3 份环境记录，它们写的是 `research.ranked_replay.freeze+local_mirror`，真实校验函数在冻结、评分、复算里的调用次数是 3、6、6（与镜像相同）。
  - 按第二轮复核意见改完之后又做了一次（做法相同）：本模块 112 个用例全部执行并通过，没有跳过。默认 `run` 与仓内样例逐字节相同，`tree_sha256` 不变；新键 `int2_validator` 和旧键 `int2_validator_stdout_only` 打印的都是 `research.ranked_replay.freeze+local_mirror`。把这份输出交给 #62 分支（提交 5fd1bd6）的 `h_int3_run`，结果是 `passed`；去掉旧键再交给它，结果是 `failed`，`int2_validator` 一项读到空。只读目录那种情况也照复核的步骤跑了：拿一份只有镜像时跑出的运行目录，把 `environment/` 设成只读，在这棵合并树上跑 `verify`。退出码 0，复算报告照常重写，输出里 `written = false`、`reason = write_failed_PermissionError`、`older_record = left_in_place`，盘上的 `environment/verify.json` 仍是只有镜像时写的那份。这就是 2.1 第 5 条说的例外，没有修掉。
  - 按第三轮复核意见改完之后（样例清单在求摘要之前跳过环境记录，2.1 第 2 条）又做了一次。这一次合并没有提交，只留在一次性的工作树里，核对后已删除：本模块 113 个用例全部执行并通过，没有跳过。默认 `run` 与仓内样例逐字节相同，`tree_sha256` 不变，盘上 94 个文件；整条 `run` 没有打开过 `environment/` 下的任何文件来读。分阶段跑出的目录与一条 `run` 的清单相同。这一次没有重做的两项：把 `run` 的输出交给 #62 分支的 `h_int3_run`；只读目录那种情况。
  - 那之后本模块只在一个用例里补了两种情况（评分、冻结写产物写到一半中断），包的代码没有再动。补完后没有再建合并工作树，而是在仓库之外放了一份内容相同的目录副本（本分支的文件加 `origin/pr-63` @ 353b662 的 7 个文件，不是 Git 工作树，用完已删），在里面跑了本模块和 #63 自己的用例：113 个全部执行并通过，没有跳过；`tests.test_ranked_replay` 18 个通过。合并后的全量单测没有在这份副本上重跑。
  - 再之后按复核意见改了 `tree_files`（改用 `os.scandir` 列目录，2.1 第 2 条），又用同样的目录副本做了一次（用完已删）：本模块 114 个用例全部执行并通过，没有跳过；`tests.test_ranked_replay` 18 个通过。默认 `run` 与仓内样例逐字节相同，进摘要的 91 个文件，盘上 94 个。副本上只用 Python 3.13.18 跑过；合并后的全量单测、交给 #62 分支的 `h_int3_run`、只读目录那种情况，这一次都没有重做。
  - 此前的一轮外部复核之后（脱敏报告逐题不再给对错与名次、合成用量改记 `simulated`、冻结时可以把一组的拒收记进回执）又用同样的目录副本做了一次（用完已删）：本模块 129 个用例全部执行并通过，没有跳过；`tests.test_ranked_replay` 18 个通过；全量单测 567 个里 565 个通过、2 个失败（#56 的两个要求仓库根是 Git 工作树的用例，副本不是工作树）。默认 `run` 与当时的仓内样例逐字节相同，进摘要的 91 个文件，盘上 94 个；与只有镜像时的运行目录逐文件比，不同的只有 3 份环境记录，真实校验函数的调用次数是 3 / 6 / 6；新旧两个键打印的都是 `research.ranked_replay.freeze+local_mirror`。副本上只用 Python 3.13.18 跑过。这一次没有重做的两项：交给 #62 分支的 `h_int3_run`；只读目录那种情况。

### 9.6 桥接题的 Top-1 / Top-k 汇总仍是本层暂定的

| 暂定内容 | 位置 | 说明 |
| --- | --- | --- |
| Top-1 / 固定 Top-k / 答案择优诊断的汇总规则 | `int2_standin.classify`、`summarize_arm` | 输入是逐名次的 pm-blind 判定行。类别互斥，优先级 `tampered` > `refused` / `timeout` / `error` > `unmeasurable` > `hit` / `zero_hit`。Top-k 命中 = 前 k 名里有一条正确，不看它前面的名次写了什么 |
| Top-k 的对冲计数 | 同上 → `topk.hits_after_false_accept`、`topk.hits_with_mixed_verdicts_within_k` | 只计数，不改命中规则 |
| 逐名次的判定来源 | `scoring.project_rank` + `blindlib.score.score_run` | 记号级文本比对，是 #56 的判据，不是 #48 讨论中的 U/S 核验 |

**暂定 Top-k 规则的已知弱点。** 前 k 名里只要有一条正确就算命中，所以一组可以对冲：同一题里既写“可推出”又写“不可推出”，或者把几种原因代码轮流列一遍。原因代码一共 6 种，`k >= 6` 时每道负例都必然命中，`k = 3` 时最多覆盖一半。一个什么都不知道、每题交同样四条候选的“组”，在合成样例上能拿到 2 个 Top-3 命中（已测）。本层没有改这条规则；能做的是把受影响的命中单独数出来：

- `hits_after_false_accept`：首个正确名次之前有误收（负例上写了“可推出”）的命中数；
- `hits_with_mixed_verdicts_within_k`：前 k 名的候选自己写的判定不一致（既有 `derivable` 又有 `not_derivable`）的命中数。

读 Top-k 时应当连同这两个数一起读。Top-1 不受影响。#63 在合成 E1 上的规则同样是“前 k 名有命中即命中”，但那里的负控只能被误收，不存在“答对负例”，所以没有这个对冲问题。桥接题该怎么定，#63 的作者答复说可以暂用现在这条规则、把对冲单独列出来，正式规则要在题集封存之前确认（9.7 第 11 条）。所以这条规则仍是暂定的，没有定稿。

不应把这里的 Top-1 / Top-k 当作 #60 的结果。

### 9.7 向 #60/#63 提的接口问题与答复

对接时碰到的每一处不确定都列在这里，共 13 条。#63 的作者在 PR #63 的评论里（2026-12-24）答复了其中 5 条（第 1、2、3、11、13 条）。每条先写现状和当时要问的事；有答复的，接着写答复和本层的对应做法。答复是转述，不是原文；答复没有说到的，本层没有替对方补。其余 8 条没有答复，仍然开着。

1. **“不可推出”没有位置。** 候选只能是一条陈述，结论必须非空白。#36 负例要的答案是 `verdict = not_derivable` 加 `reason_code`；#63 自己的负控测试也把任何候选都当作“断言可推出”。本层用保留标记占住名次。当时要问：是否给候选加判定字段，或另设一种候选外形？否则负例在这个格式下只能误收或不答，答不对。
   - **答复（PR #63 的评论，2026-12-24）**：#63 不加判定字段。`premises = []` 加一个非空的保留标记能过结构校验。保留标记 `pm-int3/no-statement/v1:not_derivable` 要留在适配层之内，普通陈述不许用这个标记，判定从原始作答里恢复。它是一条有名次的作答，不是空答；不能把它交给 E1 的 `score.py`。
   - **本层**：原来就是这样做的，这一条没有改代码。标记只由 `int2_binding` 写进快照；真结论冒用这个前缀，冻结时拒收（`candidate_reserved_marker`）；判定和原因代码按 `candidate_id` 回到本层的冻结输出里取（`int2_binding.arm_candidate`），判分读的也是冻结输出，不是快照；带标记的候选所在的行状态是 `answered`，候选占着自己的名次，只有一条候选都没有的行才写 `empty`；本层没有导入 `score.py`（都已测）。接口自检的小样里有一条这样的候选，`validate` 哪天不再接受它，本层以 `int2_interface_drift` 停下（9.5）。
   - **状态**：已答复，本层已符合。答复没有提到第二个标记 `pm-int3/no-statement/v1:unrepresentable`（没有判定、桥为空或结论空白的候选）；它用的是同一种写法，本层照旧，这一点没有经对方确认。#63 不加判定字段，所以负例在它的格式和判分下仍然没有自己的位置，桥接题的判定仍走 #56（9.1）。
2. **非 E1 题包的 `seed` 是什么。** 在 #63 里它是匿名化种子，一题多个种子做重复，首个种子进主表。桥接题没有匿名化种子，本层每题一个试次，统一填运行配置的 `seed`。当时要问：这样填是否可以；题目清单是否必须由 `pack["items"]` 逐项带 `item_id` 和 `seed`（本层为此另出了题包视图）；一份只带清单、题面靠摘要引用的题包是否可接受。
   - **答复（PR #63 的评论，2026-12-24）**：每题一个试次、用事先定好的运行种子，可以（它的测试里用的 0 没有特别含义）。`(item_id, seed)` 要唯一，并且按冻结行的顺序。`pack_sha256` 只覆盖传进去的那份视图，所以题面的摘要要么放在视图里，要么在一份独立冻结的回执里绑定并复核，不能只有题号清单。
   - **本层**：原来就是这样做的，这一条没有改代码。每题一个试次，`seed` 取发布时就写进运行配置的值（运行配置的摘要在发布回执里）；匿名题号不重复（撞了的话发布以 `anon_id_collision` 拒绝），快照的行与视图逐项同序（缺行、多行、换序、换种子都被它的 `validate` 拒收，已测）；视图里不只有题号清单，还带 `arm_pack_sha256`（三组可见包的摘要，题面就在这份包里）、`release_sha256` 和 `run_config_sha256`（9.2）；保管端在发布时由封存材料另算一份视图摘要，记进 `custody_record.json`，评分和复算时拿它去比 `frozen/int2/pack.json`（`int2_pack_mismatch`），`arm_pack_sha256` 另在发布回执和冻结回执里绑定。
   - **状态**：已答复，本层已符合，但有一处是本层自己的理解：视图里的 `arm_pack_sha256` 是覆盖全部题面的一个摘要，不是逐题各一个。逐题各带一个题面摘要是否必要，答复没有说。
3. **行状态词表。** 没有 `error`，本层写成 `unmeasurable`。当时要问：是否加 `error`；`unmeasurable` 在冻结时的确切含义是什么，由谁写；`tampered` 这类评分时才有的结论，#63 的报告是否要有对应状态；缺用量不进冻结状态（它说不替 #40 填用量），这一点两边是否一致。
   - **答复（PR #63 的评论，2026-12-24）**：执行失败、没有可判分的输出时，写成 `unmeasurable`，候选数组留空，分母不变，原来的报错原因要留着。超时仍然单列为 `timeout`。摘要对不上的照旧拒收。
   - **本层**：报错行写 `unmeasurable`、候选为空、超时单列为 `timeout`、固定分母不变、摘要对不上就拒收，这几点原来就是这样。**原来缺的是“留着原来的报错原因”**：输出格式里没有放它的地方。2026-12-25 补上：没有作答的行可以带 `status_reason`（第 5 节），冻结回执逐题钉住它，原文进保管端报告的逐题行；快照的键集合是封闭的，原因不进快照（9.4）。
   - **状态**：答复说到的部分已符合。答复没有说到、仍然开着的：`tampered` 这类评分时才有的结论在 #63 的报告里是否要有对应状态；缺用量不进冻结状态这一点两边是否一致。是否给词表加 `error`，答复没有直接说，给的是写成 `unmeasurable` 的办法，本层按这个办法做。原因放在哪、多长，答复也没有说；放在本层输出里、上限 1024 字节，是本层定的。
4. **`simple` 能否每行都是 `null`。** `freeze.validate` 允许；`score.py` 要求它等于 `simple_candidate` 的输出。要问：非 E1 题包的简单基线由谁定义；没有基线时每行 `null` 是否算合规。**未答复。**
5. **`path_node_ids` 和两个否决标记。** 桥接题没有图节点，本层一律空列表。两个标记只能是布尔值，没有“未审计”的取值，本层写 `false`。要问：是否允许 `null`，或另设“未审计”的写法。**未答复。**
6. **前提的结构限制比 #56 严。** #63 拒收空白或重复的前提；#56 接受，判分时忽略。本层投影时把它们去掉，原样写法留在本层输出里。要问：这样处理是否认可，还是应当整条候选拒收。**未答复。**
7. **没有合成/模拟标签的位置。** 快照的键集合是封闭的。本层把发布状态写进 `run_id` 和题包视图。要问：是否加状态字段，或约定 `run_id` 的写法。**未答复。**
8. **`candidate_id` 的约定。** #63 只要求题内唯一、非空白。本层用内容摘要（64 位十六进制）。要问：有没有长度或字符集的限制；内容摘要是否可以（内容熵低时摘要可被反查，本层因此不在公开报告里给它）。**未答复。**
9. **`version_sha256` 该覆盖什么。** #63 的默认值覆盖 #49 的四个代码摘要、生成文件的字节摘要和搜索参数。本层只有 `{组, system_id, model_id}` 的摘要。要问：真实运行时该覆盖哪些内容（模型版本、提示词、工具版本），由谁给出。**未答复。**
10. **k 与每题候选数的上限。** #63 的说明写“合成题最多五个候选，1 ≤ k ≤ 5”，这个限制在它的合成 E1 生成入口（`public_e1.generate`），不在 `freeze.validate` 里。本层每行的上限是运行配置的 `max_candidates`（样例是 4），快照里没有这个字段。要问：非 E1 题包的上限由谁定，记在哪。**未答复。**
11. **Top-k 的命中规则。** #63 的 `_trial` 里，前 k 名有命中即 `hit`，优先于同一题里的 `false_accept`。本层的暂定规则也是这样，并因此可以被对冲（9.6）。当时要问：桥接题是否沿用，还是只认名次 1，或只认与名次 1 判定一致的名次。
    - **答复（PR #63 的评论，2026-12-24）**：#63 只定义了合成 E1 的规则。桥接题可以暂用：Top-1 看名次 1，Top-k 是前 k 名里任何一条命中。对冲要单独列出来：第 1 名误收、第 2 名命中时，Top-1 不中、Top-2 命中，另加一个“前几名里出现过误收”的标记。正式规则要在题集封存之前确认。
    - **本层**：暂定规则就是这样，这一条没有改代码。对冲单列在每组的 `topk.hits_after_false_accept`（首个正确名次之前有误收的命中数）和 `topk.hits_with_mixed_verdicts_within_k`（9.6）；答复里的那个例子有用例守着（第 1 名误收、第 2 名正确：Top-1 是 `zero_hit`，Top-k 是 `hit`，误收标记为真）。标记在脱敏报告里只有每组的计数，没有逐题的：逐题标出来等于公开哪些题是负例（第 8 节）。保管端报告里逐名次的判定是齐的，逐题看得出来。没有命中的题不带这个标记；名次 1 的误收数另在 `rank1_blind_verdict_counts` 里。
    - **状态**：**仍是暂定的，没有定稿。** 答复给的是“可以暂用”，不是正式规则；正式规则要在题集封存（#36）之前由人向 #60 确认。在那之前不应把这里的 Top-k 当作确认过的口径，9.6 写的弱点也照旧。
12. **摘要与文件写法。** 双方都用 #36 的 `digest_obj`（规范 JSON，无末尾换行）求摘要。#63 的命令行把文件写成规范字节加换行；本层按缩进 2 的排版写盘。摘要按对象算，与排版无关。要问：是否要求盘上字节也是规范形式。**未答复。**
13. **接口何时稳定。** 当时 PR #63 未合入。要问：改 `SCHEMA` 或校验规则时能否告知；合入后本层删掉镜像、直接调用 `research.ranked_replay.freeze` 是否就是预期的用法。
    - **答复（PR #63 的评论，2026-12-24）**：没有改 `SCHEMA`、`validate`、`freeze_ranked` 的打算。合入之后，先在同一份合成输入上核对镜像与直接调用给出的快照摘要，再删镜像。
    - **本层**：照做了（2026-12-25）。删之前先留了记录，删之后直接调用给出的四个摘要与删之前逐字相同（9.5 的核对记录）；镜像已删，`int2_binding.py` 直接调用 `freeze_ranked` 和 `validate`。
    - **状态**：已答复，已做。“改的时候能否告知”没有答复；本层靠接口自检发现一部分变化（9.5），自检碰不到的见第 13 节。

没有列进来的一处差异：预期摘要是否必填。#63 必填，本层可选加退出码 4。这不是待确认的问题，是本层定下的口径（第 1 节）；#63 的命令行和格式都不受它影响，所以不需要对方答复。

### 9.8 #63 合入之后要做的：做了哪些，没做哪些

1. **已做（2026-12-25）。** 删除了 `ranked_replay_mirror.py`，`int2_binding.py` 直接调用 `research.ranked_replay.freeze`。两个对照用例的跳过分支去掉了：一个改成不跳过（真实的 `validate` / `freeze_ranked` 对样例快照），一个换成“58 种篡改逐条经适配层交给真实校验函数”。校验标签只剩 `research.ranked_replay.freeze`；环境记录去掉了两个字段和镜像那一项计数，记录本身和“不进摘要、没人读”的规矩保留（2.1）。旧键 `int2_validator_stdout_only` 删除了。
   - **这一条当时没有做、后来在同一个集成分支上做了的**：INT-4（#62）的装配工具在 `dev@84fbd75` 上还要求标签等于旧的字面值 `research.ranked_replay.freeze+local_mirror`，它的门控清单里还列着已经不存在的那个对照用例。本单的提交没有改它；只看本单的提交（到 `0d5ed97` 为止）时，`tests/test_int4_assembly.py` 有 2 条用例不过。#62 的提交 `6847343` 已经对齐（第 13 节），对齐之后那 2 条不再失败。
2. **做了答复要求的部分。** 答复没有要求改“不可推出”的写法、`seed` 和状态映射（9.7 第 1、2、3 条），这三处的投影规则没有改；标记位（第 5 条）没有答复，也没有改。答复第 3 条要的“留着原来的报错原因”补上了（`status_reason`）。样例已重新生成（`refresh-sample`），本文的摘要表已更新。
3. **没有做。** #60 没有给出桥接题的判分与汇总口径：答复只说现在的规则可以暂用，正式规则要在题集封存之前确认（9.7 第 11 条）。`int2_standin.classify` 没有换，Top-1 / Top-k 的汇总仍是本层暂定的。`scoring.project_rank` 这条经 pm-blind 文本比对的路径是保留、降为对照还是去掉，仍然需要维护者定。

## 10. 验收 2 的测试与检测代码

测试在 `tests/test_int3_blind_three_arm.py`（139 个，纯 Python，不需要 Lean 或 Rust 二进制；符号链接、权限位、硬链接的用例在做不了这些事的平台上跳过）。#63 合入之前有两个对照用例在 dev 上因 `research.ranked_replay` 不可导入而跳过；那个包现在随仓提交，没有再随它在不在而跳过的用例。2026-12-25 在 Linux 上：Python 3.13.18 和 3.9.25 下都是 139 个执行、139 个通过、没有跳过。“重锁”指攻击者把够得着的摘要全部重算：`public/`、三组输入输出、评测方的冻结回执；保管端目录和另行留存的摘要够不着。

| 类别 | 场景 | 在哪一步被发现 | 检测代码 |
| --- | --- | --- | --- |
| 换题 | 一组输入里改题、删题、换序 | 冻结；复算细分 | `arm_input_mismatch`；`question_changed`、`question_set_changed`、`question_order_changed`、`arm_inputs_differ` |
| 换题 | `public/` 与三组输入一起换并重锁（换两题题面、删一题） | 冻结（给了发布摘要时）；否则保管端评分 | `expected_release_digest_mismatch`；`release_mismatch`（三组全部 `tampered`，分母仍是 10） |
| 换题 | 发布与评分之间换掉保管端的 pm-blind 可见包并重锁 | 评分（pm-blind 自己判） | `blind_pack_mismatch`、`blind_integrity_issue`，逐行 `tampered/pack_mismatch` |
| 换序 | 冻结后调换候选次序 | 评分 | `candidate_order_changed`（该题 `tampered`，命中数不增加） |
| 换序 | 同上并重算评测方回执和 INT-2 快照 | 评分、复算 | `candidate_order_changed`、`freeze_receipt_copy_mismatch`、`int2_frozen_mismatch` |
| 换序 | 连保管端留存的回执也换掉 | 只有带 `--expected-freeze-sha256` 的复算或评分。不带时复算各项检查都为真，但 `anchored = false`、退出码 4，不报通过 | `expected_freeze_digest_mismatch` |
| 换序 | 冻结后把正确的候选换到第 1 名（或替换候选、改用量） | 评分：该题 `tampered`；保管端报告里这一题的判定不挂留存的元组 | `candidate_order_changed`、`candidates_changed_after_freeze`、`usage_changed_after_freeze`；`int2_candidate_state = item_changed_after_freeze` |
| 换序 | 题序被改 | 冻结前拒收；冻结后整组 `tampered` | `item_order_mismatch` |
| 换序 | 冻结后替换候选 | 评分 | `candidates_changed_after_freeze` |
| 改原因 | 冻结后改掉、去掉一行自报的原因（`status_reason`），或给原先没有原因的行加上一条；评测方回执一并重算也一样 | 评分、复算：该题 `tampered`，别的题和另两组不变，固定分母不变 | `status_reason_changed_after_freeze` |
| 改预算 | 一组输入或 `public/` 里的运行配置被改 | 冻结 | `arm_input_mismatch`、`run_config_mismatch` |
| 改预算 | 抬高上限并重锁，再交超原上限的输出 | 冻结（给了发布摘要时）；否则保管端评分 | `expected_release_digest_mismatch`；`release_mismatch` |
| 改预算 | 保管端自己的运行配置在发布后被改 | 复算 | `custody_record_mismatch`、`release_mismatch` |
| 改预算 | 含开销后超单题 token 上限、超单题耗时上限、超组合计上限；未实测行的已知部分已超限 | 冻结：默认整次停下，三组都不冻结；`--record-arm-rejections` 时只拒收这一组，记进回执，评分记整组 `tampered`（见下面“一组没过冻结前的检查”一表） | `budget_exceeded` |
| 改预算 | 冻结后改用量；改 `k`、`seed`；候选数超上限 | 评分；冻结 | `usage_changed_after_freeze`；`k_mismatch`、`seed_mismatch`、`too_many_candidates` |
| 混组 | 两组输出对调、组标签错、系统或模型标识错 | 冻结 | `arm_label_mismatch`、`system_id_mismatch`、`model_id_mismatch`、`cross_arm_cache_namespace` |
| 混组 | 一行来自别组，且两组的 `model_id` 不同 | 冻结：默认整次停下；`--record-arm-rejections` 时只拒收这一组（同上） | `model_id_mismatch` |
| 混组 | 一行来自别组，三组共用一个 `model_id` | **查不到**（已测）：冻结、评分、复算都通过，该组多一个命中 | 只有 `cross_arm_overlap` 的计数加一 |
| 混组 | 冻结后对调两组并把标签、模型、缓存全部改合规，再重锁 | 评分、复算 | `arm_outputs_swapped`（两组全部 `tampered`） |
| 混组 | 别组命名空间的缓存、两组同一份字节、符号链接 | 冻结 | `cross_arm_cache_namespace`、`cross_arm_shared_artifact`、`symlink_rejected` |
| 混组 | 同上，但评测方没做检查就冻结并交存了自洽的回执 | 保管端评分、复算（两种范围） | 同样的代码，该组全部 `tampered`；`frozen_outputs_isolated_ok = false` |
| 混组 | 把别组输出整份改标签重放，逐字相同 | 冻结 | `cross_arm_replayed_output` |
| 混组 | 同上，但改动任何一处（例如说明文字多一个空格） | **不拒收**（已测） | `cross_arm_overlap` 里该对 `all_answered_in_both_identical = true` |
| 混组 | 缓存、答案或别组输出放在 `arms/` 下、但不在 `input/`、`output/` 里 | 冻结；全范围复算 | `arms_unexpected_entry`、`arm_dir_unexpected_entry`；`arms_layout_ok = false` |
| 混组 | 输出来自别的发布、别的配置、别的输入，或题集不符 | 冻结 | `release_mismatch`、`run_config_mismatch`、`arm_input_echo_mismatch`、`item_set_mismatch` |
| 缺 usage | 任何一项为 `null`（包括只缺耗时或一项开销）、整个 `usage` 为 `null`、整组都没有 | 不拒收 | 行与合计 `not_measured`（`null`）；该行 pm-blind `unmeasurable/missing_usage`，不计入命中；十行全部不可测时比率为 `null` |
| 缺 usage | 合成模拟运行里数字齐全的用量（模拟臂算出来的假数） | 不拒收 | 行与合计 `simulated`，不是 `measured`；名字带 `measured` 的小计是 `null` / 0，数在 `*_simulated_*` 里；`cap_check = within_caps_simulated`；两份报告和 `run` 的输出里都没有 `measured`、`within_caps` 这两个值（逐个值查过） |
| 超时 | 超时行（一组自报 `status = timeout`） | 不拒收 | 类别 `timeout`，留在固定分母，照常计费；全部超时时 `rate_fixed = 0.0`；带候选则 `status_candidates_inconsistent` |
| 超时 | 一行的耗时（含开销）超过单题耗时上限，不管它自报什么状态 | 冻结：默认整次停下；`--record-arm-rejections` 时只拒收这一组（同“改预算”） | `budget_exceeded` |
| 拒答 | 拒答行 | 不拒收 | 类别 `refused`，留在三种分母 |
| 零命中 | 一组所有名次都没有正确候选；空答 | 不拒收 | 命中 0、比率 0.0、分母 10、类别 `zero_hit`，与 `unmeasurable` 分开 |
| 泄漏 | 母版题面带隐藏证明，发布被拒 | 发布 | `leak_detected`；运行目录里没有 `public/` 和三组输入 |
| 泄漏 | 绕过发布检查，把带泄漏的发布手工拼出来 | 保管端评分、复算（两种范围） | `leak_in_arm_input`；`release_leak_ok = false` |
| 泄漏 | 一组冻结前把隐藏证明写进自己的缓存，用 `\uXXXX` 转义 | 保管端评分、复算 | `leak_in_arm_output`；该组 `output_leak.flagged = true` |
| 对冲 | 每题既写“可推出”又轮流列原因代码 | 不拒收（暂定规则，见第 9 节） | `topk.hits_after_false_accept`、`topk.hits_with_mixed_verdicts_within_k` 单独计数 |

一组没过冻结前的检查（第 3 节第 6 步；10 个用例，`TestArmRejectionAtFreeze`）：

| 场景 | 结果 | 检测代码 |
| --- | --- | --- |
| A 组超单题 token 上限、超单题耗时上限、混入一行别组的输出；默认做法 | 与原先相同：整次停下，`frozen/` 和留存回执都没有写；报错带 `rejectable_arms = (A,)`，命令行输出多一项 `arm_level_rejection`，退出码 3 | `budget_exceeded`、`model_id_mismatch` |
| 同样三种，`--record-arm-rejections` | B、C 照常冻结：冻结记录、快照、冻结副本与没有人被拒收时逐字节相同。A 在回执里是一条拒收（代码、文件清单进回执摘要），它的输出原样留在 `frozen/arms/A/`，没有快照。评分：A 十题全记 `tampered`，命中 0，固定分母 10，`tamper_code` 是回执里的代码，用量合计 `null`，没有 `custodian/blind/A/`；`freeze_rejection.custodian_recheck = reproduced`；B、C 的命中、类别计数、计费、逐题行都与基线相同。脱敏报告的 `integrity_issues` 恰好是 `arm_rejected_at_freeze: A` 和 `<代码>: A`。带齐两个摘要的复算：`ok = false`、`anchored = true`、退出码 3，只有 `frozen_outputs_untampered_ok` 一项不过 | `arm_rejected_at_freeze` 加上面的代码 |
| 冻结之后想把拒收撤掉：把证据换成一份合规的输出；给被拒收的组补一份快照；把留存回执里的拒收条目改掉并重算摘要（代码改成任意文本、组名改掉、文件清单去掉、说没留证据却带着清单、多带一个 `int2_binding`、清单换了而清单摘要没换）；冻结目录和两份回执整套换成“没有人被拒收”的那一套 | 前两种：照样不判分，另报右列代码；第三种：留存回执不合规，评分停下；第四种：目录内自洽，只有冻结时另行留存的摘要对不上（与第 12 节第 4 条相同） | `rejection_evidence_changed_after_freeze`、`int2_unexpected_file`；`held_freeze_receipt_invalid`（细节里是 `freeze_receipt_schema`）；`expected_freeze_digest_mismatch` |
| 评测方给一份合规的输出记了一条拒收（手工拼回执，摘要自洽） | 保管端在证据上重做检查，做不出那个代码，另报一条，`custodian_recheck = not_reproduced`；这一组仍然不判分，另两组不变 | `freeze_rejection_not_reproduced` |
| 两组的输出文件同一份字节；一组整份重放另一组；一组先因为别的原因被拒收、另一组的内容又与它整份相同 | 分不出谁抄谁：两组都拒收，第三组照常冻结、评分；保管端重做得出各自的代码 | `cross_arm_shared_artifact`、`cross_arm_replayed_output` |
| B 组的缓存目录里有 A 命名空间的缓存（B 的输出文档可读、不可读各一次）；A 组的输出文档形状不对到比不了 | 只拒收出问题的那一组；被拷走缓存的 A、以及另外的组，冻结和评分时都不受牵连，也没有多出别的问题条目 | `cross_arm_cache_namespace`；`arm_output_schema` 一类 |
| 输出目录里有符号链接（不能建符号链接的平台上跳过） | 拒收并记 `evidence_copied = false`，不往冻结目录里拷任何东西；`custodian_recheck = not_possible_evidence_not_copied`；之后往那个空目录里放东西会被报出来 | `symlink_rejected`；`rejection_evidence_changed_after_freeze` |
| 校验函数自己抛 `TypeError` 的文档；输出目录里有读不了的文件（替身） | 默认与原先相同（`malformed_document`；`PermissionError` 原样抛出）；记录时只拒收那一组，报错细节只有异常类名 | `malformed_document`、`file_unreadable` |
| `public/` 的运行配置被改、一组输入被改、`arms/` 下多一个目录、发布摘要给错、已经冻结过、INT-2 接口变了；都带 `--record-arm-rejections` | 仍然整次停下，不记到哪一组头上，不写 `frozen/` | `run_config_mismatch`、`arm_input_mismatch`、`arms_unexpected_entry`、`expected_release_digest_mismatch`、`already_frozen`、`int2_interface_drift` |
| 三组都过检查时带不带这个开关 | 回执、冻结目录逐字节相同，`freeze_receipt_sha256` 就是第 1 节表里的值；`arm_rejections = {}`，退出码 0，输出里没有 `ok`、`error_code` | 无 |
| 命令行：`freeze --record-arm-rejections` 记了一条拒收之后的 `score`、`verify`（带摘要、不带摘要、窄范围）、再次 `freeze` | `freeze` 退出码 3，`ok = false`，`error_code = arm_rejected_at_freeze`，照常打印 `freeze_receipt_sha256` 和校验标签 `int2_validator`（没有旧键）；`score`、`verify` 都是 3（不带摘要也是 3，不是 4）；再次冻结被拒 | `arm_rejected_at_freeze`、`already_frozen` |

脱敏报告的逐题部分（第 8 节；3 个用例）：

| 场景 | 结果 |
| --- | --- |
| 照复核的拼法还原答案：报告逐题行里读得出“第几名是对的”（三种写法都认），就取该组冻结输出里那个名次的候选 | 用在保管端报告的逐题行上：10 题拼出 9 题，逐题与封存答案核对全部相同，其中负例的原因代码也对（对照，说明拼法管用）。用在脱敏报告上（运行目录里的和仓内样例里的）：一题都拼不出 |
| 没有修掉的那一面：只用脱敏报告的汇总数和 B 组自己的输出推答案 | 推得出 1 题（B 组唯一交了第 4 名候选的那一题），对着封存答案核对是对的；A、C 两组在样例里没有这种情形。这个用例守的是文档里“汇总数仍能定位到题”这句话，不是一项保证 |
| 脱敏报告的逐题部分是不是只取决于各组自己交的东西 | 只由冻结输出和公开的运行配置重算，与报告里的逐字相同。把 B 组每题的候选次序倒过来再冻结、评分：保管端的逐题名次和 B 的 Top-1 命中数都变了，脱敏报告的逐题部分一个字没变 |

其它：`k`、`seed` 写成浮点数（`k_mismatch`、`seed_mismatch`）；同一组内两个相同的缓存文件不误报；规则模拟臂拒绝回答非合成发布（`simulation_forbidden`）；命令行退出码 1、2、3 各自的路径；形状不对的文档以 `malformed_document`、`release_schema`、`custody_file_unreadable` 结束而不是回溯；报错文本只带文件名不带绝对路径；脱敏报告不回显由三组控制的文本。

INT-2 对接（第 9 节）另有 18 个测试（`TestInt2Binding`；下表按场景列，一个测试可以占几行。后加的两个测试，一个守“INT-2 拒收留存回执钉住的冻结输出时整次停下”，一个守“接口自检走本层自己的组行函数”，对应表里从“INT-2 的 `validate` 多了一条小样碰不到的规则”起的五行）：

| 场景 | 结果 | 检测代码 |
| --- | --- | --- |
| 三份样例快照的键集合、状态词表、每组各自的 `run_id` / `model_id` / `version_sha256`、行与题包视图逐项相同 | 通过；快照里没有自摘要、名次或分数字段 | 无 |
| 名次只由数组下标决定；`candidate_id` 能找回本层输出里的原候选 | 调换两条候选后元组解析失败 | `int2_tuple_unresolved` |
| 报告里的元组解析到快照，解析出的候选就是 pm-blind 判为正确的那条；题号、种子、槽位、标识任一项不对 | 解析失败 | `int2_tuple_unresolved` |
| 解析时不给外部摘要 | `TypeError`（必填参数） | 无 |
| 快照被改，评测方回执一并重算自洽 | 评分、复算报错，`int2_binding_ok = false`，各组计数不变 | `int2_frozen_mismatch` |
| 快照被删 | 同上 | `int2_frozen_mismatch` |
| 题包视图被改 | 同上 | `int2_pack_mismatch` |
| 保管端留存回执里的绑定被单独改并重算回执摘要 | 该组全部 `tampered` | `int2_binding_mismatch` |
| 题目清单不符：缺一行、多一行、换序、换种子、种子不是整数 | 冻结前拒收 | `int2_snapshot_invalid` |
| 报错行、空答、拒答、超时在快照里的状态；“不可推出”和写不成陈述的候选用保留标记占位；真结论冒用保留前缀 | 状态与占位如 9.3；冒用被拒收 | `candidate_reserved_marker` |
| 前提重复或空白的命中 | 仍是命中；快照里的前提只留一份 | 无 |
| 本包只有 `int2_binding.py` 导入 `research.ranked_replay`，且只导入 `freeze`；包里没有镜像文件，也没有绕开语法树的导入写法 | 语法树检查加源码扫描；另起一个干净的解释器，走完命令行入口的导入和接口自检，被加载的只有 `research.ranked_replay` 和 `research.ranked_replay.freeze` | 无 |
| `research.ranked_replay.freeze` 换成替身：格式名变了或没有了；`validate`、`freeze_ranked` 少一个；`validate` 拒收固定小样、什么都接受、参数变了、抛别的异常；`freeze_ranked` 组装出别的外形（九种） | 接口自检不过。冻结、评分都整次停下，不把三组记成 `tampered`，不写报告，也不写环境记录；细节里有钉住的提交。规则没变的替身照常用，产物逐字节不变 | `int2_interface_drift` |
| 58 种篡改（52 种应拒收、6 种应接受）× 三组：先直接交给真实的 `validate`，再经适配层交一遍 | 真实校验函数的结论与预期表一致；经适配层时拒收的一律是右列代码，原因都是它抛的 `ValueError`；174 次都确实调用到了它（按计数核对）。表外另有 7 种形状不对到它的代码走不下去的输入（快照是 `null`、行不是对象等）：同样是右列代码，不是回溯，其中抛的不是 `ValueError` 的，细节里带异常类名 | `int2_snapshot_invalid` |
| 真实的 `validate` / `freeze_ranked` 对仓内样例和一次现跑的快照 | 接受，重建出的快照逐字相同；三份 `frozen_sha256` 和题包视图摘要等于删镜像之前的值（按字面钉住）；默认 `run` 与仓内样例逐字节相同，环境记录里的调用次数是 3 / 6 / 6，命令行打印的标签是字面的 `research.ranked_replay.freeze`。这个用例不再跳过 | 无 |
| 路径上排在前面的地方有一个只剩 `__pycache__` 的 `research/ranked_replay/` | 取的仍是仓里带 `__init__.py` 的真包，冻结、评分照常 | 无 |
| 路径上排在前面的一份 `research/ranked_replay/`（带 `__init__.py`）里，`freeze` 改了名、它自己的导入失败、语法读不了、格式名变了、`validate` 改了名、`freeze_ranked` 改了名（六种，用仓里真实的 `freeze.py` 源码改出来） | 冻结、评分都停下；命令行 `run` / `freeze` 退出码 3，输出是带 `error_code` 的 JSON，不留半截目录。内容没改的一份排在前面时照常用它 | `int2_interface_drift` |
| 接口变了且快照文件不在（文件比对那一步碰不到 INT-2 的校验函数） | 逐组重建快照时暴露，整次评分停下，不写报告 | `int2_interface_drift` |
| INT-2 的 `validate` 多了一条小样碰不到的规则（候选的前提多于一条就拒收），冻结目录原样；给了对得上的 `--expected-freeze-sha256` | 接口自检照过；`score` 与两种范围的 `verify` 以右列代码整次停下，命令行退出码 3，不写报告，运行目录不变；细节里有 INT-2 的原话和钉住的提交 | `int2_interface_drift` |
| 同上，没有给摘要；或给错了摘要 | 没有给：照旧评分，三组各报右列第一个代码，整组 `tampered`；保管端原文里组名只出现一次，后面有一句说明工具分辨不了，公开侧没有这句。给错了：右列第二个代码，不评分 | `int2_snapshot_invalid`；`expected_freeze_digest_mismatch` |
| 冻结之后一组的输出被改成 INT-2 不接受的内容；给了对得上的摘要 | 只有那一组记 `tampered`，另两组照常评分，不说成接口变了 | `int2_snapshot_invalid` |
| 本层组行的写法变了：状态映射、保留标记的字面值、行状态函数、候选投影抛异常（四种） | 接口自检不过，细节写明是本层组不出钉住的小样；冻结（带 `--record-arm-rejections`）与评分都整次停下，不写 `frozen/` | `int2_interface_drift` |
| 本层组行的变动小样碰不到（只在前提多于一条时才走样） | 冻结时分辨不了，是对那一组的拒收；评分时留存回执对上了摘要，整次停下，不写报告 | `int2_snapshot_invalid`（冻结）；`int2_interface_drift`（评分） |
| 题包视图被删；留存回执里的绑定被单独改；留存回执围着一份结构不合规的快照做；元组里的种子是布尔值 | 前三种分别报右列代码，第二种归在 `int2_binding_ok` 下；布尔种子解析不到。第三种就算那份回执对上了另行留存的摘要，结论也一样，不被读成接口变了 | `int2_pack_mismatch`、`int2_binding_mismatch`、`int2_snapshot_invalid`、`int2_tuple_unresolved` |

删镜像时用例的去向（为的是不让覆盖悄悄少掉）：“镜像对 58 种篡改的结论与预期表一致”和“真实校验函数与镜像逐条一致”两个用例没有了，这张表现在由上面“58 种篡改”那一个用例直接对着真实校验函数守着，并多了“经适配层时报什么代码”这一层；“只剩 `__pycache__` 的目录不算包在”改成了“这样的目录挡不住真包”；“包在但 `freeze` 用不了”那个用例多了三种情况（语法读不了、`validate` 改名、`freeze_ranked` 改名）。

没有作答的行自报的原因（第 5 节；7 个用例，`TestStatusReason`）：

| 场景 | 结果 | 检测代码 |
| --- | --- | --- |
| 仓内样例的三组输出 | 只有超时、报错、拒答的行带原因（A 组两行、B 组一行，C 组没有）；文字就是模拟臂按状态和呈现位置拼出来的那一句，明说没有调用模型 | 无 |
| 格式：不带这个键、每行都写成 `null`、恰好 1024 字节、非 ASCII 文本 | 接受，冻结、评分照常 | 无 |
| 格式：数字、布尔值、列表、对象、空串、空白串、1025 字节、342 个汉字（1026 字节）；作答了的行带原因（包括空答行）；别的没见过的键；编不成 UTF-8 的原因 | 冻结前拒收，只牵涉这一组；带 `--record-arm-rejections` 时只有这一组被记拒收 | `arm_output_schema`、`status_reason_inconsistent`、`arm_output_not_encodable` |
| 绑定与去向 | 冻结回执每一行的 `status_reason_sha256` 等于该行原因（没有就是 `null`）的摘要；保管端报告逐题行带原文。整棵运行目录里出现原文的只有 A、B 两组的输出（工作副本和冻结副本）和保管端报告；两份回执里只有摘要；快照、脱敏报告、复算摘要、`public/`、三组输入里都没有。报错行在快照里是 `unmeasurable`、候选为空，超时是 `timeout`，固定分母仍是 10 | 无 |
| 把三组的原因全部去掉，或全部改写成别的文字，再冻结、评分 | 各组的命中、类别计数、计费、成对计数、脱敏报告的逐题部分、留存回执里的 INT-2 绑定都不变；保管端逐题行除原因一项外逐字相同。变了的只有 A、B 两组的 `arm_freeze_sha256` 和回执摘要。改写的文字只出现在那两组的输出和保管端报告里 | 无 |
| 冻结之后改写、多加一个字符、去掉、写成 `null`；冻结时没有、之后加上；评测方回执一并重算；只改工作副本 | 该题 `tampered`，别的题、另两组、固定分母都不变，这一题的判定不挂留存的元组；带齐摘要的复算不过。回执重算后评分照报，复算另报回执副本对不上。只改工作副本时分数不变，照旧只报工作副本变了 | `status_reason_changed_after_freeze`；`freeze_receipt_copy_mismatch`；`arm_output_changed_after_freeze` |
| 上一版冻结的运行目录（输出里没有原因，留存回执逐题没有 `status_reason_sha256`，钉的接口提交是 `353b662`） | 不通过，也不被说成“原因被改”：三组各报右列代码，整组 `tampered`。那样的回执配上一份后来才加了原因的输出，加了原因的那一题照样记在题上 | `int2_binding_mismatch`；`status_reason_changed_after_freeze` |
| 把隐藏声明名、原题号写进原因；把隐藏证明里的一行用 `\uXXXX` 转义写进原因 | 输出侧泄漏扫描查到，该组 `output_leak.flagged = true`；脱敏报告只有类别计数，不回显这段文字 | `leak_in_arm_output` |

复核后另加的用例（都在上面的 139 个之内）：

| 场景 | 结果 | 检测代码 |
| --- | --- | --- |
| `verify` 带两个摘要、只带冻结摘要、只带发布摘要、都不带、带错的发布摘要；窄范围 | 报告里的 `anchors`、`anchored`、`conclusion`、`checks_executed`、`checks_skipped` 逐种核对；窄范围列出 7 项跳过及原因；命令行退出码 0 / 4 / 3 | `expected_release_digest_mismatch`、`expected_freeze_digest_mismatch` |
| `score` 带对的、错的、不带冻结摘要 | 错的不评分、不写文件；其余在输出里记 `matched` / `not_supplied` | `expected_freeze_digest_mismatch` |
| `frozen/` 下多一个文件、多一个组目录、多一份“次序反过来”的快照、一份快照被按另一种排版重写 | 评分与带齐摘要的复算都不通过；计数不变；脱敏报告只给代码；多出的快照解析不到留存的锚 | `frozen_unexpected_file`、`int2_unexpected_file`、`int2_file_rewritten`、`int2_frozen_mismatch` |
| 一组的候选里有编不成 UTF-8 的文本（孤立代理项） | 冻结前：拒收，报错带组和匿名题号，命令行退出码 3 且输出是合法 JSON；冻结后：该组整组 `tampered`，另两组照常 | `arm_output_not_encodable`；别处遇到时兜底为 `malformed_document` |
| 冒用保留前缀的结论 | 拒收，报错带 `<组>/<匿名题号>/rank<r>` | `candidate_reserved_marker` |
| 此前没有用例的检测代码（10.1 的大部分） | 各自触发一次并断言代码 | 见 10.1 |
| 运行目录里有一个列不出来的子目录（权限位全清，里面放一个文件），分别放在 `report/`、冻结目录的一组、一组的输入、一组的输出、`public/`、`custodian/blind/` 下（权限位挡不住列目录的平台上跳过） | 清单和样例比对拒收；评分记该组 `tampered`；全范围复算各记一条问题、对应的检查不通过；保管端目录里的，命令行退出码 3。冻结之前放在一组的输入或输出下：冻结拒收，不写冻结目录。改用 `os.scandir` 之前这些情况都照样通过（已试，3.9 和 3.13 都是） | `directory_unreadable` |
| 包里出现的每个检测代码都写在本文里 | 静态扫描包源码，逐个在本文里找 | 无 |
| 本文第 1 节的摘要表、本文和包内说明里的复算命令 | 引的就是仓内样例现在的摘要（发布、冻结回执、报告、清单、题包视图、三份快照）；钉住的接口提交和校验标签与代码里的相同。重新生成样例而没有改表，这个用例先不过 | 无 |

环境记录（2.1）和退出码 4 的用例（9 个，都在上面的 139 个之内）：

| 场景 | 结果 |
| --- | --- |
| 冻结、评分、两种范围的复算各写一份环境记录；`--no-write` 不写 | 记录的键集合钉住（没有镜像时代的两个字段），标签是 `research.ranked_replay.freeze`，钉住的接口提交是合并提交，调用次数是 3 / 6 / 6 / 6；窄范围的记录不覆盖全范围的；写盘的复算报告和其余带摘要的产物里没有校验标签，也不提 `environment`；快照被删时评分的调用次数如实降到 3 |
| 默认 `run` 跑两次（阶段函数和命令行各两次）。镜像删除之前，这个用例拿“只有镜像”和“镜像加真实校验函数”两条分支各跑一次 | 两次的产物都与仓内样例逐字节相同，清单和 `tree_sha256` 相同；盘上比清单多出来的只有 3 份环境记录，它们两次也逐字节相同；命令行两次打印的摘要除耗时外相同，没有旧键 |
| 命令行的 `run`、`freeze`、`score`、`verify` 各跑一次 | 四个子命令的输出都只有 `int2_validator`，值是字面的 `research.ranked_replay.freeze`（INT-4 按字面值比，所以按字面钉住）；输出里没有旧键 `int2_validator_stdout_only`，也没有镜像时代的标签；代码里旧的常量和判据都不在了 |
| 环境记录被删（整个目录、单个文件）、改成说用了另一套校验的标签并写上“已通过、有锚”、写成乱码、目录里多一个文件、目录换成文件、记录换成目录、记录换成指向保管端留存回执的符号链接、目录换成指向 `custodian/` 的符号链接、记录换成留存回执的硬链接 | 十种改法下，评分、带摘要的全范围复算、不带摘要的窄范围复算的退出码（0 / 0 / 4）和整份输出都与没动过时相同；留存回执、两份报告、两份复算报告的字节相同；前五种和硬链接那一种照常重写记录，其余四种不写并报原因；符号链接没有被顺着写，硬链接另一头的留存回执没有被改；样例比对在其中九种改法下照常给出结果（记录是符号链接或硬链接时也是一致；多出来的文件、换成目录后里面的文件报 `unexpected`），`environment` 本身是符号链接的那一种这里不比（清单按 `symlink_rejected` 拒收，在下面清单那一行的用例里断言） |
| 报告被改的运行，环境记录里写上“已通过、有锚” | 复算仍是退出码 3 |
| 运行目录里的记录是更早一次运行写的（用例里给它们打了记号；镜像删除之前靠两种环境的标签不同来认），重跑评分和复算，记录写不成：临时文件写到一半报磁盘已满、改名失败、临时文件建不出来、同名临时文件已被别人占着 | 四种情况下退出码、整份输出、产物字节都与写得成时相同；目录里没有留下本次的临时文件，也没有留下更早的那份记录（`older_record = removed_or_absent`）；别人放的同名文件原样留着，样例比对把它报成 `unexpected`；故障消失后同一个进程重跑，记录照常写出 |
| 同上，但目录里什么都删不掉（替身）；`environment/` 设成只读目录（真实权限位，挡不住写入的平台上跳过）；冻结、评分、复算写产物写到一半中断；`drop_previous` 遇到硬链接、目录、符号链接、目录是符号链接 | 删不掉时旧记录留在原处，输出如实记 `older_record = left_in_place`（临时文件也留下时 `reason` 带 `_temporary_file_left`），结论不变；中断的冻结、评分、复算留下的都是“没有记录”，别的阶段的记录不动；`--no-write` 不动上一次的记录；只删普通文件，链接另一头的文件字节不变 |
| 让 `os.link` 一律报错（模拟做不了硬链接的文件系统），把上一行那条用例再跑一遍 | 没有报错、没有失败；`drop_previous` 遇到硬链接的那一段记成跳过，原因只说硬链接，删普通文件、目录、符号链接的那一段照常做。这一段原先直接调用 `os.link`、没有守卫，做不了硬链接时整条用例是一条报错（`dev` 上就是这样，模型复核时用同样的模拟发现）；现在它单独成段、单独跳过 |
| 评分和两种范围的复算过程中打开来读的每一个文件 | 没有一个在 `environment/` 下（探针同时确认看得到对留存回执和冻结输出的读取）；`envrecord.py` 里没有读文件或列目录的调用；包里别的模块只通过写入（写产物前先删上一次的记录）、清单排除、打印标签这三处碰它 |
| 样例清单这一步：命令行的 `run` 从头到尾、单独算一次清单、单独做一次样例比对时打开来读的每一个文件；再把被排除的四个路径各换成乱码、读不了的文件、留存回执的硬链接、指向留存回执的符号链接、悬空的符号链接、里面有一个文件的目录、不存在；再换成另一头在进不去的目录里的符号链接、另一头名字过长的符号链接，同时在 `environment/` 下放三个各有一个文件的子目录 | `run` 没有打开过 `environment/` 下的任何文件来读；清单打开的恰好是进摘要的 91 个文件；九种情况下四个路径一次都没有被打开；前七种的清单和比对结果与没动过时相同（换成目录的那一种，目录里的文件报 `unexpected`），留存回执的字节不变；后两种情况下三个子目录里的文件都报 `unexpected`，删掉之后清单与仓内样例相同（改用 `os.scandir` 之前，这两种在 3.9.25 下一种漏报、一种抛 `OSError`，已试）；`environment` 本身换成符号链接时清单以 `symlink_rejected` 拒收，带摘要的复算仍是退出码 0。把跳过改回“读完再丢”，这个用例和上面十种改法的用例都不通过（已试） |
| `verify` 的退出码：参数可选；`ok` 与 `anchored` 的四种组合；两种范围 × 带不带发布摘要，外加写盘的一种；冻结摘要给错（全零、别的摘要、空串、大写）；报告被改的运行 | 0 只在 `ok` 和 `anchored` 都为真时给；不带冻结摘要一律是 4（`ok = true`、`anchored = false`、结论是目录内自洽），带对了是 0，给错是 3；被改的运行带不带摘要都是 3 |

冻结绑定另有测试：没有留存回执不能评分（`held_freeze_receipt_missing`）、留存回执损坏（`held_freeze_receipt_invalid`）、报告或逐名次评分报告被改并重算摘要（`recompute_mismatch`、`blind_verify_failed`）、评分的 `run_id` 不带留存回执摘要（`score_not_bound_to_freeze`）、冻结后改工作副本（`arm_output_changed_after_freeze`，分数不变）。

### 10.1 其余检测代码

上面几张表和第 4 节按验收场景列代码，不是全部。包里其余会出现的代码列在这里；这几处合起来是全部，`test_every_detection_code_is_listed_in_the_doc` 扫描包源码逐个核对。除注明的之外，每个代码都有用例触发。

| 代码 | 在哪一步、什么情况 |
| --- | --- |
| `out_dir_not_empty` | 发布：运行目录不是新的或空的（直接调用阶段函数时；命令行先由 `usage_out_dir_not_empty` 挡下） |
| `run_requires_synthetic` | 一条命令的 `run`：母版不是合成题集 |
| `paid_run_not_authorized`、`run_config_schema` | 发布、冻结、评分：运行配置的 `paid_model_calls` 不是 `false`；运行配置的键或取值不合规 |
| `status_label_mismatch` | 发布：合成题集的运行配置没有标 `synthetic_offline_only`；冻结（拒收）、评分（该组 `tampered`）：一组输出的 `status` 不等于发布回执里的 |
| `release_policy_schema` | 发布、评分、复算：发布策略不是本层产出的那种 |
| `anon_key_invalid` | 评分、复算：`custodian/anon_key.json` 缺键、密钥不是 64 位十六进制、`key_kind` 写的是演示密钥但密钥不是 |
| `anon_id_collision` | 发布：两道题得到同一个匿名题号（用例里把派生函数换成常数才走到） |
| `sealed_bundle_mismatch` | 评分、复算：封存包对不上它的承诺 |
| `anon_map_mismatch` | 复算：`custodian/anon_map.json` 不是密钥和封存包给出的那一份 |
| `public_missing_file`、`public_unexpected_file` | 冻结：`public/` 少了或多了文件 |
| `release_digest_mismatch`、`arm_pack_digest_mismatch` | 冻结：`release.json` 对不上自己的摘要；`arm_pack.json` 不是发布回执点名的那一份 |
| `arm_output_missing`、`arm_output_unreadable` | 冻结：一组没有 `arm_output.json`；有但不是合法 JSON |
| `arm_output_not_encodable` | 冻结（拒收）或评分（该组 `tampered`）：一行里有编不成 UTF-8 的文本 |
| `status_reason_inconsistent` | 冻结（拒收）、评分（该组 `tampered`）：作答了的行带着自报的原因 `status_reason`（第 5 节）。原因不是字符串、是空白、超过 1024 字节时是 `arm_output_schema` |
| `status_reason_changed_after_freeze` | 评分、复算：一题自报的原因在冻结后被改、被去掉，或冻结时没有而后来加上；该题 `tampered`。逐题代码，写作 `代码: 组/匿名题号` |
| `file_unreadable`、`not_serializable` | 任何一步读文件失败时的默认代码；要逐字节比对的文档里有 NaN |
| `directory_unreadable` | 任何一步列目录失败（`tree_files`）：运行目录里某一层目录列不出来，例如权限位全清。不当作里面没有文件。清单、冻结直接拒收；评分时出在冻结目录里，该组整组 `tampered`；全范围复算时出在三组输入、输出或 `public/` 里，记为一条问题 |
| `freeze_receipt_schema`、`freeze_receipt_digest_mismatch` | 评分、复算：留存回执形状不对（包括一条拒收条目不合规：代码不是检测代码的写法、组名不符、文件清单与 `evidence_copied` 对不上、清单摘要对不上清单、带着拒收条目不该有的键）、自摘要对不上。它们出现在 `held_freeze_receipt_invalid` 的细节里 |
| `arm_rejected_at_freeze` | 冻结（`--record-arm-rejections`）：有一组没过冻结前的检查，已记进回执；这是 `freeze` 输出里的 `error_code`。评分、复算：留存回执里记着这一组被拒收，它不判分；同时另有一条以拒收代码开头的问题（例如 `budget_exceeded: A`） |
| `rejection_evidence_changed_after_freeze` | 评分、复算：被拒收那一组的冻结目录里的文件，不是回执钉住的那份证据（被换、被删、被加；没留证据的目录里多了东西） |
| `freeze_rejection_not_reproduced` | 评分、复算：保管端在留作证据的输出上重做冻结时的检查，做不出回执里记的那个代码。这一组仍然不判分 |
| `frozen_output_unreadable` | 评分：冻结目录里一组的输出读不了，该组整组 `tampered` |
| `item_order_changed`、`item_set_changed_after_freeze` | 评分：重算的冻结记录与留存回执的题序、题集不同。管线里前面的格式检查会先以 `item_order_mismatch`、`item_set_mismatch` 拦下，这两个只在直接调用比对函数的用例里出现 |
| `arm_changed_after_freeze`、`system_id_changed_after_freeze`、`model_version_sha256_changed_after_freeze`、`status_changed_after_freeze`、`release_sha256_changed_after_freeze`、`arm_pack_sha256_changed_after_freeze`、`arm_input_sha256_changed_after_freeze`、`run_config_sha256_changed_after_freeze`、`release_policy_sha256_changed_after_freeze`、`cache_namespace_changed_after_freeze`、`k_changed_after_freeze`、`seed_changed_after_freeze` | 评分：重算的冻结记录有一个组级字段与留存回执不同，该组整组 `tampered`。`status_changed_after_freeze` 另作逐题代码（一题的状态在冻结后被改，候选没动）。组级的这十二个在管线里到不了：取自输出的九个字段（`arm`、`system_id`、`status`、`release_sha256`、`arm_input_sha256`、`run_config_sha256`、`cache_namespace`、`k`、`seed`）冻结后被改时，前面的格式检查先以各自的代码拦下（例如 `k_mismatch`、`arm_label_mismatch`；九个手工逐个试过，没有写成用例）；另外三个不取自输出，由发布回执和运行配置算出。它们只在直接调用比对函数的用例里出现 |
| `output_files_changed_after_freeze` | 评分：逐题内容没变，但该组冻结目录里的文件清单变了（例如往 `cache/` 里加了文件） |
| `blind_tool_rejected` | 评分：pm-blind 的工具拒收了本层投影出的文档，该组整组 `tampered` |
| `frozen_unexpected_file`、`int2_unexpected_file`、`int2_file_rewritten` | 评分、复算：冻结目录里多出来的东西、被重写过字节的快照（9.5） |
| `public_release_mismatch`、`public_release_missing_file`、`public_release_unexpected_file` | 全范围复算：`public/` 与由保管端材料重建的发布不同 |
| `arm_input_unscannable` | 全范围复算：三组输入目录扫不了（目录不在、文件不是 UTF-8）；记为扫不了，不记为没有泄漏 |
| `recompute_missing`、`recompute_unexpected_file` | 复算：重算出的文件盘上没有；`custodian/blind/` 下多出重算结果里没有的文件 |
| `report_unreadable`、`report_freeze_binding_mismatch` | 复算：比对对象 `report/deidentified_report.json` 读不了；它写的冻结摘要不是保管端留存的那一份 |

## 11. 样例包

`research/blind_three_arm/sample/`：

- `run_config.json`：样例运行配置（预算字段名同 #47；`k = 3`，`max_candidates = 4`）。
- `arm_outputs/<组>/`：三组的冻结模拟输出与各自的缓存文件。由 `sim_arms.py` 的规则模拟臂生成：每个模拟臂只读自己的输入目录，用几条字符串规则从题面拼候选，再按呈现位置套用固定的事件脚本（超时、报错、拒答、重试、缺用量、空答）。规则是看过合成母版的作者手写的，目的是让每种结果类别都出现；用量是由题面长度算出的假数。超时、报错、拒答的行各带一条 `status_reason`（A 组两行、B 组一行，C 组没有这样的行），文字形如 `synthetic scripted event: timeout at presentation position 1 (rule-simulated arm, no model was called)`：它说的是脚本排了这个事件，不是哪次真实运行的报错。
- `expected/tree_manifest.json`：默认参数下运行目录的摘要清单，91 个文件。清单里的 `not_in_tree_sha256` 列出不进清单的四个路径（`environment/` 下的环境记录，2.1）和原因；默认运行实际写出其中 3 份，所以盘上是 94 个文件。
- `expected/` 下另有可直接打开看的副本：`public/` 三个文件、`frozen/freeze_receipt.json`、`frozen/int2/`（三份 INT-2 冻结快照和题包视图 `pack.json`）、`report/` 两个文件，以及合成样例的 `custodian/custody_record.json`、`custodian_report.json`、`verify_report.json`。

母版直接用 `benchmarks/blind/examples/synthetic/master.json`，没有复制。发布策略取 `include_unqualified = true`（与 #56 的 demo 相同），为的是让“未定题不可测”这一类出现。

## 12. 威胁模型与查不到的情况

查得到的前提：保管端目录（或至少另行留存的两个摘要）不被攻击者控制。

查不到或没有做的：

1. **冻结之前的一致造假**。一组在冻结前就把别组的内容改写成自己的（字节不同、标签合规），文件检查分辨不出来。这需要各组运行环境的隔离和操作者的证明，本层只能核对标签、模型标识、缓存命名空间和逐字相同的整份重放。具体查不到的有（都已测或已由复核探针确认）：
   - 三组共用一个 `model_id` 时，冻结前把别组的一行原样放进来。能拒收“一行来自别组”，只因为那一行带着别组的 `usage.model_id`；#47 的 `CONFIG` 只有一个 `model_version`，三组共用模型是常见设计，这时这项检查不起作用。
   - `model_id` 不同，但把拷来的行的 `usage.model_id` 改成本组的。
   - 整份重放别组的输出，只改一处（一个空格、一个用量数字）。
   - 本组命名空间下的缓存文件里装着别组的候选。缓存只查格式和命名空间，不查内容来历。
   前三种只要候选内容没改，会在 `cross_arm_overlap` 里留下计数，但那是给复核人看的信号，不是判定；候选内容也被改写过的、以及第四种，连计数都不会有。
2. **`arms/` 之外的缓存**、进程内共享状态、上游模型服务自己的缓存。`arms/` 以内除 `input/`、`output/` 之外的东西会被拒收；运行目录根下或机器上别处的文件，本层不看。
3. **评测方没有发布摘要时**，`public/` 连同三组输入被整体换掉并重锁，冻结阶段发现不了，要到保管端评分才暴露（已测）。
4. **保管端留存的回执也被换掉时**，目录内无从发现，只有冻结时另行留存的 `freeze_receipt_sha256` 能发现（已测）。建议冻结后立刻把这个摘要贴到 issue 或交给第三方。不带这个摘要的 `verify` 因此不报通过：退出码 4，`anchored = false`（第 1 节）。带了摘要时，工具也只知道“调用方给了一个值、对上了”，分辨不了这个值是不是真的在冻结当时另行留存的；一条命令的 `run` 里给的就是本进程刚算出的值（输出里的 `verify_anchor_origin` 写明了这一点）。
5. **时间**。`frozen_at`、`sealed_at` 是调用方给的标签，不是可信时间戳；先后顺序靠摘要绑定证明。这两个标签都在各自摘要的范围之内（沿用 #56 的做法）：`freeze` 不带 `--now` 时写进去的是当时的 UTC 时间，同一批输出冻结两次的 `freeze_receipt_sha256` 因此不同（第 1 节）。
6. **输出侧的答案文本**不扫描（答对的候选会写出答案）。
7. **记忆与外部泄漏**。和 #56 一样，公开语料可能已被模型见过，匿名题号只挡题号层面的线索。合成样例的题面里本来就带序号（例如 `syn_goal_1`），这是母版内容，本层不改题面。
8. **未定题**。发布策略含未定题时，每组的汇总数里有 `item_unqualified` 的计数；脱敏报告逐题不再标出是哪一题（先前的版本逐题给了类别，三组都是 `unmeasurable/item_unqualified` 的那一题就是未定题，再对上 #56 公开承诺里按原题号列出的题目状态，未定题只有一道时就知道了它的原题号）。现在从脱敏报告只知道有几道未定题。正式运行仍建议用 #56 的默认策略（不含未定题）。
9. **#47 的 C 组引用门**（`citation` 必须落在参考材料里，否则不可测）没有接入：#56 的包里没有对应的参考材料集合。C 组在这里只是一个带复核开销的普通组。
10. **泄漏扫描是子串匹配**，沿用 #56 的做法：会漏掉改写过的泄漏（换行、改空白、翻译、拆成几段），也可能在真实运行的自由文本上误报。输出侧对 JSON 文件另按解码后的字符串扫一遍，所以 `\uXXXX` 转义不再能绕过；除此之外的编码（base64、压缩、拆字符）仍然查不到。
11. **用量是自报的**。一组把全部用量写成 0 并声称是实测，本层无从分辨；上限校验也只能对自报的数做。真实运行需要由调度侧而不是被测组来记用量（#40）。所以非模拟运行里的状态 `measured` 只表示“这一组自报了齐全的数”，不表示本层核实过。反过来，`simulated` 这个状态只看 `synthetic_offline_only` 标签：一份输出把标签写成别的，会在冻结时因为与发布回执不符被拒收（`status_label_mismatch`），但发布本身标成什么，本层只按题集的 `split` 核对（第 13 条）。
12. **Top-k 的对冲**（9.6）：不拒收，只计数。
13. **输出的来历**。报告的声明只按题集的 `split` 选：合成题集一律写“规则模拟输出回放”，非合成题集一律写 `sealed_run`。规则模拟臂自己拒绝回答非合成发布，但有人手写一份输出交到非合成发布上，报告里看不出它不是模型产出；反过来，真有模型去答合成题集，报告仍会说没有调用模型。输出文档里没有可核实的来历字段。
14. **带泄漏的组没有自动作废**（第 4 节末）：只标记，不改计数。
15. **INT-2 快照里的保留标记**（9.3）。“不可推出”的候选在快照里是一条结论为保留标记的“陈述”。不读本文的工具会把它当成真陈述；本层只能在自己的冻结入口拒收冒用前缀的真结论，管不了别人怎么读快照。#63 的作者确认了这个标记只在适配层之内有意义、不能交给 E1 的 `score.py`（9.7 第 1 条），但 #63 的代码里没有任何东西拦着别人这样做。
16. **`candidate_id` 可被反查**。它是候选内容的摘要，“不可推出 + 原因代码”这种候选只有几种取值。所以 `frozen/int2/` 和冻结回执与三组输出同级，不是脱敏材料；脱敏报告里不给 `candidate_id`（已测）。先前这里写过“`int2_first_correct` 给出的名次和 `first_correct_rank` 是同一个信息，没有多露”：两者确实是同一个信息，但这个信息本身就不该逐题公开（第 8 节），现在两者都只在保管端报告里。
17. **快照与本层输出不是互相独立的两份证据**。快照由本层输出投影而来，评分读的是输出，不是快照。快照被改会被发现并报出，但它不参与判分。
18. **环境记录被改**（2.1）。`environment/<阶段>.json` 不在任何摘要里，被删、被改都查不出来，本层也不去查。它因此不能当证据用，评分和复算也不读它。要确认结构校验确实被调用过、调用了几次，只有在自己的环境里重跑。它还可能是过期的：新记录写不成、旧记录又删不掉时，旧记录留在重写过的产物旁边，目录里看不出来（2.1 第 5 条）；标签成了常量之后，过期的记录和新的可能一字不差。
19. **脱敏报告的汇总数仍是关于答案的部分信息**（第 8 节）。逐题的对错与名次已经不出保管端，但每组的命中数、类别计数、对冲计数、成对计数都是由答案算出来的。全部命中、零命中、或某个计数只有一题对得上时，能定位到题：仓内样例里 B 组就能这样确定 1 题的答案（已测，没有修掉）。手里有三组输出的一方还能把三组的数放在一起推。本层没有估计这样能推出多少，也没有按接收方分档出报告。封存题集若要再用，汇总数交给谁、何时交，由保管人定。
20. **逐题的状态与用量是各组自报的，不是脱敏处理的产物**。脱敏报告逐题那七项原样取自各组的输出（经计费口径相加）。一组若把别的信息编码进自己的用量数字或状态里，报告会原样带出去；本层不查这个。它们不依赖封存的答案（已测），所以带不出一组自己原本不知道的东西。
21. **冻结时的拒收，保管端只能在留下的证据上重做**（第 3 节第 6、7 步）：
   - 证据留不了的拒收（输出目录带符号链接、列不出来、文件名编不成 UTF-8）保管端重做不了，只能照回执记 `not_possible_evidence_not_copied`。评测方若凭空给一组记这样一条拒收，目录内查不出来；那一组不判分。能发现的只有被拒收的那一组自己、或者手里另有它那份输出的人。
   - 留了证据的拒收，评测方凭空记的会被报成 `freeze_rejection_not_reproduced`，但那一组同样不判分：留存回执里的拒收撤不掉，本层没有“改判为接收”的路径。要纠正只能另起一轮。
   - 被拒收的组留不成证据时，它不参加“整份重放”的比较：另一组的内容与它整份相同也不会被记（默认做法下这种情况整次停下）。
   - 冻结时的检查只在评测方手里做了一次，证据也是评测方拷的。“冻结之前输出被动过”依旧查不到（第 1 条）：评测方先把一组的输出改到超限、再冻结，回执和证据是自洽的，保管端重做得出同一个代码。
   - 拒收是整组的。一行超限，这一组十题全部记 `tampered`，没有“去掉那一行、其余照常评分”的做法（要不要有，由 #40 定）。
22. **自报的原因 `status_reason` 是一组自己写的自由文本**（第 5 节）。本层不核实它说的是不是真的原因：一组可以给一行超时写上任何理由，也可以不写。它不参与任何判断，所以写假话换不来分数；但读保管端报告的人看到的“报错原因”只是这一组的说法。本层能查的只有它是不是字符串、长度、以及泄漏扫描的子串匹配（第 10 条的局限同样适用：改写过的泄漏查不到）。它不进脱敏报告；保管端报告里有原文，拿到保管端报告的人看得到一组写的任何东西。冻结之前被改，和输出的其余部分一样查不到（第 1 条）。
23. **INT-2 的 `freeze` 是唯一的一套结构规则**（9.5）。镜像删除之后，快照合不合规只由 `research.ranked_replay.freeze.validate` 说了算。它若被改得更松（例如什么都接受）而接口自检的小样没碰到那条规则，本层发现不了；镜像在的时候这种情况还有镜像拦着。反过来它若被改得更严而小样没碰到：冻结时本层分辨不了，三组的快照都被拒收（`int2_snapshot_invalid`，默认整次停下；带 `--record-arm-rejections` 时会把三组都记成冻结时被拒收）。评分和复算时，留存回执对上了另行留存的摘要就以 `int2_interface_drift` 停下（9.4）；**没有给摘要时仍然算到各组头上**，三组在脱敏报告里是 `tampered`，只有保管端报告的原文里有一句提示。本层自己组行的写法变了也是同一个结局，除非变动碰到了小样（那就在自检处停下）。小样只有 5 行，核对的是：本层还组得出钉住的那几行，钉住的外形还组装得出来、还被接受，题包摘要对不上的还被拒收。另外，“留存回执对上了摘要”只说明调用方给了一个对得上的值（第 13 节）；回执若不是本工具的 `freeze` 做的而摘要又是照它算的，这里会把一份坏回执报成接口变了，细节里写着这种可能，什么也不评。

## 13. 未过项与未做的事

- **没有真实三组运行**。没有调用任何模型，没有真实用量，也没有预算授权（#40）。样例里的用量是假数，Top-1 / Top-k 不代表任何能力。
- **正式 30 题未封存**（#36 仍开着）。本层只在合成题集上跑过；非合成题集只测了拒绝路径（演示密钥、Git 工作树）。
- **与 INT-2 的对接只到冻结格式和绑定为止**。对接钉在 #63 合入 dev 的提交 `8e16c9b`；那个包以后再改，本层只靠接口自检发现一部分（第 12 节第 23 条）。#63 的判分只对合成 E1 蕴含图有定义，本层的桥接题用不上：判定是 #56 的文本比对，没有内核核验，没有“核验未决”，没有简单基线，没有 U/S 实验。Top-1 / Top-k 的汇总仍是本层暂定的，暂定的 Top-k 规则可以被对冲，本层只把受影响的命中数单独列出，没有修规则。
- **“不可推出”在 #63 的格式里没有位置**，本层用保留标记占位（9.3）。#63 的作者已答复：不加判定字段，这个做法留在适配层之内可以（9.7 第 1 条）。所以这一处不会由 #63 补上，负例在它的格式和判分下仍然答不对。
- **9.7 的 13 个问题里有 8 条没有答复**（第 4 到 10 条、第 12 条）。有答复的 5 条里，第 2、3 条各有一部分答复没有说到，第 1 条没有提到第二个保留标记；这些都在 9.7 里标着，仍然开着。
- **桥接题的 Top-k 规则没有定稿**。答复允许暂用现在的规则，正式规则要在题集封存（#36）之前确认；本层手里没有这份确认，9.8 第 3 条没有做。
- **`status_reason` 放在哪、多长，是本层定的**。答复只说报错行要留着原来的报错原因，没有说格式。本层把它放在三组输出里（可选、上限 1024 字节、只进保管端报告）；这个安排没有经 #60 的贡献者确认。真实运行里由谁来写这条原因（被测组自己，还是调度侧）也没有定，现在是各组自报（第 12 节第 22 条）。
- **预期摘要不是必填，这一点与 #63 不同，是有意的**（第 1 节）。`--expected-freeze-sha256` 保持可选：不给时 `verify` 退出码 4、`anchored = false`，不报通过；`score` 照常评分并在输出里记 `not_supplied`。没有做到的是：给了的时候，工具也只知道调用方给了一个对得上的值，核实不了它是不是在冻结当时另行留存的。一条命令的 `run` 里用的是同一个进程刚算出的值（输出里 `verify_anchor_origin = same_process_one_command_run`），仓内样例的 `verify_report.json` 因此写着 `anchored = true`，那只说明核对这条线是通的。
- **INT-2 的结构校验调用了几次，只有一份自报的记录**。`environment/<阶段>.json` 没有摘要保护；放进摘要也不会让它变得可信（2.1 第 1 条）。它解决的是“只拿到运行目录的人看不到这一项”，解决不了“这一项是不是真的”（第 12 节第 18 条）。它也不带时间和运行标识：阶段会先删掉自己上一次的记录再重写产物，但目录不可写时删不掉，这时旧记录会留在新产物旁边，只有标准输出里的 `older_record = left_in_place` 提示这一点（2.1 第 5 条）。
- **INT-4（#62）的装配工具已经对齐，但对齐的提交和本单的提交一样，还没有合入 dev**。`dev@84fbd75` 上的 INT-4 在 INT-2 在场时要求标签等于旧的字面值 `research.ranked_replay.freeze+local_mirror`，把旧键 `int2_validator_stdout_only` 当作备用的读法，门控清单里列着已经删掉的对照用例，清单文档里引的是旧的冻结回执、报告和目录树摘要。本单删了旧键、改了标签，没有改它的代码；只看本单的提交（到 `0d5ed97` 为止）时，全量单测里 `tests/test_int4_assembly.py` 有 2 条用例不过（2026-12-25 实测：`RealStepTests.test_real_int3_run_and_custody_verify`，装配步骤 `int3.run` 报 `expectation_mismatch:int2_validator`；`StatusSemanticsTests.test_gated_catalogue_lists_the_inferred_six_plus_one_and_its_ids_exist`，门控清单点名的用例已经不存在）。#62 在同一个集成分支上的提交 `6847343`（工具 `0.9.0`）做了对齐：标签按新的字面值钉住，不再读旧键，那两条 INT-3 用例从门控清单里拿掉，清单文档改引现在的摘要（冻结回执 `92eede02…`、报告 `67d8dba1…`、目录树 `95f61ff2…`，全文在第 1 节的表里）。对齐之后这 2 条不再失败。两个模块的改动要一起合入：只合本单而不合 `6847343`，`dev` 上 INT-4 的那 2 条会失败。
- **结构规则现在只有 INT-2 的那一套，没有第二套对照**（第 12 节第 23 条）。镜像在的时候，镜像与真实校验函数的一致性核对过（58 种篡改 × 三组，最后一次是 2026-12-25 删镜像之前，在 dev 的代码上）；镜像删除之后，这张表直接对着真实校验函数守着，但表里没有的规则变化，本层查不出来。
- **上一版冻结的运行目录不能用这一版复算，而且报出来的样子和“绑定被人改过”一模一样**。留存回执里钉的接口提交和逐题条目的键都变了；用现在的代码评分、复算，三组各报 `int2_binding_mismatch`（第 1 节；复算时后面还跟着同一处差别带出来的 `recompute_mismatch`、`recompute_unexpected_file`），退出码 3，脱敏报告里三组都是 `tampered`。说白了：三组什么都没做错，只是工具版本不兼容，公开的标签却是“被篡改”。问题清单里没有任何一条能把“回执钉的是另一个接口提交”和“回执里的绑定被单独改过”分开；能看出来的线索只有两条，都要人自己去看：三组同时报同一个代码，以及留存回执里 `int2_binding.interface_pin` 写的提交不是 `8e16c9b`。本层没有做跨版本的兼容，也没有为这种情况另设代码（那会改现有的检测代码和已有用例守着的行为）；那样的目录要用当时的代码复算。
- **混组只查得到一部分**。冻结之后的换组、对调、改动都能对着保管端留存的回执查出来。冻结之前，查得到的只有标签不符、模型标识不符、别组命名空间的缓存、两组逐字节相同的文件和逐字相同的整份重放；三组共用模型时的单行混入、改过一处的重放都查不到（第 12 节第 1 条）。验收里“混组”一项因此只能算部分满足。
- **泄漏检查查不到改写过的泄漏**，带泄漏的组也没有自动作废（第 12 节第 10、14 条）。
- **用量是自报的**，本层核对不了（第 12 节第 11 条）。
- **角色隔离只在目录层面**。单机一条命令里，评测方阶段会把回执写进 `custodian/`，保管端阶段与评测方阶段由同一个进程执行。独立保管人、独立评测方和独立复跑者需要另外安排（#62）。
- **复算不是另一套实现**。保管端复算与评分走同一个函数 `scoring.derive_scores`，独立的是输入（只用保管端材料和冻结产物）和执行时点，不是代码。第二条路径只有 pm-blind 自带的 `verify_run`，它覆盖逐名次的评分文档，不覆盖本层的汇总、计费和脱敏报告。
- **超限处理**按 #47 拒收整组的输出，没有“截断”或“记超时”的路径。默认整次停下；`freeze --record-arm-rejections` 时其余的组照常冻结、评分，被拒收的组连同代码记在回执里（第 3 节第 6 步）。默认值没有改成记录：三组里少一组的一轮还算不算数，要由人定，不由工具默认。
- **冻结前的检查不是都能记到一组头上**。`public/`、`arms/` 的布局、三组输入、发布摘要、INT-2 接口这几项没过时仍然整次停下，什么都不冻结（第 3 节第 6 步）。这时恢复的办法是把这一轮作废重来，工具不记录作废这件事。
- **脱敏报告不是“无论怎么算都得不到答案信息”的材料**。逐题的对错与名次已经移到保管端报告；汇总数仍然带着关于答案的部分信息，极端情形下能定位到题（第 8 节、第 12 节第 19 条）。验收里“脱敏三组报告”一项因此按这个范围算：没有答案字段、题型、子类、原题号、逐题对错与名次，不是没有任何信息。
- **样例里没有一个实测的用量**。两份报告里合成运行的用量状态是 `simulated` 或 `not_measured`，没有 `measured`（第 6 节）。没有改到的是三组输出格式和 pm-blind 作答格式：那里只有 `tokens_used`、`duration_ms` 这些字段，模拟的数也填在里面，靠文档的 `synthetic_offline_only` 标签区分。非模拟运行里的 `measured` 是各组自报，本层核对不了（第 12 节第 11 条）。
- **这个分支的这一版在 Windows 上未实测**。代码没有调用外部命令，路径统一用 POSIX 相对路径，输出统一 LF；符号链接、硬链接、权限位的用例在做不了这些事时跳过并说明原因。本次只在 Linux x86_64 上跑过（Python 3.13.18 和系统自带的 3.9.25：本模块的 139 个用例在两个版本下都是全部通过、没有跳过）。`dev` 上的这份测试文件由另一位贡献者在 Windows 上随全量单测跑过两遍，都是 issue #62 上的自报，本单没有核对：`dev@92fc235` 上一条用例清理目录时报错（`test_sample_manifest_skips_the_records_without_opening_them`，`PermissionError: [WinError 5]`），`dev` 上的 `2dafc3e` 改了那条用例的清理，本分支保留着那处修改；`dev@97631da` 上全量单测失败 0、报错 0，跳过 20 次（评论里说是本机没有符号链接、POSIX、权限位这几项条件；其中几次落在本模块的用例上，评论没有分开写）。本分支在那之后又改了这份测试文件，改过的这一版没有人在 Windows 上跑过。
- **#47 的 `not_measured` A/B 兼容回执**（`ab_compare`）没有接入；它只有两组。
- **KB 没有新增分片**：本单不产生数学结论。

## 14. 自检

见 PR 正文的“验证”一节：runner-v1 干跑、`validate_kb.py --git-base origin/dev`、全量单测（带二进制与不带二进制各一次）。
