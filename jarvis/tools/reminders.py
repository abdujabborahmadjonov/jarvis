"""Reminders delivered back through the chat."""

from __future__ import annotations

from typing import Any

from .base import Tool, ToolContext, schema


async def set_reminder(args: dict[str, Any], ctx: ToolContext) -> str:
    minutes = float(args["minutes"])
    if minutes <= 0:
        return "Minutes must be positive."
    return ctx.schedule_reminder(minutes * 60, args["text"])


TOOLS = [
    Tool("set_reminder",
         "Send the user a reminder message after a delay. Convert times like 'at 5pm' into minutes from now "
         "using the current time in the conversation.",
         schema({"minutes": {"type": "number", "description": "Delay from now, in minutes."},
                 "text": {"type": "string", "description": "What to say when the reminder fires."}},
                ["minutes", "text"]),
         set_reminder),
]
