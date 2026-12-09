"""eClass (Moodle) deadlines via the calendar export URL."""

from __future__ import annotations

import asyncio
import datetime as dt
from typing import Any

import icalendar

from ..config import settings
from ..net import http
from .base import Tool, ToolContext, schema


def _as_datetime(value) -> dt.datetime:
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)
    return dt.datetime.combine(value, dt.time(23, 59), tzinfo=dt.timezone.utc)


async def upcoming(args: dict[str, Any], ctx: ToolContext) -> str:
    if not settings.eclass_ical_url:
        return "ECLASS_ICAL_URL is not set. In eClass: Calendar > Export calendar > copy the URL into .env."
    days = int(args.get("days", 14))
    r = await http().get(settings.eclass_ical_url, timeout=30, follow_redirects=True)
    r.raise_for_status()
    # Parsing a big calendar is CPU work; keep it off the event loop.
    return await asyncio.to_thread(_format_upcoming, r.content, days)


def _format_upcoming(ical: bytes, days: int) -> str:
    cal = icalendar.Calendar.from_ical(ical)
    now = dt.datetime.now(dt.timezone.utc)
    horizon = now + dt.timedelta(days=days)
    rows = []
    for ev in cal.walk("VEVENT"):
        start = ev.get("DTSTART")
        if start is None:
            continue
        when = _as_datetime(start.dt)
        if now - dt.timedelta(hours=12) <= when <= horizon:
            local = when.astimezone().strftime("%a %b %d %H:%M")
            course = str(ev.get("CATEGORIES", "") or "").strip()
            rows.append((when, f"{local}  {ev.get('SUMMARY', '')}" + (f"  [{course}]" if course else "")))
    rows.sort()
    return "\n".join(r for _, r in rows) or f"Nothing due in the next {days} days."


TOOLS = [
    Tool("eclass_upcoming",
         "List upcoming eClass (University of Alberta Moodle) deadlines and events from the user's calendar.",
         schema({"days": {"type": "integer", "description": "How many days ahead. Default 14."}}),
         upcoming),
]
