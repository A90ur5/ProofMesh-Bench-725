#!/usr/bin/env python3
"""pm-blind CLI 入口：`python benchmarks/blind/tools/blind.py <子命令>`（见 `--help`）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from blindlib.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
