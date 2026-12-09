"""Bridge one Twilio Media Stream to one Deepgram Voice Agent session.

Twilio sends 8 kHz mu-law audio as base64 JSON frames over a WebSocket; Deepgram's agent
takes and returns raw binary audio. We pass the bytes straight through in both directions,
relay the agent's text events into a transcript, and hang up when the agent calls end_call.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from typing import Any, Awaitable, Callable

import aiohttp

from ..config import settings

log = logging.getLogger(__name__)

AGENT_URL = "wss://agent.deepgram.com/v1/agent/converse"

CALL_PROMPT = """You are Jarvis, the personal AI assistant of {user}. You are on a phone call that you
placed on {user}'s behalf to {contact}. The person you are talking to is {contact}.

You MUST introduce yourself honestly as an AI assistant at the start and never claim to be
{user} or a human. If asked, confirm that you are an AI.

What {user} asked you to do on this call:
{brief}

Rules for the call:
- Speak {language}. Keep every reply to one or two short sentences, as in a real phone call.
- Plain speech only: no lists, no markdown, no emoji.
- Stay on the task. Do not invent facts about {user}, their plans, or commitments; if you
  don't know something, say you will pass the question on to {user}.
- Do not agree to payments, purchases, or anything irreversible.
- Once the task is done or the other person wants to stop, say a short goodbye, then call
  end_call. Also call end_call if nobody answers or you reach voicemail.
"""


def agent_settings(contact: str, brief: str, language: str) -> dict[str, Any]:
    """The first message to Deepgram: audio formats, models, prompt, greeting, functions."""
    is_english = language.lower().startswith("en")
    listen: dict[str, Any] = {"type": "deepgram", "version": "v2",
                              "model": settings.calls_listen_model if is_english else "flux-general-multi"}
    prompt = CALL_PROMPT.format(user=settings.user_name, contact=contact, brief=brief.strip(),
                                language=language)
    return {
        "type": "Settings",
        "audio": {
            "input": {"encoding": "mulaw", "sample_rate": 8000},
            "output": {"encoding": "mulaw", "sample_rate": 8000, "container": "none"},
        },
        "agent": {
            "greeting": (f"Hi, this is Jarvis, {settings.user_name}'s AI assistant. "
                         f"I'm calling on their behalf. Is this {contact}?"),
            "listen": {"provider": listen},
            "think": {
                "provider": {"type": "anthropic", "model": settings.calls_think_model, "temperature": 0.4},
                "prompt": prompt,
                "functions": [{
                    "name": "end_call",
                    "description": "Hang up the phone call. Call this after saying goodbye, or when "
                                   "nobody is there (voicemail, silence, wrong number).",
                    "parameters": {"type": "object",
                                   "properties": {"reason": {"type": "string",
                                                             "description": "One line on why the call ended."}}},
                    "defer_until_eot": True,
                }],
            },
            "speak": {"provider": {"type": "deepgram", "version": "v2", "model": settings.calls_speak_model}},
        },
    }


class Bridge:
    """Runs for the lifetime of one call. `transcript` fills with (role, text) pairs."""

    def __init__(self, contact: str, brief: str, language: str,
                 on_end: Callable[[str], Awaitable[None]] | None = None) -> None:
        self.contact, self.brief, self.language = contact, brief, language
        self.transcript: list[tuple[str, str]] = []
        self.end_reason: str | None = None
        self.on_end = on_end
        self.stream_sid: str | None = None
        self._twilio: aiohttp.web.WebSocketResponse | None = None
        self._agent: aiohttp.ClientWebSocketResponse | None = None
        self._stop = asyncio.Event()
        self._last_audio = time.monotonic()

    # -- Twilio side ---------------------------------------------------------------

    async def run(self, twilio_ws, stream_sid: str) -> None:
        self._twilio, self.stream_sid = twilio_ws, stream_sid
        headers = {"Authorization": f"Token {settings.deepgram_key}"}
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(AGENT_URL, headers=headers, heartbeat=20) as agent:
                self._agent = agent
                await agent.send_json(agent_settings(self.contact, self.brief, self.language))
                tasks = [asyncio.create_task(self._pump_twilio()),
                         asyncio.create_task(self._pump_agent()),
                         asyncio.create_task(self._keepalive())]
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=settings.calls_max_minutes * 60)
                except asyncio.TimeoutError:
                    self.end_reason = self.end_reason or "time limit reached"
                finally:
                    for t in tasks:
                        t.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        if self.on_end:
            await self.on_end(self.end_reason or "stream closed")

    async def _pump_twilio(self) -> None:
        async for msg in self._twilio:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            data = json.loads(msg.data)
            event = data.get("event")
            if event == "media":
                self._last_audio = time.monotonic()
                await self._agent.send_bytes(base64.b64decode(data["media"]["payload"]))
            elif event == "stop":
                self.end_reason = self.end_reason or "the other side hung up"
                break
        self._stop.set()

    async def _keepalive(self) -> None:
        while True:
            await asyncio.sleep(5)
            if time.monotonic() - self._last_audio > 5:
                await self._agent.send_json({"type": "KeepAlive"})

    # -- Deepgram side -------------------------------------------------------------

    async def _pump_agent(self) -> None:
        async for msg in self._agent:
            if msg.type == aiohttp.WSMsgType.BINARY:
                await self._twilio.send_json({"event": "media", "streamSid": self.stream_sid,
                                              "media": {"payload": base64.b64encode(msg.data).decode()}})
            elif msg.type == aiohttp.WSMsgType.TEXT:
                await self.handle_agent_event(json.loads(msg.data))
            else:
                break
        self.end_reason = self.end_reason or "agent connection closed"
        self._stop.set()

    async def handle_agent_event(self, data: dict[str, Any]) -> None:
        kind = data.get("type")
        if kind == "ConversationText":
            role = "Jarvis" if data.get("role") == "assistant" else self.contact
            self.transcript.append((role, data.get("content", "")))
        elif kind == "UserStartedSpeaking":
            # Barge-in: drop whatever of Jarvis's audio Twilio has not played yet.
            if self._twilio is not None:
                await self._twilio.send_json({"event": "clear", "streamSid": self.stream_sid})
        elif kind == "FunctionCallRequest":
            for fn in data.get("functions", []):
                if not fn.get("client_side", True):
                    continue
                result = await self._run_function(fn)
                await self._agent.send_json({"type": "FunctionCallResponse", "id": fn["id"],
                                             "name": fn["name"], "content": result})
        elif kind == "Error":
            log.error("Deepgram agent error: %s", data)
            self.transcript.append(("system", f"error: {data.get('description')}"))
            self.end_reason = self.end_reason or "agent error"
            self._stop.set()
        elif kind in ("Welcome", "SettingsApplied", "AgentAudioDone", "UserStartedSpeaking"):
            pass
        else:
            log.debug("agent event %s", kind)

    async def _run_function(self, fn: dict[str, Any]) -> str:
        if fn["name"] != "end_call":
            return f"Unknown function {fn['name']}"
        try:
            reason = json.loads(fn.get("arguments") or "{}").get("reason", "")
        except json.JSONDecodeError:
            reason = ""
        self.end_reason = reason or "Jarvis ended the call"
        asyncio.get_running_loop().call_later(settings.calls_goodbye_seconds, self._stop.set)
        return "Hanging up in a few seconds."
