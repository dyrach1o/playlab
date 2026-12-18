"""describe_screen: one call to a hosted vision model, returning structured JSON."""
from __future__ import annotations

import base64
import json
import os
import re
import time
from typing import Any

import httpx
import numpy as np

from . import imaging
from .events import EventLog

PROMPT = """You are labelling one screenshot of a Roblox game for a UI map. Reply with JSON only, no prose:
{
 "screen_type": "hud|menu|shop|inventory|dialog|purchase_prompt|roblox_menu|loading|world|other",
 "title": "visible title of the open panel, or empty",
 "summary": "one sentence: what this screen is for",
 "buttons": [{"label": "text or icon meaning", "box": [x0,y0,x1,y1],
              "kind": "nav|tab|close|action|buy_free|buy_robux|toggle|other",
              "region": "left_bar|right_bar|bottom_bar|top_bar|panel|world"}],
 "prices": [{"item": "name", "price": "as shown", "currency": "name of the in-game currency or Robux"}],
 "counters": [{"label": "currency or stat name", "value": "as shown", "box": [x0,y0,x1,y1]}],
 "text": ["other readable text, short"],
 "purchase_prompt": false
}
Rules: boxes are normalised 0-1 (x0,y0 top-left, x1,y1 bottom-right) of the whole image. Mark any button that spends Robux
(the R$ / hexagon Robux symbol, game passes, developer products, Premium) as kind "buy_robux". Mark the close X as "close".
Set purchase_prompt true only for Roblox's own Robux purchase dialog. List every clickable button you can see."""


NEXT_ACTION_PROMPT = """You are helping a player get through the opening of a Roblox game. Look at this screenshot and decide
the single next input that moves the player forward in the tutorial or the core activity. Reply with JSON only:
{
 "situation": "one sentence: what the game is asking for right now",
 "tutorial_active": true,
 "done": false,
 "action": {"type": "click|walk|key|hold_click|camera|aim_shoot|wait", "box": [x0,y0,x1,y1], "turn_deg": 0, "pitch_deg": 0,
            "zoom": 0, "ms": 1200, "key": "e", "reason": "short"},
 "loop_hint": "if the core repeated activity is now clear, describe it as inputs (e.g. 'hold click on monsters, walk to the sell pad'), else empty"
}
Fields: click and hold_click use box (the button or object, normalised 0-1); walk turns the camera by turn_deg
(negative = left) and then holds key ("w" forward, "a"/"d" sidestep, "s" back; default "w") for ms. Walk in short
legs (500-1500 ms) and small turns (at most 60 degrees) and look again; follow arrows or paths drawn on the ground and
in the HUD toward the marked spot; walking into a stall or pad usually opens its menu, so steer around ones you do
not need; key presses the key shown on screen; camera turns by turn_deg, tilts by pitch_deg (negative = look down) and zooms
by zoom steps (positive = out), for when the target is off screen or too close; aim_shoot is for scope or crosshair
views: box is the target (a monster, enemy or object to hit), it is moved under the crosshair at the screen centre and
fired; pick the target nearest the centre; wait does nothing for ms. Reveal screens that say "click to continue" need a
click anywhere in the middle.
Rules: never choose anything that costs Robux (R$ symbol, game passes, Premium, 'Buy' with the Robux icon); close such
offers with their X instead. Prefer arrows, highlighted buttons, glowing paths and on-screen instructions. Set done true when
no tutorial instruction is visible and the player is free to play."""


class VisionError(RuntimeError):
    pass


class Vision:
    def __init__(self, cfg: dict, log: EventLog):
        v = cfg.get("vision", {})
        self.base_url = v.get("base_url", "https://openrouter.ai/api/v1").rstrip("/")
        self.model = v.get("model")
        self.fallback = v.get("fallback_model")
        self.max_edge = int(v.get("max_edge", 1280))
        self.max_usd = float(v.get("max_session_usd", 1.5))
        self.timeout = float(v.get("timeout_s", 60))
        self.log = log
        self.spent = 0.0
        self.calls = 0

    @property
    def key(self) -> str | None:
        return os.environ.get("OPENROUTER_API_KEY")

    def available(self) -> bool:
        return bool(self.key and self.model)

    def describe(self, img: np.ndarray, hint: str = "") -> dict[str, Any]:
        if not self.available():
            raise VisionError("OPENROUTER_API_KEY or vision.model is not set")
        if self.spent >= self.max_usd:
            raise VisionError(f"session vision budget of ${self.max_usd} used")
        jpeg = imaging.to_jpeg(img, 82, self.max_edge)
        url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
        last: Exception | None = None
        for model in [m for m in (self.model, self.fallback) if m]:
            try:
                return self._call(model, url, hint)
            except Exception as exc:
                last = exc
                self.log.log("vision_error", model=model, error=str(exc)[:300])
        raise VisionError(str(last))

    def next_action(self, img: np.ndarray, history: list[str]) -> dict[str, Any]:
        """Ask for the next tutorial input. Never cached: the same screen can need different inputs over time."""
        if not self.available():
            raise VisionError("OPENROUTER_API_KEY or vision.model is not set")
        if self.spent >= self.max_usd:
            raise VisionError(f"session vision budget of ${self.max_usd} used")
        jpeg = imaging.to_jpeg(img, 82, self.max_edge)
        url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
        hint = "Inputs already tried, oldest first: " + "; ".join(history[-8:]) if history else ""
        last: Exception | None = None
        for model in [m for m in (self.model, self.model, self.fallback) if m]:
            try:
                data = self._call(model, url, hint, prompt=NEXT_ACTION_PROMPT)
                act = data.get("action") or {}
                box = act.get("box") or []
                if len(box) == 4 and max(box) > 1.0:
                    scale = 1000.0 if max(box) <= 1000 else max(box)
                    act["box"] = [round(v / scale, 4) for v in box]
                return data
            except Exception as exc:
                last = exc
                self.log.log("vision_error", model=model, error=str(exc)[:300])
        raise VisionError(str(last))

    def _call(self, model: str, image_url: str, hint: str, prompt: str = PROMPT) -> dict[str, Any]:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt + (f"\nContext: {hint}" if hint else "")},
                                         {"type": "image_url", "image_url": {"url": image_url}}]
        body = {"model": model, "messages": [{"role": "user", "content": content}], "temperature": 0,
                "max_tokens": 2500, "response_format": {"type": "json_object"}, "usage": {"include": True}}
        t0 = time.time()
        r = httpx.post(f"{self.base_url}/chat/completions", json=body, timeout=self.timeout,
                       headers={"Authorization": f"Bearer {self.key}", "X-Title": "playlab"})
        if r.status_code >= 400:
            raise VisionError(f"HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        usage = data.get("usage") or {}
        cost = float(usage.get("cost") or 0.0)
        self.spent += cost
        self.calls += 1
        text = data["choices"][0]["message"].get("content") or ""
        parsed = parse_json(text)
        self.log.log("vision_call", model=model, cost=cost, spent=round(self.spent, 5),
                     tokens_in=usage.get("prompt_tokens"), tokens_out=usage.get("completion_tokens"),
                     ms=int((time.time() - t0) * 1000), screen_type=parsed.get("screen_type"))
        parsed["_model"] = model
        parsed["_cost"] = cost
        return parsed


def parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise VisionError("reply had no JSON object")
    data = json.loads(text[start:end + 1])
    data.setdefault("buttons", [])
    data.setdefault("prices", [])
    data.setdefault("counters", [])
    data.setdefault("text", [])
    for b in data["buttons"]:
        box = b.get("box") or [0, 0, 0, 0]
        if max(box) > 1.0:  # some models answer in 0-1000
            scale = 1000.0 if max(box) <= 1000 else max(box)
            b["box"] = [round(v / scale, 4) for v in box]
    return data
