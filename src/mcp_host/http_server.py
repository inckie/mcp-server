from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, cast

from mcp_host.stdio_server import StdioMCPServer


class HttpMCPServer:
    def __init__(
        self,
        mcp_server: StdioMCPServer,
        host: str = "127.0.0.1",
        port: int = 8000,
        path: str = "/mcp",
    ) -> None:
        if not path.startswith("/"):
            path = f"/{path}"

        self._mcp_server = mcp_server
        self._host = host
        self._port = port
        self._path = path

    def serve_forever(self) -> None:
        handler_cls = self._build_handler()
        httpd = ThreadingHTTPServer((self._host, self._port), cast(Any, handler_cls))
        httpd.serve_forever()

    def handle_json_rpc(self, message: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
        response = self._mcp_server.process_message(message)
        if response is None:
            return HTTPStatus.NO_CONTENT, None
        return HTTPStatus.OK, response

    def _build_handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:  # noqa: N802
                if self.path != server._path:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return

                content_length_raw = self.headers.get("Content-Length")
                if content_length_raw is None:
                    self.send_error(HTTPStatus.LENGTH_REQUIRED)
                    return

                try:
                    content_length = int(content_length_raw)
                except ValueError:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid Content-Length")
                    return

                payload = self.rfile.read(content_length)
                try:
                    message = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid JSON")
                    return

                if not isinstance(message, dict):
                    self.send_error(HTTPStatus.BAD_REQUEST, "JSON body must be an object")
                    return

                status, response = server.handle_json_rpc(message)
                if response is None:
                    self.send_response(status)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                body = json.dumps(response).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/health":
                    body = b"ok"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)

            def log_message(self, format: str, *args: Any) -> None:
                # Keep logs quiet in tool integrations.
                return

        return Handler


