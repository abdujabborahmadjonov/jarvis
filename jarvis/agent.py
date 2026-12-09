"""The brain: one Claude conversation per chat, with the tool loop.

The SDK thread helper keeps the conversation history, so each turn sends only
what is new. Tools come from the registry in jarvis.tools and run through the
ToolContext the front-end (Telegram or CLI) provides.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import sys
from typing import Any

import anthropic
from anthropic.types.beta import BetaMessage

from .config import settings
from .memory import load_memory
from .tools import all_tools
from .tools.base import Tool, ToolContext, ToolOutput

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are Jarvis, a personal assistant for one user. You run on {host} and talk to
them through Telegram or a terminal.

Be concise: this is a chat, not a report. Prefer doing things with tools over
describing what could be done. When a task takes several steps, do them and
summarize the outcome in a few lines. Ask one short question when a request is
genuinely ambiguous; otherwise make the sensible choice and say what you did.

Some tools pause for the user's approval before running. If the user declines,
accept it and suggest an alternative if there is one.

The user may send new messages while you are in the middle of a task; they arrive
marked "sent while you were working". Treat them as live instructions: fold a new
request into what you are doing, change course if they correct you, or stop if they
say stop. Cover everything they asked in your final reply.

Environment:
- Projects directory: {projects_dir}
- Inbox for files the user sends you: {inbox_dir}
- Data directory: {data_dir}

Facts the user asked you to remember:
{memory}
"""


class Agent:
    def __init__(self) -> None:
        self.client = anthropic.AsyncAnthropic()
        self.tools: dict[str, Tool] = {t.name: t for t in all_tools()}
        self._threads: dict[Any, anthropic.lib.threads.BetaAsyncMessageThread] = {}
        self._running: set[Any] = set()
        self._pending: dict[Any, list[str]] = {}

    # -- conversation management -------------------------------------------------

    def _system(self) -> list[dict[str, Any]]:
        host = "the user's Mac" if sys.platform == "darwin" else "a small Linux server in the cloud (not the user's own computer)"
        text = SYSTEM_PROMPT.format(
            host=host,
            projects_dir=settings.projects_dir,
            inbox_dir=settings.inbox_dir,
            data_dir=settings.data_dir,
            memory=load_memory() or "(nothing yet)",
        )
        return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]

    def _new_thread(self):
        return self.client.beta.messages.thread(
            model=settings.model,
            max_tokens=16000,
            system=self._system(),
            tools=[t.api_definition() for t in self.tools.values()],
            thinking={"type": "adaptive"},
            output_config={"effort": settings.effort},
            # If a safety classifier declines a request, the API retries it on a substitute model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            unsupported_request_behavior="continue_unthreaded",
        )

    def thread_for(self, chat_id: Any):
        if chat_id not in self._threads:
            self._threads[chat_id] = self._new_thread()
        return self._threads[chat_id]

    def reset(self, chat_id: Any) -> None:
        self._threads.pop(chat_id, None)

    # -- one user turn -----------------------------------------------------------

    async def run(self, chat_id: Any, content: str | list[dict[str, Any]], ctx: ToolContext) -> str:
        """Send one user message, run tools until Claude stops, return the reply text."""
        thread = self.thread_for(chat_id)
        if isinstance(content, str):
            now = dt.datetime.now().strftime("%a %Y-%m-%d %H:%M")
            content = f"[{now}] {content}"
        thread.append({"role": "user", "content": content})

        self._running.add(chat_id)
        try:
            return await self._loop(chat_id, thread, ctx)
        finally:
            self._running.discard(chat_id)

    # -- multitasking: messages that arrive mid-turn ------------------------------

    def is_running(self, chat_id: Any) -> bool:
        return chat_id in self._running

    def enqueue(self, chat_id: Any, text: str) -> bool:
        """Hand a message to a turn already running for this chat. Returns False if none is."""
        if chat_id not in self._running:
            return False
        self._pending.setdefault(chat_id, []).append(text)
        return True

    def take_pending(self, chat_id: Any) -> list[str]:
        return self._pending.pop(chat_id, [])

    def _inject_pending(self, chat_id: Any, thread) -> None:
        for text in self.take_pending(chat_id):
            now = dt.datetime.now().strftime("%H:%M")
            thread.append({"role": "user", "content": f"[{now}, sent while you were working] {text}"})

    async def _loop(self, chat_id: Any, thread, ctx: ToolContext) -> str:
        for _ in range(30):
            self._inject_pending(chat_id, thread)
            reply: BetaMessage = await thread.send()

            if reply.stop_reason == "refusal":
                return "I can't help with that one."
            if reply.stop_reason == "pause_turn":
                continue  # the thread resumes the unfinished turn on the next send()
            if reply.stop_reason == "max_tokens":
                return _text(reply) + "\n\n(I ran out of room. Ask me to continue.)"

            tool_uses = [b for b in reply.content if b.type == "tool_use"]
            if not tool_uses:
                return _text(reply) or "(done)"

            thread.append({"role": "user", "content": await self._run_tools(tool_uses, ctx)})

        return "I stopped after too many steps. Tell me how to continue."

    async def _run_tools(self, tool_uses: list, ctx: ToolContext) -> list[dict[str, Any]]:
        """Run a batch of tool calls. Claude batches calls that are independent, so they run
        concurrently (e.g. several file reads or shell lookups at once). If any call needs the
        user's approval, the batch runs one by one so prompts arrive in order."""
        if len(tool_uses) > 1 and not any(self._needs_approval(u) for u in tool_uses):
            return list(await asyncio.gather(*(self._run_tool(u, ctx) for u in tool_uses)))
        return [await self._run_tool(u, ctx) for u in tool_uses]

    def _needs_approval(self, use) -> bool:
        tool = self.tools.get(use.name)
        try:
            return bool(tool and tool.requires_approval(dict(use.input or {})))
        except Exception:
            return True  # malformed input: let the sequential path report it

    async def _run_tool(self, use, ctx: ToolContext) -> dict[str, Any]:
        tool = self.tools.get(use.name)
        args = dict(use.input or {})
        base = {"type": "tool_result", "tool_use_id": use.id}
        if tool is None:
            return {**base, "content": f"Unknown tool {use.name}", "is_error": True}

        if tool.requires_approval(args):
            allowed = await self._approve(tool, args, ctx)
            if not allowed:
                return {**base, "content": "The user declined this action."}

        try:
            output: ToolOutput = await tool.handler(args, ctx)
        except Exception as e:  # a failing tool must not kill the turn
            log.exception("tool %s failed", tool.name)
            return {**base, "content": f"{type(e).__name__}: {e}", "is_error": True}
        return {**base, "content": output}

    async def _approve(self, tool: Tool, args: dict[str, Any], ctx: ToolContext) -> bool:
        mode = settings.approval_mode
        if mode in {"auto", "yes", "allow"}:
            return True
        if mode in {"deny", "no", "never"}:
            return False
        detail = tool.summarize(args) if tool.summarize else str(args)
        return await ctx.approve(tool.name, detail)


def _text(message: BetaMessage) -> str:
    return "".join(b.text for b in message.content if b.type == "text").strip()
