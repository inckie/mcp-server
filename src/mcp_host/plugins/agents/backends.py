"""Agent backends: how to launch each ACP agent, wire our hooks into it and read its hook payloads."""
from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TOKEN_ENV = "MCP_HOST_APPROVAL_TOKEN"
HOOK_TIMEOUT_SEC = 600  # how long Claude Code waits on our HTTP hook


def build_hook_settings(hook_url: str) -> dict[str, Any]:
    """Claude Code settings (passed with --settings): every tool call goes to our hook endpoint first."""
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
                            # If the host is down or times out, block the call.
                            "onFailure": "block",
                        }
                    ],
                }
            ]
        }
    }
MCP_SERVER_NAME = "host"  # short: agents prefix tool names with it (mcp__host__x, mcp_host_x)
AGY_HOOK_SCRIPT = Path(__file__).with_name("agy_hook.py")


@dataclass
class HookCall:
    tool_name: str
    tool_input: dict[str, Any]
    cwd: str = ""


def _command_from_env(var: str) -> list[str] | None:
    value = os.environ.get(var, "").strip()
    if not value:
        return None
    if value.startswith("["):
        return [str(v) for v in json.loads(value)]
    return [value]


def _forward(path: str | Path) -> str:
    return str(path).replace("\\", "/")


class Backend:
    id = ""
    name = ""
    env_var = ""

    def __init__(self, command: list[str] | None = None) -> None:
        self._command_override = command  # tests and explicit configuration

    def base_command(self) -> list[str]:
        """The executable (plus fixed args) or raise FileNotFoundError with install help."""
        raise NotImplementedError

    def detect(self) -> tuple[bool, str]:
        """(available, human-readable detail) for the UI."""
        try:
            cmd = self.base_command()
        except FileNotFoundError as exc:
            return False, str(exc)
        return True, " ".join(cmd)

    def command(self, state_dir: Path, extra_dirs: list[str]) -> list[str]:
        return self.base_command()

    def env(self, token: str) -> dict[str, str]:
        return {TOKEN_ENV: token}

    def prepare(self, state_dir: Path, hook_url: str, token: str) -> None:
        """Write the per-agent hook configuration under state_dir."""
        state_dir.mkdir(parents=True, exist_ok=True)

    def session_params(self, cwd: str, mcp_url: str, token: str, state_dir: Path, extra_dirs: list[str], model: str) -> dict[str, Any]:
        return {
            "cwd": cwd,
            "mcpServers": [
                {
                    "type": "http",
                    "name": MCP_SERVER_NAME,
                    "url": mcp_url,
                    "headers": [{"name": "Authorization", "value": f"Bearer {token}"}],
                }
            ],
        }

    def parse_hook(self, body: dict[str, Any]) -> HookCall:
        raise NotImplementedError

    def format_hook_response(self, decision: str, reason: str) -> dict[str, Any]:
        raise NotImplementedError


class ClaudeBackend(Backend):
    id = "claude"
    name = "Claude Code"
    env_var = "AGENTS_CLAUDE_ACP_CMD"

    def base_command(self) -> list[str]:
        if self._command_override:
            return list(self._command_override)
        override = _command_from_env(self.env_var)
        if override:
            return override
        found = shutil.which("claude-agent-acp")
        if found:
            return [found]
        npx = shutil.which("npx")
        if npx:
            return [npx, "-y", "@agentclientprotocol/claude-agent-acp"]
        raise FileNotFoundError(
            "Install the adapter with 'npm install -g @agentclientprotocol/claude-agent-acp' "
            f"(and sign in with 'claude' once), or set {self.env_var}."
        )

    def prepare(self, state_dir: Path, hook_url: str, token: str) -> None:
        super().prepare(state_dir, hook_url, token)
        (state_dir / "settings.json").write_text(json.dumps(build_hook_settings(hook_url)), encoding="utf-8")

    def session_params(self, cwd: str, mcp_url: str, token: str, state_dir: Path, extra_dirs: list[str], model: str) -> dict[str, Any]:
        params = super().session_params(cwd, mcp_url, token, state_dir, extra_dirs, model)
        options: dict[str, Any] = {
            "extraArgs": {"settings": str(state_dir / "settings.json")},
            "additionalDirectories": list(extra_dirs),
        }
        if model:
            options["model"] = model
        params["_meta"] = {"claudeCode": {"options": options}}
        return params

    def parse_hook(self, body: dict[str, Any]) -> HookCall:
        tool_input = body.get("tool_input") or {}
        if not isinstance(tool_input, dict):
            tool_input = {"value": tool_input}
        return HookCall(str(body.get("tool_name", "")), tool_input, str(body.get("cwd", "") or ""))

    def format_hook_response(self, decision: str, reason: str) -> dict[str, Any]:
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
                "permissionDecisionReason": reason,
            }
        }


class AntigravityBackend(Backend):
    id = "antigravity"
    name = "Google Antigravity (agy)"
    env_var = "AGENTS_AGY_CMD"

    def base_command(self) -> list[str]:
        if self._command_override:
            return list(self._command_override)
        override = _command_from_env(self.env_var)
        if override:
            return override
        found = shutil.which("agy")
        if found:
            return [found]
        raise FileNotFoundError(f"Could not find the 'agy' CLI on PATH. Install Antigravity or set {self.env_var}.")

    def command(self, state_dir: Path, extra_dirs: list[str]) -> list[str]:
        cmd = self.base_command() + ["acp", "--gemini-dir", str(state_dir / "gemini"), "--app-data-dir", "agy"]
        for d in extra_dirs:
            cmd += ["--add-dir", d]
        return cmd

    def prepare(self, state_dir: Path, hook_url: str, token: str) -> None:
        super().prepare(state_dir, hook_url, token)
        token_file = state_dir / "hook_token.txt"
        token_file.write_text(token, encoding="utf-8")
        python = _forward(sys.executable)
        if " " in python:
            python = f'"{python}"'
        command = f'{python} {_forward(AGY_HOOK_SCRIPT)} {hook_url} {_forward(token_file)}'
        hooks = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": command, "timeout": 30}]}]}}
        config = state_dir / "gemini" / "config"
        config.mkdir(parents=True, exist_ok=True)
        (config / "hooks.json").write_text(json.dumps(hooks, indent=2), encoding="utf-8")

    def parse_hook(self, body: dict[str, Any]) -> HookCall:
        call = body.get("toolCall") or {}
        args = call.get("args") or {}
        if not isinstance(args, dict):
            args = {"value": args}
        cwd = body.get("cwd") or ""
        if not cwd and body.get("workspacePaths"):
            cwd = str(body["workspacePaths"][0])
        return HookCall(str(call.get("name", "")), args, str(cwd))

    def format_hook_response(self, decision: str, reason: str) -> dict[str, Any]:
        # agy_hook.py turns "ask" into agy's "force_ask".
        return {"decision": decision, "reason": reason}


def default_backends() -> dict[str, Backend]:
    return {b.id: b for b in (ClaudeBackend(), AntigravityBackend())}
