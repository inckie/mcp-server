"""A small request/response wrapper over http.server, shared by the host and plugin web UIs."""
from __future__ import annotations

import json
from collections.abc import Iterable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import Any
from urllib.parse import parse_qs, urlparse

MAX_BODY_BYTES = 10 * 1024 * 1024


class WebRequest:
    """One HTTP request routed to the dashboard or to a plugin.

    `path` is relative to the mount point: a plugin mounted at /plugins/agent_chat
    sees /plugins/agent_chat/api/channels as path "/api/channels". `mount` is the
    mount point itself ("" for the host's own routes), so a handler can build links.
    """

    def __init__(self, handler: BaseHTTPRequestHandler, method: str, path: str | None = None, mount: str = "") -> None:
        parsed = urlparse(handler.path)
        self.handler = handler
        self.method = method
        self.full_path = parsed.path
        self.path = parsed.path if path is None else path
        self.mount = mount
        self.query: dict[str, list[str]] = parse_qs(parsed.query)
        self.headers = handler.headers
        self._state = {"responded": False}  # shared with re-rooted copies (see at())
        self._body: bytes | None = None

    @property
    def responded(self) -> bool:
        return self._state["responded"]

    @responded.setter
    def responded(self, value: bool) -> None:
        self._state["responded"] = value

    def at(self, mount: str, path: str) -> "WebRequest":
        """The same request, re-rooted under a mount point."""
        sub = WebRequest.__new__(WebRequest)
        sub.__dict__.update(self.__dict__)
        sub.mount = mount
        sub.path = path
        return sub

    # ---- reading ----------------------------------------------------------

    def arg(self, name: str, default: str = "") -> str:
        values = self.query.get(name)
        return values[0] if values else default

    def body(self) -> bytes:
        if self._body is None:
            raw_len = self.headers.get("Content-Length")
            length = int(raw_len) if raw_len else 0
            if length < 0:
                raise ValueError("Invalid Content-Length")
            if length > MAX_BODY_BYTES:
                raise ValueError("Request body too large.")
            self._body = self.handler.rfile.read(length) if length else b""
        return self._body

    def json(self) -> dict[str, Any]:
        raw = self.body()
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data

    def same_origin(self) -> bool:
        """False for a browser request sent from another site (an Origin that isn't this server)."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        return urlparse(origin).netloc.lower() == (self.headers.get("Host") or "").lower()

    # ---- writing ----------------------------------------------------------

    def send(
        self,
        status: int,
        body: bytes | str,
        content_type: str = "text/plain; charset=utf-8",
        headers: dict[str, str] | None = None,
    ) -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        h = self.handler
        h.send_response(status)
        h.send_header("Content-Type", content_type)
        h.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            h.send_header(k, v)
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        if self.method != "HEAD":
            h.wfile.write(data)
        self.responded = True

    def send_json(self, status: int, data: Any) -> None:
        self.send(status, json.dumps(data), "application/json; charset=utf-8")

    def send_html(self, html: str, status: int = HTTPStatus.OK) -> None:
        self.send(status, html, "text/html; charset=utf-8")

    def not_found(self) -> None:
        self.send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def redirect(self, location: str) -> None:
        self.send(HTTPStatus.FOUND, "", headers={"Location": location})

    def stream_events(self, events: Iterable[str | None]) -> None:
        """Serve a text/event-stream. Each item is a raw SSE chunk ("data: ...\\n\\n");
        None sends a keep-alive comment. Returns when the iterable ends or the client leaves."""
        h = self.handler
        h.send_response(HTTPStatus.OK)
        h.send_header("Content-Type", "text/event-stream")
        h.send_header("Cache-Control", "no-cache")
        h.send_header("Connection", "keep-alive")
        h.end_headers()
        self.responded = True
        h.close_connection = True
        try:
            for chunk in events:
                h.wfile.write((chunk if chunk is not None else ": keep-alive\n\n").encode("utf-8"))
                h.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
