"""MCP server over stdio exposing session, look, act, skill and analysis tools."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import functools

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import analyze, report, skills
from .plan import STEP_HELP, run_plan as _run_plan
from .session import Session
from .settings import ROOT, SESSIONS_DIR, load_env

load_env()

mcp = MCPServer(
    "playlab",
    instructions=(
        "Observe and drive a Roblox client by screen and keyboard/mouse only. Start with session_start. "
        "Input is refused in observe mode; pilot mode on the Roblox client needs private_server_confirmed=true. "
        "Prefer run_plan and the skills over single actions. Coordinates are normalised 0-1 of the game view. "
        "F12 stops all input. Never click anything that spends Robux."),
)

_state: dict[str, Any] = {"session": None, "last_dir": None}

_register = mcp.tool


def _tool(*dargs, **dkwargs):
    """Register a tool whose failures come back as tool errors (refusals are normal results, not crashes)."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except ToolError:
                raise
            except Exception as exc:
                raise ToolError(f"{type(exc).__name__}: {exc}") from exc
        return _register(*dargs, **dkwargs)(wrapper)
    return deco


mcp.tool = _tool  # type: ignore[method-assign]


def _s() -> Session:
    s = _state["session"]
    if s is None:
        raise RuntimeError("no session: call session_start first")
    return s


def _dir(session_dir: str | None) -> Path:
    if session_dir:
        p = Path(session_dir)
        return p if p.is_absolute() else SESSIONS_DIR / p
    if _state["session"] is not None:
        return _state["session"].dir
    if _state["last_dir"] is not None:
        return _state["last_dir"]
    dirs = sorted(SESSIONS_DIR.glob("*"))
    if not dirs:
        raise RuntimeError("no sessions yet")
    return dirs[-1]


def _sheet(since: float | None, n: int = 12) -> Image:
    return Image(data=_s().contact_sheet(since, n), format="jpeg")


# session
@mcp.tool()
def session_start(game: str, mode: str = "observe", private_server_confirmed: bool = False,
                  record: bool = True) -> dict:
    """Start a session for a game: capture, recording, hotkeys (F8 mark, F9 new screen, F12 kill).
    mode: observe (no input), pilot (Roblox client needs private_server_confirmed=true, or Studio), studio (Studio only)."""
    if _state["session"] is not None:
        _state["session"].stop()
    s = Session(game, mode, private_server_confirmed, record=record)
    _state["session"] = s
    _state["last_dir"] = s.dir
    return s.start()


@mcp.tool()
def session_stop() -> dict:
    """Stop capture and recording and close the session folder."""
    s = _s()
    out = s.stop()
    _state["session"] = None
    return out


@mcp.tool()
def status() -> dict:
    """Mode, target window, frames, keyframes, actions used, vision spend, memory."""
    return _s().status()


# look
@mcp.tool()
def screenshot(region: list[float] | None = None, max_edge: int = 1280) -> Image:
    """Current frame of the game view, optionally a normalised [x0,y0,x1,y1] region."""
    return Image(data=_s().screenshot(region, max_edge), format="jpeg")


@mcp.tool()
def contact_sheet(since: float | None = None, n: int = 12) -> Image:
    """Grid of the latest keyframes (since a unix time, e.g. a result's 'since')."""
    return _sheet(since, n)


@mcp.tool()
def ocr(roi: str | list[float]) -> dict:
    """Read text in a calibrated region name or a normalised box; returns text and the parsed number."""
    return _s().ocr(roi)


@mcp.tool()
def describe_screen(hint: str = "", force: bool = False) -> dict:
    """Label the current screen (type, buttons with boxes, prices, counters). Cached by screen fingerprint."""
    return _s().describe_screen(hint, force)


@mcp.tool()
def wait_for_change(timeout_ms: int = 2000) -> dict:
    """Wait until the screen changes and settles."""
    return _s().wait_for_change(timeout_ms)


# act
@mcp.tool()
def key_hold(key: str, ms: int) -> dict:
    """Hold a key for ms milliseconds."""
    _s().input.key_hold(key, ms)
    return {"ok": True}


@mcp.tool()
def tap(key: str) -> dict:
    """Press and release a key."""
    _s().input.tap(key)
    return {"ok": True}


@mcp.tool()
def click(x: float, y: float, button: str = "left") -> dict:
    """Click at normalised coordinates of the game view, then check for a purchase prompt."""
    s = _s()
    s.input.click(x, y, button)
    s.guard.interruptible_sleep(0.35)
    return {"ok": True, **s.purchase_check()}


@mcp.tool()
def turn(degrees: float, pitch: float = 0.0) -> dict:
    """Turn the camera by degrees (right mouse button held, relative motion)."""
    _s().input.turn(degrees, pitch)
    return {"ok": True}


@mcp.tool()
def zoom(steps: int, use_keys: bool = False) -> dict:
    """Zoom the camera: positive steps out, negative in (mouse wheel over the view, or the O / I keys)."""
    _s().input.zoom(steps, use_keys)
    return {"ok": True}


@mcp.tool()
def scroll(n: int, x: float | None = None, y: float | None = None) -> dict:
    """Scroll the wheel n notches (negative = down), optionally over a point."""
    _s().input.scroll(n, x, y)
    return {"ok": True}


@mcp.tool()
def focus() -> dict:
    """Bring the target Roblox window to the foreground."""
    return {"focused": _s().focus_target()}


@mcp.tool(description="Run up to 30 steps locally, with a purchase-prompt check after each click, and return "
                       "the results plus a contact sheet. Step kinds: " + "; ".join(STEP_HELP.values()))
def run_plan(steps: list[dict], contact: bool = True) -> list:
    res = _run_plan(_s(), steps)
    out: list = [res]
    if contact:
        out.append(_sheet(res["since"], 9))
    return out


# skills
@mcp.tool()
def map_ui(region: str = "all", depth: int = 1, max_buttons: int = 24) -> list:
    """Open each HUD button in a region (left_bar, right_bar, bottom_bar, top_bar, all), read the screen and its tabs,
    close it. Writes ui_map.json. Robux buttons are never clicked."""
    res = skills.map_ui(_s(), region, depth, max_buttons)
    return [res, _sheet(res["since"], 16)]


@mcp.tool()
def read_shop(screen: str, max_pages: int = 12, open_first: bool = True) -> list:
    """Open a shop by its button label and scroll to the end, collecting item names, prices and currencies."""
    res = skills.read_shop(_s(), screen, max_pages, open_first)
    return [res, _sheet(res["since"], 9)]


@mcp.tool()
def measure_curve(upgrade: str, currency_roi: str, max_levels: int = 15, price_roi: str | None = None) -> dict:
    """Buy an upgrade with the free in-game currency while affordable, recording price per level and a fitted curve."""
    return skills.measure_curve(_s(), upgrade, currency_roi, max_levels, price_roi)


@mcp.tool()
def play_loop(seconds: int = 300, currency_roi: str | None = None) -> list:
    """Repeat the game's calibrated core loop (game yaml loop.steps) and log currency over time."""
    res = skills.play_loop(_s(), seconds, currency_roi)
    return [res, _sheet(res["since"], 12)]


@mcp.tool()
def follow_onboarding(max_steps: int = 30, seconds: int = 300, keep_playing: bool = False,
                      currency_roi: str | None = None) -> list:
    """Play through the game's opening: each step reads the screen, picks the next tutorial input (click, walk, key,
    hold, aim and shoot, camera, wait) and sends it through the guard. Stops when the tutorial is done, the screen is
    stuck, or limits hit. keep_playing=True carries on with the core activity and logs currency_roi for income/min."""
    res = skills.follow_onboarding(_s(), max_steps, seconds, keep_playing, currency_roi)
    return [res, _sheet(res["since"], 16)]


@mcp.tool()
def scope_hunt(seconds: int = 300, currency_roi: str | None = None) -> list:
    """For crosshair games: sweep the aim, fire when a target tag shows on the crosshair, click through reveals.
    No model calls; logs shots, catches per minute and the currency for income per minute."""
    res = skills.scope_hunt(_s(), seconds, currency_roi)
    return [res, _sheet(res["since"], 12)]


@mcp.tool()
def explore(seconds: int = 120, leg_ms: int = 900, run_key: str | None = None) -> list:
    """Walk a widening square from the current spot; keyframes show the map layout."""
    res = skills.explore(_s(), seconds, leg_ms, run_key)
    return [res, _sheet(res["since"], 16)]


@mcp.tool()
def calibrate(game: str, viewport: bool = False) -> dict:
    """Open the calibration window for the owner to drag and name regions. Blocks until it is closed."""
    args = [sys.executable, "-m", "playlab.calibrate", game] + (["--viewport"] if viewport else [])
    p = subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True, timeout=1800)
    if _state["session"] is not None:
        from .settings import load_game
        _state["session"].game_cfg = load_game(_state["session"].game)
    return {"code": p.returncode, "out": p.stdout[-500:], "err": p.stderr[-500:]}


# mark and analyse
@mcp.tool()
def mark(label: str) -> dict:
    """Put a named mark on the timeline (also F8)."""
    return _s().mark(label)


@mcp.tool()
def analyze_session(session_dir: str | None = None) -> dict:
    """Build timeline.json from the session's events: screens, marks, OCR series, income per minute."""
    return analyze.analyze_session(_dir(session_dir))


@mcp.tool()
def measure_timing(mark_a: str, mark_b: str | None = None, session_dir: str | None = None) -> dict:
    """Seconds between two marks, and from the video how fast the screen reacted after mark_a and how long it moved."""
    return analyze.measure_timing(_dir(session_dir), mark_a, mark_b)


@mcp.tool()
def teardown_draft(game: str | None = None, compare_with: str = "our game", session_dir: str | None = None) -> dict:
    """Fill teardown.md from the session files. Sections that need judgement are marked 'To fill'."""
    d = _dir(session_dir)
    analyze.analyze_session(d)
    text = report.build(d, game or d.name.split("_", 2)[-1], compare_with)
    return {"file": str(d / "teardown.md"), "chars": len(text), "to_fill": text.count("_To fill")}


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
