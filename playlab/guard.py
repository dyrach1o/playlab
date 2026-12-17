"""Every input passes through Guard.check before it is sent."""
from __future__ import annotations

import collections
import threading
import time
from typing import Callable

from .events import EventLog

MODES = ("observe", "pilot", "studio")


class GuardError(Exception):
    """An action was refused."""


class Killed(GuardError):
    """The kill switch is on."""


class SessionStopped(GuardError):
    """The session was stopped by a guard rule."""


class Guard:
    def __init__(self, cfg: dict, log: EventLog, procs, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        g = cfg.get("guard", {})
        self.max_per_second = int(g.get("max_actions_per_second", 20))
        self.max_per_session = int(g.get("max_actions_per_session", 5000))
        self.focus_wait = float(g.get("focus_wait_ms", 15000)) / 1000
        self.player_exe = g.get("player_exe", "RobloxPlayerBeta.exe")
        self.studio_exe = g.get("studio_exe", "RobloxStudioBeta.exe")
        self.log = log
        self.procs = procs
        self.clock = clock
        self.sleep = sleep
        self.mode = "observe"
        self.private_server_confirmed = False
        self.kill_event = threading.Event()
        self.killed_at: float | None = None
        self.stopped_reason: str | None = None
        self.count = 0
        self._recent: collections.deque[float] = collections.deque()
        self.purchase_boxes: list[tuple[float, float, float, float]] = []
        self._lock = threading.Lock()

    # configuration
    def configure(self, mode: str, private_server_confirmed: bool) -> None:
        if mode not in MODES:
            raise GuardError(f"unknown mode {mode!r}; use one of {MODES}")
        self.mode = mode
        self.private_server_confirmed = bool(private_server_confirmed) and mode == "pilot"
        self.kill_event.clear()
        self.killed_at = None
        self.stopped_reason = None
        self.count = 0
        self._recent.clear()
        self.purchase_boxes.clear()

    def allowed_targets(self) -> set[str]:
        if self.mode == "pilot":
            targets = {self.studio_exe.lower()}
            if self.private_server_confirmed:
                targets.add(self.player_exe.lower())
            return targets
        if self.mode == "studio":
            return {self.studio_exe.lower()}
        return set()

    # kill switch
    def kill(self, reason: str = "F12") -> None:
        if not self.kill_event.is_set():
            self.killed_at = self.clock()
            self.kill_event.set()
            self.log.log("kill", reason=reason)

    @property
    def killed(self) -> bool:
        return self.kill_event.is_set()

    def stop(self, reason: str) -> None:
        self.stopped_reason = reason
        self.kill(reason)

    def raise_if_stopped(self) -> None:
        if self.stopped_reason:
            raise SessionStopped(self.stopped_reason)
        if self.kill_event.is_set():
            raise Killed("kill switch is on")

    def interruptible_sleep(self, seconds: float) -> None:
        if self.kill_event.wait(timeout=max(0.0, seconds)):
            self.raise_if_stopped()

    # checks
    def _target_ok(self) -> tuple[bool, str]:
        exe = self.procs.foreground_exe()
        return exe.lower() in self.allowed_targets(), exe

    def check(self, action: str, point: tuple[float, float] | None = None, **detail) -> None:
        """Raise unless this action may be sent now. Blocks while focus is lost or the rate is full."""
        self.raise_if_stopped()
        if self.mode == "observe":
            self._refuse(action, "observe mode sends no input")
        if self.mode == "pilot" and not self.private_server_confirmed and self.procs.foreground_exe().lower() == self.player_exe.lower():
            self._refuse(action, "pilot on the Roblox client needs private_server_confirmed=true")
        if self.procs.count(self.player_exe) > 1:
            self.stop("second Roblox client detected")
            raise SessionStopped("second Roblox client detected")
        ok, exe = self._target_ok()
        if not ok:
            if exe.lower() == self.player_exe.lower():
                self._refuse(action, f"input to {exe} is refused in {self.mode} mode")
            self.log.log("pause", action=action, foreground=exe)
            deadline = self.clock() + self.focus_wait
            while not ok:
                if self.clock() > deadline:
                    self._refuse(action, f"target not in foreground (foreground: {exe or 'unknown'})")
                self.interruptible_sleep(0.05)
                ok, exe = self._target_ok()
            self.log.log("resume", action=action, foreground=exe)
        if point is not None and self.in_purchase_box(point):
            self._refuse(action, "point is inside a purchase prompt")
        with self._lock:
            if self.count >= self.max_per_session:
                self._refuse(action, f"session action budget of {self.max_per_session} used")
            now = self.clock()
            while self._recent and now - self._recent[0] >= 1.0:
                self._recent.popleft()
            if len(self._recent) >= self.max_per_second:
                wait = 1.0 - (now - self._recent[0])
                self._lock.release()
                try:
                    self.interruptible_sleep(wait)
                finally:
                    self._lock.acquire()
                now = self.clock()
                while self._recent and now - self._recent[0] >= 1.0:
                    self._recent.popleft()
            self._recent.append(now)
            self.count += 1
        self.log.log("action", action=action, point=point, n=self.count, **detail)

    def _refuse(self, action: str, why: str) -> None:
        self.log.log("refused", action=action, why=why)
        raise GuardError(why)

    def in_purchase_box(self, point: tuple[float, float]) -> bool:
        x, y = point
        return any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in self.purchase_boxes)

    def status(self) -> dict:
        return {"mode": self.mode, "private_server_confirmed": self.private_server_confirmed,
                "killed": self.killed, "stopped_reason": self.stopped_reason, "actions": self.count,
                "budget_left": self.max_per_session - self.count, "allowed_targets": sorted(self.allowed_targets())}
