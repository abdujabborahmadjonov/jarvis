"""Delegate coding work to Claude Code running in one of the user's projects."""

from __future__ import annotations

from typing import Any

from ..config import settings
from .base import Tool, ToolContext, clip, run_process, schema


async def list_projects(args: dict[str, Any], ctx: ToolContext) -> str:
    d = settings.projects_dir
    if not d.is_dir():
        return f"Projects directory does not exist: {d}"
    names = sorted(p.name for p in d.iterdir() if p.is_dir() and not p.name.startswith("."))
    return "\n".join(names) or "No projects."


async def run_claude_code(args: dict[str, Any], ctx: ToolContext) -> str:
    if not settings.claude_code_bin:
        return ("run_claude_code is not available here: Claude Code is not installed on this host "
                "(on the Linux server it never is; use the Mac instance, or set CLAUDE_CODE_BIN).")
    project = settings.projects_dir / args["project"]
    if not project.is_dir():
        return f"No such project: {project}"
    await ctx.progress(f"Claude Code is working in {project.name}...")
    code, out = await run_process(
        [settings.claude_code_bin, "-p", args["task"], "--output-format", "text",
         "--permission-mode", "acceptEdits"],
        cwd=project, timeout=900,
    )
    return clip(f"exit {code}\n{out.strip()}")


TOOLS = [
    Tool("list_projects", f"List the user's code projects in {settings.projects_dir}.", schema({}), list_projects),
    Tool("run_claude_code",
         "Hand a coding task to Claude Code inside one of the user's projects and return its report. "
         "Use for anything that means reading or changing code in a project. Asks the user first.",
         schema({"project": {"type": "string", "description": "Folder name under the projects directory."},
                 "task": {"type": "string", "description": "Full task description for Claude Code."}},
                ["project", "task"]),
         run_claude_code, needs_approval=True,
         summarize=lambda a: f"Claude Code in {a['project']}: {a['task'][:200]}"),
]
