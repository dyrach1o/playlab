"""Calibration window: drag boxes over the game screenshot and name them (currency counters, buttons, lists).

Usage: python -m playlab.calibrate <game> [--exe RobloxPlayerBeta.exe] [--viewport]
  --viewport  draw one box around the game view inside the window (for Studio); saved per executable.
Right-click a box to delete it. Close the window to save.
"""
from __future__ import annotations

import argparse
import sys
import tkinter as tk
from tkinter import simpledialog

import mss
from PIL import Image, ImageTk

from .settings import load_game, save_game
from .winutil import Processes, Rect


def _grab(rect: Rect) -> Image.Image:
    with mss.mss() as sct:
        shot = sct.grab({"left": rect.left, "top": rect.top, "width": rect.width, "height": rect.height})
    return Image.frombytes("RGB", shot.size, shot.rgb)


def _target(procs: Processes, exe: str | None) -> tuple[str, Rect]:
    for name in ([exe] if exe else ["RobloxPlayerBeta.exe", "RobloxStudioBeta.exe"]):
        hwnd = procs.window_for_exe(name)
        rect = procs.client_rect(hwnd) if hwnd else None
        if rect:
            return name, rect
    raise SystemExit("no Roblox window found")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("game")
    ap.add_argument("--exe")
    ap.add_argument("--viewport", action="store_true")
    args = ap.parse_args(argv)
    procs = Processes()
    exe, win = _target(procs, args.exe)
    data = load_game(args.game)
    vp = (data.get("viewport") or {}).get(exe)
    rect = win
    if vp and not args.viewport:
        x0, y0, x1, y1 = vp
        rect = Rect(win.left + int(x0 * win.width), win.top + int(y0 * win.height),
                    int((x1 - x0) * win.width), int((y1 - y0) * win.height))
    img = _grab(rect)
    scale = min(1.0, 1280 / img.width, 760 / img.height)
    shown = img.resize((int(img.width * scale), int(img.height * scale)))

    root = tk.Tk()
    root.title(f"Calibrate {args.game} ({exe}){' - viewport' if args.viewport else ''}")
    canvas = tk.Canvas(root, width=shown.width, height=shown.height, cursor="cross")
    canvas.pack()
    photo = ImageTk.PhotoImage(shown)
    canvas.create_image(0, 0, image=photo, anchor="nw")
    regions: dict[str, list[float]] = {} if args.viewport else dict(data.get("regions") or {})
    items: dict[int, str] = {}

    def draw(name: str, box: list[float]) -> None:
        x0, y0, x1, y1 = box[0] * shown.width, box[1] * shown.height, box[2] * shown.width, box[3] * shown.height
        rid = canvas.create_rectangle(x0, y0, x1, y1, outline="#ff3355", width=2)
        tid = canvas.create_text(x0 + 3, y0 + 2, text=name, anchor="nw", fill="#ffee00")
        items[rid] = name
        items[tid] = name

    for n, b in regions.items():
        draw(n, b)
    state: dict[str, float | int | None] = {"x": None, "y": None, "rid": None}

    def press(ev):
        state.update(x=ev.x, y=ev.y, rid=canvas.create_rectangle(ev.x, ev.y, ev.x, ev.y, outline="#33ff88", width=2))

    def move(ev):
        if state["rid"]:
            canvas.coords(state["rid"], state["x"], state["y"], ev.x, ev.y)

    def release(ev):
        rid = state["rid"]
        state["rid"] = None
        if rid is None:
            return
        x0, y0 = state["x"], state["y"]
        canvas.delete(rid)
        if abs(ev.x - x0) < 4 or abs(ev.y - y0) < 4:
            return
        name = "viewport" if args.viewport else simpledialog.askstring("Region name", "Name (e.g. coins, shop_button):", parent=root)
        if not name:
            return
        box = [round(min(x0, ev.x) / shown.width, 4), round(min(y0, ev.y) / shown.height, 4),
               round(max(x0, ev.x) / shown.width, 4), round(max(y0, ev.y) / shown.height, 4)]
        regions[name] = box
        draw(name, box)

    def delete(ev):
        for iid in canvas.find_overlapping(ev.x - 2, ev.y - 2, ev.x + 2, ev.y + 2):
            name = items.get(iid)
            if name:
                regions.pop(name, None)
                for k, v in list(items.items()):
                    if v == name:
                        canvas.delete(k)
                        items.pop(k)
                return

    canvas.bind("<ButtonPress-1>", press)
    canvas.bind("<B1-Motion>", move)
    canvas.bind("<ButtonRelease-1>", release)
    canvas.bind("<ButtonPress-3>", delete)
    root.mainloop()

    if args.viewport:
        if "viewport" in regions:
            data.setdefault("viewport", {})[exe] = regions["viewport"]
    else:
        data["regions"] = regions
    path = save_game(args.game, data)
    print(f"saved {len(regions)} region(s) to {path}")


if __name__ == "__main__":
    main(sys.argv[1:])
