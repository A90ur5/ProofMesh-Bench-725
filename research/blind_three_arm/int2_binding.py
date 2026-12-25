"""INT-2（#60）有序候选冻结的对接：格式、绑定元组和信任锚规则取自 `research/ranked_replay/freeze.py`。

INT-2 由另一位贡献者提交（PR #63），已合入 dev（合并提交 8e16c9b）。本模块从它取三样东西：

1. 冻结格式 `pm725.ranked-replay/frozen/v1`：每组一份快照，由它的 `freeze_ranked` 组装、`validate` 校验；
   键集合、状态词表、题目清单规则、“名次 = `candidates` 数组下标（从 1 起）”都是它的规则，本包不再另存一份；
2. 绑定元组 `(frozen_sha256, item_id, seed, "candidates" | "simple", candidate_id)`，
   其中 `frozen_sha256 = digest_obj(快照)`；
3. 信任锚规则：`frozen_sha256` 由保管端另行留存，核对时只能拿外部给的摘要去比待检文件，
   不能从待检文件里取。快照本身没有自带摘要字段，`resolve` 的 `expected_sha256` 是必填参数。

不从它取的：对 #36 桥接题的判分（仍由 `blindlib.score.score_run` 做）、简单基线（它的基线规则
只对合成 E1 蕴含图有定义）、U/S 实验（同上）。本模块不导入也不重写 `research/ranked_replay/score.py`；
从那个包里导入的只有 `freeze` 这一个模块，用到的只有 `SCHEMA`、`validate`、`freeze_ranked` 三个名字。

INT-2 的候选外形里没有位置的东西，都留在本层自己的文档里，靠摘要绑定，不往快照里加键：

- `verdict`、`reason_code`、`explanation`、原样的 `bridge`：在 `arm_output.json` 的候选里。
  `candidate_id` 就是 `digest_obj({"schema", "ordinal", "candidate"})`，所以由元组可以找回并核对原候选。
- 用量与计费：在 `arm_output.json` 的 `usage` 里，冻结回执逐题记 `usage_sha256`，整份记 `arm_output_sha256`。
- 行状态 `error`：INT-2 的词表里没有，快照里写 `unmeasurable`、候选为空；原状态和该组自报的原因（`status_reason`）
  在 `arm_output.json` 里，冻结回执逐题记 `status` 和 `status_reason_sha256`。
- 合成/模拟标签：快照没有状态字段，标签写进 `run_id` 和题包视图的 `status`。

结构校验只有 INT-2 的这一套。它不再发布钉住的格式名、少了三个名字之一、或者对本层固定的一份小样给出
与钉住的结论不同的结果（`_PROBE_*`）：报 `int2_interface_drift`，整次停下，不把它记到哪一组头上。
小样的行由本层自己的组行函数（`snapshot_rows`）从一份固定的小输出组出来，再与写死的预期逐字比较，
所以本层组行的写法变了，同样在这里停下，不会等到冻结或评分时算到哪一组头上。
小样只覆盖本层会写出的那几种写法，它之外的规则变动这里发现不了；评分时另有一道（`scoring._score_arm`）：
留存回执对上了另行留存的摘要、冻结目录里的输出就是回执钉住的那一份，而 INT-2 拒收由它重建的快照，
那说明变的是 INT-2 或本层，同样报 `int2_interface_drift`。
"""

from __future__ import annotations

from typing import Any

from .common import Int3Error, digest_obj
from .runconfig import model_version_digest

# 钉住的格式名：写成字面值，不从 `research.ranked_replay.freeze` 取，这样它改了名这里才看得出来。
INTERFACE = "pm725.ranked-replay/frozen/v1"
# PR #63 合入 dev 的合并提交。合入时 `research/ranked_replay/` 与 PR 头 353b662 逐字节相同。
INTERFACE_PIN = {
    "issue": 60,
    "pull_request": 63,
    "commit": "8e16c9b26cf35914ff2b3155e83e4154dfff3cca",
    "state_when_pinned": "merged",
}
PACK_VIEW_SCHEMA = "pm-int3/int2-pack-view/v1"
CANDIDATE_ID_SCHEMA = "pm-int3/int2-candidate-id/v1"
TUPLE_FIELDS = ("frozen_sha256", "item_id", "seed", "slot", "candidate_id")
SLOTS = ("candidates", "simple")
# 判分不取自 INT-2：逐名次的判定来自 #56 的 score_run。
JUDGING = "pm_blind_score_run_not_int2"
SEED_RULE = "run_config_seed_one_trial_per_item"
# INT-2 的候选只能写“一条陈述”。写不成陈述的候选仍要占住自己的名次，结论处填下面的保留标记。
NO_STATEMENT_PREFIX = "pm-int3/no-statement/v1:"
NOT_DERIVABLE_MARK = NO_STATEMENT_PREFIX + "not_derivable"
UNREPRESENTABLE_MARK = NO_STATEMENT_PREFIX + "unrepresentable"
# 本层行状态 → INT-2 行状态。answered 另看有没有候选（没有则 empty）。
_STATUS_MAP = {"refused": "refused", "timeout": "timeout", "error": "unmeasurable"}

# 结构校验的标签：只有 INT-2 的 `freeze` 这一套。只许打印，或写进环境记录（`envrecord.py`，不进任何摘要）。
VALIDATOR_LABEL = "research.ranked_replay.freeze"
_FREEZE_NAMES = ("validate", "freeze_ranked")
# `validate` / `freeze_ranked` 对不合规的输入可能抛出的异常：它自己的拒收是 `ValueError`；
# 形状不对到它的代码走不下去时是另外三种（例如快照不是对象）。四种都算它拒收。
_REJECTIONS = (ValueError, KeyError, TypeError, AttributeError)
# 判定候选与留存绑定的关系（保管端报告里每条判定都带其中一个）。
CANDIDATE_ANCHORED = "anchored"
CANDIDATE_ABSENT = "no_candidate_at_this_rank"
CANDIDATE_ITEM_TAMPERED = "item_changed_after_freeze"
CANDIDATE_NOT_FROZEN = "not_the_frozen_candidate"
CANDIDATE_NOT_RELEASED = "item_not_in_release"


# 接口自检用的固定小样（不是数据，也不进任何产物）。一份小的组输出，本层会写出的每一种写法各出现一次：
# 有陈述的候选、两种保留标记（前提为空）、空答、拒答、超时、报错行写成的 `unmeasurable`、每行 `simple = null`。
_PROBE_SEED = 0
_PROBE_CANDIDATES = [
    {"verdict": "derivable", "bridge": {"premises": ["P"], "conclusion": "Q"}, "reason_code": None, "explanation": ""},
    {"verdict": "not_derivable", "bridge": None, "reason_code": "probe", "explanation": ""},
    {"verdict": "derivable", "bridge": {"premises": [], "conclusion": " "}, "reason_code": None, "explanation": ""},
]
_PROBE_OUTPUT = {
    "arm": "A",
    "seed": _PROBE_SEED,
    "items": [
        {"anon_id": "probe-1", "status": "answered", "candidates": _PROBE_CANDIDATES},
        {"anon_id": "probe-2", "status": "answered", "candidates": []},
        {"anon_id": "probe-3", "status": "refused", "candidates": []},
        {"anon_id": "probe-4", "status": "timeout", "candidates": []},
        {"anon_id": "probe-5", "status": "error", "candidates": []},
    ],
}
_PROBE_PACK = {"schema": "pm-int3/int2-interface-probe/v1", "items": [{"item_id": f"probe-{n}", "seed": _PROBE_SEED} for n in range(1, 6)]}
_PROBE_PARAMS = {"k": 2, "run_id": "int3/interface-probe", "model_id": "probe", "version_sha256": "0" * 64}
# 上面那份小输出应当组出的行：逐字写死，不经 `snapshot_rows`。每条候选的 (前提, 结论)，以及每行的状态。
_PROBE_STATEMENTS = ((["P"], "Q"), ([], NOT_DERIVABLE_MARK), ([], UNREPRESENTABLE_MARK))
_PROBE_ROW_STATUSES = ("answered", "empty", "refused", "timeout", "unmeasurable")


def _probe_rows() -> list[dict[str, Any]]:
    """小样的预期行。候选标识按 `candidate_id_for` 现算（它是内容摘要，写死一串十六进制反而看不出对错）。"""
    candidates = [
        {
            "candidate_id": candidate_id_for(n, candidate),
            "premises": premises,
            "conclusion": conclusion,
            "path_node_ids": [],
            "v4_trivial_bridge": False,
            "cross_slot_unaligned": False,
        }
        for n, (candidate, (premises, conclusion)) in enumerate(zip(_PROBE_CANDIDATES, _PROBE_STATEMENTS), start=1)
    ]
    return [
        {"item_id": f"probe-{n}", "seed": _PROBE_SEED, "status": status, "candidates": candidates if n == 1 else [], "simple": None}
        for n, status in enumerate(_PROBE_ROW_STATUSES, start=1)
    ]


def _probe(real: Any) -> str | None:
    """拿固定小样问一次：本层组出的行还是不是钉住的那几行，`freeze_ranked` 给出的还是不是钉住的那个快照外形，
    `validate` 还拒不拒收对不上题包的快照。

    返回 `None` 表示与钉住的一致；否则返回一句说明。
    """
    rows = _probe_rows()
    try:
        built = snapshot_rows(_PROBE_OUTPUT)
    except Exception as exc:  # noqa: BLE001  自检里抛什么都算“结论变了”
        return f"this adapter cannot build the pinned probe rows ({exc.__class__.__name__})"
    if built != rows:
        return "this adapter no longer builds the pinned probe rows"
    expected = {"schema": INTERFACE, "pack_sha256": digest_obj(_PROBE_PACK), **_PROBE_PARAMS, "rows": rows}
    try:
        snapshot = real.freeze_ranked(_PROBE_PACK, built, **_PROBE_PARAMS)
        real.validate(_PROBE_PACK, expected)
    except Exception as exc:  # noqa: BLE001  自检里它抛什么都算“结论变了”，不让别人模块里的异常变成回溯
        return f"it rejects the pinned probe snapshot ({exc.__class__.__name__})"
    if snapshot != expected:
        return "freeze_ranked no longer returns the pinned snapshot shape"
    try:
        real.validate(_PROBE_PACK, {**expected, "pack_sha256": "0" * 64})
    except ValueError:
        return None
    except Exception as exc:  # noqa: BLE001  同上
        return f"validate fails on a snapshot made against another pack with {exc.__class__.__name__} instead of rejecting it"
    return "validate accepts a snapshot that was not made against the pack"


def ranked_replay_freeze() -> Any:
    """`research.ranked_replay.freeze`，并核对它还是钉住的那个接口；不是就报 `int2_interface_drift`。

    三种情况都是接口变了，都不退回别的校验（本包没有第二套）：

    - 模块导入不了（改了名、被删、它自己的导入失败、这个解释器读不了它的语法）；
    - 它不再发布钉住的格式名 `SCHEMA`，或没有 `validate`、`freeze_ranked`；
    - 它对固定小样的结论与钉住的不同，或者本层自己由小样组出的行已经不是钉住的那几行（`_probe`）。

    每次调用都重新核对（小样只有 5 行，代价可以不计）：测试会把这个模块换成替身，不能记住上一次的结论。
    """
    pin = INTERFACE_PIN["commit"][:7]
    try:
        from research.ranked_replay import freeze as real
    except Exception as exc:  # noqa: BLE001  导入别人的模块时什么都可能抛（ImportError、SyntaxError……）：一律报成带代码的拒收，不以回溯结束
        raise Int3Error(
            "int2_interface_drift",
            f"research.ranked_replay.freeze cannot be imported ({exc.__class__.__name__}); this adapter is pinned to {pin}",
        ) from exc
    if getattr(real, "SCHEMA", None) != INTERFACE or not all(callable(getattr(real, name, None)) for name in _FREEZE_NAMES):
        raise Int3Error(
            "int2_interface_drift",
            f"research.ranked_replay.freeze no longer publishes {INTERFACE} with validate and freeze_ranked; this adapter is pinned to {pin}",
        )
    problem = _probe(real)
    if problem is not None:
        raise Int3Error("int2_interface_drift", f"research.ranked_replay.freeze: {problem}; this adapter is pinned to {pin}")
    return real


def drift_at_score(arm: str, rejection: str) -> Int3Error:
    """评分或复算时，INT-2 拒收了由“留存回执钉住的那份输出”重建的快照：变的是 INT-2 或本层，不是这一组。

    调用方（`scoring._score_arm`）先确认两件事：留存回执对上了另行留存的摘要；冻结目录里这一组的输出和题包视图
    就是回执钉住的那一份。同一份输入在冻结时组出了快照（回执里有它的摘要），现在却被拒收，所以不记到这一组头上。
    工具分辨不了的另一种可能也写在细节里：回执不是本工具的 `freeze` 做的。两种情况下都什么也不评。
    """
    return Int3Error(
        "int2_interface_drift",
        f"research.ranked_replay.freeze now rejects the snapshot rebuilt from arm {arm}'s frozen output, although that output is "
        "exactly what the anchored freeze receipt binds: INT-2 or this adapter is not what the freeze ran with "
        "(or the receipt was not made by this tool's freeze); nothing is scored; "
        f"this adapter is pinned to {INTERFACE_PIN['commit'][:7]}. It said: {rejection}",
    )


def validator_label() -> str:
    """用的是哪套结构校验。只有一套，所以是常量；接口变了时不返回标签，报 `int2_interface_drift`。

    只许打印，或写进环境记录（`envrecord.py`，不进任何摘要）；不许写进任何带摘要的文档，也不许拿它做判定。
    """
    ranked_replay_freeze()
    return VALIDATOR_LABEL


# 本进程里 INT-2 的结构校验被调用了多少次（调用即计数，接受还是拒收都算；接口自检的小样不算）。
# 只供环境记录如实写下“这一阶段实际调用了几次”，不参与任何判定，也不进任何带摘要的文档。
CHECKER_KEY = "research_ranked_replay_freeze"
_STRUCTURAL_CHECK_CALLS = {CHECKER_KEY: 0}


def structural_check_calls() -> dict[str, int]:
    """到此刻为止的调用次数（副本）。阶段函数在开头和结尾各取一次，差值就是这一阶段的次数。"""
    return dict(_STRUCTURAL_CHECK_CALLS)


def validate_snapshot(pack_view: Any, snapshot: Any) -> None:
    """结构校验：调用 INT-2 的 `validate`。它拒收的快照报 `int2_snapshot_invalid`，原因照抄它的报错。"""
    real = ranked_replay_freeze()
    _STRUCTURAL_CHECK_CALLS[CHECKER_KEY] += 1
    try:
        real.validate(pack_view, snapshot)
    except _REJECTIONS as exc:
        raise Int3Error("int2_snapshot_invalid", _rejection_text(exc)) from exc


def _rejection_text(exc: Exception) -> str:
    """INT-2 自己的拒收（`ValueError`）照抄原文；另外三种只有异常类名才说得清是什么。"""
    return str(exc) if type(exc) is ValueError else f"{exc.__class__.__name__}: {exc}"


def build_pack_view(arm_pack: dict[str, Any], run_config: dict[str, Any], release: dict[str, Any]) -> dict[str, Any]:
    """满足 #63 题目清单规则的题包视图：`items` 逐题给出 `item_id`（匿名题号）和整数 `seed`。

    #56 的可见包没有种子，本层的三组可见包用 `anon_id` 而不是 `item_id`；两份文档都不改，
    另出这一份视图。题面不在视图里重复，靠 `arm_pack_sha256` 与 `release_sha256` 绑定。
    每题一个试次，种子统一取运行配置的 `seed`。`pack_sha256 = digest_obj(视图)`，视图本身不带自摘要字段。
    视图只由公开材料算出，评测方和保管端各算各的。
    """
    return {
        "schema": PACK_VIEW_SCHEMA,
        "status": release["status"],
        "release_sha256": release["release_sha256"],
        "arm_pack_sha256": arm_pack["arm_pack_sha256"],
        "run_config_sha256": release["run_config_sha256"],
        "seed_rule": SEED_RULE,
        "items": [{"item_id": item["anon_id"], "seed": run_config["seed"]} for item in arm_pack["items"]],
    }


def run_id_for(status: str, study_id: str, arm: str) -> str:
    """每组一个 `run_id`。发布状态（合成发布是 `synthetic_offline_only`）写在里面，快照自己带着标签。"""
    return f"int3/{status}/{study_id}/{arm}"


def candidate_id_for(ordinal: int, candidate: dict[str, Any]) -> str:
    """候选标识 = 该候选（含判定、原因代码、说明）连同它在本题里的序号的规范摘要。

    序号进摘要只为同一题里两条内容相同的候选不重名。名次不从标识里读，只看数组下标。
    """
    return digest_obj({"schema": CANDIDATE_ID_SCHEMA, "ordinal": ordinal, "candidate": candidate})


def _distinct_nonblank(values: list[str]) -> list[str]:
    """按首次出现去掉空白前提与逐字重复的前提。

    #63 不接受空白或重复的前提；#56 判分时本来就忽略这两种（`statement_set` 去重、丢空串），
    所以去掉它们不改变 #56 的判定。原样写法仍在 `arm_output.json` 里。
    """
    seen: set[str] = set()
    out = []
    for value in values:
        if value.strip() and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def statement_of(candidate: dict[str, Any]) -> tuple[list[str], str]:
    """候选在 #63 外形里的 `(premises, conclusion)`。

    - `derivable` 且桥有非空白结论：前提与结论照抄（前提按 `_distinct_nonblank` 处理）；
    - `not_derivable`：#63 没有“不可推出”的位置，结论处填 `NOT_DERIVABLE_MARK`，前提为空；
      原因代码不进快照，靠 `candidate_id` 回到 `arm_output.json` 取；
    - 其余（没有判定、桥为空、结论空白）：填 `UNREPRESENTABLE_MARK`。这几种在 #56 下都不会判为正确。
    保留标记不是陈述；拿 #63 的判分去读它会把它当成一条被断言的陈述，所以不能那样用。
    """
    verdict, bridge = candidate["verdict"], candidate["bridge"]
    if verdict == "not_derivable":
        return [], NOT_DERIVABLE_MARK
    if verdict != "derivable" or not isinstance(bridge, dict) or not bridge["conclusion"].strip():
        return [], UNREPRESENTABLE_MARK
    if bridge["conclusion"].strip().startswith(NO_STATEMENT_PREFIX):
        raise Int3Error("candidate_reserved_marker", f"a bridge conclusion may not start with {NO_STATEMENT_PREFIX!r}")
    return _distinct_nonblank(bridge["premises"]), bridge["conclusion"]


def project_candidate(ordinal: int, candidate: dict[str, Any]) -> dict[str, Any]:
    premises, conclusion = statement_of(candidate)
    return {
        "candidate_id": candidate_id_for(ordinal, candidate),
        "premises": premises,
        "conclusion": conclusion,
        # 盲测桥接题没有可引用的图节点：按 #63 的说法，路径证据缺失用空列表。
        "path_node_ids": [],
        # 这两个否决标记只能是布尔值。本层不做 V4/跨槽审计，false 的意思是“没有否决”，不是“审过了”。
        "v4_trivial_bridge": False,
        "cross_slot_unaligned": False,
    }


def _project(arm: str, anon_id: str, ordinal: int, candidate: dict[str, Any]) -> dict[str, Any]:
    """同 `project_candidate`，拒收时带上是哪一组、哪一题、第几名（一组的一条候选会让三组都冻结不了）。"""
    try:
        return project_candidate(ordinal, candidate)
    except Int3Error as exc:
        raise Int3Error(exc.code, f"{arm}/{anon_id}/rank{ordinal}: {exc.detail}") from exc


def row_status(item: dict[str, Any]) -> str:
    if item["status"] == "answered":
        return "answered" if item["candidates"] else "empty"
    return _STATUS_MAP[item["status"]]


def snapshot_rows(arm_output: dict[str, Any]) -> list[dict[str, Any]]:
    """一组输出在 INT-2 快照里的行：本层自己的组行规则（状态映射、候选投影、`simple = null`）。接口自检也走这里。"""
    arm = arm_output["arm"]
    return [
        {
            "item_id": item["anon_id"],
            "seed": arm_output["seed"],
            "status": row_status(item),
            "candidates": [_project(arm, item["anon_id"], n, c) for n, c in enumerate(item["candidates"], start=1)],
            # #63 的简单基线只对合成 E1 蕴含图有定义；桥接题没有对应规则，逐行为 null。
            "simple": None,
        }
        for item in arm_output["items"]
    ]


def build_snapshot(arm_output: dict[str, Any], *, pack_view: dict[str, Any], run_config: dict[str, Any]) -> dict[str, Any]:
    """一组的冻结快照，严格符合 `pm725.ranked-replay/frozen/v1`。调用前输出文档必须已通过 `validate_arm_output`。"""
    arm = arm_output["arm"]
    # 接口自检放在最前面：它连本层自己的组行函数一起核对，不过就整次停下；过了之后再碰这一组的输出。
    real = ranked_replay_freeze()
    rows = snapshot_rows(arm_output)
    params = {
        "k": arm_output["k"],
        "run_id": run_id_for(arm_output["status"], run_config["study_id"], arm),
        "model_id": arm_output["model_id"],
        "version_sha256": model_version_digest(run_config, arm),
    }
    _STRUCTURAL_CHECK_CALLS[CHECKER_KEY] += 1
    try:
        return real.freeze_ranked(pack_view, rows, **params)
    except _REJECTIONS as exc:
        raise Int3Error("int2_snapshot_invalid", f"{arm}: {_rejection_text(exc)}") from exc


def binding(snapshot: dict[str, Any], *, status: str, seed: int) -> dict[str, Any]:
    """冻结回执里的 `int2_binding`：信任锚 `frozen_sha256`，外加每一条候选的元组索引。

    `rows[i].candidate_ids[r-1]` 与同一份回执 `items[i].candidate_sha256s[r-1]` 一一对应：
    前者是元组里的 `candidate_id`，后者是本层候选的摘要。
    """
    return {
        "interface": INTERFACE,
        "interface_pin": dict(INTERFACE_PIN),
        "status": status,
        "judging": JUDGING,
        "frozen_sha256": digest_obj(snapshot),
        "pack_sha256": snapshot["pack_sha256"],
        "run_id": snapshot["run_id"],
        "model_id": snapshot["model_id"],
        "version_sha256": snapshot["version_sha256"],
        "k": snapshot["k"],
        "seed": seed,
        "tuple_fields": list(TUPLE_FIELDS),
        "rows": [
            {
                "item_id": row["item_id"],
                "seed": row["seed"],
                "status": row["status"],
                "candidate_ids": [c["candidate_id"] for c in row["candidates"]],
                "simple_candidate_id": None if row["simple"] is None else row["simple"]["candidate_id"],
            }
            for row in snapshot["rows"]
        ],
    }


def public_binding(held_binding: dict[str, Any]) -> dict[str, Any]:
    """脱敏报告里的 `int2_binding`：不带逐条索引（索引在冻结回执里，快照在 `frozen/int2/`）。"""
    return {key: value for key, value in held_binding.items() if key != "rows"}


def rank_ref(held_binding: dict[str, Any], item_id: str, rank: int) -> dict[str, Any] | None:
    """按名次指向一条候选的写法：元组的前四项加名次，不带 `candidate_id`。用在保管端报告的逐题行里。

    持有快照的一方按名次（数组下标）取到 `candidate_id`，就得到完整元组；完整元组另在冻结回执和保管端报告的
    逐名次判定里。脱敏报告两种写法都不给：`candidate_id` 是候选内容的摘要，负例上答对的候选是
    “不可推出 + 原因代码”，内容只有几种取值，摘要可以反查；而“首个正确候选是第几名”加上该组自己交的候选，
    直接就是这道题的答案。
    """
    ref = anchored_ref(held_binding, item_id, rank)
    if ref is None:
        return None
    return {"frozen_sha256": ref["frozen_sha256"], "item_id": item_id, "seed": ref["seed"], "slot": ref["slot"], "candidate_rank": rank}


def tuple_ref(frozen_sha256: str, item_id: str, seed: int, slot: str, candidate_id: str) -> dict[str, Any]:
    return {"frozen_sha256": frozen_sha256, "item_id": item_id, "seed": seed, "slot": slot, "candidate_id": candidate_id}


def anchored_ref(held_binding: dict[str, Any], item_id: str, rank: int) -> dict[str, Any] | None:
    """由保管端留存的绑定给出名次 `rank` 的元组；该题该名次没有候选时返回 `None`。"""
    for row in held_binding["rows"]:
        if row["item_id"] == item_id:
            if not 1 <= rank <= len(row["candidate_ids"]):
                return None
            return tuple_ref(held_binding["frozen_sha256"], item_id, row["seed"], "candidates", row["candidate_ids"][rank - 1])
    return None


def judged_ref(
    held_binding: dict[str, Any], frozen_item: dict[str, Any] | None, item_id: str, rank: int, tamper_code: str | None
) -> tuple[dict[str, Any] | None, str]:
    """一条逐名次判定该不该挂元组：`(元组或 None, 状态)`。

    判定是对“冻结目录里现存的输出”做的，元组指的是“留存绑定里冻结时的那条候选”。两者是同一条时才挂：

    - 该题在评分时被判为冻结后改动过（换序、换候选、改状态、改自报的原因、改用量）：一律不挂，`CANDIDATE_ITEM_TAMPERED`。
      用量改动不换候选，但会改变 pm-blind 的判定（缺用量与否），所以同样不挂；改原因不影响判定，但这一行已不是冻结时的那一行，按同一条规矩办；
    - 冻结时该名次没有候选：`CANDIDATE_ABSENT`；
    - 现存输出在该名次上的候选，按 `candidate_id_for` 重算的标识不等于留存绑定里的：`CANDIDATE_NOT_FROZEN`；
    - 其余：挂元组，`CANDIDATE_ANCHORED`。
    """
    if tamper_code:
        return None, CANDIDATE_ITEM_TAMPERED
    ref = anchored_ref(held_binding, item_id, rank)
    if ref is None:
        return None, CANDIDATE_ABSENT
    candidates = frozen_item["candidates"] if isinstance(frozen_item, dict) else []
    if not 1 <= rank <= len(candidates) or candidate_id_for(rank, candidates[rank - 1]) != ref["candidate_id"]:
        return None, CANDIDATE_NOT_FROZEN
    return ref, CANDIDATE_ANCHORED


def resolve(snapshot: Any, *, expected_sha256: str, item_id: str, seed: int, slot: str, candidate_id: str) -> dict[str, Any]:
    """按元组在快照里找到候选。`expected_sha256` 必须来自保管端另行留存的记录。

    返回 `{"rank", "row_status", "candidate"}`；`slot = "simple"` 时 `rank` 为 `None`。
    名次只由数组下标得出。快照摘要对不上外部摘要时不解析，直接拒绝。
    """
    if digest_obj(snapshot) != expected_sha256:
        raise Int3Error("int2_frozen_mismatch", "the snapshot is not the one named by the externally held frozen_sha256")
    if slot not in SLOTS:
        raise Int3Error("int2_tuple_unresolved", f"slot must be one of {list(SLOTS)}")
    if type(seed) is not int:
        raise Int3Error("int2_tuple_unresolved", "seed must be an integer")
    for row in snapshot["rows"]:
        if row["item_id"] != item_id or row["seed"] != seed:
            continue
        if slot == "simple":
            simple = row["simple"]
            if simple is None or simple["candidate_id"] != candidate_id:
                break
            return {"rank": None, "row_status": row["status"], "candidate": simple}
        for index, candidate in enumerate(row["candidates"]):
            if candidate["candidate_id"] == candidate_id:
                return {"rank": index + 1, "row_status": row["status"], "candidate": candidate}
        break
    raise Int3Error("int2_tuple_unresolved", "no such trial, slot or candidate in the frozen snapshot")


def arm_candidate(arm_output: dict[str, Any], item_id: str, rank: int, candidate_id: str) -> dict[str, Any]:
    """由元组回到本层的原候选（判定、原因代码、说明都在这里），并核对 `candidate_id` 确实是它的摘要。"""
    for item in arm_output["items"]:
        if item["anon_id"] == item_id:
            if 1 <= rank <= len(item["candidates"]):
                candidate = item["candidates"][rank - 1]
                if candidate_id_for(rank, candidate) == candidate_id:
                    return candidate
            break
    raise Int3Error("int2_tuple_unresolved", "the arm output has no candidate with this digest at this rank")
