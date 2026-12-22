"""#26 v2.1 M2 独立模块：F1 结构指纹去重、死因簇 `Delta-Claim` 熔断与 `L0`–`L4` 调度。"""

from __future__ import annotations

import contextlib
import errno
import json
import math
import os
import re
import stat
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .ir import (
    DEFAULT_RANDOM_AUDIT_RATE,
    canonical_json_bytes,
    evaluate_autonomy_gate,
    load_json_bounded,
    sha256_hex,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EMBEDDED_LEDGER_REL = "rust/crates/pm-barrier-ledger/snapshot/goldbach_frontier_failures.json"

# 跨进程持久化状态文件格式。
ROUTER_STATE_SCHEMA_VERSION = 1
ROUTER_STATE_KIND = "pm725.circuit_breaker_router.state"
MAX_ROUTER_STATE_BYTES = 16 * 1024 * 1024
# 跨进程互斥：同目录持久锁文件 `<state>.lock` 上的内核咨询锁（POSIX flock / Windows msvcrt.locking），
# 锁随进程/文件描述符由内核释放，没有基于时间的过期抢锁；等待超过超时即报错。请勿删除 `<state>.lock`。
DEFAULT_STATE_LOCK_TIMEOUT_S = 30.0
_REPLACE_RETRIES = 8

# 只有被接纳进流水线（放行或进入人工复核）的提案才登记结构指纹；
# 预算暂停 / V4 / V5 拦截的提案不登记，避免其后的合法重试被误折叠。
FINGERPRINT_REGISTERING_ACTIONS = frozenset(
    {
        "auto_approved",
        "auto_approved_within_budget",
        "escalated_appeal_to_l3",
        "pending_human_decision_brief",
        "pending_human_review_and_formal_verification",
    }
)

_TRIVIAL_DELTA_PHRASES = {"none", "n/a", "tbd", "todo", "retry", "same", "无", "重试", "优化"}


def load_barrier_clusters(ledger_path: Path | None = None) -> list[dict[str, Any]]:
    """只读加载内置死因账本快照，提取 `BARRIER` / `FALSE` 阻断条目。"""
    path = ledger_path or (REPO_ROOT / EMBEDDED_LEDGER_REL)
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        entries = data.get("entries") or data.get("failures") or []
    else:
        raise ValueError(f"unexpected barrier ledger format: {path}")
    return [
        e
        for e in entries
        if isinstance(e, dict) and str(e.get("status", "")).upper() in ("BARRIER", "FALSE")
    ]


def _match_ledger_barriers(proposal: dict[str, Any], barriers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按精确 ID 或全词关键词命中已知死因簇。"""
    hay_raw = " ".join(
        [
            str(proposal.get("title", "")),
            str(proposal.get("natural_summary", "")),
            " ".join(str(x) for x in proposal.get("candidate_refs", [])),
        ]
    ).lower()
    hay_tokens = set(re.findall(r"[a-z0-9_-]+", hay_raw))

    hits: list[dict[str, Any]] = []
    for entry in barriers:
        eid = str(entry.get("id", "")).strip()
        if eid and eid.lower() in hay_raw:
            hits.append(entry)
            continue
        kws = entry.get("keywords") or []
        if not isinstance(kws, list) or len(kws) < 2:
            continue
        matched_kws = [str(k).lower() for k in kws if str(k).strip() and str(k).lower() in hay_tokens]
        # 至少命中 2 个关键词（避免单词误伤）。
        if len(matched_kws) >= 2:
            hits.append(entry)
    return hits


def _is_substantive_delta_claim(delta_claim: str | None) -> bool:
    if not isinstance(delta_claim, str):
        return False
    cleaned = delta_claim.strip()
    if len(cleaned) < 8:
        return False
    return cleaned.lower() not in _TRIVIAL_DELTA_PHRASES


class RouterStateError(ValueError):
    """路由器状态文件损坏、摘要不符、版本未知或结构非法（fail-closed）。"""


def _state_digest(state_without_digest: dict[str, Any]) -> str:
    """规范化 JSON 的 SHA-256。仅用于发现损坏/误改：持有写权限者可重算摘要，故不防蓄意篡改。"""
    return sha256_hex(canonical_json_bytes(state_without_digest))


def _is_link_like(p: Path) -> bool:
    is_junction = getattr(p, "is_junction", None)
    return p.is_symlink() or bool(is_junction and is_junction())


def check_state_path_chain(path: str | os.PathLike[str]) -> Path:
    """返回绝对路径；目标及其全部上级目录中出现符号链接 / junction 即拒绝（请改用解析后的真实路径）。"""
    target = Path(os.path.abspath(os.fspath(path)))
    for comp in (target, *target.parents):
        if _is_link_like(comp):
            raise RouterStateError(f"symlink/junction in state path forbidden: {comp}")
    return target


# Windows：只有共享/锁冲突类错误才视为“锁被占用”而重试；ACL 拒绝等其他错误立即失败。
_WIN_SHARING_WINERRORS = frozenset({32, 33})  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION


def _open_lock_file(lock: Path) -> int:
    """打开（必要时创建）持久锁文件；锁文件为符号链接/junction/目录/非常规文件时 fail-closed。"""
    check_state_path_chain(lock)
    try:
        st = os.lstat(lock)
    except FileNotFoundError:
        st = None
    except OSError as exc:
        raise RouterStateError(f"cannot stat state lock {lock}: {exc}") from exc
    if st is not None and (stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or _is_link_like(lock)):
        raise RouterStateError(f"state lock is not a regular file: {lock}")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock, flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise RouterStateError(f"state lock is not a regular file: {lock}")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _try_lock_fd(fd: int) -> bool:
    """非阻塞尝试获取内核咨询锁；被占用返回 False，其他错误抛出。"""
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EDEADLK) or getattr(exc, "winerror", None) in _WIN_SHARING_WINERRORS:
                return False
            raise
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except OSError as exc:
        if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
            return False
        raise
    return True


def _unlock_fd(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


def lock_fd_matches_path(fd: int, lock: Path) -> bool:
    """加锁后确认已锁的描述符仍是路径上的那个文件（同 st_dev/st_ino）。

    若持锁期间锁文件被删除/替换（POSIX 上可行），后来者会在新 inode 上加锁导致互斥失效；
    发现不一致时应放弃该描述符重新加锁。
    """
    try:
        st_path = os.lstat(lock)
    except FileNotFoundError:
        return False
    st_fd = os.fstat(fd)
    return stat.S_ISREG(st_path.st_mode) and (st_path.st_dev, st_path.st_ino) == (st_fd.st_dev, st_fd.st_ino)


@contextlib.contextmanager
def router_state_lock(
    path: str | os.PathLike[str],
    *,
    timeout_s: float = DEFAULT_STATE_LOCK_TIMEOUT_S,
) -> Iterator[Path]:
    """跨进程互斥：在持久锁文件 `<state>.lock` 上持有内核咨询锁，覆盖“读取—决策—写回”整个临界区。

    POSIX 用 `fcntl.flock(LOCK_EX)`，Windows 用 `msvcrt.locking`（`LK_NBLCK` 轮询）。锁由内核随文件描述符
    /进程释放，因此**没有**基于时间的“过期抢锁”逻辑，也从不重命名或删除锁文件：持锁进程被挂起时，
    其他进程只能等待直至超时（抛 `RouterStateError`，CLI 退出码 3）。加锁成功后比对锁文件路径与描述符的
    `(st_dev, st_ino)`：若锁文件已被删除/替换则释放并在同一超时内重新加锁（不要手动删除 `<state>.lock`）。
    """
    target = check_state_path_chain(path)
    if not target.parent.is_dir():
        raise RouterStateError(f"state directory does not exist: {target.parent}")
    lock = target.with_name(f"{target.name}.lock")
    deadline = time.monotonic() + timeout_s
    delay = 0.005
    while True:
        fd = _acquire_lock_fd(lock, deadline, timeout_s)
        try:
            same = lock_fd_matches_path(fd, lock)
        except OSError:
            same = False
        if same:
            break
        # 锁文件在我们打开后被删除/替换：放弃旧 inode 上的锁，重新打开路径上的文件再加锁。
        with contextlib.suppress(OSError):
            _unlock_fd(fd)
        os.close(fd)
        if time.monotonic() >= deadline:
            raise RouterStateError(f"timed out after {timeout_s}s: state lock {lock} keeps being replaced")
        time.sleep(delay)
        delay = min(delay * 2, 0.1)
    try:
        yield target
    finally:
        with contextlib.suppress(OSError):
            _unlock_fd(fd)
        os.close(fd)


def _acquire_lock_fd(lock: Path, deadline: float, timeout_s: float) -> int:
    """打开锁文件并在截止时间前取得内核锁；返回已加锁的描述符。"""
    delay = 0.005
    fd: int | None = None
    while fd is None:
        try:
            fd = _open_lock_file(lock)
        except RouterStateError:
            raise
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) in _WIN_SHARING_WINERRORS and time.monotonic() < deadline:
                time.sleep(delay)
                delay = min(delay * 2, 0.1)
                continue
            raise RouterStateError(f"cannot open state lock {lock}: {exc}") from exc
    try:
        while True:
            try:
                acquired = _try_lock_fd(fd)
            except OSError as exc:
                raise RouterStateError(f"cannot lock state lock {lock}: {exc}") from exc
            if acquired:
                break
            if time.monotonic() >= deadline:
                raise RouterStateError(f"timed out after {timeout_s}s waiting for state lock {lock}")
            time.sleep(delay)
            delay = min(delay * 2, 0.1)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _require_nonneg_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RouterStateError(f"state field {name} must be a non-negative integer")
    return value


def _validate_state_payload(state: dict[str, Any]) -> None:
    """对已通过摘要校验的状态做结构校验；任何异常形态一律拒绝。"""
    expected_keys = {
        "schema_version",
        "state_kind",
        "config",
        "seen_fingerprints",
        "l2_tokens_used",
        "l2_steps_used",
        "records",
        "appeals",
    }
    if set(state.keys()) != expected_keys:
        raise RouterStateError(f"state keys mismatch: {sorted(state.keys())}")
    if state["state_kind"] != ROUTER_STATE_KIND:
        raise RouterStateError("unexpected state_kind")
    cfg = state["config"]
    if not isinstance(cfg, dict) or set(cfg.keys()) != {"l2_token_budget", "l2_step_budget", "audit_rate"}:
        raise RouterStateError("state config malformed")
    _require_nonneg_int(cfg["l2_token_budget"], "config.l2_token_budget")
    _require_nonneg_int(cfg["l2_step_budget"], "config.l2_step_budget")
    rate = cfg["audit_rate"]
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate) or not 0 <= rate <= 1:
        raise RouterStateError("config.audit_rate must be a finite number in [0, 1]")
    _require_nonneg_int(state["l2_tokens_used"], "l2_tokens_used")
    _require_nonneg_int(state["l2_steps_used"], "l2_steps_used")
    seen = state["seen_fingerprints"]
    if not isinstance(seen, dict):
        raise RouterStateError("seen_fingerprints must be an object")
    for fp, entry in seen.items():
        if (
            not isinstance(entry, dict)
            or set(entry.keys()) != {"canonical_proposal_id", "folded_count", "folded_ids"}
            or not isinstance(entry["canonical_proposal_id"], str)
            or not isinstance(entry["folded_ids"], list)
            or not all(isinstance(x, str) for x in entry["folded_ids"])
        ):
            raise RouterStateError(f"seen_fingerprints[{fp!r}] malformed")
        if _require_nonneg_int(entry["folded_count"], "folded_count") != len(entry["folded_ids"]):
            raise RouterStateError(f"seen_fingerprints[{fp!r}] folded_count != len(folded_ids)")
    records = state["records"]
    if not isinstance(records, dict) or not all(
        isinstance(v, dict) and v.get("proposal_id") == k and isinstance(v.get("action"), str)
        for k, v in records.items()
    ):
        raise RouterStateError("records malformed")
    appeals = state["appeals"]
    if not isinstance(appeals, list) or not all(
        isinstance(a, dict) and isinstance(a.get("proposal_id"), str) for a in appeals
    ):
        raise RouterStateError("appeals malformed")
    # 引用一致性：指纹表、折叠列表、申诉都必须指向已有记录，且指纹一致。
    for fp, entry in seen.items():
        ids = [entry["canonical_proposal_id"], *entry["folded_ids"]]
        if len(set(ids)) != len(ids):
            raise RouterStateError(f"seen_fingerprints[{fp!r}] has duplicate proposal ids")
        for pid in ids:
            rec = records.get(pid)
            if rec is None or rec.get("structure_fingerprint") != fp:
                raise RouterStateError(f"seen_fingerprints[{fp!r}] references unknown/mismatched record {pid!r}")
    for a in appeals:
        if a["proposal_id"] not in records:
            raise RouterStateError(f"appeal references unknown record {a['proposal_id']!r}")
    if state["l2_tokens_used"] > cfg["l2_token_budget"] or state["l2_steps_used"] > cfg["l2_step_budget"]:
        raise RouterStateError("recorded L2 usage exceeds configured budget")


def _require_nonnegative_int(name: str, value: Any) -> None:
    """预算与估算只接受非负整数；布尔、浮点（含 NaN/Infinity）、负数一律 `ValueError`。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer, got {value!r}")


class CircuitBreakerRouter:
    """结合 F1 结构指纹去重、死因簇 `Delta-Claim` 熔断与 `L0`–`L4` 预算/抽查/申诉路由。"""

    def __init__(
        self,
        *,
        barriers: list[dict[str, Any]] | None = None,
        l2_token_budget: int = 200_000,
        l2_step_budget: int = 50,
        audit_rate: float = DEFAULT_RANDOM_AUDIT_RATE,
    ) -> None:
        self.barriers = barriers if barriers is not None else []
        _require_nonnegative_int("l2_token_budget", l2_token_budget)
        _require_nonnegative_int("l2_step_budget", l2_step_budget)
        if isinstance(audit_rate, bool) or not isinstance(audit_rate, (int, float)) or not (
            math.isfinite(audit_rate) and 0.0 <= audit_rate <= 1.0
        ):
            raise ValueError("audit_rate must be a finite number in [0, 1]")
        self.l2_token_budget = l2_token_budget
        self.l2_step_budget = l2_step_budget
        self.audit_rate = audit_rate
        self.seen_fingerprints: dict[str, dict[str, Any]] = {}
        self.l2_tokens_used = 0
        self.l2_steps_used = 0
        self.records: dict[str, dict[str, Any]] = {}
        self.appeals: list[dict[str, Any]] = []
        # CAS 基线：路径 -> 本路由器最后一次读到/写入的 state_sha256（None 表示期望文件仍不存在）。
        self._cas_base: dict[str, str | None] = {}

    def submit_proposal(
        self,
        proposal: dict[str, Any],
        *,
        estimated_tokens: int = 0,
        estimated_steps: int = 1,
        v4_trivial_bridge: bool = False,
        cross_slot_unaligned: bool = False,
        appeal_reason: str | None = None,
    ) -> dict[str, Any]:
        """提交提案并依次执行：F1 指纹去重 → 死因簇 `Delta-Claim` 熔断 → `L0`–`L4` 放行。

        同一 `proposal_id` 重复提交：指纹一致则幂等返回原记录（不改状态；带申诉理由时转为申诉），
        指纹不一致则抛 `ValueError`（拒绝覆盖既有记录）。
        """
        # 入口校验：在任何查重、登记或改状态之前拒绝非法估算（负数、非整数、NaN、布尔）。
        _require_nonnegative_int("estimated_tokens", estimated_tokens)
        _require_nonnegative_int("estimated_steps", estimated_steps)
        pid = str(proposal["proposal_id"])
        fp = str(proposal["structure_fingerprint"])
        level = str(proposal.get("autonomy_level", "L2"))
        if level == "L2" and estimated_steps < 1:
            # L2 零步数语义：L2 提案至少声明 1 步，0 步不能用来绕开步骤上限；
            # 因此 l2_step_budget = 0 表示不自动放行任何 L2 提案。
            raise ValueError("L2 proposals must declare estimated_steps >= 1")
        delta_claim = proposal.get("delta_claim")
        appeal_active = isinstance(appeal_reason, str) and bool(appeal_reason.strip())
        if appeal_reason is not None and appeal_active and len(appeal_reason.strip()) < 6:
            raise ValueError("appeal reason must be at least 6 characters")

        # 0. 重复 proposal_id：幂等，不覆盖、不重复折叠。
        prev = self.records.get(pid)
        if prev is not None:
            if prev.get("structure_fingerprint") != fp:
                raise ValueError(f"proposal_id {pid!r} already recorded with a different structure fingerprint")
            replay = json.loads(json.dumps(prev))
            if appeal_active:
                assert appeal_reason is not None
                appeal = self.submit_appeal(pid, appeal_reason)
                return {**json.loads(json.dumps(self.records[pid])), "duplicate_submission": True, "appeal": appeal}
            return {**replay, "duplicate_submission": True}

        # 1. F1 结构指纹去重（除非显式申诉，否则静默折叠）。
        if fp in self.seen_fingerprints and not appeal_active:
            seen = self.seen_fingerprints[fp]
            seen["folded_count"] += 1
            seen["folded_ids"].append(pid)
            res = {
                "proposal_id": pid,
                "structure_fingerprint": fp,
                "action": "folded_duplicate_fingerprint",
                "canonical_proposal_id": seen["canonical_proposal_id"],
                "folded_count": seen["folded_count"],
                "ledger_hits": [],
                "requires_human": False,
                "random_audit_selected": False,
            }
            self.records[pid] = res
            return res

        # 2. 死因簇熔断：命中 BARRIER/FALSE 且无实质 Delta-Claim 时静默折叠。
        ledger_hits = _match_ledger_barriers(proposal, self.barriers)
        if ledger_hits and not _is_substantive_delta_claim(delta_claim) and not appeal_active:
            bucket = int(sha256_hex(pid.encode("utf-8"))[:8], 16) / 0x100000000
            random_audit = bucket < self.audit_rate
            res = {
                "proposal_id": pid,
                "structure_fingerprint": fp,
                "action": "tripped_barrier_cluster_no_delta",
                "ledger_hits": [str(h.get("id")) for h in ledger_hits],
                "requires_human": random_audit,
                "random_audit_selected": random_audit,
            }
            self.records[pid] = res
            return res

        # 3. `L2` 预算硬上限检查（只有真正放行的 L2 提案才计入消耗）。
        tokens = estimated_tokens
        steps = estimated_steps
        budget_ok = True
        if level == "L2":
            budget_ok = (
                self.l2_tokens_used + tokens <= self.l2_token_budget
                and self.l2_steps_used + steps <= self.l2_step_budget
            )

        gate = evaluate_autonomy_gate(
            route_id=pid,
            autonomy_level=level,
            v4_trivial_bridge=v4_trivial_bridge,
            cross_slot_unaligned=cross_slot_unaligned,
            budget_ok=budget_ok,
            audit_rate=self.audit_rate,
            appeal_reason=appeal_reason,
        )
        if gate["decision"] == "auto_approved_within_budget":
            self.l2_tokens_used += tokens
            self.l2_steps_used += steps
        if gate["decision"] in FINGERPRINT_REGISTERING_ACTIONS:
            self.seen_fingerprints.setdefault(
                fp,
                {"canonical_proposal_id": pid, "folded_count": 0, "folded_ids": []},
            )
        res = {
            "proposal_id": pid,
            "structure_fingerprint": fp,
            "action": gate["decision"],
            "ledger_hits": [str(h.get("id")) for h in ledger_hits],
            "delta_claim_accepted": bool(ledger_hits and _is_substantive_delta_claim(delta_claim)),
            "requires_human": gate["requires_human"],
            "random_audit_selected": gate["random_audit_selected"],
            "autonomy_gate": gate,
            "l2_tokens_used": self.l2_tokens_used,
            "l2_steps_used": self.l2_steps_used,
        }
        self.records[pid] = res
        if appeal_active:
            # 随提交一并申诉：与 submit_appeal 一样写入申诉台账。
            assert appeal_reason is not None
            self.appeals.append(
                {
                    "proposal_id": pid,
                    "previous_action": "submitted_with_appeal",
                    "new_action": gate["decision"],
                    "requires_human": gate["requires_human"],
                    "reason": appeal_reason.strip(),
                }
            )
        return res

    def submit_appeal(self, proposal_id: str, reason: str) -> dict[str, Any]:
        """申诉通道：强制将自动折叠/淘汰路线升格至 `L3` 一页纸决策卡复核。"""
        cleaned = reason.strip()
        if len(cleaned) < 6:
            raise ValueError("appeal reason must be at least 6 characters")
        prev = self.records.get(proposal_id)
        if prev is None:
            raise KeyError(f"unknown proposal_id: {proposal_id}")
        appeal = {
            "proposal_id": proposal_id,
            "previous_action": prev["action"],
            "new_action": "escalated_appeal_to_l3",
            "requires_human": True,
            "reason": cleaned,
        }
        prev["action"] = "escalated_appeal_to_l3"
        prev["requires_human"] = True
        self.appeals.append(appeal)
        return appeal

    # ---- 跨进程持久化：CLI 用 router_state_lock 串行化“读取—决策—写回” ----

    def to_state(self) -> dict[str, Any]:
        """导出完整可持久化状态（含 `state_sha256`，不含死因账本本身）。"""
        body = {
            "schema_version": ROUTER_STATE_SCHEMA_VERSION,
            "state_kind": ROUTER_STATE_KIND,
            "config": {
                "l2_token_budget": self.l2_token_budget,
                "l2_step_budget": self.l2_step_budget,
                "audit_rate": self.audit_rate,
            },
            "seen_fingerprints": self.seen_fingerprints,
            "l2_tokens_used": self.l2_tokens_used,
            "l2_steps_used": self.l2_steps_used,
            "records": self.records,
            "appeals": self.appeals,
        }
        # 通过规范化往返做深拷贝，同时提前暴露 NaN/Infinity 等不可序列化值。
        try:
            body = json.loads(canonical_json_bytes(body).decode("utf-8"))
        except (TypeError, ValueError, RecursionError) as exc:
            raise RouterStateError(f"router state is not serializable: {exc}") from exc
        return {**body, "state_sha256": _state_digest(body)}

    @staticmethod
    def _cas_key(target: Path) -> str:
        return os.path.normcase(str(target))

    def _check_cas(self, target: Path) -> None:
        """比较并交换：盘上 state_sha256 必须等于本路由器加载（或上次写入）时的摘要；新建时文件必须仍不存在。"""
        expected = self._cas_base.get(self._cas_key(target))
        if not target.exists():
            if expected is not None:
                raise RouterStateError(f"CAS conflict: state file {target} disappeared since it was loaded")
            return
        if expected is None:
            raise RouterStateError(
                f"CAS conflict: state file {target} was created by another writer (refusing to overwrite)"
            )
        try:
            raw = load_json_bounded(target, max_bytes=MAX_ROUTER_STATE_BYTES)
        except Exception as exc:  # noqa: BLE001 - 任何读取失败都 fail-closed
            raise RouterStateError(f"CAS conflict: cannot re-read state file {target}: {exc}") from exc
        current = raw.get("state_sha256") if isinstance(raw, dict) else None
        if current != expected:
            raise RouterStateError(
                f"CAS conflict: on-disk state_sha256 {current!r} != loaded {expected!r} (concurrent writer?)"
            )

    def save_state(self, path: str | os.PathLike[str]) -> str:
        """原子写入状态文件：拒绝路径链上的符号链接/junction，同目录临时文件 + fsync + `os.replace`。

        替换前做 CAS：盘上 `state_sha256` 必须仍等于本路由器加载该文件时（或上次写入后）的摘要，
        从未加载过的新状态则要求文件仍不存在；否则抛 `RouterStateError`（不覆盖他人写入）。
        返回 `state_sha256`。任何 I/O 失败统一抛 `RouterStateError`，原文件保持不变。
        """
        target = check_state_path_chain(path)
        if target.exists() and not target.is_file():
            raise RouterStateError(f"state path is not a regular file: {target}")
        parent = target.parent
        if not parent.is_dir():
            raise RouterStateError(f"state directory does not exist: {parent}")
        state = self.to_state()
        data = json.dumps(state, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8") + b"\n"
        if len(data) > MAX_ROUTER_STATE_BYTES:
            raise RouterStateError(f"state size {len(data)} exceeds {MAX_ROUTER_STATE_BYTES} bytes")
        try:
            fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(parent))
        except OSError as exc:
            raise RouterStateError(f"cannot create temporary state file in {parent}: {exc}") from exc
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            self._check_cas(target)
            for attempt in range(_REPLACE_RETRIES):
                try:
                    os.replace(tmp_name, target)
                    break
                except PermissionError as exc:
                    # Windows：目标被其他进程短暂打开（共享冲突）时有界退避重试；ACL 拒绝等其他错误立即失败。
                    sharing = os.name == "nt" and getattr(exc, "winerror", None) in _WIN_SHARING_WINERRORS
                    if not sharing or attempt == _REPLACE_RETRIES - 1:
                        raise
                    time.sleep(0.02 * (attempt + 1))
            if os.name != "nt":
                dir_fd = os.open(parent, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
        except RouterStateError:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise
        except OSError as exc:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise RouterStateError(f"cannot write router state {target}: {exc}") from exc
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise
        self._cas_base[self._cas_key(target)] = str(state["state_sha256"])
        return str(state["state_sha256"])

    def load_state(self, path: str | os.PathLike[str]) -> None:
        """从状态文件恢复；损坏、摘要不符、未知版本、NaN/Infinity、重复键、过深嵌套、引用不一致一律 fail-closed。"""
        target = check_state_path_chain(path)
        try:
            raw = load_json_bounded(target, max_bytes=MAX_ROUTER_STATE_BYTES)
            if not isinstance(raw, dict):
                raise RouterStateError("router state must be a JSON object")
            version = raw.get("schema_version")
            if isinstance(version, bool) or version != ROUTER_STATE_SCHEMA_VERSION:
                raise RouterStateError(f"unknown router state schema_version: {version!r}")
            digest = raw.get("state_sha256")
            body = {k: v for k, v in raw.items() if k != "state_sha256"}
            if not isinstance(digest, str) or _state_digest(body) != digest:
                raise RouterStateError("router state_sha256 mismatch (corrupted or edited outside the router)")
            _validate_state_payload(body)
        except RouterStateError:
            raise
        except (OSError, UnicodeDecodeError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            raise RouterStateError(f"cannot load router state {target}: {type(exc).__name__}: {exc}") from exc
        cfg = body["config"]
        self.l2_token_budget = cfg["l2_token_budget"]
        self.l2_step_budget = cfg["l2_step_budget"]
        self.audit_rate = cfg["audit_rate"]
        self.seen_fingerprints = body["seen_fingerprints"]
        self.l2_tokens_used = body["l2_tokens_used"]
        self.l2_steps_used = body["l2_steps_used"]
        self.records = body["records"]
        self.appeals = body["appeals"]
        self._cas_base[self._cas_key(target)] = digest

    @classmethod
    def from_state_file(
        cls,
        path: str | os.PathLike[str],
        *,
        barriers: list[dict[str, Any]] | None = None,
    ) -> CircuitBreakerRouter:
        router = cls(barriers=barriers)
        router.load_state(path)
        return router

    def summary(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for rec in self.records.values():
            act = str(rec["action"])
            counts[act] = counts.get(act, 0) + 1
        return {
            "total_submitted": len(self.records),
            "unique_fingerprints": len(self.seen_fingerprints),
            "action_counts": counts,
            "l2_tokens_used": self.l2_tokens_used,
            "l2_token_budget": self.l2_token_budget,
            "l2_steps_used": self.l2_steps_used,
            "l2_step_budget": self.l2_step_budget,
            "appeals_count": len(self.appeals),
        }
