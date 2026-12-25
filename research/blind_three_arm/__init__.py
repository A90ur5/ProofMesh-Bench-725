"""#61（INT-3）：#56 盲测包与 #47 三组运行回执之间的适配层。

只做适配：封存、发布、泄漏检查、冻结、评分与复算全部调用 `benchmarks/blind/blindlib`，
预算校验与三组汇总调用 `research/three_arm_replay.py`。本包新增的是匿名题号、三组隔离输入、
有序输出的冻结回执、计费口径和脱敏报告。仓内样例全部是合成题和规则模拟输出
（`synthetic_offline_only`），不调用任何模型，数字不代表任何系统的能力。
"""

from .common import SIMULATION_STATUS, TOOL_VERSION, Int3Error

__all__ = ["SIMULATION_STATUS", "TOOL_VERSION", "Int3Error"]
