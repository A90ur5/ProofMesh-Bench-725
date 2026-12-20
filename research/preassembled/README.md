# `research/preassembled/` — 新 725 预组装作战包

本目录存放 **4 套零冲突、可随时插入新 725 `kb/` 的预组装实战包**（不修改 `kb/` 既有分片、`bench.json` 或原有 Rust crate）：

| 目录 / 文件 | 内容 | 一键验证 / 插入命令 |
| :--- | :--- | :--- |
| `harman_evo/` | 多维 Harman–Buchstab 演化权搜索器（1D/2D/3D）+ 冻结基线证书 `baseline_certificate.json` | `python3 research/preassembled/harman_evo/harman_evo.py --seed 42 --generations 20` |
| `scale_campaign/` | 驱动 `pm-math-core` 至 `N = 10^6` 的多尺度对抗/次弧/张量/双表示战役与报告 | `python3 research/preassembled/scale_campaign/run_scale_campaign.py` |
| `lean_kits_ready/` | 真实 Lean 4.36.0 `#828` 式代数消费者 + 已签发回执 `vaughan-algebraic.receipt.json` + 实查 `openai/math` `ABC/Main.lean` 语义核对工作表 | `python3 research/preassembled/lean_kits_ready/verify_lean_consumer.py` |
| `plug_into_725.py` | 校验全部预组装包并预览/执行一键插入 `kb/entries/`（自动计算 `<hash8>`） | `python3 research/preassembled/plug_into_725.py --verify` / `--dry-run-plug` / `--apply` |
