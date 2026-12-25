//! 并发静态索引、增量缓存与查询引擎（仅使用 `std::thread::scope`，零外部并发 crate）。

use crate::scope::{parse_lean_file, ParsedDecl, ScopeDiagnostic};
use crate::semantic::{
    extract_file_semantics, semantic_records_sha256, summarize, SemanticIndex, SemanticIndexEntry,
    SemanticRecord, SEMANTIC_EXTRACTOR, SEMANTIC_INDEX_SCHEMA,
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Instant, UNIX_EPOCH};

/// 图谱产物 schema 版本。v2 新增 `AtlasEntry.referenced_decls` 与若干统计字段，
/// 新字段均带 `#[serde(default)]`，v1 消费方按名取字段时不受影响。
pub const ATLAS_SCHEMA_VERSION: u32 = 2;
/// 0.3.0：原语层改为严格白名单 + 文件内别名展开（fail-closed），单文件解析 panic 隔离。
pub const ATLAS_GENERATOR: &str = "pm-atlas/0.3.0";
/// 增量缓存 schema 版本：解析规则变化时递增，旧缓存整体作废以免复用过期条目。
/// v5：缓存条目新增 `semantics`（#35 静态语义记录）。
pub const ATLAS_CACHE_SCHEMA_VERSION: u32 = 5;
pub const PRIMITIVE_ONLY: &str = "primitive_only";
pub const NON_PRIMITIVE: &str = "non_primitive";

const SKIP_DIRS: [&str; 4] = [".git", ".lake", "target", "node_modules"];
const MAX_FILE_BYTES: u64 = 16 * 1024 * 1024;

/// 单个语料根定义（槽位名 + 根目录）。
#[derive(Debug, Clone)]
pub struct CorpusRootSpec {
    pub slot_id: String,
    pub root: PathBuf,
}

/// 建图参数。
#[derive(Debug, Clone)]
pub struct IndexOptions {
    pub roots: Vec<CorpusRootSpec>,
    pub threads: usize,
    pub cache_path: Option<PathBuf>,
    /// 语义旁路输出路径（`pm-atlas/semantic-index/v1`）；`None` 时不写旁路。
    pub semantic_out: Option<PathBuf>,
}

/// 图谱三元组：`[精确类型签名 | 全展开隐式与传递假设 | 底层原语类型层]`。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct AtlasTriple {
    pub exact_signature: String,
    pub expanded_hypotheses: Vec<String>,
    pub primitive_layer: String,
    pub non_primitive_symbols: Vec<String>,
}

/// 图谱单条定理/声明记录。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct AtlasEntry {
    pub id: String,
    pub slot_id: String,
    pub rel_path: String,
    pub line_no: u64,
    pub namespace: String,
    pub decl_name: String,
    pub qualified_name: String,
    pub kind: String,
    pub file_sha256: String,
    pub imports: Vec<String>,
    pub scope_variables: Vec<String>,
    pub opens: Vec<String>,
    pub universes: Vec<String>,
    pub explicit_assumptions: Vec<String>,
    pub implicit_scope_assumptions: Vec<String>,
    pub body_assumptions: Vec<String>,
    pub all_assumptions: Vec<String>,
    pub unconditional: bool,
    pub primitive_only: bool,
    pub non_primitive_symbols: Vec<String>,
    pub has_sorry: bool,
    pub local_axioms: Vec<String>,
    pub triple: AtlasTriple,
    /// 签名与证明体中（非注释、非字符串区）引用的标识符，去重排序；近似规则见 `refs` 模块文档。
    #[serde(default)]
    pub referenced_decls: Vec<String>,
}

/// 增量缓存统计。
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct CacheStats {
    pub cache_hits: u64,
    pub cache_misses: u64,
    pub entries_from_cache: u64,
    pub entries_parsed: u64,
}

/// 索引统计信息。
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct AtlasStats {
    pub files_scanned: u64,
    pub files_parsed: u64,
    pub files_skipped_symlink: u64,
    pub files_skipped_oversize: u64,
    pub files_unreadable: u64,
    pub files_with_warnings: u64,
    /// 文件末尾仍有未关闭的 `section` / `namespace`（Lean 4 合法，仅作信息统计，不计入告警）。
    #[serde(default)]
    pub files_with_eof_open_scopes: u64,
    pub files_with_sorry: u64,
    /// 解析器在该文件上 panic 被隔离的文件数（该文件不产出条目，仅记诊断，不拒绝整库）。
    #[serde(default)]
    pub files_parse_failed: u64,
    pub bytes_scanned: u64,
    pub decls_total: u64,
    pub decls_with_implicit_assumptions: u64,
    pub decls_unconditional: u64,
    pub decls_primitive_only: u64,
    pub decls_non_primitive: u64,
    pub elapsed_ms: u64,
    pub threads: usize,
    pub cache: CacheStats,
}

/// 完整图谱产物 JSON 结构。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct AtlasIndex {
    pub schema_version: u32,
    pub generator: String,
    pub slots: Vec<String>,
    pub entries_sha256: String,
    pub stats: AtlasStats,
    pub entries: Vec<AtlasEntry>,
}

/// 增量缓存条目。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AtlasCacheEntry {
    pub byte_len: u64,
    pub mtime_secs: u64,
    pub content_sha256: String,
    pub file_has_sorry: bool,
    pub diagnostic: ScopeDiagnostic,
    pub entries: Vec<AtlasEntry>,
    /// 与 `entries` 一一对应的语义记录（#35）。
    #[serde(default)]
    pub semantics: Vec<SemanticRecord>,
}

/// 增量缓存文件。
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct AtlasCache {
    pub schema_version: u32,
    pub files: BTreeMap<String, AtlasCacheEntry>,
}

/// 查询参数。
#[derive(Debug, Clone, Default)]
pub struct QueryOptions {
    pub query: String,
    pub slot: Option<String>,
    pub assumption: Option<String>,
    pub primitive_only: bool,
    pub unconditional_only: bool,
    pub limit: usize,
}

/// 查询响应。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct QueryResponse {
    pub total_matched: usize,
    pub returned: usize,
    pub hits: Vec<AtlasEntry>,
}

fn sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    let digest = hasher.finalize();
    let mut out = String::with_capacity(64);
    for b in digest {
        use std::fmt::Write;
        let _ = write!(&mut out, "{b:02x}");
    }
    out
}

/// Windows 下为接近或超过 MAX_PATH（240 字符）的路径自动启用 `\\?\` 长路径前缀。
#[cfg(windows)]
fn to_fs_path(path: &Path) -> PathBuf {
    let s = path.to_string_lossy();
    if s.starts_with(r"\\?\") || s.len() < 235 {
        return path.to_path_buf();
    }
    if let Some(rest) = s.strip_prefix(r"\\") {
        PathBuf::from(format!(r"\\?\UNC\{rest}"))
    } else {
        PathBuf::from(format!(r"\\?\{s}"))
    }
}

#[cfg(not(windows))]
fn to_fs_path(path: &Path) -> PathBuf {
    path.to_path_buf()
}

fn is_symlink(path: &Path) -> bool {
    fs::symlink_metadata(to_fs_path(path))
        .map(|m| m.file_type().is_symlink())
        .unwrap_or(false)
}

#[derive(Debug, Clone)]
struct DiscoveredFile {
    slot_id: String,
    rel_path: String,
    abs_path: PathBuf,
}

fn collect_lean_files(
    root: &Path,
    slot_id: &str,
    out: &mut Vec<DiscoveredFile>,
    skipped_symlink: &mut u64,
) {
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        if is_symlink(&dir) {
            *skipped_symlink += 1;
            continue;
        }
        let Ok(read_dir) = fs::read_dir(to_fs_path(&dir)) else {
            continue;
        };
        let mut children: Vec<PathBuf> =
            read_dir.filter_map(|e| e.ok().map(|x| x.path())).collect();
        children.sort();
        for child in children {
            if is_symlink(&child) {
                *skipped_symlink += 1;
                continue;
            }
            let Ok(meta) = fs::symlink_metadata(to_fs_path(&child)) else {
                continue;
            };
            if meta.is_dir() {
                let name = child.file_name().and_then(|s| s.to_str()).unwrap_or("");
                if SKIP_DIRS.contains(&name) {
                    continue;
                }
                stack.push(child);
            } else if meta.is_file()
                && child
                    .extension()
                    .and_then(|e| e.to_str())
                    .map(|e| e.eq_ignore_ascii_case("lean"))
                    .unwrap_or(false)
            {
                let rel = child
                    .strip_prefix(root)
                    .unwrap_or(&child)
                    .to_string_lossy()
                    .replace('\\', "/");
                out.push(DiscoveredFile {
                    slot_id: slot_id.to_string(),
                    rel_path: rel,
                    abs_path: child,
                });
            }
        }
    }
}

fn build_entry(slot_id: &str, rel_path: &str, file_sha256: &str, d: ParsedDecl) -> AtlasEntry {
    let id_material = format!("{slot_id}\n{rel_path}\n{}\n{}", d.line_no, d.qualified_name);
    let id = format!("at-{}", &sha256_hex(id_material.as_bytes())[..16]);

    let mut expanded_hypotheses = Vec::new();
    for v in &d.scope_variables {
        expanded_hypotheses.push(format!("scope:{v}"));
    }
    for a in &d.all_assumptions {
        expanded_hypotheses.push(format!("assumption:{a}"));
    }
    for ax in &d.local_axioms {
        expanded_hypotheses.push(format!("local_axiom:{ax}"));
    }
    if d.has_sorry {
        expanded_hypotheses.push("warning:has_sorry".to_string());
    }

    let primitive_layer = if d.primitive_only {
        PRIMITIVE_ONLY.to_string()
    } else {
        NON_PRIMITIVE.to_string()
    };

    let triple = AtlasTriple {
        exact_signature: d.signature.clone(),
        expanded_hypotheses,
        primitive_layer,
        non_primitive_symbols: d.non_primitive_symbols.clone(),
    };

    AtlasEntry {
        id,
        slot_id: slot_id.to_string(),
        rel_path: rel_path.to_string(),
        line_no: d.line_no,
        namespace: d.namespace,
        decl_name: d.decl_name,
        qualified_name: d.qualified_name,
        kind: d.kind,
        file_sha256: file_sha256.to_string(),
        imports: d.imports,
        scope_variables: d.scope_variables,
        opens: d.opens,
        universes: d.universes,
        explicit_assumptions: d.explicit_assumptions,
        implicit_scope_assumptions: d.implicit_scope_assumptions,
        body_assumptions: d.body_assumptions,
        all_assumptions: d.all_assumptions,
        unconditional: d.unconditional,
        primitive_only: d.primitive_only,
        non_primitive_symbols: d.non_primitive_symbols,
        has_sorry: d.has_sorry,
        local_axioms: d.local_axioms,
        triple,
        referenced_decls: d.referenced_decls,
    }
}

struct WorkerFileResult {
    cache_key: String,
    cache_entry: Option<AtlasCacheEntry>,
    entries: Vec<AtlasEntry>,
    semantics: Vec<SemanticRecord>,
    byte_len: u64,
    from_cache: bool,
    oversize: bool,
    unreadable: bool,
    has_warning: bool,
    eof_open_scopes: bool,
    has_sorry: bool,
    parse_failed: bool,
}

fn process_one_file(
    file: &DiscoveredFile,
    prev_cache: &BTreeMap<String, AtlasCacheEntry>,
) -> WorkerFileResult {
    let cache_key = format!("{}::{}", file.slot_id, file.rel_path);
    let fs_path = to_fs_path(&file.abs_path);
    let Ok(meta) = fs::symlink_metadata(&fs_path) else {
        return WorkerFileResult {
            cache_key,
            cache_entry: None,
            entries: Vec::new(),
            semantics: Vec::new(),
            byte_len: 0,
            from_cache: false,
            oversize: false,
            unreadable: true,
            has_warning: false,
            eof_open_scopes: false,
            has_sorry: false,
            parse_failed: false,
        };
    };
    let byte_len = meta.len();
    if byte_len > MAX_FILE_BYTES {
        return WorkerFileResult {
            cache_key,
            cache_entry: None,
            entries: Vec::new(),
            semantics: Vec::new(),
            byte_len,
            from_cache: false,
            oversize: true,
            unreadable: false,
            has_warning: false,
            eof_open_scopes: false,
            has_sorry: false,
            parse_failed: false,
        };
    }
    let mtime_secs = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs())
        .unwrap_or(0);

    let Ok(raw_bytes) = fs::read(&fs_path) else {
        return WorkerFileResult {
            cache_key,
            cache_entry: None,
            entries: Vec::new(),
            semantics: Vec::new(),
            byte_len,
            from_cache: false,
            oversize: false,
            unreadable: true,
            has_warning: false,
            eof_open_scopes: false,
            has_sorry: false,
            parse_failed: false,
        };
    };
    let content_sha256 = sha256_hex(&raw_bytes);

    if let Some(hit) = prev_cache.get(&cache_key) {
        if hit.byte_len == byte_len
            && hit.mtime_secs == mtime_secs
            && hit.content_sha256 == content_sha256
        {
            return WorkerFileResult {
                cache_key,
                cache_entry: Some(hit.clone()),
                entries: hit.entries.clone(),
                semantics: hit.semantics.clone(),
                byte_len,
                from_cache: true,
                oversize: false,
                unreadable: false,
                has_warning: hit.diagnostic.has_warning(),
                eof_open_scopes: hit.diagnostic.unclosed_frames > 0,
                has_sorry: hit.file_has_sorry,
                parse_failed: hit.diagnostic.parse_panicked,
            };
        }
    }

    let content = String::from_utf8_lossy(&raw_bytes);
    // 单个坏文件只产生该文件诊断，不拖垮整库（审查 F1）。
    let (parsed, semantics) = match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        let parsed = parse_lean_file(&content);
        let semantics = extract_file_semantics(&content, &parsed.decls);
        (parsed, semantics)
    })) {
        Ok(p) => p,
        Err(_) => (crate::scope::ParsedFile::parse_failed(), Vec::new()),
    };
    let parse_failed = parsed.diagnostic.parse_panicked;
    let has_warning = parsed.diagnostic.has_warning();
    let eof_open_scopes = parsed.diagnostic.unclosed_frames > 0;
    let entries: Vec<AtlasEntry> = parsed
        .decls
        .into_iter()
        .map(|d| build_entry(&file.slot_id, &file.rel_path, &content_sha256, d))
        .collect();
    let cache_entry = AtlasCacheEntry {
        byte_len,
        mtime_secs,
        content_sha256,
        file_has_sorry: parsed.file_has_sorry,
        diagnostic: parsed.diagnostic,
        entries: entries.clone(),
        semantics: semantics.clone(),
    };
    WorkerFileResult {
        cache_key,
        cache_entry: Some(cache_entry),
        entries,
        semantics,
        byte_len,
        from_cache: false,
        oversize: false,
        unreadable: false,
        has_warning,
        eof_open_scopes,
        has_sorry: parsed.file_has_sorry,
        parse_failed,
    }
}

fn load_cache(path: &Path) -> AtlasCache {
    let Ok(bytes) = fs::read(to_fs_path(path)) else {
        return AtlasCache::default();
    };
    let cache: AtlasCache = serde_json::from_slice(&bytes).unwrap_or_default();
    if cache.schema_version != ATLAS_CACHE_SCHEMA_VERSION {
        return AtlasCache::default();
    }
    cache
}

/// 并发构建两级图谱的 Tier-1 静态索引，输出严格确定性排序。
pub fn build_atlas(opts: &IndexOptions) -> Result<AtlasIndex, String> {
    let started = Instant::now();
    let threads = opts.threads.max(1);

    let mut discovered = Vec::new();
    let mut skipped_symlink = 0u64;
    let mut slots = Vec::new();
    for spec in &opts.roots {
        if !spec.root.is_dir() {
            return Err(format!(
                "corpus root not a directory: {}",
                spec.root.display()
            ));
        }
        slots.push(spec.slot_id.clone());
        collect_lean_files(
            &spec.root,
            &spec.slot_id,
            &mut discovered,
            &mut skipped_symlink,
        );
    }
    slots.sort();
    slots.dedup();
    discovered.sort_by(|a, b| (&a.slot_id, &a.rel_path).cmp(&(&b.slot_id, &b.rel_path)));

    let prev_cache = opts
        .cache_path
        .as_deref()
        .map(load_cache)
        .unwrap_or_default();

    let chunk_size = if discovered.is_empty() {
        1
    } else {
        discovered.len().div_ceil(threads)
    };
    let mut worker_results: Vec<WorkerFileResult> = Vec::with_capacity(discovered.len());

    if threads <= 1 || discovered.len() <= 1 {
        for f in &discovered {
            worker_results.push(process_one_file(f, &prev_cache.files));
        }
    } else {
        let chunks: Vec<&[DiscoveredFile]> = discovered.chunks(chunk_size).collect();
        let prev_ref = &prev_cache.files;
        let per_thread: Result<Vec<Vec<WorkerFileResult>>, String> = std::thread::scope(|s| {
            let handles: Vec<_> = chunks
                .into_iter()
                .map(|chunk| {
                    s.spawn(move || {
                        let mut local = Vec::with_capacity(chunk.len());
                        for f in chunk {
                            local.push(process_one_file(f, prev_ref));
                        }
                        local
                    })
                })
                .collect();
            handles
                .into_iter()
                .map(|h| {
                    h.join()
                        .map_err(|_| "index worker thread panicked".to_string())
                })
                .collect()
        });
        // 工作线程 panic 必须显式报错，不能静默丢弃整块文件导致不同线程数产物不一致。
        for batch in per_thread? {
            worker_results.extend(batch);
        }
    }

    let mut stats = AtlasStats {
        files_scanned: discovered.len() as u64,
        files_skipped_symlink: skipped_symlink,
        threads,
        ..AtlasStats::default()
    };
    let mut next_cache = AtlasCache {
        schema_version: ATLAS_CACHE_SCHEMA_VERSION,
        files: BTreeMap::new(),
    };
    let mut paired: Vec<(AtlasEntry, SemanticRecord)> = Vec::new();

    for res in worker_results {
        stats.bytes_scanned += res.byte_len;
        if res.oversize {
            stats.files_skipped_oversize += 1;
            continue;
        }
        if res.unreadable {
            stats.files_unreadable += 1;
            continue;
        }
        if res.has_warning {
            stats.files_with_warnings += 1;
        }
        if res.eof_open_scopes {
            stats.files_with_eof_open_scopes += 1;
        }
        if res.has_sorry {
            stats.files_with_sorry += 1;
        }
        if res.parse_failed {
            stats.files_parse_failed += 1;
        }
        if res.from_cache {
            stats.cache.cache_hits += 1;
            stats.cache.entries_from_cache += res.entries.len() as u64;
        } else {
            stats.cache.cache_misses += 1;
            stats.cache.entries_parsed += res.entries.len() as u64;
            stats.files_parsed += 1;
        }
        if let Some(ce) = res.cache_entry {
            next_cache.files.insert(res.cache_key, ce);
        }
        let mut sem = res.semantics.into_iter();
        for e in res.entries {
            let record = sem.next().unwrap_or_else(|| {
                SemanticRecord::unparsed("semantic_missing", "该条目没有对应的语义记录")
            });
            paired.push((e, record));
        }
    }

    // 严格确定性排序：确保任意线程数产物一致。
    paired.sort_by(|a, b| {
        (
            &a.0.slot_id,
            &a.0.rel_path,
            a.0.line_no,
            &a.0.qualified_name,
        )
            .cmp(&(
                &b.0.slot_id,
                &b.0.rel_path,
                b.0.line_no,
                &b.0.qualified_name,
            ))
    });
    let (entries, semantics): (Vec<AtlasEntry>, Vec<SemanticRecord>) = paired.into_iter().unzip();

    for e in &entries {
        if !e.implicit_scope_assumptions.is_empty() {
            stats.decls_with_implicit_assumptions += 1;
        }
        if e.unconditional {
            stats.decls_unconditional += 1;
        }
        if e.primitive_only {
            stats.decls_primitive_only += 1;
        } else {
            stats.decls_non_primitive += 1;
        }
    }
    stats.decls_total = entries.len() as u64;
    stats.elapsed_ms = started.elapsed().as_millis() as u64;

    let canonical_entries = serde_json::to_vec(&entries)
        .map_err(|e| format!("failed to serialize entries for hash: {e}"))?;
    let entries_sha256 = sha256_hex(&canonical_entries);

    if let Some(cache_path) = &opts.cache_path {
        if let Some(parent) = cache_path.parent() {
            let _ = fs::create_dir_all(to_fs_path(parent));
        }
        let cache_bytes = serde_json::to_vec(&next_cache)
            .map_err(|e| format!("failed to serialize cache: {e}"))?;
        fs::write(to_fs_path(cache_path), cache_bytes)
            .map_err(|e| format!("failed to write cache {}: {e}", cache_path.display()))?;
    }

    if let Some(semantic_path) = &opts.semantic_out {
        let semantic_entries: Vec<SemanticIndexEntry> = entries
            .iter()
            .zip(semantics)
            .map(|(e, record)| SemanticIndexEntry {
                entry_id: e.id.clone(),
                slot_id: e.slot_id.clone(),
                rel_path: e.rel_path.clone(),
                line_no: e.line_no,
                qualified_name: e.qualified_name.clone(),
                kind: e.kind.clone(),
                file_sha256: e.file_sha256.clone(),
                record,
            })
            .collect();
        let records_sha256 = semantic_records_sha256(&semantic_entries);
        let semantic_index = SemanticIndex {
            schema: SEMANTIC_INDEX_SCHEMA.to_string(),
            extractor: SEMANTIC_EXTRACTOR.to_string(),
            atlas_schema_version: ATLAS_SCHEMA_VERSION,
            atlas_generator: ATLAS_GENERATOR.to_string(),
            atlas_entries_sha256: entries_sha256.clone(),
            records_sha256,
            stats: summarize(&semantic_entries),
            records: semantic_entries,
        };
        let bytes = serde_json::to_vec_pretty(&semantic_index)
            .map_err(|e| format!("failed to serialize semantic index: {e}"))?;
        if let Some(parent) = semantic_path.parent() {
            let _ = fs::create_dir_all(to_fs_path(parent));
        }
        fs::write(to_fs_path(semantic_path), bytes).map_err(|e| {
            format!(
                "failed to write semantic index {}: {e}",
                semantic_path.display()
            )
        })?;
    }

    Ok(AtlasIndex {
        schema_version: ATLAS_SCHEMA_VERSION,
        generator: ATLAS_GENERATOR.to_string(),
        slots,
        entries_sha256,
        stats,
        entries,
    })
}

/// 按关键词、槽位、假设与原语层检索图谱三元组。
pub fn query_atlas(index: &AtlasIndex, opts: &QueryOptions) -> QueryResponse {
    let q_tokens: Vec<String> = opts
        .query
        .split_whitespace()
        .map(|s| s.to_lowercase())
        .collect();
    let assumption_filter = opts.assumption.as_deref().map(str::to_lowercase);

    let mut matched: Vec<AtlasEntry> = index
        .entries
        .iter()
        .filter(|e| {
            if let Some(slot) = &opts.slot {
                if &e.slot_id != slot {
                    return false;
                }
            }
            if opts.primitive_only && !e.primitive_only {
                return false;
            }
            if opts.unconditional_only && !e.unconditional {
                return false;
            }
            if let Some(ref af) = assumption_filter {
                if !e.all_assumptions.iter().any(|a| a.to_lowercase() == *af) {
                    return false;
                }
            }
            if q_tokens.is_empty() {
                return true;
            }
            let hay = format!(
                "{} {} {} {} {}",
                e.qualified_name,
                e.triple.exact_signature,
                e.triple.expanded_hypotheses.join(" "),
                e.rel_path,
                e.kind
            )
            .to_lowercase();
            q_tokens.iter().all(|tok| hay.contains(tok))
        })
        .cloned()
        .collect();

    let total_matched = matched.len();
    let limit = if opts.limit == 0 { 20 } else { opts.limit };
    matched.truncate(limit);
    let returned = matched.len();
    QueryResponse {
        total_matched,
        returned,
        hits: matched,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_temp_dir(tag: &str) -> PathBuf {
        let nanos = std::time::SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("pm_atlas_test_{tag}_{nanos}"));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn multithreaded_index_is_deterministic_and_cache_works() {
        let root = make_temp_dir("det");
        fs::write(
            root.join("A.lean"),
            "section S\nvariable (h : ERH)\ntheorem t1 : Nat := 1\nend S\ntheorem t2 : Nat := 2\n",
        )
        .unwrap();
        fs::write(
            root.join("B.lean"),
            "theorem t3 (n : Nat) : vonMangoldt n = 0 := by rfl\n",
        )
        .unwrap();
        let cache = root.join("atlas_cache.json");

        let idx1 = build_atlas(&IndexOptions {
            roots: vec![CorpusRootSpec {
                slot_id: "slot_a".into(),
                root: root.clone(),
            }],
            threads: 1,
            cache_path: Some(cache.clone()),
            semantic_out: None,
        })
        .unwrap();
        let idx4 = build_atlas(&IndexOptions {
            roots: vec![CorpusRootSpec {
                slot_id: "slot_a".into(),
                root: root.clone(),
            }],
            threads: 4,
            cache_path: Some(cache.clone()),
            semantic_out: None,
        })
        .unwrap();

        assert_eq!(idx1.entries_sha256, idx4.entries_sha256);
        assert_eq!(idx1.stats.decls_total, 3);
        assert_eq!(idx4.stats.cache.cache_hits, 2);
        assert_eq!(idx4.stats.cache.cache_misses, 0);

        let qr = query_atlas(
            &idx1,
            &QueryOptions {
                assumption: Some("ERH".into()),
                limit: 10,
                ..QueryOptions::default()
            },
        );
        assert_eq!(qr.total_matched, 1);
        assert_eq!(qr.hits[0].qualified_name, "t1");
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn semantic_sidecar_is_bound_to_atlas_and_survives_cache() {
        let root = make_temp_dir("sem");
        fs::write(
            root.join("A.lean"),
            "theorem t (n : Nat) (h : n = 0) : n ≤ 1 := by omega\ntheorem u : 1 = 1 := rfl\n",
        )
        .unwrap();
        let cache = root.join("atlas_cache.json");
        let semantic = root.join("semantic.json");
        let opts = |semantic_out: PathBuf| IndexOptions {
            roots: vec![CorpusRootSpec {
                slot_id: "slot_a".into(),
                root: root.clone(),
            }],
            threads: 1,
            cache_path: Some(cache.clone()),
            semantic_out: Some(semantic_out),
        };
        let idx1 = build_atlas(&opts(semantic.clone())).unwrap();
        let doc1: SemanticIndex = serde_json::from_slice(&fs::read(&semantic).unwrap()).unwrap();
        assert_eq!(doc1.schema, SEMANTIC_INDEX_SCHEMA);
        assert_eq!(doc1.atlas_entries_sha256, idx1.entries_sha256);
        assert_eq!(
            doc1.records_sha256,
            crate::semantic::semantic_records_sha256(&doc1.records)
        );
        assert_eq!(doc1.records_sha256.len(), 64);
        assert_eq!(doc1.records.len(), 2);
        assert_eq!(doc1.records[0].entry_id, idx1.entries[0].id);
        assert_eq!(doc1.records[0].qualified_name, "t");
        assert_eq!(
            doc1.records[0].record.relation,
            crate::semantic::SEMANTIC_RELATION_EXPLICIT_IMPLICATION
        );
        assert_eq!(doc1.records[0].record.premises.len(), 1);
        assert_eq!(
            doc1.records[1].record.relation_reason,
            "no_premises_plain_statement"
        );
        assert_eq!(doc1.stats.explicit_implication, 1);
        assert_eq!(doc1.stats.total, 2);

        // 走缓存重建：语义记录随缓存条目一起复用，旁路内容逐字段一致。
        let semantic2 = root.join("semantic2.json");
        let idx2 = build_atlas(&opts(semantic2.clone())).unwrap();
        assert_eq!(idx2.stats.cache.cache_hits, 1);
        let doc2: SemanticIndex = serde_json::from_slice(&fs::read(&semantic2).unwrap()).unwrap();
        assert_eq!(doc1, doc2);
        let _ = fs::remove_dir_all(&root);
    }
}
