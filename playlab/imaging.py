"""Small image helpers shared by capture, vision and reports."""
from __future__ import annotations

import math

import cv2
import numpy as np


def fit_edge(img: np.ndarray, max_edge: int) -> np.ndarray:
    h, w = img.shape[:2]
    scale = max_edge / max(h, w)
    if scale >= 1:
        return img
    return cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)


def to_jpeg(img: np.ndarray, quality: int = 80, max_edge: int | None = None) -> bytes:
    if max_edge:
        img = fit_edge(img, max_edge)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError("jpeg encode failed")
    return buf.tobytes()


def from_jpeg(data: bytes) -> np.ndarray:
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def thumb(img: np.ndarray, size: tuple[int, int] = (160, 90)) -> np.ndarray:
    grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    return cv2.resize(grey, size, interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0


def diff(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.mean(np.abs(a - b)))


def crop_norm(img: np.ndarray, box: list[float] | tuple[float, ...]) -> np.ndarray:
    """Crop with a normalised (x0, y0, x1, y1) box."""
    h, w = img.shape[:2]
    x0, y0, x1, y1 = box
    xa, xb = sorted((int(x0 * w), int(x1 * w)))
    ya, yb = sorted((int(y0 * h), int(y1 * h)))
    xa, ya = max(0, xa), max(0, ya)
    xb, yb = min(w, max(xb, xa + 1)), min(h, max(yb, ya + 1))
    return img[ya:yb, xa:xb]


def contact_sheet(frames: list[tuple[str, np.ndarray]], max_edge: int = 1280, cols: int | None = None) -> np.ndarray:
    if not frames:
        return np.zeros((90, 160, 3), np.uint8)
    n = len(frames)
    cols = cols or min(4, max(1, math.ceil(math.sqrt(n))))
    rows = math.ceil(n / cols)
    cell_w = max_edge // cols
    h0, w0 = frames[0][1].shape[:2]
    cell_h = int(cell_w * h0 / max(1, w0))
    sheet = np.full((rows * cell_h, cols * cell_w, 3), 24, np.uint8)
    for i, (label, img) in enumerate(frames):
        r, c = divmod(i, cols)
        tile = cv2.resize(img, (cell_w, cell_h), interpolation=cv2.INTER_AREA)
        cv2.rectangle(tile, (0, 0), (cell_w, 18), (0, 0, 0), -1)
        cv2.putText(tile, f"{i + 1}. {label}"[:48], (4, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 255), 1, cv2.LINE_AA)
        sheet[r * cell_h:(r + 1) * cell_h, c * cell_w:(c + 1) * cell_w] = tile
    return sheet
