# INT-2 · 先冻结有序候选，再按题复算

对应 #60。基线为 dev 的 `dfa9ed819b91b8567f8be91d4dff19b374e3507e`。仅用 #49 的三道公开合成题和 #36 的公开负控。

## 结果

[原回放](../amplifier/replay_bench.py#L254-L277) 在遍历后按隐藏答案选择 best。这里保留原始候选次序，预定 k=2。第一轮每题取发布清单中的首个种子，后续种子不替换首轮。每题 200 次匿名化的首个完整命中位置都相同。

| 匿名题 | 首个命中位置 | Top-1 | Top-2 | 简单基线 | 答案择优诊断 |
| --- | --- | --- | --- | --- | --- |
| Q001 | 3 | 0 | 0 | 1 | 1 |
| Q002 | 无 | 0 | 0 | 1 | 0 |
| Q003 | 2 | 0 | 1 | 1 | 1 |
| 首轮固定分母 3 | | 0 | 1 | 3 | 2 |
| 含首轮的 600 次重复 | | 0 | 200 | 600 | 400 |

Q002 需要两个前提，当前搜索只产生单前提。简单基线取所有无消费者的可导事实为前提，结论取唯一既未导出又无可见生产者的所需事实。没有唯一缺口就弃答。这个基线只看可见图，并接受同样核验。它全中暴露了合成图的结构线索，不能外推到真实题。#49 原探针 200 种子的 Top-1 至 Top-5 为 0、200、400、400、400，按答案择优 400，与[仓内记录](../relation_evidence/data/e1-top1-probe.json)逐字段一致。

## 复跑

从仓库根目录运行。下面是公开演示的四个独立进程，使用新建临时目录。生产隔离需要保管方独立保存 key、两次输出的摘要和时间顺序，候选端只能读 pack。合成样例和源码公开，单机演示没有提供访问隔离或可信时间戳。

~~~sh
D=$(mktemp -d)
K=$(python -B -m research.ranked_replay prepare --seeds 200 --pack "$D/p" --key "$D/a")
F=$(python -B -m research.ranked_replay freeze --pack "$D/p" --k 2 --frozen "$D/f")
for phase in score verify; do
  python -B -m research.ranked_replay "$phase" --pack "$D/p" --key "$D/a" --frozen "$D/f" --key-sha256 "$K" --expected-sha256 "$F" --report "$D/r" || exit 1
done
python -B -m research.relation_evidence.e1_top1_probe --seeds 200 --out "$D/original.json"
python -B -m unittest discover -s tests -p test_ranked_replay.py -v
~~~

Windows PowerShell 可用以下命令，Python 3.12.16 实测。输出只允许新建文件。

~~~powershell
$d = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N')))
$kh = python -B -m research.ranked_replay prepare --seeds 200 --pack "$d/p" --key "$d/a"
$fh = python -B -m research.ranked_replay freeze --pack "$d/p" --k 2 --frozen "$d/f"
foreach ($phase in 'score','verify') {
  python -B -m research.ranked_replay $phase --pack "$d/p" --key "$d/a" --frozen "$d/f" --key-sha256 $kh --expected-sha256 $fh --report "$d/r"
  if ($LASTEXITCODE) { throw $phase }
}
~~~

| 规范 JSON（无末尾换行） | SHA-256 |
| --- | --- |
| 合成答案及题包绑定 K | ef3e6cd8eafe1c7100441af13ff78b31a63354ecebe0cdf68be0926e0be93900 |
| 冻结 F | 7b924636eb39b8ee9e693c35b5f815477b0538836b09c87cc03f8fea8182f270 |
| 复算报告 | e7ed2917ad955c9184d5cbee9909140a1f73b4e41e722ae3cf9f53363c8d75e8 |

## 对接与边界

- `prepare` 把隐藏步映射到匿名空间，候选端没有隐藏引理、原题名或反向表。发布包按题号和种子给出完整有序清单。答案固定同一清单和包摘要。评分按清单逐条对齐，拒绝缺行、换题、重复试次。
- `freeze_ranked(pack, rows, k=..., run_id=..., model_id=..., version_sha256=...)` 返回快照。用 #36 的 `digest_obj` 独立保存整份快照摘要。数组下标从 1 开始计名次，冻结完整前提列表、结论、轨迹、否决标记及简单基线。默认版本摘要覆盖 #49 的四个代码摘要、本生成文件原始字节摘要和搜索参数。修改代码或换行可能改变 F。评分端要求外部预期摘要，不能从待检文件重建信任锚。
- #61 可绑定 `(frozen_sha256, item_id, seed, candidates 或 simple, candidate_id)`。按组分配 run_id。候选数组字段见 [freeze.py](freeze.py)，每个候选的 premises 和 conclusion 组成陈述。合成题最多五个候选，1 ≤ k ≤ 5。路径证据缺失用空列表，无答用空候选数组和显式状态。结构错误拒收，不能静默缩分母。该旁路不改 #36 单答格式，也不替 #40 判预算或填用量。
- 评分端不调用搜索。按可见节点做轨迹审计和严格 AND 闭包，复用 `check_full_reconstruction`。诊断字段 `diagnostic_reconstruction_rank` 只看原完整重建条件，遍历全部候选。主表另要求引用节点可重放、候选前提均来自 U，且实验检查通过。缺路径、未知 ID、路径不能复现、缺答案均不得晋升。只用候选标记作否决，不能凭自报通过。
- #48 实验限单槽有限蕴含图。U 为可见事实和规则，D 为目标，C 为隐藏桥。仅在相应前提可得时才分别加入 S 或 C 的结论，检查 U+S 能否推出 D、U+C 能否推出 S 的结论。另从 U+D 反查 S，命中记重述。若保管方无法确认反查规则完备，阴性记 reverse_unknown。多槽、假设未处理、目标原已闭合等记 verification_pending。有限闭包没有 Lean 内核效力，规则待封题前确认。
- 报告逐题给出各候选原因、名次和实验布尔值。主表按前 k 个判定，零命中、空答、拒答、超时、不可测、缺证据、核验未决和反查未决都保留分母。复算逐字段比对整份报告。测试还将 #36 公开母版中的四个负控投影为一律作答可导，全部记 false_accept，零晋升。只检查内容路径，不参与正式盲测、真实用量或数学正确性裁决。
