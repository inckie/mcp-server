"""Runs Claude Code headless (`claude -p`) with a PreToolUse hook pointed at the approval server."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

HOOK_TIMEOUT_SEC = 600  # Claude Code's own limit for waiting on our HTTP hook
TOKEN_ENV = "MCP_HOST_APPROVAL_TOKEN"


def resolve_claude_command() -> list[str]:
    """The command that starts Claude Code. Override with CLAUDE_CODE_CMD (JSON list or a path)."""
    override = os.environ.get("CLAUDE_CODE_CMD", "").strip()
    if override:
        if override.startswith("["):
            return list(json.loads(override))
        return [override]
    found = shutil.which("claude")
    if not found:
        raise FileNotFoundError(
            "Could not find the 'claude' CLI on PATH. Install it with "
            "'npm install -g @anthropic-ai/claude-code' and run 'claude' once to sign in, "
            "or set CLAUDE_CODE_CMD."
        )
    return [found]


def build_hook_settings(hook_url: str) -> dict[str, Any]:
    """Settings passed with --settings: every tool call goes to our approval endpoint first."""
    return {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "http",
                            "url": hook_url,
                            "timeout": HOOK_TIMEOUT_SEC,
                            "headers": {"X-Approval-Token": f"${TOKEN_ENV}"},
                            "allowedEnvVars": [TOKEN_ENV],
                            # If the approval server is down or times out, block the call.
                            "onFailure": "block",
                        }
                    ],
                }
            ]
        }
    }


@dataclass
class ClaudeTask:
    id: str
    prompt: str
    cwd: str
    token: str
    status: str = "starting"  # starting | running | done | error | cancelled
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    session_id: str = ""
    result: str = ""
    error: str = ""
    cost_usd: float | None = None
    num_turns: int | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    process: subprocess.Popen | None = field(default=None, repr=False)
    done: threading.Event = field(default_factory=threading.Event, repr=False)

    def summary(self, include_events: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "task_id": self.id,
            "status": self.status,
            "cwd": self.cwd,
            "prompt": self.prompt[:500],
            "session_id": self.session_id,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
        }
        if self.status in ("done", "error", "cancelled"):
            out.update(result=self.result, error=self.error, cost_usd=self.cost_usd, num_turns=self.num_turns)
        if include_events:
            out["events"] = self.events[-30:]
        return out


def _short_event(evt: dict[str, Any]) -> dict[str, Any] | None:
    """Keep a compact log line from a stream-json event for the UI."""
    etype = evt.get("type")
    if etype == "assistant":
        parts = []
        for block in (evt.get("message") or {}).get("content") or []:
            if block.get("type") == "text":
                parts.append({"text": block.get("text", "")[:2000]})
            elif block.get("type") == "tool_use":
                parts.append({"tool_use": block.get("name"), "input": json.dumps(block.get("input"))[:500]})
        return {"type": "assistant", "parts": parts} if parts else None
    if etype == "result":
        return {"type": "result", "subtype": evt.get("subtype"), "is_error": evt.get("is_error")}
    if etype == "system" and evt.get("subtype") == "init":
        return {"type": "init", "session_id": evt.get("session_id"), "model": evt.get("model")}
    return None


class ClaudeRunner:
    def __init__(
        self,
        hook_url_for: Callable[[str], str],
        on_task_finished: Callable[[ClaudeTask], None] | None = None,
        command_resolver: Callable[[], list[str]] = resolve_claude_command,
    ) -> None:
        self._hook_url_for = hook_url_for
        self._on_finished = on_task_finished
        self._resolve = command_resolver
        self._tasks: dict[str, ClaudeTask] = {}
        self._lock = threading.RLock()

    def get(self, task_id: str) -> ClaudeTask:
        with self._lock:
            task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"Unknown task_id '{task_id}'")
        return task

    def task_for_token(self, task_id: str, token: str) -> ClaudeTask | None:
        with self._lock:
            task = self._tasks.get(task_id)
        if task and token and task.token == token and task.status in ("starting", "running"):
            return task
        return None

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            tasks = sorted(self._tasks.values(), key=lambda t: t.created_at, reverse=True)
        return [t.summary() for t in tasks]

    def start(
        self,
        prompt: str,
        cwd: str = "",
        model: str = "",
        resume_session_id: str = "",
        max_turns: int = 0,
        append_system_prompt: str = "",
    ) -> ClaudeTask:
        if not prompt.strip():
            raise ValueError("prompt is required")
        workdir = os.path.abspath(cwd or os.getcwd())
        if not os.path.isdir(workdir):
            raise ValueError(f"cwd does not exist: {workdir}")

        task = ClaudeTask(id=uuid.uuid4().hex[:10], prompt=prompt, cwd=workdir, token=uuid.uuid4().hex)
        with self._lock:
            self._tasks[task.id] = task

        settings = build_hook_settings(self._hook_url_for(task.id))
        fd, settings_path = tempfile.mkstemp(prefix="claude-approval-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(settings, fh)

        cmd = self._resolve() + [
            "-p",
            "--output-format", "stream-json",
            "--verbose",
            "--permission-mode", "default",
            "--settings", settings_path,
        ]
        if model:
            cmd += ["--model", model]
        if resume_session_id:
            cmd += ["--resume", resume_session_id]
        if max_turns and max_turns > 0:
            cmd += ["--max-turns", str(max_turns)]
        if append_system_prompt:
            cmd += ["--append-system-prompt", append_system_prompt]

        env = dict(os.environ)
        env[TOKEN_ENV] = task.token

        thread = threading.Thread(
            target=self._run, args=(task, cmd, env, settings_path), name=f"claude-task-{task.id}", daemon=True
        )
        thread.start()
        return task

    def _run(self, task: ClaudeTask, cmd: list[str], env: dict[str, str], settings_path: str) -> None:
        stderr_chunks: list[str] = []
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                cmd,
                cwd=task.cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
            )
            task.process = proc
            if task.status == "starting":
                task.status = "running"

            def _drain_stderr() -> None:
                assert proc.stderr is not None
                for line in proc.stderr:
                    stderr_chunks.append(line)
                    del stderr_chunks[:-50]

            threading.Thread(target=_drain_stderr, daemon=True).start()

            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(task.prompt)
            proc.stdin.close()

            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    evt = json.loads(line)
                except ValueError:
                    continue
                if evt.get("session_id") and not task.session_id:
                    task.session_id = evt["session_id"]
                if evt.get("type") == "result":
                    task.result = evt.get("result") or ""
                    task.cost_usd = evt.get("total_cost_usd")
                    task.num_turns = evt.get("num_turns")
                    if evt.get("is_error"):
                        task.error = task.result or evt.get("subtype", "error")
                short = _short_event(evt)
                if short:
                    task.events.append(short)
                    del task.events[:-200]

            code = proc.wait()
            if task.status != "cancelled":
                if code != 0 and not task.error:
                    task.error = f"claude exited with code {code}: {''.join(stderr_chunks)[-2000:]}"
                task.status = "error" if task.error else "done"
        except Exception as exc:  # noqa: BLE001
            task.error = f"{type(exc).__name__}: {exc}"
            task.status = "error"
        finally:
            task.finished_at = time.time()
            try:
                os.remove(settings_path)
            except OSError:
                pass
            task.done.set()
            if self._on_finished:
                try:
                    self._on_finished(task)
                except Exception:  # noqa: BLE001
                    pass

    def cancel(self, task_id: str) -> ClaudeTask:
        task = self.get(task_id)
        if task.status in ("starting", "running"):
            task.status = "cancelled"
            task.error = "Cancelled"
            if task.process is not None and task.process.poll() is None:
                task.process.terminate()
        return task

    def wait(self, task_id: str, timeout: float) -> ClaudeTask:
        task = self.get(task_id)
        task.done.wait(max(0.0, timeout))
        return task

    def stop_all(self) -> None:
        with self._lock:
            ids = list(self._tasks)
        for tid in ids:
            try:
                self.cancel(tid)
            except KeyError:
                pass
