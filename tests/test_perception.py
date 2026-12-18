import numpy as np
import pytest

from playlab import purchase, screens
from playlab.skills import fit_curve, income_rate, safe_button
from playlab.vision import parse_json


def _img(seed):
    rng = np.random.default_rng(seed)
    base = rng.integers(0, 255, (18, 32, 3), dtype=np.uint8)
    return np.kron(base, np.ones((40, 40, 1), np.uint8))


def test_fingerprint_stable_under_small_noise():
    a = _img(1)
    b = a.copy()
    b[:20, :60] = 255  # a small HUD change
    assert screens.distance(screens.fingerprint(a), screens.fingerprint(b)) <= 6
    assert screens.distance(screens.fingerprint(a), screens.fingerprint(_img(2))) > 20


def test_cache_same_screen_one_call(tmp_path):
    cache = screens.ScreenCache(tmp_path / "c.json", 6)
    calls = []

    def describe(img):
        fp = screens.fingerprint(img)
        hit = cache.lookup(fp)
        if hit:
            return hit[1]
        calls.append(1)
        label = {"screen_type": "shop"}
        cache.store(fp, label)
        return label

    describe(_img(3))
    describe(_img(3))
    assert len(calls) == 1
    reloaded = screens.ScreenCache(tmp_path / "c.json", 6)
    assert reloaded.lookup(screens.fingerprint(_img(3)))


@pytest.mark.parametrize("text,hit", [
    ("Buy Item\nSpeed Coil\nBuy 400\nCancel", True),
    ("Would you like to buy this for 99 Robux?", True),
    ("Insufficient Robux\nGet Robux", True),
    ("Shop\nSword 250 Coins\nUpgrade", False),
    ("Daily reward\nClaim", False),
])
def test_purchase_text(text, hit):
    assert bool(purchase.classify_text(text)) is hit


def test_parse_vision_json_and_scale():
    d = parse_json('```json\n{"screen_type":"shop","buttons":[{"label":"X","box":[900,50,950,100],"kind":"close"}]}\n```')
    assert d["buttons"][0]["box"] == [0.9, 0.05, 0.95, 0.1]
    assert d["prices"] == []


def test_safe_button():
    assert safe_button({"label": "Shop", "kind": "nav", "box": [0, 0.4, 0.1, 0.5]})
    assert not safe_button({"label": "2x Coins", "kind": "buy_robux", "box": [0, 0.4, 0.1, 0.5]})
    assert not safe_button({"label": "Buy 99 R$", "kind": "action", "box": [0, 0.4, 0.1, 0.5]})
    assert not safe_button({"label": "Bad", "kind": "nav", "box": [0.5, 0.5, 0.4, 0.4]})
    for social in ("TRADE", "Invite Friends", "Send Request", "Report"):
        assert not safe_button({"label": social, "kind": "nav", "box": [0, 0.4, 0.1, 0.5]})


def test_onboarding_action_steps():
    from playlab.skills import _action_steps
    assert _action_steps({"type": "click", "box": [0.4, 0.4, 0.6, 0.6]}) == [{"do": "click", "x": 0.5, "y": 0.5}]
    assert _action_steps({"type": "walk", "turn_deg": -45, "ms": 900}) == [
        {"do": "turn", "deg": -45.0}, {"do": "hold", "key": "w", "ms": 900}]
    assert _action_steps({"type": "key", "key": "E"}) == [{"do": "tap", "key": "e"}]
    assert _action_steps({"type": "click", "box": [2, 2, 3, 3]})[0]["do"] == "wait"
    assert _action_steps({"type": "key", "key": "alt+f4"})[0]["do"] == "wait"


def test_fit_geometric():
    fit = fit_curve([(i, 100 * 1.5 ** i) for i in range(6)])
    assert fit["model"] == "geometric"
    assert fit["ratio"] == pytest.approx(1.5, rel=1e-3)


def test_fit_linear():
    fit = fit_curve([(i, 50 + 25 * i) for i in range(6)])
    assert fit["model"] == "linear"
    assert fit["step"] == pytest.approx(25)


def test_income_rate():
    assert income_rate([(0, 100), (30, 400), (60, 700)]) == pytest.approx(600)
    assert income_rate([(0, None)]) is None
