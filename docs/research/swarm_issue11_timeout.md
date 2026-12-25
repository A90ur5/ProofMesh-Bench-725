# F3 · 检查器超时后还能保留什么证据？

[认领记录](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/11#issuecomment-8016672171) · [基线 dfa9ed8](https://github.com/ProofMesh-org/ProofMesh-Bench-725/tree/dfa9ed819b91b8567f8be91d4dff19b374e3507e)

超时只说明本次执行没有可用结果。即使超时前已读到一段看似完整的判词，也要丢弃。执行失败的记录保留输入、环境和失败原因，`result` 为 `null`。只有正常结束并核对输出后，才可读取 `result.verdict`。复核人缺席由评审流程处理。

## 在仓库根目录复跑

使用 [公开案例的 v1](../../research/swarm/examples/case_pack_b1_b2/candidate_v1.json) 和 [n=12 见证](../../research/swarm/examples/case_pack_b1_b2/witness_small.json)，Python 标准库，无需服务。两次命令独立执行，第二条用于观察很短的限时。

~~~sh
python -B -X utf8 -m research.swarm.witness_run --candidate research/swarm/examples/case_pack_b1_b2/candidate_v1.json --witness research/swarm/examples/case_pack_b1_b2/witness_small.json --timeout-ms 10000
python -B -X utf8 -m research.swarm.witness_run --candidate research/swarm/examples/case_pack_b1_b2/candidate_v1.json --witness research/swarm/examples/case_pack_b1_b2/witness_small.json --timeout-ms 1
python -B -m unittest discover -s tests -p 'test_swarm_witness_run.py' -v
~~~

Windows 11，CPython 3.12.16，实际先跑短限时，再独立复算。限时是配置值，不表示实际耗时。

| 限时 | 退出码 | 执行状态 | 原检查器结果 | evidence_sha256 |
| ---: | ---: | --- | --- | --- |
| 1 ms | 1 | execution_failed，timeout | 空 | `d6f66b29b98b8ca62c070ca2b84d576bd0694ea3a3c2f8a71d2ba97e47dcea88` |
| 10000 ms | 0 | completed | strict_counterexample，1 < 4 | `bf3def8b504b398aff13de3f4ea3ec63410b4bceafc39f02704bf45cf2cab0c6` |

在点 12 只有 5 + 7 一对。对照点 42 恰有 4 对，原检查器返回 `no_counterexample_found`。修订版文件给出的下界是 40，直接对该文件重放 12 得 `inapplicable`。此处没有替它填入父摘要，完整版本链以原案例包的 `replay-case-pack` 为准。以上仅复算有限计数谓词，未核实 `type1_distribution_half` 或任何渐近命题。

## 如何核对一次执行

1. 用 [原模块](../../research/swarm/swarm_cli.py) 的 `load_json_bounded` 读取两个 JSON 对象，沿用每份 256 KiB 上限。限于 `even_goldbach_lower_bound`、显式整数阈值、有限整数区间及 $2\le n\le 10^6$。使用 `freeze_candidate` 计算结构摘要。另将两份完整解析对象分别按 `canonical_bytes` 编码取 SHA-256，保留说明文字的变动。空白和键顺序不影响摘要。
2. 在可信仓库中运行。子进程只用固定的 `swarm_cli.py check-witness`，脚本按 LF 规范化后核对散列，与两份规范化输入一起写到临时目录。固定文件名，隔离 Python 导入路径，结束后清理。无用户指定的可执行文件，也不根据见证选择脚本。散列用于固定版本，父进程本身依赖可信的仓库代码。
3. 每次只启动一个子进程。限时为 1 至 60000 毫秒，默认 10000，由 `subprocess.run` 管理超时、终止和回收。文件准备、进程创建和清理可能在计时范围外。超时不自动重试。启动失败、非零退出、输出残缺或串版分别记为 `launch_error`、`nonzero_exit`、`invalid_output`，均与超时一样退出 1。输入不合要求、版本不符等前置错误退出 2，不生成复算凭据。
4. 正常结束后核对摘要、候选 ID、见证点、域、界和判词与返回计数的一致性。素数对只由原检查器计算。记录包括 Python 版本、平台、限时、输入与检查器摘要、状态和原结果。去掉 `evidence_sha256` 后对其余字段调用 `sha256_hex(canonical_bytes(record))` 即可复核。临时路径和耗时不入摘要。相同环境、输入、限时和结果可重复得到同一摘要。

两次实际运行的共同标识如下。

| 字段 | SHA-256 |
| --- | --- |
| checker_sha256 | `e81100497f5856fe4b9ce77e65364ffe975d3301b015abf64e8244e0a351c679` |
| candidate_digest | `8d60aba0fa947a2da0cbe0c87a67df11b4bcb40a96c2956c45d41f8e7fc43f3a` |
| candidate_sha256 | `18cb0fd2cd1978440079d21ceac9685c71c814e2a0d14d4050947707cac87e0c` |
| witness_sha256 | `72eb00c78ba78bed3797e204c76b200d3107b5f38b4c81155850d3e00957ee37` |

本地新增的 12 项测试通过。实际 1 ms 结果随调度变化，单测通过注入 `TimeoutExpired` 固定超时场景，包括异常已携带完整输出时的丢弃行为。正常重放、取等和出域均运行真实检查器。公开材料仅作回归，不计盲审，也不写 KB。
