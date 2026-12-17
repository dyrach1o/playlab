import pytest

from playlab.events import EventLog
from playlab.winutil import Rect


class FakeProcs:
    def __init__(self, foreground="RobloxPlayerBeta.exe", counts=None):
        self.foreground = foreground
        self.counts = counts or {"RobloxPlayerBeta.exe": 1}

    def foreground_exe(self):
        return self.foreground

    def count(self, exe):
        return self.counts.get(exe, 0)

    def window_for_exe(self, exe):
        return 1 if self.counts.get(exe) else 0

    def client_rect(self, hwnd):
        return Rect(0, 0, 1280, 720) if hwnd else None

    def focus(self, hwnd):
        return True

    def primary_rect(self):
        return Rect(0, 0, 1920, 1080)


class FakeKeys:
    """Stands in for the SendInput layer and records what would be sent."""

    def __init__(self):
        self.sent = []
        self.down = set()

    def press(self, k): self.sent.append(("press", k))
    def keyDown(self, k): self.down.add(k); self.sent.append(("down", k))
    def keyUp(self, k): self.down.discard(k); self.sent.append(("up", k))
    def moveTo(self, x, y): self.sent.append(("move", x, y))
    def moveRel(self, dx, dy, relative=True): self.sent.append(("rel", dx, dy))
    def mouseDown(self, button="left"): self.down.add(button); self.sent.append(("mdown", button))
    def mouseUp(self, button="left"): self.down.discard(button); self.sent.append(("mup", button))


CFG = {"guard": {"max_actions_per_second": 20, "max_actions_per_session": 5000, "focus_wait_ms": 300}}


@pytest.fixture
def log(tmp_path):
    lg = EventLog(tmp_path / "events.jsonl")
    yield lg
    lg.close()


@pytest.fixture
def fake_keys(monkeypatch):
    import playlab.input as inp

    fk = FakeKeys()
    monkeypatch.setattr(inp, "pdi", fk)
    return fk
