"""Terminal front-end for testing without Telegram. Run:  python -m jarvis.cli"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import sys
from pathlib import Path

from .agent import Agent
from .config import settings


class CliContext:
    def __init__(self) -> None:
        self._reminders: list[asyncio.Task] = []

    async def approve(self, title: str, detail: str) -> bool:
        print(f"\n  Jarvis wants to run {title}:\n    {detail}")
        answer = await asyncio.to_thread(input, "  Allow? [y/N] ")
        return answer.strip().lower() in {"y", "yes"}

    async def send_file(self, path: Path, caption: str | None = None, as_document: bool = False) -> None:
        print(f"  [file] {path}" + (f"  ({caption})" if caption else ""))

    async def send_photo(self, data: bytes, caption: str | None = None) -> None:
        out = settings.data_dir / "last_photo.jpg"
        await asyncio.to_thread(out.write_bytes, data)
        print(f"  [photo] saved to {out}")
        if shutil.which("open"):
            await asyncio.to_thread(subprocess.run, ["open", str(out)], check=False)

    async def progress(self, text: str) -> None:
        print(f"  … {text}")

    def schedule_reminder(self, seconds: float, text: str) -> str:
        async def fire():
            await asyncio.sleep(seconds)
            print(f"\n⏰ Reminder: {text}\nyou> ", end="", flush=True)
        self._reminders.append(asyncio.create_task(fire()))
        return f"Reminder set for {seconds / 60:.0f} minute(s) from now: {text}"


async def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    agent = Agent()
    ctx = CliContext()
    print(f"Jarvis CLI ({settings.model}, effort {settings.effort}). 'quit' to exit, '/new' to reset.\n")
    while True:
        try:
            text = (await asyncio.to_thread(input, "you> ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not text:
            continue
        if text.lower() in {"quit", "exit", "q"}:
            return
        if text == "/new":
            agent.reset("cli")
            print("Fresh conversation.\n")
            continue
        try:
            reply = await agent.run("cli", text, ctx)
        except Exception as e:
            reply = f"Error: {type(e).__name__}: {e}"
        print(f"\njarvis> {reply}\n")
        if "--voice" in sys.argv:
            # In a thread so reminders can still fire while it speaks.
            await asyncio.to_thread(subprocess.run, ["say", reply], check=False)


if __name__ == "__main__":
    asyncio.run(main())
