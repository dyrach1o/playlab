import threading
import time

import pytest

from conftest import CFG, FakeProcs
from playlab.events import read_events
from playlab.guard import Guard, GuardError, Killed, SessionStopped
from playlab.input import Input
from playlab.winutil import Rect


def make(log, mode="pilot", confirmed=True, **procs_kw):
    g = Guard(CFG, log, FakeProcs(**procs_kw))
    g.configure(mode, confirmed)
    return g


def test_observe_mode_sends_nothing(log):
    g = make(log, mode="observe", confirmed=False)
    with pytest.raises(GuardError, match="observe"):
        g.check("tap")


def test_pilot_without_flag_refuses_client(log):
    g = make(log, mode="pilot", confirmed=False)
    with pytest.raises(GuardError, match="private_server_confirmed"):
        g.check("tap")


def test_pilot_with_flag_allows_client(log):
    g = make(log)
    g.check("tap")
    assert g.count == 1


def test_studio_mode_refuses_client(log):
    g = make(log, mode="studio", confirmed=True)
    with pytest.raises(GuardError):
        g.check("tap")


def test_studio_mode_allows_studio(log):
    g = make(log, mode="studio", foreground="RobloxStudioBeta.exe", counts={"RobloxStudioBeta.exe": 1})
    g.check("tap")


def test_wrong_window_refused_after_focus_wait(log):
    g = make(log, foreground="chrome.exe")
    t0 = time.monotonic()
    with pytest.raises(GuardError, match="foreground"):
        g.check("tap")
    assert time.monotonic() - t0 >= 0.25  # paused for focus_wait_ms first


def test_input_resumes_when_focus_returns(log):
    procs = FakeProcs(foreground="explorer.exe")
    g = Guard({"guard": {"focus_wait_ms": 2000}}, log, procs)
    g.configure("pilot", True)
    threading.Timer(0.2, lambda: setattr(procs, "foreground", "RobloxPlayerBeta.exe")).start()
    g.check("tap")
    kinds = [e["kind"] for e in read_events(log.path)]
    assert "pause" in kinds and "resume" in kinds


def test_second_client_stops_session(log):
    g = make(log, counts={"RobloxPlayerBeta.exe": 2})
    with pytest.raises(SessionStopped):
        g.check("tap")
    assert g.stopped_reason and g.killed
    with pytest.raises(SessionStopped):
        g.check("tap")


def test_purchase_box_refuses_click(log):
    g = make(log)
    g.purchase_boxes.append((0.3, 0.3, 0.7, 0.7))
    with pytest.raises(GuardError, match="purchase"):
        g.check("click", point=(0.5, 0.5))
    g.check("click", point=(0.1, 0.1))


def test_rate_limit_paces_to_20_per_second(log):
    g = make(log)
    t0 = time.monotonic()
    for _ in range(30):
        g.check("tap")
    assert time.monotonic() - t0 >= 0.9


def test_session_budget(log):
    g = Guard({"guard": {"max_actions_per_session": 5, "max_actions_per_second": 1000}}, log, FakeProcs())
    g.configure("pilot", True)
    for _ in range(5):
        g.check("tap")
    with pytest.raises(GuardError, match="budget"):
        g.check("tap")


def test_kill_switch_under_100ms(log, fake_keys):
    g = make(log)
    inp = Input({}, g, lambda: Rect(0, 0, 1280, 720))
    err = {}

    def hold():
        try:
            inp.key_hold("w", 5000)
        except Killed as exc:
            err["e"] = exc
            err["t"] = time.monotonic()

    th = threading.Thread(target=hold)
    th.start()
    time.sleep(0.2)
    assert "w" in fake_keys.down
    t_kill = time.monotonic()
    g.kill("test")
    th.join(timeout=1)
    assert "e" in err
    assert err["t"] - t_kill < 0.1
    assert "w" not in fake_keys.down  # released
    with pytest.raises(Killed):
        inp.tap("e")


def test_every_action_logged(log, fake_keys):
    g = make(log)
    inp = Input({}, g, lambda: Rect(0, 0, 1280, 720))
    inp.tap("e")
    inp.click(0.5, 0.5)
    actions = [e for e in read_events(log.path) if e["kind"] == "action"]
    assert [a["action"] for a in actions] == ["tap", "click"]
    assert ("move", 640, 360) in fake_keys.sent


def test_click_coordinates_must_be_normalised(log, fake_keys):
    g = make(log)
    inp = Input({}, g, lambda: Rect(0, 0, 1280, 720))
    with pytest.raises(ValueError):
        inp.click(640, 360)
