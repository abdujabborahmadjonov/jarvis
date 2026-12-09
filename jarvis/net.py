"""One shared HTTP client, so repeated API calls reuse connections instead of redoing TLS each time."""

from __future__ import annotations

import httpx

_client: httpx.AsyncClient | None = None


def http() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10))
    return _client
