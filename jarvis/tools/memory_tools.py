"""Long-term memory tools."""

from __future__ import annotations

from typing import Any

from ..memory import append_memory, load_memory
from .base import Tool, ToolContext, schema


async def remember(args: dict[str, Any], ctx: ToolContext) -> str:
    append_memory(args["fact"])
    return f"Remembered: {args['fact']}"


async def recall(args: dict[str, Any], ctx: ToolContext) -> str:
    return load_memory() or "Memory is empty."


TOOLS = [
    Tool("remember",
         "Save a lasting fact or preference about the user for future sessions. "
         "Use when they say 'remember that...' or share a durable preference. Not for temporary details.",
         schema({"fact": {"type": "string", "description": "One short sentence."}}, ["fact"]), remember),
    Tool("recall", "Read everything in long-term memory.", schema({}), recall),
]
