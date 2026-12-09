"""Pick the right Telegram send method for a file and make images photo-friendly.

Images are resized/converted with macOS's built-in `sips`, so no extra Python dependency is
needed. Without `sips` (not a Mac) images are sent as-is when they fit Telegram's photo limits.
All functions here are blocking: call them through asyncio.to_thread.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

PHOTO_MAX_BYTES = 10 * 1024 * 1024  # Telegram's send_photo limit
PHOTO_MAX_SIDE = 2560               # Telegram never shows photos bigger than this, so don't upload more
PHOTO_MAX_SUM = 10_000              # width + height limit for send_photo
PHOTO_MAX_RATIO = 20                # aspect-ratio limit for send_photo
JPEG_QUALITY = "85"                 # keeps screenshot text crisp at a fraction of the size

PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
CONVERT_EXTS = {".heic", ".heif", ".tif", ".tiff", ".bmp"}  # shown as photos after converting to JPEG
VIDEO_EXTS = {".mp4", ".m4v", ".mov"}
ANIMATION_EXTS = {".gif"}
AUDIO_EXTS = {".mp3", ".m4a"}  # the formats Telegram's audio player accepts


def kind(path: Path) -> str:
    """'photo', 'video', 'animation', 'audio' or 'document'."""
    ext = path.suffix.lower()
    if ext in PHOTO_EXTS or ext in CONVERT_EXTS:
        return "photo"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in ANIMATION_EXTS:
        return "animation"
    if ext in AUDIO_EXTS:
        return "audio"
    return "document"


def _sips(*args: str) -> subprocess.CompletedProcess | None:
    exe = shutil.which("sips")
    if not exe:
        return None
    try:
        return subprocess.run([exe, *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("sips failed: %s", e)
        return None


def _dimensions(path: Path) -> tuple[int, int] | None:
    res = _sips("-g", "pixelWidth", "-g", "pixelHeight", str(path))
    if not res or res.returncode != 0:
        return None
    w = re.search(r"pixelWidth:\s*(\d+)", res.stdout)
    h = re.search(r"pixelHeight:\s*(\d+)", res.stdout)
    return (int(w.group(1)), int(h.group(1))) if w and h else None


def prepare_photo(data: bytes, suffix: str = ".jpg") -> bytes | None:
    """Image bytes ready for send_photo, shrunk/converted to JPEG when needed.

    Returns None when the image should go as a document instead (extreme aspect ratio,
    unconvertible format, or still too big).
    """
    suffix = suffix.lower() or ".jpg"
    needs_convert = suffix in CONVERT_EXTS
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"in{suffix}"
        src.write_bytes(data)
        dims = _dimensions(src)
        if dims is None:  # no sips, or it can't read the file: send unchanged if it plausibly fits
            return None if needs_convert or len(data) > PHOTO_MAX_BYTES else data
        w, h = dims
        if min(w, h) == 0 or max(w, h) / min(w, h) > PHOTO_MAX_RATIO:
            return None
        too_big = max(w, h) > PHOTO_MAX_SIDE or len(data) > PHOTO_MAX_BYTES
        if not (too_big or needs_convert):
            return data
        out = Path(tmp) / "out.jpg"
        args = ["-s", "format", "jpeg", "-s", "formatOptions", JPEG_QUALITY]
        if max(w, h) > PHOTO_MAX_SIDE:
            args += ["-Z", str(PHOTO_MAX_SIDE)]  # longest side -> 2560 px, aspect kept
        res = _sips(*args, str(src), "--out", str(out))
        if not res or res.returncode != 0 or not out.exists():
            fits = not needs_convert and len(data) <= PHOTO_MAX_BYTES and w + h <= PHOTO_MAX_SUM
            return data if fits else None
        shrunk = out.read_bytes()
        return shrunk if len(shrunk) <= PHOTO_MAX_BYTES else None
