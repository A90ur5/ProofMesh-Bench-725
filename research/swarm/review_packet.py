"""Prepare a finite witness review file for #11. Custodian output stays private."""
import argparse
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from .swarm_cli import (
    MAX_WITNESS_N, canonical_bytes, freeze_candidate, load_json_bounded, sha256_hex, write_output,
)


FILENAME = 'review.json'
KIND = 'even_goldbach_lower_bound'


def prepare(candidate, witness):
    """Rebuild a single finite question. Never pass through unstructured content."""
    domain = candidate.get('parameter_domain')
    predicate = candidate.get('predicate')
    if not isinstance(domain, dict) or set(domain) != {'lower', 'upper'}:
        raise ValueError('expected a closed integer interval')
    if (not isinstance(predicate, dict) or set(predicate) != {'kind', 'min_pairs'}
            or predicate['kind'] != KIND):
        raise ValueError('unsupported predicate')
    lower, upper = domain['lower'], domain['upper']
    n0, target, n = candidate.get('n0'), predicate['min_pairs'], witness.get('n')
    if not all(type(v) is int for v in (lower, upper, n0, target, n)):
        raise ValueError('expected strict integers')
    if not (2 <= lower <= upper <= MAX_WITNESS_N and 2 <= n <= MAX_WITNESS_N and target >= 0):
        raise ValueError('invalid interval, witness or lower bound')
    if (candidate.get('n0_kind') != 'explicit' or n0 != lower
            or candidate.get('quantifiers') != f'forall even N in [{lower}, {upper}]'
            or candidate.get('required_saving') != f'min_pairs >= {target}'):
        raise ValueError('unsupported quantifiers, threshold or saving')
    version = freeze_candidate(candidate)['candidate_digest']
    if candidate.get('candidate_digest', version) != version:
        raise ValueError('stale candidate version')

    # Keep out-of-domain and odd witnesses. Applicability belongs to the reviewer.
    material = dict(task=KIND, scope='finite_witness_only', lower=lower, upper=upper,
                    n0=n0, min_pairs=target, n=n,
                    count='prime p <= q with p + q = n, count p = q once')
    payload = canonical_bytes(material) + b'\n'
    binding = dict(candidate_digest=version, packet_sha256=sha256_hex(payload),
                   source_sha256=sha256_hex(canonical_bytes([candidate, witness])))
    return payload, binding


def export(folder, candidate, witness):
    """Write only the review material into a new directory. Return custody data separately."""
    payload, binding = prepare(candidate, witness)
    folder.mkdir(mode=0o700)
    with (folder / FILENAME).open('xb') as stream:
        stream.write(payload)
    return dict(binding=binding, pin=sha256_hex(canonical_bytes(binding)))


def _plain(path, *, directory):
    info = path.lstat()
    if getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
        return False
    if directory:
        return stat.S_ISDIR(info.st_mode)
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def verify(folder, candidate, witness, pin):
    """Check a local, quiescent handoff against an independently retained pin."""
    expected, binding = prepare(candidate, witness)
    if sha256_hex(canonical_bytes(binding)) != pin:
        raise ValueError('custody binding differs from the saved pin')
    if not _plain(folder, directory=True) or [p.name for p in folder.iterdir()] != [FILENAME]:
        raise ValueError('expected only review.json in a plain directory')
    path = folder / FILENAME
    if not _plain(path, directory=False):
        raise ValueError('expected a regular unlinked file')
    with path.open('rb') as stream:
        if stream.read(len(expected) + 1) != expected:
            raise ValueError('unexpected packet bytes')
    return binding


def demo():
    root = Path(__file__).parent / 'examples' / 'case_pack_b1_b2'
    witness = load_json_bounded(root / 'witness_small.json')
    cases = {}
    with TemporaryDirectory() as tmp:
        for name in ('candidate_v1', 'candidate_v2_revised', 'candidate_v2_ablation'):
            candidate = load_json_bounded(root / (name + '.json'))
            if cases:
                candidate['parent_digest'] = cases['candidate_v1']['candidate_digest']
            folder = Path(tmp) / name
            saved = export(folder, candidate, witness)
            cases[name] = verify(folder, candidate, witness, saved['pin'])
    return dict(mode='public_replay', custody=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='mode')
    for name in ('export', 'verify'):
        command = commands.add_parser(name)
        command.add_argument('candidate', type=Path)
        command.add_argument('witness', type=Path)
        command.add_argument('folder', type=Path)
        if name == 'verify':
            command.add_argument('--pin', required=True)
    args = parser.parse_args()
    if args.mode is None:
        write_output(demo(), None)
        return
    try:
        candidate = load_json_bounded(args.candidate)
        witness = load_json_bounded(args.witness)
        if args.mode == 'export':
            result = export(args.folder, candidate, witness)
        else:
            result = verify(args.folder, candidate, witness, args.pin)
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(f'{args.mode} rejected ({type(exc).__name__}), check custody inputs and directory')
    write_output(result, None)


if __name__ == '__main__':
    main()
