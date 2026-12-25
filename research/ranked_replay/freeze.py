"""Ordered INT-2 sidecar. The array index, not a candidate-supplied score, is the rank."""
from copy import deepcopy
import re

from benchmarks.blind.blindlib.canonical import digest_obj

SCHEMA = 'pm725.ranked-replay/frozen/v1'
STATUSES = {'answered', 'empty', 'refused', 'timeout', 'unmeasurable', 'verification_pending'}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _check_candidate(c):
    fields = {'candidate_id', 'premises', 'conclusion', 'path_node_ids',
              'v4_trivial_bridge', 'cross_slot_unaligned'}
    if not isinstance(c, dict) or set(c) != fields:
        raise ValueError('unexpected candidate fields')
    if not _text(c['candidate_id']) or not _text(c['conclusion']):
        raise ValueError('empty candidate id or conclusion')
    for field in ('premises', 'path_node_ids'):
        values = c[field]
        if not isinstance(values, list) or not all(map(_text, values)) or len(values) != len(set(values)):
            raise ValueError(f'invalid {field}')
    if not all(type(c[f]) is bool for f in ('v4_trivial_bridge', 'cross_slot_unaligned')):
        raise ValueError('missing audit flags')


def trial_id(item):
    iid, seed = item.get('item_id'), item.get('seed')
    if not _text(iid) or type(seed) is not int:
        raise ValueError('expected anonymous item_id and integer seed')
    return iid, seed


def validate(pack, frozen):
    required = {'schema', 'pack_sha256', 'run_id', 'model_id', 'version_sha256', 'k', 'rows'}
    if set(frozen) != required or frozen['schema'] != SCHEMA or frozen['pack_sha256'] != digest_obj(pack):
        raise ValueError('wrong schema or public pack')
    if not _text(frozen['run_id']) or not _text(frozen['model_id']):
        raise ValueError('missing run/model id')
    if not re.fullmatch('[0-9a-f]{64}', frozen['version_sha256']):
        raise ValueError('invalid version digest')
    if type(frozen['k']) is not int or frozen['k'] < 1:
        raise ValueError('k must be a positive integer')
    roster = [trial_id(i) for i in pack['items']]
    rows = frozen['rows']
    if not roster or len(set(roster)) != len(roster) or [trial_id(r) for r in rows] != roster:
        raise ValueError('duplicate, missing or exchanged trial')
    for row in rows:
        if set(row) != {'item_id', 'seed', 'status', 'candidates', 'simple'} or row['status'] not in STATUSES:
            raise ValueError('invalid trial fields')
        cs = row['candidates']
        if not isinstance(cs, list) or bool(cs) != (row['status'] == 'answered'):
            raise ValueError('use an explicit no-answer status and empty list')
        for c in cs:
            _check_candidate(c)
        if len({c['candidate_id'] for c in cs}) != len(cs):
            raise ValueError('duplicate candidate id in trial')
        if row['simple'] is not None:
            _check_candidate(row['simple'])


def freeze_ranked(pack, rows, *, k, run_id, model_id, version_sha256):
    """Snapshot before opening the key. Record digest_obj(snapshot) independently."""
    snapshot = dict(schema=SCHEMA, pack_sha256=digest_obj(pack), k=k, run_id=run_id,
                    model_id=model_id, version_sha256=version_sha256, rows=deepcopy(rows))
    validate(pack, snapshot)
    return snapshot
