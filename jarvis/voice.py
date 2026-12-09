"""Speech to text and text to speech through Deepgram's REST API."""

from __future__ import annotations

import httpx

from .config import settings
from .net import http

STT_URL = "https://api.deepgram.com/v1/listen"
TTS_URL = "https://api.deepgram.com/v1/speak"
TTS_CHAR_LIMIT = 2000  # Deepgram returns 413 above this
TIMEOUT = httpx.Timeout(120, connect=10)


def available() -> bool:
    return bool(settings.deepgram_key)


def _headers(content_type: str) -> dict[str, str]:
    return {"Authorization": f"Token {settings.deepgram_key}", "Content-Type": content_type}


async def transcribe(audio: bytes, mime: str = "audio/ogg") -> str:
    """Turn a voice note (Telegram sends OGG Opus) into text."""
    params = {"model": settings.deepgram_stt_model, "language": settings.deepgram_language, "smart_format": "true"}
    r = await http().post(STT_URL, params=params, headers=_headers(mime), content=audio, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    try:
        return data["results"]["channels"][0]["alternatives"][0]["transcript"].strip()
    except (KeyError, IndexError):
        return ""


async def speak(text: str) -> bytes:
    """Turn text into an OGG Opus voice note."""
    text = text.strip()
    if len(text) > TTS_CHAR_LIMIT:
        text = text[: TTS_CHAR_LIMIT - 1].rsplit(" ", 1)[0] + "…"
    params = {"model": settings.deepgram_voice, "encoding": "opus", "container": "ogg"}
    if settings.deepgram_tts_speed and settings.deepgram_tts_speed != "1":
        params["speed"] = settings.deepgram_tts_speed
    r = await http().post(TTS_URL, params=params, headers=_headers("application/json"), json={"text": text},
                          timeout=TIMEOUT)
    r.raise_for_status()
    return r.content
