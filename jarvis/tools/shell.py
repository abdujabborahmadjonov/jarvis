"""Run shell commands on the Mac."""

from __future__ import annotations

import re
from typing import Any

from .base import Tool, ToolContext, clip, run_process, schema

# Anything matching these asks the user first. Tighten to taste.
DESTRUCTIVE = re.compile(
    r"\b(rm|rmdir|mv|kill|killall|shutdown|reboot|sudo|dd|chmod|chown|mkfs|diskutil|launchctl|defaults write|brew (install|uninstall)|pip install|npm install|git (push|reset|checkout|clean))\b|[>|]\s*\S"
)


def _is_destructive(args: dict[str, Any]) -> bool:
    return bool(DESTRUCTIVE.search(args.get("command", "")))


async def run_shell(args: dict[str, Any], ctx: ToolContext) -> str:
    code, out = await run_process([args["command"]], cwd=args.get("cwd"), timeout=120, shell=True)
    out = out.strip() or "(no output)"
    return clip(f"exit {code}\n{out}")


TOOLS = [
    Tool(
        name="run_shell",
        description=(
            "Run a shell command on the user's Mac and return exit code plus combined output. "
            "Use for inspecting files, system state, or running programs. Commands that delete, "
            "move, install or modify things pause for the user's approval."
        ),
        schema=schema(
            {
                "command": {"type": "string", "description": "Exact shell command, e.g. 'ls ~/Desktop'."},
                "cwd": {"type": "string", "description": "Working directory. Optional."},
            },
            ["command"],
        ),
        handler=run_shell,
        needs_approval=_is_destructive,
        summarize=lambda a: a["command"],
    )
]
