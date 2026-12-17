"""Window and process queries (Windows), with a portable fallback for tests."""
from __future__ import annotations

import sys
from dataclasses import dataclass

import psutil

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


@dataclass
class Rect:
    left: int
    top: int
    width: int
    height: int

    def to_abs(self, nx: float, ny: float) -> tuple[int, int]:
        return int(self.left + nx * self.width), int(self.top + ny * self.height)

    def as_tuple(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.width, self.height


class Processes:
    """Real system queries. Tests swap this for a fake with the same methods."""

    def foreground_hwnd(self) -> int:
        if not IS_WINDOWS:
            return 0
        return int(user32.GetForegroundWindow() or 0)

    def pid_of(self, hwnd: int) -> int:
        if not IS_WINDOWS or not hwnd:
            return 0
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        return int(pid.value)

    def exe_of(self, pid: int) -> str:
        if not pid:
            return ""
        try:
            return psutil.Process(pid).name()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return ""

    def foreground_exe(self) -> str:
        return self.exe_of(self.pid_of(self.foreground_hwnd()))

    def count(self, exe: str) -> int:
        n = 0
        for proc in psutil.process_iter(["name"]):
            if (proc.info.get("name") or "").lower() == exe.lower():
                n += 1
        return n

    def window_for_exe(self, exe: str) -> int:
        """Largest visible top-level window owned by a process named exe."""
        if not IS_WINDOWS:
            return 0
        found: list[tuple[int, int]] = []
        names: dict[int, str] = {}

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = self.pid_of(hwnd)
            if pid not in names:
                names[pid] = self.exe_of(pid)
            if names[pid].lower() == exe.lower():
                r = self.client_rect(hwnd)
                if r and r.width > 200 and r.height > 200:
                    found.append((r.width * r.height, int(hwnd)))
            return True

        user32.EnumWindows(cb, 0)
        if not found:
            return 0
        return max(found)[1]

    def client_rect(self, hwnd: int) -> Rect | None:
        if not IS_WINDOWS or not hwnd:
            return None
        rc = wintypes.RECT()
        if not user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rc)):
            return None
        pt = wintypes.POINT(0, 0)
        user32.ClientToScreen(wintypes.HWND(hwnd), ctypes.byref(pt))
        return Rect(pt.x, pt.y, rc.right - rc.left, rc.bottom - rc.top)

    def focus(self, hwnd: int) -> bool:
        if not IS_WINDOWS or not hwnd:
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)
        if user32.SetForegroundWindow(hwnd):
            return True
        # Windows only lets the process that received the last input change the foreground; a lone Alt
        # press counts as that input.
        VK_MENU, KEYUP = 0x12, 0x0002
        user32.keybd_event(VK_MENU, 0, 0, 0)
        user32.keybd_event(VK_MENU, 0, KEYUP, 0)
        ok = bool(user32.SetForegroundWindow(hwnd))
        return ok or self.pid_of(self.foreground_hwnd()) == self.pid_of(hwnd)

    def primary_rect(self) -> Rect:
        if IS_WINDOWS:
            return Rect(0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))
        return Rect(0, 0, 1920, 1080)
