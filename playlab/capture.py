"""Continuous screen capture: ring buffer, frame-difference keyframes."""
from __future__ import annotations

import collections
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import imaging
from .events import EventLog
from .winutil import Rect


@dataclass
class Keyframe:
    t: float
    path: Path
    reason: str


class _Grabber:
    def __init__(self, backend: str):
        self.backend = backend
        self._dx = None
        self._dx_failed = False
        self._mss = None

    def grab(self, rect: Rect) -> np.ndarray | None:
        if self.backend in ("auto", "dxcam") and not self._dx_failed:
            try:
                return self._grab_dx(rect)
            except Exception:
                self._dx_failed = True
                if self.backend == "dxcam":
                    raise
        return self._grab_mss(rect)

    def _grab_dx(self, rect: Rect) -> np.ndarray | None:
        import dxcam

        if self._dx is None:
            self._dx = dxcam.create(output_color="BGR")
            if self._dx is None:
                raise RuntimeError("dxcam unavailable")
        sw, sh = self._dx.width, self._dx.height
        l, t = max(0, rect.left), max(0, rect.top)
        r, b = min(sw, rect.left + rect.width), min(sh, rect.top + rect.height)
        if r - l < 16 or b - t < 16:
            raise RuntimeError("region outside primary output")
        return self._dx.grab(region=(l, t, r, b))

    def _grab_mss(self, rect: Rect) -> np.ndarray:
        import mss

        if self._mss is None:
            self._mss = mss.mss()
        shot = self._mss.grab({"left": rect.left, "top": rect.top, "width": rect.width, "height": rect.height})
        return np.asarray(shot)[:, :, :3].copy()

    def close(self) -> None:
        # dxcam keeps one camera per output for the process; releasing it from this thread crashes in COM cleanup.
        self._dx = None
        if self._mss is not None:
            self._mss.close()
            self._mss = None


class Capturer:
    def __init__(self, cfg: dict, out_dir: Path | None, log: EventLog, target_rect: Callable[[], Rect]):
        c = cfg.get("capture", {})
        self.fps = float(c.get("fps", 10))
        self.max_edge = int(c.get("max_edge", 1280))
        self.quality = int(c.get("jpeg_quality", 80))
        self.kf_diff = float(c.get("keyframe_diff", 0.06))
        self.kf_gap = float(c.get("keyframe_min_gap_ms", 400)) / 1000
        self.settle = float(c.get("settle_ms", 250)) / 1000
        self.backend = c.get("backend", "auto")
        self.ring: collections.deque[tuple[float, bytes]] = collections.deque(
            maxlen=int(self.fps * float(c.get("ring_seconds", 30))))
        self.keyframes: list[Keyframe] = []
        self.out_dir = out_dir
        self.kf_dir = (out_dir / "keyframes") if out_dir else None
        if self.kf_dir:
            self.kf_dir.mkdir(parents=True, exist_ok=True)
        self.log = log
        self.target_rect = target_rect
        self.rect: Rect = target_rect()
        self._latest: np.ndarray | None = None
        self._latest_t = 0.0
        self._last_change_t = 0.0
        self._ref_thumb: np.ndarray | None = None
        self._prev_thumb: np.ndarray | None = None
        self._pending_change = False
        self._last_kf_t = 0.0
        self._force: list[str] = []
        self._lock = threading.Lock()
        self._frame_event = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.frame_count = 0

    # lifecycle
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="capture", daemon=True)
        self._thread.start()
        self.wait_frame(3.0)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _run(self) -> None:
        grabber = _Grabber(self.backend)
        period = 1.0 / self.fps
        last_rect_check = 0.0
        try:
            while not self._stop.is_set():
                t0 = time.time()
                if t0 - last_rect_check > 1.0:
                    try:
                        self.rect = self.target_rect()
                    except Exception:
                        pass
                    last_rect_check = t0
                try:
                    frame = grabber.grab(self.rect)
                except Exception as exc:
                    self.log.log("capture_error", error=str(exc))
                    frame = None
                    time.sleep(0.5)
                if frame is not None:
                    self._ingest(t0, frame)
                elapsed = time.time() - t0
                time.sleep(max(0.0, period - elapsed))
        finally:
            grabber.close()

    def _ingest(self, t: float, frame: np.ndarray) -> None:
        th = imaging.thumb(frame)
        small = imaging.to_jpeg(frame, self.quality, self.max_edge)
        with self._lock:
            self._latest = frame
            self._latest_t = t
            self.frame_count += 1
            self.ring.append((t, small))
            if self._prev_thumb is not None and imaging.diff(th, self._prev_thumb) > 0.01:
                self._last_change_t = t
            self._prev_thumb = th
            self._frame_event.notify_all()
            force = self._force[:]
            self._force.clear()
        if self._ref_thumb is None:
            self._ref_thumb = th
            self._save_keyframe(t, frame, "start")
            return
        for reason in force:
            self._save_keyframe(t, frame, reason)
            self._ref_thumb = th
        if imaging.diff(th, self._ref_thumb) > self.kf_diff:
            self._pending_change = True
        # Save once the screen has settled, so the keyframe shows the new state rather than mid-animation.
        if self._pending_change and t - self._last_change_t >= self.settle and t - self._last_kf_t >= self.kf_gap:
            self._pending_change = False
            self._ref_thumb = th
            self._save_keyframe(t, frame, "change")

    def _save_keyframe(self, t: float, frame: np.ndarray, reason: str) -> Keyframe | None:
        self._last_kf_t = t
        if not self.kf_dir:
            return None
        rel = t - self.log.t0
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in reason)[:40]
        path = self.kf_dir / f"{rel:09.2f}_{safe}.jpg"
        path.write_bytes(imaging.to_jpeg(frame, self.quality, self.max_edge))
        kf = Keyframe(t, path, reason)
        with self._lock:
            self.keyframes.append(kf)
        self.log.log("keyframe", file=path.name, reason=reason)
        return kf

    # queries
    def force_keyframe(self, reason: str) -> None:
        with self._lock:
            self._force.append(reason)

    def wait_frame(self, timeout: float = 2.0, after: float | None = None) -> np.ndarray | None:
        after = self._latest_t if after is None else after
        deadline = time.time() + timeout
        with self._lock:
            while self._latest_t <= after and time.time() < deadline:
                self._frame_event.wait(timeout=max(0.0, deadline - time.time()))
            return None if self._latest is None else self._latest.copy()

    def latest(self) -> np.ndarray | None:
        with self._lock:
            return None if self._latest is None else self._latest.copy()

    def wait_for_change(self, timeout_ms: int, threshold: float | None = None,
                        should_stop: Callable[[], bool] | None = None) -> dict:
        """Block until the screen differs from now by more than threshold, then until it settles."""
        threshold = self.kf_diff if threshold is None else threshold
        start = time.time()
        base = self.latest()
        if base is None:
            base = self.wait_frame(2.0)
        if base is None:
            return {"changed": False, "reason": "no frames"}
        bt = imaging.thumb(base)
        deadline = start + timeout_ms / 1000
        changed_at = None
        while time.time() < deadline:
            if should_stop and should_stop():
                return {"changed": False, "reason": "stopped"}
            frame = self.wait_frame(0.5)
            if frame is None:
                continue
            d = imaging.diff(imaging.thumb(frame), bt)
            if d > threshold:
                changed_at = time.time()
                break
        if changed_at is None:
            return {"changed": False, "waited_ms": int((time.time() - start) * 1000)}
        settle_deadline = changed_at + 3.0
        while time.time() < settle_deadline:
            if time.time() - self._last_change_t >= self.settle:
                break
            time.sleep(0.03)
        return {"changed": True, "after_ms": int((changed_at - start) * 1000),
                "settled_ms": int((time.time() - start) * 1000)}

    def keyframes_since(self, since: float | None) -> list[Keyframe]:
        with self._lock:
            kfs = list(self.keyframes)
        if since is None:
            return kfs
        return [k for k in kfs if k.t >= since]

    def ring_frames(self, n: int) -> list[tuple[float, np.ndarray]]:
        with self._lock:
            items = list(self.ring)
        if not items:
            return []
        step = max(1, len(items) // max(1, n))
        picked = items[::step][-n:]
        return [(t, imaging.from_jpeg(b)) for t, b in picked]

    def contact_sheet(self, since: float | None = None, n: int = 12) -> bytes:
        kfs = self.keyframes_since(since)[-n:]
        frames: list[tuple[str, np.ndarray]] = []
        for k in kfs:
            img = cv2.imread(str(k.path))
            if img is not None:
                frames.append((f"{k.t - self.log.t0:.1f}s {k.reason}", img))
        if len(frames) < 2:
            frames += [(f"{t - self.log.t0:.1f}s ring", img) for t, img in self.ring_frames(max(1, n - len(frames)))]
        return imaging.to_jpeg(imaging.contact_sheet(frames[-n:]), 78)
