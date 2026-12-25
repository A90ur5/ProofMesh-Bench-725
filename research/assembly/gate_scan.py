"""门控清单的完整性扫描：静态读 `tests/test_*.py` 的源码，找出带门控迹象的用例，再与 `gated_tests.json` 对照。

只用 `ast` 读源码，不导入、不执行任何测试，也不看本机有没有二进制、Lean 或符号链接权限：
同一个检出、同一份清单，在哪台机器上扫出来的都是同一份结果，所以它可以进报告的确定性段。

对照给出五份清单：
- `uncatalogued`：扫描看到门控迹象、清单里却没有的用例（清单过期）；
- `undeclared_signs`：清单里按编号收了这条用例，但它碰到的二进制或符号链接没有写在 `gate` / `silent_gates` 里；
- `ids_not_found`：清单里的编号所在的测试文件在，文件里却没有这个类名或方法名（改名或删除）；
- `unreadable_files`：读不了或解析不了的测试文件（里面有没有带门控的用例，不知道）；
- `stale_exceptions`：例外清单里已经对不上任何东西的条目。
前四份只要有一条，清单就不完整（`complete = false`）；第五份只提示，理由见 docs/INT4_ASSEMBLY_CHECKLIST.md 第 7 节。

这项检查在总装时做（第 11 步 `tests.gated`，以及 `cli check-catalogue`），不是仓库 CI 的不变量：
别人新增一条带门控的用例，不应当让 `dev` 的单测变红；它应当让下一次总装失败，并点名那条用例。
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from .common import BINARY_ENVS, digest

SCAN_SCHEMA = "pm725.assembly.gate-scan/v1"
TEST_FILE_GLOB = "test_*.py"
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
# 读不了的几种：文件没法读、不是 UTF-8（ValueError）、语法在这个解释器上解析不了、嵌套太深。
_UNREADABLE = (OSError, SyntaxError, ValueError, RecursionError)


# ---------------------------------------------------------------- 单个文件的扫描


def _env_name(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and node.value in BINARY_ENVS else None


def _removals(func: ast.AST) -> tuple[set[int], dict[str, tuple[str, bool]]]:
    """一个函数里“只为把二进制环境变量拿掉”的引用。拿掉变量是让用例不随本机装了哪个二进制而变，不是依赖它。

    返回（不算门控迹象的常量节点，{参数名: (环境变量名, 参数取什么真假时照样拿掉)}）：
    - `os.environ.pop("PM_X_BIN", …)` 与 `k != "PM_X_BIN"` 是拿掉；
    - 拿掉的那一句直接套在 `if 参数:` 或 `if not 参数:` 里、且参数的默认值正好让它被拿掉时，默认调用不依赖这个二进制；
      调用方显式传这个参数、传的又不是“照样拿掉”的常量，才算碰到二进制（由 `_switched_on` 在调用处判断）；
    - 套在别的条件里、套了不止一层条件、或默认值不拿掉的，看不懂，照旧算门控迹象。
    """
    candidates: dict[int, str] = {}
    for sub in ast.walk(func):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "pop" and sub.args and _env_name(sub.args[0]):
            candidates[id(sub.args[0])] = sub.args[0].value
        elif isinstance(sub, ast.Compare) and len(sub.ops) == 1 and isinstance(sub.ops[0], ast.NotEq):
            candidates.update({id(c): c.value for c in (sub.left, *sub.comparators) if _env_name(c)})
    defaults: dict[str, object] = {}
    if isinstance(func, _FUNCTIONS):
        args = func.args
        positional = args.posonlyargs + args.args
        pairs = list(zip(positional[len(positional) - len(args.defaults):], args.defaults)) + list(zip(args.kwonlyargs, args.kw_defaults))
        defaults = {a.arg: d.value for a, d in pairs if isinstance(d, ast.Constant)}
    guards: dict[int, list[tuple[str, bool] | None]] = {}
    for sub in ast.walk(func):
        if not isinstance(sub, ast.If):
            continue
        negated = isinstance(sub.test, ast.UnaryOp) and isinstance(sub.test.op, ast.Not)
        name = sub.test.operand if negated else sub.test
        known = (name.id, not negated) if isinstance(name, ast.Name) and name.id in defaults else None
        for branch, guard in ((sub.body, known), (sub.orelse, None)):
            for stmt in branch:
                for inner in ast.walk(stmt):
                    if id(inner) in candidates:
                        guards.setdefault(id(inner), []).append(guard)
    ignored, switches = set(), {}
    for node_id, env in candidates.items():
        seen = guards.get(node_id, [])
        if not seen:
            ignored.add(node_id)
        elif len(seen) == 1 and seen[0] is not None and bool(defaults[seen[0][0]]) == seen[0][1]:
            ignored.add(node_id)
            switches[seen[0][0]] = (env, seen[0][1])
    return ignored, switches


def _docstrings(node: ast.AST) -> set[int]:
    """函数与类的文档字符串：说明文字里提到环境变量名不是读它。"""
    out: set[int] = set()
    for sub in ast.walk(node):
        body = getattr(sub, "body", None) if isinstance(sub, (*_FUNCTIONS, ast.ClassDef)) else None
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
            out.add(id(body[0].value))
    return out


def _signs(node: ast.AST, ignored: set[int] = frozenset()) -> set[str]:
    """一段代码里的门控迹象：skip、symlink，或某个二进制环境变量名。

    不算的两种：文档字符串里的提及；`ignored` 里的常量（只为拿掉变量的引用，见 `_removals`）。
    """
    names: set[str] = set()
    ignored = set(ignored) | _docstrings(node)
    for sub in ast.walk(node):
        if isinstance(sub, ast.Attribute):
            names.add(sub.attr)
        elif isinstance(sub, ast.Name):
            names.add(sub.id)
        elif isinstance(sub, ast.Constant) and isinstance(sub.value, str) and id(sub) not in ignored:
            names.update(env for env in BINARY_ENVS if env in sub.value)
    out = names & set(BINARY_ENVS)
    if names & {"skipTest", "SkipTest", "skipIf", "skipUnless"}:
        out.add("skip")
    if names & {"symlink", "symlink_to"}:
        out.add("symlink")
    return out


def _called(node: ast.AST) -> set[str]:
    return {sub.attr if isinstance(sub, ast.Attribute) else sub.id for sub in ast.walk(node) if isinstance(sub, (ast.Attribute, ast.Name))}


def _switched_on(node: ast.AST, switches: dict[str, dict[str, tuple[str, bool]]]) -> set[str]:
    """调用了“默认把二进制变量拿掉”的辅助函数、却显式传参让它不拿掉：这样的调用碰到了本机的二进制。"""
    out: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and isinstance(sub.func, (ast.Attribute, ast.Name)):
            callee = sub.func.attr if isinstance(sub.func, ast.Attribute) else sub.func.id
            for keyword in sub.keywords:
                env, removes_when = switches.get(callee, {}).get(keyword.arg, (None, None))
                if env and not (isinstance(keyword.value, ast.Constant) and bool(keyword.value.value) == removes_when):
                    out.add(env)
    return out


def scan_gates(path: Path) -> dict[str, set[str]]:
    """一个测试文件里带门控迹象的用例：{用例编号: 迹象}。迹象沿辅助函数、类装饰器和 setUp/setUpClass 传到用例上。"""
    return _scan_module(ast.parse(path.read_text(encoding="utf-8")), path.stem)


def _scan_module(tree: ast.Module, stem: str) -> dict[str, set[str]]:
    helpers: dict[str, set[str]] = {}
    calls: dict[str, set[str]] = {}
    switches: dict[str, dict[str, tuple[str, bool]]] = {}
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
    helper_nodes = [node for node in [n for n in tree.body if isinstance(n, _FUNCTIONS)] + [m for c in classes for m in c.body if isinstance(m, _FUNCTIONS)]
                    if not node.name.startswith("test")]
    removed = {id(node): _removals(node) for node in helper_nodes}
    for node in helper_nodes:
        switches.setdefault(node.name, {}).update(removed[id(node)][1])

    def own(node: ast.AST, ignored: set[int] = frozenset()) -> set[str]:
        return _signs(node, ignored) | _switched_on(node, switches)

    for node in helper_nodes:
        helpers[node.name] = helpers.get(node.name, set()) | own(node, removed[id(node)][0])
        calls[node.name] = calls.get(node.name, set()) | _called(node)
    changed = True
    while changed:
        changed = False
        for name in helpers:
            for callee in calls[name] & set(helpers):
                if not helpers[callee] <= helpers[name]:
                    helpers[name] |= helpers[callee]
                    changed = True

    def with_helpers(node: ast.AST) -> set[str]:
        return own(node, _removals(node)[0]).union(*(helpers[c] for c in _called(node) & set(helpers)))

    out: dict[str, set[str]] = {}
    for cls in classes:
        shared: set[str] = set().union(*(with_helpers(d) for d in cls.decorator_list))
        for item in cls.body:
            if isinstance(item, _FUNCTIONS) and item.name in ("setUp", "setUpClass"):
                shared |= with_helpers(item)
        for item in cls.body:
            if isinstance(item, _FUNCTIONS) and item.name.startswith("test"):
                found = shared | with_helpers(item)
                if found:
                    out[f"{stem}.{cls.name}.{item.name}"] = found
    return out


# ---------------------------------------------------------------- 整棵测试树与清单的对照


def scan_exceptions(catalogue: dict[str, Any]) -> tuple[dict[str, str], dict[str, str], dict[str, set[str]]]:
    """清单里的例外：（不扫描的文件 {文件名: 理由}，扫描看得到但不是门控的用例 {编号: 理由}，替身二进制 {编号: 豁免的迹象}）。

    每条都必须带一句非空的理由；写得不成形就抛错，不当成“没有例外”。清单里没有 `scan_exceptions` 一块时三份都是空的。
    """
    block = catalogue.get("scan_exceptions", {})
    if not isinstance(block, dict):
        raise ValueError("scan_exceptions must be an object")

    def rows(name: str, key: str) -> list[dict[str, Any]]:
        items = block.get(name, [])
        if not isinstance(items, list):
            raise ValueError(f"scan_exceptions.{name} must be a list")
        for item in items:
            if not (isinstance(item, dict) and isinstance(item.get(key), str) and item[key]
                    and isinstance(item.get("reason"), str) and item["reason"].strip()):
                raise ValueError(f"scan_exceptions.{name}: every entry needs {key!r} and a non-empty 'reason'")
        keys = [item[key] for item in items]
        if len(keys) != len(set(keys)):
            raise ValueError(f"scan_exceptions.{name}: duplicate {key!r}")
        return items

    stand_in: dict[str, set[str]] = {}
    for item in rows("stand_in_binary", "id"):
        signs = item.get("signs")
        if not (isinstance(signs, list) and signs and all(isinstance(s, str) and s in BINARY_ENVS for s in signs)):
            raise ValueError(f"scan_exceptions.stand_in_binary: 'signs' of {item['id']} must be a non-empty list of {list(BINARY_ENVS)}")
        stand_in[item["id"]] = set(signs)
    return ({item["file"]: item["reason"] for item in rows("excluded_files", "file")},
            {item["id"]: item["reason"] for item in rows("seen_but_not_gated", "id")}, stand_in)


def check_catalogue(catalogue: dict[str, Any], tests_dir: Path) -> dict[str, Any]:
    """扫描 `tests_dir` 下的 `test_*.py`，与清单对照。结果只含排过序的相对名字和计数，不含路径。"""
    if not tests_dir.is_dir():
        raise FileNotFoundError(f"not a directory: {tests_dir}")
    excluded, not_gated, stand_in = scan_exceptions(catalogue)
    entries: dict[str, dict[str, Any]] = {t["id"]: t for t in catalogue["tests"]}
    files = sorted((p for p in tests_dir.glob(TEST_FILE_GLOB) if p.is_file()), key=lambda p: p.name)
    seen: dict[str, set[str]] = {}
    unreadable: list[str] = []
    defined: dict[str, tuple[set[str], set[str]]] = {}  # {测试模块: (文件里的类名, 文件里的函数名)}
    for path in files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            if path.name not in excluded:
                seen.update(_scan_module(tree, path.stem))
        except _UNREADABLE:
            unreadable.append(path.name)
            continue
        nodes = list(ast.walk(tree))
        defined[path.stem] = ({n.name for n in nodes if isinstance(n, ast.ClassDef)}, {n.name for n in nodes if isinstance(n, _FUNCTIONS)})

    def covered(test_id: str) -> bool:  # 清单的编号写到方法，或只写到类（整类收录）
        return any(test_id == c or test_id.startswith(c + ".") for c in entries)

    uncatalogued = [{"id": t, "signs": sorted(seen[t])} for t in sorted(seen) if t not in not_gated and not covered(t)]
    # 不跳过却依赖二进制或符号链接的用例（静默门控），清单里必须声明。只核对按编号收录的条目；整类收录的没有逐条的 gate 可对。
    undeclared = []
    for test_id in sorted(seen):
        entry = entries.get(test_id)
        if entry is None or test_id in not_gated:
            continue
        declared = set(entry.get("silent_gates", [])) | set(entry["gate"].split("+"))  # 几个条件用 + 连起来
        missing = sorted(seen[test_id] - {"skip"} - stand_in.get(test_id, set()) - declared)
        if missing:
            undeclared.append({"id": test_id, "signs": missing, "declared": sorted(declared)})

    # 清单里的编号，测试文件在这个检出上、文件里却没有这个类名或方法名：多半是改了名，清单要跟着改。
    # 只看名字在不在这个文件里：类名在文件的任何位置，方法名也在文件的任何位置（不限于那个类，本文件里的基类、混入类里定义的也算）。
    # 从别的文件继承来的方法、运行时才生成的类，这里会读成找不到；清单里现在没有这样的条目，将来若有，先改这条规则。
    # 测试文件不在的编号不查：模块合入之前它的测试文件不在，运行时那是 `test_not_on_this_sha`。
    # 这是静态的预检；`run` 里逐条的结论仍以探针为准（`test_id_not_found`）。
    not_found = []
    for test_id in sorted(entries):
        parts = test_id.split(".")
        classes, functions = defined.get(parts[0], (None, None))
        if classes is None or len(parts) not in (2, 3):
            continue
        if parts[1] not in classes or (len(parts) == 3 and parts[2] not in functions):
            not_found.append(test_id)

    # 例外条目对不上任何东西。只查测试文件在这个检出上、并且确实扫描了的：模块合入之前它的测试文件不在，那不算过期。
    scanned = {p.stem for p in files if p.name not in excluded and p.name not in unreadable}
    stale = []
    for name, ids in (("seen_but_not_gated", not_gated), ("stand_in_binary", stand_in)):
        for test_id in sorted(ids):
            if name == "stand_in_binary" and test_id not in entries:
                stale.append({"id": test_id, "list": name, "problem": "not_in_catalogue"})  # 这种豁免只对按编号收录的条目起作用
            if test_id.split(".")[0] not in scanned:
                continue
            if test_id not in seen:
                stale.append({"id": test_id, "list": name, "problem": "not_seen_by_scan"})  # 改名、删除，或不再有门控迹象
            elif name == "stand_in_binary" and not stand_in[test_id] <= seen[test_id]:
                stale.append({"id": test_id, "list": name, "problem": "sign_not_seen_by_scan"})
    return {
        "schema": SCAN_SCHEMA,
        "scanned": f"tests/{TEST_FILE_GLOB}",
        "files_scanned": len(scanned),
        "files_excluded": [p.name for p in files if p.name in excluded],
        "gated_tests_seen": len(seen),
        "seen_sha256": digest({t: sorted(signs) for t, signs in seen.items()}),
        "catalogue_entries": len(entries),
        "exceptions": {"excluded_files": len(excluded), "seen_but_not_gated": len(not_gated), "stand_in_binary": len(stand_in)},
        "uncatalogued": uncatalogued,
        "undeclared_signs": undeclared,
        "ids_not_found": not_found,
        "unreadable_files": unreadable,
        "stale_exceptions": stale,
        "complete": not (uncatalogued or undeclared or not_found or unreadable),
    }


_GAP_LISTS = ("uncatalogued", "undeclared_signs", "ids_not_found", "unreadable_files")


def scan_gaps(scan: Any) -> list[tuple[str, str]] | None:
    """一份扫描结果里让清单不完整的每一条：（代码, 说明）。扫描结果不成形、或 `complete` 与清单对不上时返回 None。

    `decide` 用它读报告：读不出（旧版本工具出的报告没有这一块）不等于“清单完整”。
    """
    if not isinstance(scan, dict) or scan.get("schema") != SCAN_SCHEMA or not isinstance(scan.get("complete"), bool):
        return None
    if not all(isinstance(scan.get(k), list) for k in (*_GAP_LISTS, "stale_exceptions")):
        return None
    named = scan["uncatalogued"] + scan["undeclared_signs"]
    if not all(isinstance(x, dict) and isinstance(x.get("id"), str) and isinstance(x.get("signs"), list)
               and all(isinstance(s, str) for s in x["signs"]) for x in named):
        return None
    if not all(isinstance(name, str) for name in scan["ids_not_found"] + scan["unreadable_files"]):
        return None
    gaps = [(f"gated_test_uncatalogued:{x['id']}", "扫描看到门控迹象（" + "、".join(x["signs"]) + "），门控测试清单里没有这条用例")
            for x in scan["uncatalogued"]]
    gaps += [(f"gated_sign_undeclared:{x['id']}", "清单里这条用例没有声明它碰到的 " + "、".join(x["signs"]))
             for x in scan["undeclared_signs"]]
    gaps += [(f"gated_catalogue_id_not_found:{name}", "清单里的编号所在的测试文件在，文件里却没有这个类名或方法名（改名或删除）")
             for name in scan["ids_not_found"]]
    gaps += [(f"gated_scan_file_unreadable:{name}", "测试文件读不了或解析不了，里面有没有带门控的用例不知道")
             for name in scan["unreadable_files"]]
    return gaps if scan["complete"] == (not gaps) else None


def summarize_scan(scan: dict[str, Any]) -> dict[str, Any]:
    """报告 `totals` 里的那几个数。"""
    return {"complete": scan["complete"], "files_scanned": scan["files_scanned"], "gated_tests_seen": scan["gated_tests_seen"],
            **{k: len(scan[k]) for k in (*_GAP_LISTS, "stale_exceptions")}}


def gap_count(scan: dict[str, Any]) -> int:
    return sum(len(scan[k]) for k in _GAP_LISTS)


_STALE_TEXT = {
    "not_seen_by_scan": "测试文件在，但扫描在这个编号上看不到门控迹象（改名、删除，或不再碰门控）",
    "sign_not_seen_by_scan": "豁免的二进制迹象，扫描在这条用例上已经看不到",
    "not_in_catalogue": "清单里没有按编号收录这条用例，这条豁免不起作用",
}


def stale_text(problem: str) -> str:
    return _STALE_TEXT.get(problem, problem)


def render_text(scan: dict[str, Any]) -> str:
    """`check-catalogue` 打印的文字：一行概况，五份清单逐条，最后一行结论。"""
    excluded = "、".join(scan["files_excluded"]) or "无"
    lines = [f"scanned {scan['files_scanned']} files matching {scan['scanned']}（按清单不扫描：{excluded}）；"
             f"看到带门控迹象的用例 {scan['gated_tests_seen']} 条；清单 {scan['catalogue_entries']} 项"]
    lines += [f"UNCATALOGUED {x['id']}  signs: {', '.join(x['signs'])}" for x in scan["uncatalogued"]]
    lines += [f"UNDECLARED {x['id']}  signs: {', '.join(x['signs'])}  declared: {', '.join(x['declared'])}" for x in scan["undeclared_signs"]]
    lines += [f"ID-NOT-FOUND {name}" for name in scan["ids_not_found"]]
    lines += [f"UNREADABLE {name}" for name in scan["unreadable_files"]]
    lines += [f"STALE-EXCEPTION {x['list']} {x['id']}: {x['problem']}（{stale_text(x['problem'])}）" for x in scan["stale_exceptions"]]
    if scan["stale_exceptions"]:
        lines.append(f"NOTE: 例外清单里有 {len(scan['stale_exceptions'])} 条已经对不上，只提示，不影响结论；请从 scan_exceptions 里删掉或改正。")
    lines.append("VERDICT complete: 扫描看到的带门控用例都在清单里，碰到的二进制与符号链接都已声明，清单里的编号在测试文件里都找得到。"
                 "这只是静态扫描，没有执行任何测试。"
                 if scan["complete"] else
                 f"VERDICT incomplete: 门控清单有 {gap_count(scan)} 处不完整，见上；补进 research/assembly/gated_tests.json 之后再总装。")
    return "\n".join(lines)
