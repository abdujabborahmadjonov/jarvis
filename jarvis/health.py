"""Tiny HTTP health endpoint for hosts that insist on a listening port.

Jarvis polls Telegram and needs no web server. Some platforms still expect
something on $PORT, so when PORT is set we answer GET / and /health with 200.
"""

from __future__ import annotations

import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger(__name__)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        body = b"ok\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_HEAD = do_GET

    def log_message(self, *args) -> None:  # keep health-check pings out of the logs
        pass


def start(port: int) -> None:
    server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    threading.Thread(target=server.serve_forever, name="health", daemon=True).start()
    log.info("Health endpoint listening on :%d", port)
