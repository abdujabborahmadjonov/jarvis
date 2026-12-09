"""Run only the call server: `python -m jarvis.calls` (for a separate web host)."""

from __future__ import annotations

import asyncio
import logging

from ..config import settings
from .server import server


async def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    missing = settings.calls_missing()
    if missing:
        raise SystemExit("Calls are not configured; set " + ", ".join(missing))
    await server.start(settings.calls_port)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(_main())
