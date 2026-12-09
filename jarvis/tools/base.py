"""Tool registry: each tool is a JSON schema for Claude plus an async Python handler."""

from __future__ import annotations

import asyncio
import os
import signal
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

# A handler returns plain text, or a list of content blocks (e.g. text + image).
ToolOutput = str | list[dict[str, Any]]


class ToolContext(Protocol):
    """What tools can do back toward the user (implemented by the Telegram bot and the CLI)."""

    async def approve(self, title: str, detail: str) -> bool: ...
    async def send_file(self, path: Path, caption: str | None = None, as_document: bool = False) -> None: ...
    async def send_photo(self, data: bytes, caption: str | None = None) -> None: ...
    async def progress(self, text: str) -> None: ...
    def schedule_reminder(self, seconds: float, text: str) -> str: ...


@dataclass
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    handler: Callable[[dict[str, Any], ToolContext], Awaitable[ToolOutput]]
    # True, False, or a function of the input deciding whether to ask the user first.
    needs_approval: bool | Callable[[dict[str, Any]], bool] = False
    # One-line summary shown on the Approve/Deny prompt.
    summarize: Callable[[dict[str, Any]], str] | None = None

    def api_definition(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "input_schema": self.schema}

    def requires_approval(self, args: dict[str, Any]) -> bool:
        if callable(self.needs_approval):
            return self.needs_approval(args)
        return self.needs_approval


def schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


_SECRET_VAR_HINTS = ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "DEEPGRAM", "TELEGRAM", "ANTHROPIC")


def _is_secret_var(name: str) -> bool:
    name = name.upper()
    return any(h in name for h in _SECRET_VAR_HINTS)


async def run_process(
    args: list[str],
    cwd: str | Path | None = None,
    timeout: float = 60,
    input_text: str | None = None,
    shell: bool = False,
) -> tuple[int, str]:
    """Run a command, return (exit_code, combined stdout+stderr).

    Child processes get a copy of the environment WITHOUT Jarvis's own secrets, so a shell
    command or a Claude Code run can never spend on the API key or talk to the bot's Telegram.
    """
    env = {k: v for k, v in os.environ.items() if not _is_secret_var(k)}
    kwargs = dict(
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.PIPE if input_text else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        # Own process group, so a timeout can kill the command's children too, not just the shell.
        start_new_session=True,
    )
    try:
        if shell:
            proc = await asyncio.create_subprocess_shell(args[0], **kwargs)
        else:
            proc = await asyncio.create_subprocess_exec(*args, **kwargs)
    except FileNotFoundError:
        # e.g. macOS-only binaries (sips, screencapture, osascript) on the Linux server
        return 127, f"`{args[0]}` is not available on this host."
    try:
        out, _ = await asyncio.wait_for(
            proc.communicate(input_text.encode() if input_text else None), timeout
        )
    except (asyncio.TimeoutError, asyncio.CancelledError) as e:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        await proc.wait()
        if isinstance(e, asyncio.CancelledError):
            raise
        return 124, f"[timed out after {timeout:.0f}s]"
    return proc.returncode or 0, out.decode(errors="replace")


def clip(text: str, limit: int = 20_000) -> str:
    """Keep tool output from flooding the context window."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n\n… [{len(text) - limit} characters cut] …\n\n{text[-half:]}"
