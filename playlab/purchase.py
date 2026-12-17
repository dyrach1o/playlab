"""Detects Roblox Robux purchase prompts from the screen so they are closed, never clicked."""
from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from . import imaging, ocr

ROBUX_WORDS = ("robux", "r$", "premium", "insufficient")
BUY_WORDS = ("buy", "purchase", "get robux", "subscribe")


@dataclass
class PromptHit:
    found: bool
    box: tuple[float, float, float, float] | None
    text: str
    reason: str


def classify_text(text: str, ignore: tuple[str, ...] = ()) -> str | None:
    t = text.lower()
    for word in ignore:
        t = t.replace(word.lower(), " ")
    has_buy = any(w in t for w in BUY_WORDS)
    has_robux = any(w in t for w in ROBUX_WORDS) or re.search(r"\b(r\$|rs)\s?\d", t) is not None
    has_cancel = "cancel" in t
    if has_buy and has_robux:
        return "buy+robux"
    if "insufficient robux" in t or "get robux" in t:
        return "robux top-up"
    if has_buy and has_cancel:
        return "buy+cancel dialog"
    return None


def detect(frame: np.ndarray, center_box: tuple[float, float, float, float], engine: str = "auto",
           ignore: tuple[str, ...] = ()) -> PromptHit:
    crop = imaging.crop_norm(frame, center_box)
    res = ocr.read(crop, engine, upscale=1)
    reason = classify_text(res.text, ignore)
    if not reason:
        return PromptHit(False, None, res.text, "")
    x0, y0, x1, y1 = center_box
    w, h = x1 - x0, y1 - y0
    boxes = [l.box for l in res.lines if l.text.strip()]
    if boxes:
        bx0 = x0 + w * min(b[0] for b in boxes)
        by0 = y0 + h * min(b[1] for b in boxes)
        bx1 = x0 + w * max(b[2] for b in boxes)
        by1 = y0 + h * max(b[3] for b in boxes)
        pad = 0.04
        box = (max(0.0, bx0 - pad), max(0.0, by0 - pad), min(1.0, bx1 + pad), min(1.0, by1 + pad))
    else:
        box = center_box
    return PromptHit(True, box, res.text, reason)
