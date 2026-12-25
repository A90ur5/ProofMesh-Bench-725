# #11 F1/F2 · 两人都审了旧版本怎么办？

在仓库根目录运行以下命令。仅用 Python 3.10+ 标准库，不向 PM 或 KB 写入记录。

~~~sh
python -B -m research.swarm.review_binding
python -B -m unittest discover -s tests -p "test_swarm*.py"
~~~

## 公开复算

基线为 [dev 的公开案例包](https://github.com/ProofMesh-org/ProofMesh-Bench-725/tree/dfa9ed819b91b8567f8be91d4dff19b374e3507e/research/swarm/examples/case_pack_b1_b2)。
[示例入口](../../research/swarm/review_binding.py) 调用 [replay_case_pack](../../research/swarm/swarm_cli.py)，保留原判。
旧见证 n=12 在修订版的 [40, 10000] 外，仍为 `inapplicable`。当前两条证据是该次 F3 复算和带版本的缺口卡。
身份、承诺、盐、意见、缺席和撤回均为公开模拟。没有发生实际撤回或异人盲审。

| 对象 | 规范 JSON 的 SHA-256 |
| --- | --- |
| 来源（完整 v1 输入） | `18cb0fd2cd1978440079d21ceac9685c71c814e2a0d14d4050947707cac87e0c` |
| v1 结构 | `8d60aba0fa947a2da0cbe0c87a67df11b4bcb40a96c2956c45d41f8e7fc43f3a` |
| 修订版 v2 结构 | `d2bb45bf5c395dc9b7371f247f620906e2a4d890658de3c56c226cd7fd4eb41e` |
| 消融版结构 | `251c1a23627606e92c3004d3b5d5ad1874d9f1ad55787ecfff1ae5c4da24e68b` |
| 整份模拟快照 | `850c0d50393be0889e6213e95fd77cedb05f55d5b579cefdbd6109b48d48e8dd` |

与原回放一致，先把 v1 的 `candidate_digest` 填入修订版和消融版的 `parent_digest`，再用 `freeze_candidate` 复算。
v1 与消融版的 `math_fingerprint` 相同，父记录不同。允许按指纹查重，禁止按指纹沿用旧评审。
单测先确认两份消融版意见能完成绑定，再仅把两份意见和相应承诺换成 v1，必须拒绝。两名评审意见彼此匹配仍可能一起审错版本。

| 场景 | 预期结果 | 含义 |
| --- | --- | --- |
| complete | `bound` | 两份揭示与当前承诺、版本和身份映射一致，0/2 条证据待复查 |
| timeout | `pending` | 只收到一份，缺席不自动通过。两份均执行失败也待审 |
| withdrawal | `needs_recheck` | 从来源经 v1 传到修订版和消融版，含根共四个节点，当前 2/2 条证据待复查 |
| 两份判词不同（单测） | `arbitration` | 转人工。若同时受撤回影响，优先标记复查并保留 `needs_arbitration` |

仅撤回消融版不影响其兄弟版本。报告 `paths` 为每个受影响节点给出一条最短依赖路径，等长时按摘要序列字典序选取。
重复撤回根只计一次。未知根、循环、悬空依赖、串版、回避冲突或承诺不符会报错退出。

## 保管端接入

可从 `example()` 返回的快照和揭示列表查看完整字段。使用真实材料时保管方应在揭示前独立保存快照摘要，核对时从独立记录读取。无参演示在内存里生成摘要，仅用于回归。

~~~sh
python -B -m research.swarm.review_binding --snapshot snapshot.json --expected-sha256 "$PIN" --reveals reveals.json --withdrawn withdrawn.json
~~~

三个文件均为 UTF-8 JSON 对象，沿用 `load_json_bounded` 的 256 KiB 单文件上限。

1. `snapshot.json` 包含带摘要的 `candidates`、当前摘要 `current`、来源摘要列表 `sources` 和每一版的额外依赖列表映射 `depends_on`。父依赖从候选自动加入。每条 `evidence` 都要有当前摘要及记录内容。
2. 同一快照还含 `author`、`objectors`、参与人到持有人的映射 `holders` 和至多两份 `commit_review` 产生的 `commitments`。保管方提供规范且稳定的身份标识。评审须回避作者、提出反驳者及其持有人，彼此也不能共用持有人。用 `digest(snapshot)` 对完整快照取摘要，覆盖结构字段之外的正文和映射。
3. `reveals.json` 形如 `{"reveals":[{"review":{...},"salt":"..."}]}`。保管方在截止时交付已收到的揭示，空列表也有效。逐一复算承诺，再由 `reveal_and_merge_reviews` 检查两人意见。报告不回显盐或判词。
4. `withdrawn.json` 形如 `{"withdrawn":[]}`，需独立提供核对时覆盖本图的最新撤回列表。`withdrawal_sha256` 记录去重排序后的实际输入，不能保证列表新鲜或完整。

此入口仅核对记录关联。保管方仍负责来源和身份真实性、脱敏隔离、提交顺序、超时与转派。真实材料及盐不可随回归样例发布。
程序不判断自然语言与形式字段的一致性，不证明证据内容正确，也不将任何状态升级为证明、否证或已复核的 KB 条目。
