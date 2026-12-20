"""Per-agent access policy: which host tools and folders an agent may use. Pure functions."""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from typing import Any

from mcp_host.plugins.agents.approvals import MODES

READ = "read"
RW = "rw"
DIR_MODES = (READ, RW)

# Claude tools that change files; everything else with a path counts as a read.
_CLAUDE_WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
_WRITE_WORDS = ("write", "edit", "replace", "delete", "move", "create", "remove", "rename")
_READ_WORDS = ("read", "view", "list", "grep", "search", "find", "glob", "cat")
_WRITE_KINDS = frozenset({"edit", "delete", "move"})

# Input keys that hold a path. Others are found by suffix (see _is_path_key).
_PATH_KEYS = frozenset(
    k.lower() for k in ("file_path", "notebook_path", "path", "Path", "AbsolutePath", "DirectoryPath",
                        "SearchPath", "TargetFile", "File")
)
_PATH_SUFFIXES = ("path", "file", "dir")


@dataclass
class DirGrant:
    path: str
    mode: str = READ  # read | rw

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "mode": self.mode}


@dataclass
class AccessPolicy:
    tools: list[str] = field(default_factory=list)  # "plugin.capability" or glob such as "plugin.*"
    dirs: list[DirGrant] = field(default_factory=list)
    approval_mode: str = "ask"
    builtin: bool = True  # the per-agent built-in tools (chat_*, notify_creator)
    self_join: bool = False  # may the agent join and leave channels by itself
    spawn: bool = False  # may the agent start new agents (agent_spawn); children get at most its host tools
    # "plugin.capability" or "plugin.*" -> "allow" | "ask". Most specific wins; unlisted = allow (just granted).
    tool_modes: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tools": list(self.tools),
            "dirs": [d.to_dict() for d in self.dirs],
            "approval_mode": self.approval_mode,
            "builtin": self.builtin,
            "self_join": self.self_join,
            "spawn": self.spawn,
            "tool_modes": dict(self.tool_modes),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AccessPolicy":
        data = data or {}
        policy = cls()
        policy.update(tools=data.get("tools"), dirs=data.get("dirs"), approval_mode=data.get("approval_mode"),
                      builtin=data.get("builtin"), self_join=data.get("self_join"), spawn=data.get("spawn"),
                      tool_modes=data.get("tool_modes"))
        return policy

    def update(self, tools: Any = None, dirs: Any = None, approval_mode: Any = None,
               builtin: Any = None, self_join: Any = None, tool_modes: Any = None, spawn: Any = None) -> None:
        """Replace any of the parts (None = leave alone). Validates before changing anything."""
        new_tools = None if tools is None else normalize_tools(tools)
        new_dirs = None if dirs is None else normalize_dirs(dirs)
        new_modes = None if tool_modes is None else normalize_tool_modes(tool_modes)
        if approval_mode is not None and approval_mode not in MODES:
            raise ValueError(f"approval_mode must be one of {MODES}")
        if new_modes is not None:
            self.tool_modes = new_modes
        if new_tools is not None:
            self.tools = new_tools
        if new_dirs is not None:
            self.dirs = new_dirs
        if approval_mode is not None:
            self.approval_mode = approval_mode
        if builtin is not None:
            self.builtin = bool(builtin)
        if self_join is not None:
            self.self_join = bool(self_join)
        if spawn is not None:
            self.spawn = bool(spawn)

    def tool_granted(self, name: str) -> bool:
        """name is "plugin.capability"."""
        return any(fnmatch.fnmatchcase(name, pattern) for pattern in self.tools)

    def tool_mode(self, name: str) -> str:
        """"allow" or "ask" for a granted host tool; name is "plugin.capability". Most specific entry wins."""
        modes = self.tool_modes
        if name in modes:
            return modes[name]
        plugin = name.split(".", 1)[0]
        if f"{plugin}.*" in modes:
            return modes[f"{plugin}.*"]
        return modes.get("*", "allow")


TOOL_MODES = ("allow", "ask")


def normalize_tool_modes(modes: Any) -> dict[str, str]:
    if not isinstance(modes, dict):
        raise ValueError('tool_modes must be an object of {"plugin.capability": "allow"|"ask"}')
    out: dict[str, str] = {}
    for key, value in modes.items():
        key = str(key).strip()
        if not key:
            continue
        if value not in TOOL_MODES:
            raise ValueError(f"tool mode must be one of {TOOL_MODES}")
        out[key] = value
    return out


def normalize_tools(tools: Any) -> list[str]:
    if isinstance(tools, str):
        tools = [tools]
    if not isinstance(tools, (list, tuple)) or not all(isinstance(t, str) for t in tools):
        raise ValueError("tools must be a list of strings")
    out: list[str] = []
    for t in tools:
        t = t.strip()
        if t and t not in out:
            out.append(t)
    return out


def normalize_dirs(dirs: Any) -> list[DirGrant]:
    """Accept [{path, mode}] (a bare string means read-only). Paths are made absolute."""
    if not isinstance(dirs, (list, tuple)):
        raise ValueError("dirs must be a list of {path, mode}")
    out: list[DirGrant] = []
    for entry in dirs:
        if isinstance(entry, str):
            path, mode = entry, READ
        elif isinstance(entry, dict):
            path, mode = str(entry.get("path", "")), str(entry.get("mode", READ))
        else:
            raise ValueError("each dir must be {path, mode}")
        if not path.strip():
            raise ValueError("dir path is required")
        if mode not in DIR_MODES:
            raise ValueError(f"dir mode must be one of {DIR_MODES}")
        grant = DirGrant(os.path.abspath(os.path.expanduser(path.strip())), mode)
        out = [g for g in out if _norm(g.path) != _norm(grant.path)] + [grant]
    return out


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def normalize_path(path: str, cwd: str = "") -> str:
    """Absolute, case-normalized path (relative paths resolve against cwd)."""
    path = os.path.expanduser(path)
    if cwd and not os.path.isabs(path):
        path = os.path.join(cwd, path)
    return _norm(path)


def is_within(path: str, directory: str) -> bool:
    """Both arguments already normalized."""
    try:
        return os.path.commonpath([path, directory]) == directory
    except ValueError:  # different drives
        return False


def granted_dirs(policy: AccessPolicy, cwd: str) -> list[tuple[str, str]]:
    """[(normalized dir, mode)]. The agent's cwd is always included (read-write unless listed)."""
    grants = [(_norm(d.path), d.mode) for d in policy.dirs]
    if cwd and _norm(cwd) not in {g for g, _ in grants}:
        grants.append((_norm(cwd), RW))
    return grants


def _is_path_key(key: str) -> bool:
    lower = key.lower()
    return lower in _PATH_KEYS or lower.endswith(_PATH_SUFFIXES)


def extract_paths(tool_name: str, tool_input: Any) -> list[str]:
    """Every path-like string in a tool call's input (Claude and agy shapes plus a generic rule)."""
    if not isinstance(tool_input, dict):
        return []
    paths: list[str] = []
    for key, value in tool_input.items():
        if isinstance(value, str) and value.strip() and "://" not in value and _is_path_key(str(key)):
            paths.append(value.strip())
    return paths


def is_write(tool_name: str, kind: str = "") -> bool:
    if kind:
        return kind in _WRITE_KINDS
    if tool_name in _CLAUDE_WRITE_TOOLS:
        return True
    lower = tool_name.lower()
    return any(w in lower for w in _WRITE_WORDS)


def guess_kind(tool_name: str, kind: str = "") -> str:
    """ACP-style tool kind from a name, for hook payloads that carry none."""
    if kind:
        return kind
    if is_write(tool_name):
        return "edit"
    lower = tool_name.lower()
    if lower in ("bash", "powershell", "run_command") or "command" in lower or "shell" in lower:
        return "execute"
    if tool_name in ("Read", "NotebookRead", "LS", "Glob", "Grep") or any(w in lower for w in _READ_WORDS):
        return "read"
    return "other"


def check_paths(
    policy: AccessPolicy,
    tool_name: str,
    tool_input: Any,
    cwd: str,
    kind: str = "",
    extra_paths: list[str] | None = None,
) -> str:
    """"" when every path the call touches is granted, else the reason to deny it."""
    paths = extract_paths(tool_name, tool_input) + [p for p in (extra_paths or []) if p]
    if not paths:
        return ""
    write = is_write(tool_name, kind)
    grants = granted_dirs(policy, cwd)
    for raw in paths:
        norm = normalize_path(raw, cwd)
        containing = [mode for d, mode in grants if is_within(norm, d)]
        if not containing:
            return f"Path {raw} is outside the folders granted to this agent"
        if write and RW not in containing:
            return f"Path {raw} is granted read-only to this agent"
    return ""
