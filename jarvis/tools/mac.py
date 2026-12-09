"""macOS actions: open apps, take screenshots, show notifications."""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import tempfile
from pathlib import Path
from typing import Any

from ..media import prepare_photo
from .base import Tool, ToolContext, ToolOutput, run_process, schema


async def open_app(args: dict[str, Any], ctx: ToolContext) -> str:
    code, out = await run_process(["open", "-a", args["name"]])
    return f"Opened {args['name']}." if code == 0 else f"Could not open {args['name']}: {out.strip()}"


async def open_url(args: dict[str, Any], ctx: ToolContext) -> str:
    code, out = await run_process(["open", args["url"]])
    return "Opened." if code == 0 else out.strip()


async def screenshot(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    with tempfile.TemporaryDirectory() as tmp:  # cleaned up afterwards (mkdtemp used to leak a dir per shot)
        path = Path(tmp) / "screen.jpg"
        code, out = await run_process(["screencapture", "-x", "-t", "jpg", str(path)])
        if code != 0 or not path.exists():
            return f"Screenshot failed: {out.strip()} (grant Screen Recording permission to the terminal/Python)"
        data = await asyncio.to_thread(path.read_bytes)
    # Retina captures are 5-10 MB; shrink once to Telegram's display size (still readable) so the
    # upload is quick and the copy Claude looks at stays well under the API's image limits.
    data = await asyncio.to_thread(prepare_photo, data, ".jpg") or data
    await ctx.send_photo(data, f"🖥 Screenshot · {dt.datetime.now():%H:%M}")
    return [
        {"type": "text", "text": "Screenshot taken and sent to the user. Here it is:"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                     "data": base64.b64encode(data).decode()}},
    ]


async def notify(args: dict[str, Any], ctx: ToolContext) -> str:
    title = args.get("title", "Jarvis").replace('"', "'")
    text = args["text"].replace('"', "'")
    script = f'display notification "{text}" with title "{title}"'
    code, out = await run_process(["osascript", "-e", script])
    return "Notification shown." if code == 0 else out.strip()


TOOLS = [
    Tool("open_app", "Open a macOS application by name, e.g. Safari, Notes, Spotify.",
         schema({"name": {"type": "string"}}, ["name"]), open_app),
    Tool("open_url", "Open a URL in the default browser.",
         schema({"url": {"type": "string"}}, ["url"]), open_url),
    Tool("screenshot", "Capture the Mac's screen, send it to the user, and look at it yourself.",
         schema({}), screenshot),
    Tool("notify", "Show a macOS notification banner on the Mac.",
         schema({"text": {"type": "string"}, "title": {"type": "string"}}, ["text"]), notify),
]
