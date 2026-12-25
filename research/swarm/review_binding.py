"""Offline F1/F2 sidecar for #11. Checks bindings, never issues a mathematical verdict."""
from __future__ import annotations

import argparse
from graphlib import TopologicalSorter
from pathlib import Path
import re

from .swarm_cli import (
    VERDICT_PRECEDENCE, canonical_bytes, commit_review, freeze_candidate, load_json_bounded,
    replay_case_pack, reveal_and_merge_reviews, sha256_hex, write_output,
)


def digest(value):
    return sha256_hex(canonical_bytes(value))


def _check_version(record, current):
    if record.get('candidate_digest') != current:
        raise ValueError('record is missing or bound to a different candidate version')


def _withdrawal_paths(snapshot, withdrawn):
    """Return one deterministic dependency path per affected node, including roots."""
    parents = {}
    for candidate in snapshot['candidates']:
        version = freeze_candidate(candidate)['candidate_digest']
        if candidate.get('candidate_digest') != version or version in parents:
            raise ValueError('wrong or duplicate candidate digest')
        parents[version] = candidate.get('parent_digest')
    if snapshot['current'] not in parents or set(snapshot['depends_on']) != set(parents):
        raise ValueError('current version or dependency roster does not match candidates')
    sources = snapshot['sources']
    if (not isinstance(sources, list) or len(set(sources)) != len(sources) or set(sources) & set(parents)
            or not all(re.fullmatch('[0-9a-f]{64}', s) for s in sources)):
        raise ValueError('invalid source digests')
    known = set(sources) | set(parents)
    deps = {s: [] for s in sources}
    for version, parent in parents.items():
        extra = snapshot['depends_on'][version]
        if not isinstance(extra, list) or not set(extra) <= known or (parent is not None and parent not in parents):
            raise ValueError('dangling source, candidate or parent')
        deps[version] = sorted(set(extra) | ({parent} if parent is not None else set()))
    if not isinstance(withdrawn, list):
        raise ValueError('expected explicit withdrawal list')
    roots = set(withdrawn)
    if not roots <= known:
        raise ValueError('unknown withdrawal')
    paths = {}
    for node in TopologicalSorter(deps).static_order():
        if node in roots:
            paths[node] = [node]
        else:
            affected = [paths[d] for d in deps[node] if d in paths]
            if affected:
                paths[node] = min(affected, key=lambda p: (len(p), p)) + [node]
    return paths


def _review_state(snapshot, reveals):
    current = snapshot['current']
    holders = snapshot['holders']

    def holder(person):
        if not isinstance(person, str) or not person or person != person.strip():
            raise ValueError('expected canonical participant ID')
        value = holders.get(person)
        if not isinstance(value, str) or not value or value != value.strip():
            raise ValueError('missing custodian holder mapping')
        return value

    if not all(isinstance(items, list) for items in (snapshot['objectors'], snapshot['commitments'], reveals)):
        raise ValueError('expected lists of objectors, commitments and reveals')
    excluded = [snapshot['author'], *snapshot['objectors']]
    occupied = {holder(person) for person in excluded}
    commits = {}
    for entry in snapshot['commitments']:
        _check_version(entry, current)
        reviewer = entry['reviewer']
        owner = holder(reviewer)
        if reviewer in excluded or owner in occupied:
            raise ValueError('recusal: author, objector or shared holder')
        occupied.add(owner)
        commits[reviewer] = entry
    if len(commits) > 2:
        raise ValueError('expected at most two independent commitments')
    submissions = {}
    for entry in reveals:
        review, salt = entry['review'], entry['salt']
        _check_version(review, current)
        reviewer = review['reviewer']
        if reviewer in submissions or reviewer not in commits:
            raise ValueError('duplicate or uncommitted reveal')
        if review.get('reviewer_holder') != holder(reviewer):
            raise ValueError('holder differs from custodian mapping')
        if review.get('verdict') not in VERDICT_PRECEDENCE or not isinstance(salt, str) or not salt.strip():
            raise ValueError('missing review data or unknown verdict')
        if commit_review(review, salt) != commits[reviewer]:
            raise ValueError('commitment mismatch')
        submissions[reviewer] = (commits[reviewer], review, salt)
    if len(submissions) < 2:
        return 'pending'
    a, b = sorted(submissions)
    merged = reveal_and_merge_reviews(*submissions[a], *submissions[b], author=snapshot['author'],
                                      author_holder=holder(snapshot['author']), excluded_parties=excluded)
    if merged['needs_human_arbitration']:
        return 'arbitration'
    return 'pending' if merged['merged_verdict'] == 'execution_failed' else 'bound'


def audit(snapshot, reveals, *, expected_sha256, withdrawn):
    """The custodian pins the snapshot before reveal and supplies the current withdrawal list."""
    if digest(snapshot) != expected_sha256:
        raise ValueError('snapshot differs from the independently pinned digest')
    paths = _withdrawal_paths(snapshot, withdrawn)
    current = snapshot['current']
    evidence = snapshot['evidence']
    if not isinstance(evidence, list) or not evidence:
        raise ValueError('missing evidence list')
    for record in evidence:
        _check_version(record, current)
        if not record.keys() - {'candidate_digest'}:
            raise ValueError('empty evidence record')
    review = _review_state(snapshot, reveals)
    recheck = current in paths
    return dict(snapshot_sha256=expected_sha256, candidate_digest=current, paths=paths,
                withdrawal_sha256=digest(sorted(set(withdrawn))), evidence_count=len(evidence),
                evidence_needs_recheck=len(evidence) if recheck else 0,
                state='needs_recheck' if recheck else review, needs_arbitration=review == 'arbitration')


def example():
    """Real public case data, simulated review identities, salts and opinions."""
    directory = Path(__file__).parent / 'examples' / 'case_pack_b1_b2'
    replay = replay_case_pack(directory)
    candidates = []
    for name in ('candidate_v1', 'candidate_v2_revised', 'candidate_v2_ablation'):
        candidate = load_json_bounded(directory / f'{name}.json')
        if candidates:
            candidate['parent_digest'] = replay['v1_digest']
        candidate['candidate_digest'] = freeze_candidate(candidate)['candidate_digest']
        candidates.append(candidate)
    old, current, ablation = [c['candidate_digest'] for c in candidates]
    source = digest(load_json_bounded(directory / 'candidate_v1.json'))
    holders = {name: f'fixture-{name}' for name in ('author', 'critic', 'reviewer-a', 'reviewer-b')}
    reveals = []
    for person in ('reviewer-a', 'reviewer-b'):
        review = dict(reviewer=person, reviewer_holder=holders[person], candidate_digest=current,
                      verdict='inapplicable')
        reveals.append(dict(review=review, salt=f'public-fixture-{person}'))
    snapshot = dict(candidates=candidates, sources=[source], current=current,
                    depends_on={old: [source], current: [], ablation: []},
                    author='author', objectors=['critic'], holders=holders,
                    commitments=[commit_review(r['review'], r['salt']) for r in reveals],
                    evidence=[replay['steps'][1], dict(candidate_digest=current, gap_card=replay['gap_card'])])
    return snapshot, reveals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--expected-sha256')
    parser.add_argument('--reveals', type=Path)
    parser.add_argument('--withdrawn', type=Path)
    args = parser.parse_args()
    if all(value is None for value in vars(args).values()):
        snapshot, reveals = example()
        pin = digest(snapshot)
        result = {'mode': 'public_simulation'}
        for label, submissions, withdrawn in [('complete', reveals, []), ('timeout', reveals[:1], []),
                                              ('withdrawal', reveals, snapshot['sources'])]:
            result[label] = audit(snapshot, submissions, expected_sha256=pin, withdrawn=withdrawn)
    elif all(vars(args).values()):
        result = audit(load_json_bounded(args.snapshot), load_json_bounded(args.reveals)['reveals'],
                       expected_sha256=args.expected_sha256, withdrawn=load_json_bounded(args.withdrawn)['withdrawn'])
    else:
        parser.error('supply all four custodian inputs or none for the public simulation')
    write_output(result, None)


if __name__ == '__main__':
    main()
