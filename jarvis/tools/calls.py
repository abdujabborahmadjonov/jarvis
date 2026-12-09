"""Phone calls on the user's behalf, plus the contact book they dial from."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from ..calls import contacts
from ..config import settings
from .base import Tool, ToolContext, schema


def _not_configured() -> str | None:
    missing = settings.calls_missing()
    if missing:
        return ("Calling is not set up on this host. Missing: " + ", ".join(missing) +
                ". The user has to add these in .env (or the host's variables).")
    return None


async def call_contact(args: dict[str, Any], ctx: ToolContext) -> str:
    if msg := _not_configured():
        return msg
    hit = contacts.resolve(args["contact"])
    if hit is None:
        known = ", ".join(contacts.load()) or "none saved"
        return (f"I don't have a number for '{args['contact']}'. Known contacts: {known}. "
                "Ask the user for the number (with country code) and save it with add_contact.")
    name, number = hit
    language = args.get("language") or "English"
    headers = {"X-Jarvis-Secret": settings.calls_secret}
    async with httpx.AsyncClient(base_url=settings.calls_server_url, headers=headers, timeout=70) as client:
        try:
            r = await client.post("/calls", json={"to": number, "name": name,
                                                 "brief": args["purpose"], "language": language})
            r.raise_for_status()
        except httpx.HTTPError as e:
            return f"Could not reach the call server at {settings.calls_server_url}: {e}"
        call = r.json()
        if call.get("error"):
            return f"The call to {name} could not be placed: {call['error']}"
        await ctx.progress(f"📞 Calling {name} ({number})…")
        deadline = asyncio.get_running_loop().time() + (settings.calls_max_minutes + 2) * 60
        while asyncio.get_running_loop().time() < deadline:
            r = await client.get(f"/calls/{call['id']}", params={"wait": 55})
            data = r.json()
            if data["status"] in ("completed", "failed", "no-answer", "busy", "canceled"):
                break
            if data["status"] == "in_progress":
                await ctx.progress(f"📞 On the call with {name} ({data['seconds']}s)…")
        else:
            return f"The call to {name} is taking too long; I stopped waiting for it."
    return _report(data)


def _report(d: dict[str, Any]) -> str:
    head = f"Call to {d['name']} ({d['to']}): {d['status'].replace('-', ' ')}"
    if d.get("seconds"):
        head += f", {d['seconds'] // 60}m{d['seconds'] % 60:02d}s"
    if d.get("end_reason"):
        head += f". Ended: {d['end_reason']}"
    if d.get("error"):
        head += f". Error: {d['error']}"
    lines = [f"{t['who']}: {t['text']}" for t in d.get("transcript", []) if t["text"]]
    body = "\n".join(lines) if lines else "(no conversation recorded)"
    return f"{head}\n\nTranscript:\n{body}\n\nSummarize the outcome for the user in a few lines."


async def add_contact(args: dict[str, Any], ctx: ToolContext) -> str:
    number = contacts.normalize_number(args["phone"])
    if not number:
        return "That doesn't look like a full phone number. Use the international form, e.g. +998901234567."
    book = contacts.load()
    book[args["name"].strip()] = number
    contacts.save(book)
    return f"Saved {args['name'].strip()} → {number}."


async def list_contacts(args: dict[str, Any], ctx: ToolContext) -> str:
    book = contacts.load()
    if not book:
        return "No contacts saved yet."
    return "\n".join(f"{n}: {num}" for n, num in sorted(book.items()))


TOOLS = [
    Tool("call_contact",
         "Place a real phone call to a contact and have a spoken conversation on the user's behalf, "
         "then return the transcript. Jarvis always introduces itself as the user's AI assistant on the "
         "call. Use for things like asking a question, passing on a message, or confirming plans. "
         "Calls are in English unless the user asks for another language (the voice quality is best in "
         "English). Before calling, make sure you know exactly what the user wants said or asked.",
         schema({"contact": {"type": "string",
                             "description": "Contact name as saved (e.g. 'Dad') or a phone number with country code."},
                 "purpose": {"type": "string",
                             "description": "What to accomplish on the call, in detail: what to say, what to ask, "
                                            "what counts as done. Written as instructions to the caller."},
                 "language": {"type": "string",
                              "description": "Language to speak, e.g. 'English' or 'Uzbek'. Default English."}},
                ["contact", "purpose"]),
         call_contact, needs_approval=True,
         summarize=lambda a: f"call {a['contact']}: {a['purpose'][:120]}"),
    Tool("add_contact",
         "Save or update a phone number in the contact book, so the user can later say 'call <name>'.",
         schema({"name": {"type": "string"}, "phone": {"type": "string",
                 "description": "Full number with country code, e.g. +15875551234."}}, ["name", "phone"]),
         add_contact),
    Tool("list_contacts", "List saved contacts and their numbers.", schema({}), list_contacts),
]
