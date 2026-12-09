"""Offline tests for the phone-call feature (no Twilio, no Deepgram, no network)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.update({
    "ANTHROPIC_API_KEY": "test", "TELEGRAM_BOT_TOKEN": "t", "DEEPGRAM_API_KEY": "dg",
    "TWILIO_ACCOUNT_SID": "ACtest", "TWILIO_AUTH_TOKEN": "twsecret", "TWILIO_FROM_NUMBER": "+15870000000",
    "CALLS_PUBLIC_URL": "https://calls.example.test", "CALLS_SECRET": "s3cret",
    "JARVIS_DATA_DIR": tempfile.mkdtemp(), "JARVIS_USER_NAME": "Abdujabbor",
})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from jarvis.calls import contacts, twilio  # noqa: E402
from jarvis.calls.bridge import Bridge, agent_settings  # noqa: E402
from jarvis.calls.server import CallServer  # noqa: E402
from jarvis.tools import all_tools  # noqa: E402


def sign(url: str, form: dict[str, str]) -> str:
    payload = url + "".join(k + form[k] for k in sorted(form))
    return base64.b64encode(hmac.new(b"twsecret", payload.encode(), hashlib.sha1).digest()).decode()


class Contacts(unittest.TestCase):
    def test_normalize_and_resolve(self):
        self.assertEqual(contacts.normalize_number("+1 (587) 555-1234"), "+15875551234")
        self.assertEqual(contacts.normalize_number("998 90 123 45 67"), "+998901234567")
        self.assertIsNone(contacts.normalize_number("call me"))
        contacts.save({"Dad": "+998901234567", "Dana": "+15875550000"})
        self.assertEqual(contacts.resolve("dad"), ("Dad", "+998901234567"))
        self.assertEqual(contacts.resolve("+998901234567"), ("Dad", "+998901234567"))
        self.assertIsNone(contacts.resolve("da"))  # ambiguous: Dad and Dana
        self.assertEqual(contacts.resolve("+15875559999"), ("+15875559999", "+15875559999"))


class Signature(unittest.TestCase):
    def test_valid_and_tampered(self):
        url = "https://calls.example.test/twiml?call=abc"
        form = {"CallSid": "CA1", "From": "+1"}
        self.assertTrue(twilio.valid_signature(url, form, sign(url, form)))
        self.assertFalse(twilio.valid_signature(url, {**form, "From": "+2"}, sign(url, form)))
        self.assertFalse(twilio.valid_signature(url, form, None))


class Settings(unittest.TestCase):
    def test_agent_settings(self):
        s = agent_settings("Dad", "Ask if he is free on Sunday.", "English")
        self.assertEqual(s["audio"]["input"], {"encoding": "mulaw", "sample_rate": 8000})
        self.assertEqual(s["agent"]["think"]["provider"]["type"], "anthropic")
        self.assertIn("Abdujabbor's AI assistant", s["agent"]["greeting"])
        self.assertIn("introduce yourself honestly as an AI", s["agent"]["think"]["prompt"])
        self.assertEqual(s["agent"]["think"]["functions"][0]["name"], "end_call")
        uz = agent_settings("Dad", "x", "Uzbek")
        self.assertEqual(uz["agent"]["listen"]["provider"]["model"], "flux-general-multi")

    def test_tools_registered(self):
        names = {t.name for t in all_tools()}
        self.assertTrue({"call_contact", "add_contact", "list_contacts"} <= names)
        self.assertTrue(next(t for t in all_tools() if t.name == "call_contact").requires_approval({}))


class FakeSocket:
    """Stands in for both the Twilio and the Deepgram WebSocket: records what we send."""
    def __init__(self):
        self.sent: list = []
    async def send_json(self, d): self.sent.append(d)
    async def send_bytes(self, b): self.sent.append(b)


class BridgeEvents(unittest.IsolatedAsyncioTestCase):
    async def test_transcript_bargein_and_end_call(self):
        ended = []
        b = Bridge("Dad", "say hi", "English", on_end=None)
        b._twilio, b._agent, b.stream_sid = FakeSocket(), FakeSocket(), "MZ1"
        await b.handle_agent_event({"type": "ConversationText", "role": "assistant", "content": "Hi, this is Jarvis."})
        await b.handle_agent_event({"type": "ConversationText", "role": "user", "content": "Hello Jarvis."})
        await b.handle_agent_event({"type": "UserStartedSpeaking"})
        await b.handle_agent_event({"type": "FunctionCallRequest", "functions": [
            {"id": "f1", "name": "end_call", "arguments": json.dumps({"reason": "done"}), "client_side": True}]})
        self.assertEqual(b.transcript, [("Jarvis", "Hi, this is Jarvis."), ("Dad", "Hello Jarvis.")])
        self.assertIn({"event": "clear", "streamSid": "MZ1"}, b._twilio.sent)
        resp = b._agent.sent[-1]
        self.assertEqual((resp["type"], resp["id"], resp["name"]), ("FunctionCallResponse", "f1", "end_call"))
        self.assertEqual(b.end_reason, "done")
        self.assertFalse(b._stop.is_set())  # hang-up is delayed so the goodbye can play


class ServerApi(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.srv = CallServer()
        self.client = TestClient(TestServer(self.srv.app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def test_full_flow(self):
        # 1. internal API places the call (Twilio REST mocked)
        with mock.patch("jarvis.calls.server.twilio.place_call", mock.AsyncMock(return_value="CA123")) as pc:
            r = await self.client.post("/calls", json={"to": "+998901234567", "name": "Dad", "brief": "Ask about Sunday."},
                                       headers={"X-Jarvis-Secret": "s3cret"})
        self.assertEqual(r.status, 200)
        call_id = (await r.json())["id"]
        self.assertEqual(pc.call_args.args[1], f"https://calls.example.test/twiml?call={call_id}")
        # wrong secret is refused
        self.assertEqual((await self.client.post("/calls", json={}, headers={"X-Jarvis-Secret": "nope"})).status, 401)

        # 2. Twilio fetches TwiML (signed) and gets a <Connect><Stream>
        path = f"/twiml?call={call_id}"
        form = {"CallSid": "CA123", "CallStatus": "in-progress"}
        r = await self.client.post(path, data=form, headers={"X-Twilio-Signature": sign("https://calls.example.test" + path, form)})
        self.assertEqual(r.status, 200)
        xml = await r.text()
        self.assertIn('<Stream url="wss://calls.example.test/media">', xml)
        self.assertIn(f'<Parameter name="call" value="{call_id}"/>', xml)
        # unsigned request is refused
        self.assertEqual((await self.client.post(path, data=form)).status, 403)

        # 3. status callback finishes the call; long-poll returns at once
        path = f"/status?call={call_id}"
        form = {"CallSid": "CA123", "CallStatus": "no-answer"}
        r = await self.client.post(path, data=form, headers={"X-Twilio-Signature": sign("https://calls.example.test" + path, form)})
        self.assertEqual(r.status, 200)
        r = await self.client.get(f"/calls/{call_id}", params={"wait": 5}, headers={"X-Jarvis-Secret": "s3cret"})
        data = await r.json()
        self.assertEqual(data["status"], "no-answer")

    async def test_media_unknown_call_is_closed(self):
        ws = await self.client.ws_connect("/media")
        await ws.send_json({"event": "connected"})
        await ws.send_json({"event": "start", "start": {"streamSid": "MZ9", "customParameters": {"call": "nope"}}})
        msg = await ws.receive()
        self.assertEqual(msg.type, web.WSMsgType.CLOSE)


if __name__ == "__main__":
    unittest.main()
