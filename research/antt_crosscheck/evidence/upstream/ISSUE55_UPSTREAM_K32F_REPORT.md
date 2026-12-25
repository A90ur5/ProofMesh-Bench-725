# Issue #55 核查报告：固定 Rattle 提交 AnTT/Mathlib 上游流程与能力边界

- 核查对象：`anthropics/rattle` 固定提交 `3237c1496bb7566637d2bacf51c67d8c984d4e56`
  - `Initial release`，作者 Sujay Jayakar，提交时间 `2026-12-17T18:59:25Z`（`2026-12-17 10:59:25 -0800`），无父提交（root commit），是仓库根提交。
  - 获取方式：由 lead 提供完整 git bundle（154,493,513 bytes，SHA-256 `6c6c3d069bdbb3fc9540b042ca151f11657a7eb6660cb79f778c0f31a809b330`），在 VPS Linux 隔离目录 clone/checkout（`git bundle verify`：`is okay`，complete history，sha1）。`git rev-parse HEAD` = `3237c1496bb7566637d2bacf51c67d8c984d4e56`，结束时 `repo` 的 `git status --porcelain` 为空。
- 执行环境：VPS（`vps` 别名，x86_64 Linux，Debian 内核 `6.1.0-41-amd64`，4 核，7.4 GiB 内存 + 8 GiB swap；测试时可用磁盘约 13–18 GB）。
- 隔离与合规：全部写入仅限 `/tmp/proofmesh-725-issue55-upstream-k32f`（下记 `$BASE`）。未修改任何既有仓库/主仓，未装全局依赖（`~/.rustup/toolchains` 仍只有原有 `stable`，未新增全局 toolchain；`~/.cache/mathlib` 未创建；全局 `~/.cargo` 的 `registry`/`bin`/`config.toml` 未改动），未使用任何生产凭据或代理订阅，未读取 E1/E2 封存题，未评论 Issue、未 push、未提交整库缓存。VPS 现有 Lean 4.36.0 仅被只读调用编译器二进制、输出写入本隔离目录。

---

## 1. 固定版本与能力结论

### 1.1 版本锁定（精确值）

| 组件 | 固定版本 / 提交 | 锁定位置与证据 |
|---|---|---|
| Rattle / AnTT | `3237c1496bb7566637d2bacf51c67d8c984d4e56`（Initial release） | bundle / git checkout；上游声明 Research preview、Not maintained and not accepting contributions、not security audited（根 `README.md`） |
| Lean | **4.35.0**（`Lean (version 4.35.0, x86_64-unknown-linux-gnu, commit eb6cafb7290e8bd5f2937522d8d804f58f02bafc, Release)`） | `README.md` 要求 Lean 4.35.0；`tools/run.sh:45` 硬校验 `"$lean" --version` 含 `version 4.35.0,`，否则 exit 2。`antt/mathlib/` 自身**没有** `lean-toolchain` 文件；`tools/run.sh:40-41` 在 `CHECKOUT` 目录执行 `lean --print-prefix` 并用该 `lean` |
| Lean 发行包 SHA-256 | `7289597a44543246c9227b8cae501767e095ce17f6d448b95fc4a8dc97268f6d`（`lean-4.35.0-linux.tar.zst`，594,481,375 bytes） | `antt/mathlib/NOTICE.md` 第 66 行，与 GitHub 官方 asset `634574462` 的 `digest` 完全一致（本地下载包实测 SHA-256 相同） |
| Mathlib（`antt/mathlib` 库） | `56a005855ea17e0b0958f73ec801ae140b0a1679` | `antt/mathlib/NOTICE.md` 第 9、67 行；该 Mathlib 提交的 `lean-toolchain` 为 `leanprover/lean4:v4.35.0`；本次实测 checkout 的 HEAD 即此 SHA |
| Mathlib 的 Lean 依赖（`lake-manifest.json` @ `56a00585`） | `batteries` `66e469188fe07963e5cf666c7d4433f45b8131c5`；`aesop` `4a174c490d8707121c4a9290800489f105d85e07`；`Qq` `dce0ad79c486cb1fb504af04f953c3466b0c6db8`；另有 `plausible dfa4f381...`、`LeanSearchClient d6b4c7be...`、`importGraph a41f0e9a...`、`proofwidgets df72b022...`（均 Apache-2.0）、`Cli c24fe607...`（MIT） | 实测拉取并 checkout 到 `.lake/packages/` 的 HEAD 均与上述精确一致；与 `NOTICE.md` 表格一致 |
| grh-lean | `72fead10`（其 `grh/src` git tree `55fe9c6cb2e5be421c5871e772b6d736ecb5d164`） | `antt/mathlib/README.md`、`NOTICE.md`；`tools/run.sh:18` README 命令 `git checkout 72fead10` |
| Rust / Cargo | `nightly-2026-08-15`：`rustc 1.99.0-nightly (d453bdd8f 2026-08-14)`、`cargo 1.99.0-nightly (eb98b54bc 2026-08-11)` | `antt/rust-toolchain.toml`（`channel = "nightly-2026-08-15"`，`profile = "minimal"`，components `clippy, rustfmt`）；`antt/README.md` 称 “Rust 1.99 nightly”，脚注称未使用 nightly 专属特性、理论 stable 也可但未在 stable 测。宿主机原有 stable 为 `rustc 1.100.1`（本次未用宿主机 stable 构建 AnTT） |
| 构建配置 | release profile `lto = "fat"`, `codegen-units = 1`, `overflow-checks = true`；`edition = "2024"`，`resolver = "3"` | `antt/Cargo.toml`；README 也提醒 host 嵌入须开 `overflow-checks = true`（防整数回绕造出 `⊥` 证明） |

> 区分两个不同的 “mathlib”：AnTT 自带基础库 `antt/lib` 是从 mathlib `51e6992e` / Lean core `4.33.0-rc2` / Batteries `76e1c118` 等**手工转写**的（`antt/NOTICE.md` 第 11–13 行）；而 `antt/mathlib` 的库是从 Mathlib `56a00585` 经编译 `.olean` **机械翻译**的（`src -> third_party/mathlib/src`）。

### 1.2 精确安装与运行命令

**A. 构建 AnTT（上游 README 标准命令）**
```bash
# 在 <rattle>/antt 下（rustup 会按 rust-toolchain.toml 取 nightly-2026-08-15；还需 C 编译器以构建 mimalloc）
cargo build --release -p antt -p antt-core
```
产物：`target/release/antt` 与 `target/release/antt-core`（若设 `CARGO_TARGET_DIR` 则在该目录，或加入 `PATH`）。

**B. GRH 示例（`README.md` 原文命令）**
```bash
git clone https://github.com/lsernau/grh-lean && cd grh-lean && git checkout 72fead10
(cd grh && lake exe cache get && lake build)
path/to/antt/mathlib/tools/run.sh small grh ../work-small   # 注意：原文写的是 small grh，CHECKOUT 必须是含 .lake 且 lean 4.35.0 的构建目录
path/to/antt/mathlib/tools/run.sh grh grh ../work
```
- 注意：README 第 20 行写的是 `run.sh small grh ../work-small`，其中第 2 个参数 `grh` 是目录名（`CHECKOUT`），需 `cd` 后存在名为 `grh` 的 checkout 目录或传实际路径；`tools/run.sh` 第 30 行检查 `[ -d "$2/.lake" ]`。
- 复查预翻译 Mathlib 库（**完全不需要 Lean**）：`tools/run.sh library - ../work`（在 `repo/antt/mathlib/tools/run.sh` 下调用，需 PATH 能找到 `antt`/`antt-core`）。
- 环境变量：`ANTT`（指向含 `lib/` 的 AnTT 目录，默认找 `../antt` 或 `..`）、`JOBS`（线程数，默认 `nproc`）、`TASK_MEMORY`（`check.py` 传给 `antt`/`antt-core` 的每任务 `--memory-limit`，默认 `8GiB`）、`STEPS`（`--step-limit`，默认 `500000000`）、`BATCH_MB`（默认 `400`）。

**C. `run.sh` 支持的 7 个固定 target 与参数约束**
| target | CHECKOUT 要求 | 行为与硬编码范围 |
|---|---|---|
| `small` | 已 build、有 `.lake` 的 Lean 4.35.0 工程（含所需 olean） | 固定 `-m Init.Core -m Init.Data.Nat.Basic -m Mathlib.Order.Lattice -m Mathlib.Algebra.Ring.Defs`，`check.py ... --all`（全部须通过） |
| `grh` | `grh-lean` 的 `grh/` 子目录 build 后（还需 `Mathlib`/`Final`） | 固定 5 个定理 `riemannHypothesis riemannZeta_eq_zero_re LFunction_ne_zero_of_half_lt_re LFunction_eq_zero_re LFunction_eq_zero_re_of_isPrimitive Final.grh`，外加 `grh/src` 桥接定理 `grh`；检查这些定理不依赖 `ac` |
| `mathlib` | Mathlib 或依赖 Mathlib 的工程 build 后 | 全部 Mathlib（除 tactics 等被 `Dump.lean` meta 规则排除者）；未翻译/被拒的及依赖它们的列入 `left-out.tsv` 并从检查闭包剔除（`names` 为空，不传 `--all`，失败计数而非强制每个定理通过） |
| `base` | 同上 | 对 `tools/translate/base/NAMES.tsv` 的常量与 Lean 类型做核对（`TR_SIGS=1`，`--all`） |
| `client` | 已 build，且 `top/src/Lib.antt`、`coded`、`names` 存在 | 用库内已有定义，只翻译 `grh` 那组固定名字所缺的部分（`port/over.sh`），同样跑 5 定理 + `Final.grh` |
| `held` | 已 build 的 Mathlib | 用 `tools/port` 把库的类型/体/子句与 Lean 再比对一次（`check.py --over ... --all`） |
| `library` | 给 `-` 即可（不检查 Lean） | 检查仓库内预翻译库 `src/`、`coded/` 与 `examples/`，`antt` 过后再 `antt-core` 双内核复查 |

精确细节（据 `tools/run.sh:20-24,67-81` 与 `check.py`）：`run.sh` 第 20 行初始化 `names=()`，第 23 行 `mathlib | small | base | held | library` 不改它；随后 `small`（第 69 行）与 `base`（第 73 行）显式设 `names=(--all)`（调 `check.py` 要求全部保留并通过），而 `mathlib` 保持 `names` 为空（调 `check.py` 不带名字也不带 `--all`：全量尝试翻译与检查，失败项及依赖项记入 `left-out.tsv` 并剔除，除全失败/基础库拒绝/资源限制外正常给出计数结论，与 `DETAILS.md` 第 30 行一致）；`grh`/`client` 传固定名字列表（只要求点名定理通过，未请求的依赖外项可剔除）；`client`/`held` 走 `check.py --over ... "${names[@]:---all}"`（`client` 传固定名字列表，`held` 空数组展开默认 `--all`）。`run.sh` **CLI 本身不接受任意模块/定理参数**。

**D. 能否新增翻译，还是只能复查已有译文？—— 结论：两者都能，但分层**
1. **复查已有译文（开箱即用）**：`run.sh library - WORK` 无需 Lean，从空 AnTT cache 检查仓库内已翻译好的 Mathlib 库（11,162 模块 / 401,565 declarations，上游 16 核实测约 6 分钟、峰值 13 GiB 内存、9 GB 磁盘）；`run.sh held` 将库与 Lean 重比对。也可直接用 `tools/find.py` 查名字、按 `GUIDE.md` 在 AnTT 里写新命题/新证明调用库（`GUIDE.md` 的 “Begin” 流程是官方主推用法）。
2. **重跑上游固定目标的新翻译**：`small`/`grh`/`mathlib`/`base`/`client` 本身就是现场 dump → 翻译 → 检查（不依赖预翻译 `src/`），但 `run.sh` 把模块集/定理名写死成上述固定集合。
3. **新增任意 Lean 模块/声明的翻译（本次已实测成功）**：底层工具原生支持任意目标，无需改源码：
   - `tools/translate/lean/Dump.lean` + `dump.c` 编出的 `dump` 支持 `-m MODULE`（模块内非 meta 声明为根）、`-i MODULE`（仅导入不作根）、`-a MODULE`、`-p PREFIX`、`-r NAME`、`-f FILE` 等；
   - `tools/translate` 编出的 `tr run DUMP OUT BASE [LEAN_NAME...]` 支持给任意 Lean 名字列表（只写其所需闭包），不传名字则翻译 dump 全部根；
   - 未改动的 `tools/check.py WORK ANTT [--all | LEAN_NAME...]` 支持传任意 Lean 名字，检查其所依赖的草稿并用 `antt-core --kernel both --show ...` 打印语句与公理依赖；
   - 库覆盖模式也有 `tools/port/over.sh TOP WORK [LEAN_NAME...]`（上游 `client` 只是给它传了固定名字）。
4. **输入前提（硬边界）**：被翻译的 Lean 代码必须先用 **Lean 4.35.0** 编译出 `.olean`（`run.sh` 硬性检查 4.35.0；`dump` 在对应 Lean 运行时里加载 `.olean`）。对以 Lean 4.36.0（或 4.34.1）编译的本仓/外部工程，不能直接喂给上游 `run.sh`，须先在 Lean 4.35.0 下重编其完整依赖图。翻译器只处理普通项/类型/归纳声明；tactics/meta 代码、`unsafe`/`partial`、`IO`、`Lean.Syntax`（当作 `PUnit`）、deprecated 等会被排除或特殊处理（`Dump.lean` `metaRoots`/`isMeta`，`TRUST.md`）。`partial`/`opaque` 在 4.35.0 `small` 路径里作为定义但带填充值，`TRUST.md` 提醒 `antt nf` 穿过它们计算的结果无意义。

### 1.3 许可证（License）

- **Rattle 本体 / AnTT / `antt/mathlib` 代码**：Apache License 2.0，Copyright 2026 Anthropic PBC。根、`antt/LICENSE`、`antt/mathlib/LICENSE` 三个文件 SHA-256 完全相同：`a60eea817514531668d7e00765731449fe14d059d3249e0bc93b36de45f759f2`（Apache-2.0 标准文本）。仓库自述 “Research preview. Not maintained and not accepting contributions.” 且未经安全审计。
- **`antt/mathlib` 内翻译自第三方的部分**：`src/` 是指向 `third_party/mathlib/src` 的符号链接（内容为已提交的 `.antt` 文本，不是 git submodule，仓库无 `.gitmodules`），`NOTICE.md` 规定按输入文件保留版权头与许可证，主要上游均为 Apache-2.0（Lean v4.35.0、Mathlib `56a00585`、Batteries `66e46918`、Aesop `4a174c49`、Qq `dce0ad79`），`grh-lean` 为 Apache-2.0 并附 `NOTICE`（版权行：“The proof is Levent Alpöge's, with Claude.” / “The Lean text in this repository was written by Claude (AI).”）与 `ATTRIBUTION.md`；`Cli`（leanprover/lean4-cli）为 **MIT**（见 `third_party/grh-lean/NOTICE`）。
- **衍生输出**：`NOTICE.md` 第 24 行明确："`tools/run.sh` 写出的文本按输入逐声明跟随、本身不带 notices；若再分发，需自行加上输入的 license、copyright 行与 notices。" 集成到基准/仓库再分发时必须保留或附加对应版权头与许可证文件。
- **需法务留意的次级标注**：`antt/mathlib/NOTICE.md` 后半表列出部分文件提及的灵感来源中，有若干标为 license “not found”（如 Liquid Tensor Experiment、Flypitch 相关目录、b-mehta/topos、lean-scheme 等）或 “CeCILL”（CoLoR 启发，文件注释自述 "inspired by"），其余多为 BSD-2/3-Clause、CC0（Metamath）、Apache-2.0。AnTT `lib`/内核还参考/移植 Agda（MIT）、redtt/cooltt（Apache-2.0）、Iris/std++（BSD-3-Clause）、kado（Apache-2.0 with LLVM exceptions）、Unicode UCD（Unicode License v3）、XZ Utils（0BSD）等；Cargo 外部依赖（47 个包，21 个外部 crate，均有 Cargo.lock checksum）为 MIT、MIT/Apache-2.0、Unlicense/MIT、Unicode License v3 等宽松许可（`antt/NOTICE.md` 第 56 行）。工具链 Rust 本身 MIT/Apache-2.0。

### 1.4 缓存来源（Cache Sources）

1. **AnTT 自身的验证缓存**：
   - **不在仓库里预置二进制验证缓存**。仓库内预置的是 AnTT **源代码文本**（`antt/mathlib/src -> third_party/mathlib/src`、`coded/`、`examples/`、`names/`、`lib/`）。
   - `run.sh`/`check.py` 每次运行 `lay()` 会**清空并重建 `WORK/cache`（空缓存起步）**，所有 AnTT 缓存文件（`.oantt` 等）写在 `WORK/cache` 或显式 `ANTT_CACHE_DIR`（`check.py` 固定设为 `WORK/cache`）。`library` 目标也把所有缓存写到传入的 `WORK` 下。
   - 信任警告：上游明确说旧缓存曾导致错误通过（stale cache，`THREAT_MODEL.md` 第 53 行）；不要与不可信方共享 AnTT/Bazel 缓存（根 `README.md` 第 75 行），不要用 `--interfaces`/`--recheck-links` 拉入接口文件除非愿意信任该接口文件（`TRUST.md` 第 17 行，`antt/README.md` 第 79 行）。`tools/run.sh` 默认不传这些接口缓存参数。
2. **Lean `.olean` 缓存**：
   - `run.sh` **自身不下载任何东西**（`DETAILS.md` 第 25 行：“The script fetches nothing. It runs Lean on the checkout's compiled files, with your rights.”），也不管理 `grh-compact/`。
   - 用户须自行在 `CHECKOUT` 里 `lake exe cache get` / `lake build` 准备编译产物。本次实测：Mathlib `56a00585` 的新版 `Cache` 客户端默认从 **`https://cache.mathlib.org`** 下载 `.ltar` 并用工具链自带 `leantar` 解压（可用 `MATHLIB_CACHE_DIR` 指定 `.ltar` 存放目录）。本次为 `small` 拉取指定模块闭包共 **389 个文件**，解压后 `.lake` 共 565.4 MiB（`.ltar` 原始缓存 36.6 MiB）。
3. **grh 翻译产物**：`grh` 的 1.4 GB 证明项不存仓库，在用户机器现场生成（`README.md`、`DETAILS.md`）。上游**明确声明**他们自己测试用的是内部持有的 Lean 编译文件副本，“**未对公开站点跑过 `git` 和 `lake` 命令**”（`README.md` 第 24 行、`DETAILS.md` 第 55 行）；`grh-lean` 公开仓库的 `grh/src` tree hash 是否等于其内部副本可按 `git rev-parse 72fead10:grh/src` 与 `55fe9c6cb2e5be421c5871e772b6d736ecb5d164` 核对（本次未克隆 grh-lean 实测此项）。
4. **构建期工具链与 crate 来源（本次实测所用）**：Rust `nightly-2026-08-15` 从腾讯云 rustup 镜像拉取 `rustc`/`rust-std`/`cargo` 包，SHA-256 全部对照官方 `static.rust-lang.org` 清单（其清单 SHA-256 亦与官方 `.sha256` 文件一致）验证通过；crates 用 `rsproxy.cn` sparse registry 镜像传输，Cargo 仍按 `Cargo.lock` 内 checksum 校验所有外部 crate。Lean 4.35.0 包 SHA-256 与 GitHub 官方 asset digest 及 `NOTICE.md` 一致。

### 1.5 信任边界（Trust Boundary）

分三种不同强度的声明，切勿混为一谈：

**A. 命题在 AnTT 中按其规则成立（证明检查层面）**
- **不被信任的**：Lean（内核、`dump` 转储）、翻译器（`tr` 与 `tools/port`）、AnTT elaborator/tactics、证明项来源（程序生成或 LLM 编写）、`names/` 表、其余 bridge 代码 —— 因为它们产出的项都由内核重检，出错只会导致拒绝。
- **被信任的**：
  - AnTT 两个内核同时检查：`check.py:567` 固定用 `antt-core --kernel both`（主内核 `kernels/judge` + Aeneas/Lean 转译验证过的第二内核 `kernels/proved`），开启 `nat` native extension（`num-bigint` 回答大数算术，不与其定义比对，故 **`num-bigint`/native 算术实现受信**）。第二内核由第一内核移植，二者可能共享未覆盖的共同错误；第二内核的形式化证明**未随本发布公开**，且证明的是未放宽规则片段（`kernel/proved.md`：不证明 `theory.md` 全套规则的一致性，也不覆盖 seal 等；证明产物在 Lean 三经典公理上，但**不给出带公理下的模型**）。
  - 公理 `Prim.Axiom.lem`（命题排中律）、`Prim.Axiom.ac`（集合选择公理）与 `eps`（`coded.Choice.eps` 或 `ml.Base.Choice.eps`，对所有 coded 类型的单一选择函数）。`eps_exists` 从 `ac`+`lem` 只证明“存在这样的选择函数”（`∥Eps∥₁` 截断），**没有已发表结果给出 `lem`+`ac`+`eps` 全规则的一致性模型**（上游预期一致但未证）。`check.py` 硬性检查：`eps` 的类型恰等于 `eps_exists` 所证的类型；点名的 `--show` 定理（`grh`/`client` 的定理列表）**不得依赖 `ac`**（`check.py:579-580`）。
  - 对 `grh`：在 AnTT 自己的 Dedekind 实数（`lib/reals`）上用约 70 行（核心定义几十行）直接写出 `GeneralizedRiemannHypothesis`（`grh/src/Statement.antt`），并由 `check.py` 核对 `--show` 打印的类型恰为 `"bridge.Riemann.grh" : "bridge.Statement.GeneralizedRiemannHypothesis"` —— 因此 **`grh` 这个桥接命题不依赖 Lean/翻译器/被翻译 Mathlib 的语义保持**。上游实测 `grh` 的 5 个定理与 `grh` 依赖 `lem` 和 `eps`（`DETAILS.md`）。
  - 运行脚本 `tools/run.sh`、`tools/check.py`、`port/over.sh`、`seal.sh`、`tables.sh` 等本身受信（它们调用内核、限制公理名、设置 `--allow-native-ext nat`；`check.py` 还检查 `left-out` 与 `statements` 输出）。恶意输入若把脚本当数据处理另论：上游提醒“这些程序以你的权限运行，上述声明针对缺陷而非恶意攻击”（`DETAILS.md` 第 67 行），`tools`/`tests` 脚本仅供可信输入。
- **`small`（及 `--all` 模式）公理审计粒度提醒**：`small` 让 3,877 个声明在 AnTT 项目允许 `{ac, lem, eps}` 的上下文里通过双内核检查，但 `--all` 模式下 `check.py` 只对 `eps_exists` 做 `--show` 和公理打印（`found[1:]` 为空，因此不会逐条证明这 3,877 个定理都避开 `ac` 或 `eps`）。若要逐定理公理审计，应向 `check.py` 传入具体 `LEAN_NAME...`（像本次最小新增翻译那样，每条都会打印 `axioms: ...`）。

**B. “AnTT 里的语句确实就是 Lean/Mathlib 里那句话”（语义保真层面）**
- **没有任何程序完整证明这一点**（`TRUST.md` 第 19–29 行、`DETAILS.md` 第 71 行）。`held` 只是**未受信翻译器写的对照测试**，不是证明，且有明确盲区（`port/README.md`、`TRUST.md`）：
  - 表示层差异：`Prop = Ω`（两个真值）、类型须带 `Coded` 嵌入迭代集合的编码、等式是路径 `≡`、选择函数 `eps`、大量 shut 定义需 `unfolding` 或 cast（`⇑`/`⇓`）才展开；`Nat.mul/div/mod` 在 native 运算上（Lean 子句变成引理而非 `refl`）；`opaque`/`partial` 填替身。
  - 库中具体未比对/弱比对项（据 `TRUST.md` 与 `port/README.md`）：约 1,100 个 `names/added.tsv` 条目完全不比对（963 记录字段引理、153 `mk`、31 默认参数 abbrev 和 1 个指定引理）；约 1,860 个 `unfold/fold` 类引理、`names/unfold.tsv` 需额外展开才比对的约 200 个体、69 个辅助证明等不比对；部分 5 种单字段 record 类型只按类型或特殊规则比较；约 18,000 条后期改写语句与约 6,000 条含 `⊆` 等符号的语句仅靠 `held` 覆盖；`Reads` 类（`code_of`）本身无定律，只有 10 个实例需信；146 个定义在 `base` 中换了体、约 280 个定理换了 Lean 证明。
  - 人工注释/缩写表 `names/` 与 `link.py` 若指错名字，除 `unheld.txt` 外不会自动报警。
  - 因此把 AnTT/Mathlib 库用于新证明时，上游要求“读语句与其下定义”（`GUIDE.md`/`TRUST.md`），不能把“Lean 定理名相同”直接当作语义等价证明。

**C. Rattle 程序端到端层面（补充，不属本次 AnTT 实测）**
- Rattle 前端源码→MIR 无语义定义，属受信；证明只到 x86/Linux 模型（与现实机器是测试而非证明关系）；自举出的 `rattle` 可执行文件链接 AnTT 与 musl，定理不严格覆盖该二进制（根 `README.md` 第 38、73–74 行，`rattle/docs/THREAT_MODEL.md`）。

---

## 2. 实际执行过的命令与结果

所有命令均在 `$BASE = /tmp/proofmesh-725-issue55-upstream-k32f` 下以普通用户 `chinatsu` 执行。

### 2.1 源码与工具链准备（均已实测成功）

1. **Bundle 校验与 checkout**：
   - `sha256sum rattle-3237c149-full.bundle` → `6c6c3d069bdbb3fc9540b042ca151f11657a7eb6660cb79f778c0f31a809b330`。
   - `git clone rattle-3237c149-full.bundle repo && cd repo && git checkout --detach 3237c1496bb7566637d2bacf51c67d8c984d4e56` → 成功，`git rev-parse HEAD` = 固定 SHA；`git -C repo bundle verify ../rattle-3237c149-full.bundle` → `is okay`（注：在 git 仓库目录外直接 `git bundle verify` 本机 git 报 `error: need a repository to verify a bundle`，加 `git -C repo` 后正常）。
   - Linux 下 checkout 无 Windows `antt/crates/antt-refiner/src/con.rs` 保留文件名问题（59,151 个文件正常落盘）。

2. **隔离 Rust `nightly-2026-08-15`（未碰全局 rustup/cargo）**：
   - 从 `https://mirrors.cloud.tencent.com/rustup/dist/2026-08-15/` 下载 `rustc`/`rust-std`/`cargo` 三个 `tar.xz` 到 `$BASE/rust-dist`，安装到前缀 `$BASE/rust-nightly`（`install.sh --prefix=... --disable-ldconfig`）。
   - 校验：对照 `static.rust-lang.org/dist/2026-08-15/channel-rust-nightly.toml` 中 `xz_hash`，三者 SHA-256 全部 MATCH（清单自身 SHA-256 `0eee8c54cacbb2a6d8867a9dc9e9cafe936dd45bb6e2f36c8aa3e25b4ddafc38` 与官方 `.sha256` 一致）。
   - 验证输出：`rustc 1.99.0-nightly (d453bdd8f 2026-08-14)`、`cargo 1.99.0-nightly (eb98b54bc 2026-08-11)`。日志：`logs/rust_install.log`。

3. **隔离构建 AnTT（未改动 `repo` 任何 tracked 文件）**：
   - 环境：`PATH="$BASE/rust-nightly/bin:$PATH"`，`CARGO_HOME="$BASE/cargo-home"`（`config.toml` 配置 `sparse+https://rsproxy.cn/index/` 替代 crates-io 传输），`CARGO_TARGET_DIR="$BASE/antt-target"`。
   - 在 `$BASE/repo/antt` 执行：`cargo build --release --locked -p antt -p antt-core -j 4`
   - 结果：**exit 0**，Cargo 报告 `Finished release profile [optimized] target(s) in 19m 14s`；产出 `antt`（54 MB，`antt 0.0.0 (build src-84206f3683e9863fa6b36ad2603925dcde76001f6a97e32112480b8f396e57ec.bid-0365a8ce4fff946e9340be13fd0faf7a620fb8c1)`）与 `antt-core`（6.3 MB；`antt-core` 不支持 `--version`，带该参数打印 usage 并退出非零）。
   - 磁盘：`$BASE/antt-target` 共 601.3 MiB；`$BASE/cargo-home` 19.4 MiB。日志：`logs/antt_build.log`。

4. **隔离 Lean 4.35.0**：
   - 下载 `lean-4.35.0-linux.tar.zst`（594,481,375 bytes），SHA-256 实测 `7289597a44543246c9227b8cae501767e095ce17f6d448b95fc4a8dc97268f6d`（与官方一致），解压至 `$BASE/toolchains/lean-4.35.0-linux`（解压后约 2.93 GiB，自带 `leantar`）。
   - `bin/lean --version`：`Lean (version 4.35.0, x86_64-unknown-linux-gnu, commit eb6cafb7290e8bd5f2937522d8d804f58f02bafc, Release)`。日志：`logs/download_lean.log`、`logs/lean435_version.log`。

5. **Mathlib `56a00585` 及依赖 checkout 与 `small` 所需 olean 缓存**：
   - `git init` + `git fetch --depth 1 origin <rev>`（经 `https://gh-proxy.com/https://github.com/...` git smart HTTP）+ `git checkout --detach FETCH_HEAD`：Mathlib 与 8 个依赖全部 checkout 到精确 rev（全部 `ok=True`）。
   - 在 `$BASE/lean_projects/mathlib` 执行（`PATH` 前置 `$L435/bin`，`MATHLIB_CACHE_DIR="$BASE/mathlib_cache"`）：
     `lake exe cache get Mathlib.Order.Lattice Mathlib.Algebra.Ring.Defs`
   - 结果：**exit 0**。Lake 先编译了 42 个目标构建 `cache` 可执行文件，随后从 `https://cache.mathlib.org/mathlib4-master` 下载 **389/389** 个文件并全部解压。`.lake` 占用 565.37 MiB，`mathlib_cache` 36.61 MiB。日志：`logs/mathlib_cache_get.log`（精确下载耗时/RSS 未单独采样）。
   - 导入冒烟测试：`lean check_imports.lean`（`import Mathlib.Order.Lattice` / `import Mathlib.Algebra.Ring.Defs`，`#check @le_antisymm` / `@mul_comm`）→ **exit 0**。日志：`logs/import_check_4350.log`。

### 2.2 【核心正例】上游 4.35.0 正式 `run.sh small`（未修改任何上游文件）

实际命令（`ANTT`、环境变量如下，脚本本体未改一字）：
```bash
export PATH="$BASE/antt-target/release:$BASE/toolchains/lean-4.35.0-linux/bin:$BASE/rust-nightly/bin:$PATH"
export CARGO_HOME="$BASE/cargo-home"
export ANTT="$BASE/repo/antt"
export JOBS=4 TASK_MEMORY=3GiB
bash "$BASE/repo/antt/mathlib/tools/run.sh" small "$BASE/lean_projects/mathlib" "$BASE/work_small_435"
# 通过 logs/../measure.py 采样墙钟时间与整棵进程树 VmRSS 峰值
```

- **退出码**：**`0`**
- **总耗时**：**`40.17 s`**（含现场编译 `Dump.lean`→C→`dump` 可执行文件、`--offline` 编译 `tr`、`TrOv.lean` 编译、dump、翻译、双内核检查全链路）
- **峰值进程树 RSS（0.5s 采样）**：**`1.517 GiB`**（`1,628,790,784` bytes；宿主机内存 7.4 GiB，余量充足）
- **磁盘占用**：`WORK` 总大小 **`148.67 MiB`**（155,888,571 bytes），其中 AnTT 缓存 `WORK/cache` **`18.47 MiB`**；运行前后 `/tmp` 可用字节差约 `157 MB`（与 `du` 一致）。`left-out.tsv` 为 **0 字节 / 0 行**。
- **关键输出（`logs/run_small_435.log`）**：
  - dump：`654 modules, 66020 constants`（`TrOv`），主 dump `1726 modules, 160037 constants`，写出 `4270 constants, 406296 nodes, 0 uses of a constant from a later module`；
  - 翻译：`drafts for 2494 of 2494 declarations with a source range, failures by kind {}`，耗时 `1.0 s`；
  - `check.py`：`3877 declarations in 76 modules`，`76 modules, 3 MB, 4 s: 0 refused`，`3877 of 3877 declarations are kept`；
  - 双内核无 elaborator 复查：`antt-core, the check with no elaborator, ended with exit status 0`。
- **双内核与公理/原生扩展输出**（`work_small_435/statements/axioms.txt`，对应 `check.py` 调用的 `antt-core --kernel both -j 4 --memory-limit 3GiB --step-limit 500000000 --arena-nodes 1073741823 --allow-native-ext nat --allow-axioms Prim.Axiom.ac,Prim.Axiom.lem,ml.Base.Choice.eps --show ml.Base.Choice.eps_exists WORK/cache`）：
  ```text
  kernel: new
  ".../work_small_435/cache": 164 modules checked; not checked: 0 files with statements alone, 0 second files with the same items; not read: 2 other files, the folder ".../work_small_435/cache/records"
  kernel: proved
  ".../work_small_435/cache": 164 modules checked; not checked: 0 files with statements alone, 0 second files with the same items; not read: 2 other files, the folder ".../work_small_435/cache/records"
  checked: 9046 items
  ...
  axiom "Prim.Axiom.ac" {ℓ ℓ'} : "Prim.Axiom.Ac" {ℓ, ℓ'}
  axiom "Prim.Axiom.lem" {ℓ} : "Prim.Axiom.Lem" {ℓ}
  axiom "ml.Base.Choice.eps" {ℓ} : "ml.Base.Choice.Eps" {ℓ}

  native extensions enabled: nat; items that took an answer from native code: 2484
  ```
  `-- eps_exists` 打印（`statements/eps_exists.txt` 及 stdout）：
  ```text
  "ml.Base.Choice.eps_exists" {ℓ} : "Prim.∥◌∥₁" {ℓ + 1} ("ml.Base.Choice.Eps" {ℓ})
  -- it rests on 256 other items; items that took an answer from native code: 0; axioms: "Prim.Axiom.lem", "Prim.Axiom.ac"
  PASSED: 3877 of 3877 declarations; each kernel checked 9046 items.
  ```
  说明：两个内核（`new` = 主内核、`proved` = Aeneas 验证内核）均检查 `164` 模块、`not checked: 0`，合计报 `checked: 9046 items` 且末行 `passed`；允许的公理仅为 `ac`、`lem`、`eps` 三个加内置项（未见额外公理）；`eps_exists` 本身只依赖 `lem` 与 `ac` 且用了 `0` 次原生代码回答。如 1.5-A 所述，`small --all` 不会逐条 `--show` 其余 3,877 个声明的公理列表。

### 2.3 【新增翻译正例】最小新增模块 `NewPos`（不在 `run.sh` 固定清单内，未改上游脚本）

关于 lead 提到“优先测本仓声明”：本任务明确约束**不读取 E1/E2 封存题、不修改主仓**，因此不读取 ProofMesh 仓内题目；改用在隔离目录自写的最小公开新模块 `NewPos.lean`（2 个新定理 + 1 个新定义），足以直接检验“上游固定清单之外的新增 Lean 声明能否翻译并通过双内核”。

源文件（`lean_projects/new_pos/NewPos.lean`，Lean 4.35.0 编译）：
```lean
def myIdNat (n : Nat) : Nat := n
theorem myIdNat_eq (n : Nat) : myIdNat n = n := rfl
theorem myAddCommPos (a b : Nat) : a + b = b + a := Nat.add_comm a b
```

实际执行步骤（全部使用未修改的上游 `Dump.lean`/`dump.c`、`tr`、`tools/check.py`）：
```bash
# 1) 用 Lean 4.35.0 编译新模块（root 目录须为 $NP，否则 lean 报 must be contained in root directory）
(cd "$NP" && "$L435/bin/lean" -o ".lake/build/lib/lean/NewPos.olean" NewPos.lean)          # exit 0
# 2) 准备 base（cp -rL 解引用 TrOv.lean 符号链接）并编译 TrOv.olean
cp -rL "$TOP/tools/translate/base" "$NP/base"
(cd "$NP/base" && "$L435/bin/lean" -o "$NP/lean_work/TrOv.olean" TrOv.lean)                # exit 0
# 3) dump（与 run.sh 同法用 lean -c + leanc -O2 从 Dump.lean/dump.c 编出的 dump）
export LEAN_SYSROOT="$L435" LEAN_PATH="$NP/lean_work:$NP/.lake/build/lib/lean" LEAN_STACK_SIZE_KB=2000000
"$BASE/tools435/dump" "$NP/lean_new.dump" -i Init -m NewPos                                 # exit 0: 571 constants, 35757 nodes
"$BASE/tools435/dump" "$NP/work/overrides.dump" -a TrOv                                    # exit 0
# 4) tr 按任意指定的新定理名翻译（main.rs 原生 CLI）
TR_OV="$NP/work/overrides.dump" TR_THREADS=2 "$BASE/tr_bin_target/release/tr" run \
  "$NP/lean_new.dump" "$NP/work/out" "$NP/base" myIdNat_eq myAddCommPos                   # exit 0（约 0.1 s，fail.tsv 0 字节）
# 5) check.py 按名字检查并用双内核 --show（check.py 原生 CLI）
PATH="$BASE/antt-target/release:$L435/bin:$PATH" JOBS=4 TASK_MEMORY=3GiB \
  python3 "$TOP/tools/check.py" "$NP/work" "$BASE/repo/antt" myIdNat_eq myAddCommPos
```

结果：
- **`check.py` 退出码 `0`**，耗时 **`2.02 s`**，峰值进程树 RSS **`0.153 GiB`**（此前 `tr` 翻译本身 exit 0、`0.1 s`、`0` failures）。
- 语句与公理输出（`logs/new_pos_check.log`，`work/statements/`）：
  ```text
  -- myIdNat_eq
  "ml.NewPos.my_id_nat-eq" : (n : "Prim.Native.Nat.ℕ") → "std.Path.◌≡◌" {0} "Prim.Native.Nat.ℕ" ("ml.NewPos.my_id_nat" n) n
  -- it rests on 9 other items; items that took an answer from native code: 3; axioms: none

  -- myAddCommPos
  "ml.NewPos.my_add_comm_pos" : (a : "Prim.Native.Nat.ℕ") → (b : "Prim.Native.Nat.ℕ") → "std.Path.◌≡◌" {0} "Prim.Native.Nat.ℕ" ("ml.Base.Nat.Nat-add" a b) ("ml.Base.Nat.Nat-add" b a)
  -- it rests on 311 other items; items that took an answer from native code: 27; axioms: "Prim.Axiom.lem"

  PASSED: 18 of 18 declarations; each kernel checked 4372 items.
  ```
  `myIdNat_eq` **零公理依赖（`axioms: none`）**，`myAddCommPos` 仅依赖 `lem`、均不依赖 `ac`；`18 of 18` 全部保留、0 refused，双内核各检查 4,372 items。`tr` 产出的可读 AnTT 草稿分别为：
  - `myIdNat` → `abbrev pub my_id_nat : (n : ℕ) → ℕ` / `my_id_nat n = n`；
  - `myIdNat_eq` → `pub my_id_nat-eq : (n : ℕ) → ◌≡◌ {0} {A = ℕ} (my_id_nat n) n`；
  - `myAddCommPos` → `pub my_add_comm_pos : (a b : ℕ) → ◌≡◌ {0} {A = ℕ} (Nat-add a b) (Nat-add b a)`。

结论：上游能力边界**不是“只能复查已有译文”** —— 任意新 Lean 4.35.0 模块/定理可以通过 `dump` + `tr` + `check.py` 现场翻译并经双内核验证，只是 `run.sh` 未把这个通用入口做成参数化 CLI（需要直接调用底层三个工具或给 `run.sh` 加 target/包装脚本）。

### 2.4 版本槽位兼容矩阵（4.35.0 / 4.36.0 / 4.34.1）

| 路径 | Lean 4.35.0 | Lean 4.36.0 | Lean 4.34.1 |
|---|---|---|---|
| **默认上游 `run.sh`（不改脚本）** | **PASS（exit 0，40.17s，`PASSED: 3877 of 3877`）** | **REJECT（exit 2，0.205s）**：`this needs Lean 4.35.0, and the checkout has: Lean (version 4.36.0, ... commit 611c117b ...)`（`run.sh:45`）。另：用 4.36.0 读 4.35.0 的 Mathlib olean 直接报 `incompatible header`（`lean` 与 `dump` 均实测 exit 1） | **静态确定拒绝（未运行 4.34.1 二进制）**：`run.sh:45` 要求精确子串 `version 4.35.0,`，`4.34.1` 不命中；`.olean` 同为不同编译器版本的格式不兼容（机制同左，但 4.34.1 二进制行为未实测，标 `unknown`） |
| **绕过版本门禁后的链路**（非上游支持路径，仅实验） | —（默认即通） | **部分核心子集与最小新增声明可通，官方 `small` 全量不通**：① `Dump.lean` 编译 **exit 0**；② `leanc` 链接 `dump` **exit 0**；③ `TrOv.lean` 编译 **exit 0**；④ `dump` 用 `small` 的两个核心 `-m` 模块（不加 `-i Init`）**exit 1**：`uncaught exception: Nat.gcd isn't in the imported modules`（`Dump.lean:156,174` 硬编码 `always` 常量表，4.36.0 模块重组后 `Nat.gcd` 不在 `Init.Core`/`Init.Data.Nat.Basic` 内；同机制下 `dump` 带 `small` 原样四个模块 flags 亦在 Mathlib olean 处 `incompatible header` exit 1）；⑤ 改加 `-i Init` 后核心 dump **exit 0**（`2255 constants`）；⑥ `tr` 翻译该 4.36.0 dump **exit 0**（0.5s，`drafts for 1246 of 1246 ... failures by kind {}`）；⑦ 未改动 `check.py ... --all` 双内核 **PASS（exit 0，3.54s，RSS 0.31 GiB，`PASSED: 2223 of 2223 declarations; each kernel checked 6990 items`）**；⑧ `NewPos` 在 4.36.0 下编译→dump→`tr`→`check.py` 同样 **PASS（exit 0，2.04s，`myIdNat_eq axioms: none`，`myAddCommPos axioms: "Prim.Axiom.lem"`）**；⑨ 但要把官方 `small` 的两个 Mathlib 模块在 4.36.0 跑通，须换用适配 4.36.0 的 Mathlib 版本并重取其 olean 缓存（上游固定 Mathlib `56a00585` 的 olean 头部不兼容），此时 `NAMES.tsv`/`TrOv`/base 引理映射是否仍对上新 Mathlib **未验证且很可能需调整** | **`unknown`（未实测）**：VPS 无 4.34.1 二进制，未下载；绕过门禁后 `Dump.lean`/`TrOv`/`tr` 在 4.34.1 的行为均未运行验证 |

4.36.0 日志与证据位置：
- 默认门禁：`logs/run_sh_4360_gate.log`（含完整命令、exit 2、wall 0.205s）。
- 编译/链接/TrOv：`logs/dump_4360.log`、`compat_4360/link_dump.log`、`compat_4360/trov_4360.log`（全 exit 0）。
- dump 失败与 `-i Init` 成功：`compat_4360/run_dump.log`（`Nat.gcd isn't in the imported modules`，exit 1）、`logs/dump_small_flags_4360.log`（带 4 模块 flags，`incompatible header`，exit 1）、`compat_4360/run_dump_init.log`（加 `-i Init` 成功，exit 0）。
- 4.36.0 `tr` 与双内核通过：`compat_4360/tr_run_4360.log`、`compat_4360/check_4360_all.log`（及 `check_4360_all_stats.json`）、`compat_4360/new_pos_4360/`（`build.log`、`dump.log`、`tr.log`、`check.log`、`check_stats.json`）。
- 4.36.0 读 4.35.0 olean 报错：`logs/olean_435_imported_by_436.log`（`incompatible header`，exit 1）。

**对 Issue #55 槽位的判断建议**：
- 若槽位严格对齐上游（Lean 4.35.0 + Mathlib `56a00585`）：可直接接入 `run.sh small`（成本极低，单机 40s/1.5GiB/150MB），通用新声明走 `dump`+`tr`+`check.py`（或加薄包装）；**能新增翻译**。
- 若槽位为 **4.36.0**（如本仓冻结源端 4.36.0）：**默认上游入口明确不兼容（硬拒绝 + olean header 不兼容）**；绕过门禁后 4.36.0 的核心项翻译与 AnTT 双内核在本小子集上可跑通（说明翻译器/内核本身未被 4.36.0 根本阻断），但官方 `small` 的 Mathlib 部分需要另配 4.36.0 版 Mathlib 并重新验证 base/NAMES 映射，属于未获上游支持、需额外工程投入且会削弱上游版本一致性背书的改造。
- 若槽位为 **4.34.1**：默认入口同样拒绝，且运行时兼容性 **`unknown`（未测）**。若只允许支持上游背书配置，建议“保留资料、暂缓接入非 4.35.0 槽位的自动翻译”；若必须覆盖 4.34.1，先补一次 4.34.1 实测再定。

---

## 3. 生成的文件 / 日志路径与 SHA-256

根目录（下文相对路径均相对它）：
`/tmp/proofmesh-725-issue55-upstream-k32f`

- 总报告：`ISSUE55_UPSTREAM_K32F_REPORT.md`
- 汇总机器可读指标：`logs/summary_metrics.json`
- 所有日志与关键输出文件的 SHA-256 清单：`logs/SHA256SUMS.txt`（标准 `sha256sum` 格式，已用 `sha256sum -c` 全量校验通过）
- 关键上游源文件 SHA-256：`logs/key_upstream_files_sha256.txt`
- 完整 checkout 源码（未修改 tracked 文件）：`repo/`（HEAD `3237c1496bb7566637d2bacf51c67d8c984d4e56`）
- 隔离安装目录：`toolchains/lean-4.35.0-linux`、`rust-nightly`、`cargo-home`、`antt-target`
- 测量脚本与源码样本：`measure.py`、`download_lean.py`、`lean_projects/new_pos/NewPos.lean`、`check_imports.lean`

主要日志相对路径（SHA-256 见 `logs/SHA256SUMS.txt` 与第 6 节速查表）：
- `logs/bundle_verify.log`、`bundle.sha256`、`clone.log`
- `logs/rust_install.log`、`logs/antt_build.log`
- `logs/download_lean.log`、`logs/lean435_version.log`
- `logs/mathlib_cache_get.log`、`logs/import_check_4350.log`
- `logs/run_small_435.log`、`logs/run_small_435_stats.json`、`work_small_435/statements/axioms.txt`、`work_small_435/statements/eps_exists.txt`、`work_small_435/left-out.tsv`
- `logs/new_pos_lean_build.log`、`logs/new_pos_trov_build.log`、`logs/new_pos_dump.log`、`logs/new_pos_dump_trOv.log`、`logs/new_pos_tr.log`、`logs/new_pos_check.log`、`logs/new_pos_check_stats.json`、`lean_projects/new_pos/work/statements/myIdNat_eq.txt`、`lean_projects/new_pos/work/statements/myAddCommPos.txt`
- `logs/run_sh_4360_gate.log`、`logs/dump_4360.log`、`compat_4360/link_dump.log`、`compat_4360/trov_4360.log`、`compat_4360/run_dump.log`、`compat_4360/run_dump_init.log`、`compat_4360/dump_trOv_4360.log`、`compat_4360/tr_run_4360.log`、`compat_4360/check_4360_all.log`、`compat_4360/check_4360_all_stats.json`
- `compat_4360/new_pos_4360/build.log`、`compat_4360/new_pos_4360/dump.log`、`compat_4360/new_pos_4360/tr.log`、`compat_4360/new_pos_4360/check.log`、`compat_4360/new_pos_4360/check_stats.json`
- `logs/dump_small_flags_4360.log`、`logs/olean_435_imported_by_436.log`、`logs/key_upstream_files_sha256.txt`、`logs/summary_metrics.json`

> 大体积中间产物提示：`toolchains/lean-4.35.0-linux`（约 2.93 GiB）、`lean-4.35.0-linux.tar.zst`（约 567 MiB，已验 SHA-256）、`compat_4360/dump_4360`（约 119 MiB）与 `work_small_435/lean/dump`（约 114 MiB）、`tools435/dump`（约 114 MiB）均可按需清理以省磁盘；所有 `.log`/`.json` 报告日志文件都很小，可整目录归档。AnTT 缓存位于各 `WORK/cache`（`small` 的仅 18.47 MiB），不在任何主仓目录内。

---

## 4. 未验证事项（Unverified）

1. **未运行 `grh`（完整）/ `client` / `held` / 全量 `mathlib` / `base` / `library` 全库目标**：本次实测了 `small`（官方完整双内核链路）与最小新增模块翻译/4.36.0 核心子集；`grh` 全量上游标称 10 分钟/26 GiB 内存/9 GB 磁盘，`library` 全库标称峰值 13 GiB 内存/6 分钟（16 核），超出本 7.4 GiB VPS 安全余量或需额外准备 `grh-lean`，故未跑。`library` 的 401,565 declarations / 11,162 模块数字来自 `DETAILS.md`（上游报告值），非本次实测。
2. **未验证上游公开 `git clone grh-lean@72fead10` + `lake exe cache get` + `lake build` 可复现 GRH**：上游自己声明未在公开站点跑过这组命令（`README.md:24`、`DETAILS.md:55`），也未在公开构建上测 `grh-compact/`。本次只对 Mathlib `56a00585` 实测了公开 `git fetch`（经 gh-proxy 代理，未直连 github.com git）与公开 `lake exe cache get`（成功）。也未核对 grh-lean 公开 `72fead10:grh/src` 的 tree hash 是否等于 `NOTICE.md` 给的 `55fe9c6c...`。
3. **4.34.1 二进制行为全部 `unknown`**：未下载/运行 Lean 4.34.1（默认入口拒绝是静态代码结论，未用 4.34.1 二进制跑出 exit 2）。同理未测试用宿主 stable `rustc 1.100.1` 构建 AnTT（`README.md` 脚注称 stable 应该可行但未实测）。
4. **4.36.0 绕过门禁结果仅限已测小范围**：核心子集（`Init.Core`/`Init.Data.Nat.Basic` 加 `-i Init`）与 `NewPos` 在 4.36.0 通过，不代表 Lean 4.36.0 新内核特性、`Nat`/`Int` 定义变动、全量 Mathlib（需换 Mathlib 版本）或 `TrBase` 原生运算 twin 规则在 4.36.0 上都语义兼容；`base/NAMES.tsv`（367 行映射）与 `REPAIR.txt` 是按 4.35.0/Mathlib `56a00585` 编写的。未运行 4.36.0 全量 Mathlib 的 `held` 对照。
5. **语句语义等价性未获机器证明**：`held` 未实测，且按上游文档 `held` 也不构成完整等价证明；本次只对 `small`/`NewPos` 打印核对了 `myIdNat_eq` 等简单语句的 kernel 形式与公理。`small` 3,877 个声明未逐条打印公理审计（见 1.5-A）。
6. **未做安全/恶意输入对抗测试**：未测试伪造 AnTT 缓存、恶意 `.olean` 或敌意 build 脚本攻击上游（上游明确警告不防恶意代码，Rattle/AnTT 未安全审计）。第二内核 Aeneas 证明本体未公开、无法在本环境独立复核；本次只核对了二进制的双内核执行结果。
7. **VPS→GitHub 直连网络与代理说明**：为绕开 VPS 被 DNS 污染/限速的 GitHub 链路，git 仓库拉取经 `gh-proxy.com`、Rust 工具链包经腾讯云 rustup 镜像（已用官方 SHA-256 校验），crates 经 rsproxy（Cargo.lock checksum 校验），Lean 4.35.0 release 包经 `gh-proxy.com` 分段并行下载（最终整包 SHA-256 与 GitHub 官方 API `digest` 及 Rattle `NOTICE.md` 核对一致）。GitHub 仓库内容与官方 digest 已做哈希闭环校验，但 `.ltar` Mathlib 缓存来自官方 `https://cache.mathlib.org` 默认端点（其哈希按 `lakefile`/`lean-toolchain`/`lake-manifest`/编译器 git hash 等计算；`.ltar` 内 olean 正确性最终仍由翻译后 AnTT 双内核重检兜底）。
