"""编译固定槽位的 Lean 源码并调用核验器。源码摘要、工具链版本不符即拒绝运行。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePath
from typing import Any

from .contract import load_slot

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
CHECKER = HERE / "lean" / "Evidence.lean"
CHECKER_MODULE = "RelationEvidenceChecker"
DEFAULT_SLOT = HERE / "slot.json"
_KEEP_ENV = {"PATH", "HOME", "ELAN_HOME", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "USERPROFILE", "LANG", "LC_ALL"}
_AXIOMS = re.compile(r"'([^']+)' (?:does not depend on any axioms|depends on axioms: \[([^\]]*)\])", re.S)


class LeanUnavailable(RuntimeError):
    """本机没有与槽位匹配的 Lean。"""


class LeanFailure(RuntimeError):
    """Lean 运行失败（不是数学结论）。"""


class LeanTimeout(LeanFailure):
    """Lean 运行超时（不是数学结论）。"""


def producer() -> dict[str, str]:
    """产生结果的代码摘要。核验器或规则变了，旧产物就不再有效。"""
    names = ("contract", "corpus", "engine", "followup", "lean_slot", "matcher")
    files = [CHECKER, DEFAULT_SLOT, *(HERE / f"{n}.py" for n in names)]
    return {digest_key(f, HERE): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}


def digest_key(path: PurePath, base: PurePath) -> str:
    """参与摘要的路径一律用 `/`，否则 Windows 与 Linux 会得到不同的产物。"""
    return path.relative_to(base).as_posix()


def _env(lean_path: Path | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() in _KEEP_ENV}
    if lean_path is not None:
        env["LEAN_PATH"] = str(lean_path)
    return env


def lean_command(slot: dict[str, Any]) -> list[str]:
    """`PM_LEAN_BIN` 指定具体可执行文件；否则经 elan 选择槽位工具链（不触发下载）。"""
    explicit = os.environ.get("PM_LEAN_BIN")
    if explicit:
        cmd = [explicit]
    else:
        elan = shutil.which("elan")
        if elan is None:
            raise LeanUnavailable("elan not found; install the slot toolchain or set PM_LEAN_BIN")
        listed = subprocess.run([elan, "toolchain", "list"], capture_output=True, encoding="utf-8", timeout=30, env=_env())
        installed = {line.split()[0] for line in listed.stdout.splitlines() if line.strip()}
        if slot["lean_toolchain"] not in installed:
            raise LeanUnavailable(f"toolchain {slot['lean_toolchain']} is not installed (elan toolchain install)")
        cmd = [elan, "run", slot["lean_toolchain"], "lean"]
    try:
        out = subprocess.run([*cmd, "--version"], capture_output=True, encoding="utf-8", timeout=60, env=_env()).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise LeanUnavailable(f"cannot run Lean: {exc}") from exc
    if f"version {slot['lean_version']}," not in out or slot["lean_githash"] not in out:
        raise LeanUnavailable(f"Lean does not match slot {slot['slot_id']}: {out.strip()!r}")
    return cmd


class LeanSlot:
    """`with LeanSlot() as slot:`，在临时目录编译模块，退出即清理。"""

    def __init__(self, slot_path: Path = DEFAULT_SLOT, *, timeout: int = 300, workers: int | None = None) -> None:
        self.slot = load_slot(slot_path)
        self.timeout = timeout
        self.workers = workers or max(1, min(4, (os.cpu_count() or 2) - 1))
        self.timing: dict[str, float] = {}
        self.sources: dict[str, dict[str, Any]] = {m["module"]: m for m in self.slot["modules"]}

    @property
    def modules(self) -> list[str]:
        return list(self.sources)

    def __enter__(self) -> "LeanSlot":
        self.cmd = lean_command(self.slot)
        self._tmp = tempfile.TemporaryDirectory(prefix="pm725-relation-evidence-")
        self.dir = Path(self._tmp.name)
        try:
            self._build()
        except BaseException:
            self._tmp.cleanup()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        self._tmp.cleanup()

    def _run(self, args: list[str], timeout: float | None = None) -> str:
        try:
            run = subprocess.run(
                [*self.cmd, *args], cwd=self.dir, env=_env(self.dir), capture_output=True,
                encoding="utf-8", timeout=timeout or self.timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise LeanTimeout(f"Lean timed out after {exc.timeout}s") from exc
        if run.returncode != 0:
            raise LeanFailure((run.stdout + run.stderr).strip()[:4000])
        return run.stdout

    def _build(self) -> None:
        start = time.monotonic()
        for m in self.slot["modules"]:
            raw = (REPO_ROOT / m["path"]).read_bytes()
            if hashlib.sha256(raw).hexdigest() != m["sha256"]:
                raise LeanFailure(f"source digest mismatch for {m['path']}; refusing to mix versions")
            (self.dir / f"{m['module']}.lean").write_bytes(raw)

        # 核验器只编译一次，后续每批直接加载。
        shutil.copyfile(CHECKER, self.dir / f"{CHECKER_MODULE}.lean")
        (self.dir / "Main.lean").write_text(
            f"import {CHECKER_MODULE}\nunsafe def main := RelationEvidence.run\n", encoding="utf-8"
        )

        def build(name: str) -> None:
            self._run(["-R", ".", "-o", f"{name}.olean", f"{name}.lean"])

        # 语料模块互不依赖，可并行；人工用例依赖语料，最后编译。
        corpus = [m["module"] for m in self.slot["modules"] if m["role"] == "corpus"]
        with ThreadPoolExecutor(self.workers) as pool:
            list(pool.map(build, [CHECKER_MODULE, *corpus]))
        for m in self.slot["modules"]:
            if m["role"] != "corpus":
                build(m["module"])
        self.timing["build_seconds"] = round(time.monotonic() - start, 3)

    def _checker(self, payload: dict[str, Any], tag: str) -> dict[str, Any]:
        inp, out = self.dir / f"{tag}.in.json", self.dir / f"{tag}.out.json"
        inp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        self._run(["--run", "Main.lean", str(inp), str(out)])
        return json.loads(out.read_text(encoding="utf-8"))

    def export(self) -> dict[str, dict[str, Any]]:
        start = time.monotonic()
        res = self._checker({"modules": self.modules, "export": True}, "export")
        self.timing["export_seconds"] = round(time.monotonic() - start, 3)
        return {d["name"]: d for d in res["declarations"]}

    def check(self, queries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """分批并行核验。批次超时后逐条重试，仍超时的记为 `insufficient`。"""
        start = time.monotonic()
        shards = [queries[i :: self.workers] for i in range(self.workers) if queries[i :: self.workers]]

        def run(job: tuple[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
            i, shard = job
            try:
                return self._checker({"modules": self.modules, "queries": shard}, f"check-{i}")["results"]
            except LeanTimeout:
                if len(shard) == 1:
                    return [{"id": shard[0]["id"], "verdict": "insufficient", "reason": "process_timeout"}]
                return [r for j, q in enumerate(shard) for r in run((i * 100_000 + j + 1000, [q]))]

        with ThreadPoolExecutor(self.workers) as pool:
            results = {r["id"]: r for rs in pool.map(run, enumerate(shards)) for r in rs}
        if set(results) != {q["id"] for q in queries}:
            raise LeanFailure("checker returned an incomplete result set")
        self.timing["check_seconds"] = round(self.timing.get("check_seconds", 0) + time.monotonic() - start, 3)
        return results

    def certify(self, variants: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """判定每个变异陈述已被证明、已被证伪，还是没有证书。"""
        res = self._checker({"modules": self.modules, "certify": variants}, "certify")
        return {r["id"]: r for r in res["certified"]}

    def replay(self, supported: list[tuple[str, dict[str, Any], dict[str, Any]]]) -> tuple[dict[str, dict[str, Any]], str]:
        """把证明项写成普通 Lean 源码，由一次全新的 `lean` 编译独立复核。

        `supported` 为 `(id, goal, 核验器结果)`。返回逐条结果与完整源码。
        """
        if not supported:
            return {}, ""
        start = time.monotonic()
        header = "".join(f"import {m}\n" for m in self.modules) + "\n"
        blocks = [_replay_block(i, goal, checked) for i, (_, goal, checked) in enumerate(supported)]
        source = header + "\n".join(blocks)
        out: dict[str, dict[str, Any]] = {}

        def compile_one(tag: str, text: str) -> dict[str, list[str]]:
            path = self.dir / f"Replay{tag}.lean"
            path.write_text(text, encoding="utf-8")
            found = _AXIOMS.findall(self._run([path.name]))
            return {n: [a.strip() for a in axs.split(",") if a.strip()] for n, axs in found}

        try:
            axioms = compile_one("All", source)
        except LeanFailure:
            axioms = {}  # 合并文件有一条失败就逐条定位
            for i, block in enumerate(blocks):
                try:
                    axioms.update(compile_one(str(i), header + block))
                except LeanFailure:
                    continue
        for i, (qid, _, _) in enumerate(supported):
            name = f"evidence_{i}"
            out[qid] = {"ok": name in axioms, "theorem": name, "axioms": axioms.get(name)}
        self.timing["replay_seconds"] = round(self.timing.get("replay_seconds", 0) + time.monotonic() - start, 3)
        return out, source


def _replay_block(i: int, goal: dict[str, Any], checked: dict[str, Any]) -> str:
    levels = ".{" + ", ".join(checked["level_params"]) + "}" if checked["level_params"] else ""
    statement = goal["name"] + levels if goal["kind"] == "prop_def" else f"type_of% @{goal['name']}{levels}"
    return f"theorem evidence_{i}{levels} : {statement} :=\n  {checked['proof_term']}\n#print axioms evidence_{i}\n"
