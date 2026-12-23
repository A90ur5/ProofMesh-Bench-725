# INT-3（#61）：#56 盲测包与 #47 三组运行回执的适配

把 #56 的盲测包（封存、发布、冻结、评分、复算）和 #47 的三组运行回执（预算、用量、三组汇总）接起来。
代码在 `research/blind_three_arm/`，只新增文件；`benchmarks/blind/`、`research/three_arm_replay.py`、`bench.json` 与跨仓契约都没有改。

- 基线：`dev@dfa9ed819b91b8567f8be91d4dff19b374e3507e`。
- 范围：只做适配。封存、发布、泄漏检查、冻结、判分、复算调用 `benchmarks/blind/blindlib`；上限校验、三组汇总和成对计数调用 `research/three_arm_replay.py`。
- 本单新增的东西：匿名题号、三份隔离输入、有序输出的冻结回执、计费口径、脱敏报告，以及保管端对这些新增部分的复算。
- 仓内样例是 #56 的 10 道合成题加规则模拟臂的冻结输出，标记为 `synthetic_offline_only`。没有调用任何模型，样例数字不代表任何模型或系统的能力。
- INT-2（#60）由他人认领，接口尚未公布。凡属 INT-2 的口径都收在 `int2_standin.py` 一个模块里，是暂定的替身，见第 9 节。

## 1. 复跑

在仓库根目录执行。只用 Python 标准库（本次在 Linux、Python 3.13.18 上跑过），不需要 Lean、Rust 二进制、网络或密钥。Windows 上把 `python3` 换成 `python`。

```sh
# 一条命令：发布 → 三份隔离输入 → 导入三组有序输出 → 冻结 → 评分 → 保管端复算
python3 -m research.blind_three_arm.cli run --out-dir /tmp/int3-run

# 保管端复算：输入只用 custodian/ 与 frozen/，比对对象是 report/；可带冻结时、发布时另行留存的摘要
python3 -m research.blind_three_arm.cli verify --run-dir /tmp/int3-run --custody-only --no-write \
  --expected-freeze-sha256 ad96004adde4e7b07e8fa2b726ef22cd4f8404cc656a53f2f71a3a4deb2a1b20 \
  --expected-release-sha256 70849a26e20e20b52ee602d013302ede0421b4b7b004da7d9a551c581fbb5528

# 测试
python3 -m unittest tests.test_int3_blind_three_arm -v
```

`run` 的输出目录必须是新的或空的。默认参数下，它打印的摘要应当是：

| 字段 | 值 |
| --- | --- |
| `ok` / `verify_ok` / `matches_committed_sample` | `true` |
| `tree_sha256`（整棵运行目录 90 个文件） | `fbaa49f2e2beb9afc1cdc6e0577cc6839b69db437dd7e453a4946c544eb8945c` |
| `release_sha256` | `70849a26e20e20b52ee602d013302ede0421b4b7b004da7d9a551c581fbb5528` |
| `freeze_receipt_sha256` | `ad96004adde4e7b07e8fa2b726ef22cd4f8404cc656a53f2f71a3a4deb2a1b20` |
| `report_sha256` | `4c6afecc228ff0fc1087a79bdb8e30e18349c48942352a0c8ecf9808ea99db2f` |

退出码：

| 退出码 | 含义 | `error_code` |
| --- | --- | --- |
| 0 | 通过 | 无 |
| 1 | 命令没有开始做事就被挡下：本入口的预检（运行目录或输入文件不存在、输出目录非空、开关搭配不对），或 pm-blind 工具拒收了输入（母版不合规、时间标签格式不对） | `usage_run_dir_missing`、`usage_input_file_missing`、`usage_out_dir_not_empty`、`usage_needs_simulate`；`blind_error` |
| 2 | 参数写错（argparse 自己的退出码） | 无 JSON 输出 |
| 3 | 本层拒收或完整性未过：任何带检测代码的拒收、被判 `tampered`、复算不一致 | 第 10 节的检测代码；读到形状不对的文档时是 `malformed_document` |

退出码 3 不等于“有人篡改”：例如运行目录在、但里面缺 `public/`，也是 3（`directory_missing`）。具体原因看 `error_code`。
耗时只打印在标准输出的 `elapsed_ms_stdout_only` 里，不进入任何文件和摘要。

`verify --custody-only` 不带 `--no-write` 时，会把结果写到 `custodian/verify_report_custody_only.json` 和 `report/verify_summary_custody_only.json`，不覆盖全范围复算的两份报告；但运行目录会多出这两个文件，与仓内样例的清单不再逐文件相同。上面的命令因此带了 `--no-write`。

中途失败的 `run` 或 `publish` 不清理已经写出的文件，留着供排查；修好之后换一个新目录重跑。发布因泄漏被拒时，目录里只有一份 `custodian/leak_report.json`（第 3 节第 2 步），同样要换新目录。

真实运行时三组作答发生在发布与冻结之间，所以各阶段另有子命令：

```sh
python3 -m research.blind_three_arm.cli publish --run-dir DIR --master master.json --run-config run_config.json [--include-unqualified] [--demo]
#   …三组各自只读 DIR/arms/<组>/input/，把结果写到 DIR/arms/<组>/output/ …
python3 -m research.blind_three_arm.cli freeze  --run-dir DIR --expected-release-sha256 <保管端告知的发布摘要>
python3 -m research.blind_three_arm.cli score   --run-dir DIR
python3 -m research.blind_three_arm.cli verify  --run-dir DIR --expected-freeze-sha256 <冻结时留存的摘要>
```

`publish` 默认生成随机盐和随机匿名密钥，所以两次发布的摘要不同；`--demo` 改用公开的演示盐与演示密钥，只允许合成题集。

其它开关：`run --simulate` 不导入仓内冻结输出，改让规则模拟臂读各自的输入现场生成（改了发布策略或运行配置时用，例如 `run --simulate --exclude-unqualified`；不带 `--simulate` 也不带 `--arm-outputs` 就改这两项，预检直接以退出码 1 挡下）；规则模拟臂只回答合成发布，在别的发布上报 `simulation_forbidden`；`refresh-sample` 是维护入口，用来重新生成仓内样例。

## 2. 目录与角色

一次运行是一棵目录树，按角色分目录。单机上它们在同一棵树里，隔离体现为“每个阶段不读别人的目录”；真实运行时它们在不同机器上。

| 目录 | 谁持有 | 内容 |
| --- | --- | --- |
| `custodian/` | 保管端 | `sealed_bundle.json`、`commitment.json`、`public_pack.json`（#56 的三件产物，带原题号）；`anon_key.json`、`anon_map.json`；`release_policy.json`、`run_config.json`、`custody_record.json`；`leak_report.json`；`freeze_receipt.json`（留存副本）；`blind/<组>/rank<r>/`（逐名次的 pm-blind 作答、冻结回执、评分报告、复算报告）；`custodian_report.json`、`verify_report.json`（`--custody-only` 的结果另写 `verify_report_custody_only.json`） |
| `public/` | 公开 | `arm_pack.json`（匿名题号的可见包）、`run_config.json`、`release.json`（发布回执） |
| `arms/<组>/input/` | 各组 | `public/` 的逐字节副本，三组相同 |
| `arms/<组>/output/` | 各组 | `arm_output.json`，可选 `cache/`。`arms/` 下只能有三个组目录，组目录下只能有 `input/` 和 `output/` |
| `frozen/` | 评测方 | `arms/<组>/`（三组输出的冻结副本）、`int2/<组>.json`（INT-2 替身结果）、`freeze_receipt.json` |
| `report/` | 公开 | `deidentified_report.json`（脱敏三组报告）、`verify_summary.json`（复算结论，只含检测代码） |

各阶段读写：

| 阶段 | 角色 | 读 | 写 |
| --- | --- | --- | --- |
| `publish` | 保管端 | 母版、运行配置 | `custodian/`、`public/`、`arms/<组>/input/`（泄漏检查先过，才写后两处） |
| 三组作答 | 各组 | 仅 `arms/<组>/input/` | `arms/<组>/output/` |
| `freeze` | 评测方 | `public/`、`arms/` | `frozen/`；把回执交存为 `custodian/freeze_receipt.json` |
| `score` | 保管端 | `custodian/`、`frozen/` | `custodian/blind/`、`custodian/custodian_report.json`、`report/deidentified_report.json` |
| `verify` | 保管端 | 输入：`custodian/`、`frozen/`；比对对象：`report/deidentified_report.json`（必须在）；默认另核对 `public/`、`arms/` | `custodian/verify_report.json`、`report/verify_summary.json`；`--custody-only` 时文件名带 `_custody_only` |

#56 的 `commitment.json` 按设计是公开文档，但它按原题号列出每题状态，所以这里不交给三组；公开侧只带它的两个摘要（集合承诺、顺序承诺）。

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
   匿名题号及其顺序、逐条候选摘要（有序）、用量摘要、`k`、`seed`、模型与版本摘要、`run_config_sha256`、`arm_pack_sha256`、发布策略及其摘要、`release_sha256`、缓存命名空间、输出目录文件清单、`int2_binding`。
   回执写两份：评测方一份，保管端留存一份。一轮只能冻结一次（`already_frozen`、`freeze_already_deposited`）。
7. **评分**（保管端）：先按留存回执逐项核对冻结目录里的输出，不一致的题或组记 `tampered`；再对冻结目录重做一遍跨组缓存隔离检查（保管端不假定评测方做过），违反的组整组记 `tampered`。然后把每组“名次 r 的候选”投影成一份严格符合 `response.schema.json` 的 pm-blind 作答文件（题号换回原题号），依次调用 `freeze_responses`、`score_run`、`verify_run`。r 从 1 到 `max_candidates`。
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

键是封闭的，多一个或少一个都拒收（`arm_output_schema`、`candidate_schema`、`usage_schema`）。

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
    }
  ]
}
```

- `items` 必须恰好覆盖已发布的匿名题号，顺序与可见包相同。一题一行；没产出也要出行，状态写 `timeout`、`error` 或 `refused`。
- `candidates` 有序，最多 `max_candidates` 条；每条的四个键与 #56 作答同名，并借 `response.schema.json` 校验。非 `answered` 的行不得带候选。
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
- 组合计：只要有一行未实测，`billed_tokens_total`（或 `billed_ms_total`）就是 `null`，状态 `not_measured`；另列“已实测小计”、各类开销的小计、未实测行数。一项实测值都没有的小计是 `null`，不写 0。估算值单列在 `tokens_estimated_separate`，不与实测相加。
- 尝试次数同一规则：有一行不知道（整个 `usage` 缺失），`attempts_total` 就是 `null`，`attempts_measurement_status = not_measured`，另列 `attempts_measured_subtotal` 和 `rows_attempts_not_measured`；`retried_rows_measured` 只数已知尝试次数的行。
- 超时、报错、拒答的行照常计费。被重试的尝试计在 `retry_*` 里；重试只增加用量，一题仍只有一行、一个结果，不会多出一次命中。`attempts == 1` 却报了重试用量会被拒收（`usage_inconsistent`）。
- 上限校验调用 `three_arm_replay.validate_budgets`，四个上限字段与 #47 的 `CONFIG` 同名。喂给它的是每行的已知下界：下界超限即确定超限（`budget_exceeded`，带原函数的报错文本）；下界未超但存在未实测行时，`cap_check` 是 `not_measured`，不是 `within_caps`。正好等于上限允许。
- 一行里任何一项未实测（token 或耗时，模型用量或开销），整行按未实测处理：进入 pm-blind 的 `usage.tokens_used` 填 `null`，pm-blind 据此把该题判为 `unmeasurable/missing_usage` 并保留内容判定，本层照搬，不计入命中。整行都实测时，填的是 `billed_tokens`（含开销）。
  - 这样定的原因：pm-blind 只凭 `tokens_used` 判断有没有实测用量，而单题上限同时管 token 和耗时。只缺耗时的行证明不了在耗时上限之内；如果它照样算命中，不报耗时就能绕开耗时上限。
  - 已实测的那部分数字不丢：逐行的 `billed_tokens` / `billed_ms` 和组的已实测小计照常给出。
- 超限的输出在冻结阶段被整份拒收。真实运行里超限的行该拒收、截断还是记超时，要由 #40 定；这里先按 #47 的做法拒收。

## 7. 字段映射

### 7.1 逐行

| #47 三组行（`outputs.json` / 报告行） | 本层三组输出 / 输入 | #56 pm-blind | INT-2 绑定（替身） |
| --- | --- | --- | --- |
| `case_id` | `anon_id`（匿名题号） | `item_id`（原题号，只在保管端的投影里） | `items[].anon_id` |
| `arm` | `arm`，另有 `system_id`、`model_id` | 无组字段：每组每名次一份作答文件，`system_id` = 该组的 `system_id`，`run_id` 带组、名次和冻结摘要 | 每组一份结果，`arm` |
| `answer = solve` | `status = answered`，候选 `verdict = derivable` + `bridge` | `status`、`verdict`、`bridge.premises[]`、`bridge.conclusion` | `candidates[].statement.{premises,conclusion}`、`verdict` |
| `answer = reject` | 候选 `verdict = not_derivable` + `reason_code` | `verdict`、`reason_code` | `candidates[].reason_code` |
| `answer = abstain` | `status = refused` | `status = refused` | 候选为空 |
| `answer = timeout` / `error` | `status = timeout` / `error` | 同名 | 候选为空 |
| `answer = unmeasurable` | 无对应输入值；不可测由评分得出 | `verdict = unmeasurable` + `unmeasurable_reason` | 无 |
| 无（一题一个答案） | `candidates[]` 的次序即名次 | 无名次字段：名次 r 投影成第 r 份作答文件 | `candidates[].rank` |
| 无 | 文档级 `k`、`seed` | 无 | `k`、`seed` |
| `tokens`（含开销的总数） | `usage.tokens_used` + 三项 token 开销 = `billed_tokens` | `usage.tokens_used` = `billed_tokens`；整行只要有一项未实测就填 `null` | 不绑定用量 |
| `duration_ms`（含开销的总数） | `usage.duration_ms` + 三项耗时开销 = `billed_ms` | `usage.duration_ms` = `billed_ms` | 不绑定用量 |
| `scheduler_retry_tokens`（总数内的子集） | `overhead.scheduler_tokens + overhead.retry_tokens` | 无位置 | 无 |
| `review_ms`（总数内的子集） | `overhead.review_ms` | 无位置 | 无 |
| 无 | `overhead.review_tokens`、`scheduler_ms`、`retry_ms`、`attempts` | 无位置 | 无 |
| 无 | `usage.tokens_estimated` | `usage.tokens_estimated` | 无 |
| `CONFIG.model_version`（全局一个） | `run_config.arms.<组>.{system_id, model_id}` | `usage.model_id` | `model_version_sha256` |
| `citation`（仅 C 组） | 无对应字段，见第 12 节 | 无 | 无 |

### 7.2 配置与数据集绑定

| #47 | 本层 | #56 |
| --- | --- | --- |
| `per_case_token_cap`、`per_case_time_cap_ms`、`total_arm_token_cap`、`total_arm_time_cap_ms`、`parallelism`、`seed` | `run_config.json` 同名字段，另加 `k`、`max_candidates`、`arms`、`paid_model_calls`（必须为 `false`） | 无预算字段 |
| `dataset_sha256`（四个文件的清单摘要） | `release_sha256`（发布回执）与 `arm_pack_sha256` | `pack_sha256`（只在保管端）、`set_commitment_sha256` |
| `questions.json` 的 `prompt` | `arm_pack.items[].task`（`question`、`goal`、`context`） | 可见题的 `task`，原样 |
| `labels.json`（与题目同目录） | 不存在：真值只在 `custodian/sealed_bundle.json` | 封存包 |
| `cache_id`（字面标签） | `cache_namespace`，由运行配置摘要与组标签派生并核对 | 无 |
| `manifest.json` + `--expected-manifest-sha256` | `release.json` + `--expected-release-sha256`；`freeze_receipt.json` + `--expected-freeze-sha256` | `frozen.json` |

### 7.3 语义差异与处理

| 差异 | #47 | #56 | 本层怎么处理 |
| --- | --- | --- | --- |
| 超时、报错是否留在分母 | 留，记 0 分 | 记 `unmeasurable`，不进 `correct_rate_measurable` 的分母 | 主报用固定分母（已发布题数），超时、报错各自单列，都不算命中，都留在固定分母里：全部超时的一组 `rate_fixed = 0.0`。另并列给出两种分母下的比率：`*_blind_measurable`（#56 口径）与 `*_three_arm_observed`（#47 口径，只排除不可测） |
| #47 的比率、差值、置信区间 | `summarize` 的 `success_rate`、`wilson95`，`paired` 的 `difference`，分母是“观察到的行” | 无 | 进脱敏报告时标明 `denominator_rule` 和状态；`synthetic_offline_only` 下只留计数，这三项不出现（`rates_and_intervals = omitted_for_synthetic_offline_only`） |
| 缺用量 | 整包拒收 | `unmeasurable/missing_usage`，保留内容判定；只看 `tokens_used` | 不拒收：行与组合计记 `not_measured`（`null`）；评分按 #56，内容本来对的题单列计数 `content_correct_at_rank1_but_unmeasured`，不计入命中。比 #56 多一条：只缺耗时或某项开销的行也算缺用量（第 6 节） |
| 判定词表 | `valid_solution`、`false_accept`、`wrong_rejection`、`refusal`、`timeout`、`error`、`unmeasurable` | `correct`、`missing_premise`、`false_accept`、`wrong`、`refused`、`tampered`、`unmeasurable` | 本层类别 `hit`、`zero_hit`、`refused`、`timeout`、`error`、`unmeasurable`、`tampered`，互斥。给 #47 的 `summarize` / `paired` 用时：`hit → valid_solution`；`zero_hit` 按名次 1 的 pm-blind 判定分成 `false_accept`、`wrong_rejection` 或扩展值 `invalid_solution`（#47 没有“给了解但不对”）；`tampered` 是扩展值，留在分母 |
| 拒答 | 留在分母 | 留在可测分母 | 单列，留在三种分母里 |
| 未定题（`unqualified`） | 无此概念 | `unmeasurable/item_unqualified` | 照搬；是否发布由发布策略决定 |
| 可见包被换 | 靠清单摘要 | 每行 `tampered/pack_mismatch` | 照搬 #56 的逐行判定 |
| 冻结后改动 | 靠整份重建比对 | 逐题 `tampered` | 候选次序、候选内容、状态、用量改动逐题记 `tampered`；组级字段改动或换组，整组记 `tampered` |
| 核验未决 | 无 | 无 | 替身的判定是记号级文本比对，没有未决状态：`verification_unresolved.count = null`，`status = not_applicable_in_standin`。这一项等 #60 |

## 8. 脱敏三组报告

`report/deidentified_report.json` 只含匿名题号和汇总数：

- `bindings`：`release_sha256`、发布策略及其摘要、集合承诺与顺序承诺、映射承诺、`arm_pack_sha256`、`arm_input_sha256`、`run_config_sha256`、`freeze_receipt_sha256`、`frozen_at`。
- 每组：`top1`（主报）与 `topk`（固定 k，辅报），各含命中数、固定分母、七类结果计数、不可测原因计数、三种分母下的比率；`topk` 另有两个对冲计数（见第 9 节）；`answer_selected_diagnostic`（看过答案后在全部已冻结候选里挑对的那条，标明仅诊断、不计成绩）；名次 1 的 pm-blind 判定计数（误收数在这里，只给汇总）；`output_leak`（该组冻结产出的泄漏标记与类别计数）；计费合计与各项小计；`arm_freeze_sha256`、`int2_binding`；#47 的 `summarize` 输出（模拟回放下只留计数）。
- `three_arm_paired_top1`：#47 的 `paired` 输出（成对计数；模拟回放下不给差值）。
- `release_leak_check`：由保管端材料重建的三组输入有没有泄漏，按类别计数。
- `cross_arm_overlap`：每一对组有序候选相同的题数（第 4 节），只供复核，不影响 `integrity_ok`。
- `integrity_issues`：只有 `检测代码`、`检测代码: 组`、`检测代码: 组/匿名题号` 或 `检测代码: 组/rank<r>` 四种写法。完整文本可能带一组自己起的文件名或它写在输出里的字符串，只留在保管端报告和命令的标准输出里。
- 逐题：每组的状态、Top-1 与 Top-k 类别、原因、首个正确名次、计费数字与测量状态。对冲计数不给逐题（误收只会发生在负例上，逐题标出来等于公开题型）。
- `rate_fixed = 命中数 / 固定分母`。超时、报错、拒答、`tampered` 都是观察到的结果，按非命中留在分母里，全错或全部超时都记 0.0。只有一题结果都没观察到（全部不可测）时记 `null`（`not_measured`）。分母不随删题、超时、拒答而变。

报告里没有答案、题型、子类和原题号；这些只在 `custodian/custodian_report.json` 里（原题号与匿名题号的对应、逐名次逐题的 pm-blind 判定、#47 行形状的逐行数据、输出侧泄漏发现）。

合成样例的结果如下。**这是规则模拟臂的冻结输出回放，不是测量，三组之间的数字不能比较。**

| 组 | Top-1 命中 / 固定分母 | Top-3 命中 / 固定分母 | 其中排在误收之后 / 前 3 名判定不一致 | 任一已冻结名次有正确候选（诊断） | Top-1 其余类别 | 计费 token 合计 | 计费耗时合计 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | 3 / 10 | 3 / 10 | 0 / 0 | 3 | 零命中 4，超时 1，报错 1，不可测 1（未定题） | `not_measured`（已实测小计 364，9 行） | `not_measured`（已实测小计 287 ms） |
| B | 3 / 10 | 7 / 10 | 2 / 3 | 8 | 零命中 5，拒答 1，不可测 1（未定题） | 564（其中调度 60、重试 20） | 360 ms |
| C | 6 / 10 | 7 / 10 | 0 / 4 | 7 | 零命中 2，不可测 2（未定题 1，缺用量 1） | `not_measured`（已实测小计 594，估算值 46 单列） | 463 ms（其中复核 120） |

三组 `tampered` 都是 0，`output_leak.flagged` 都是 `false`，`release_leak_check.ok` 是 `true`。C 组缺用量的那一题内容其实是对的，按 #56 的规则不计入命中，单列在 `content_correct_at_rank1_but_unmeasured = 1`。A 组有一行整个 `usage` 缺失，所以 `attempts_total` 是 `null`，已知小计 9。

B 组的 7 个 Top-3 命中里，有 2 个是负例：前两名都写了“可推出”（误收），第 3 名才写“不可推出”。暂定的 Top-k 规则把它们算作命中，见第 9 节。

## 9. INT-2（#60）替身与替换步骤

#60 负责“有序候选冻结与独立判分本体”，接口未公布。本单只按它的冻结摘要做绑定，没有实现排序或判分。暂定口径全部在 `research/blind_three_arm/int2_standin.py`：

| 暂定内容 | 位置 | 说明 |
| --- | --- | --- |
| 有序候选冻结结果的形状 | `build_result` → `frozen/int2/<组>.json` | 字段取自 #60 正文：匿名题号、候选陈述和前提、次序、k、种子、模型与版本摘要。带 `source = public_synthetic_standin` |
| 绑定方式 | `binding` → 冻结回执与报告里的 `int2_binding` | 只有来源标签、接口名、`result_sha256`、`k`、`seed`、`model_version_sha256` 和绑定字段清单 `BOUND_FIELDS`；`semantics = provisional_pending_issue_60` |
| Top-1 / 固定 Top-k / 答案择优诊断的汇总规则 | `classify`、`summarize_arm` | 输入是逐名次的判定行。类别互斥，优先级 `tampered` > `refused` / `timeout` / `error` > `unmeasurable` > `hit` / `zero_hit`。Top-k 命中 = 前 k 名里有一条正确，不看它前面的名次写了什么 |
| Top-k 的对冲计数 | `classify`、`summarize_arm` → `topk.hits_after_false_accept`、`topk.hits_with_mixed_verdicts_within_k` | 只计数，不改命中规则 |
| 逐名次的判定来源 | `scoring.project_rank` + `blindlib.score.score_run` | 记号级文本比对，是 #56 的判据，不是 #48 讨论中的 U/S 核验 |

**暂定 Top-k 规则的已知弱点。** 前 k 名里只要有一条正确就算命中，所以一组可以对冲：同一题里既写“可推出”又写“不可推出”，或者把几种原因代码轮流列一遍。原因代码一共 6 种，`k >= 6` 时每道负例都必然命中，`k = 3` 时最多覆盖一半。一个什么都不知道、每题交同样四条候选的“组”，在合成样例上能拿到 2 个 Top-3 命中（已测）。本层没有改这条规则，因为怎么算是 #60 的事；能做的是把受影响的命中单独数出来：

- `hits_after_false_accept`：首个正确名次之前有误收（负例上写了“可推出”）的命中数；
- `hits_with_mixed_verdicts_within_k`：前 k 名的候选自己写的判定不一致（既有 `derivable` 又有 `not_derivable`）的命中数。

读 Top-k 时应当连同这两个数一起读。更严的规则（例如只认与名次 1 判定一致的名次）留给 #60 定。Top-1 不受影响。

#60 落定后的替换步骤（要改的是 `int2_standin.py`，外加 `scoring.py` 里的两处调用点）：

1. 用 #60 的冻结结果替换 `build_result` 的产物；`binding` 改成读它的摘要字段。`int2_binding` 的键保持不变，`source` 改为 #60 的来源标签，`bound_fields` 对齐它的字段名。
2. 若 #60 自己给出逐题的 Top-1 / Top-k 结论，`scoring._score_arm` 里对 `classify` 的调用改为读取该结论；其中“零命中 / 不可测 / 超时 / 核验未决”四类直接对应本层的 `zero_hit` / `unmeasurable` / `timeout` 和现在为空的 `verification_unresolved`。
3. 若 #60 的判定带内核核验回执，`project_rank` 这条经 pm-blind 文本比对的路径降为对照，或按 #36 的结论取舍。这一步需要维护者定口径。
4. 重新生成样例（`refresh-sample`），更新本文的摘要表。

没有替换之前，不应把这里的 Top-1 / Top-k 当作 #60 的结果。

## 10. 验收 2 的测试与检测代码

测试在 `tests/test_int3_blind_three_arm.py`（81 个，纯 Python，不需要 Lean 或 Rust 二进制；符号链接用例在不能建符号链接的平台上跳过）。“重锁”指攻击者把够得着的摘要全部重算：`public/`、三组输入输出、评测方的冻结回执；保管端目录和另行留存的摘要够不着。

| 类别 | 场景 | 在哪一步被发现 | 检测代码 |
| --- | --- | --- | --- |
| 换题 | 一组输入里改题、删题、换序 | 冻结；复算细分 | `arm_input_mismatch`；`question_changed`、`question_set_changed`、`question_order_changed`、`arm_inputs_differ` |
| 换题 | `public/` 与三组输入一起换并重锁（换两题题面、删一题） | 冻结（给了发布摘要时）；否则保管端评分 | `expected_release_digest_mismatch`；`release_mismatch`（三组全部 `tampered`，分母仍是 10） |
| 换题 | 发布与评分之间换掉保管端的 pm-blind 可见包并重锁 | 评分（pm-blind 自己判） | `blind_pack_mismatch`、`blind_integrity_issue`，逐行 `tampered/pack_mismatch` |
| 换序 | 冻结后调换候选次序 | 评分 | `candidate_order_changed`（该题 `tampered`，命中数不增加） |
| 换序 | 同上并重算评测方回执 | 评分、复算 | `candidate_order_changed`、`freeze_receipt_copy_mismatch`、`int2_result_mismatch` |
| 换序 | 连保管端留存的回执也换掉 | 只有带 `--expected-freeze-sha256` 的复算 | `expected_freeze_digest_mismatch` |
| 换序 | 题序被改 | 冻结前拒收；冻结后整组 `tampered` | `item_order_mismatch` |
| 换序 | 冻结后替换候选 | 评分 | `candidates_changed_after_freeze` |
| 改预算 | 一组输入或 `public/` 里的运行配置被改 | 冻结 | `arm_input_mismatch`、`run_config_mismatch` |
| 改预算 | 抬高上限并重锁，再交超原上限的输出 | 冻结（给了发布摘要时）；否则保管端评分 | `expected_release_digest_mismatch`；`release_mismatch` |
| 改预算 | 保管端自己的运行配置在发布后被改 | 复算 | `custody_record_mismatch`、`release_mismatch` |
| 改预算 | 含开销后超单题 token 上限、超单题耗时上限、超组合计上限；未实测行的已知部分已超限 | 冻结 | `budget_exceeded` |
| 改预算 | 冻结后改用量；改 `k`、`seed`；候选数超上限 | 评分；冻结 | `usage_changed_after_freeze`；`k_mismatch`、`seed_mismatch`、`too_many_candidates` |
| 混组 | 两组输出对调、组标签错、系统或模型标识错 | 冻结 | `arm_label_mismatch`、`system_id_mismatch`、`model_id_mismatch`、`cross_arm_cache_namespace` |
| 混组 | 一行来自别组，且两组的 `model_id` 不同 | 冻结 | `model_id_mismatch` |
| 混组 | 一行来自别组，三组共用一个 `model_id` | **查不到**（已测）：冻结、评分、复算都通过，该组多一个命中 | 只有 `cross_arm_overlap` 的计数加一 |
| 混组 | 冻结后对调两组并把标签、模型、缓存全部改合规，再重锁 | 评分、复算 | `arm_outputs_swapped`（两组全部 `tampered`） |
| 混组 | 别组命名空间的缓存、两组同一份字节、符号链接 | 冻结 | `cross_arm_cache_namespace`、`cross_arm_shared_artifact`、`symlink_rejected` |
| 混组 | 同上，但评测方没做检查就冻结并交存了自洽的回执 | 保管端评分、复算（两种范围） | 同样的代码，该组全部 `tampered`；`frozen_outputs_isolated_ok = false` |
| 混组 | 把别组输出整份改标签重放，逐字相同 | 冻结 | `cross_arm_replayed_output` |
| 混组 | 同上，但改动任何一处（例如说明文字多一个空格） | **不拒收**（已测） | `cross_arm_overlap` 里该对 `all_answered_in_both_identical = true` |
| 混组 | 缓存、答案或别组输出放在 `arms/` 下、但不在 `input/`、`output/` 里 | 冻结；全范围复算 | `arms_unexpected_entry`、`arm_dir_unexpected_entry`；`arms_layout_ok = false` |
| 混组 | 输出来自别的发布、别的配置、别的输入，或题集不符 | 冻结 | `release_mismatch`、`run_config_mismatch`、`arm_input_echo_mismatch`、`item_set_mismatch` |
| 缺 usage | 任何一项为 `null`（包括只缺耗时或一项开销）、整个 `usage` 为 `null`、整组都没有 | 不拒收 | 行与合计 `not_measured`（`null`）；该行 pm-blind `unmeasurable/missing_usage`，不计入命中；十行全部不可测时比率为 `null` |
| 超时 | 超时行 | 不拒收 | 类别 `timeout`，留在固定分母，照常计费；全部超时时 `rate_fixed = 0.0`；带候选则 `status_candidates_inconsistent` |
| 拒答 | 拒答行 | 不拒收 | 类别 `refused`，留在三种分母 |
| 零命中 | 一组所有名次都没有正确候选；空答 | 不拒收 | 命中 0、比率 0.0、分母 10、类别 `zero_hit`，与 `unmeasurable` 分开 |
| 泄漏 | 母版题面带隐藏证明，发布被拒 | 发布 | `leak_detected`；运行目录里没有 `public/` 和三组输入 |
| 泄漏 | 绕过发布检查，把带泄漏的发布手工拼出来 | 保管端评分、复算（两种范围） | `leak_in_arm_input`；`release_leak_ok = false` |
| 泄漏 | 一组冻结前把隐藏证明写进自己的缓存，用 `\uXXXX` 转义 | 保管端评分、复算 | `leak_in_arm_output`；该组 `output_leak.flagged = true` |
| 对冲 | 每题既写“可推出”又轮流列原因代码 | 不拒收（暂定规则，见第 9 节） | `topk.hits_after_false_accept`、`topk.hits_with_mixed_verdicts_within_k` 单独计数 |

其它：`k`、`seed` 写成浮点数（`k_mismatch`、`seed_mismatch`）；同一组内两个相同的缓存文件不误报；规则模拟臂拒绝回答非合成发布（`simulation_forbidden`）；命令行退出码 1、2、3 各自的路径；形状不对的文档以 `malformed_document`、`release_schema`、`custody_file_unreadable` 结束而不是回溯；报错文本只带文件名不带绝对路径；脱敏报告不回显由三组控制的文本。

冻结绑定另有测试：没有留存回执不能评分（`held_freeze_receipt_missing`）、留存回执损坏（`held_freeze_receipt_invalid`）、报告或逐名次评分报告被改并重算摘要（`recompute_mismatch`、`blind_verify_failed`）、评分的 `run_id` 不带留存回执摘要（`score_not_bound_to_freeze`）、冻结后改工作副本（`arm_output_changed_after_freeze`，分数不变）。

## 11. 样例包

`research/blind_three_arm/sample/`：

- `run_config.json`：样例运行配置（预算字段名同 #47；`k = 3`，`max_candidates = 4`）。
- `arm_outputs/<组>/`：三组的冻结模拟输出与各自的缓存文件。由 `sim_arms.py` 的规则模拟臂生成：每个模拟臂只读自己的输入目录，用几条字符串规则从题面拼候选，再按呈现位置套用固定的事件脚本（超时、报错、拒答、重试、缺用量、空答）。规则是看过合成母版的作者手写的，目的是让每种结果类别都出现；用量是由题面长度算出的假数。
- `expected/tree_manifest.json`：默认参数下整棵运行目录 90 个文件的摘要清单。
- `expected/` 下另有可直接打开看的副本：`public/` 三个文件、`frozen/freeze_receipt.json`、`frozen/int2/`、`report/` 两个文件，以及合成样例的 `custodian/custody_record.json`、`custodian_report.json`、`verify_report.json`。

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
4. **保管端留存的回执也被换掉时**，目录内无从发现，只有冻结时另行留存的 `freeze_receipt_sha256` 能发现（已测）。建议冻结后立刻把这个摘要贴到 issue 或交给第三方。
5. **时间**。`frozen_at`、`sealed_at` 是调用方给的标签，不是可信时间戳；先后顺序靠摘要绑定证明。
6. **输出侧的答案文本**不扫描（答对的候选会写出答案）。
7. **记忆与外部泄漏**。和 #56 一样，公开语料可能已被模型见过，匿名题号只挡题号层面的线索。合成样例的题面里本来就带序号（例如 `syn_goal_1`），这是母版内容，本层不改题面。
8. **未定题的匿名题号**。发布策略含未定题时，该题在脱敏报告里对三组都是 `unmeasurable/item_unqualified`；#56 的公开承诺按原题号列出题目状态，未定题只有一道时二者可以对上。正式运行建议用 #56 的默认策略（不含未定题）。
9. **#47 的 C 组引用门**（`citation` 必须落在参考材料里，否则不可测）没有接入：#56 的包里没有对应的参考材料集合。C 组在这里只是一个带复核开销的普通组。
10. **泄漏扫描是子串匹配**，沿用 #56 的做法：会漏掉改写过的泄漏（换行、改空白、翻译、拆成几段），也可能在真实运行的自由文本上误报。输出侧对 JSON 文件另按解码后的字符串扫一遍，所以 `\uXXXX` 转义不再能绕过；除此之外的编码（base64、压缩、拆字符）仍然查不到。
11. **用量是自报的**。一组把全部用量写成 0 并声称是实测，本层无从分辨；上限校验也只能对自报的数做。真实运行需要由调度侧而不是被测组来记用量（#40）。
12. **Top-k 的对冲**（第 9 节）：不拒收，只计数。
13. **输出的来历**。报告的声明只按题集的 `split` 选：合成题集一律写“规则模拟输出回放”，非合成题集一律写 `sealed_run`。规则模拟臂自己拒绝回答非合成发布，但有人手写一份输出交到非合成发布上，报告里看不出它不是模型产出；反过来，真有模型去答合成题集，报告仍会说没有调用模型。输出文档里没有可核实的来历字段。
14. **带泄漏的组没有自动作废**（第 4 节末）：只标记，不改计数。

## 13. 未过项与未做的事

- **没有真实三组运行**。没有调用任何模型，没有真实用量，也没有预算授权（#40）。样例里的用量是假数，Top-1 / Top-k 不代表任何能力。
- **正式 30 题未封存**（#36 仍开着）。本层只在合成题集上跑过；非合成题集只测了拒绝路径（演示密钥、Git 工作树）。
- **INT-2 是替身**。判定是 #56 的文本比对，没有内核核验，没有“核验未决”，也没有 #60 要的简单基线。Top-1 / Top-k 的汇总规则待 #60 落定后对齐。暂定的 Top-k 规则可以被对冲，本层只把受影响的命中数单独列出，没有修规则。
- **混组只查得到一部分**。冻结之后的换组、对调、改动都能对着保管端留存的回执查出来。冻结之前，查得到的只有标签不符、模型标识不符、别组命名空间的缓存、两组逐字节相同的文件和逐字相同的整份重放；三组共用模型时的单行混入、改过一处的重放都查不到（第 12 节第 1 条）。验收里“混组”一项因此只能算部分满足。
- **泄漏检查查不到改写过的泄漏**，带泄漏的组也没有自动作废（第 12 节第 10、14 条）。
- **用量是自报的**，本层核对不了（第 12 节第 11 条）。
- **角色隔离只在目录层面**。单机一条命令里，评测方阶段会把回执写进 `custodian/`，保管端阶段与评测方阶段由同一个进程执行。独立保管人、独立评测方和独立复跑者需要另外安排（#62）。
- **复算不是另一套实现**。保管端复算与评分走同一个函数 `scoring.derive_scores`，独立的是输入（只用保管端材料和冻结产物）和执行时点，不是代码。第二条路径只有 pm-blind 自带的 `verify_run`，它覆盖逐名次的评分文档，不覆盖本层的汇总、计费和脱敏报告。
- **超限处理**按 #47 整份拒收，没有“截断”或“记超时”的路径。
- **Windows 未实测**。代码没有调用外部命令，路径统一用 POSIX 相对路径，输出统一 LF；符号链接用例在无权限时跳过并说明原因。本次只在 Linux x86_64 上跑过（Python 3.13.18；系统自带的 3.9.25 下本模块的 81 个用例也通过）。
- **#47 的 `not_measured` A/B 兼容回执**（`ab_compare`）没有接入；它只有两组。
- **KB 没有新增分片**：本单不产生数学结论。

## 14. 自检

见 PR 正文的“验证”一节：runner-v1 干跑、`validate_kb.py --git-base origin/dev`、全量单测（带二进制与不带二进制各一次）。
