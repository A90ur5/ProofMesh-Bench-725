# 第一次数学可行性多人实验（10 题离线单轮 E1）启动与分工手册

> 依据：`#48` V2.2 总架构、`#36` 盲测封存规范（`docs/BLIND_SET.md`）、`#60` 冻结复算（`research/ranked_replay/README.md`）、`#61` 三组适配与 `#62` 总装清单（`docs/INT4_ASSEMBLY_CHECKLIST.md`）。  
> 范围说明：**本手册启动的是“离线单轮 E1 盲测”（验证隐藏关键引理后的自主替代与排名能力）**，**不需要线上 Host（`#38`）权限，也不涉及未授权付费调用（`#40`）**。

---

## 1. 当前工程就绪状态

截至本手册合入 `dev`：

- **核心工程 PR 已全部合入 `dev`**：
  - `#35` 语义提取与固定源复核（PR `#58`，已修复 `source_recheck=None` 绕过漏洞并补全回归）；
  - `#37` 两轮反馈回放与断点恢复（PR `#43`）；
  - `#55` 可选 Rattle/AnTT 跨系统对照（PR `#57`，默认关闭，不计入首测）；
  - INT-1 `#59`（PR `#76`）、INT-2 `#60`（PR `#63`）、INT-3 `#61`（PR `#75`）、INT-4 `#62`（PR `#77`、`#78`）。
- **外部 `goldbach-atg` 相关内容已清理完毕**（Issue `#31/#32/#39` 与 `dev` 下 29 个文件及文档引用已移除）。
- **开测前仅剩人工独立门禁（工程代码已无法替代）**：
  1. `#62` 独立复跑者（≠ 总装负责人）在干净环境复跑并回传 `report_sha256`；
  2. `#36` 题库保管人与独立第二复核人（≠ 出题人）复核并封存首测 **10 题**、发布无答案公开题包；
  3. 候选生成与对照组执行人（严格与题库保管人隔离）。

---

## 2. 四角色严格分离分工

| 角色 | 建议人选 | 核心职责 | 硬性禁止 |
|---|---|---|---|
| **① 题库保管人** | `@YufeiV`（`#36` 既有认领） | 维护仓外正式母版、优先从草稿筛选 10 道首测题、执行 `seal` / `publish` / `leak-check`、在候选冻结后独立 `score` / `verify` | 不得兼任第二复核人；不得向 GitHub/群聊泄漏题面答案、盐或可逆映射 |
| **② 独立第二复核人** | **待认领（≠ `@YufeiV`）** | 逐题复核首测 10 题的陈述、来源版本、许可、判据、真假与去泄漏状态，签署 `review.status = approved` | 不得兼任出题人或该题候选生成执行人 |
| **③ `#62` 独立复跑者** | **待认领（≠ 总装负责人）** | 在干净环境检出与总装完全相同的 `dev` SHA，自行编译三件套，运行 `research.assembly.cli run --role rerunner`，交回脱敏报告与 `report_sha256` | 不得复用总装负责人的输出目录、二进制或环境变量 |
| **④ 候选生成 / 基线执行人** | 1–3 名参与者（可按 A/B/C 或单组 725 + 固定简单基线分工） | 仅读取保管人发布的公开可见包，在预设预算和候选数 `k` 下生成有序候选列表并**先冻结摘要** | 严禁访问答案、同源证明、可逆索引、评分缓存或其他组输出 |

> **首测建议**：优先跑 **10 题离线单轮 E1（系统 vs 固定简单基线）**；同预算三组（A 单 Agent / B 普通多 Agent / C 725 多 Agent）若需真实付费模型调用，须另在 `#40` 获书面预算授权后再开。

---

## 3. 逐环节标准操作命令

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

完成后将脱敏的 `assembly-report.json` 摘要（`head_sha`、`deterministic_sha256`、`report_sha256`、步骤统计、失败/跳过原因）回传至 `#62`，由维护者执行对齐与门禁判定：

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

```sh
# 1) 校验母版（10 题校准/首测可先用 calibration，正式 30 题使用 formal-30）
python3 benchmarks/blind/tools/blind.py validate-master \
  --master /path/outside/git/master-10.json --profile calibration

# 2) 保管端封存（输出目录必须在 Git 工作树之外）
python3 benchmarks/blind/tools/blind.py seal \
  --master /path/outside/git/master-10.json \
  --out-dir /path/outside/git/custodian-10

# 3) 生成公开可见包并做泄漏检查
python3 benchmarks/blind/tools/blind.py publish \
  --sealed /path/outside/git/custodian-10/sealed.json \
  --out-dir /path/outside/git/public-10

python3 benchmarks/blind/tools/blind.py leak-check \
  --bundle /path/outside/git/public-10/bundle.json \
  --candidate-dir /path/outside/git/public-10
```

> **提示**：`#60` 复跑发现合成图里简单基线 3/3 命中暴露了结构线索；复核首测 10 题时请重点检查匿名题面、声明名和拓扑是否直接泄漏目标。

### 环节 C：候选生成与先冻结（角色 ④）

1. 生成侧**只读** `/path/outside/git/public-10/`。
2. 预先锁定模型/方法版本、候选上限 `k`（例如 `k=2`）与预算上限。
3. 使用 `benchmarks/blind/tools/blind.py freeze` 或 `research.ranked_replay` 冻结有序候选与 SHA-256 摘要，并**在接触任何评分前**把冻结 SHA-256 公布给保管端（或评论留证）。

### 环节 D：独立评分与复算（角色 ①）

```sh
python3 benchmarks/blind/tools/blind.py score \
  --sealed /path/outside/git/custodian-10/sealed.json \
  --frozen /path/outside/git/frozen-10/frozen.json \
  --expected-freeze-sha256 <FROZEN_SHA256> \
  --out-dir /path/outside/git/score-10

python3 benchmarks/blind/tools/blind.py verify \
  --sealed /path/outside/git/custodian-10/sealed.json \
  --frozen /path/outside/git/frozen-10/frozen.json \
  --score /path/outside/git/score-10/score.json \
  --expected-freeze-sha256 <FROZEN_SHA256>
```

---

## 4. 报告主表与结案判据

每次公开汇报只发布脱敏聚合表，**禁止在未满足门禁时宣布自主增益**：

- 固定分母主表须保留：总题数、可评题数、首选命中（Top-1）、固定 `Top-k` 命中、固定简单基线命中、错答/误收、空答、超时、拒答、不可测/证据不足、实测用量（无真实用量记 `not_measured`）。
- **零命中或证据不足可以正常结案**；但若连已知正确的公开校准输入都不能通过，先停下修接口。
- 泄漏题永久退出盲测池，不得再次作为新盲题使用。
- 正式 30 题（10 隐藏引理 / 10 迁移 / 10 负例，至少 5 个来源族，单族最多 6 题）单独用 `--profile formal-30` 验收；10 题首测不得宣称完整 30 题验收。

### 关联接口（供后续三组对照）

- 三组离线适配演练：`python3 -m research.blind_three_arm.cli run`（仅合成样例）；
- 有序候选冻结四阶段演示：`python3 -B -m research.ranked_replay --help`（见 `research/ranked_replay/README.md`）。
