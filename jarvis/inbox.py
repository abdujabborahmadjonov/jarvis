"""Helpers for saving incoming files: safe names, no overwrites, human-readable sizes."""

from __future__ import annotations

import re
from pathlib import Path

_UNSAFE = re.compile(r'[\x00-\x1f/\\:*?"<>|]+')


def safe_name(name: str, fallback: str = "file") -> str:
    """Strip directories and characters that are awkward in filenames."""
    name = _UNSAFE.sub("_", Path(name).name).strip(" .")
    return name[:200] or fallback


def reserve_path(directory: Path, name: str) -> Path:
    """Return a new, empty file in `directory` named like `name`.

    If the name is taken, adds " (1)", " (2)", ... before the extension. The file is
    created atomically so two downloads with the same name can't claim the same path.
    """
    directory.mkdir(parents=True, exist_ok=True)
    base = Path(safe_name(name))
    stem, suffix = base.stem, base.suffix
    for i in range(10_000):
        candidate = directory / (f"{stem} ({i}){suffix}" if i else base.name)
        try:
            candidate.touch(exist_ok=False)
            return candidate
        except FileExistsError:
            continue
    raise FileExistsError(f"too many files named {base.name} in {directory}")


def human_size(n: int | float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"
