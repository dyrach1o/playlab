"""Append-only JSON-lines event log for a session."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any


class EventLog:
    def __init__(self, path: Path | None):
        self.path = path
        self.t0 = time.time()
        self._lock = threading.Lock()
        self._fh = None
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = path.open("a", encoding="utf-8")

    def log(self, kind: str, **data: Any) -> dict[str, Any]:
        now = time.time()
        entry = {"t": round(now, 3), "rel": round(now - self.t0, 3), "kind": kind, **data}
        with self._lock:
            if self._fh is not None:
                self._fh.write(json.dumps(entry, default=str) + "\n")
                self._fh.flush()
        return entry

    def close(self) -> None:
        with self._lock:
            if self._fh is not None:
                self._fh.close()
                self._fh = None


def read_events(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not path.exists():
        return out
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return out
