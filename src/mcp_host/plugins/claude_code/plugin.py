from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin
from mcp_host.plugins.claude_code.approvals import ApprovalBroker
from mcp_host.plugins.claude_code.runner import ClaudeRunner, ClaudeTask, resolve_claude_command
from mcp_host.plugins.claude_code.web_server import ApprovalWeb

_MAX_WAIT_SEC = 25.0  # mcp_http_bridge.py gives up on a request after 30 s


def _default_rules_path() -> Path:
    root = Path(__file__).resolve().parents[4]  # repo root (…/src/mcp_host/plugins/claude_code)
    return root / ".settings" / "claude_approval_rules.json"


class ClaudeCodePlugin(Plugin):
    name = "claude_code"
    description = (
        "Delegate a task to Claude Code (runs `claude -p` on your Claude login). Every tool call Claude "
        "makes goes through a local approval UI with saved allow/deny rules. Superseded by the `agents` plugin."
    )

    def __init__(
        self,
        rules_path: str | Path | None = None,
        approval_timeout: float | None = None,
        command_resolver: Callable[[], list[str]] = resolve_claude_command,
    ) -> None:
        env_rules = os.environ.get("CLAUDE_APPROVAL_RULES")
        self._rules_path = rules_path if rules_path is not None else (env_rules or _default_rules_path())
        timeout = approval_timeout
        if timeout is None:
            timeout = float(os.environ.get("CLAUDE_APPROVAL_TIMEOUT", "300") or 300)
        self.broker = ApprovalBroker(self._rules_path, approval_timeout=timeout)
        self.runner = ClaudeRunner(
            hook_url_for=self._hook_url,
            on_task_finished=self._task_finished,
            command_resolver=command_resolver,
        )
        self.web = ApprovalWeb(
            broker=self.broker,
            state_extras=lambda: {"tasks": self.runner.list()},
            authorize_hook=lambda task_id, token: self.runner.task_for_token(task_id, token) is not None,
            cancel_task=self._cancel,
        )
        self._host: MCPHost | None = None

    def _task_finished(self, task: ClaudeTask) -> None:
        self.broker.cancel_task_requests(task.id)
        self.broker.forget_task(task.id)

    def _cancel(self, task_id: str) -> ClaudeTask:
        self.broker.cancel_task_requests(task_id)
        return self.runner.cancel(task_id)

    @property
    def web_url(self) -> str:
        """URL of the approval UI served by the host, or "" when no web server is running."""
        return (self._host.get_web_url(self.name) if self._host is not None else None) or ""

    def _hook_url(self, task_id: str) -> str:
        return f"{self.web_url}hook/pre_tool_use/{task_id}"

    def close(self) -> None:
        self.runner.stop_all()

    def _task_view(self, task: ClaudeTask) -> dict[str, Any]:
        view = task.summary()
        if task.status in ("starting", "running"):
            view["approval_ui"] = self.web_url
            view["pending_approvals"] = [p for p in self.broker.list_pending() if p["task_id"] == task.id]
            view["hint"] = (
                "Claude is still working. Call claude_code.get_task with this task_id to wait for the result. "
                "Tool calls may be waiting for a human in the approval UI."
            )
        return view

    def register(self, host: MCPHost) -> None:
        self._host = host
        host.register_web_ui(self.name, self.web.handle, title="Claude Code", origin_exempt=("/hook/",))

        def run_task(
            prompt: str,
            cwd: str = "",
            model: str = "",
            resume_session_id: str = "",
            max_turns: int = 0,
            wait_seconds: float = 20.0,
        ) -> dict[str, Any]:
            """Start Claude Code on a task in a working folder and wait up to wait_seconds for the result.

            prompt: Full instructions for Claude, including files, goal and acceptance criteria.
            cwd: Absolute path of the project folder Claude works in. Defaults to the host's folder.
            model: Optional model alias or id, such as "opus" or "sonnet".
            resume_session_id: session_id from an earlier task, to continue that conversation.
            max_turns: Optional cap on agent turns (0 = no cap).
            wait_seconds: How long to block for the result (max 25). If Claude is not done, poll get_task.
            """
            if not self.web_url:
                raise RuntimeError(
                    "Claude Code approvals need the host web dashboard; start the host with serve-http (or serve --web)."
                )
            task = self.runner.start(
                prompt=prompt,
                cwd=cwd,
                model=model,
                resume_session_id=resume_session_id,
                max_turns=max_turns,
            )
            self.runner.wait(task.id, min(max(wait_seconds, 0.0), _MAX_WAIT_SEC))
            return self._task_view(task)

        def get_task(task_id: str, wait_seconds: float = 20.0, include_events: bool = False) -> dict[str, Any]:
            """Get a Claude task's status and result, waiting up to wait_seconds (max 25) for it to finish.

            task_id: The task_id returned by run_task.
            wait_seconds: How long to block if the task is still running.
            include_events: Include Claude's recent messages and tool calls.
            """
            task = self.runner.wait(task_id, min(max(wait_seconds, 0.0), _MAX_WAIT_SEC))
            view = self._task_view(task)
            if include_events:
                view["events"] = task.events[-30:]
            return view

        def list_tasks() -> list[dict[str, Any]]:
            """List Claude tasks started by this host, newest first."""
            return self.runner.list()

        def cancel_task(task_id: str) -> dict[str, Any]:
            """Stop a running Claude task."""
            return self._cancel(task_id).summary()

        def get_approval_ui_url() -> dict[str, Any]:
            """URL of the approval UI where a human approves or denies Claude's tool calls."""
            url = self.web_url
            return {
                "url": url,
                "running": bool(url),
                "error": "" if url else "Web dashboard is not running (start with serve-http, or serve --web).",
                "mode": self.broker.mode,
                "pending": len(self.broker.list_pending()),
            }

        # Deliberately no tool to approve requests or edit rules: the calling agent must not
        # be able to approve its own requests. That only happens in the web UI.
        host.register_capability(self.name, "run_task", run_task)
        host.register_capability(self.name, "get_task", get_task)
        host.register_capability(self.name, "list_tasks", list_tasks)
        host.register_capability(self.name, "cancel_task", cancel_task)
        host.register_capability(self.name, "get_approval_ui_url", get_approval_ui_url)


def get_plugin() -> Plugin:
    return ClaudeCodePlugin()
