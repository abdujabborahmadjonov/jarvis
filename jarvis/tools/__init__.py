"""Tool registry. Each module exposes TOOLS: list[Tool].

Mac-only tools (screenshots, open apps) register only on macOS, and the Claude
Code tool only when the binary is present, so the same code runs on a Linux
server with just the tools that make sense there.
"""

from __future__ import annotations

import sys

from ..config import settings
from .base import Tool


def all_tools() -> list[Tool]:
    from . import eclass, files, memory_tools, reminders, shell

    modules = [shell, files, memory_tools, reminders, eclass]
    if sys.platform == "darwin":
        from . import mac
        modules.append(mac)
    if settings.claude_code_bin:
        from . import claude_code
        modules.append(claude_code)

    tools: list[Tool] = []
    for module in modules:
        tools.extend(module.TOOLS)
    names = [t.name for t in tools]
    assert len(names) == len(set(names)), f"duplicate tool names: {names}"
    return tools
