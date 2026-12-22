"""Approval broker: decides on coding-agent tool calls using saved rules or a human.

Rules can be scoped to one agent: its id lives in `Rule.task_id` / `PendingRequest.task_id`.
"""
from __future__ import annotations

import fnmatch
import json
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

__all__ = [
    "ALLOW", "DENY", "ASK", "MODES", "READ_ONLY_TOOLS", "READ_ONLY_KINDS", "SHELL_TOOLS",
    "Rule", "PendingRequest", "ApprovalBroker", "subject_for", "suggest_pattern",
]

ALLOW = "allow"
DENY = "deny"
ASK = "ask"

# Tools that only read. "Auto-approve reads" mode allows these without asking.
READ_ONLY_TOOLS = frozenset(
    {"Read", "Glob", "Grep", "LS", "NotebookRead", "TodoWrite", "WebSearch", "BashOutput", "ToolSearch"}
)

# ACP tool kinds that only read.
READ_ONLY_KINDS = frozenset({"read", "search"})
SHELL_TOOLS = frozenset({"Bash", "PowerShell", "run_command"})

# Which input field becomes the "subject" a rule pattern is matched against.
_SUBJECT_FIELDS = {
    "Bash": "command",
    "PowerShell": "command",
    "Read": "file_path",
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "Write": "file_path",
    "NotebookEdit": "notebook_path",
    "Glob": "pattern",
    "Grep": "pattern",
    "WebFetch": "url",
    "WebSearch": "query",
    "run_command": "CommandLine",
    "read_file": "Path",
    "write_file": "Path",
    "edit_file": "Path",
}

# Tools whose subject is a file path: rules for them match paths, ignoring slash direction (and case on Windows).
PATH_SUBJECT_TOOLS = frozenset(
    tool for tool, key in _SUBJECT_FIELDS.items() if key in ("file_path", "notebook_path", "Path")
)


# Shell syntax that joins or redirects commands: a prefix rule like "git status*" never allows these.
_SHELL_CHAINING = ("&&", "||", ";", "|", ">", "<", "`", "$(", "\n")


def _path_form(text: str) -> str:
    """A path (or path glob) in one comparable form: backslashes, case-folded on Windows. Globs survive."""
    text = text.replace("/", "\\")
    return text.lower() if os.name == "nt" else text

MODES = ("ask", "allow_reads", "allow_all", "deny_all")


def subject_for(tool_name: str, tool_input: dict[str, Any]) -> str:
    """Return the string a rule's pattern is matched against for this call."""
    key = _SUBJECT_FIELDS.get(tool_name)
    if key and isinstance(tool_input.get(key), str):
        return tool_input[key]
    try:
        return json.dumps(tool_input, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(tool_input)


@dataclass
class Rule:
    tool: str  # tool name glob, e.g. "Bash", "mcp__github__*", "*"; "Edit|Write" lists alternatives
    pattern: str = "*"  # glob over the subject, e.g. "git status*"
    decision: str = ALLOW  # allow | deny
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    task_id: str = ""  # empty = permanent; otherwise only for that task / agent id
    note: str = ""
    created_at: float = field(default_factory=time.time)

    def matches(self, tool_name: str, subject: str, task_id: str) -> bool:
        if self.task_id and self.task_id != task_id:
            return False
        if not any(fnmatch.fnmatchcase(tool_name, t.strip()) for t in self.tool.split("|")):
            return False
        if (tool_name in SHELL_TOOLS and self.decision == ALLOW and self.pattern != "*"
                and any(c in subject for c in _SHELL_CHAINING)):
            return False  # "git status; rm -rf x" must not ride on a "git status*" rule
        if tool_name in PATH_SUBJECT_TOOLS:
            # "D:/x/*" and "d:\\x\\*" are the same rule; "*" spans subfolders, so "<folder>\\*" covers the tree.
            return fnmatch.fnmatchcase(_path_form(subject), _path_form(self.pattern))
        return fnmatch.fnmatchcase(subject, self.pattern)


@dataclass
class PendingRequest:
    id: str
    task_id: str
    tool_name: str
    tool_input: dict[str, Any]
    subject: str
    cwd: str
    created_at: float
    event: threading.Event = field(default_factory=threading.Event, repr=False)
    decision: str = ""
    reason: str = ""
    note: str = ""
    agent_name: str = ""
    title: str = ""
    kind: str = ""
    locations: list[Any] = field(default_factory=list)
    mode: str | None = None  # per-agent approval mode override

    @property
    def agent_id(self) -> str:
        return self.task_id

    def to_public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "agent_id": self.task_id,
            "agent_name": self.agent_name,
            "tool_name": self.tool_name,
            "title": self.title or self.tool_name,
            "kind": self.kind,
            "tool_input": self.tool_input,
            "subject": self.subject,
            "locations": self.locations,
            "cwd": self.cwd,
            "created_at": self.created_at,
            "suggested_pattern": suggest_pattern(self.tool_name, self.subject),
        }


def suggest_pattern(tool_name: str, subject: str) -> str:
    """A sensible 'always allow' pattern: first word of a shell command, or exact subject."""
    if tool_name in SHELL_TOOLS:
        words = subject.strip().split()
        if not words:
            return "*"
        return f"{words[0]} *" if len(words) > 1 else words[0]
    return subject


class ApprovalBroker:
    """Holds rules (persisted to JSON) and pending requests waiting for a human."""

    def __init__(
        self,
        rules_path: str | Path | None,
        approval_timeout: float = 300.0,
    ) -> None:
        self._rules_path = Path(rules_path) if rules_path else None
        self.approval_timeout = approval_timeout
        self._lock = threading.RLock()
        self._changed = threading.Condition(self._lock)
        self._version = 0
        self._rules: list[Rule] = []
        self._mode = "ask"
        self._pending: dict[str, PendingRequest] = {}
        self._history: list[dict[str, Any]] = []
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._load()

    def add_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """callback gets {"type": "approval"|"approval_resolved"|"changed", ...}. Keep it cheap and lock-free."""
        self._listeners.append(callback)

    def _emit(self, event: dict[str, Any]) -> None:
        for cb in list(self._listeners):
            try:
                cb(event)
            except Exception:  # noqa: BLE001
                pass

    # ---- persistence -------------------------------------------------
    def _load(self) -> None:
        if not self._rules_path or not self._rules_path.exists():
            return
        try:
            data = json.loads(self._rules_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        mode = data.get("mode", "ask")
        self._mode = mode if mode in MODES else "ask"
        rules = []
        for raw in data.get("rules", []):
            try:
                rules.append(Rule(**raw))
            except TypeError:
                continue
        self._rules = [r for r in rules if not r.task_id]

    def _save(self) -> None:
        if not self._rules_path:
            return
        payload = {
            "mode": self._mode,
            "rules": [asdict(r) for r in self._rules if not r.task_id],
        }
        self._rules_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._rules_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, self._rules_path)

    def _bump(self) -> None:
        self._version += 1
        self._changed.notify_all()
        self._emit({"type": "changed"})

    # ---- rules & mode ------------------------------------------------
    @property
    def mode(self) -> str:
        with self._lock:
            return self._mode

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        with self._lock:
            self._mode = mode
            self._save()
            self._bump()

    def list_rules(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(r) for r in self._rules]

    def add_rule(
        self,
        tool: str,
        pattern: str = "*",
        decision: str = ALLOW,
        task_id: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        if decision not in (ALLOW, DENY):
            raise ValueError("decision must be 'allow' or 'deny'")
        if not tool:
            raise ValueError("tool is required")
        rule = Rule(tool=tool, pattern=pattern or "*", decision=decision, task_id=task_id, note=note)
        with self._lock:
            self._rules.append(rule)
            self._save()
            self._bump()
        return asdict(rule)

    def delete_rule(self, rule_id: str) -> bool:
        with self._lock:
            before = len(self._rules)
            self._rules = [r for r in self._rules if r.id != rule_id]
            removed = len(self._rules) != before
            if removed:
                self._save()
                self._bump()
            return removed

    def forget_task(self, task_id: str) -> None:
        """Drop task-scoped (or agent-scoped) rules once a task / agent ends."""
        with self._lock:
            self._rules = [r for r in self._rules if r.task_id != task_id]
            self._bump()

    forget_agent = forget_task

    def evaluate(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
        task_id: str,
        kind: str = "",
        mode: str | None = None,
    ) -> tuple[str, str]:
        """Return (decision, reason) from mode and rules alone. Deny rules win over allow rules.

        `mode` overrides the global mode (the agents plugin passes each agent's own approval mode);
        `kind` is the ACP tool kind, used by allow_reads.
        """
        subject = subject_for(tool_name, tool_input)
        with self._lock:
            matched = [r for r in self._rules if r.matches(tool_name, subject, task_id)]
            if mode is None:
                mode = self._mode
        if mode not in MODES:
            mode = "ask"
        for rule in matched:
            if rule.decision == DENY:
                return DENY, f"Denied by rule {rule.tool}({rule.pattern})"
        if mode == "deny_all":
            return DENY, "Approval mode is deny_all"
        for rule in matched:
            if rule.decision == ALLOW:
                return ALLOW, f"Allowed by rule {rule.tool}({rule.pattern})"
        if mode == "allow_all":
            return ALLOW, "Approval mode is allow_all"
        if mode == "allow_reads" and (tool_name in READ_ONLY_TOOLS or kind in READ_ONLY_KINDS):
            return ALLOW, "Read-only tool auto-approved"
        return ASK, ""

    # ---- the hook path -----------------------------------------------
    def request(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
        task_id: str = "",
        cwd: str = "",
        timeout: float | None = None,
        **info: Any,
    ) -> tuple[str, str]:
        """Decide a call, blocking for a human answer when no rule applies."""
        decision, reason, _note = self.request_detailed(tool_name, tool_input, task_id, cwd, timeout, **info)
        return decision, reason

    def request_detailed(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
        task_id: str = "",
        cwd: str = "",
        timeout: float | None = None,
        *,
        agent_name: str = "",
        title: str = "",
        kind: str = "",
        locations: list[Any] | None = None,
        mode: str | None = None,
    ) -> tuple[str, str, str]:
        """Like request(), also returns the human's note (set when denying with instructions)."""
        decision, reason = self.evaluate(tool_name, tool_input, task_id, kind=kind, mode=mode)
        if decision != ASK:
            self.record(task_id, tool_name, tool_input, decision, reason, auto=True)
            return decision, reason, ""

        req = PendingRequest(
            id=uuid.uuid4().hex[:12],
            task_id=task_id,
            tool_name=tool_name,
            tool_input=tool_input,
            subject=subject_for(tool_name, tool_input),
            cwd=cwd,
            created_at=time.time(),
            agent_name=agent_name,
            title=title,
            kind=kind,
            locations=list(locations or []),
            mode=mode,
        )
        with self._lock:
            self._pending[req.id] = req
            self._bump()
        self._emit({"type": "approval", "approval": req.to_public()})

        answered = req.event.wait(self.approval_timeout if timeout is None else timeout)
        with self._lock:
            self._pending.pop(req.id, None)
            self._bump()
        self._emit({"type": "approval_resolved", "id": req.id})
        if not answered:
            req.decision, req.reason = DENY, "No answer in the approval UI before the timeout"
        self.record(task_id, tool_name, tool_input, req.decision, req.reason, auto=False)
        return req.decision, req.reason, req.note

    def evaluate_and_record(
        self, tool_name: str, tool_input: dict[str, Any], task_id: str, kind: str = "", mode: str | None = None
    ) -> tuple[str, str]:
        """Non-blocking: rules and mode only. Records the decision unless the answer is ASK."""
        decision, reason = self.evaluate(tool_name, tool_input, task_id, kind=kind, mode=mode)
        if decision != ASK:
            self.record(task_id, tool_name, tool_input, decision, reason, auto=True)
        return decision, reason

    def decide(
        self,
        request_id: str,
        decision: str,
        remember: str = "none",
        pattern: str | None = None,
        reason: str = "",
        note: str = "",
        scope: str | None = None,
        share: str = "agent",
        tool_glob: str | None = None,
    ) -> dict[str, Any]:
        """Answer a pending request. remember: none | agent | task (alias of agent) | always.

        `scope` (when given) replaces `remember`: "call" (just this call), "pattern" (tool + pattern, the suggested
        one unless `pattern` is set), "tool" (this tool, any arguments) or "toolbox" (every tool matching
        `tool_glob`, any arguments). `share` is "agent" (this agent only) or "all" for the rules it saves.
        """
        if decision not in (ALLOW, DENY):
            raise ValueError("decision must be 'allow' or 'deny'")
        if scope is not None:
            if scope not in ("call", "pattern", "tool", "toolbox"):
                raise ValueError("scope must be call, pattern, tool or toolbox")
            if share not in ("agent", "all"):
                raise ValueError("share must be agent or all")
            if scope == "toolbox" and not tool_glob:
                raise ValueError("toolbox scope needs a tool glob")
            remember = "none" if scope == "call" else ("agent" if share == "agent" else "always")
        if remember not in ("none", "agent", "task", "always"):
            raise ValueError("remember must be none, agent, task or always")
        with self._lock:
            req = self._pending.get(request_id)
            if req is None:
                raise KeyError(f"No pending request {request_id}")
            rule = None
            if remember != "none":
                if scope == "tool":
                    rule_tool, rule_pattern = req.tool_name, "*"
                elif scope == "toolbox":
                    rule_tool, rule_pattern = tool_glob or req.tool_name, "*"
                else:
                    rule_tool = req.tool_name
                    rule_pattern = pattern if pattern else suggest_pattern(req.tool_name, req.subject)
                rule = self.add_rule(
                    tool=rule_tool,
                    pattern=rule_pattern,
                    decision=decision,
                    task_id=req.task_id if remember in ("task", "agent") else "",
                )
            req.decision = decision
            req.note = note.strip() if decision == DENY else ""
            default = "Approved in the approval UI" if decision == ALLOW else "Denied in the approval UI"
            if req.note:
                default += f": {req.note}"
            req.reason = reason or default
            req.event.set()
            if rule is not None:
                self.release_covered(skip=req)
            self._bump()
        return {"id": request_id, "decision": decision, "rule": rule}

    def release_covered(
        self, skip: PendingRequest | None = None, resolver: Callable[[PendingRequest], tuple[str, str] | None] | None = None
    ) -> int:
        """Answer waiting calls that rules (or `resolver`, e.g. the agent's access policy) now decide. Returns how many."""
        released = 0
        with self._lock:
            for other in list(self._pending.values()):
                if other is skip or other.event.is_set():
                    continue
                decided = resolver(other) if resolver else None
                if decided is None:
                    d, r = self.evaluate(other.tool_name, other.tool_input, other.task_id, kind=other.kind, mode=other.mode)
                    decided = None if d == ASK else (d, r)
                if decided is not None:
                    other.decision, other.reason = decided
                    other.event.set()
                    released += 1
            if released:
                self._bump()
        return released

    def cancel_task_requests(self, task_id: str) -> None:
        """Deny everything this task / agent is waiting on."""
        with self._lock:
            for req in self._pending.values():
                if req.task_id == task_id and not req.event.is_set():
                    req.decision, req.reason = DENY, "Task was cancelled"
                    req.event.set()
            self._bump()

    cancel_agent_requests = cancel_task_requests

    def record(self, task_id: str, tool: str, tool_input: dict[str, Any], decision: str, reason: str, auto: bool) -> None:
        with self._lock:
            self._history.append(
                {
                    "time": time.time(),
                    "task_id": task_id,
                    "tool_name": tool,
                    "subject": subject_for(tool, tool_input)[:300],
                    "decision": decision,
                    "reason": reason,
                    "auto": auto,
                }
            )
            del self._history[:-200]
            self._bump()

    # ---- views ---------------------------------------------------------
    def list_pending(self) -> list[dict[str, Any]]:
        with self._lock:
            return [r.to_public() for r in self._pending.values() if not r.event.is_set()]

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return list(reversed(self._history[-limit:]))

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def wait_for_change(self, since_version: int, timeout: float) -> int:
        with self._changed:
            if self._version == since_version:
                self._changed.wait(timeout)
            return self._version
