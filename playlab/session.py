"""A recording session: capture, recording, guard, input, perception, all tied to one folder."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import psutil

from . import imaging, ocr, purchase, screens
from .capture import Capturer
from .events import EventLog
from .guard import Guard
from .hotkeys import Hotkeys
from .input import Input
from .playbook import Playbook
from .record import Recorder
from .settings import CACHE_DIR, SESSIONS_DIR, effective_config, load_game
from .vision import Vision
from .winutil import Processes, Rect


class Session:
    def __init__(self, game: str, mode: str = "observe", private_server_confirmed: bool = False,
                 procs: Processes | None = None, root: Path | None = None, record: bool | None = None):
        self.game = game
        self.cfg = effective_config(game)
        if record is not None:
            self.cfg.setdefault("record", {})["enabled"] = record
        self.game_cfg = load_game(game)
        stamp = time.strftime("%Y-%m-%d_%H%M%S")
        self.dir = (root or SESSIONS_DIR) / f"{stamp}_{game}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.log = EventLog(self.dir / "events.jsonl")
        self.procs = procs or Processes()
        self.guard = Guard(self.cfg, self.log, self.procs)
        self.guard.configure(mode, private_server_confirmed)
        g = self.cfg.get("guard", {})
        self.player_exe = g.get("player_exe", "RobloxPlayerBeta.exe")
        self.studio_exe = g.get("studio_exe", "RobloxStudioBeta.exe")
        self.target_exe = self._pick_target(mode, private_server_confirmed)
        self._hwnd = 0
        self._last_rect: Rect | None = None
        self.capturer = Capturer(self.cfg, self.dir, self.log, self.target_rect)
        self.recorder = Recorder(self.cfg, self.dir / "session.mp4", self.log)
        self.input = Input(self.cfg, self.guard, self.target_rect)
        self.vision = Vision(self.cfg, self.log)
        self.screen_cache = screens.ScreenCache(CACHE_DIR / "screens" / f"{game}.json",
                                                int(self.cfg.get("vision", {}).get("hash_distance", 6)))
        self.playbook = Playbook(CACHE_DIR / "playbooks" / f"{game}.json")
        self.hotkeys = Hotkeys(self.cfg, lambda: self.mark("hotkey"), self._new_screen,
                               lambda: self.guard.kill("F12"))
        self.ocr_engine = self.cfg.get("ocr", {}).get("engine", "auto")
        self.marks: list[dict[str, Any]] = []
        self.started = False
        self._lock = threading.RLock()

    # target window
    def _pick_target(self, mode: str, confirmed: bool) -> str:
        player_running = self.procs.count(self.player_exe) > 0 and bool(self.procs.window_for_exe(self.player_exe))
        if mode == "studio":
            return self.studio_exe
        if mode == "pilot":
            return self.player_exe if confirmed and player_running else self.studio_exe
        return self.player_exe if player_running else self.studio_exe

    def target_rect(self) -> Rect:
        rect = None
        if self._hwnd:
            rect = self.procs.client_rect(self._hwnd)
        if rect is None or rect.width < 200:
            self._hwnd = self.procs.window_for_exe(self.target_exe)
            rect = self.procs.client_rect(self._hwnd) if self._hwnd else None
        if rect is None:
            rect = self._last_rect or self.procs.primary_rect()
        else:
            vp = (self.game_cfg.get("viewport") or {}).get(self.target_exe)
            if vp:  # e.g. the 3D view inside the Studio window
                x0, y0, x1, y1 = vp
                rect = Rect(rect.left + int(x0 * rect.width), rect.top + int(y0 * rect.height),
                            int((x1 - x0) * rect.width), int((y1 - y0) * rect.height))
        self._last_rect = rect
        return rect

    def focus_target(self) -> bool:
        self.target_rect()
        return self.procs.focus(self._hwnd) if self._hwnd else False

    # lifecycle
    def start(self) -> dict[str, Any]:
        rect = self.target_rect()
        self.log.log("session_start", game=self.game, mode=self.guard.mode,
                     private_server_confirmed=self.guard.private_server_confirmed, target=self.target_exe,
                     window_found=bool(self._hwnd), rect=rect.as_tuple())
        self.capturer.start()
        recording = self.recorder.start(rect)
        hot = self.hotkeys.start()
        try:
            ocr.warm(self.ocr_engine)
        except Exception as exc:
            self.log.log("ocr_error", error=str(exc))
        self.started = True
        return {"dir": str(self.dir), "target": self.target_exe, "window_found": bool(self._hwnd),
                "rect": rect.as_tuple(), "recording": recording, "hotkeys": hot, **self.guard.status()}

    def stop(self) -> dict[str, Any]:
        self.hotkeys.stop()
        self.input.release_all()
        self.capturer.stop()
        self.recorder.stop()
        summary = {"dir": str(self.dir), "frames": self.capturer.frame_count,
                   "keyframes": len(self.capturer.keyframes), "actions": self.guard.count,
                   "vision_calls": self.vision.calls, "vision_usd": round(self.vision.spent, 4),
                   "rss_mb": round(psutil.Process().memory_info().rss / 2**20, 1)}
        self.log.log("session_stop", **summary)
        self.log.close()
        self.started = False
        return summary

    def status(self) -> dict[str, Any]:
        return {"game": self.game, "dir": str(self.dir), "target": self.target_exe, "rect": self.target_rect().as_tuple(),
                "frames": self.capturer.frame_count, "keyframes": len(self.capturer.keyframes),
                "vision_calls": self.vision.calls, "vision_usd": round(self.vision.spent, 4),
                "screens_cached": len(self.screen_cache),
                "rss_mb": round(psutil.Process().memory_info().rss / 2**20, 1), **self.guard.status()}

    # look
    def frame(self) -> np.ndarray:
        f = self.capturer.latest()
        if f is None:
            f = self.capturer.wait_frame(3.0)
        if f is None:
            raise RuntimeError("no frames captured yet")
        return f

    def screenshot(self, region: list[float] | None = None, max_edge: int = 1280) -> bytes:
        img = self.frame()
        if region:
            img = imaging.crop_norm(img, region)
        return imaging.to_jpeg(img, 85, max_edge)

    def region(self, roi: str | list[float]) -> list[float]:
        if isinstance(roi, str):
            regions = self.game_cfg.get("regions") or {}
            if roi not in regions:
                raise KeyError(f"unknown region {roi!r}; calibrated: {sorted(regions)}")
            return list(regions[roi])
        return list(roi)

    def ocr(self, roi: str | list[float], log: bool = True) -> dict[str, Any]:
        box = self.region(roi)
        res = ocr.read(imaging.crop_norm(self.frame(), box), self.ocr_engine)
        out = res.as_dict()
        out["region"] = roi if isinstance(roi, str) else box
        if log:
            self.log.log("ocr", roi=roi if isinstance(roi, str) else box, text=res.text, value=res.number,
                         ms=round(res.ms, 1))
        return out

    def wait_target_front(self, timeout_s: float | None = None) -> None:
        """Block until the game window is the foreground window, so what is read is the game and not a cover."""
        timeout_s = self.guard.focus_wait if timeout_s is None else timeout_s
        deadline = time.time() + timeout_s
        logged = False
        while self.procs.foreground_exe().lower() != self.target_exe.lower():
            if not logged:
                self.log.log("pause", action="look", foreground=self.procs.foreground_exe())
                logged = True
            if time.time() > deadline:
                raise RuntimeError(f"{self.target_exe} is not in front; bring it forward and retry")
            self.guard.interruptible_sleep(0.1)
        if logged:
            time.sleep(0.3)  # let a fresh frame of the game arrive
            self.log.log("resume", action="look")

    def describe_screen(self, hint: str = "", force: bool = False) -> dict[str, Any]:
        if self.guard.mode != "observe":
            self.wait_target_front()
        img = self.frame()
        fp = screens.fingerprint(img)
        hit = None if force else self.screen_cache.lookup(fp)
        if hit:
            key, label = hit
            self.log.log("describe", cached=True, fp=key, screen_type=label.get("screen_type"))
            return {**label, "fingerprint": key, "cached": True}
        label = self.vision.describe(img, hint)
        label["first_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.screen_cache.store(fp, label)
        self.capturer.force_keyframe("screen_" + fp[:8])
        self.log.log("describe", cached=False, fp=fp, screen_type=label.get("screen_type"), title=label.get("title"))
        return {**label, "fingerprint": fp, "cached": False}

    def wait_for_change(self, timeout_ms: int = 2000) -> dict[str, Any]:
        return self.capturer.wait_for_change(timeout_ms, should_stop=lambda: self.guard.killed)

    def contact_sheet(self, since: float | None = None, n: int = 12) -> bytes:
        return self.capturer.contact_sheet(since, n)

    # protection
    def purchase_check(self) -> dict[str, Any]:
        g = self.cfg.get("guard", {})
        box = tuple(g.get("purchase_center_box", [0.2, 0.15, 0.8, 0.85]))
        ignore = tuple(self.game_cfg.get("purchase_ignore_words") or ())
        hit = purchase.detect(self.frame(), box, self.ocr_engine, ignore)
        if not hit.found:
            self.guard.purchase_boxes.clear()
            return {"prompt": False}
        self.guard.purchase_boxes[:] = [hit.box]
        self.log.log("purchase_prompt", box=hit.box, reason=hit.reason, text=hit.text[:200])
        self.capturer.force_keyframe("purchase_prompt")
        try:
            self.input.tap("esc")
        except Exception as exc:
            self.log.log("purchase_close_error", error=str(exc))
        time.sleep(0.5)
        still = purchase.detect(self.frame(), box, self.ocr_engine, ignore)
        if not still.found:
            self.guard.purchase_boxes.clear()
        return {"prompt": True, "reason": hit.reason, "closed": not still.found}

    # marks
    def mark(self, label: str) -> dict[str, Any]:
        entry = self.log.log("mark", label=label)
        self.marks.append(entry)
        self.capturer.force_keyframe("mark_" + label)
        return entry

    def _new_screen(self) -> None:
        self.capturer.force_keyframe("new_screen")
        self.log.log("new_screen")

    def write_json(self, name: str, data: Any) -> Path:
        path = self.dir / name
        path.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
        return path
