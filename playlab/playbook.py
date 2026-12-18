"""Per-game memory of what worked: screen fingerprint -> the action that moved the game on.

A later run replays a remembered action without asking the vision model. An entry that stops working loses
score and is dropped, so a changed game falls back to the model by itself.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from . import screens

# Actions whose target moves between runs are not worth replaying.
NOT_REPLAYABLE = {"aim_shoot", "wait"}


class Playbook:
    def __init__(self, path: Path, max_distance: int = 8):
        self.path = path
        self.max_distance = max_distance
        self._lock = threading.Lock()
        self.entries: list[dict[str, Any]] = []
        if path.exists():
            try:
                self.entries = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                self.entries = []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.entries, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def _nearest(self, fp: str) -> dict[str, Any] | None:
        best: tuple[int, dict[str, Any]] | None = None
        for e in self.entries:
            d = screens.distance(fp, e["fp"])
            if d <= self.max_distance and (best is None or d < best[0]):
                best = (d, e)
        return best[1] if best else None

    def lookup(self, fp: str) -> dict[str, Any] | None:
        """The remembered action for this screen, if it has worked more often than it failed."""
        with self._lock:
            e = self._nearest(fp)
            if e and e["wins"] > e["fails"]:
                return e
            return None

    def record(self, fp: str, situation: str, action: dict[str, Any], progressed: bool) -> None:
        if action.get("type") in NOT_REPLAYABLE:
            return
        clean = {k: v for k, v in action.items() if not k.startswith("_")}
        with self._lock:
            e = self._nearest(fp)
            if e is None or e["action"] != clean:
                if not progressed:
                    return
                e = {"fp": fp, "situation": situation, "action": clean, "wins": 0, "fails": 0}
                self.entries.append(e)
            if progressed:
                e["wins"] += 1
            else:
                e["fails"] += 1
            e["last"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self.entries = [x for x in self.entries if x["fails"] < x["wins"] + 3]
            self._save()

    def __len__(self) -> int:
        return len(self.entries)
