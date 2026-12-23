"""以文件路径方式加载仓内 `contracts/` 下带连字符目录的契约模块（不复制其实现）。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]

_CONTRACTS = {
    "runner_adapter": REPO_ROOT / "contracts" / "runner-v1" / "adapter.py",
    "math_engine_v2_dispatch": REPO_ROOT / "contracts" / "runner-v1" / "math_engine_v2_dispatch.py",
    "e6_handoff": REPO_ROOT / "contracts" / "pm-bridge" / "e6_handoff.py",
    "validate_kb": REPO_ROOT / "kb" / "scripts" / "validate_kb.py",
}


def load_contract(name: str) -> ModuleType:
    key = f"_pm_contract_{name}"
    if key in sys.modules:
        return sys.modules[key]
    path = _CONTRACTS[name]
    spec = importlib.util.spec_from_file_location(key, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load contract module {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(key, None)
        raise
    return mod
