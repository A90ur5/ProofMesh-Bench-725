//! 集成测试：\`pm-atlas index\` 在 \`--threads 1\` 与 \`--threads 4\` 下产物字节级一致，
//! 且 v2 新增的 \`referenced_decls\` 参与 \`entries_sha256\`。

use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

fn scratch_dir(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("pm-atlas-it-{tag}-{}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).unwrap();
    dir
}

fn write_corpus(root: &Path) {
    for i in 0..12 {
        let sub = root.join(format!("Pkg{}", i % 3));
        fs::create_dir_all(&sub).unwrap();
        let src = format!(
            "import Mathlib\n\
             @[expose] public section\n\
             namespace Demo.M{i}\n\
             variable (hERH : ERH)\n\
             /-- 文档注释：end Demo -/\n\
             theorem t{i} (n : Nat) (h : 0 < n) : Nat.succ n ≠ 0 := by\n  \
               have hx := Nat.pos_iff_ne_zero.mp h\n  \
               exact Nat.succ_ne_zero «n.weird»\n\
             inductive C{i} where\n  | a\n  | b\n\
             instance : Inhabited C{i} := ⟨C{i}.a⟩\n\
             end Demo.M{i}\n"
        );
        fs::write(sub.join(format!("F{i}.lean")), src).unwrap();
    }
}

fn run_index(root: &Path, threads: usize, out: &Path) -> serde_json::Value {
    let status = Command::new(env!("CARGO_BIN_EXE_pm-atlas"))
        .arg("index")
        .arg("--root")
        .arg(format!("demo={}", root.display()))
        .arg("--threads")
        .arg(threads.to_string())
        .arg("--out")
        .arg(out)
        .output()
        .expect("spawn pm-atlas");
    assert!(
        status.status.success(),
        "pm-atlas failed: {}",
        String::from_utf8_lossy(&status.stderr)
    );
    serde_json::from_slice(&fs::read(out).unwrap()).unwrap()
}

#[test]
fn index_threads_1_and_4_are_byte_identical_with_referenced_decls() {
    let dir = scratch_dir("threads");
    let corpus = dir.join("corpus");
    write_corpus(&corpus);
    let a = run_index(&corpus, 1, &dir.join("a.json"));
    let b = run_index(&corpus, 4, &dir.join("b.json"));
    assert_eq!(a["entries_sha256"], b["entries_sha256"]);
    assert_eq!(a["entries"], b["entries"]);
    assert_eq!(a["schema_version"], 2);
    assert_eq!(a["stats"]["files_with_warnings"], 0);
    assert_eq!(a["stats"]["files_with_eof_open_scopes"], 12);

    let entries = a["entries"].as_array().unwrap();
    // 每个文件：1 条定理 + 1 条 inductive（匿名 instance 不建条目）。
    assert_eq!(entries.len(), 24);
    let t0 = entries
        .iter()
        .find(|e| e["qualified_name"] == "Demo.M0.t0")
        .expect("Demo.M0.t0 indexed");
    let refs: Vec<&str> = t0["referenced_decls"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap())
        .collect();
    assert!(refs.contains(&"Nat.succ_ne_zero"));
    assert!(refs.contains(&"Nat.pos_iff_ne_zero.mp"));
    assert!(refs.contains(&"«n.weird»"));
    assert!(!refs.contains(&"hx"));
    let mut sorted = refs.clone();
    sorted.sort_unstable();
    sorted.dedup();
    assert_eq!(sorted, refs);

    let _ = fs::remove_dir_all(&dir);
}
