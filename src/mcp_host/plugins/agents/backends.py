"""Agent backends: how to launch each ACP agent, wire our hooks into it and read its hook payloads."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp_host.plugins.agents.acp_client import ACPClient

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

    def write_skills(self, state_dir: Path, skills: list[dict[str, str]]) -> None:
        """Make skills (dicts with plugin, summary, skill) known to the agent. Default: nothing to do
        (Claude Code reads the MCP server's instructions)."""

    def probe_command(self, tmp_dir: Path) -> list[str]:
        """Command for a throwaway session that only reads the agent's config options."""
        return self.base_command()

    def session_params(self, cwd: str, mcp_url: str, token: str, state_dir: Path, extra_dirs: list[str]) -> dict[str, Any]:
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

    def session_params(self, cwd: str, mcp_url: str, token: str, state_dir: Path, extra_dirs: list[str]) -> dict[str, Any]:
        params = super().session_params(cwd, mcp_url, token, state_dir, extra_dirs)
        options: dict[str, Any] = {
            "extraArgs": {"settings": str(state_dir / "settings.json")},
            "additionalDirectories": list(extra_dirs),
        }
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

    def probe_command(self, tmp_dir: Path) -> list[str]:
        return self.base_command() + ["acp", "--gemini-dir", str(tmp_dir / "gemini"), "--app-data-dir", "agy"]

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

    def write_skills(self, state_dir: Path, skills: list[dict[str, str]]) -> None:
        """agy loads `<gemini-dir>/config/skills/<name>/SKILL.md` at session start and ignores MCP
        instructions, so ours are written as mcp-host-* skills; stale ones are removed."""
        from mcp_host.plugins.agents import skills as agent_skills

        root = state_dir / "gemini" / "config" / "skills"
        root.mkdir(parents=True, exist_ok=True)
        wanted = {agent_skills.skill_slug(s["plugin"]): s for s in skills}
        for old in root.glob("mcp-host-*"):
            if old.name not in wanted and old.is_dir():
                shutil.rmtree(old, ignore_errors=True)
        for slug, skill in wanted.items():
            folder = root / slug
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "SKILL.md").write_text(agent_skills.skill_md(skill), encoding="utf-8")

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


# ---- session options (model, thinking level, ...) discovered over ACP ----------------------------

PROBE_TIMEOUT_SEC = 60.0


def selectable_options(config_options: Any) -> list[dict[str, Any]]:
    """The ACP config options worth choosing up front: model and thinking/effort level, not the mode
    (our approval mode covers permissions). Keeps the generic select shape for the UI."""
    result: list[dict[str, Any]] = []
    for opt in config_options if isinstance(config_options, list) else []:
        if not isinstance(opt, dict) or not opt.get("id") or not isinstance(opt.get("options"), list):
            continue
        oid, category = str(opt["id"]).lower(), str(opt.get("category") or "").lower()
        if oid == "mode" or category == "mode":
            continue
        if category in ("model", "thought_level") or oid == "model" or "effort" in oid or "thought" in oid:
            result.append({
                "id": str(opt["id"]), "name": str(opt.get("name") or opt["id"]),
                "description": str(opt.get("description") or ""), "category": str(opt.get("category") or ""),
                "type": str(opt.get("type") or "select"), "currentValue": opt.get("currentValue"),
                "options": [
                    {"value": o.get("value"), "name": str(o.get("name") or o.get("value")), "description": str(o.get("description") or "")}
                    for o in opt["options"] if isinstance(o, dict) and "value" in o
                ],
            })
    return result


def probe_config_options(backend: Backend, timeout: float = PROBE_TIMEOUT_SEC) -> list[dict[str, Any]]:
    """Start the backend's ACP agent in a temp folder, read the configOptions of a new session, stop it."""
    tmp = Path(tempfile.mkdtemp(prefix="agents-probe-"))
    client: ACPClient | None = None
    deadline = time.time() + timeout
    try:
        client = ACPClient(backend.probe_command(tmp), cwd=str(tmp), env=dict(os.environ), name=f"probe-{backend.id}")
        client.start()
        client.request("initialize", {
            "protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
            "clientInfo": {"name": "mcp-host-agents", "version": "1"},
        }, timeout=max(deadline - time.time(), 1.0))
        result = client.request("session/new", {"cwd": str(tmp), "mcpServers": []}, timeout=max(deadline - time.time(), 1.0)) or {}
        return list(result.get("configOptions") or [])
    finally:
        if client is not None:
            client.close(2.0)
        shutil.rmtree(tmp, ignore_errors=True)


def default_backends() -> dict[str, Backend]:
    return {b.id: b for b in (ClaudeBackend(), AntigravityBackend())}
