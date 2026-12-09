"""Tool registry. Each module exposes TOOLS: list[Tool].

Mac-only tools (screenshots, open apps, notifications) are always registered; on a
Linux server they return a clear "not available on the server" message instead of failing.
Coding work is deliberately not a Jarvis tool: do that in Claude Code yourself.
"""

from __future__ import annotations

from .base import Tool


def all_tools() -> list[Tool]:
    from . import calls, eclass, files, mac, memory_tools, reminders, shell

    tools: list[Tool] = []
    for module in (shell, files, memory_tools, reminders, eclass, mac, calls):
        tools.extend(module.TOOLS)
    names = [t.name for t in tools]
    assert len(names) == len(set(names)), f"duplicate tool names: {names}"
    return tools
