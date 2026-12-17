"""Notifications from agents to their creator, persisted (last 500) with an optional outbound webhook."""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

URGENCIES = ("info", "question", "blocker")
MAX_NOTIFICATIONS = 500
WEBHOOK_TIMEOUT = 5.0


class NotificationStore:
    def __init__(self, path: str | Path | None = None, on_new: Callable[[dict[str, Any]], None] | None = None) -> None:
        self._path = Path(path) if path else None
        self._on_new = on_new
        self._lock = threading.RLock()
        self._items: list[dict[str, Any]] = []
        self._next_id = 1
        self._load()

    def _load(self) -> None:
        if not self._path or not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        items = data.get("notifications") if isinstance(data, dict) else None
        if isinstance(items, list):
            self._items = [i for i in items if isinstance(i, dict) and "id" in i][-MAX_NOTIFICATIONS:]
            self._next_id = max((int(i["id"]) for i in self._items), default=0) + 1

    def _save(self) -> None:
        if not self._path:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"notifications": self._items}), encoding="utf-8")
            os.replace(tmp, self._path)
        except OSError:
            pass

    def add(self, agent_id: str, agent_name: str, text: str, urgency: str = "info", data: Any = None) -> dict[str, Any]:
        if urgency not in URGENCIES:
            raise ValueError(f"urgency must be one of {URGENCIES}")
        text = str(text or "").strip()
        if not text:
            raise ValueError("text is required")
        with self._lock:
            item = {"id": self._next_id, "agent_id": agent_id, "agent_name": agent_name, "text": text,
                    "urgency": urgency, "data": data, "created_at": time.time(), "read": False}
            self._next_id += 1
            self._items.append(item)
            del self._items[:-MAX_NOTIFICATIONS]
            self._save()
            item = dict(item)
        self._webhook(item)
        if self._on_new:
            self._on_new(item)
        return item

    def list(self, unread_only: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            items = [dict(i) for i in self._items if not (unread_only and i["read"])]
        return items[-max(int(limit), 0):] if limit else []

    def unread_count(self) -> int:
        with self._lock:
            return sum(1 for i in self._items if not i["read"])

    def mark_read(self, ids: Any = None) -> int:
        """Mark the given ids read (empty or None = all). Returns how many changed."""
        wanted = {int(i) for i in ids} if ids else None
        with self._lock:
            changed = 0
            for item in self._items:
                if not item["read"] and (wanted is None or item["id"] in wanted):
                    item["read"] = True
                    changed += 1
            if changed:
                self._save()
        return changed

    # ---- webhook -------------------------------------------------------------------
    @staticmethod
    def _webhook(item: dict[str, Any]) -> None:
        url = os.environ.get("AGENTS_NOTIFY_WEBHOOK", "").strip()
        if not url:
            return
        allowed = {u.strip() for u in os.environ.get("AGENTS_NOTIFY_WEBHOOK_URGENCY", "question,blocker").split(",") if u.strip()}
        if item["urgency"] not in allowed:
            return

        def send() -> None:
            req = urllib.request.Request(url, data=json.dumps(item).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json"})
            try:
                urllib.request.urlopen(req, timeout=WEBHOOK_TIMEOUT).close()
            except Exception:  # noqa: BLE001 - fire and forget
                pass

        threading.Thread(target=send, name="agents-notify-webhook", daemon=True).start()
