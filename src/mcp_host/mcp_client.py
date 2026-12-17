from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin


class ExternalToolHandler:
    def __init__(self, client: Any, tool_name: str, schema: dict[str, Any], doc: str) -> None:
        self.client = client
        self.tool_name = tool_name
        self.__mcp_schema__ = schema
        self.__doc__ = doc

    def __call__(self, **kwargs: Any) -> Any:
        return self.client.call("tools/call", {"name": self.tool_name, "arguments": kwargs})


class McpStdioClient:
    def __init__(self, command: str, args: list[str] | None = None, env: dict[str, str] | None = None) -> None:
        self.command = command
        self.args = args or []
        self.env = env
        self.proc: subprocess.Popen[bytes] | None = None
        self._request_id = 0
        self.lock = threading.Lock()
        self.response_queues: dict[int, queue.Queue[dict[str, Any]]] = {}
        self.thread: threading.Thread | None = None
        self.running = False
        self.on_notification: Callable[[str, dict[str, Any] | None], None] | None = None

    def start(self) -> None:
        run_env = os.environ.copy()
        if self.env:
            run_env.update(self.env)
        
        self.proc = subprocess.Popen(
            [self.command] + self.args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=run_env,
        )
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.running = False
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
                self.proc.wait()

    def _run(self) -> None:
        try:
            while self.running and self.proc and self.proc.stdout:
                try:
                    msg = self._read_message(self.proc.stdout)
                    if msg is None:
                        break
                    if isinstance(msg, dict):
                        msg_id = msg.get("id")
                        if msg_id is not None:
                            with self.lock:
                                q = self.response_queues.get(msg_id)
                            if q is not None:
                                q.put(msg)
                        elif "method" in msg:
                            if self.on_notification:
                                try:
                                    self.on_notification(msg["method"], msg.get("params"))
                                except Exception:
                                    pass
                except Exception:
                    break
        finally:
            self.running = False
            with self.lock:
                for q in self.response_queues.values():
                    q.put({"error": "Subprocess disconnected"})

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.running or not self.proc or not self.proc.stdin:
            raise RuntimeError("Subprocess not running")

        with self.lock:
            self._request_id += 1
            req_id = self._request_id
            q: queue.Queue[dict[str, Any]] = queue.Queue()
            self.response_queues[req_id] = q
            request = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }
            try:
                self._write_message(self.proc.stdin, request)
            except Exception as e:
                self.response_queues.pop(req_id, None)
                raise RuntimeError(f"Failed to write to subprocess stdin: {e}") from e

        try:
            response = q.get(timeout=30)
        except queue.Empty:
            raise TimeoutError(f"Timeout waiting for response to request ID {req_id}")
        finally:
            with self.lock:
                self.response_queues.pop(req_id, None)

        if "error" in response:
            raise RuntimeError(f"Error from server: {response['error']}")
        return response.get("result", {})

    def send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        if not self.proc or not self.proc.stdin:
            raise RuntimeError("Subprocess not running")

        with self.lock:
            request = {
                "jsonrpc": "2.0",
                "method": method,
                "params": params or {},
            }
            try:
                self._write_message(self.proc.stdin, request)
            except Exception as e:
                raise RuntimeError(f"Failed to write notification to subprocess stdin: {e}") from e

    def _read_message(self, stream: Any) -> dict[str, Any] | None:
        content_length = None
        while True:
            line = stream.readline()
            if not line:
                return None
            line_str = line.decode("utf-8").strip()
            if not line_str:
                if content_length is not None:
                    break
                continue
            if content_length is None and line_str.startswith(("{", "[")):
                return json.loads(line_str)
            key, sep, value = line_str.partition(":")
            if sep == ":" and key.strip().lower() == "content-length":
                try:
                    content_length = int(value.strip())
                except ValueError:
                    pass
        if content_length is None:
            return None
        payload = stream.read(content_length)
        if len(payload) != content_length:
            return None
        return json.loads(payload.decode("utf-8"))

    def _write_message(self, stream: Any, message: dict[str, Any]) -> None:
        body = json.dumps(message, separators=(",", ":")).encode("utf-8")
        stream.write(body + b"\n")
        stream.flush()


class McpSseClient:
    def __init__(self, url: str, headers: dict[str, str] | None = None) -> None:
        self.url = url
        self.headers = dict(headers) if headers else {}
        self.post_url: str | None = None
        self.response_queues: dict[int, queue.Queue[dict[str, Any]]] = {}
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.running = False
        self._request_id = 0
        self.on_notification: Callable[[str, dict[str, Any] | None], None] | None = None

    def start(self) -> None:
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        
        start_time = time.time()
        while self.post_url is None:
            if not self.thread.is_alive():
                raise RuntimeError(f"SSE connection to {self.url} failed or closed immediately.")
            if time.time() - start_time > 10:
                self.close()
                raise TimeoutError(f"Timeout waiting for endpoint event from SSE server: {self.url}")
            time.sleep(0.05)

    def close(self) -> None:
        self.running = False

    def _run(self) -> None:
        try:
            req_headers = {**self.headers, "Accept": "text/event-stream"}
            req = urllib.request.Request(self.url, headers=req_headers)
            with urllib.request.urlopen(req) as response:
                current_event = None
                current_data = []
                while self.running:
                    line = response.readline()
                    if not line:
                        break
                    line_str = line.decode("utf-8").strip()
                    if not line_str:
                        if current_data or current_event:
                            self._process_event(current_event, "\n".join(current_data))
                        current_event = None
                        current_data = []
                        continue
                    
                    if line_str.startswith(":"):
                        continue
                    
                    if line_str.startswith("event:"):
                        current_event = line_str[len("event:"):].strip()
                    elif line_str.startswith("data:"):
                        current_data.append(line_str[len("data:"):].strip())
        except Exception:
            pass
        finally:
            self.running = False
            with self.lock:
                for q in self.response_queues.values():
                    q.put({"error": "SSE connection closed"})

    def _process_event(self, event: str | None, data: str) -> None:
        if event == "endpoint":
            self.post_url = urllib.parse.urljoin(self.url, data)
        elif event == "message" or event is None:
            try:
                msg = json.loads(data)
                if isinstance(msg, dict):
                    msg_id = msg.get("id")
                    if msg_id is not None:
                        with self.lock:
                            q = self.response_queues.get(msg_id)
                        if q is not None:
                            q.put(msg)
                    elif "method" in msg:
                        if self.on_notification:
                            try:
                                self.on_notification(msg["method"], msg.get("params"))
                            except Exception:
                                pass
            except Exception:
                pass

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.running or self.post_url is None:
            raise RuntimeError("SSE client not initialized or connected")

        with self.lock:
            self._request_id += 1
            req_id = self._request_id
            q = queue.Queue()
            self.response_queues[req_id] = q

        request_body = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {},
        }
        
        try:
            req_data = json.dumps(request_body, separators=(",", ":")).encode("utf-8")
            req = urllib.request.Request(
                self.post_url,
                data=req_data,
                headers={"Content-Type": "application/json", **self.headers},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
        except Exception as e:
            with self.lock:
                self.response_queues.pop(req_id, None)
            raise RuntimeError(f"Failed to send POST request to {self.post_url}: {e}") from e

        try:
            response = q.get(timeout=30)
        except queue.Empty:
            raise TimeoutError(f"Timeout waiting for response to request ID {req_id}")
        finally:
            with self.lock:
                self.response_queues.pop(req_id, None)

        if "error" in response:
            raise RuntimeError(f"Error from SSE server: {response['error']}")
        return response.get("result", {})

    def send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        if self.post_url is None:
            raise RuntimeError("SSE client not initialized or connected")

        request_body = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params or {},
        }
        req_data = json.dumps(request_body, separators=(",", ":")).encode("utf-8")
        req = urllib.request.Request(
            self.post_url,
            data=req_data,
            headers={"Content-Type": "application/json", **self.headers},
            method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
        except Exception as e:
            raise RuntimeError(f"Failed to send notification POST to {self.post_url}: {e}") from e


class McpHttpClient:
    def __init__(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        password: str | None = None,
        auth_url: str | None = None,
    ) -> None:
        self.url = url
        self.headers = dict(headers) if headers else {}
        self.password = password
        if auth_url:
            self.auth_url = auth_url
        else:
            parts = urllib.parse.urlsplit(url)
            self.auth_url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, "/api/auth/verify", "", ""))
        self._token: str | None = None
        self._auth_lock = threading.Lock()
        self._request_id = 0

    def start(self) -> None:
        if self.password:
            self._authenticate()

    def close(self) -> None:
        pass

    def _authenticate(self) -> str:
        with self._auth_lock:
            req_data = json.dumps({"password": self.password}, separators=(",", ":")).encode("utf-8")
            req = urllib.request.Request(
                self.auth_url,
                data=req_data,
                headers={"Content-Type": "application/json", **self.headers},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                detail = ""
                try:
                    detail = e.read().decode("utf-8")
                except Exception:
                    pass
                raise RuntimeError(
                    f"Authentication failed at {self.auth_url} (HTTP {e.code}): {detail or e.reason}"
                ) from e
            except Exception as e:
                raise RuntimeError(f"Failed to authenticate at {self.auth_url}: {e}") from e

            token = body.get("token") if isinstance(body, dict) else None
            if not body.get("success") or not token:
                raise RuntimeError(f"Authentication rejected at {self.auth_url}: {body}")
            self._token = str(token)
            return self._token

    def _build_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", **self.headers}
        if self._token and "X-FluentOS-Auth" not in headers:
            headers["X-FluentOS-Auth"] = self._token
        return headers

    def _post_json(self, payload: dict[str, Any], timeout: int) -> bytes:
        if self.password and not self._token:
            self._authenticate()

        req_data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        for attempt in range(2):
            req = urllib.request.Request(
                self.url,
                data=req_data,
                headers=self._build_headers(),
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return resp.read()
            except urllib.error.HTTPError as e:
                if e.code == 401 and self.password and attempt == 0:
                    self._authenticate()
                    continue
                raise
        raise RuntimeError("Unreachable")

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._request_id += 1
        req_id = self._request_id
        request_body = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {},
        }
        try:
            raw = self._post_json(request_body, timeout=30)
            response = json.loads(raw.decode("utf-8"))
            if "error" in response:
                raise RuntimeError(f"Error from HTTP server: {response['error']}")
            return response.get("result", {})
        except Exception as e:
            raise RuntimeError(f"Failed to call HTTP server: {e}") from e

    def send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        request_body = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params or {},
        }
        try:
            self._post_json(request_body, timeout=10)
        except Exception as e:
            raise RuntimeError(f"Failed to send notification: {e}") from e


class ExternalMcpPlugin(Plugin):
    def __init__(self, name: str, client: Any, tools: list[dict[str, Any]], instructions: str = "") -> None:
        self.name = name
        self.description = f"External MCP Server: {name}"
        self.skill = instructions.strip() if isinstance(instructions, str) else ""  # the server's own usage guidance
        self.client = client
        self.tools = tools
        self._host: MCPHost | None = None

    def register(self, host: MCPHost) -> None:
        self._host = host
        for tool in self.tools:
            tool_name = tool["name"]
            description = tool.get("description", "")
            input_schema = tool.get("inputSchema", {"type": "object", "properties": {}})
            
            handler = ExternalToolHandler(self.client, tool_name, input_schema, description)
            host.register_capability(self.name, tool_name, handler)

        if hasattr(self.client, "on_notification"):
            self.client.on_notification = self._handle_notification

    def _handle_notification(self, method: str, params: dict[str, Any] | None) -> None:
        if method == "notifications/tools/list_changed" and self._host is not None:
            threading.Thread(target=self._update_tools, daemon=True).start()

    def _update_tools(self) -> None:
        try:
            tools_res = self.client.call("tools/list")
            tools = tools_res.get("tools", [])
        except Exception:
            return
        if self._host is None:
            return
        self.tools = tools
        new_caps: dict[str, Any] = {}
        for tool in tools:
            tool_name = tool["name"]
            description = tool.get("description", "")
            input_schema = tool.get("inputSchema", {"type": "object", "properties": {}})
            new_caps[tool_name] = ExternalToolHandler(self.client, tool_name, input_schema, description)
        self._host.update_plugin_capabilities(self.name, new_caps)

    def close(self) -> None:
        if hasattr(self.client, "on_notification"):
            self.client.on_notification = None
        if hasattr(self.client, "close"):
            try:
                self.client.close()
            except Exception:
                pass



def retry_connect_server(host: MCPHost, name: str, config: dict[str, Any]) -> bool:
    client = None
    try:
        if "command" in config:
            client = McpStdioClient(
                command=config["command"],
                args=config.get("args"),
                env=config.get("env"),
            )
        elif "url" in config:
            url = config["url"]
            headers = config.get("headers")
            if not isinstance(headers, dict):
                headers = None
            password = config.get("password")
            auth_url = config.get("authUrl") or config.get("auth_url")
            if "sse" in url.lower():
                client = McpSseClient(url, headers=headers)
            else:
                client = McpHttpClient(url, headers=headers, password=password, auth_url=auth_url)
        else:
            return False

        client.start()
        init_result = client.call(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "mcp-host-client", "version": "0.1.0"},
            },
        )
        instructions = init_result.get("instructions", "") if isinstance(init_result, dict) else ""
        client.send_notification("notifications/initialized")
        
        tools_res = client.call("tools/list")
        tools = tools_res.get("tools", [])
        
        plugin = ExternalMcpPlugin(name, client, tools, instructions)
        host.register_plugin(plugin)
        host.remove_broken_plugin(name)
        return True
    except Exception as e:
        print(f"Warning: Failed to connect to external MCP server '{name}': {e}", file=sys.stderr)
        if client:
            try:
                client.close()
            except Exception:
                pass
        return False


def load_external_mcp_servers(host: MCPHost, config_path: str, async_connect: bool = False) -> None:
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
    except Exception as e:
        print(f"Warning: Failed to read MCP config file '{config_path}': {e}", file=sys.stderr)
        return

    mcp_servers = config.get("mcpServers", {})
    generation = host.get_rescan_generation()
    for name, srv_config in mcp_servers.items():
        if async_connect:
            host.record_pending_plugin(name, srv_config)
            
            def connect_in_background(
                n: str = name,
                c: dict[str, Any] = srv_config,
                gen: int = generation,
            ) -> None:
                if host.get_rescan_generation() != gen:
                    return
                success = retry_connect_server(host, n, c)
                if host.get_rescan_generation() != gen:
                    if success:
                        host.remove_plugin(n, notify=False)
                    return
                host.remove_pending_plugin(n)
                if not success:
                    host.record_broken_plugin(n, c)
                    
            threading.Thread(target=connect_in_background, daemon=True).start()
        else:
            host.record_broken_plugin(name, srv_config)
            retry_connect_server(host, name, srv_config)
