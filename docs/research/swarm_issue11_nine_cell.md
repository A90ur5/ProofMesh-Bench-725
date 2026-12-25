# F3/F4 · 加入一个 Type II 向量后，九格目标能否用非负系数表示？

[认领记录](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/11#issuecomment-7997921556) · [原预设与检查器，dev@dfa9ed8](https://github.com/ProofMesh-org/ProofMesh-Bench-725/blob/dfa9ed819b91b8567f8be91d4dff19b374e3507e/research/front2/cegis_barrier.py#L786-L853)

**结论**　原预设的有符号等式判定 `barrier_broken_by_admissible` 成立。若进一步断言同一字典允许非负系数精确表示同一目标，下面的有限反例推翻这个推论。允许所有坐标同时偏离目标时，非负组合的最小最大误差恰为 1/3。

## 从仓库根目录离线复算

只需 Python 3.10+ 标准库。第一条命令向标准输出写 JSON。第二条运行本例单测。

~~~sh
python -B -m research.swarm.nine_cell_replay --budget 3
python -B -m unittest discover -s tests -p 'test_swarm_nine_cell_replay.py' -v
~~~

[回放程序](../../research/swarm/nine_cell_replay.py) 先按原 `selberg_9cell` 的 `equality` 模式筛选四个候选。仅 `cand-bilinear-typeII-vaughan` 通过，记为 T。固定该集合后，再对同一批列比较两种系数限制。改用锥模式重新筛选可能改变入选集合。预设摘要或准入结果变化时停止，保留原判定供追溯。

| 阶段 | 字典 | 旧等式分离证书 | 有符号精确表示 | 非负精确表示 | 问题摘要前 12 位 |
| --- | --- | --- | --- | --- | --- |
| 原版 | 8 列 | 有效 | 不可达 | 不可达 | `aedb9a77fc11` |
| 增列 | 原版加 T | 仅第 8 号列失败 | 可达 | 不可达 | `2a697642d13e` |
| 消融 | 撤去 T | 恢复有效 | 不可达 | 不可达 | `aedb9a77fc11` |

## 能够手核的证书

目标 $b$ 是九个 1。列和坐标均从 0 编号。六个单位列负责坐标 0、1、2、3、6、7，精确解中各取系数 1。余下三维按 $(4,5,8)$ 排列，表中未列出的坐标均为 0。

| 列号 | 名称 | 向量 | 与旧证书 $(1,-1,1)$ 点积 | 与新证书 $(-1,1,1)$ 点积 |
| --- | --- | --- | --- | --- |
| 4 | S，`sym_even_odd_pair` | $(1,1,0)$ | 0 | 0 |
| 7 | C，`sym_parity_cancel` | $(1,0,-1)$ | 0 | −2 |
| 8 | T，新增向量 | $(1,0,1)$ | 2 | 0 |

两个证书与目标的点积均为 1。旧证书消去全部原列，所以原字典无解。增列使这个证书失效，但失效本身不能推出有解。令 $s,c,t$ 为三列系数。精确表示要求

$$s+c+t=1,\qquad s=1,\qquad t-c=1.$$

唯一解是 $s=1,c=-1/2,t=1/2$。回放用原检查器 `verify_barrier_certificate` 验证此解，再用 `cone` 检查同一组系数，只有 `x[7]` 为负。要排除**所有**非负解，另用新证书 $y=(-1,1,1)$。每列与它点积非正，故任一非负组合 $z$ 满足 $y\cdot z\le 0<y\cdot b$。

### 三个不同的缺口

- **精确表示**　若只松动 $c\ge -\delta$，其余系数仍非负，须且只须 $\delta\ge 1/2$。
- **固定其他八格**　由 $z_4-z_5-z_8=2c$，当 $z_4=z_5=1$ 且 $c\ge0$，有 $z_8\le0$。取 $s=1,c=t=0$ 达到 0，仍差 1。
- **允许全体坐标近似**　有 $1\le y\cdot(b-z)\le 3\lVert b-z\rVert_\infty$。取 $s=t=2/3,c=0$，六个单位列系数仍为 1，得到 $(4/3,2/3,2/3)$。最大误差 1/3 达到下界。回执中的 `nearest.verification` 检查该近似向量的非负表示，`cone_dual` 提供下界证书。

### 适用性与尚缺的输入

若只要求逐坐标覆盖，六个单位列加 S、T 已足够，第 4 格会得到 2。若用原筛选拒绝的 `cand-goodhart-monster` 替换 T，它恰好是第 8 个坐标（从 0 起）的单位向量，与 S 和六个单位列合用就能精确表示。这两种改变均由[单测](../../tests/test_swarm_nine_cell_replay.py)单独对照。

若仍要求非负精确表示，任何成功扩充都至少要包含与新证书点积为正的列，且仍需核验全部等式。真实整数上的结论另需证明实际筛权可用的列、系数限制、投影与目标的对应，以及误差控制。这里仅对固定九维有理模型给出严格反例，在 Selberg 奇偶障碍问题上仅作模型预警。保留原证据等级 `numerical`，未运行 Lean 或进行独立盲审。

## 版本与预算

- `--budget` 取 0 至 3，限制外层回放阶段数。0 时跳过筛选。正预算在首阶段调用一次原引擎，包含它自己的筛选与闭合检查。预算不足输出 `budget_exhausted`，仅完整三步输出 `ablation_complete`。
- `problem_sha256` 绑定有序列和目标，`version_sha256` 绑定 `stage`、`parent` 与 `problem_sha256`。撤列后恢复问题摘要，保留不同版本。全回执摘要排除自身字段，按 [swarm_cli 的规范 JSON](../../research/swarm/swarm_cli.py) 计算。它含 Python 版本、平台和检查器的 LF 源码摘要。跨环境对照问题、版本及原结果摘要。
- 本地实跑使用 Windows、Python 3.12.16。三阶段结果如表，原 `result_sha256` 为 `cf723b9ab44a6b54f997458a19f1fc28815a75e107c9b11956ee1632c33eb62a`。回放只使用公开预设，不加载参与者脚本，不写 KB。
