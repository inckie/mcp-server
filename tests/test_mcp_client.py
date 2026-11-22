import json
import os
import queue
import subprocess
import tempfile
import threading
import time
from typing import Any
import io
import urllib.error
import urllib.request
import pytest

from mcp_host.host import MCPHost
from mcp_host.mcp_client import (
    McpStdioClient,
    McpSseClient,
    McpHttpClient,
    load_external_mcp_servers,
)


class ThreadSafeBytesBuffer:
    def __init__(self) -> None:
        self.buf = b""
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.closed = False

    def write(self, data: bytes) -> None:
        with self.lock:
            self.buf += data
            self.cond.notify_all()

    def flush(self) -> None:
        pass

    def readline(self) -> bytes:
        with self.lock:
            while b"\n" not in self.buf and not self.closed:
                if not self.cond.wait(timeout=2.0):
                    return b""
            if not self.buf and self.closed:
                return b""
            idx = self.buf.find(b"\n")
            if idx != -1:
                line = self.buf[:idx + 1]
                self.buf = self.buf[idx + 1:]
                return line
            else:
                line = self.buf
                self.buf = b""
                return line

    def read(self, n: int) -> bytes:
        with self.lock:
            while len(self.buf) < n and not self.closed:
                if not self.cond.wait(timeout=2.0):
                    return b""
            data = self.buf[:n]
            self.buf = self.buf[n:]
            return data

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self.cond.notify_all()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_mcp_http_client(monkeypatch) -> None:
    calls = []

    class MockResponse:
        def __init__(self, data: bytes):
            self.data = data
        def read(self) -> bytes:
            return self.data
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    def dummy_urlopen(req, timeout=None):
        calls.append(req)
        assert req.get_method() == "POST"
        body = json.loads(req.data.decode("utf-8"))
        assert body["method"] == "tools/list"
        resp = {
            "jsonrpc": "2.0",
            "id": body["id"],
            "result": {"tools": [{"name": "fake_tool", "description": "A fake tool"}]}
        }
        return MockResponse(json.dumps(resp).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", dummy_urlopen)

    client = McpHttpClient("http://localhost:1234/mcp")
    res = client.call("tools/list")
    assert res == {"tools": [{"name": "fake_tool", "description": "A fake tool"}]}
    assert len(calls) == 1


def test_mcp_sse_client(monkeypatch) -> None:
    sse_stream = ThreadSafeBytesBuffer()
    post_calls = []

    class MockPostResponse:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def read(self) -> bytes:
            return b""

    def dummy_urlopen(req, timeout=None):
        if isinstance(req, urllib.request.Request):
            if req.get_method() == "POST":
                post_calls.append(req)
                body = json.loads(req.data.decode("utf-8"))
                msg_id = body.get("id")
                if body["method"] == "initialize":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {"protocolVersion": "2024-11-05"}
                    }
                    sse_stream.write(f"event: message\ndata: {json.dumps(resp)}\n\n".encode("utf-8"))
                elif body["method"] == "tools/list":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {"tools": [{"name": "sse_tool", "description": "SSE tool"}]}
                    }
                    sse_stream.write(f"event: message\ndata: {json.dumps(resp)}\n\n".encode("utf-8"))
                return MockPostResponse()
            
            assert req.get_header("Accept") == "text/event-stream"
        
        return sse_stream

    sse_stream.write(b"event: endpoint\ndata: http://localhost:8000/mcp/messages\n\n")

    monkeypatch.setattr(urllib.request, "urlopen", dummy_urlopen)

    client = McpSseClient("http://localhost:8000/mcp/sse")
    client.start()

    assert client.post_url == "http://localhost:8000/mcp/messages"

    init_res = client.call("initialize", {"protocolVersion": "2024-11-05"})
    assert init_res == {"protocolVersion": "2024-11-05"}

    tools_res = client.call("tools/list")
    assert tools_res == {"tools": [{"name": "sse_tool", "description": "SSE tool"}]}

    client.close()
    sse_stream.close()


def test_mcp_stdio_client(monkeypatch) -> None:
    stdin_buffer = ThreadSafeBytesBuffer()
    stdout_buffer = ThreadSafeBytesBuffer()

    class FakePopen:
        def __init__(self, args, stdin, stdout, stderr, env):
            self.args = args
            self.stdin = stdin_buffer
            self.stdout = stdout_buffer
            self.stderr = stderr
            self.env = env

        def terminate(self):
            pass

        def wait(self, timeout=None):
            pass

    monkeypatch.setattr(subprocess, "Popen", FakePopen)

    client = McpStdioClient("mock-cmd")
    client.start()

    def responder():
        try:
            line = stdin_buffer.readline()
            if not line:
                return
            req = json.loads(line.decode("utf-8"))
            msg_id = req["id"]
            
            resp = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"value": 42}
            }
            resp_bytes = (json.dumps(resp) + "\n").encode("utf-8")
            stdout_buffer.write(resp_bytes)
        except Exception:
            pass

    t = threading.Thread(target=responder)
    t.start()

    res = client.call("some_method", {"param": 1})
    assert res == {"value": 42}
    t.join()
    client.close()
    stdin_buffer.close()
    stdout_buffer.close()


def test_load_external_mcp_servers(monkeypatch) -> None:
    host = MCPHost(version="0.1.0")
    
    class DummyClient:
        def __init__(self, *args, **kwargs):
            pass
        def start(self):
            pass
        def call(self, method, params=None):
            if method == "initialize":
                return {"protocolVersion": "2024-11-05"}
            if method == "tools/list":
                return {"tools": [
                    {
                        "name": "dummy_tool",
                        "description": "A dummy tool",
                        "inputSchema": {"type": "object", "properties": {"val": {"type": "string"}}}
                    }
                ]}
            if method == "tools/call":
                assert params["name"] == "dummy_tool"
                return {"content": [{"type": "text", "text": f"called with {params['arguments']['val']}"}]}
            return {}
        def send_notification(self, method, params=None):
            pass
        def close(self):
            pass

    monkeypatch.setattr("mcp_host.mcp_client.McpHttpClient", DummyClient)

    config_data = {
        "mcpServers": {
            "test-http-srv": {
                "url": "http://localhost:9000"
            }
        }
    }

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(config_data, f)
        config_path = f.name

    try:
        load_external_mcp_servers(host, config_path)
        
        assert "test-http-srv" in host.list_plugins()
        assert host.get_plugin_description("test-http-srv") == "External MCP Server: test-http-srv"
        
        assert host.list_capabilities("test-http-srv") == ["dummy_tool"]
        
        handler = host.get_capability_handler("test-http-srv", "dummy_tool")
        assert handler.__mcp_schema__ == {"type": "object", "properties": {"val": {"type": "string"}}}
        assert handler.__doc__ == "A dummy tool"
        
        res = host.invoke("test-http-srv", "dummy_tool", val="hello")
        assert res == {"content": [{"type": "text", "text": "called with hello"}]}
    finally:
        os.remove(config_path)


def test_mcp_http_client_password_auth_and_reauth(monkeypatch) -> None:
    requests_seen: list[tuple[str, dict[str, str], dict[str, Any]]] = []
    auth_count = 0
    mcp_count = 0

    class MockResponse:
        def __init__(self, data: bytes):
            self.data = data
        def read(self) -> bytes:
            return self.data
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    def dummy_urlopen(req, timeout=None):
        nonlocal auth_count, mcp_count
        body = json.loads(req.data.decode("utf-8"))
        headers = {k.lower(): v for k, v in req.header_items()}
        requests_seen.append((req.full_url, headers, body))

        if req.full_url.endswith("/api/auth/verify"):
            auth_count += 1
            assert body == {"password": "secret-pass"}
            return MockResponse(json.dumps({"success": True, "token": f"tok-{auth_count}"}).encode("utf-8"))

        mcp_count += 1
        if mcp_count == 2:
            # Simulate expired/restarted server token on 2nd MCP request
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"Unauthorized"))

        assert headers.get("x-fluentos-auth") == f"tok-{auth_count}"
        assert headers.get("x-custom") == "abc"
        resp = {
            "jsonrpc": "2.0",
            "id": body["id"],
            "result": {"tools": [{"name": "os.ping"}]},
        }
        return MockResponse(json.dumps(resp).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", dummy_urlopen)

    client = McpHttpClient(
        "http://192.168.1.230:8080/api/mcp",
        headers={"X-Custom": "abc"},
        password="secret-pass",
    )
    client.start()
    assert auth_count == 1

    res1 = client.call("tools/list")
    assert res1 == {"tools": [{"name": "os.ping"}]}
    assert auth_count == 1

    # Second call hits 401 once, automatically re-authenticates, and succeeds with tok-2
    res2 = client.call("tools/list")
    assert res2 == {"tools": [{"name": "os.ping"}]}
    assert auth_count == 2


def test_load_external_mcp_servers_passes_headers_and_password(monkeypatch) -> None:
    captured: dict[str, Any] = {}
    host = MCPHost(version="0.1.0")

    class DummyClient:
        def __init__(self, url, headers=None, password=None, auth_url=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["password"] = password
            captured["auth_url"] = auth_url
        def start(self):
            pass
        def call(self, method, params=None):
            if method == "tools/list":
                return {"tools": []}
            return {}
        def send_notification(self, method, params=None):
            pass
        def close(self):
            pass

    monkeypatch.setattr("mcp_host.mcp_client.McpHttpClient", DummyClient)

    config_data = {
        "mcpServers": {
            "fluentos": {
                "url": "http://192.168.1.230:8080/api/mcp",
                "password": "my-password",
                "headers": {"X-Client": "aggregator"},
            }
        }
    }

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(config_data, f)
        config_path = f.name

    try:
        load_external_mcp_servers(host, config_path)
        assert captured == {
            "url": "http://192.168.1.230:8080/api/mcp",
            "headers": {"X-Client": "aggregator"},
            "password": "my-password",
            "auth_url": None,
        }
    finally:
        os.remove(config_path)
