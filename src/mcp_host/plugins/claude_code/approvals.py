"""Approval broker: decides on Claude Code tool calls using saved rules or a human."""
from __future__ import annotations

import fnmatch
import json
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ALLOW = "allow"
DENY = "deny"
ASK = "ask"

# Tools that only read. "Auto-approve reads" mode allows these without asking.
READ_ONLY_TOOLS = frozenset(
    {"Read", "Glob", "Grep", "LS", "NotebookRead", "TodoWrite", "WebSearch", "BashOutput"}
)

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
}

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
    tool: str  # tool name glob, e.g. "Bash", "mcp__github__*", "*"
    pattern: str = "*"  # glob over the subject, e.g. "git status*"
    decision: str = ALLOW  # allow | deny
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    task_id: str = ""  # empty = permanent; otherwise only for that task
    note: str = ""
    created_at: float = field(default_factory=time.time)

    def matches(self, tool_name: str, subject: str, task_id: str) -> bool:
        if self.task_id and self.task_id != task_id:
            return False
        if not fnmatch.fnmatchcase(tool_name, self.tool):
            return False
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

    def to_public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "tool_name": self.tool_name,
            "tool_input": self.tool_input,
            "subject": self.subject,
            "cwd": self.cwd,
            "created_at": self.created_at,
            "suggested_pattern": suggest_pattern(self.tool_name, self.subject),
        }


def suggest_pattern(tool_name: str, subject: str) -> str:
    """A sensible 'always allow' pattern: first word of a shell command, or exact subject."""
    if tool_name in ("Bash", "PowerShell"):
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
        self._load()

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
        """Drop task-scoped rules once a task ends."""
        with self._lock:
            self._rules = [r for r in self._rules if r.task_id != task_id]
            self._bump()

    def evaluate(self, tool_name: str, tool_input: dict[str, Any], task_id: str) -> tuple[str, str]:
        """Return (decision, reason) from mode and rules alone. Deny rules win over allow rules."""
        subject = subject_for(tool_name, tool_input)
        with self._lock:
            matched = [r for r in self._rules if r.matches(tool_name, subject, task_id)]
            mode = self._mode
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
        if mode == "allow_reads" and tool_name in READ_ONLY_TOOLS:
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
    ) -> tuple[str, str]:
        """Decide a call, blocking for a human answer when no rule applies."""
        decision, reason = self.evaluate(tool_name, tool_input, task_id)
        if decision != ASK:
            self._record(task_id, tool_name, tool_input, decision, reason, auto=True)
            return decision, reason

        req = PendingRequest(
            id=uuid.uuid4().hex[:12],
            task_id=task_id,
            tool_name=tool_name,
            tool_input=tool_input,
            subject=subject_for(tool_name, tool_input),
            cwd=cwd,
            created_at=time.time(),
        )
        with self._lock:
            self._pending[req.id] = req
            self._bump()

        answered = req.event.wait(self.approval_timeout if timeout is None else timeout)
        with self._lock:
            self._pending.pop(req.id, None)
            self._bump()
        if not answered:
            req.decision, req.reason = DENY, "No answer in the approval UI before the timeout"
        self._record(task_id, tool_name, tool_input, req.decision, req.reason, auto=False)
        return req.decision, req.reason

    def decide(
        self,
        request_id: str,
        decision: str,
        remember: str = "none",
        pattern: str | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """Answer a pending request. remember: none | task | always."""
        if decision not in (ALLOW, DENY):
            raise ValueError("decision must be 'allow' or 'deny'")
        if remember not in ("none", "task", "always"):
            raise ValueError("remember must be none, task or always")
        with self._lock:
            req = self._pending.get(request_id)
            if req is None:
                raise KeyError(f"No pending request {request_id}")
            rule = None
            if remember != "none":
                rule = self.add_rule(
                    tool=req.tool_name,
                    pattern=pattern if pattern else suggest_pattern(req.tool_name, req.subject),
                    decision=decision,
                    task_id=req.task_id if remember == "task" else "",
                )
            req.decision = decision
            req.reason = reason or ("Approved in the approval UI" if decision == ALLOW else "Denied in the approval UI")
            req.event.set()
            # Release any other waiting calls the new rule now covers.
            if rule is not None:
                for other in list(self._pending.values()):
                    if other is req or other.event.is_set():
                        continue
                    d, r = self.evaluate(other.tool_name, other.tool_input, other.task_id)
                    if d != ASK:
                        other.decision, other.reason = d, r
                        other.event.set()
            self._bump()
        return {"id": request_id, "decision": decision, "rule": rule}

    def cancel_task_requests(self, task_id: str) -> None:
        with self._lock:
            for req in self._pending.values():
                if req.task_id == task_id and not req.event.is_set():
                    req.decision, req.reason = DENY, "Task was cancelled"
                    req.event.set()
            self._bump()

    def _record(self, task_id: str, tool: str, tool_input: dict[str, Any], decision: str, reason: str, auto: bool) -> None:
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
