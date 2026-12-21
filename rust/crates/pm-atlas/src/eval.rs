//! 隐含假设识别准确率评测器（对应 `#26` v2.1 第三章指标 #1）。

use crate::index::AtlasIndex;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

/// 单条真值记录。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GroundTruthEntry {
    pub slot_id: String,
    pub rel_path: String,
    pub qualified_name: String,
    pub expected_assumptions: Vec<String>,
    pub expected_primitive_only: bool,
}

/// 真值文件集合。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AssumptionGroundTruth {
    pub entries: Vec<GroundTruthEntry>,
}

/// 单条评测明细。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EvalEntryResult {
    pub slot_id: String,
    pub rel_path: String,
    pub qualified_name: String,
    pub found: bool,
    pub expected_assumptions: Vec<String>,
    pub predicted_assumptions: Vec<String>,
    pub false_negatives: Vec<String>,
    pub false_positives: Vec<String>,
    pub exact_match: bool,
    pub expected_primitive_only: bool,
    pub predicted_primitive_only: Option<bool>,
    pub primitive_layer_match: bool,
}

/// 评测汇总报告。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AssumptionEvalReport {
    pub total_truth_entries: usize,
    pub matched_entries: usize,
    pub missing_entries: usize,
    pub tp: u64,
    pub fp: u64,
    pub fn_count: u64,
    pub precision: f64,
    pub recall: f64,
    pub f1: f64,
    pub exact_match_rate: f64,
    pub primitive_layer_accuracy: f64,
    pub details: Vec<EvalEntryResult>,
}

/// 对比 Atlas 索引结果与真值文件。
pub fn eval_assumptions(index: &AtlasIndex, truth: &AssumptionGroundTruth) -> AssumptionEvalReport {
    let mut map: BTreeMap<(String, String, String), (&[String], bool)> = BTreeMap::new();
    for e in &index.entries {
        map.insert(
            (
                e.slot_id.clone(),
                e.rel_path.replace('\\', "/"),
                e.qualified_name.clone(),
            ),
            (&e.all_assumptions, e.primitive_only),
        );
    }

    let mut tp = 0u64;
    let mut fp = 0u64;
    let mut fn_count = 0u64;
    let mut exact_matches = 0usize;
    let mut prim_matches = 0usize;
    let mut matched_entries = 0usize;
    let mut missing_entries = 0usize;
    let mut details = Vec::with_capacity(truth.entries.len());

    for gt in &truth.entries {
        let key = (
            gt.slot_id.clone(),
            gt.rel_path.replace('\\', "/"),
            gt.qualified_name.clone(),
        );
        let expected: BTreeSet<String> = gt.expected_assumptions.iter().cloned().collect();
        if let Some((pred_slice, pred_prim)) = map.get(&key).copied() {
            matched_entries += 1;
            let predicted: BTreeSet<String> = pred_slice.iter().cloned().collect();
            let cur_tp = expected.intersection(&predicted).count() as u64;
            let fns: Vec<String> = expected.difference(&predicted).cloned().collect();
            let fps: Vec<String> = predicted.difference(&expected).cloned().collect();
            tp += cur_tp;
            fn_count += fns.len() as u64;
            fp += fps.len() as u64;
            let exact = fns.is_empty() && fps.is_empty();
            if exact {
                exact_matches += 1;
            }
            let prim_ok = pred_prim == gt.expected_primitive_only;
            if prim_ok {
                prim_matches += 1;
            }
            details.push(EvalEntryResult {
                slot_id: gt.slot_id.clone(),
                rel_path: gt.rel_path.clone(),
                qualified_name: gt.qualified_name.clone(),
                found: true,
                expected_assumptions: expected.into_iter().collect(),
                predicted_assumptions: predicted.into_iter().collect(),
                false_negatives: fns,
                false_positives: fps,
                exact_match: exact,
                expected_primitive_only: gt.expected_primitive_only,
                predicted_primitive_only: Some(pred_prim),
                primitive_layer_match: prim_ok,
            });
        } else {
            missing_entries += 1;
            let fns: Vec<String> = expected.iter().cloned().collect();
            fn_count += fns.len() as u64;
            details.push(EvalEntryResult {
                slot_id: gt.slot_id.clone(),
                rel_path: gt.rel_path.clone(),
                qualified_name: gt.qualified_name.clone(),
                found: false,
                expected_assumptions: expected.into_iter().collect(),
                predicted_assumptions: Vec::new(),
                false_negatives: fns,
                false_positives: Vec::new(),
                exact_match: false,
                expected_primitive_only: gt.expected_primitive_only,
                predicted_primitive_only: None,
                primitive_layer_match: false,
            });
        }
    }

    let total = truth.entries.len();
    let precision = if tp + fp == 0 {
        1.0
    } else {
        tp as f64 / (tp + fp) as f64
    };
    let recall = if tp + fn_count == 0 {
        1.0
    } else {
        tp as f64 / (tp + fn_count) as f64
    };
    let f1 = if precision + recall == 0.0 {
        0.0
    } else {
        2.0 * precision * recall / (precision + recall)
    };
    let exact_match_rate = if total == 0 {
        1.0
    } else {
        exact_matches as f64 / total as f64
    };
    let primitive_layer_accuracy = if total == 0 {
        1.0
    } else {
        prim_matches as f64 / total as f64
    };

    AssumptionEvalReport {
        total_truth_entries: total,
        matched_entries,
        missing_entries,
        tp,
        fp,
        fn_count,
        precision,
        recall,
        f1,
        exact_match_rate,
        primitive_layer_accuracy,
        details,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::index::{
        AtlasEntry, AtlasStats, AtlasTriple, ATLAS_GENERATOR, ATLAS_SCHEMA_VERSION,
    };

    #[test]
    fn computes_tp_fp_fn_accurately() {
        let index = AtlasIndex {
            schema_version: ATLAS_SCHEMA_VERSION,
            generator: ATLAS_GENERATOR.into(),
            slots: vec!["s".into()],
            entries_sha256: "0".repeat(64),
            stats: AtlasStats::default(),
            entries: vec![AtlasEntry {
                id: "at-1".into(),
                slot_id: "s".into(),
                rel_path: "A.lean".into(),
                line_no: 1,
                namespace: "".into(),
                decl_name: "t".into(),
                qualified_name: "t".into(),
                kind: "theorem".into(),
                file_sha256: "0".repeat(64),
                imports: vec![],
                scope_variables: vec![],
                opens: vec![],
                universes: vec![],
                explicit_assumptions: vec![],
                implicit_scope_assumptions: vec!["ERH".into()],
                body_assumptions: vec![],
                all_assumptions: vec!["ERH".into()],
                unconditional: false,
                primitive_only: true,
                non_primitive_symbols: vec![],
                has_sorry: false,
                local_axioms: vec![],
                triple: AtlasTriple {
                    exact_signature: "theorem t : True".into(),
                    expanded_hypotheses: vec!["assumption:ERH".into()],
                    primitive_layer: "primitive_only".into(),
                    non_primitive_symbols: vec![],
                },
                referenced_decls: vec![],
            }],
        };
        let truth = AssumptionGroundTruth {
            entries: vec![GroundTruthEntry {
                slot_id: "s".into(),
                rel_path: "A.lean".into(),
                qualified_name: "t".into(),
                expected_assumptions: vec!["ERH".into(), "GRH".into()],
                expected_primitive_only: true,
            }],
        };
        let rep = eval_assumptions(&index, &truth);
        assert_eq!(rep.tp, 1);
        assert_eq!(rep.fp, 0);
        assert_eq!(rep.fn_count, 1);
        assert_eq!(rep.details[0].false_negatives, vec!["GRH"]);
        assert!((rep.precision - 1.0).abs() < 1e-9);
        assert!((rep.recall - 0.5).abs() < 1e-9);
        assert!((rep.primitive_layer_accuracy - 1.0).abs() < 1e-9);
    }
}
