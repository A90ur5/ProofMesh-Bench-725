"""#59（INT-1）真实多前提语义接入补证与正式 E1 计分。

把固定源语义记录（#35 / PR #58 的公开样例）依次交给候选记录、`research.relation_evidence`
（#45 / #49）与 `research.amplifier.reconstruction.check_full_reconstruction`，每一跳都携带
完整有序的前提列表、结论、槽位、声明、版本、来源与回执摘要。

本包只新增文件：不改抽取器、Lean 核验器、V4/V5 与正式判据，也不产出任何“真实增益”结论。
"""
