# INT-3 合成样例包（`synthetic_offline_only`）

这里的全部内容都是合成的、公开的：题目是 #56 的 10 道合成题
（`benchmarks/blind/examples/synthetic/master.json`，没有复制到这里），三组输出是规则模拟臂的冻结输出。
没有调用任何模型。命中数、用量都没有测量意义，三组之间不能比较。用量是模拟臂由题面长度算出的假数：
两份报告里它们的状态是 `simulated` 或 `not_measured`，没有一个是 `measured`。

| 路径 | 内容 |
| --- | --- |
| `run_config.json` | 样例运行配置：预算字段名同 #47，`k = 3`，`max_candidates = 4`，`paid_model_calls = false` |
| `arm_outputs/<组>/arm_output.json` | 该组的冻结模拟输出（每个匿名题号一行，候选有序） |
| `arm_outputs/<组>/cache/parsed_goals.json` | 该组自己命名空间下的缓存文件（演示跨组缓存检查用） |
| `expected/tree_manifest.json` | 默认参数下运行目录 91 个文件各自的 SHA-256 与总摘要 `tree_sha256`。`not_in_tree_sha256` 列出不进清单的路径：`environment/` 下的环境记录（各阶段用了哪套 INT-2 结构校验）。它们随环境而变，放进来样例就不能在 #63 合入前后都逐字节复现。算清单时这几个路径直接跳过，不打开 |
| `expected/public/` | 三组可见的三个文件：匿名可见包、运行配置、发布回执 |
| `expected/frozen/` | 冻结回执；`int2/` 下是三份 INT-2 冻结快照（格式 `pm725.ranked-replay/frozen/v1`，取自 PR #63 @ 353b662，未合入）和它们对应的题包视图 `pack.json` |
| `expected/report/` | 脱敏三组报告、复算结论。脱敏报告逐题只有各组自己交上来的状态与用量；逐题的对错与首个正确名次在 `expected/custodian/custodian_report.json` 里。汇总数仍是关于答案的部分信息：在这份样例上，B 组凭它们和自己的输出能确定 1 题的答案（文档第 8 节） |
| `expected/custodian/` | 合成样例的保管记录、保管端报告、复算报告（含原题号；只因为是合成题才入库）。复算报告里 `anchored = true`：`run` 把同一个进程里刚算出的两个摘要传给了复算，这只说明核对这条线是通的，不是另行留存过的证据 |

固定参数（都在 `research/blind_three_arm/sample.py`）：时间标签 `2026-12-23T00:00:00Z`、顺序种子
`sha256("pm-int3-sample-order-seed/v1")`、#56 的演示盐、演示匿名密钥 `sha256("pm-int3-demo-anon-key:" + set_id)`、
发布策略 `include_unqualified = true`。这些都是公开值，只为逐字节复现，不能用于非合成题集。

复现与比对：

```sh
python3 -m research.blind_three_arm.cli run --out-dir /tmp/int3-run   # 输出里 matches_committed_sample 应为 true
```

三组输出的来历：`sim_arms.py` 的模拟臂只读自己的输入目录，用几条字符串规则从题面拼候选，
再按题在可见包里的位置套用固定事件：A 组第 2 题超时、第 10 题报错；B 组第 4 题拒答、第 6 题重试一次；
C 组第 3 题缺实测 token（只给估算值）、第 9 题空答。规则由看过合成母版的作者手写。
改了模拟臂或运行配置后，用 `python3 -m research.blind_three_arm.cli refresh-sample` 重新生成本目录。
