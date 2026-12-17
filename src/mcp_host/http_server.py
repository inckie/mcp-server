from __future__ import annotations

import json
import os
import queue
import threading
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlparse, parse_qs

from mcp_host.stdio_server import StdioMCPServer
from mcp_host.web.request import WebRequest

if TYPE_CHECKING:
    from mcp_host.web.app import HostWebApp


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"


class HttpMCPServer:
    def __init__(
        self,
        mcp_server: StdioMCPServer | None,
        host: str = "127.0.0.1",
        port: int = 8000,
        path: str = "/mcp",
        cors_origin: str | None = None,
        max_body_bytes: int = 10 * 1024 * 1024,
        web_app: "HostWebApp | None" = None,
    ) -> None:
        if not path.startswith("/"):
            path = f"/{path}"

        self._mcp_server = mcp_server
        self._host = host
        self._port = port
        self._path = path
        self._cors_origin = cors_origin
        self._max_body_bytes = max_body_bytes
        self._web_app = web_app
        self._httpd: _Server | None = None
        self._thread: threading.Thread | None = None
        
        self._sessions: dict[str, queue.Queue] = {}
        self._sessions_lock = threading.Lock()
        
        if self._mcp_server is not None:
            self._mcp_server._host.add_on_tools_changed_callback(self._on_tools_changed)

    @property
    def web_app(self) -> "HostWebApp | None":
        return self._web_app

    @property
    def url(self) -> str:
        port = self._httpd.server_address[1] if self._httpd is not None else self._port
        host = "127.0.0.1" if self._host in ("", "0.0.0.0") else self._host
        if ":" in host:
            host = f"[{host}]"
        return f"http://{host}:{port}"

    def _bind(self) -> _Server:
        handler_cls = self._build_handler()
        httpd = _Server((self._host, self._port), cast(Any, handler_cls))
        self._httpd = httpd
        if self._web_app is not None:
            self._web_app.host.set_web_base_url(self.url)
        return httpd

    def start(self) -> str:
        httpd = self._bind()
        self._thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        httpd, self._httpd = self._httpd, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        if self._web_app is not None:
            self._web_app.host.set_web_base_url(None)

    def _delegate(self, handler: BaseHTTPRequestHandler, method: str) -> None:
        if self._web_app is None:
            handler.send_error(HTTPStatus.NOT_FOUND)
            return
        self._web_app.dispatch(WebRequest(handler, method))

    def _on_tools_changed(self) -> None:
        message = {
            "jsonrpc": "2.0",
            "method": "notifications/tools/list_changed"
        }
        with self._sessions_lock:
            for q in self._sessions.values():
                q.put(message)

    def serve_forever(self) -> None:
        httpd = self._bind()
        try:
            httpd.serve_forever()
        finally:
            if self._web_app is not None:
                self._web_app.host.set_web_base_url(None)

    def handle_json_rpc(self, message: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
        assert self._mcp_server is not None
        response = self._mcp_server.process_message(message)
        if response is None:
            return HTTPStatus.NO_CONTENT, None
        return HTTPStatus.OK, response

    def _build_handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:  # noqa: N802
                parsed_url = urlparse(self.path)
                is_legacy = parsed_url.path == server._path
                is_message = parsed_url.path == server._path + "/message"

                if (not is_legacy and not is_message) or server._mcp_server is None:
                    server._delegate(self, "POST")
                    return

                session_id = None
                q = None
                if is_message:
                    query = parse_qs(parsed_url.query)
                    session_ids = query.get("session_id")
                    if not session_ids:
                        self.send_error(HTTPStatus.BAD_REQUEST, "Missing session_id")
                        return
                    session_id = session_ids[0]
                    with server._sessions_lock:
                        if session_id not in server._sessions:
                            self.send_error(HTTPStatus.NOT_FOUND, "Session not found")
                            return
                        q = server._sessions[session_id]

                content_length_raw = self.headers.get("Content-Length")
                if content_length_raw is None:
                    self.send_error(HTTPStatus.LENGTH_REQUIRED)
                    return

                try:
                    content_length = int(content_length_raw)
                except ValueError:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid Content-Length")
                    return

                if content_length < 0:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid Content-Length")
                    return
                if content_length > server._max_body_bytes:
                    self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Payload too large")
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
                
                if is_message:
                    if response is not None and q is not None:
                        q.put(response)
                    self.send_response(HTTPStatus.ACCEPTED)
                    self.send_header("Content-Length", "0")
                    if server._cors_origin is not None:
                        self.send_header("Access-Control-Allow-Origin", server._cors_origin)
                    self.end_headers()
                    return

                if response is None:
                    self.send_response(status)
                    self.send_header("Content-Length", "0")
                    if server._cors_origin is not None:
                        self.send_header("Access-Control-Allow-Origin", server._cors_origin)
                    self.end_headers()
                    return

                body = json.dumps(response).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                if server._cors_origin is not None:
                    self.send_header("Access-Control-Allow-Origin", server._cors_origin)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                parsed_url = urlparse(self.path)
                
                if parsed_url.path == "/health":
                    body = b"ok"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if server._mcp_server is not None and parsed_url.path == server._path + "/sse":
                    session_id = str(uuid.uuid4())
                    q: queue.Queue = queue.Queue()
                    
                    with server._sessions_lock:
                        server._sessions[session_id] = q
                        
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    if server._cors_origin is not None:
                        self.send_header("Access-Control-Allow-Origin", server._cors_origin)
                    self.end_headers()
                    
                    endpoint_uri = f"{server._path}/message?session_id={session_id}"
                    self.wfile.write(f"event: endpoint\ndata: {endpoint_uri}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    
                    try:
                        while True:
                            try:
                                message = q.get(timeout=20)
                            except queue.Empty:
                                self.wfile.write(b": keep-alive\n\n")
                                self.wfile.flush()
                                continue
                            if message is None:
                                break
                            
                            data = json.dumps(message)
                            self.wfile.write(f"event: message\ndata: {data}\n\n".encode("utf-8"))
                            self.wfile.flush()
                    except Exception:
                        pass
                    finally:
                        with server._sessions_lock:
                            server._sessions.pop(session_id, None)
                    return

                if server._web_app is None:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                server._delegate(self, "GET")

            def do_HEAD(self) -> None:  # noqa: N802
                server._delegate(self, "HEAD")

            def do_OPTIONS(self) -> None:  # noqa: N802
                if server._cors_origin is None:
                    self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)
                    return
                self.send_response(HTTPStatus.NO_CONTENT)
                self.send_header("Access-Control-Allow-Origin", server._cors_origin)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                # Keep logs quiet in tool integrations.
                return

        return Handler


