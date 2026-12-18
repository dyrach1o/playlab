"""run_plan: a list of up to 30 steps executed locally, with waits and checks between them."""
from __future__ import annotations

import time
from typing import Any

from .guard import GuardError

MAX_STEPS = 30

STEP_HELP = {
    "tap": "{do:'tap', key:'e'}",
    "hold": "{do:'hold', key:'w', ms:800}  or keys:['w','d']",
    "click": "{do:'click', x:0.5, y:0.5, button?:'left'}",
    "mouse_hold": "{do:'mouse_hold', ms:1500, x?:0.5, y?:0.5}",
    "turn": "{do:'turn', deg:90, pitch?:0}",
    "scroll": "{do:'scroll', n:-3, x?:0.5, y?:0.5}",
    "drag": "{do:'drag', x0:0.74, y0:0.3, x1:0.74, y1:0.5, ms?:400}  (scrollbars and sliders)",
    "look": "{do:'look', dx:20, dy:10}  (mouse move with no button, for scope and first-person aim; degrees)",
    "zoom": "{do:'zoom', steps:5}  (positive = out; keys?:true uses O/I)",
    "wait": "{do:'wait', ms:500}",
    "wait_change": "{do:'wait_change', timeout_ms:2000, expect?:true}",
    "mark": "{do:'mark', label:'shop_open'}",
    "ocr": "{do:'ocr', roi:'coins'}",
    "keyframe": "{do:'keyframe', label:'after_buy'}",
    "check_purchase": "{do:'check_purchase'}",
    "focus": "{do:'focus'}",
}


def validate(steps: list[dict[str, Any]]) -> None:
    if not isinstance(steps, list) or not steps:
        raise ValueError("steps must be a non-empty list")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"at most {MAX_STEPS} steps per plan")
    for i, s in enumerate(steps):
        if not isinstance(s, dict) or s.get("do") not in STEP_HELP:
            raise ValueError(f"step {i}: unknown step {s!r}; known: {sorted(STEP_HELP)}")


def run_plan(session, steps: list[dict[str, Any]], default_gap_ms: int = 120,
             purchase_check_after_click: bool = True) -> dict[str, Any]:
    validate(steps)
    inp, guard = session.input, session.guard
    t_start = time.time()
    session.log.log("plan_start", steps=len(steps))
    results: list[dict[str, Any]] = []
    error = None
    for i, s in enumerate(steps):
        do = s["do"]
        r: dict[str, Any] = {"i": i, "do": do}
        try:
            guard.raise_if_stopped()
            if do == "tap":
                inp.tap(s["key"])
            elif do == "hold":
                if "keys" in s:
                    inp.keys_hold(list(s["keys"]), int(s.get("ms", 500)))
                else:
                    inp.key_hold(s["key"], int(s.get("ms", 500)))
            elif do == "click":
                inp.click(float(s["x"]), float(s["y"]), s.get("button", "left"))
            elif do == "mouse_hold":
                inp.mouse_hold(int(s.get("ms", 500)), s.get("button", "left"), s.get("x"), s.get("y"))
            elif do == "turn":
                inp.turn(float(s.get("deg", 0)), float(s.get("pitch", 0)))
            elif do == "scroll":
                inp.scroll(int(s.get("n", -3)), s.get("x"), s.get("y"))
            elif do == "drag":
                inp.drag(float(s["x0"]), float(s["y0"]), float(s["x1"]), float(s["y1"]), int(s.get("ms", 400)))
            elif do == "look":
                inp.look(float(s.get("dx", 0)), float(s.get("dy", 0)))
            elif do == "zoom":
                inp.zoom(int(s.get("steps", 3)), bool(s.get("keys", False)))
            elif do == "wait":
                guard.interruptible_sleep(max(0, min(int(s.get("ms", 300)), 60000)) / 1000)
            elif do == "wait_change":
                w = session.wait_for_change(int(s.get("timeout_ms", 2000)))
                r.update(w)
                if s.get("expect") and not w.get("changed"):
                    r["warning"] = "expected a screen change, none seen"
            elif do == "mark":
                session.mark(str(s.get("label", f"step{i}")))
            elif do == "ocr":
                o = session.ocr(s["roi"])
                r.update({"text": o["text"], "number": o["number"]})
            elif do == "keyframe":
                session.capturer.force_keyframe(str(s.get("label", f"step{i}")))
            elif do == "check_purchase":
                r.update(session.purchase_check())
            elif do == "focus":
                r["focused"] = session.focus_target()
            if do in ("click", "mouse_hold") and purchase_check_after_click:
                guard.interruptible_sleep(0.35)
                pc = session.purchase_check()
                if pc.get("prompt"):
                    r["purchase_prompt"] = pc
            if do not in ("wait", "wait_change"):
                guard.interruptible_sleep(int(s.get("gap_ms", default_gap_ms)) / 1000)
            r["ok"] = True
        except GuardError as exc:
            r.update(ok=False, error=f"guard: {exc}")
            error = str(exc)
            results.append(r)
            break
        except Exception as exc:
            r.update(ok=False, error=f"{type(exc).__name__}: {exc}")
            results.append(r)
            if s.get("optional"):
                continue
            error = str(exc)
            break
        results.append(r)
    session.log.log("plan_end", done=len(results), error=error)
    return {"done": sum(1 for r in results if r.get("ok")), "of": len(steps), "error": error,
            "ms": int((time.time() - t_start) * 1000), "results": results, "since": t_start}
