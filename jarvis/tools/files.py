"""Read files and send them to the user.

Filesystem work runs in a thread (asyncio.to_thread) so a big file or a slow disk
never stalls the bot while it is talking to Telegram.
"""

from __future__ import annotations

import asyncio
import base64
import mimetypes
import tempfile
from pathlib import Path
from typing import Any

from ..config import settings
from ..inbox import human_size
from .base import Tool, ToolContext, ToolOutput, clip, run_process, schema

# What Claude can look at directly.
CLAUDE_IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
CLAUDE_IMAGE_MAX = 3_750_000  # raw bytes; ~5 MB once base64-encoded, the API's per-image limit
CLAUDE_PDF_MAX = 15 * 1024 * 1024
TEXT_FULL_READ = 2 * 1024 * 1024  # bigger text files are read head + tail only
TEXT_SLICE = 10_000  # characters kept from each end, same as clip()


def _resolve(p: str) -> Path:
    return Path(p).expanduser().resolve()


def _mime(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def _looks_binary(path: Path) -> bool:
    with path.open("rb") as f:
        return b"\0" in f.read(8192)


def _read_text(path: Path, size: int) -> str:
    if size <= TEXT_FULL_READ:
        return clip(path.read_text(errors="replace"))
    # Don't pull a multi-GB log into memory just to keep its two ends.
    with path.open("rb") as f:
        head = f.read(TEXT_SLICE * 4)
        f.seek(-TEXT_SLICE * 4, 2)
        tail = f.read()
    head_text = head.decode(errors="replace")[:TEXT_SLICE]
    tail_text = tail.decode(errors="replace")[-TEXT_SLICE:]
    return f"{head_text}\n\n… [file is {human_size(size)}; middle cut] …\n\n{tail_text}"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


async def _image_for_claude(path: Path, mime: str, size: int) -> tuple[bytes, str] | None:
    """Image bytes Claude accepts. Converts HEIC/TIFF/etc. and shrinks big images with macOS `sips`."""
    if mime in CLAUDE_IMAGE_TYPES and size <= CLAUDE_IMAGE_MAX:
        return await asyncio.to_thread(path.read_bytes), mime
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "image.jpg"
        code, _ = await run_process(
            ["sips", "-s", "format", "jpeg", "-s", "formatOptions", "80", "-Z", "2048", str(path), "--out", str(out)],
            timeout=60,
        )
        if code != 0 or not out.exists():
            return None
        data = await asyncio.to_thread(out.read_bytes)
    return (data, "image/jpeg") if len(data) <= CLAUDE_IMAGE_MAX else None


async def read_file(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    path = _resolve(args["path"])
    if not await asyncio.to_thread(path.is_file):
        return f"Not a file: {path}"
    size = (await asyncio.to_thread(path.stat)).st_size
    mime = _mime(path)
    label = f"{path.name} ({mime}, {human_size(size)})"
    try:
        if mime.startswith("image/"):
            image = await _image_for_claude(path, mime, size)
            if image:
                data, media_type = image
                return [
                    {"type": "text", "text": f"Image {label}:"},
                    {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": _b64(data)}},
                ]
            return f"Image {label} could not be converted for viewing."
        if mime == "application/pdf":
            if size > CLAUDE_PDF_MAX:
                return (f"PDF {label} is too large to view directly (limit {human_size(CLAUDE_PDF_MAX)}). "
                        "Try extracting text with run_shell, e.g. `pdftotext` or `mdls`.")
            data = await asyncio.to_thread(path.read_bytes)
            return [
                {"type": "text", "text": f"PDF {label}:"},
                {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": _b64(data)}},
            ]
        if await asyncio.to_thread(_looks_binary, path):
            return (f"{label} is a binary file, not text. Inspect it with run_shell "
                    "(e.g. `file`, `mdls`, `ffprobe`, `unzip -l`) or send it to the user with send_file.")
        return await asyncio.to_thread(_read_text, path, size)
    except Exception as e:
        return f"Could not read {path}: {e}"


def _list_dir(path: Path) -> str:
    entries = sorted(((p.is_dir(), p.name) for p in path.iterdir()), key=lambda e: (not e[0], e[1].lower()))
    lines = [f"{'d ' if is_dir else '  '}{name}" for is_dir, name in entries[:300]]
    if len(entries) > 300:
        lines.append(f"... {len(entries) - 300} more")
    return "\n".join(lines) or "(empty)"


async def list_dir(args: dict[str, Any], ctx: ToolContext) -> str:
    path = _resolve(args.get("path") or "~")
    if not await asyncio.to_thread(path.is_dir):
        return f"Not a directory: {path}"
    return await asyncio.to_thread(_list_dir, path)


async def send_file(args: dict[str, Any], ctx: ToolContext) -> str:
    path = _resolve(args["path"])
    if not await asyncio.to_thread(path.is_file):
        return f"Not a file: {path}"
    size = (await asyncio.to_thread(path.stat)).st_size
    if size == 0:
        return f"{path.name} is empty; Telegram can't send empty files."
    if size > settings.upload_limit:
        return (f"{path.name} is {human_size(size)}, over the {human_size(settings.upload_limit)} Telegram upload "
                "limit. Offer to compress or split it (e.g. `zip -s 45m`), or set TELEGRAM_API_URL to a local "
                "Bot API server.")
    await ctx.send_file(path, args.get("caption"), bool(args.get("as_document")))
    return f"Sent {path.name} ({human_size(size)}) to the user."


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


async def write_file(args: dict[str, Any], ctx: ToolContext) -> str:
    path = _resolve(args["path"])
    await asyncio.to_thread(_write, path, args["content"])
    return f"Wrote {len(args['content'])} characters to {path}"


def _list_inbox() -> str:
    settings.inbox_dir.mkdir(parents=True, exist_ok=True)
    files = [(p, p.stat()) for p in settings.inbox_dir.iterdir() if not p.name.startswith(".")]
    files.sort(key=lambda f: f[1].st_mtime, reverse=True)
    return "\n".join(f"{p}  ({human_size(st.st_size)})" for p, st in files[:50]) or "Inbox is empty."


async def list_inbox(args: dict[str, Any], ctx: ToolContext) -> str:
    return await asyncio.to_thread(_list_inbox)


TOOLS = [
    Tool("read_file",
         "Read a file. Text files return their contents; images (including HEIC) and PDFs are shown "
         "to you directly so you can see them; other binary files return a short description.",
         schema({"path": {"type": "string"}}, ["path"]), read_file),
    Tool("list_dir", "List a directory. Defaults to the home folder.",
         schema({"path": {"type": "string"}}), list_dir),
    Tool("write_file", "Write text to a file, creating parent folders. Overwrites. Asks the user first.",
         schema({"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
         write_file, needs_approval=True, summarize=lambda a: f"write {a['path']}"),
    Tool("send_file", "Send any file (document, image, audio, video, archive...) from this Mac to the user in the chat. "
         "Images show as inline photos (huge ones are downscaled), videos/GIFs/MP3s play inline; "
         "set as_document to send the original file untouched (e.g. full-resolution images).",
         schema({"path": {"type": "string"},
                 "caption": {"type": "string", "description": "Optional short caption, one line or two."},
                 "as_document": {"type": "boolean"}}, ["path"]), send_file),
    Tool("list_inbox", "List files the user has sent to Jarvis, newest first, with sizes.", schema({}), list_inbox),
]
