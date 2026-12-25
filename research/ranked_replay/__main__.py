"""Run one public calibration phase per process. Print pins for separate custody."""
import argparse
import json
from pathlib import Path

from benchmarks.blind.blindlib.canonical import canonical_bytes, digest_obj, load_json
from research.amplifier.safe_io import write_new_file_exclusive
from .public_e1 import generate, prepare
from .score import score, verify


def _write(path, obj):
    write_new_file_exclusive(path, canonical_bytes(obj) + b'\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    phases = parser.add_subparsers(dest='phase', required=True)
    setup = phases.add_parser('prepare')
    setup.add_argument('--seeds', type=int, default=200)
    freeze = phases.add_parser('freeze')
    freeze.add_argument('--k', type=int, required=True)
    commands = [setup, freeze, phases.add_parser('score'), phases.add_parser('verify')]
    for cmd in commands:
        cmd.add_argument('--pack', type=Path, required=True)
        if cmd is not freeze:
            cmd.add_argument('--key', type=Path, required=True)
        if cmd is not setup:
            cmd.add_argument('--frozen', type=Path, required=True)
        if cmd not in (setup, freeze):
            cmd.add_argument('--key-sha256', required=True)
            cmd.add_argument('--expected-sha256', required=True)
            cmd.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    if args.phase == 'prepare':
        pack, key = prepare(args.seeds)
        _write(args.pack, pack)
        _write(args.key, key)
        print(digest_obj(key))
        return
    pack = load_json(args.pack)
    if args.phase == 'freeze':
        frozen = generate(pack, k=args.k)
        _write(args.frozen, frozen)
        print(digest_obj(frozen))
        return
    frozen, key = load_json(args.frozen), load_json(args.key)
    pins = dict(expected_sha256=args.expected_sha256, key_sha256=args.key_sha256)
    if args.phase == 'score':
        report = score(pack, key, frozen, **pins)
        _write(args.report, report)
        print(json.dumps({k: report[k] for k in ('primary', 'repeats')}, sort_keys=True))
    else:
        report = load_json(args.report)
        verify(pack, key, frozen, report, **pins)
        print('verified', digest_obj(report))


if __name__ == '__main__':
    main()
