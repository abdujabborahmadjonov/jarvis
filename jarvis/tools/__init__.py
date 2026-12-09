"""Tool registry. Each module exposes TOOLS: list[Tool].

Mac-only tools (screenshots, open apps, notifications) and the Claude Code tool
are always registered, but on a Linux server (or without the `claude` binary)
they return a clear "not available on the server" message instead of failing.
"""

from __future__ import annotations

from .base import Tool


def all_tools() -> list[Tool]:
    from . import claude_code, eclass, files, mac, memory_tools, reminders, shell

    modules = [shell, files, memory_tools, reminders, eclass, mac, claude_code]

    tools: list[Tool] = []
    for module in modules:
        tools.extend(module.TOOLS)
    names = [t.name for t in tools]
    assert len(names) == len(set(names)), f"duplicate tool names: {names}"
    return tools
