"""Settings loaded from .env (see .env.example)."""

from __future__ import annotations

import glob
import os
import shutil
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


def _find_claude_code() -> str | None:
    explicit = os.getenv("CLAUDE_CODE_BIN", "").strip()
    if explicit:
        return os.path.expanduser(explicit)
    found = shutil.which("claude")
    if found:
        return found
    # Claude Code bundled with the Claude desktop app (newest version first).
    bundled = sorted(
        glob.glob(os.path.expanduser(
            "~/Library/Application Support/Claude/claude-code/*/*/claude.app/Contents/MacOS/claude"
        )),
        reverse=True,
    )
    return bundled[0] if bundled else None


@dataclass
class Settings:
    telegram_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    # Optional self-hosted Bot API server (e.g. http://localhost:8081) that lifts the file size limits.
    telegram_api_url: str = os.getenv("TELEGRAM_API_URL", "").strip().rstrip("/")
    allowed_user_ids: set[int] = field(default_factory=lambda: {
        int(x) for x in os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x
    })

    model: str = os.getenv("JARVIS_MODEL", "claude-opus-5-5").strip()
    effort: str = os.getenv("JARVIS_EFFORT", "medium").strip()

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
    claude_code_bin: str | None = field(default_factory=_find_claude_code)
    inbox_dir: Path = _path(os.getenv("JARVIS_INBOX_DIR", ""),
                            "~/Downloads/jarvis_inbox" if IS_MAC else str(data_dir / "inbox"))
    # Optional health endpoint for hosts that require a listening port (set automatically by most PaaS).
    port: int | None = int(os.environ["PORT"]) if os.getenv("PORT", "").strip().isdigit() else None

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
