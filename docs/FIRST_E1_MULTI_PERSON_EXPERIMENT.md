# 第一次数学可行性多人实验（10 题离线单轮 E1）启动与测试说明

> 依据：`#48` V2.2 总架构、`#36` 盲测封存规范（`docs/BLIND_SET.md`）、`#60` 冻结复算（`research/ranked_replay/README.md`）、`#61` 三组适配与 `#62` 总装清单（`docs/INT4_ASSEMBLY_CHECKLIST.md`）。  
> 范围说明：**本手册定义“第一次数学可行性多人实验”（离线单轮 E1 盲测）**，**不需要线上 Host（`#38`）权限，也不涉及未授权付费调用（`#40`）**。  
> 校验状态：本文档全部 `blind.py`、`research.ranked_replay`、`research.blind_three_arm.cli` 命令均已通过双子 Agent 演练及 10 题 `--profile calibration` 端到端实测验证。

---

## 1. 测试目标

### 核心研究问题
> 在真实数学证明中隐藏一条关键中间引理（或构造等价/缺前提/错用负例）后，725 工具链能否仅凭允许看到的材料，自主把一条**真正有效、非重述、前提齐全**的替代引理排到第 1 位（Top-1），并经独立验证者复算通过？

### 四大验收目标
1. **防作弊与评分链路成立**：先冻结后评分，改题、换序、改 `k`、篡改载荷、省略前提、目标重述均被自动拦截，无假例晋升。
2. **产出真实盲题基线成绩**：在同一批 10 道盲题、相同可见材料下对比 725 系统与**固定简单基线**的逐题 Top-1 / 固定 Top-k 命中（严禁用“按答案择优率”冒充自主发现率）。
3. **准确定位失败归因**：所有未命中项逐题归因到「检索未召回 / 排序未进 Top-1 / 前提补证不足 / Lean 核验未闭合 / 负例误收」，用于指导下一轮研发。
4. **诚实结案口径**：**允许零命中或证据不足正常结案**；若可评题不足 8/10、出现泄漏或冻结失效，则判定本轮无效，立即停下修接口或换题，**不得强行宣称增益**。

---

## 2. 测试时长与节奏安排

- **正式实测窗口总时长：约 2.5 – 3 小时**（不含前置 `#62` 独立复跑与 `#36` 双人复核的 0.5–1 天准备期；如需跨时区异步执行，阶段 1–2 可放宽至 24 小时截止冻结）。

| 阶段 | 建议时长 | 主要动作 | 产出物 / 里程碑 |
|---|---|---|---|
| **阶段 0：开场与发包** | **15 分钟** | 保管人确认 `leak-check` 通过，公布公开包与 `commitment.json`（含集合/顺序承诺 SHA-256）；宣布 `k`、单题超时与截止时间 | 公开可见包 + 承诺摘要 |
| **阶段 1：独立生成与搜索** | **90–120 分钟**（单题限时 10–15 分钟） | 各执行人/对照组在隔离环境下跑完 10 题，同时跑固定简单基线 | 各组原始有序候选与日志 |
| **阶段 2：强制冻结提交** | **15 分钟** | 截止前运行 `freeze` 生成冻结快照并公开提交 `frozen.json` 文件 SHA-256 及内部 `responses_sha256`（逾期记 `timeout`） | 冻结快照 + 公开冻结摘要 |
| **阶段 3：独立评分与复算** | **30 分钟** | 保管人核对冻结摘要后运行 `score` 与 `verify`，核对零篡改、零泄漏并汇总固定分母主表 | 脱敏评分报告 + `verify` 通过 |
| **阶段 4：失败复盘与结案** | **20–30 分钟** | 公布脱敏聚合表，逐类归因失败环节，决定是否进入下一轮优化或 30 题正式集（`formal-30`） | 脱敏结论单（发回 `#48` / `#62`） |

---

## 3. 测试项目（4 大模块）

### 项目 A：首测 10 题构成与 `calibration` 隔离红线
建议从 `#36` 仓外草稿中经双人复核筛选 10 题（全部匿名化、统一题面模板 `bridge-v1`）：
- **隐藏关键引理题（5–6 题）**：隐藏真实证明中的一条关键中间步，检验能否仅凭可见前提推出有效替代引理。
- **结构 / 参数迁移题（2 题）**：微调条件或范围，检验是否理解前提依赖而非死背原文。
- **对抗负例题（2–3 题）**：覆盖缺必要前提、循环/等价重述或不成立推广，检验评分器与系统是否守住零误收底线。

> **`--profile calibration` 强制规则**（对应 `benchmarks/blind/blindlib/profiles.py`）：
> - 母版必须显式设置 `"profile": "calibration"` 与 `"split": "calibration"`（各题 `split` 亦须一致）；
> - 每道合格题必须满足 `status: "reviewed"`（第二人 `reviewer != author` 且 `verdict: "approved"`）与 `verification.method != "not_verified"`；
> - **来源族跨 split 隔离红线（`check_split_isolation`）**：同一 `source.family_id` **绝对禁止**同时出现在 `calibration`（首测 10 题）与后续 `formal-30`（正式 30 题）中！请为首测 10 题与正式 30 题提前切分互不重叠的 `family_id`。

### 项目 B：参测组别与对照设计
- **必测主对照（零额外付费即可跑通）**：
  1. **固定简单基线（Simple Baseline）**：仅看可见图谱/固定规则生成候选，用于同步检测题面是否泄漏结构线索；
  2. **725 研究系统组（`pm-atlas` 语义图谱 + 路线搜索 + `relation_evidence` / Lean 核验）**。
- **可选扩展对照（人力与 `#40` 预算获批后按 `#61` 三组隔离框架并行加入）**：A 单 Agent / B 普通多 Agent / C 启用 725 的多 Agent（同模型同材料同总预算，B/C 并发一致）。

### 项目 C：防篡改与隔离合规检查（一票否决）
1. **公开包泄漏检查**：`blind.py leak-check` 必须返回 `ok: true`、`findings: []`；
2. **先冻结后评分**：先公布冻结摘要再 `score`，修改任一题作答后用原 `frozen.json` 评分必须触发退出码 `3`、`integrity_ok: false` 与 `tampered` 标记；
3. **禁止答案择优混入主表**：多轮种子中按答案择优的结果仅可单列作诊断。

### 项目 D：固定分母主表（严禁缩分母）
对外只发布脱敏聚合表，须逐项保留：总题数、可评题数（需 ≥ 8/10）、**Top-1 命中**、**固定 Top-k（如 `k=2`）命中**、**固定简单基线命中**及配对胜负（仅系统胜 `W` vs 仅基线胜 `L`）、数学误收数、漏前提拦截数、重述拦截数、空答/超时数、拒答数、不可测/证据不足数、实测耗时与 Token 用量（未实测标 `not_measured`，禁止填 `0`）。

---

## 4. 四角色严格分离分工

| 角色 | 建议人选 | 核心职责 | 硬性禁止 |
|---|---|---|---|
| **① 题库保管人** | `@YufeiV`（`#36` 既有认领） | 维护仓外母版、执行 `seal` / `publish` / `leak-check`、在候选冻结后独立 `score` / `verify` | 不得兼任第二复核人；不得向 GitHub/群聊泄漏答案、盐、可逆映射或完整 `score_report.json` |
| **② 独立第二复核人** | **待认领（≠ `@YufeiV`）** | 逐题复核首测 10 题的陈述、来源版本、许可、判据、真假与防泄漏状态，签 `approved` | 不得兼任出题人或该题候选生成执行人 |
| **③ `#62` 独立复跑者** | **待认领（≠ 总装负责人）** | 在干净环境检出与总装完全相同的 `dev` SHA，自行编译三件套，运行 `research.assembly.cli run --role rerunner` | 不得复用总装负责人的输出目录、二进制或环境变量 |
| **④ 候选生成 / 基线执行人** | 1–3 名参与者 | 仅读公开可见包与两份作答 schema，按预定 `k` 与预算生成有序候选并**先冻结摘要** | 严禁访问答案、同源证明、可逆索引、评分缓存或其他组输出 |

---

## 5. 逐环节标准操作命令

以下均在仓根目录运行，且 **所有正式封存包、答案与输出目录必须放在 Git 工作树之外**。

### 环节 A：`#62` 独立复跑（角色 ③，与角色 ①/② 并行）

```sh
git fetch origin
git checkout <FINAL_DEV_SHA>
git status --porcelain   # 必须为空

# 在仓外目录自行编译 release 三件套（Windows 可加 +stable-x86_64-pc-windows-gnu）
export CARGO_TARGET_DIR=/path/outside/repo/pm-target-725
cargo build --release --manifest-path rust/Cargo.toml -p pm-atlas -p pm-math-core -p pm-parity-lab

export PM_ATLAS_BIN="$CARGO_TARGET_DIR/release/pm-atlas"
export PM_MATH_CORE_BIN="$CARGO_TARGET_DIR/release/pm-math-core"
export PM_PARITY_LAB_BIN="$CARGO_TARGET_DIR/release/pm-parity-lab"

python3 -m research.assembly.cli run --role rerunner --out-dir /path/outside/repo/int4-rerun
```

完成后将脱敏摘要（`head_sha`、`deterministic_sha256`、`report_sha256`、步骤统计、失败/跳过原因）回传至 `#62`，由维护者执行对齐与门禁判定：

```sh
python3 -m research.assembly.cli compare \
  --a /path/to/assembler/assembly-report.json \
  --b /path/to/rerunner/assembly-report.json \
  --out /path/outside/repo/int4-compare.json

python3 -m research.assembly.cli decide \
  --report /path/to/assembler/assembly-report.json \
  --rerun-report /path/to/rerunner/assembly-report.json \
  --gates /path/to/confirmed-gates.json \
  --out-dir /path/outside/repo/int4-decision
```

### 环节 B：首测 10 题校对、封存与发布（角色 ① + ②）

注意：`seal` 会在 `--out-dir` 下生成**两个文件**：私有 `sealed_bundle.json`（严禁公开）和可公开的 `commitment.json`；`publish` **不会自动复制 `commitment.json`**，需保管人手动复制到公开目录。

```sh
# 1) 校验母版（首测 10 题使用 calibration，正式 30 题使用 formal-30）
python3 benchmarks/blind/tools/blind.py validate-master \
  --master /path/outside/git/master-10.json --profile calibration

# 2) 保管端封存（输出目录必须在 Git 工作树之外；生成 sealed_bundle.json 与 commitment.json）
python3 benchmarks/blind/tools/blind.py seal \
  --master /path/outside/git/master-10.json \
  --out-dir /path/outside/git/custodian-10

# 3) 生成公开可见包，并手动将 commitment.json 复制到公开目录供候选方核对
python3 benchmarks/blind/tools/blind.py publish \
  --bundle /path/outside/git/custodian-10/sealed_bundle.json \
  --commitment /path/outside/git/custodian-10/commitment.json \
  --out /path/outside/git/public-10/pack.json
cp /path/outside/git/custodian-10/commitment.json /path/outside/git/public-10/commitment.json

# 4) 泄漏检查（--bundle 必须传私有 sealed_bundle.json，--pack 传公开 pack.json）
python3 benchmarks/blind/tools/blind.py leak-check \
  --bundle /path/outside/git/custodian-10/sealed_bundle.json \
  --commitment /path/outside/git/custodian-10/commitment.json \
  --pack /path/outside/git/public-10/pack.json \
  --dir /path/outside/git/public-10 \
  --out /path/outside/git/custodian-10/leak_report.json
```

> **分发提示**：若候选方与仓库完全隔离，除 `pack.json` 与 `commitment.json` 外，请同时分发两份 schema 文件：`benchmarks/blind/schema/documents.schema.json`（外层包装 `ResponsesDoc`：`pm-blind/responses/v1`）和 `benchmarks/blind/schema/response.schema.json`（单题作答字段）。

### 环节 C：候选生成与先冻结（角色 ④）

1. 生成侧**只读** `/path/outside/git/public-10/` 与两份作答 schema。
2. 作答文件 `responses.json` 须符合 `documents.schema.json#/$defs/ResponsesDoc`（无 `empty` 状态值；显式弃答用 `refused`、`timeout` 或 `error`）。
3. **真实用量门禁**：`usage.tokens_used` 为 `null` 时评分端会直接判 `unmeasurable`（`missing_usage`），不会拿 `tokens_estimated` 凑数；如需统计有效命中率，请如实填报实测用量。
4. 在接触任何评分前运行 `freeze` 冻结作答，并公布 `frozen.json` 文件 SHA-256 及内部 `responses_sha256`：

```sh
python3 benchmarks/blind/tools/blind.py freeze \
  --responses /path/outside/git/runner-10/responses.json \
  --pack /path/outside/git/public-10/pack.json \
  --out /path/outside/git/runner-10/frozen.json
```

### 环节 D：独立评分与复算（角色 ①）

```sh
# 1) 正式评分（防篡改失败时仍会落盘留痕，务必同时检查退出码 == 0 且 integrity_ok == true）
python3 benchmarks/blind/tools/blind.py score \
  --bundle /path/outside/git/custodian-10/sealed_bundle.json \
  --commitment /path/outside/git/custodian-10/commitment.json \
  --pack /path/outside/git/public-10/pack.json \
  --frozen /path/outside/git/runner-10/frozen.json \
  --responses /path/outside/git/runner-10/responses.json \
  --out /path/outside/git/custodian-10/score_report.json

# 2) 独立复算校验
python3 benchmarks/blind/tools/blind.py verify \
  --bundle /path/outside/git/custodian-10/sealed_bundle.json \
  --commitment /path/outside/git/custodian-10/commitment.json \
  --pack /path/outside/git/public-10/pack.json \
  --frozen /path/outside/git/runner-10/frozen.json \
  --responses /path/outside/git/runner-10/responses.json \
  --report /path/outside/git/custodian-10/score_report.json \
  --out /path/outside/git/custodian-10/verify_report.json
```

> **保密提醒**：完整 `score_report.json` 含诊断性 `content_verdict` 与 `missing_premises` 字段，**保管端严禁直接公开完整报告**，对外只应发布脱敏聚合 `summary`。

---

## 6. 实战注意事项（来自双子 Agent 与终验实测）

- **母版与作答 schema 细节**：母版负例无 `proof_body` 时应省略该键（不要填 `null`），`second_review.notes` 须 ≥ 12 字符；候选方 `responses.json` 每条须带 `"schema": "pm-blind/response/v1"`，`usage` 内耗时字段名为 `duration_ms`（非 `wall_time_ms`）。
- **两套 SHA-256 口径**：CLI 输出的 `pack_sha256`、`report_sha256`、`frozen_sha256` 以及 `research.ranked_replay` 的规范 JSON 摘要均基于**去末尾换行的规范化 JSON**，不同于磁盘文件原始字节 SHA-256；交接核对时请注明口径。
- **`unqualified` 题的分母说明**：`publish` 默认排除 `unqualified` 题，但 `score` 总分母 `items_total` 仍包含封存母版中的 `unqualified` 题（记为 `unmeasurable / no_response`），对外汇报时应与公开包题数分开说明。
- **泄漏报告显示**：`leak_report.json` 中 `files_scanned` 会固定包含 `"public_pack.json"`（表示对 `--pack` 参数内容的检查），与目录扫描条目并列，并非目录中多出了文件。
- **Windows PowerShell 查看 UTF-8**：PowerShell 5.1 下查看报告中文内容时请使用 `Get-Content -Encoding UTF8`。
- **正式 30 题升级条件**：10 题首测不得宣称完整 30 题验收；正式 30 题（10 隐藏引理 / 10 迁移 / 10 负例，至少 5 个来源族，单族最多 6 题）单独使用 `--profile formal-30` 且须通过 `check_split_isolation`。

### 关联演练与扩展入口
- 合成盲测一键演练：`python3 benchmarks/blind/tools/blind.py demo --example-dir benchmarks/blind/examples/synthetic --out-dir /path/outside/git/blind-demo`
- 三组离线适配演练：`python3 -m research.blind_three_arm.cli run --out-dir /path/outside/git/int3-demo`（仅合成样例）
- 有序候选冻结四阶段演示：`python3 -B -m research.ranked_replay --help`（见 `research/ranked_replay/README.md`）
