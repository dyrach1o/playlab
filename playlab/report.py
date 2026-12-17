"""Fill the teardown template from the session's files. Sections that need judgement are left as prompts."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from string import Template
from typing import Any

from . import numparse
from .settings import TEMPLATES_DIR

TODO = "_To fill: {}_"
WORDS = {
    "rebirth": re.compile(r"rebirth|prestige|reset for|ascend", re.I),
    "collection": re.compile(r"\bpets?\b|egg|hatch|index|collection|odds|chance|%|legendary|mythic|rarity", re.I),
    "social": re.compile(r"trade|friend|invite|party|leaderboard|group|chat|gift|clan|team", re.I),
    "retention": re.compile(r"daily|streak|reward|quest|spin|wheel|timer|playtime|login|season|limited|event|claim", re.I),
}


def _load(path: Path) -> Any:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _all_screens(ui: dict | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for region in (ui or {}).values():
        for s in region.get("screens", []):
            out.append(s)
            out.extend(s.get("tabs", []))
    return out


def _texts(screen: dict[str, Any]) -> list[str]:
    t = [screen.get("title") or "", screen.get("summary") or ""] + list(screen.get("text") or [])
    t += [b.get("label") or "" for b in screen.get("buttons", [])]
    t += [f"{p.get('item')} {p.get('price')} {p.get('currency')}" for p in screen.get("prices", [])]
    return [x for x in t if x]


def _matches(screens: list[dict[str, Any]], key: str) -> list[str]:
    rx = WORDS[key]
    hits = []
    for s in screens:
        found = sorted({x for x in _texts(s) if rx.search(x)})
        if found:
            hits.append(f"- **{s.get('title') or s.get('button')}**: " + "; ".join(found[:8]))
    return hits


def _fmt_s(sec: float | None) -> str:
    if sec is None:
        return "?"
    m, s = divmod(int(sec), 60)
    return f"{m}m {s:02d}s" if m else f"{s}s"


def build(session_dir: Path, game: str, compare_with: str = "our game") -> str:
    timeline = _load(session_dir / "timeline.json") or {}
    ui = _load(session_dir / "ui_map.json")
    loop = _load(session_dir / "play_loop.json")
    screens = _all_screens(ui)
    shops = [(_load(p) or {}) for p in sorted((session_dir / "shops").glob("*.json"))] if (session_dir / "shops").exists() else []
    curves = [(_load(p) or {}) for p in sorted((session_dir / "curves").glob("*.json"))] if (session_dir / "curves").exists() else []
    counts = timeline.get("counts", {})

    # UI inventory
    inv = []
    for region, data in (ui or {}).items():
        inv.append(f"### Region: {region}")
        home = data.get("home", {})
        if home.get("counters"):
            inv.append("HUD counters: " + ", ".join(f"{c.get('label')}={c.get('value')}" for c in home["counters"]))
        for s in data.get("screens", []):
            line = (f"- **{s.get('title') or s.get('button')}**: opened by `{s.get('button')}` at {s.get('at')}, "
                    f"type {s.get('screen_type')}, opens in {s.get('open_ms')} ms, closed by {s.get('closed_by')}. "
                    f"{s.get('summary') or ''}")
            inv.append(line)
            btns = ", ".join(sorted({b.get('label') or '?' for b in s.get('buttons', [])}))
            if btns:
                inv.append(f"  - buttons: {btns}")
            for t in s.get("tabs", []):
                inv.append(f"  - tab **{t.get('button')}**: {t.get('summary') or ''}")
            inv.append(f"  - screenshot: `{s.get('screenshot')}`")
        if data.get("skipped_unsafe"):
            inv.append("Not clicked (spend Robux): " + ", ".join(x or "?" for x in data["skipped_unsafe"]))
    ui_inventory = "\n".join(inv) or TODO.format("run map_ui")

    # currencies
    cur = []
    for roi, rate in (timeline.get("income_per_minute") or {}).items():
        pts = timeline.get("series", {}).get(roi, [])
        cur.append(f"- `{roi}`: {len(pts)} readings, {numparse.fmt(pts[0][1]) if pts else '?'} → "
                   f"{numparse.fmt(pts[-1][1]) if pts else '?'}, about {numparse.fmt(rate)}/min")
    currencies = "\n".join(cur) or TODO.format("calibrate a currency region and run play_loop")

    # prices and curves
    pc = []
    for shop in shops:
        pc.append(f"### Shop: {shop.get('screen')} ({len(shop.get('items', []))} items)")
        pc.append("| Item | Price | Currency |\n|---|---|---|")
        for it in shop.get("items", []):
            pc.append(f"| {it.get('item')} | {it.get('price')} | {it.get('currency')}{' (Robux)' if it.get('robux') else ''} |")
    for c in curves:
        fit = c.get("fit", {})
        desc = (f"geometric: base {numparse.fmt(fit.get('base'))} × {fit.get('ratio', 0):.3f}^level (R² {fit.get('r2', 0):.3f})"
                if fit.get("model") == "geometric" else
                f"linear: {numparse.fmt(fit.get('start'))} + {numparse.fmt(fit.get('step'))}·level (R² {fit.get('r2', 0):.3f})"
                if fit.get("model") == "linear" else fit.get("model", "?"))
        pc.append(f"### Upgrade: {c.get('upgrade')}: {desc}; stopped because: {c.get('stop')}")
        pc.append("| Level | Price | Currency before |\n|---|---|---|")
        for l in c.get("levels", []):
            pc.append(f"| {l.get('level')} | {numparse.fmt(l.get('price'))} | {numparse.fmt(l.get('currency_before'))} |")
    curves_md = "\n".join(pc) or TODO.format("run read_shop and measure_curve")

    # monetisation: everything priced in Robux, and skipped buttons
    mon = []
    for shop in shops:
        for it in shop.get("items", []):
            if it.get("robux"):
                mon.append(f"- {it.get('item')}: {it.get('price')} Robux (in shop {shop.get('screen')})")
    for region, data in (ui or {}).items():
        for label in data.get("skipped_unsafe", []):
            mon.append(f"- HUD button `{label}` ({region}) leads to a Robux offer")
    prompts = counts.get("purchase_prompt", 0)
    if prompts:
        mon.append(f"- {prompts} Robux purchase prompt(s) appeared during the session and were closed (see events.jsonl)")
    monetisation = "\n".join(mon) or TODO.format("no Robux offers recorded yet")

    # loop
    if loop:
        core = (f"Scripted loop ran {loop.get('rounds')} rounds in {_fmt_s(loop.get('seconds'))}; one round ≈ "
                f"{(loop.get('seconds') or 0) / max(1, loop.get('rounds') or 1):.1f}s. Income ≈ {numparse.fmt(loop.get('per_minute'))}/min.\n"
                + TODO.format("describe the loop in words: action, reward, sink"))
    else:
        core = TODO.format("run play_loop")

    onboarding = _load(session_dir / "onboarding.json") or {}
    t0 = (timeline.get("timeline") or [{}])[0].get("rel", 0) if timeline.get("timeline") else 0
    first = [(x.get("rel", 0), f"{x.get('type')} {x.get('label') or x.get('title') or x.get('screen_type') or ''}")
             for x in timeline.get("timeline", []) if x.get("type") in ("mark", "new_screen", "purchase_prompt")
             and x.get("rel", 0) <= 600]
    first += [(s.get("rel", 0) - t0, f"tutorial: {s.get('situation')} → {(s.get('action') or {}).get('type')}")
              for s in onboarding.get("steps", []) if s.get("rel", 0) <= 600]
    first = [f"- {_fmt_s(rel)}: {text}" for rel, text in sorted(first, key=lambda p: p[0])]
    if onboarding.get("loop_hints"):
        hints = "\n".join(f"- {h}" for h in dict.fromkeys(onboarding["loop_hints"]))
        core = ("Loop as read during onboarding:\n" + hints + "\n\n" + core) if loop else \
               ("Loop as read during onboarding:\n" + hints + "\n\n" + TODO.format("run play_loop to time it"))

    def section(key: str, hint: str) -> str:
        hits = _matches(screens, key)
        return "\n".join(hits) if hits else TODO.format(hint)

    values = {
        "game": game, "session": session_dir.name, "date": time.strftime("%Y-%m-%d"),
        "duration": _fmt_s(timeline.get("duration_s")), "actions": counts.get("action", 0),
        "new_screens": len(timeline.get("screens", {})),
        "snapshot": TODO.format("genre, one-line pitch, visits/likes from the game page"),
        "core_loop": core, "first_ten": "\n".join(first[:60]) or TODO.format("no marks in the first 10 minutes"),
        "ui_inventory": ui_inventory, "currencies": currencies, "curves": curves_md,
        "rebirth": section("rebirth", "no rebirth screen found"),
        "collection": section("collection", "no pets or collection found"),
        "monetisation": monetisation, "social": section("social", "no social features found"),
        "retention": section("retention", "no retention hooks found"),
        "feel": TODO.format("play 10 minutes in observe mode; describe animation, sound and juice in words only"),
        "compare_with": compare_with, "comparison": TODO.format(f"what {compare_with} does differently, system by system"),
        "do_not_copy": ("- Art, models, textures, icons and UI art\n- Names of the game, currencies, items, pets and places\n"
                        "- Sounds and music\n- Exact layout look and colours of screens\n"
                        "Use the reference for mechanics, pacing and structure only."),
        "next_session": _gaps(ui, shops, curves, loop, timeline),
    }
    text = Template((TEMPLATES_DIR / "teardown.md").read_text(encoding="utf-8")).safe_substitute(values)
    (session_dir / "teardown.md").write_text(text, encoding="utf-8")
    return text


def _gaps(ui, shops, curves, loop, timeline) -> str:
    gaps = []
    if not ui:
        gaps.append("- [ ] map_ui('all')")
    else:
        for region, data in ui.items():
            for e in data.get("errors", []):
                gaps.append(f"- [ ] retry screen: {e}")
            for s in data.get("screens", []):
                if s.get("closed_by") == "unknown":
                    gaps.append(f"- [ ] find how to close `{s.get('button')}`")
    if not shops:
        gaps.append("- [ ] read_shop on each shop")
    if not curves:
        gaps.append("- [ ] measure_curve on affordable upgrades")
    if not loop:
        gaps.append("- [ ] calibrate loop.steps and run play_loop(300)")
    if not (timeline or {}).get("income_per_minute"):
        gaps.append("- [ ] calibrate the currency region for income per minute")
    gaps.append("- [ ] 10 minutes of observe mode for feel notes")
    return "\n".join(gaps)
