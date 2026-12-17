from mcp_host import cli


def test_cli_serve_starts_stdio_server(monkeypatch) -> None:
    calls: list[str] = []

    class FakeServer:
        def __init__(self, host):
            calls.append("init")

        def serve_forever(self) -> None:
            calls.append("serve")

    monkeypatch.setattr(cli, "load_external_mcp_servers", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "StdioMCPServer", FakeServer)

    result = cli.main(["serve"])

    assert result == 0
    assert calls == ["init", "serve"]


def test_cli_serve_http_starts_http_server(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []

    class FakeStdioServer:
        def __init__(self, host):
            calls.append(("stdio", "init"))

    class FakeHttpServer:
        def __init__(self, mcp_server, host: str, port: int, path: str, **kwargs):
            calls.append(("http", f"init:{host}:{port}:{path}"))

        def serve_forever(self) -> None:
            calls.append(("http", "serve"))

    monkeypatch.setattr(cli, "load_external_mcp_servers", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "StdioMCPServer", FakeStdioServer)
    monkeypatch.setattr(cli, "HttpMCPServer", FakeHttpServer)

    result = cli.main(["serve-http", "--host", "0.0.0.0", "--port", "9000", "--path", "/rpc"])

    assert result == 0
    assert calls == [
        ("stdio", "init"),
        ("http", "init:0.0.0.0:9000:/rpc"),
        ("http", "serve"),
    ]


