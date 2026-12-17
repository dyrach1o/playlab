import time

import pytest

from conftest import CFG, FakeProcs
from playlab.guard import Guard
from playlab.input import Input
from playlab.plan import MAX_STEPS, run_plan, validate
from playlab.winutil import Rect


class FakeSession:
    def __init__(self, log, procs=None):
        self.log = log
        self.guard = Guard(CFG, log, procs or FakeProcs())
        self.guard.configure("pilot", True)
        self.input = Input({}, self.guard, lambda: Rect(0, 0, 1280, 720))
        self.marks = []
        self.prompt = False

    def wait_for_change(self, timeout_ms):
        return {"changed": True, "after_ms": 10}

    def mark(self, label):
        self.marks.append(label)

    def ocr(self, roi):
        return {"text": "1.2K", "number": 1200.0}

    def purchase_check(self):
        return {"prompt": self.prompt}

    def focus_target(self):
        return True

    class capturer:
        @staticmethod
        def force_keyframe(label):
            pass


def test_validate_limits():
    with pytest.raises(ValueError):
        validate([])
    with pytest.raises(ValueError):
        validate([{"do": "tap", "key": "e"}] * (MAX_STEPS + 1))
    with pytest.raises(ValueError):
        validate([{"do": "teleport"}])


def test_square_walk(log, fake_keys):
    s = FakeSession(log)
    steps = []
    for i in range(4):
        steps += [{"do": "hold", "key": "w", "ms": 50}, {"do": "turn", "deg": 90}, {"do": "mark", "label": f"c{i}"}]
    res = run_plan(s, steps, default_gap_ms=0)
    assert res["error"] is None and res["done"] == 12
    assert s.marks == ["c0", "c1", "c2", "c3"]
    assert sum(1 for e in fake_keys.sent if e == ("down", "w")) == 4
    assert not fake_keys.down


def test_plan_stops_on_guard(log, fake_keys):
    s = FakeSession(log, FakeProcs(foreground="RobloxPlayerBeta.exe"))
    s.guard.configure("observe", False)
    res = run_plan(s, [{"do": "tap", "key": "e"}, {"do": "tap", "key": "f"}])
    assert res["done"] == 0 and "observe" in res["error"]
    assert fake_keys.sent == []


def test_plan_reports_purchase_prompt(log, fake_keys):
    s = FakeSession(log)
    s.prompt = True
    res = run_plan(s, [{"do": "click", "x": 0.5, "y": 0.5}], default_gap_ms=0)
    assert res["results"][0]["purchase_prompt"]["prompt"] is True


def test_camera_turn_zoom_and_keys(log, fake_keys, monkeypatch):
    import playlab.input as inp
    wheel = []
    monkeypatch.setattr(inp, "_wheel", lambda d: wheel.append(d))
    s = FakeSession(log)
    res = run_plan(s, [{"do": "turn", "deg": 45, "pitch": -10}, {"do": "zoom", "steps": 3},
                       {"do": "zoom", "steps": -2}, {"do": "tap", "key": "e"}, {"do": "zoom", "steps": 1, "keys": True}],
                   default_gap_ms=0)
    assert res["error"] is None
    assert wheel == [-120] * 3 + [120] * 2  # out = wheel back, in = wheel forward
    assert ("press", "e") in fake_keys.sent and ("down", "o") in fake_keys.sent
    assert ("mdown", "right") in fake_keys.sent and not fake_keys.down


def test_plan_ocr_step(log, fake_keys):
    s = FakeSession(log)
    res = run_plan(s, [{"do": "ocr", "roi": "coins"}])
    assert res["results"][0]["number"] == 1200.0


def test_kill_mid_plan(log, fake_keys):
    s = FakeSession(log)
    import threading
    threading.Timer(0.1, lambda: s.guard.kill("test")).start()
    t0 = time.monotonic()
    res = run_plan(s, [{"do": "hold", "key": "w", "ms": 3000}, {"do": "tap", "key": "e"}])
    assert time.monotonic() - t0 < 0.5
    assert res["done"] == 0 and res["error"]
