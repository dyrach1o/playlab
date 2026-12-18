"""Keyboard and mouse output (SendInput with scan codes). Every call is checked by Guard."""
from __future__ import annotations

import sys
import threading
import time
from typing import Callable

from .guard import Guard
from .winutil import Rect

if sys.platform == "win32":
    import ctypes

    import pydirectinput as pdi

    pdi.PAUSE = 0
    pdi.FAILSAFE = False
else:  # pragma: no cover
    pdi = None

KEY_ALIASES = {"escape": "esc", "return": "enter", "spacebar": "space", "lmb": "left", "rmb": "right"}


class Input:
    def __init__(self, cfg: dict, guard: Guard, rect: Callable[[], Rect]):
        i = cfg.get("input", {})
        self.px_per_deg = float(i.get("pixels_per_degree", 2.5))
        self.turn_step_px = int(i.get("turn_step_px", 40))
        self.turn_step_ms = int(i.get("turn_step_ms", 8))
        self.guard = guard
        self.rect = rect
        self._held_keys: set[str] = set()
        self._held_buttons: set[str] = set()
        self._lock = threading.Lock()
        guard_kill = guard.kill

        def kill_and_release(reason: str = "F12") -> None:
            guard_kill(reason)
            self.release_all()

        guard.kill = kill_and_release  # releasing held input is part of the kill switch

    @staticmethod
    def _key(key: str) -> str:
        k = key.strip().lower()
        return KEY_ALIASES.get(k, k)

    def release_all(self) -> None:
        if pdi is None:
            return
        with self._lock:
            keys, buttons = list(self._held_keys), list(self._held_buttons)
            self._held_keys.clear()
            self._held_buttons.clear()
        for k in keys:
            try:
                pdi.keyUp(k)
            except Exception:
                pass
        for b in buttons:
            try:
                pdi.mouseUp(button=b)
            except Exception:
                pass

    def tap(self, key: str) -> None:
        k = self._key(key)
        self.guard.check("tap", key=k)
        pdi.press(k)

    def key_hold(self, key: str, ms: int) -> None:
        k = self._key(key)
        ms = max(0, min(int(ms), 30000))
        self.guard.check("key_hold", key=k, ms=ms)
        pdi.keyDown(k)
        with self._lock:
            self._held_keys.add(k)
        try:
            self.guard.interruptible_sleep(ms / 1000)
        finally:
            with self._lock:
                self._held_keys.discard(k)
            pdi.keyUp(k)

    def keys_hold(self, keys: list[str], ms: int) -> None:
        ks = [self._key(k) for k in keys]
        ms = max(0, min(int(ms), 30000))
        self.guard.check("keys_hold", keys=ks, ms=ms)
        for k in ks:
            pdi.keyDown(k)
            with self._lock:
                self._held_keys.add(k)
        try:
            self.guard.interruptible_sleep(ms / 1000)
        finally:
            for k in ks:
                with self._lock:
                    self._held_keys.discard(k)
                pdi.keyUp(k)

    def _to_abs(self, x: float, y: float) -> tuple[int, int]:
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise ValueError("click coordinates are normalised 0-1")
        return self.rect().to_abs(x, y)

    def move(self, x: float, y: float) -> None:
        ax, ay = self._to_abs(x, y)
        self.guard.check("move", point=(x, y))
        pdi.moveTo(ax, ay)

    def click(self, x: float, y: float, button: str = "left", hold_ms: int = 60) -> None:
        ax, ay = self._to_abs(x, y)
        self.guard.check("click", point=(x, y), button=button)
        pdi.moveTo(ax, ay)
        time.sleep(0.03)
        pdi.moveRel(1, 0, relative=True)  # a small move so the game registers hover before the press
        pdi.mouseDown(button=button)
        with self._lock:
            self._held_buttons.add(button)
        try:
            self.guard.interruptible_sleep(max(0, hold_ms) / 1000)
        finally:
            with self._lock:
                self._held_buttons.discard(button)
            pdi.mouseUp(button=button)

    def mouse_hold(self, ms: int, button: str = "left", x: float | None = None, y: float | None = None) -> None:
        point = None
        if x is not None and y is not None:
            ax, ay = self._to_abs(x, y)
            point = (x, y)
        self.guard.check("mouse_hold", point=point, button=button, ms=ms)
        if point:
            pdi.moveTo(ax, ay)
        pdi.mouseDown(button=button)
        with self._lock:
            self._held_buttons.add(button)
        try:
            self.guard.interruptible_sleep(max(0, min(int(ms), 30000)) / 1000)
        finally:
            with self._lock:
                self._held_buttons.discard(button)
            pdi.mouseUp(button=button)

    def turn(self, degrees: float, pitch: float = 0.0) -> None:
        """Rotate the camera with the right button held and relative mouse motion."""
        dx_total = int(round(degrees * self.px_per_deg))
        dy_total = int(round(pitch * self.px_per_deg))
        self.guard.check("turn", degrees=degrees, pitch=pitch)
        r = self.rect()
        pdi.moveTo(r.left + r.width // 2, r.top + r.height // 2)
        pdi.mouseDown(button="right")
        with self._lock:
            self._held_buttons.add("right")
        try:
            steps = max(1, max(abs(dx_total), abs(dy_total)) // max(1, self.turn_step_px))
            done_x = done_y = 0
            for s in range(1, steps + 1):
                self.guard.raise_if_stopped()
                tx, ty = dx_total * s // steps, dy_total * s // steps
                pdi.moveRel(tx - done_x, ty - done_y, relative=True)
                done_x, done_y = tx, ty
                time.sleep(self.turn_step_ms / 1000)
        finally:
            with self._lock:
                self._held_buttons.discard("right")
            pdi.mouseUp(button="right")

    def drag(self, x0: float, y0: float, x1: float, y1: float, ms: int = 400) -> None:
        """Press at one point, move to another and release: scrollbars, sliders, lists that ignore the wheel."""
        a, b = self._to_abs(x0, y0), self._to_abs(x1, y1)
        self.guard.check("drag", point=(x0, y0), to=(x1, y1))
        if self.guard.in_purchase_box((x1, y1)):
            raise ValueError("drag ends inside a purchase prompt")
        pdi.moveTo(*a)
        time.sleep(0.05)
        pdi.mouseDown(button="left")
        with self._lock:
            self._held_buttons.add("left")
        try:
            steps = max(4, ms // 25)
            for i in range(1, steps + 1):
                self.guard.raise_if_stopped()
                pdi.moveTo(a[0] + (b[0] - a[0]) * i // steps, a[1] + (b[1] - a[1]) * i // steps)
                time.sleep(ms / 1000 / steps)
        finally:
            with self._lock:
                self._held_buttons.discard("left")
            pdi.mouseUp(button="left")

    def look(self, dx: float, dy: float) -> None:
        """Relative mouse motion with no button held: aims first-person and scope views (mouse-locked cameras).
        dx, dy are in degrees, converted with pixels_per_degree."""
        tx, ty = int(round(dx * self.px_per_deg)), int(round(dy * self.px_per_deg))
        self.guard.check("look", dx=dx, dy=dy)
        steps = max(1, max(abs(tx), abs(ty)) // max(1, self.turn_step_px))
        done_x = done_y = 0
        for s in range(1, steps + 1):
            self.guard.raise_if_stopped()
            nx, ny = tx * s // steps, ty * s // steps
            pdi.moveRel(nx - done_x, ny - done_y, relative=True)
            done_x, done_y = nx, ny
            time.sleep(self.turn_step_ms / 1000)

    def zoom(self, steps: int, use_keys: bool = False) -> None:
        """Zoom the camera: positive steps zoom out, negative zoom in. Wheel over the view centre, or the O / I keys."""
        steps = max(-30, min(30, int(steps)))
        if not steps:
            return
        if use_keys:
            key = "o" if steps > 0 else "i"
            self.key_hold(key, 120 * abs(steps))
            return
        self.scroll(-steps, 0.5, 0.5)

    def scroll(self, n: int, x: float | None = None, y: float | None = None) -> None:
        n = max(-50, min(50, int(n)))
        point = (x, y) if x is not None and y is not None else None
        if point:
            ax, ay = self._to_abs(*point)
        self.guard.check("scroll", point=point, notches=n)
        if point:
            pdi.moveTo(ax, ay)
        for _ in range(abs(n)):
            self.guard.raise_if_stopped()
            _wheel(120 if n > 0 else -120)
            time.sleep(0.03)


def _wheel(delta: int) -> None:
    MOUSEEVENTF_WHEEL = 0x0800
    ctypes.windll.user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, ctypes.c_uint32(delta & 0xFFFFFFFF).value, 0)
