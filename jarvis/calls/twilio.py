"""Twilio REST (place a call) and webhook signature validation. No SDK, just httpx."""

from __future__ import annotations

import base64
import hashlib
import hmac

import httpx

from ..config import settings

API = "https://api.twilio.com/2010-04-01"


async def place_call(to: str, twiml_url: str, status_url: str, ring_seconds: int = 30) -> str:
    """Start an outbound call. Returns the Twilio CallSid."""
    data = [
        ("To", to),
        ("From", settings.twilio_from),
        ("Url", twiml_url),
        ("Method", "POST"),
        ("StatusCallback", status_url),
        ("StatusCallbackMethod", "POST"),
        ("Timeout", str(ring_seconds)),
    ]
    for event in ("answered", "completed"):
        data.append(("StatusCallbackEvent", event))
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{API}/Accounts/{settings.twilio_sid}/Calls.json",
            data=data, auth=(settings.twilio_sid, settings.twilio_token),
        )
    if r.status_code >= 300:
        try:
            msg = r.json().get("message", r.text)
        except ValueError:
            msg = r.text
        raise RuntimeError(f"Twilio refused the call ({r.status_code}): {msg}")
    return r.json()["sid"]


async def hang_up(call_sid: str) -> None:
    async with httpx.AsyncClient(timeout=30) as client:
        await client.post(
            f"{API}/Accounts/{settings.twilio_sid}/Calls/{call_sid}.json",
            data={"Status": "completed"}, auth=(settings.twilio_sid, settings.twilio_token),
        )


def valid_signature(url: str, form: dict[str, str], signature: str | None) -> bool:
    """Check X-Twilio-Signature: base64(HMAC-SHA1(auth_token, url + sorted(key+value)))."""
    if not signature or not settings.twilio_token:
        return False
    payload = url + "".join(k + form[k] for k in sorted(form))
    digest = hmac.new(settings.twilio_token.encode(), payload.encode(), hashlib.sha1).digest()
    return hmac.compare_digest(base64.b64encode(digest).decode(), signature)
