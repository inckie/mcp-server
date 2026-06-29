import json
import os
import queue
import subprocess
import tempfile
import threading
import time
from typing import Any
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
            content_length = None
            while True:
                line = stdin_buffer.readline()
                if not line:
                    return
                line_str = line.decode("utf-8").strip()
                if not line_str:
                    break
                key, sep, value = line_str.partition(":")
                if sep == ":" and key.strip().lower() == "content-length":
                    content_length = int(value.strip())
            
            if content_length is None:
                return
            payload = stdin_buffer.read(content_length)
            req = json.loads(payload.decode("utf-8"))
            msg_id = req["id"]
            
            resp = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"value": 42}
            }
            resp_bytes = json.dumps(resp).encode("utf-8")
            stdout_buffer.write(f"Content-Length: {len(resp_bytes)}\r\n\r\n".encode("ascii"))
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
