"""A tiny phone book stored as JSON in the data directory."""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..config import settings

E164 = re.compile(r"^\+[1-9]\d{6,14}$")


def _file() -> Path:
    return settings.data_dir / "contacts.json"


def load() -> dict[str, str]:
    try:
        return json.loads(_file().read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save(contacts: dict[str, str]) -> None:
    _file().write_text(json.dumps(contacts, indent=2, ensure_ascii=False) + "\n")


def normalize_number(raw: str) -> str | None:
    """Return the number in E.164 (+15551234567) or None if it does not look like one."""
    digits = re.sub(r"[^\d+]", "", raw.strip())
    if digits and not digits.startswith("+"):
        digits = "+" + digits
    return digits if E164.match(digits) else None


def resolve(query: str) -> tuple[str, str] | None:
    """Find a contact by name (case-insensitive, partial) or accept a raw phone number."""
    number = normalize_number(query)
    if number:
        for name, num in load().items():
            if num == number:
                return name, num
        return query.strip(), number
    q = query.strip().casefold()
    contacts = load()
    for name, num in contacts.items():
        if name.casefold() == q:
            return name, num
    hits = [(n, num) for n, num in contacts.items() if q in n.casefold()]
    return hits[0] if len(hits) == 1 else None
