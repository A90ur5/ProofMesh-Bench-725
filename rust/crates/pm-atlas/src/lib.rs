//! `pm-atlas`: 面向 #26 v2.1 M1 的纯 Rust 作用域感知 Lean 4 签名图谱引擎。
//!
//! 核心职责：
//! 1. **Tier-1 并发静态索引（`index`）**：维护轻量 `namespace` / `section` /
//!    `variable` / `open` / `universe` / `include` / `omit` 作用域栈，自动把
//!    区块级隐式假设绑定到每条声明，并给出图谱三元组：
//!    `[精确类型签名 | 全展开隐式与传递假设 | 底层原语类型层]`。
//! 2. **查询（`query`）**：按关键词、槽位、假设标签、原语层与无条件条件检索。
//! 3. **隐含假设识别准确率评测（`eval-assumptions`）**：对照 Tier-2 `.olean`
//!    或人工真值计算 Precision / Recall / F1 / 精确匹配率 / 原语层准确率。
//!
//! 仅依赖标准库与工作区既有的 `serde` / `serde_json` / `sha2`，零新第三方 crate。

pub mod eval;
pub mod index;
pub mod lexer;
pub mod refs;
pub mod scope;
pub mod semantic;

pub use eval::{
    eval_assumptions, AssumptionEvalReport, AssumptionGroundTruth, EvalEntryResult,
    GroundTruthEntry,
};
pub use index::{
    build_atlas, query_atlas, AtlasCache, AtlasCacheEntry, AtlasEntry, AtlasIndex, AtlasStats,
    AtlasTriple, CacheStats, CorpusRootSpec, IndexOptions, QueryOptions, QueryResponse,
    ATLAS_CACHE_SCHEMA_VERSION, ATLAS_GENERATOR, ATLAS_SCHEMA_VERSION, NON_PRIMITIVE,
    PRIMITIVE_ONLY,
};
pub use lexer::{normalize_crlf, strip_lean_comments_and_strings, LexResult};
pub use refs::extract_referenced_decls;
pub use scope::{parse_lean_file, ParsedDecl, ParsedFile, ScopeDiagnostic, ASSUMPTION_PATTERNS};
pub use semantic::{
    extract_file_semantics, summarize, SemanticBinder, SemanticConclusion, SemanticIndex,
    SemanticIndexEntry, SemanticIssue, SemanticLet, SemanticPremise, SemanticQuantifier,
    SemanticRecord, SemanticStats, SemanticStructure, SEMANTIC_EXTRACTOR, SEMANTIC_INDEX_SCHEMA,
    SEMANTIC_RELATION_EQUIVALENCE, SEMANTIC_RELATION_EXPLICIT_IMPLICATION,
    SEMANTIC_RELATION_UNKNOWN, SEMANTIC_STATUS_PARSED, SEMANTIC_STATUS_PARTIAL,
    SEMANTIC_STATUS_UNPARSED,
};
