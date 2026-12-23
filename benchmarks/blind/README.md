# `benchmarks/blind/` — #36 盲测集工具（pm-blind）

30 题真实数学盲测集的 schema、封存/发布/泄漏检查/冻结/评分/复算工具与合成示例。
**正式题目、答案、盐不在本目录，也不在本仓。** 流程、判据与局限见 [`docs/BLIND_SET.md`](../../docs/BLIND_SET.md)。

```sh
# 离线全流程演示（合成示例）
python3 benchmarks/blind/tools/blind.py demo \
  --example-dir benchmarks/blind/examples/synthetic --out-dir /tmp/pm-blind-demo

# 全部子命令
python3 benchmarks/blind/tools/blind.py --help
```

| 路径 | 内容 |
| --- | --- |
| `schema/` | `item`（母版题）、`public_item`（候选可见题）、`response`（作答）、`commitment`（封存承诺）、`documents`（母版/封存包/可见包/作答文件/冻结回执/评分报告） |
| `blindlib/` | `canonical`（规范化与判等）、`validate`（标准库 JSON Schema 子集校验）、`profiles`（分布/去重/隔离）、`seal`、`publish`、`leakcheck`、`freeze`、`score`、`verify`、`demo`、`cli` |
| `tools/blind.py` | CLI 入口 |
| `examples/synthetic/` | 合成母版 `master.json`、候选作答 `candidates.json`、候选侧索引/缓存、`expected/` 全流程产物、`for_issue40/` |

只依赖 Python 标准库（3.11+）；不 import `research.amplifier`。Windows 上把 `python3` 换成 `python`。
