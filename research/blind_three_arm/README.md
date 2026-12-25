# `research/blind_three_arm/` — INT-3（#61）

#56 盲测包与 #47 三组运行回执之间的适配层。完整说明、字段映射、检测代码和未过项见
[`docs/INT3_BLIND_THREE_ARM.md`](../../docs/INT3_BLIND_THREE_ARM.md)。

```sh
# 在仓库根目录；离线、仅标准库、不调用任何模型
python3 -m research.blind_three_arm.cli run --out-dir /tmp/int3-run
# 保管端复算要带冻结时另行留存的摘要；不带 --expected-freeze-sha256 时最好的结果是退出码 4（只是目录内自洽）
python3 -m research.blind_three_arm.cli verify --run-dir /tmp/int3-run --custody-only --no-write \
  --expected-freeze-sha256 92eede02650469c0bec4007b26750c112f6f5d554ec001851990f7a55c74e024 \
  --expected-release-sha256 70849a26e20e20b52ee602d013302ede0421b4b7b004da7d9a551c581fbb5528
python3 -m unittest tests.test_int3_blind_three_arm -v
```

上面两个摘要是仓内合成样例的值（默认参数的 `run` 每次都得到它们）。自己的运行要用 `freeze` 当时打印、并记到运行目录之外的那个
`freeze_receipt_sha256`。`--expected-freeze-sha256` 有意保持可选（PR #63 的预期摘要是必填）：不给时退出码 4，不报通过，
但看得到目录内自洽这一步的结果。理由见文档第 1 节。

| 文件 | 作用 |
| --- | --- |
| `custody.py` | 保管端发布：匿名题号（HMAC）、发布策略、三组可见包、发布回执 |
| `runconfig.py` | 运行配置（预算字段名同 #47）、模型与版本摘要、缓存命名空间 |
| `arm_io.py` | 三组输入输出的格式与隔离检查、`arms/` 目录布局、跨组缓存检查、泄漏扫描、跨组重合信号；没有作答的行可选的自报原因 `status_reason`（有上限，只进保管端报告，文档第 5 节） |
| `billing.py` | 计费口径：调度、重试、复核一并计费；缺的数保留 `null`（`not_measured`）；合成模拟运行里数字齐全的用量记 `simulated`，不记 `measured`，与“已实测”的小计分列 |
| `freeze.py` | 冻结回执，以及与保管端留存回执的逐项比对；冻结时被拒收的组在回执里的条目（`freeze --record-arm-rejections`，默认是整次停下） |
| `int2_binding.py` | 与 INT-2（#60）的对接，钉在 PR #63 合入 dev 的提交 8e16c9b：题包视图、每组一份 `pm725.ranked-replay/frozen/v1` 快照、绑定元组 `(frozen_sha256, item_id, seed, slot, candidate_id)` 的生成与解析。快照的组装和结构校验直接调用 `research.ranked_replay.freeze`（`freeze_ranked`、`validate`），本包不再带镜像；它拒收的快照报 `int2_snapshot_invalid`，它的接口变了（格式名、三个名字、对一份固定小样的结论；小样的行由本包自己的组行函数组出来，所以本包组行的写法变了也在这里停下）报 `int2_interface_drift`，都不以回溯结束。评分、复算时它拒收的若正是留存回执钉住的那份输出，而回执对上了 `--expected-freeze-sha256`，同样报 `int2_interface_drift`、什么也不评；没给摘要时工具分辨不了，照旧记到各组头上。只取冻结格式、绑定和信任锚规则，不取判分 |
| `int2_standin.py` | #36 桥接题的 Top-1 / Top-k 暂定汇总（输入是 pm-blind 的逐名次判定）。它不是 #63 的口径：#63 的判分只对合成 E1 蕴含图有定义。见文档 9.6 |
| `scoring.py` | 逐名次投影成 pm-blind 作答文件，调用 pm-blind 冻结、评分、复算；出两份报告。脱敏报告逐题只有各组自己交上来的状态与用量，逐题的对错与首个正确名次只进保管端报告（文档第 8 节，含汇总数仍会透露什么） |
| `pipeline.py` | 分阶段流程：发布（先过泄漏检查再写出）、冻结、评分、保管端复算（报告里写明对着哪些另行留存的摘要核对过、跳过了哪些检查） |
| `envrecord.py` | 环境记录 `environment/<阶段>.json`：冻结、评分、复算各自实际调用了几次 INT-2 的结构校验（标签现在只有一个：`research.ranked_replay.freeze`）。记的是这一次运行，不是输入的函数，所以不进任何摘要；没有哪个阶段读它，算样例清单时也不打开它；是自报的，没有摘要保护。阶段重写产物之前先删掉自己上一次的记录，写不成时不留临时文件。见文档 2.1 |
| `sim_arms.py` | 合成规则模拟臂（样例输出的生成器，不是模型）；它给超时、报错、拒答的行写的 `status_reason` 明说是脚本排好的事件 |
| `sample.py`、`sample/` | 样例参数、冻结的模拟输出、预期产物 |
| `cli.py` | 命令行入口 |

判分只有一处：`benchmarks/blind/blindlib/score.py`。本包不比较陈述、不排序，也没有导入或重写 #63 的 `score.py`。
向 #60/#63 提的接口问题、已有的答复和仍然没有答复的几条，列在文档 9.7。
仓内样例全部标记 `synthetic_offline_only`，数字不代表任何模型或系统的能力。
