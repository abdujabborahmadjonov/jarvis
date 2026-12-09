"""Long-term memory: a plain text file in data/, one fact per line."""

from __future__ import annotations

import datetime as dt

from .config import settings

MEMORY_FILE = settings.data_dir / "memory.md"


def load_memory() -> str:
    if not MEMORY_FILE.exists():
        return ""
    lines = [l for l in MEMORY_FILE.read_text().splitlines() if l.strip() and not l.startswith("#")]
    return "\n".join(lines)


def append_memory(fact: str) -> None:
    if not MEMORY_FILE.exists():
        MEMORY_FILE.write_text("# Jarvis long-term memory. One fact per line; # lines are ignored.\n")
    with MEMORY_FILE.open("a") as f:
        f.write(f"- ({dt.date.today().isoformat()}) {fact.strip()}\n")
