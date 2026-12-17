"""After-session analysis: timeline, OCR series, timings measured from the recorded video."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .events import read_events
from .skills import income_rate


def _video_t0(events: list[dict[str, Any]]) -> float | None:
    for e in events:
        if e["kind"] == "record_start":
            return float(e.get("video_t0") or e["t"])
    return None


def analyze_session(session_dir: Path) -> dict[str, Any]:
    events = read_events(session_dir / "events.jsonl")
    if not events:
        raise FileNotFoundError(f"no events in {session_dir}")
    t0 = events[0]["t"]
    timeline: list[dict[str, Any]] = []
    series: dict[str, list[tuple[float, float]]] = defaultdict(list)
    screens_seen: dict[str, dict[str, Any]] = {}
    counts: dict[str, int] = defaultdict(int)
    for e in events:
        k = e["kind"]
        counts[k] += 1
        rel = round(e["t"] - t0, 2)
        if k == "mark":
            timeline.append({"rel": rel, "type": "mark", "label": e.get("label")})
        elif k == "describe" and not e.get("cached"):
            timeline.append({"rel": rel, "type": "new_screen", "screen_type": e.get("screen_type"),
                             "title": e.get("title"), "fp": e.get("fp")})
            screens_seen[e.get("fp")] = {"first_rel": rel, "screen_type": e.get("screen_type"), "title": e.get("title")}
        elif k == "describe":
            fp = e.get("fp")
            if fp not in screens_seen:
                screens_seen[fp] = {"first_rel": rel, "screen_type": e.get("screen_type"), "title": None}
        elif k == "ocr" and e.get("value") is not None:
            roi = e.get("roi")
            if isinstance(roi, str):
                series[roi].append((rel, float(e["value"])))
        elif k in ("purchase_prompt", "kill", "refused", "pause", "resume", "plan_start", "plan_end", "record_error"):
            timeline.append({"rel": rel, "type": k, **{x: e[x] for x in ("reason", "why", "error", "steps", "done")
                                                        if x in e}})
        elif k == "keyframe":
            timeline.append({"rel": rel, "type": "keyframe", "file": e.get("file"), "reason": e.get("reason")})
    duration = round(events[-1]["t"] - t0, 1)
    rates = {roi: income_rate(pts) for roi, pts in series.items()}
    data = {"duration_s": duration, "counts": dict(counts), "video_t0_rel": None,
            "screens": screens_seen, "series": {k: v for k, v in series.items()}, "income_per_minute": rates,
            "marks": [x for x in timeline if x["type"] == "mark"], "timeline": timeline}
    vt0 = _video_t0(events)
    if vt0 is not None:
        data["video_t0_rel"] = round(vt0 - t0, 2)
    (session_dir / "timeline.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    return {"duration_s": duration, "events": len(events), "new_screens": len(screens_seen),
            "keyframes": counts.get("keyframe", 0), "actions": counts.get("action", 0),
            "purchase_prompts": counts.get("purchase_prompt", 0), "income_per_minute": rates,
            "marks": [m["label"] for m in data["marks"]], "file": str(session_dir / "timeline.json")}


def _find_mark(events: list[dict[str, Any]], label: str, after: float | None = None) -> dict[str, Any] | None:
    for e in events:
        if e["kind"] == "mark" and e.get("label") == label and (after is None or e["t"] >= after):
            return e
    return None


def motion_profile(video: Path, start_s: float, end_s: float, step_frames: int = 1) -> list[tuple[float, float]]:
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        return []
    cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, start_s) * 1000)
    prev = None
    out: list[tuple[float, float]] = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
        if t > end_s:
            break
        g = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 90)).astype(np.float32) / 255
        if prev is not None:
            out.append((round(t, 3), float(np.mean(np.abs(g - prev)))))
        prev = g
    cap.release()
    return out


def measure_timing(session_dir: Path, mark_a: str, mark_b: str | None = None, threshold: float = 0.004,
                   settle_s: float = 0.3, window_s: float = 6.0) -> dict[str, Any]:
    """Time between two marks, plus from the video: how soon the screen reacted after mark_a and how long it moved."""
    events = read_events(session_dir / "events.jsonl")
    a = _find_mark(events, mark_a)
    if a is None:
        raise KeyError(f"mark {mark_a!r} not found")
    out: dict[str, Any] = {"mark_a": mark_a}
    end_t = a["t"] + window_s
    if mark_b:
        b = _find_mark(events, mark_b, after=a["t"])
        if b is None:
            raise KeyError(f"mark {mark_b!r} not found after {mark_a!r}")
        out["between_marks_s"] = round(b["t"] - a["t"], 3)
        end_t = b["t"]
    vt0 = _video_t0(events)
    video = session_dir / "session.mp4"
    if vt0 is None or not video.exists():
        out["video"] = "no recording"
        return out
    prof = motion_profile(video, a["t"] - vt0, end_t - vt0)
    if not prof:
        out["video"] = "no frames in range"
        return out
    start = a["t"] - vt0
    moving = [t for t, d in prof if d > threshold]
    if not moving:
        out.update(video="no motion above threshold", frames=len(prof))
        return out
    first = moving[0]
    last = first
    for t, d in prof:
        if t < first:
            continue
        if d > threshold:
            last = t
        elif t - last >= settle_s:
            break
    out.update(react_s=round(first - start, 3), motion_s=round(last - first, 3), frames=len(prof),
               peak_diff=round(max(d for _, d in prof), 4))
    return out
