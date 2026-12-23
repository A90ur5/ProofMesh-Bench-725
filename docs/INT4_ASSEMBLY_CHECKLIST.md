# INT-4（#62）：总装与独立复跑清单

关联 #62，Ref #48。基线 `dev@dfa9ed819b91b8567f8be91d4dff19b374e3507e`。
工具在 `research/assembly/`，测试在 `tests/test_int4_assembly.py`。相对 `dev` 只新增文件。

## 0. 本文的状态

- 这是清单和配套工具，**不是验收记录**。issue 要求“先写清单；INT-1/2/3 合入后在同一 dev SHA 上执行”，正式执行尚未发生。
- INT-1（#59）、INT-2（#60）、INT-3（#61）都还没有合入 `dev`。在今天的 `dev` 上，依赖它们的步骤一律报 `not_available`，不计为通过。
- 独立复跑者必须是另一个人，目前无人认领。本文作者只承担总装负责人一侧，不自跑自验。
- 合入前在本机做过的任何运行都只用于调试工具，不得当作验收结果引用。
- 第 13 节的四个场次判定依赖一份人工维护的门禁快照；工具不联网，不替人确认 GitHub 上的状态。

## 1. 角色

| 角色 | 做什么 | 限制 |
| :--- | :--- | :--- |
| 总装负责人 | 按第 6 节跑全部步骤，出报告；拿到复跑报告后做对齐和四场次判定 | 不得兼任独立复跑者；不得自审自合 |
| 独立复跑者 | 在干净环境按第 12 节重跑，把报告交回 | 必须是另一个人；不用总装负责人的输出目录、二进制或环境变量 |
| 复核人 | 审 PR 与报告 | 不是作者（AGENTS.md 第 3 节第 4 条） |
| 责任模块作者 | 矩阵里某行偏离时接手排查 | 见第 9 节的“退回”一列 |

工具只在报告里记录 `role`（`assembler` 或 `rerunner`），无法证明两份报告出自两个人；这一点由维护者确认，并写进门禁快照的 `independent_rerunner`。

## 2. 前置条件

正式执行前逐项确认，缺一项就不开始：

1. INT-1、INT-2、INT-3 的 PR 都已合入 `dev`，#58（INT-1 的语义样例来源）已合入或维护者书面同意按现状验收。
2. 总装负责人与独立复跑者检出**同一个** `dev` SHA，工作树干净（`git status --porcelain` 为空）。报告里的 `git.head_sha` 和 `git.dirty` 会被对齐。
3. 三个二进制各自从这个 SHA 构建（第 4 节）；槽位 Lean 已安装（第 5 节）。
4. Python 3.10 及以上。总装工具本身在 3.9 上能跑，但仓内 `research/relation_evidence/cli.py` 用了 3.10 才有的参数，第 9、10 步在 3.9 上会如实报 `failed`（`nonzero_exit:1`）。
5. 本清单与 `research/assembly/` 的期望值若因合入而需要调整（第 6 节的“期望”一列、门控测试清单、矩阵），先以单独提交改好并复核，再执行。

## 3. 环境记录

`run` 会自动采集下表各项，写入报告。人工只需补上工具采不到的两项（构建命令与 cargo/rustc 版本）。

| 项 | 记录在 | 是否参与对齐 |
| :--- | :--- | :--- |
| `git` HEAD SHA、开始与结束时工作树是否干净（`dirty`、`dirty_at_end`）、有改动的路径 | `deterministic.git` | 是 |
| INT-1/2/3 三个模块是否在本 SHA 上 | `deterministic.modules_present` | 是 |
| 槽位编号、Lean 工具链、版本、githash、是否加载 Mathlib | `deterministic.source.slot` | 是 |
| `slot.json`、槽位内每个文件、冻结候选集文件的 SHA-256 | `deterministic.source` | 是 |
| 槽位 Lean 是否可用 | `deterministic.lean.available` | 是 |
| 三个二进制是否提供 | `deterministic.binaries_present` | 是 |
| 三个二进制的文件名、字节数、SHA-256 | `build_dependent.binaries` | 仅当双方用同一份二进制（`compare --same-binaries`） |
| 操作系统类别与版本、Python 版本 | `local.environment` | 否，只并排列出 |
| 二进制与输出目录的本机路径、每步耗时（毫秒） | `local` | 否 |
| 构建命令、cargo 与 rustc 版本 | 人工填入报告正文 | 否 |

`local` 含本机路径，可能带用户名。公开张贴时只贴 `deterministic` 段；Markdown 报告的“环境与版本”一节列有二进制的本机路径，张贴前删去或自行检查；`logs/` 是各命令的原始输出，同样可能带路径。

确定性段落盘之前会过一遍替换：任何字符串只要含有本机特有的路径（检出目录、家目录、当前目录、临时目录、输出目录、二进制路径），整条换成占位文字，位置列在 `deterministic.redactions`。正常情况下这个列表是空的；不为空说明某个命令把本机路径写进了输出，两人的报告会在这里对不上，需要排查。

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
```

- 输出目录必须是新的或空的，并且放在仓库之外（放在仓库里会让工作树变脏，报告的 `git.dirty_at_end` 会记下来，第 8 步也可能因此跑不了）。报告写到 `<新目录>/assembly-report.json` 与 `assembly-report.md`，每步的标准输出和标准错误在 `<新目录>/logs/`。
- `run` 的退出码：`0` 全部步骤 `passed`；`1` 有步骤 `failed`；`3` 没有失败，但有步骤 `skipped` 或 `not_available`；`2` 用法错误（例如输出目录非空、`--only` 给了不存在的步骤）。
- 单步时间上限默认 1800 秒（`--timeout`）。参考耗时（一台 Linux 机器，三个二进制与槽位 Lean 齐备）：今天的 `dev` 上全部步骤约 3 分钟，三个模块都在时约 6 分钟，其中全量单测与门控测试占大部分。
- 子进程一律用 `sys.executable` 和环境变量里的二进制启动，不访问网络，不调用任何模型。
- `--only <步骤>...` 只跑选中的步骤，其余记 `skipped`（`not_selected`）。带 `--only` 的报告不能用于判定。
- `--git-base` 改 KB 校验的基线，默认 `origin/dev`（本地没有 `dev` 分支时 `--git-base dev` 会失败）。

状态只有四种：

| 状态 | 含义 |
| :--- | :--- |
| `passed` | 命令执行完，退出码符合预期，且“期望”一列里固定的值全部对上。**只表示执行完成并与期望一致，不表示数学结论已验证。** |
| `failed` | 执行了，但退出码不对、超时，或有固定值对不上（`expectation_mismatch:<字段>`） |
| `skipped` | 有意没跑或只跑了一部分：未被 `--only` 选中，或测试步骤里有用例被跳过（`tests_skipped:<数>`、`tests_not_run:<数>`） |
| `not_available` | 在这个环境或这个 SHA 上跑不了：缺二进制、缺 Lean、模块不在本 SHA、前一步没通过 |

非 `passed` 的步骤都带一个机器可读的原因代码和一句说明。常见代码：`binary_missing:PM_ATLAS_BIN`、`lean_unavailable`、`module_not_on_this_sha:research.ranked_replay`、`dependency_not_passed:<步骤>`、`symlink_not_permitted`、`checkout_dirty:research`、`nonzero_exit:<码>`、`timeout`、`output_unparseable`。

测试步骤（第 4、11、25 步）在总装工具自己启动的子进程里不再嵌套执行，记 `skipped`（`nested_assembly_run`）。这只会出现在全量单测跑到本单的测试文件时，由它启动的那一层报告里；带这个标记的报告不能用于判定。

下表的 `{python}` 是当前解释器，`{out}` 是输出目录，`{slot}` 是 `v4.36.0_mathlib-fc4f59e5`，`{head}` 是当前 HEAD 的完整 SHA。报告里的命令行对随机器变化的部分保持占位符（`{python}`、`{out}`、`{PM_ATLAS_BIN}`），所以两台机器上逐字相同。运行中才知道的值（HEAD、KB 基线、INT-2 的 K 与 F、INT-3 的两个摘要）在 `list` 里显示为 `{var:…}`，在报告里按实际值写出；这些值本身属于确定性字段。

| 序 | 步骤 | 命令 | 期望（固定值） | 跑不了时 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `env.capture` | 进程内：`git rev-parse HEAD`、`git status --porcelain`、`lean_command`、逐文件散列 | 第 5 节的槽位字段；5 个固定源文件散列与 `slot.json` 一致 | 不在 Git 检出里：`failed`（`git_unavailable`） |
| 2 | `selfcheck.runner_dry_run` | `{python} contracts/runner-v1/adapter.py --job contracts/runner-v1/examples/parity725-job.json --out {out}/parity725-result.json --dry-run` | 退出码 0；`verdict = not_run`，`ok = false`，`trusted_execution = false`（干跑只校验契约） | — |
| 3 | `selfcheck.validate_kb` | `{python} kb/scripts/validate_kb.py --git-base origin/dev` | 退出码 0，末行 `OK kb validation passed` | — |
| 4 | `selfcheck.unittest` | `{python} -m unittest discover -s tests -p test_*.py -v` | 退出码 0 且跳过数为 0。报告同时给出执行数、跳过数、失败数、错误数和逐条跳过原因 | 有跳过：`skipped`（`tests_skipped:<数>`） |
| 5 | `atlas.index` | `{PM_ATLAS_BIN} index --root {slot}=kb/entries/lean_kits.d/{slot} --out {out}/kb_atlas.json` | 4 个文件、50 条声明（0 隐含假设、16 仅原语、34 非原语；这行汇总 pm-atlas 打在标准错误上）；`generator = pm-atlas/0.3.0`；`entries_sha256` 见第 5 节 | `binary_missing:PM_ATLAS_BIN` |
| 6 | `atlas.graph` | `{python} -m research.amplifier.cli atlas-to-graph --atlas {out}/kb_atlas.json --out {out}/graph.json` | 50 节点、66 条边，`graph_sha256 = 661b3cfecb435a0e8fad6032d5800df6289c4a10f5b5e34ab07164b0291c5b6b`（未排除任何文件） | `dependency_not_passed:atlas.index` |
| 7 | `replay.real_atlas` | `{python} -m research.amplifier.cli run-replay-bench --real-atlas {out}/kb_atlas.json --real-atlas-label kb-lean-kits --corpus-kind real --corpus-root {slot}=kb/entries/lean_kits.d/{slot} --pm-atlas-bin {PM_ATLAS_BIN} --out {out}/replay.json` | 第 8 节的 23/115 字段 | `binary_missing:PM_ATLAS_BIN` |
| 8 | `candidates.compare` | `{python} -m research.relation_evidence.export_candidates --amplifier-root . --amplifier-commit {head} --atlas {out}/kb_atlas.json --out {out}/e1-candidates.json`，随后与冻结候选集逐条比较 | 重新导出的 23 例 115 候选与冻结集逐条相同 | `research/` 有未提交改动：`checkout_dirty:research`；集合有变化：`failed`（`candidate_set_changed`），并另报共同样本 |
| 9 | `relation_evidence.corpus` | `{python} -m research.relation_evidence.cli corpus --out-dir {out}/re-corpus` | `report_sha256 = 5518348ba7c7b8cbb7d81d6ddee61eb7d4ca508dc0f5c5d62b5274f3f9017912`；遮蔽原候选 115 条 `supported = 0`；`reconstruction_successes = 0` | 退出码 3：`lean_unavailable` |
| 10 | `relation_evidence.k3` | `{python} -m research.relation_evidence.cli check --request research/relation_evidence/examples/heath-brown-k3.request.json --out-dir {out}/re-k3` | `result_sha256 = 1ebb8fc1c634cb2786754756901efc2e83676aa9f78dd16f2dd7cadf16118d20`；11 条查询：1 支持、5 冲突、5 证据不足 | 退出码 3：`lean_unavailable` |
| 11 | `tests.gated` | `{python} -m research.assembly.unittest_probe --start-dir tests --json-out {out}/gated-tests.json <第 7 节的全部测试编号>` | 每条都执行且通过 | 逐条给出结果与原因；有任何一条没跑：`skipped`（`tests_not_run:<数>`） |
| 12 | `int1.run` | `{python} -m research.multi_premise.cli run --out-dir {out}/int1` | 退出码 0（现场内核重跑、校准自检全过、与已提交产物逐字节一致） | `module_not_on_this_sha:research.multi_premise`；退出码 3：`lean_unavailable` |
| 13 | `int1.atlas_check` | `{python} -m research.multi_premise.cli atlas-check` | 退出码 0，重新索引的 `atlas_entries_sha256` 与样例声称的一致 | 退出码 3：`binary_missing:PM_ATLAS_BIN` |
| 14 | `int1.recheck` | `{python} -m research.multi_premise.cli recheck --out {out}/int1-recheck.json` | 退出码 0，回执 `status = passed`，内核导出取自现场 | 退出码 3：`lean_unavailable` |
| 15 | `int1.export_inputs` | `{python} -m research.multi_premise.cli export-inputs --out-dir {out}/int1-inputs --candidate-id hb-full` | 退出码 0，清单里有 `hb-full` 的期望类别与期望计分摘要 | 模块缺失同上 |
| 16 | `int1.score_replay` | `{python} -m research.multi_premise.cli score --hidden {out}/int1-inputs/hb-full/hidden.json --candidate {out}/int1-inputs/hb-full/candidate.json --evidence {out}/int1-inputs/hb-full/evidence.json --recheck {out}/int1-recheck.json` | `final_class = accepted`；`score_sha256` 等于第 15 步清单里的期望值 | `dependency_not_passed:<步骤>` |
| 17 | `chain.candidate` | 无命令，由第 5 步与第 12 至 16 步的输出推出（第 11 节） | 候选 `hb-full` 的六跳摘要逐跳相接 | 任何一跳缺失：`not_available`（`dependency_not_passed:<步骤>`）；对不上：`failed`（`chain_broken:<跳>`） |
| 18 | `int2.prepare` | `{python} -B -m research.ranked_replay prepare --seeds 200 --pack {out}/int2/pack.json --key {out}/int2/key.json` | 退出码 0，标准输出是保管方答案的摘要 K | `module_not_on_this_sha:research.ranked_replay` |
| 19 | `int2.freeze` | `{python} -B -m research.ranked_replay freeze --pack {out}/int2/pack.json --k 2 --frozen {out}/int2/frozen.json` | 退出码 0，标准输出是冻结摘要 F；本步不读 `key.json` | 同上 |
| 20 | `int2.score_without_freeze_pin` | 与第 21 步相同，但 `--expected-sha256` 给 64 个 `0`，报告写到 `{out}/int2/report-unpinned.json` | **退出码非 0 且没有写出报告**：没有外部持有的冻结摘要就不能计分。命令被拒绝时本步 `passed`；若它以 0 退出或写出了报告，本步 `failed`（`unexpected_success`） | 同上 |
| 21 | `int2.score` | `{python} -B -m research.ranked_replay score --pack {out}/int2/pack.json --key {out}/int2/key.json --frozen {out}/int2/frozen.json --key-sha256 <K> --expected-sha256 <F> --report {out}/int2/report.json` | 退出码 0；主表分母为 3 | 同上 |
| 22 | `int2.verify` | 同第 21 步，子命令换成 `verify` | 退出码 0，输出 `verified <报告摘要>` | 同上 |
| 23 | `int3.run` | `{python} -m research.blind_three_arm.cli run --out-dir {out}/int3` | 退出码 0；`ok`、`verify_ok`、`matches_committed_sample` 均为 `true`；`status = synthetic_offline_only` | `module_not_on_this_sha:research.blind_three_arm` |
| 24 | `int3.verify_custody` | `{python} -m research.blind_three_arm.cli verify --run-dir {out}/int3 --custody-only --no-write --expected-freeze-sha256 <第 23 步的冻结回执摘要> --expected-release-sha256 <第 23 步的发布摘要>` | 退出码 0，`ok = true` | 同上 |
| 25 | `tests.matrix` | `{python} -m research.assembly.unittest_probe --start-dir tests --json-out {out}/matrix-tests.json <第 9 节引用的测试编号>` | 每条都执行且通过 | 同第 11 步 |
| 26 | `matrix.public_cases` | 无命令，由第 10、12、25 步的输出装配（第 9 节） | 每行的实际与预期一致 | 有偏离：`failed`（`matrix_rows_deviate:<数>`）；有行取不到实际值：`not_available`（`matrix_rows_not_available:<数>`），每行各有自己的原因代码 |

关于第 18 至 22 步：K 和 F 由总装工具从第 18、19 步的标准输出读出，保存在自己的进程里和报告里，再作为 `--key-sha256`、`--expected-sha256` 传给后面的步骤。评分端不从待检文件重建这两个摘要。单机演示没有访问隔离，也没有可信时间戳；这里证明的只是“没有外部冻结摘要就拒绝计分”和“先冻结、后计分”的命令顺序。

合入前各模块的参考摘要（**以合入版本为准**，工具里不固定这些值）：

| 模块 | 版本 | 参考值 |
| :--- | :--- | :--- |
| INT-1 | 本地分支 `0fd5ca3` | `report_sha256 = d70aa11b…9610d`，`bundle_sha256 = a6675ceb…25936`，`hb-full` 的 `score_sha256 = 22c1b383…54de2` |
| INT-2 | PR #63 `353b662` | K `ef3e6cd8…93900`，F `7b924636…2f270`，报告 `e7ed2917…d75e8`（取自该 PR 的 README） |
| INT-3 | 本地分支 `028cdd3`（该分支仍在改动，此前 `29734a6` 上的值不同） | `release_sha256 = 70849a26…b5528`，`freeze_receipt_sha256 = 34978e44…8faf4`，`report_sha256 = 10c28350…66313`，`tree_sha256 = 7a9da9c5…6beb8b` |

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
| `wider_pm_atlas` | `test_m3_cluster_and_flywheel.TestFullChain.test_full_chain` | `PM_ATLAS_BIN` |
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
| `wider_lean` | `test_relation_evidence.LeanTests`、`test_relation_evidence.AdversarialTests`（整类） | 槽位 Lean |
| `int_modules` | INT-1、INT-3 测试文件里带门控的用例，以及本单 `test_int4_assembly` 的门控类（见 `gated_tests.json`） | Lean、`PM_ATLAS_BIN`、符号链接 |

规则：

- 每条用例单独记录 unittest 结果（`ok`、`skipped`、`failure`、`error`、`not_found`）、状态和原因代码。跳过或报错的原文保存在报告的 `local` 段和 Markdown 里。
- 用例所在的测试文件不在本 SHA 上，记 `not_available`（`test_not_on_this_sha`），不算通过。
- `test_m1_atlas_and_amplifier` 的两条在找不到 pm-atlas 时是报错（`FileNotFoundError`），不是跳过。只有在 `PM_ATLAS_BIN` 确实未设置且报错信息是找不到二进制时，才记 `not_available`（`binary_missing:PM_ATLAS_BIN`）；其它报错一律 `failed`。
- 第 4 步的全量测试会另外列出所有被跳过的用例。其中不在本清单里的，报告在 `totals.uncatalogued_skips` 单列，判定时算缺项；应当把它们补进清单。
- 报告的 `totals.gated_tests` 同时给出执行数、跳过数、不可用数，并把推断的 6 + 1 单独汇总。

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
| `tokens_used_actual` | `0` |

另外记录但不固定：`report_sha256`（`dev@dfa9ed8` 上实测 `1304e753f213bc4be0f981ffc9d0db832620dce1dbf252fb3a31cca0993dfd98`，只有 `runtime` 里的耗时不进摘要）与 `pipeline_integrity_passed`。两人的这两个值应当相同。

与 #41/#42 试测记录（基线 `be00a46`）的两处差别，执行时不要照抄旧记录：

- 旧记录把“50 节点 66 条边”与 `graph_sha256 = cfd32d…` 写在一起。实测（`dfa9ed8` 与 `be00a46` 都是）不带排除的 `atlas-to-graph` 给出 50/66 与 `661b3cfe…`；`cfd32d…` 是 E1 默认排除一个文件之后的图，43/58，也就是冻结候选集里记的那个。
- 旧记录的字段名 `not_measured_reason = v4_structurally_blocked_unspecified_relation`、`blocked_candidates`、`rebuilt_top1`、`rebuilt_in_candidates` 在 `dfa9ed8` 上已改为上表的名字。

这一行的结论仍然是**不可测**：115 个候选全部被 V4 拦截，可计分 0，重建 0。不得写成 0 分，也不得剔除后另算。

**集合变化时的共同样本。** 第 8 步用现有的 `export_candidates` 在当前 SHA 重新导出候选，再与冻结集比较。`candidates_sha256` 把提交号算了进去，换 SHA 必然不同，所以比较的是去掉提交号之后的内容：

- 逐例按 `(case_index, hidden, goal)`、逐候选按 `candidate_id` 加全部字段比较。
- 完全相同：`identical_to_frozen = true`，该步 `passed`。
- 有任何不同：该步 `failed`（`candidate_set_changed`），报告给出共同样本（两边逐字段相同的例数与候选数）、只在冻结集里的、只在新集里的、编号相同但内容变了的，各自列出编号。后续凡引用 23/115 的结论，都要同时报原分母和共同样本上的数，不得只报其一。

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
- 取不到实际值的行带两个原因代码：本行的（例如 `dependency_not_passed:int1.run`、`test_not_on_this_sha`）和供给步骤的（例如 `module_not_on_this_sha:research.multi_premise`、`lean_unavailable`）。
- 来源是测试的行只能读到“该测试通过或没通过”。测试失败时偏离类型记 `unexpected_outcome`，不细分为正例不可计分或假例晋升；细分只对 `int1:` 与 `re:` 这两类直接读类别的行有效。

## 10. “排名先冻结”需要的证据

1. 命令顺序：`int2.prepare` → `int2.freeze` → `int2.score` → `int2.verify`，报告按执行顺序列出四步及各自的退出码。
2. 冻结摘要 F 在计分之前产生，由总装工具保存并作为 `--expected-sha256` 传入；报告的 `int2.freeze` 输出里有 F，`int2.score` 的命令行里有同一个值。
3. 反例：`int2.score_without_freeze_pin` 用错误的冻结摘要调用同一条计分命令，必须被拒绝且不写报告。
4. 冻结步骤的命令行里没有 `--key`，即冻结端不读保管方答案。
5. INT-3 一侧：`int3.run` 输出的 `freeze_receipt_sha256` 在 `int3.verify_custody` 中作为外部留存摘要传入并通过。
6. 局限如实写明：单机上没有访问隔离和可信时间戳，以上只证明流程与摘要绑定，不证明真实隔离。真实隔离属于 #36 的独立保管。

## 11. 候选 ID 证据链

用一条公开样例从抽取串到评分和复算。样例是 INT-1 的 `hb-full`（Heath-Brown k = 3 恒等式，两条前提 `h_lam_zeta`、`h_trunc`）。`chain.candidate` 逐跳核对下列摘要，任何一跳缺失或对不上都不算完成：

| 跳 | 内容 | 取自 | 核对 |
| :--- | :--- | :--- | :--- |
| 1 抽取 | 用 pm-atlas 重新索引槽位根目录 | `int1.atlas_check` | 重新索引的 `atlas_entries_sha256` 等于样例声称的值，也等于 `atlas.index` 的值 |
| 2 语义记录 | #58 公开样例转成的固定源记录 | `int1.run` 报告的 `inputs.semantic_record.record_sha256` | 等于计分结果里的 `receipts.semantic_record_sha256` |
| 3 候选 | 候选记录 `hb-full` | 计分结果的 `receipts.candidate_sha256` | 第 12 步与第 16 步给出同一个值 |
| 4 固定源复核 | 现场复核回执 | `int1.recheck` 的 `receipt_sha256` | 等于 `receipts.source_recheck_sha256`；内核导出取自现场 |
| 5 内核证据 | 证据包与该条补证结果 | `int1.run` 的 `bundle_sha256`、`receipts.evidence_sha256` | 现场证据包与已提交证据包一致；第 12 步与第 16 步的 `evidence_sha256` 相同 |
| 6 计分与复算 | `final_class` 与 `score_sha256` | `int1.run` 的逐候选计分、`int1.export_inputs` 的期望值、`int1.score_replay` 的重放结果 | 三处 `score_sha256` 相同，`final_class = accepted` |

缺 Lean 时第 4、5 跳不是现场所得，缺 pm-atlas 时第 1 跳未运行；这两种情况下整条链记 `not_available`，报告写明是哪一跳。

## 12. 独立复跑

由第二个人执行。目的只有一个：在另一套环境里得到相同的确定性字段。

1. 干净环境：全新克隆，检出与总装负责人相同的 `dev` SHA；不复用对方的输出目录、构建产物、`__pycache__` 或环境变量。
2. 自己构建三个二进制（第 4 节），自己装槽位 Lean（第 5 节）。
3. 运行并把 `assembly-report.json` 交回（不要改动）：

   ```sh
   python3 -m research.assembly.cli run --out-dir <新目录> --role rerunner
   ```

4. 总装负责人对齐两份报告：

   ```sh
   python3 -m research.assembly.cli compare --a <总装报告> --b <复跑报告> --out comparison.json
   ```

`compare` 的规则：

- 先各自重算 `deterministic_sha256`，对不上的报告直接拒收（退出码 2）。
- 逐字段比较两份 `deterministic` 段，打印每一处不同（字段路径、两边的值）。全部相同才退出 0。
- 任何一边有非 `passed` 的步骤时：两边的状态与原因代码相同，结论是 `match_with_gaps`，并逐条列出这些缺口；不同则是 `mismatch`。`match_with_gaps` 不能当作完整复跑。
- 两份报告的角色不是一份 `assembler`、一份 `rerunner` 时，照常比较，但结论里标明 `independent_pair_claimed = false`，不构成独立复跑。
- 二进制散列默认只并排列出，不影响结论。双方确实用了同一份二进制时加 `--same-binaries`，此时散列不同也算不一致。
- 操作系统与 Python 版本只并排列出。

需要对齐的确定性字段：

| 字段 | 位置 |
| :--- | :--- |
| HEAD SHA、工作树是否干净 | `git` |
| 槽位与 Lean 版本、`slot.json` 与槽位内各文件散列、冻结候选集散列 | `source` |
| Lean 与三个二进制是否可用 | `lean`、`binaries_present` |
| 每步的命令行（占位符形式）、状态、原因代码、退出码 | `steps[]` |
| 干跑的 `verdict`、`config_sha256`、`result_sha256` | `selfcheck.runner_dry_run` |
| 全量测试的执行数、跳过数、失败数、错误数、被跳过的用例编号 | `selfcheck.unittest` |
| 图谱的文件数、声明数、`generator`、`entries_sha256` | `atlas.index` |
| 图的节点数、边数、`graph_sha256` | `atlas.graph` |
| 第 8 节的 23/115 字段与 `report_sha256` | `replay.real_atlas` |
| 重新导出的候选集内容摘要、是否与冻结集相同、共同样本 | `candidates.compare` |
| 语料对照的 `report_sha256` 与各项计数 | `relation_evidence.corpus` |
| k3 核验的 `result_sha256`、逐条查询的结论与原因 | `relation_evidence.k3` |
| 逐条门控测试的结果、状态、原因代码 | `tests.gated` |
| INT-1 的证据包、报告、回执、计分摘要与未过项清单 | `int1.*`、`chain.candidate` |
| INT-2 的 K、F、报告摘要与主表计数 | `int2.*` |
| INT-3 的发布、冻结回执、报告、目录树摘要 | `int3.*` |
| 矩阵每行的预期、实际、结论 | `matrix` |
| 各类合计 | `totals` |

不参与对齐：耗时、路径、操作系统、Python 版本、日志原文，以及（默认情况下）二进制散列。

## 13. 四个场次的开测判定

```sh
python3 -m research.assembly.cli decide --report <总装报告> --gates research/assembly/gates.json \
  --comparison comparison.json --decision-date <YYYY-MM-DD> --out-dir <目录>
```

判定只读两样东西：报告里的步骤结果，和人工维护的门禁文件。工具不联网，不调用模型。输出是建议，不是授权。

每个场次的结论是 `go`、`conditional`、`no_go` 之一，并列出全部阻塞项：

- `no_go`：至少有一条负面事实——步骤 `failed`、矩阵有行偏离、复跑对齐不一致、所需门禁 `not_met`。
- `conditional`：没有负面事实，但证据不全——步骤 `skipped` 或 `not_available`、矩阵有行取不到实际值、全量测试里有清单之外的跳过、报告带 `--only` 或出自嵌套运行、报告不是 `assembler` 的、工作树不干净、没有给复跑对齐结果、对齐有缺口、对齐的不是这份报告或不是一份 `assembler` 加一份 `rerunner`、门禁快照未经人工确认或已过期。
- `go`：以上都没有。

任何一条阻塞项存在，结论就不会是 `go`。

所有场次的共同条件：

1. 报告来自 `assembler`，不带 `--only`，工作树干净，第 6 节的 26 步全部 `passed`。
2. 矩阵每行与预期一致；`totals.uncatalogued_skips` 为空。
3. 给了 `--comparison`，它比较的正是这份报告，结论是 `match`，且角色是一份 `assembler`、一份 `rerunner`。
4. 门禁快照的 `snapshot.confirmed = true`，`confirmed_on` 不早于判定日期减去 `max_age_days`（默认 0，即当天确认）。
5. 共同门禁全部 `met`：`int_modules_merged_same_sha`（INT-1/2/3 已合入同一 `dev` SHA）、`issue35_semantic_export_merged`（#58 已合入或维护者同意按现状验收）、`independent_rerunner`（第二人已认领并完成复跑）。

各场次另需的门禁（**场次与门禁的对应是我们对 issue 的理解，维护者可以直接改 `gates.json` 的 `sessions`**）：

| 场次 | 另需门禁 | `met` 的标准 |
| :--- | :--- | :--- |
| 离线单轮 `offline_single_round` | `issue36_independent_sealing` | 正式 30 题由独立保管人封存：有第二复核人，保管人不是出题人，集合承诺与顺序承诺已公布，正式封存包不在任何 Git 工作树里 |
| 付费三组 `paid_three_arm` | 同上，加 `issue40_budget` | 有书面的预算授权，写明单题与单组的 token、耗时上限；用量按行实测，缺失不记 0 |
| 两轮 `two_round` | `issue36_independent_sealing`，加 `issue37_recovery` | #37 的恢复实现已合入 `dev`，且复审指出的两处缺陷（超过截止时间才返回的派发仍计完成；第一轮的否决没有持久化）已修复并有测试 |
| 公网 `public_network` | `issue36_independent_sealing`，加 `issue38_dual_identity_receipts` | 隔离的 Staging 与远端 Verifier 已交付并实测：双身份、一次提交一份回执、复核人不是作者也不是提交人 |

两轮或公网场次若要用付费调用，还需要 `issue40_budget`；`gates.json` 里默认没有把它列为这两个场次的必需项，由维护者按实际安排增减。

`research/assembly/gates.json` 是 2026-12-23 的快照，全部门禁当时都是 `not_met`，并标明 `confirmed = false`。执行判定的人需要当天逐条去 GitHub 核对，改好状态与依据，再把 `confirmed` 设为 `true` 并填 `confirmed_on`。按这份快照，四个场次今天的结论都是 `no_go`。

## 14. 报告必须包含的内容

提交到 #62 的报告（或关联 PR 的正文）至少有：

1. 双方的 `dev` SHA（应相同）与工作树状态。
2. 环境：操作系统、Python、cargo 与 rustc 版本、Lean 版本与 githash、三个二进制的构建命令与各自的散列。
3. 每一步的命令、退出码、状态、原因代码、耗时。
4. 执行数与跳过数并列：步骤（通过、失败、跳过、不可用各多少），全量测试，门控测试（含推断的 6 + 1）。每个没跑的都有原因。
5. 23/115 一节的全部字段；集合若变化，另报共同样本。
6. 矩阵七类的预期与实际；偏离的行与退回的责任模块。
7. 候选 `hb-full` 的六跳摘要。
8. `compare` 的结论与逐条不一致；`match_with_gaps` 时列出缺口。
9. 四个场次的结论与全部阻塞项；门禁快照的确认日期。
10. 未过项：所有 `failed`、`skipped`、`not_available`，各模块自报的未过项（INT-1 的 `unmet_items`），以及本清单里标为推断的部分。

写法上的约束（AGENTS.md 与 #48）：

- `passed` 只表示执行完成并与期望一致，不写成“已验证”。
- 合成、模拟、预置的结果照实标注，不写成真实增益。
- 不可测记 `not_measured` 或 `null`，不记 0；可评但全部失败才记 0。保留原分母，不剔除难题。
- 没有实测的用量不填数字。本工具不调用模型，报告里没有 token 数。

## 15. 禁止事项

- 不开正式题：只用仓内公开开发材料和公开合成样例。不把正式题、私密答案、盐、匿名密钥或任何凭据放进仓库、报告或日志。
- 不部署：不启动 Staging、Verifier 或任何常驻服务。
- 不启动付费调用：不调用任何模型接口。工具没有联网代码，也不读任何密钥。
- 不改 `bench.json`、`examples/request.json`、`rust/crates/pm-parity-lab/tests/fixtures/reflection_small.v02.json`，不改 `kb/`、`benchmarks/blind/`、各责任模块的判定代码。矩阵有行偏离时退回责任模块，不在总装这边改期望来让它通过。
- 不自带判分脚本：本单的工具只编排已有命令、比较摘要、汇总状态，不产生任何分数。
- 不 `sleep` 等待；步骤在前台顺序执行。

## 16. 今天在 `dev@dfa9ed8` 上的状态

没有执行验收运行，也没有独立复跑。下面只是工具在今天的 `dev` 上会如实报告的内容：

- `not_available`（模块未合入）：`int1.*` 五步、`chain.candidate`、`int2.*` 五步、`int3.*` 两步；`tests.matrix` 里属于 INT-2、INT-3 的测试；矩阵里以 `int1:`、`int2:`、`int3:` 开头的行。
- 在有三个二进制和槽位 Lean 的环境里可以执行：第 1 至 11 步，`tests.matrix` 里属于 #36 与 #34 的测试，矩阵里 `re:`、`blind56:`、`amplifier:` 开头的行。
- 四个场次：按 2026-12-23 的门禁快照均为 `no_go`。
- 推断待确认：6 + 1 的对应关系（第 7 节）；四个场次与四个门禁的对应关系（第 13 节）。

调试运行的记录（**都不是验收运行**，只说明工具跑得通；同一人同一台机器，不构成独立复跑）：

- 在本分支上、三个二进制与槽位 Lean 齐备时全部步骤跑一遍：26 步里 9 步 `passed`，3 步 `skipped`，14 步 `not_available`（13 步因模块不在本 SHA，另 1 步是矩阵有 17 行取不到实际值）。三步 `skipped` 分别是：全量单测 479 条里执行 476 条、跳过 3 条（本单测试里要等三个模块合入才执行的用例，跳过原因写明 `module_not_on_this_sha:<模块>`）；`tests.gated` 的 47 条里 38 条执行并通过、3 条同上被跳过、6 条所在的测试文件不在本 SHA 上；`tests.matrix` 有 10 条测试所在的文件不在本 SHA 上。推断的 6 + 1 全部执行并通过；矩阵 25 行里 8 行符合预期，17 行取不到实际值，偏离 0 行。
- 在一个只存在于本机、用完即删的临时合并上（本分支加 INT-1 `0fd5ca3`、INT-3 `028cdd3`、PR #63 `353b662`）跑了两遍：两遍都是 26 步 `passed`，全量单测 673 条全部执行，门控测试 47 条全部执行并通过，矩阵 25 行符合预期，两份报告的 `deterministic_sha256` 相同，`compare` 比较 2281 个字段无不一致。这个合并不是任何人会合入的版本，各模块合入时的内容以届时为准。
