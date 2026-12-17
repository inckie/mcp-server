"""A small Agent Client Protocol client: JSON-RPC 2.0 over a subprocess's stdio, one JSON object per line."""
from __future__ import annotations

import json
import subprocess
import threading
from collections import deque
from typing import Any, Callable

Handler = Callable[[dict[str, Any]], Any]


class ACPError(Exception):
    """A JSON-RPC error, either received from the agent or raised by a handler to answer one."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class ACPClient:
    def __init__(
        self,
        command: list[str],
        cwd: str,
        env: dict[str, str] | None = None,
        on_notification: Callable[[str, dict[str, Any]], None] | None = None,
        handlers: dict[str, Handler] | None = None,
        on_exit: Callable[[int | None], None] | None = None,
        name: str = "acp",
    ) -> None:
        self._command = command
        self._cwd = cwd
        self._env = env
        self._on_notification = on_notification
        self._handlers = handlers or {}
        self._on_exit = on_exit
        self._name = name
        self._proc: subprocess.Popen | None = None
        self._write_lock = threading.Lock()
        self._lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, tuple[threading.Event, list[Any]]] = {}
        self._stderr: deque[str] = deque(maxlen=200)
        self._closed = False

    # ---- lifecycle ----------------------------------------------------------
    def start(self) -> None:
        self._proc = subprocess.Popen(
            self._command,
            cwd=self._cwd,
            env=self._env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        threading.Thread(target=self._read_loop, name=f"{self._name}-reader", daemon=True).start()
        threading.Thread(target=self._drain_stderr, name=f"{self._name}-stderr", daemon=True).start()

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stderr_tail(self, lines: int = 20) -> str:
        return "".join(list(self._stderr)[-lines:]).strip()

    def close(self, grace: float = 3.0) -> None:
        self._closed = True
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(grace)
            except subprocess.TimeoutExpired:
                proc.kill()

    # ---- sending --------------------------------------------------------------
    def _write(self, message: dict[str, Any]) -> None:
        line = json.dumps(message, ensure_ascii=False) + "\n"
        with self._write_lock:
            try:
                assert self._proc is not None and self._proc.stdin is not None
                self._proc.stdin.write(line)
                self._proc.stdin.flush()
            except (OSError, ValueError, AssertionError) as exc:
                raise ACPError(-32000, f"agent process is not running ({exc})") from exc

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float | None = 60.0) -> Any:
        """Send a request and wait for its result. Raises ACPError on a JSON-RPC error, timeout or exit."""
        slot: tuple[threading.Event, list[Any]] = (threading.Event(), [])
        with self._lock:
            rid = self._next_id
            self._next_id += 1
            self._pending[rid] = slot
        try:
            self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
            if not slot[0].wait(timeout):
                raise ACPError(-32001, f"{method} timed out after {timeout} s")
        finally:
            with self._lock:
                self._pending.pop(rid, None)
        response = slot[1][0]
        if "error" in response:
            err = response["error"] or {}
            raise ACPError(int(err.get("code", -32000)), str(err.get("message", "error")), err.get("data"))
        return response.get("result")

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params or {}})

    # ---- receiving ------------------------------------------------------------
    def _drain_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        try:
            for line in self._proc.stderr:
                self._stderr.append(line)
        except (OSError, ValueError):
            pass

    def _read_loop(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue  # stray non-protocol output
                if isinstance(msg, dict):
                    self._dispatch(msg)
        except (OSError, ValueError):
            pass
        finally:
            code = proc.poll()
            if code is None:
                try:
                    code = proc.wait(2)
                except subprocess.TimeoutExpired:
                    code = None
            gone = {"error": {"code": -32000, "message": f"agent process exited (code {code})"}}
            with self._lock:
                for event, box in self._pending.values():
                    box.append(gone)
                    event.set()
            if self._on_exit:
                try:
                    self._on_exit(code)
                except Exception:  # noqa: BLE001
                    pass

    def _dispatch(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        if method is None:  # a response to one of our requests
            with self._lock:
                slot = self._pending.get(msg.get("id"))
            if slot is not None:
                slot[1].append(msg)
                slot[0].set()
            return
        params = msg.get("params") or {}
        if "id" in msg:  # agent -> client request: answer on its own thread so a slow human can't stall reading
            threading.Thread(
                target=self._answer, args=(msg["id"], method, params), name=f"{self._name}-{method}", daemon=True
            ).start()
        elif self._on_notification:
            try:
                self._on_notification(method, params)
            except Exception:  # noqa: BLE001
                pass

    def _answer(self, rid: Any, method: str, params: dict[str, Any]) -> None:
        handler = self._handlers.get(method)
        if handler is None:
            reply: dict[str, Any] = {"error": {"code": -32601, "message": f"Method not found: {method}"}}
        else:
            try:
                reply = {"result": handler(params)}
            except ACPError as err:
                reply = {"error": {"code": err.code, "message": err.message}}
            except Exception as exc:  # noqa: BLE001
                reply = {"error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"}}
        try:
            self._write({"jsonrpc": "2.0", "id": rid, **reply})
        except ACPError:
            pass
