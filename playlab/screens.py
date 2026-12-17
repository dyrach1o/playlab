"""Screen fingerprints (perceptual hash) mapped to cached labels."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import cv2
import imagehash
import numpy as np
from PIL import Image


def fingerprint(img: np.ndarray) -> str:
    small = cv2.resize(img, (256, 144), interpolation=cv2.INTER_AREA)
    rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
    return str(imagehash.phash(Image.fromarray(rgb), hash_size=16))


def distance(a: str, b: str) -> int:
    return imagehash.hex_to_hash(a) - imagehash.hex_to_hash(b)


class ScreenCache:
    def __init__(self, path: Path, max_distance: int = 6):
        self.path = path
        self.max_distance = max_distance
        self._lock = threading.Lock()
        self.entries: dict[str, dict[str, Any]] = {}
        if path.exists():
            try:
                self.entries = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                self.entries = {}

    def lookup(self, fp: str) -> tuple[str, dict[str, Any]] | None:
        with self._lock:
            best: tuple[int, str] | None = None
            for key in self.entries:
                d = distance(fp, key)
                if d <= self.max_distance and (best is None or d < best[0]):
                    best = (d, key)
            if best is None:
                return None
            return best[1], self.entries[best[1]]

    def store(self, fp: str, label: dict[str, Any]) -> None:
        with self._lock:
            self.entries[fp] = label
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.entries, indent=1), encoding="utf-8")
            tmp.replace(self.path)

    def __len__(self) -> int:
        return len(self.entries)
