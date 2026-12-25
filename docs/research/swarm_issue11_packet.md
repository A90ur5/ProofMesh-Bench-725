# F2 · 揭示前的有限见证评审材料

关联 [#11 的认领](https://github.com/ProofMesh-org/ProofMesh-Bench-725/issues/11#issuecomment-7997326009)。基线为 [dev@dfa9ed8 的公开案例](https://github.com/ProofMesh-org/ProofMesh-Bench-725/tree/dfa9ed819b91b8567f8be91d4dff19b374e3507e/research/swarm/examples/case_pack_b1_b2)。修订版的 `statement` 写明旧见证不适用，消融版提示旧反例应复现，见证的 `note` 给了解法和计数。即使删去作者和文件名，直接转发这些文本也会泄漏判词。

[review_packet.py](../../research/swarm/review_packet.py) 从结构重建一份只含单点问题的 `review.json`。原材料、版本关联、封存值及命令输出留在保管端。**本例已公开，只能作公开复核。**

## 离线复跑

在仓库根目录使用 Python 3.10+ 标准库。无参命令在临时目录逐版导出、校验并清理，输出 `mode=public_replay` 和三条保管记录。

~~~sh
python -B -m research.swarm.review_packet
python -B -m unittest discover -s tests -p 'test_swarm_review_packet.py' -v
~~~

以下为 CPython 3.12.16 实测的 SHA-256 前 12 位。完整值见命令输出，核验使用全部 64 位。

| 版本 | candidate_digest | packet_sha256 | source_sha256 |
| --- | --- | --- | --- |
| v1 | `8d60aba0fa94` | `7c450bcb7af7` | `0cdc2bcb7f06` |
| 修订 | `d2bb45bf5c39` | `281370bccba3` | `38077707f283` |
| 消融 | `251c1a236276` | `7c450bcb7af7` | `111a1b6be796` |

v1 和消融版提出同一个单点问题，交付字节相同。两者的父记录不同，所以用 v1 的封存值核验消融版必须失败。无参命令与 [原回放](../../research/swarm/swarm_cli.py) 一样，在内存中先给两个子版本填入 v1 的 `parent_digest`。文件模式读取给定版本，子版本原文件的父字段为空，保管方须先补入父摘要才能复现上表。

## 分开保管和交付

以下 PowerShell 示例只用公开 v1。保管方须在可信环境独立保存首次导出的记录，交付前用原记录的 `pin` 复核。不要重新导出并以新值替代旧值。

~~~powershell
$d = 'research/swarm/examples/case_pack_b1_b2'
$folder = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N'))
$record = python -B -m research.swarm.review_packet export "$d/candidate_v1.json" "$d/witness_small.json" $folder | ConvertFrom-Json
if ($LASTEXITCODE) { throw 'export failed' }
python -B -m research.swarm.review_packet verify "$d/candidate_v1.json" "$d/witness_small.json" $folder --pin $record.pin
if ($LASTEXITCODE) { throw 'verify failed' }
Get-Content -LiteralPath (Join-Path $folder 'review.json')
~~~

- 输入沿用 `load_json_bounded`，每个文件至多 256 KiB。只接受 `even_goldbach_lower_bound`、显式阈值等于下端点、约定的偶数量词和一致的目标界。区间端点和见证均在 2 到 1,000,000 之间，只接受严格整数。
- 评审者只收到固定文件名下经核对的正文。判定给定的 $n$ 是否为闭区间内的偶数，若适用，按 $p\le q$ 计满足 $p+q=n$ 的素数对，$p=q$ 只计一次，与 `min_pairs` 比较。保留奇数和域外输入供评审者判断。没有转交假设清单，因此这一步不能裁决条件性推导或渐近命题。
- 保管记录 `binding` 含原 `freeze_candidate` 的结构版本、解析后完整 `[candidate, witness]` 的规范 JSON 摘要和交付字节摘要（含结尾 LF）。`pin` 是 `binding` 的规范 JSON 摘要。前两项不区分源文件的缩进和键序，交付字节则须完全匹配。保管方在交卷前不公开记录及原路径，揭示后按版本关联评审。
- 导出独占新目录。校验要求该目录只有 `review.json`，拒绝目录或文件链接、Windows 重解析点、多重硬链接、换包及附加字节。失败即停止交付。12 项测试覆盖自由文本注入、版本替换、文件变动、命令行往返和有限计数边界。修订版中 12 出域、40 失败、46 恰好达标、47 为奇数。

## 证据边界

只在静止、可信的本地工作区核对目录和文件正文。上层路径、文件系统附加属性或数据流、传输记录、公开检索、数字本身可识别等风险须另行处理。仅传核对过的内容，勿打包目录、转发控制台记录或公开仓链接。封存值不能证明身份、时序或人员独立性。无法保证隔离时标为公开复核。这里没有执行真实盲审、自动判分、入库或改写已有样例。
