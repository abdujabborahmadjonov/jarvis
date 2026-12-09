"""aiohttp app that Twilio talks to, plus a small internal API the Jarvis tool uses.

Routes (public, reached by Twilio via CALLS_PUBLIC_URL):
  POST /twiml?call=ID      TwiML telling Twilio to open a media stream to us
  WS   /media              the bidirectional audio stream
  POST /status?call=ID     call status callbacks (answered, completed, no-answer...)
  GET  /                   health check

Routes (internal, need the X-Jarvis-Secret header):
  POST /calls              {"to","name","brief","language"} -> {"id"}
  GET  /calls/ID?wait=S    long-poll the call record until it finishes or S seconds pass
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from xml.sax.saxutils import quoteattr

from aiohttp import web

from ..config import settings
from . import twilio
from .bridge import Bridge

log = logging.getLogger(__name__)

FINAL = {"completed", "failed", "no-answer", "busy", "canceled"}


@dataclass
class Call:
    id: str
    to: str
    name: str
    brief: str
    language: str
    status: str = "dialing"
    call_sid: str | None = None
    transcript: list[tuple[str, str]] = field(default_factory=list)
    end_reason: str | None = None
    error: str | None = None
    created: float = field(default_factory=time.time)
    answered_at: float | None = None
    ended_at: float | None = None
    done: asyncio.Event = field(default_factory=asyncio.Event)

    def finish(self, status: str, error: str | None = None) -> None:
        if self.status in FINAL:
            return
        self.status, self.error = status, error
        self.ended_at = time.time()
        self.done.set()

    def to_json(self) -> dict[str, Any]:
        secs = (self.ended_at or time.time()) - (self.answered_at or self.created)
        return {"id": self.id, "to": self.to, "name": self.name, "status": self.status,
                "end_reason": self.end_reason, "error": self.error,
                "seconds": int(secs) if self.answered_at else 0,
                "transcript": [{"who": w, "text": t} for w, t in self.transcript]}


class CallServer:
    def __init__(self) -> None:
        self.calls: dict[str, Call] = {}
        self.app = web.Application()
        self.app.add_routes([
            web.get("/", self.health), web.get("/health", self.health),
            web.post("/twiml", self.twiml), web.get("/media", self.media),
            web.post("/status", self.status),
            web.post("/calls", self.create_call), web.get("/calls/{id}", self.get_call),
        ])
        self._runner: web.AppRunner | None = None

    # -- lifecycle -----------------------------------------------------------------

    async def start(self, port: int) -> None:
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, "0.0.0.0", port).start()
        log.info("Call server listening on :%d (public %s)", port, settings.calls_public_url or "-")

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()

    def _public(self, path: str) -> str:
        return f"{settings.calls_public_url}{path}"

    # -- Twilio-facing -------------------------------------------------------------

    async def health(self, _: web.Request) -> web.Response:
        return web.Response(text="ok\n")

    async def _verified_call(self, request: web.Request) -> Call:
        form = {k: v for k, v in (await request.post()).items()}
        url = self._public(request.path_qs)
        if not twilio.valid_signature(url, form, request.headers.get("X-Twilio-Signature")):
            raise web.HTTPForbidden(text="bad Twilio signature")
        call = self.calls.get(request.query.get("call", ""))
        if call is None:
            raise web.HTTPNotFound(text="unknown call")
        return call

    async def twiml(self, request: web.Request) -> web.Response:
        call = await self._verified_call(request)
        ws_url = self._public("/media").replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        xml = ('<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
               f'<Stream url={quoteattr(ws_url)}><Parameter name="call" value={quoteattr(call.id)}/>'
               '</Stream></Connect></Response>')
        return web.Response(text=xml, content_type="text/xml")

    async def status(self, request: web.Request) -> web.Response:
        call = await self._verified_call(request)
        form = await request.post()
        st = form.get("CallStatus", "")
        if st == "in-progress":
            call.status, call.answered_at = "in_progress", time.time()
        elif st in FINAL:
            call.finish(st)
        return web.Response(text="")

    async def media(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(request)
        call: Call | None = None
        stream_sid = None
        # Twilio sends "connected" then "start"; the start carries our <Parameter>.
        async for msg in ws:
            if msg.type != web.WSMsgType.TEXT:
                break
            data = json.loads(msg.data)
            if data.get("event") == "start":
                start = data["start"]
                stream_sid = start["streamSid"]
                call = self.calls.get(start.get("customParameters", {}).get("call", ""))
                break
        if call is None or stream_sid is None:
            await ws.close()
            return ws
        call.status, call.answered_at = "in_progress", call.answered_at or time.time()

        async def on_end(reason: str) -> None:
            call.end_reason = reason
            if call.call_sid:
                try:
                    await twilio.hang_up(call.call_sid)
                except Exception as e:  # the call may already be over
                    log.debug("hang_up: %s", e)
            call.finish("completed")

        bridge = Bridge(call.name, call.brief, call.language, on_end=on_end)
        call.transcript = bridge.transcript
        try:
            await bridge.run(ws, stream_sid)
        except Exception as e:
            log.exception("bridge failed")
            call.finish("failed", f"{type(e).__name__}: {e}")
        finally:
            if not ws.closed:
                await ws.close()
        return ws

    # -- internal API --------------------------------------------------------------

    def _check_secret(self, request: web.Request) -> None:
        given = request.headers.get("X-Jarvis-Secret", "")
        if not hmac.compare_digest(given, settings.calls_secret):
            raise web.HTTPUnauthorized(text="bad secret")

    async def create_call(self, request: web.Request) -> web.Response:
        self._check_secret(request)
        body = await request.json()
        call = Call(id=uuid.uuid4().hex, to=body["to"], name=body.get("name") or body["to"],
                    brief=body["brief"], language=body.get("language") or "English")
        self.calls[call.id] = call
        try:
            call.call_sid = await twilio.place_call(
                call.to, self._public(f"/twiml?call={call.id}"), self._public(f"/status?call={call.id}"))
        except Exception as e:
            call.finish("failed", str(e))
        self._prune()
        return web.json_response({"id": call.id, "status": call.status, "error": call.error})

    async def get_call(self, request: web.Request) -> web.Response:
        self._check_secret(request)
        call = self.calls.get(request.match_info["id"])
        if call is None:
            raise web.HTTPNotFound(text="unknown call")
        wait = min(float(request.query.get("wait", "0")), 60)
        if wait and not call.done.is_set():
            try:
                await asyncio.wait_for(call.done.wait(), wait)
            except asyncio.TimeoutError:
                pass
        return web.json_response(call.to_json())

    def _prune(self, keep_seconds: float = 6 * 3600) -> None:
        cutoff = time.time() - keep_seconds
        for cid in [c for c, call in self.calls.items() if call.ended_at and call.ended_at < cutoff]:
            del self.calls[cid]


server = CallServer()
