"""INT-2 custodian replay on finite, single-slot synthetic Horn graphs. No search calls."""
from collections import Counter

from benchmarks.blind.blindlib.canonical import digest_obj
from benchmarks.blind.blindlib.score import content_verdict
from research.amplifier.discovery import derive_closure
from research.amplifier.reconstruction import check_full_reconstruction
from research.amplifier.replay_bench import audit_reasoning_trajectory
from research.relation_evidence.e1_top1_probe import MAX_BRIDGES
from .freeze import trial_id, validate
from .public_e1 import PUBLIC_SCHEMA, graph, simple_candidate

PENDING = ('missing_evidence', 'verification_pending', 'reverse_unknown')


def _facts(given, nodes):
    return {step['fact'] for step in derive_closure(given, nodes).values()}


def _judge(c, item, answer, nodes, visible):
    out = dict(candidate_id=c['candidate_id'], hit=False, reconstruction=None, experiment=None)
    if answer.get('family') == 'negative':
        # An offered bridge asserts derivability. Reuse #36's content rule for this control only.
        verdict = content_verdict(answer, {'verdict': 'derivable'})
        return out | {'reason': verdict['verdict']}
    hidden = answer.get('hidden')
    if answer.get('family') != 'hidden_step' or not hidden:
        return out | {'reason': 'missing_evidence'}
    given, goal = item['available_facts'], item['goal']
    if (len({n.slot_id for n in nodes}) != 1 or any(n.relation != 'implication' or n.assumptions for n in nodes)
            or goal in visible):
        return out | {'reason': 'verification_pending'}

    path = c['path_node_ids']
    audit = audit_reasoning_trajectory(c, allowed_node_ids={n.node_id for n in nodes})
    trajectory = bool(path) and audit['valid']
    result = check_full_reconstruction(hidden, c, visible, trajectory_ok=trajectory,
                                       v4_trivial_bridge=c['v4_trivial_bridge'],
                                       cross_slot_unaligned=c['cross_slot_unaligned'])
    out['reconstruction'] = result['status']
    # S is a conditional bridge. Do not inject its conclusion without all its premises.
    conclusion = c['conclusion']
    ready = bool(c['premises']) and set(c['premises']) <= visible
    sufficient = ready and goal in _facts(given + [conclusion], nodes)
    source = bool(hidden['premises']) and set(hidden['premises']) <= visible
    supported = source and conclusion in _facts(given + [hidden['conclusion']], nodes)
    reverse = conclusion in _facts(given + [goal], nodes)
    if not reverse and answer.get('reverse_complete') is not True:
        reverse = None
    out['experiment'] = dict(sufficient=sufficient, supported=supported, reverse=reverse)
    if reverse:
        return out | {'reason': 'reformulation'}
    if not trajectory:
        return out | {'reason': 'missing_evidence'}
    if not result['ok']:
        return out | {'reason': result['status']}
    if reverse is None:
        return out | {'reason': 'reverse_unknown'}
    # Reconstruct both the source and target using only cited visible nodes. Flags can
    # veto a proposal but a candidate cannot grant itself a successful verification.
    cited = [n for n in nodes if n.node_id in path]
    if not set(c['premises']) <= _facts(given, cited) or goal not in _facts(given + [conclusion], cited):
        return out | {'reason': 'missing_evidence'}
    if not (sufficient and supported):
        return out | {'reason': 'unclosed'}
    return out | {'hit': True, 'reason': 'synthetic_match'}


def _trial(item, answer, row, k):
    nodes = graph(item)
    visible = _facts(item['available_facts'], nodes)
    if row['simple'] != simple_candidate(item, nodes):
        raise ValueError('baseline differs from public-only rule')
    simple = _judge(row['simple'], item, answer, nodes, visible) if row['simple'] else None
    checks = [dict(rank=i, **_judge(c, item, answer, nodes, visible))
              for i, c in enumerate(row['candidates'], 1)]
    rank = next((c['rank'] for c in checks if c['hit']), None)
    # Keep the #49 content diagnostic separate from experimental evidence gates.
    diagnostic = next((c['rank'] for c in checks if c['reconstruction'] == 'full_reconstruction'), None)
    status = row['status']
    if checks:
        reasons = {c['reason'] for c in checks[:k]}
        status = next((reason for reason in PENDING if reason in reasons), 'zero_hit')
        if rank is not None and rank <= k:
            status = 'hit'
        elif 'false_accept' in reasons:
            status = 'false_accept'
    return dict(item_id=item['item_id'], seed=item['seed'], status=status, candidates=checks,
                diagnostic_reconstruction_rank=diagnostic,
                first_hit_rank=rank, top_1=rank == 1, top_k=rank is not None and rank <= k, simple=simple)


def _summary(rows):
    counts = Counter(r['status'] for r in rows)
    return dict(denominator=len(rows), top_1_hits=sum(r['top_1'] for r in rows),
                top_k_hits=sum(r['top_k'] for r in rows),
                simple_hits=sum(1 for r in rows if r['simple'] and r['simple']['hit']),
                diagnostic_answer_selected_hits=sum(r['diagnostic_reconstruction_rank'] is not None for r in rows),
                false_accepts=counts['false_accept'], top_k_status=dict(counts))


def score(pack, key, frozen, *, expected_sha256, key_sha256):
    """Both digests must come from independent records, never from the submitted JSON."""
    if digest_obj(frozen) != expected_sha256 or digest_obj(key) != key_sha256:
        raise ValueError('changed freeze or custodian key')
    validate(pack, frozen)
    if pack['schema'] != PUBLIC_SCHEMA or key['pack_sha256'] != frozen['pack_sha256']:
        raise ValueError('wrong synthetic projection')
    if [trial_id(a) for a in key['answers']] != [trial_id(i) for i in pack['items']]:
        raise ValueError('wrong answer roster')
    k = frozen['k']
    if k > MAX_BRIDGES or any(len(row['candidates']) > MAX_BRIDGES for row in frozen['rows']):
        raise ValueError('synthetic E1 exceeds the #49 candidate budget')
    trials = [_trial(i, a, r, k) for i, a, r in zip(pack['items'], key['answers'], frozen['rows'], strict=True)]
    primary = {}
    for trial in trials:
        primary.setdefault(trial['item_id'], trial)  # first preregistered seed, never best seed
    return dict(schema='pm725.ranked-replay/synthetic-report/v1', pack_sha256=key['pack_sha256'],
                frozen_sha256=expected_sha256, key_sha256=key_sha256, k=k, primary=_summary(primary.values()),
                repeats=_summary(trials), trials=trials)


def verify(pack, key, frozen, report, *, expected_sha256, key_sha256):
    replay = score(pack, key, frozen, expected_sha256=expected_sha256, key_sha256=key_sha256)
    if digest_obj(replay) != digest_obj(report):
        raise ValueError('report differs from replay')
