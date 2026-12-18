"""Multi-step routines that run locally and return one summary."""
from __future__ import annotations

import re
import time
from typing import Any

from . import numparse, screens
from .guard import GuardError
from .plan import run_plan

REGION_FILTERS = {
    "left_bar": lambda b: _cx(b) < 0.22,
    "right_bar": lambda b: _cx(b) > 0.78,
    "bottom_bar": lambda b: _cy(b) > 0.78,
    "top_bar": lambda b: _cy(b) < 0.18,
    "all": lambda b: True,
}
UNSAFE_KINDS = {"buy_robux"}
UNSAFE_WORDS = re.compile(r"robux|r\$|premium|gamepass|game pass|purchase|gift|\bvip\b|starter pack|bundle", re.I)
# Anything that reaches other real players is never clicked: requests, messages and reports go to people.
SOCIAL_WORDS = re.compile(r"\btrade|invite|friend|\bchat\b|report|kick|\bsend\b|request|accept|\bduel\b|challenge", re.I)


def _cx(b): return (b["box"][0] + b["box"][2]) / 2


def _cy(b): return (b["box"][1] + b["box"][3]) / 2


def _center(b) -> tuple[float, float]:
    return round(_cx(b), 4), round(_cy(b), 4)


def safe_button(b: dict[str, Any]) -> bool:
    if b.get("kind") in UNSAFE_KINDS:
        return False
    if UNSAFE_WORDS.search(b.get("label", "")) or SOCIAL_WORDS.search(b.get("label", "")):
        return False
    box = b.get("box") or [0, 0, 0, 0]
    return len(box) == 4 and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1


def _fp_distance(session, a: str, b: str) -> int:
    from .screens import distance
    return distance(a, b)


def _home_fp(session) -> str:
    from .screens import fingerprint
    return fingerprint(session.frame())


def _close(session, screen: dict[str, Any], opener: dict[str, Any] | None, home_fp: str) -> str:
    """Close an opened screen: its X, then the button that opened it, then Esc. Returns the method used."""
    closers = [b for b in screen.get("buttons", []) if b.get("kind") == "close" and safe_button(b)]
    attempts: list[tuple[str, Any]] = []
    if closers:
        attempts.append(("x", closers[0]))
    if opener is not None:
        attempts.append(("toggle", opener))
    attempts.append(("esc", None))
    for method, btn in attempts:
        if method == "esc":
            session.input.tap("esc")
        else:
            session.input.click(*_center(btn))
        session.wait_for_change(1200)
        time.sleep(0.3)
        if _fp_distance(session, _home_fp(session), home_fp) <= 14:
            return method
        if method == "esc":
            # Esc may have opened the Roblox menu instead; a second Esc closes it.
            look = session.describe_screen(hint="checking whether the Roblox system menu is open")
            if look.get("screen_type") == "roblox_menu":
                session.input.tap("esc")
                session.wait_for_change(1000)
    return "unknown"


def _open_and_read(session, btn: dict[str, Any], hint: str) -> dict[str, Any]:
    session.input.click(*_center(btn))
    change = session.wait_for_change(2500)
    time.sleep(0.25)
    pc = session.purchase_check()
    screen = session.describe_screen(hint=hint)
    shot = f"{time.time() - session.log.t0:09.2f}_{re.sub(r'[^A-Za-z0-9]+', '_', btn.get('label', 'btn'))[:30]}.jpg"
    (session.dir / "screens").mkdir(exist_ok=True)
    (session.dir / "screens" / shot).write_bytes(session.screenshot())
    return {"button": btn.get("label"), "at": _center(btn), "changed": change.get("changed"),
            "open_ms": change.get("settled_ms"), "purchase_prompt": pc.get("prompt"),
            "screen_type": screen.get("screen_type"), "title": screen.get("title"),
            "summary": screen.get("summary"), "prices": screen.get("prices", []),
            "counters": screen.get("counters", []), "text": screen.get("text", [])[:30],
            "buttons": [{"label": b.get("label"), "kind": b.get("kind"), "at": _center(b)}
                        for b in screen.get("buttons", []) if b.get("box")],
            "fingerprint": screen.get("fingerprint"), "screenshot": f"screens/{shot}", "_raw": screen}


def map_ui(session, region: str = "all", depth: int = 1, max_buttons: int = 24) -> dict[str, Any]:
    if region not in REGION_FILTERS:
        raise ValueError(f"region must be one of {sorted(REGION_FILTERS)}")
    t0 = time.time()
    session.mark(f"map_ui_{region}_start")
    home = session.describe_screen(hint="the main game HUD with no menus open")
    for _ in range(3):  # start from the bare HUD: close whatever panel is still open
        if home.get("screen_type") not in ("menu", "shop", "dialog", "inventory", "purchase_prompt"):
            break
        closers = [b for b in home.get("buttons", []) if b.get("kind") == "close" and safe_button(b)]
        if closers:
            session.input.click(*_center(closers[0]))
        else:
            session.input.tap("esc")
        session.wait_for_change(1200)
        home = session.describe_screen(hint="the main game HUD with no menus open")
    home_fp = home["fingerprint"]
    candidates = [b for b in home.get("buttons", []) if safe_button(b) and b.get("kind") not in ("close",)
                  and b.get("region") != "world" and REGION_FILTERS[region](b)]
    skipped = [b.get("label") for b in home.get("buttons", []) if not safe_button(b)]
    nodes: list[dict[str, Any]] = []
    errors: list[str] = []
    for btn in candidates[:max_buttons]:
        try:
            node = _open_and_read(session, btn, hint=f"opened by the HUD button '{btn.get('label')}'")
            raw = node.pop("_raw")
            node["tabs"] = []
            if depth >= 1 and node["changed"]:
                tabs = [b for b in raw.get("buttons", []) if b.get("kind") == "tab" and safe_button(b)]
                for tab in tabs[:10]:
                    sub = _open_and_read(session, tab, hint=f"tab '{tab.get('label')}' inside '{node.get('title')}'")
                    sub.pop("_raw")
                    node["tabs"].append(sub)
            node["closed_by"] = _close(session, raw, btn, home_fp) if node["changed"] else "nothing opened"
            nodes.append(node)
        except GuardError:
            raise
        except Exception as exc:
            errors.append(f"{btn.get('label')}: {exc}")
    ui = {"game": session.game, "region": region, "home": {
        "summary": home.get("summary"), "counters": home.get("counters", []),
        "buttons": [{"label": b.get("label"), "kind": b.get("kind"), "region": b.get("region"), "at": _center(b)}
                    for b in home.get("buttons", []) if b.get("box")]},
        "screens": nodes, "skipped_unsafe": skipped, "errors": errors}
    existing = {}
    path = session.dir / "ui_map.json"
    if path.exists():
        import json
        existing = json.loads(path.read_text(encoding="utf-8"))
    existing[region] = ui
    session.write_json("ui_map.json", existing)
    session.mark(f"map_ui_{region}_end")
    return {"screens": len(nodes), "tabs": sum(len(n["tabs"]) for n in nodes), "skipped_unsafe": skipped,
            "errors": errors, "ms": int((time.time() - t0) * 1000), "file": str(path), "since": t0,
            "titles": [n.get("title") or n.get("button") for n in nodes]}


def _find_button(screen: dict[str, Any], label: str) -> dict[str, Any] | None:
    lab = label.lower()
    for b in screen.get("buttons", []):
        if lab in (b.get("label") or "").lower() and b.get("box"):
            return b
    return None


def read_shop(session, screen: str, max_pages: int = 12, open_first: bool = True) -> dict[str, Any]:
    """Open a shop by its HUD button label (or use the open one), scroll to the end, collect every item."""
    t0 = time.time()
    session.mark(f"read_shop_{screen}_start")
    if open_first:
        home = session.describe_screen(hint="main HUD")
        btn = _find_button(home, screen)
        if btn is None or not safe_button(btn):
            raise ValueError(f"no safe HUD button labelled like {screen!r}")
        session.input.click(*_center(btn))
        session.wait_for_change(2500)
        session.purchase_check()
    items: dict[str, dict[str, Any]] = {}
    pages = 0
    last_fp = None
    for _ in range(max_pages):
        look = session.describe_screen(hint=f"shop '{screen}', list every item, its price and effect")
        pages += 1
        for p in look.get("prices", []):
            name = (p.get("item") or "").strip()
            if name and name not in items:
                p = dict(p)
                p["value"] = numparse.parse_number(str(p.get("price", "")))
                p["robux"] = bool(re.search(r"robux|r\$", str(p.get("currency", "")), re.I))
                items[name] = p
        if last_fp is not None and look["fingerprint"] == last_fp:
            break
        last_fp = look["fingerprint"]
        panel = [b for b in look.get("buttons", []) if b.get("region") == "panel" and b.get("box")]
        if panel:
            xs = [_cx(b) for b in panel]
            ys = [_cy(b) for b in panel]
            sx, sy = sum(xs) / len(xs), sum(ys) / len(ys)
        else:
            sx, sy = 0.5, 0.5
        session.input.scroll(-4, sx, sy)
        if not session.wait_for_change(1200).get("changed"):
            break
    data = {"screen": screen, "pages": pages, "items": list(items.values())}
    shops = session.dir / "shops"
    shops.mkdir(exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9]+", "_", screen).strip("_") or "shop"
    session.write_json(f"shops/{name}.json", data)
    session.mark(f"read_shop_{screen}_end")
    return {"items": len(data["items"]), "pages": pages, "file": f"shops/{name}.json",
            "ms": int((time.time() - t0) * 1000), "since": t0, "table": data["items"][:60]}


def measure_curve(session, upgrade: str, currency_roi: str, max_levels: int = 15,
                  price_roi: str | None = None) -> dict[str, Any]:
    """Buy an upgrade with free currency while affordable; record price and effect at each level."""
    t0 = time.time()
    session.mark(f"curve_{upgrade}_start")
    levels: list[dict[str, Any]] = []
    stop_reason = "max levels"
    for lvl in range(max_levels):
        look = session.describe_screen(hint=f"upgrade '{upgrade}': read its price, level and effect", force=lvl > 0)
        btn = _find_button(look, upgrade)
        price_entry = next((p for p in look.get("prices", []) if upgrade.lower() in (p.get("item") or "").lower()), None)
        if btn is None or price_entry is None:
            stop_reason = "upgrade or its price not visible"
            break
        if re.search(r"robux|r\$", str(price_entry.get("currency", "")), re.I) or not safe_button(btn):
            stop_reason = "costs Robux: not bought"
            break
        price = numparse.parse_number(str(price_entry.get("price")))
        if price_roi:
            price = session.ocr(price_roi).get("number") or price
        money = session.ocr(currency_roi).get("number")
        entry = {"level": lvl, "price": price, "currency_before": money, "price_text": price_entry.get("price"),
                 "effect": [t for t in look.get("text", []) if upgrade.lower() in t.lower()][:3]}
        if money is None or price is None:
            stop_reason = "could not read currency or price"
            levels.append(entry)
            break
        if money < price:
            stop_reason = "cannot afford"
            levels.append(entry)
            break
        session.input.click(*_center(btn))
        session.wait_for_change(1500)
        pc = session.purchase_check()
        if pc.get("prompt"):
            stop_reason = "a Robux prompt appeared and was closed"
            levels.append(entry)
            break
        entry["currency_after"] = session.ocr(currency_roi).get("number")
        levels.append(entry)
    fit = fit_curve([(l["level"], l["price"]) for l in levels if l.get("price")])
    data = {"upgrade": upgrade, "levels": levels, "stop": stop_reason, "fit": fit}
    (session.dir / "curves").mkdir(exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9]+", "_", upgrade).strip("_") or "upgrade"
    session.write_json(f"curves/{name}.json", data)
    session.mark(f"curve_{upgrade}_end")
    return {**data, "ms": int((time.time() - t0) * 1000), "since": t0}


def fit_curve(points: list[tuple[float, float]]) -> dict[str, Any]:
    pts = [(x, y) for x, y in points if y and y > 0]
    if len(pts) < 2:
        return {"model": "insufficient data", "n": len(pts)}
    import numpy as np
    xs = np.array([p[0] for p in pts], float)
    ys = np.array([p[1] for p in pts], float)
    ratios = ys[1:] / ys[:-1]
    b, log_a = np.polyfit(xs, np.log(ys), 1)
    geo_pred = np.exp(log_a + b * xs)
    m, c = np.polyfit(xs, ys, 1)
    lin_pred = m * xs + c

    def r2(pred):
        ss = float(np.sum((ys - ys.mean()) ** 2)) or 1e-9
        return 1 - float(np.sum((ys - pred) ** 2)) / ss

    geo = {"model": "geometric", "base": float(np.exp(log_a)), "ratio": float(np.exp(b)), "r2": r2(geo_pred)}
    lin = {"model": "linear", "start": float(c), "step": float(m), "r2": r2(lin_pred)}
    best = geo if geo["r2"] >= lin["r2"] else lin
    return {**best, "alternatives": [geo, lin], "mean_ratio": float(ratios.mean()), "n": len(pts)}


def play_loop(session, seconds: int = 300, currency_roi: str | None = None, sample_s: float = 5.0) -> dict[str, Any]:
    """Repeat the game's calibrated loop plan (game yaml: loop.steps) and log currency over time."""
    loop = session.game_cfg.get("loop") or {}
    steps = loop.get("steps")
    if not steps:
        raise ValueError("no loop.steps in this game's yaml; calibrate the core action first")
    currency_roi = currency_roi or loop.get("currency_roi")
    t0 = time.time()
    session.mark("play_loop_start")
    series: list[tuple[float, float | None]] = []
    rounds = 0
    last_sample = 0.0
    error = None
    while time.time() - t0 < seconds:
        if currency_roi and time.time() - last_sample >= sample_s:
            series.append((round(time.time() - t0, 2), session.ocr(currency_roi).get("number")))
            last_sample = time.time()
        res = run_plan(session, steps)
        rounds += 1
        if res["error"]:
            error = res["error"]
            break
    if currency_roi:
        series.append((round(time.time() - t0, 2), session.ocr(currency_roi).get("number")))
    session.mark("play_loop_end")
    rate = income_rate(series)
    data = {"seconds": round(time.time() - t0, 1), "rounds": rounds, "series": series, "per_minute": rate,
            "error": error}
    session.write_json("play_loop.json", data)
    return {**data, "since": t0}


def income_rate(series: list[tuple[float, float | None]]) -> float | None:
    pts = [(t, v) for t, v in series if v is not None]
    if len(pts) < 2:
        return None
    import numpy as np
    ts = np.array([p[0] for p in pts], float)
    vs = np.array([p[1] for p in pts], float)
    slope = np.polyfit(ts, vs, 1)[0]
    return float(slope * 60)


def _action_steps(act: dict[str, Any]) -> list[dict[str, Any]]:
    kind = act.get("type")
    box = act.get("box") or []
    ms = max(200, min(int(act.get("ms") or 1200), 6000))
    if kind in ("click", "hold_click"):
        if len(box) != 4 or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
            return [{"do": "wait", "ms": 500}]
        x, y = round((box[0] + box[2]) / 2, 4), round((box[1] + box[3]) / 2, 4)
        if kind == "click":
            return [{"do": "click", "x": x, "y": y}]
        return [{"do": "mouse_hold", "x": x, "y": y, "ms": ms}]
    if kind == "walk":
        steps: list[dict[str, Any]] = []
        turn = float(act.get("turn_deg") or 0)
        if abs(turn) >= 5:
            steps.append({"do": "turn", "deg": max(-180.0, min(180.0, turn))})
        key = str(act.get("key") or "w").lower()
        steps.append({"do": "hold", "key": key if key in ("w", "a", "s", "d") else "w", "ms": ms})
        return steps
    if kind == "aim_shoot":
        # Scope or first-person aim: move the view so the target box sits under the screen centre, nudge the mouse so
        # the game registers the hover, then fire. deg_per_view is how far one look-degree shifts the view (game yaml).
        if len(box) != 4:
            return [{"do": "wait", "ms": 300}]
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        per = act.get("_view_per_deg") or (0.0046, 0.0084)
        dx, dy = (cx - 0.5) / per[0], (cy - 0.5) / per[1]
        return [{"do": "look", "dx": round(dx, 1), "dy": round(dy, 1)}, {"do": "wait", "ms": 120},
                {"do": "look", "dx": 0.4, "dy": 0}, {"do": "mouse_hold", "ms": 150}, {"do": "wait", "ms": 600}]
    if kind == "camera":
        steps = []
        turn, pitch = float(act.get("turn_deg") or 0), float(act.get("pitch_deg") or 0)
        if abs(turn) >= 5 or abs(pitch) >= 5:
            steps.append({"do": "turn", "deg": max(-180.0, min(180.0, turn)), "pitch": max(-60.0, min(60.0, pitch))})
        if act.get("zoom"):
            steps.append({"do": "zoom", "steps": max(-10, min(10, int(act["zoom"])))})
        return steps or [{"do": "wait", "ms": 300}]
    if kind == "key" and act.get("key"):
        key = str(act["key"]).lower()
        if len(key) == 1 or key in ("space", "shift", "tab", "enter", "e", "f", "q", "r"):
            return [{"do": "tap", "key": key}]
    return [{"do": "wait", "ms": ms}]


def follow_onboarding(session, max_steps: int = 30, seconds: int = 300, keep_playing: bool = False,
                      currency_roi: str | None = None) -> dict[str, Any]:
    """Look, decide the next tutorial input with the vision model, do it through the guard, repeat until done.
    keep_playing: carry on with the core activity after the tutorial (autoplay), logging the currency region."""
    t0 = time.time()
    session.mark("autoplay_start" if keep_playing else "onboarding_start")
    series: list[tuple[float, float | None]] = []
    history: list[str] = []
    log: list[dict[str, Any]] = []
    loop_hints: list[str] = []
    done = False
    stuck = 0
    last_fp = None
    error = None
    from .screens import fingerprint
    for i in range(max_steps):
        if time.time() - t0 > seconds:
            break
        session.wait_target_front()
        if currency_roi:
            try:
                series.append((round(time.time() - t0, 1), session.ocr(currency_roi).get("number")))
            except Exception:
                pass
        frame = session.frame()
        fp = fingerprint(frame)
        known = session.playbook.lookup(fp)
        if known:  # this screen was solved before: replay without a model call
            decision = {"situation": known["situation"], "action": dict(known["action"]), "source": "playbook"}
        else:
            try:
                decision = session.vision.next_action(frame, history)
                decision["source"] = "vision"
            except Exception as exc:  # one bad reply should not end the run
                session.log.log("onboarding_skip", error=str(exc)[:200])
                session.guard.interruptible_sleep(1.0)
                continue
        act = decision.get("action") or {}
        if decision.get("loop_hint"):
            loop_hints.append(decision["loop_hint"])
        entry = {"i": i, "rel": round(time.time() - session.log.t0, 2), "situation": decision.get("situation"),
                 "action": act, "tutorial_active": decision.get("tutorial_active"), "source": decision["source"]}
        session.log.log("onboarding_step", **entry)
        log.append(entry)
        if decision.get("done") and not keep_playing:
            done = True
            break
        if UNSAFE_WORDS.search(str(act.get("reason", ""))) or SOCIAL_WORDS.search(str(act.get("reason", ""))):
            act = {"type": "wait", "ms": 500}
        if act.get("type") == "aim_shoot":
            act["_view_per_deg"] = (session.game_cfg.get("aim") or {}).get("view_per_deg")
        res = run_plan(session, _action_steps(act) + [{"do": "wait_change", "timeout_ms": 1500}],
                       purchase_check_after_click=act.get("type") != "aim_shoot")
        history.append(f"{act.get('type')} {act.get('key') or act.get('box') or act.get('turn_deg') or ''}".strip())
        if res["error"]:
            error = res["error"]
            break
        after = fingerprint(session.frame())
        progressed = screens.distance(fp, after) > 12
        session.playbook.record(fp, str(decision.get("situation") or ""), act, progressed)
        entry["progressed"] = progressed
        stuck = stuck + 1 if fp == last_fp else 0
        last_fp = fp
        if stuck >= 4:
            error = "screen did not change for 4 steps"
            break
    name = "autoplay" if keep_playing else "onboarding"
    session.write_json(f"{name}.json", {"steps": log, "done": done, "loop_hints": loop_hints, "error": error,
                                        "currency": series, "per_minute": income_rate(series)})
    session.mark(f"{name}_end")
    return {"steps": len(log), "done": done, "error": error, "loop_hints": loop_hints[-3:],
            "from_playbook": sum(1 for s in log if s.get("source") == "playbook"), "playbook_size": len(session.playbook),
            "currency": series[-12:], "per_minute": income_rate(series),
            "seconds": round(time.time() - t0, 1), "since": t0,
            "situations": [s["situation"] for s in log][-12:]}


DEFAULT_TAGS = ["COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "MYTHIC", "SECRET", "ANCIENT", "DIVINE",
                "ETHEREAL", "COSMIC", "ETERNAL"]


def scope_hunt(session, seconds: int = 300, currency_roi: str | None = None, max_catches: int = 0) -> dict[str, Any]:
    """Crosshair games: sweep the aim, read the centre with OCR, fire when a target tag sits on the crosshair.
    Runs locally with no model calls. Settings in the game yaml under hunt: (tags, centre, continue_words, sweep)."""
    from . import imaging, ocr
    cfg = session.game_cfg.get("hunt") or {}
    tags = [t.upper() for t in cfg.get("tags", DEFAULT_TAGS)]
    centre = cfg.get("centre", [0.36, 0.36, 0.64, 0.58])
    cont_words = [w.upper() for w in cfg.get("continue_words", ["CLICK TO CONTINUE", "TAP TO CONTINUE"])]
    sweep = float(cfg.get("sweep_deg", 1.2))
    sweep_span = int(cfg.get("sweep_steps", 40))
    rows = [float(x) for x in cfg.get("pitch_rows", [0.0, 4.0, -4.0])]
    tag_re = re.compile(r"\b(" + "|".join(sorted(map(re.escape, tags), key=len, reverse=True)) + r")\b")
    t0 = time.time()
    session.mark("hunt_start")
    shots = catches = 0
    events: list[dict[str, Any]] = []
    series: list[tuple[float, float | None]] = []
    direction, step_i, row_i = 1, 0, 0
    last_sample = 0.0
    if rows[0]:
        session.input.look(0, rows[0])  # start on the first row (rows are offsets from the starting aim)
    while time.time() - t0 < seconds:
        session.wait_target_front()
        if currency_roi and time.time() - last_sample > 10:
            series.append((round(time.time() - t0, 1), session.ocr(currency_roi, log=True).get("number")))
            last_sample = time.time()
        frame = session.frame()
        # a reveal screen waits for a click
        bottom = ocr.read(imaging.crop_norm(frame, [0.3, 0.84, 0.7, 0.99]), session.ocr_engine).text.upper()
        if any(w in bottom for w in cont_words):
            catches += 1
            events.append({"rel": round(time.time() - t0, 1), "event": "reveal"})
            session.capturer.force_keyframe(f"catch_{catches}")
            session.input.click(0.5, 0.6)
            session.guard.interruptible_sleep(1.0)
            if max_catches and catches >= max_catches:
                break
            continue
        text = ocr.read(imaging.crop_norm(frame, centre), session.ocr_engine, upscale=1).text.upper()
        m = tag_re.search(text)
        if m:
            session.input.look(0.4, 0)  # small nudge so the game registers the hover
            session.input.mouse_hold(150)
            shots += 1
            events.append({"rel": round(time.time() - t0, 1), "event": "shot", "tag": m.group(1)})
            session.log.log("hunt_shot", tag=m.group(1))
            session.guard.interruptible_sleep(2.5)
            continue
        session.input.look(sweep * direction, 0)
        step_i += 1
        if step_i >= sweep_span:
            step_i, direction = 0, -direction
            row_i = (row_i + 1) % len(rows)
            nxt = rows[row_i] - rows[row_i - 1]
            if nxt:
                session.input.look(0, nxt)
        session.guard.interruptible_sleep(0.06)
    if currency_roi:
        series.append((round(time.time() - t0, 1), session.ocr(currency_roi).get("number")))
    data = {"seconds": round(time.time() - t0, 1), "shots": shots, "catches": catches,
            "catches_per_minute": round(catches / max(1e-6, (time.time() - t0) / 60), 2),
            "currency": series, "per_minute": income_rate(series), "events": events}
    session.write_json("hunt.json", data)
    session.mark("hunt_end")
    return {**{k: v for k, v in data.items() if k != "events"}, "since": t0}


def explore(session, seconds: int = 120, leg_ms: int = 900, run_key: str | None = None) -> dict[str, Any]:
    """Walk a widening square from the spawn point; keyframes record what comes into view."""
    t0 = time.time()
    session.mark("explore_start")
    leg = 1
    legs = 0
    error = None
    while time.time() - t0 < seconds:
        for _ in range(2):
            steps: list[dict[str, Any]] = []
            if run_key:
                steps.append({"do": "hold", "keys": ["w", run_key], "ms": leg_ms * leg})
            else:
                steps.append({"do": "hold", "key": "w", "ms": leg_ms * leg})
            steps += [{"do": "keyframe", "label": f"leg{legs}"}, {"do": "turn", "deg": 90},
                      {"do": "wait", "ms": 200}]
            res = run_plan(session, steps, purchase_check_after_click=False)
            legs += 1
            if res["error"]:
                error = res["error"]
                break
            if time.time() - t0 >= seconds:
                break
        if error:
            break
        leg += 1
    session.mark("explore_end")
    return {"legs": legs, "seconds": round(time.time() - t0, 1), "error": error, "since": t0}
