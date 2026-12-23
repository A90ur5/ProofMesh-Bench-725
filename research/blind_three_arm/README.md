# `research/blind_three_arm/` — INT-3（#61）

#56 盲测包与 #47 三组运行回执之间的适配层。完整说明、字段映射、检测代码和未过项见
[`docs/INT3_BLIND_THREE_ARM.md`](../../docs/INT3_BLIND_THREE_ARM.md)。

```sh
# 在仓库根目录；离线、仅标准库、不调用任何模型
python3 -m research.blind_three_arm.cli run --out-dir /tmp/int3-run
python3 -m research.blind_three_arm.cli verify --run-dir /tmp/int3-run --custody-only --no-write
python3 -m unittest tests.test_int3_blind_three_arm -v
```

| 文件 | 作用 |
| --- | --- |
| `custody.py` | 保管端发布：匿名题号（HMAC）、发布策略、三组可见包、发布回执 |
| `runconfig.py` | 运行配置（预算字段名同 #47）、模型与版本摘要、缓存命名空间 |
| `arm_io.py` | 三组输入输出的格式与隔离检查、`arms/` 目录布局、跨组缓存检查、泄漏扫描、跨组重合信号 |
| `billing.py` | 计费口径：调度、重试、复核一并计费；缺实测值保留 `null` |
| `freeze.py` | 冻结回执，以及与保管端留存回执的逐项比对 |
| `int2_standin.py` | INT-2（#60）结果的公开合成替身：属于 INT-2 的暂定口径都收在这里。#60 落定后换它，外加 `scoring.py` 里的两处调用点（`_score_arm` 对 `classify` 的调用、`project_rank`），步骤见文档第 9 节 |
| `scoring.py` | 逐名次投影成 pm-blind 作答文件，调用 pm-blind 冻结、评分、复算；出两份报告 |
| `pipeline.py` | 分阶段流程：发布（先过泄漏检查再写出）、冻结、评分、保管端复算 |
| `sim_arms.py` | 合成规则模拟臂（样例输出的生成器，不是模型） |
| `sample.py`、`sample/` | 样例参数、冻结的模拟输出、预期产物 |
| `cli.py` | 命令行入口 |

判分只有一处：`benchmarks/blind/blindlib/score.py`。本包不比较陈述、不排序。
仓内样例全部标记 `synthetic_offline_only`，数字不代表任何模型或系统的能力。
