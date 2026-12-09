"""Settings loaded from .env (see .env.example)."""

from __future__ import annotations

import os
import secrets
import sys
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
IS_MAC = sys.platform == "darwin"


def _path(value: str, default: str) -> Path:
    return Path(os.path.expanduser(value or default)).resolve()


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}



@dataclass
class Settings:
    telegram_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    # Optional self-hosted Bot API server (e.g. http://localhost:8081) that lifts the file size limits.
    telegram_api_url: str = os.getenv("TELEGRAM_API_URL", "").strip().rstrip("/")
    allowed_user_ids: set[int] = field(default_factory=lambda: {
        int(x) for x in os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x
    })

    model: str = os.getenv("JARVIS_MODEL", "claude-sonnet-5-5").strip()
    effort: str = os.getenv("JARVIS_EFFORT", "max").strip()

    deepgram_key: str = os.getenv("DEEPGRAM_API_KEY", "").strip()
    deepgram_language: str = os.getenv("DEEPGRAM_LANGUAGE", "en").strip()
    deepgram_stt_model: str = os.getenv("DEEPGRAM_STT_MODEL", "nova-3").strip()
    deepgram_voice: str = os.getenv("DEEPGRAM_TTS_VOICE", "aura-2-arcas-en").strip()
    deepgram_tts_speed: str = os.getenv("DEEPGRAM_TTS_SPEED", "1.2").strip()
    voice_replies: bool = _bool(os.getenv("JARVIS_VOICE_REPLIES"), True)

    approval_mode: str = os.getenv("JARVIS_APPROVAL", "ask").strip().lower()

    eclass_ical_url: str = os.getenv("ECLASS_ICAL_URL", "").strip()
    eclass_base_url: str = os.getenv("ECLASS_BASE_URL", "https://eclass.srv.ualberta.ca").strip().rstrip("/")
    eclass_token: str = os.getenv("ECLASS_TOKEN", "").strip()

    # JARVIS_DATA_DIR wins; hosting platforms such as Livops set DATA_DIR to their persistent folder.
    data_dir: Path = _path(os.getenv("JARVIS_DATA_DIR") or os.getenv("DATA_DIR", ""), str(ROOT / "data"))
    # On the Mac these default to the usual home folders; on a server they live under the data dir.
    projects_dir: Path = _path(os.getenv("JARVIS_PROJECTS_DIR", ""),
                               "~/Projects" if IS_MAC else str(data_dir / "projects"))
    inbox_dir: Path = _path(os.getenv("JARVIS_INBOX_DIR", ""),
                            "~/Downloads/jarvis_inbox" if IS_MAC else str(data_dir / "inbox"))
    # Optional health endpoint for hosts that require a listening port (set automatically by most PaaS).
    port: int | None = int(os.environ["PORT"]) if os.getenv("PORT", "").strip().isdigit() else None

    # Who Jarvis speaks for when it introduces itself on a phone call.
    user_name: str = os.getenv("JARVIS_USER_NAME", "my user").strip()

    # --- Phone calls (Twilio + Deepgram Voice Agent) ---
    twilio_sid: str = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    twilio_token: str = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    twilio_from: str = os.getenv("TWILIO_FROM_NUMBER", "").strip()
    # Where Twilio can reach the call server, e.g. https://jarvis-calls.example.com (no trailing slash).
    calls_public_url: str = os.getenv("CALLS_PUBLIC_URL", "").strip().rstrip("/")
    calls_port: int = int(os.getenv("CALLS_PORT") or os.getenv("PORT") or "8765")
    # Where the bot's call tool talks to the call server (same process by default).
    calls_server_url: str = os.getenv("CALLS_SERVER_URL", "").strip().rstrip("/") or f"http://127.0.0.1:{calls_port}"
    # Shared secret between bot and call server. Set it when they run as separate services.
    calls_secret: str = os.getenv("CALLS_SECRET", "").strip() or secrets.token_hex(16)
    calls_think_model: str = os.getenv("CALLS_THINK_MODEL", "claude-sonnet-5").strip()
    calls_listen_model: str = os.getenv("CALLS_LISTEN_MODEL", "flux-general-en").strip()
    calls_speak_model: str = os.getenv("CALLS_SPEAK_MODEL", "flux-alexis-en").strip()
    calls_max_minutes: float = float(os.getenv("CALLS_MAX_MINUTES", "10"))
    calls_goodbye_seconds: float = float(os.getenv("CALLS_GOODBYE_SECONDS", "4"))

    def calls_missing(self) -> list[str]:
        """Names of the settings still needed before Jarvis can place calls."""
        need = {"TWILIO_ACCOUNT_SID": self.twilio_sid, "TWILIO_AUTH_TOKEN": self.twilio_token,
                "TWILIO_FROM_NUMBER": self.twilio_from, "CALLS_PUBLIC_URL": self.calls_public_url,
                "DEEPGRAM_API_KEY": self.deepgram_key}
        return [k for k, v in need.items() if not v]

    @property
    def calls_server_here(self) -> bool:
        """Run the call server inside the bot process: configured, and no external server named."""
        return not self.calls_missing() and not os.getenv("CALLS_SERVER_URL", "").strip()

    # Telegram's cloud Bot API: bots download up to 20 MB and upload up to 50 MB.
    # A local Bot API server allows up to 2000 MB both ways.
    @property
    def download_limit(self) -> int:
        return (2000 if self.telegram_api_url else 20) * 1024 * 1024

    @property
    def upload_limit(self) -> int:
        return (2000 if self.telegram_api_url else 50) * 1024 * 1024


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
