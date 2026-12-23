"""pm-blind 工具库：只依赖 Python 标准库，不 import `research.amplifier` 或任何被测系统代码。"""

from .canonical import TOOL_VERSION

__all__ = ["TOOL_VERSION"]
