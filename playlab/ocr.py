"""Text reading on screen regions: Windows OCR first, RapidOCR as fallback."""
from __future__ import annotations

import asyncio
import concurrent.futures
import sys
import threading
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import numparse


@dataclass
class Line:
    text: str
    box: tuple[float, float, float, float]  # normalised within the image that was read
    words: list[tuple[str, tuple[float, float, float, float]]] = field(default_factory=list)


@dataclass
class OcrResult:
    text: str
    lines: list[Line]
    engine: str
    ms: float

    @property
    def number(self) -> float | None:
        return numparse.parse_number(self.text)

    @property
    def numbers(self) -> list[float]:
        return numparse.parse_all(self.text)

    def as_dict(self) -> dict:
        return {"text": self.text, "number": self.number, "numbers": self.numbers,
                "seconds": numparse.parse_time(self.text), "engine": self.engine, "ms": round(self.ms, 1),
                "lines": [{"text": l.text, "box": [round(v, 4) for v in l.box]} for l in self.lines]}


class _WindowsOcr:
    def __init__(self):
        from winrt.windows.media.ocr import OcrEngine

        self.engine = OcrEngine.try_create_from_user_profile_languages()
        if self.engine is None:
            raise RuntimeError("no Windows OCR language installed")
        self._pool = concurrent.futures.ThreadPoolExecutor(1, initializer=self._init_loop)
        self._loop: asyncio.AbstractEventLoop | None = None

    def _init_loop(self) -> None:
        self._loop = asyncio.new_event_loop()

    async def _recognize(self, img: np.ndarray):
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter

        bgra = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
        h, w = bgra.shape[:2]
        writer = DataWriter()
        writer.write_bytes(bgra.tobytes())
        buf = writer.detach_buffer()
        bmp = SoftwareBitmap.create_copy_from_buffer(buf, BitmapPixelFormat.BGRA8, w, h, BitmapAlphaMode.PREMULTIPLIED)
        return await self.engine.recognize_async(bmp)

    def _run(self, img: np.ndarray) -> list[Line]:
        assert self._loop is not None
        res = self._loop.run_until_complete(self._recognize(img))
        h, w = img.shape[:2]
        lines: list[Line] = []
        for ln in res.lines:
            words = []
            xs0, ys0, xs1, ys1 = [], [], [], []
            for wd in ln.words:
                r = wd.bounding_rect
                b = (r.x / w, r.y / h, (r.x + r.width) / w, (r.y + r.height) / h)
                words.append((wd.text, b))
                xs0.append(b[0]); ys0.append(b[1]); xs1.append(b[2]); ys1.append(b[3])
            box = (min(xs0), min(ys0), max(xs1), max(ys1)) if words else (0, 0, 0, 0)
            lines.append(Line(ln.text, box, words))
        return lines

    def read(self, img: np.ndarray) -> list[Line]:
        return self._pool.submit(self._run, img).result(timeout=20)


class _RapidOcr:
    def __init__(self):
        from rapidocr_onnxruntime import RapidOCR

        self.engine = RapidOCR()

    def read(self, img: np.ndarray) -> list[Line]:
        result, _ = self.engine(img)
        h, w = img.shape[:2]
        lines = []
        for pts, text, _score in result or []:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            box = (min(xs) / w, min(ys) / h, max(xs) / w, max(ys) / h)
            lines.append(Line(text, box, [(text, box)]))
        return lines


_engines: dict[str, object] = {}
_engine_lock = threading.Lock()


def _engine(name: str):
    with _engine_lock:
        if name not in _engines:
            _engines[name] = _WindowsOcr() if name == "windows" else _RapidOcr()
        return _engines[name]


def _prep(img: np.ndarray, upscale: int) -> tuple[np.ndarray, float]:
    h = img.shape[0]
    scale = 1.0
    if upscale > 1 and h < 120:
        scale = float(upscale)
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    if img.shape[0] < 40 or img.shape[1] < 40:
        pad_y, pad_x = max(0, 40 - img.shape[0]), max(0, 40 - img.shape[1])
        img = cv2.copyMakeBorder(img, pad_y // 2 + 8, pad_y - pad_y // 2 + 8, pad_x // 2 + 8,
                                 pad_x - pad_x // 2 + 8, cv2.BORDER_REPLICATE)
    return img, scale


def read(img: np.ndarray, engine: str = "auto", upscale: int = 2) -> OcrResult:
    t0 = time.perf_counter()
    prepped, _ = _prep(img, upscale)
    order = [engine] if engine in ("windows", "rapid") else (["windows", "rapid"] if sys.platform == "win32" else ["rapid"])
    last_err: Exception | None = None
    first: OcrResult | None = None
    for name in order:
        variants = [prepped, _binarize(prepped)] if name == "windows" else [prepped]
        for variant in variants:
            try:
                lines = _engine(name).read(variant)
            except Exception as exc:  # engine missing or failed: try the next one
                last_err = exc
                break
            text = "\n".join(l.text for l in lines)
            # Box coordinates are relative to the padded image; good enough for region-level reads.
            res = OcrResult(text, lines, name, (time.perf_counter() - t0) * 1000)
            if text.strip():
                return res
            first = first or res
        if name == "windows" and first is not None:
            glyph = _glyph_read(img)
            if glyph:
                return OcrResult(glyph, [Line(glyph, (0.0, 0.0, 1.0, 1.0), [(glyph, (0.0, 0.0, 1.0, 1.0))])],
                                 "windows-glyph", (time.perf_counter() - t0) * 1000)
    if first is not None:
        first.ms = (time.perf_counter() - t0) * 1000
        return first
    raise RuntimeError(f"no OCR engine worked: {last_err}")


def _glyph_read(img: np.ndarray) -> str:
    """Last try for a lone digit or two (e.g. a counter showing 0): OCR engines skip single glyphs, so the
    light glyphs are cut out tightly, repeated three times as a line, and accepted only if all copies agree."""
    if sys.platform != "win32":
        return ""
    mask = np.all(img > 200, axis=2).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask)
    big = [i for i in range(1, n) if stats[i, cv2.CC_STAT_HEIGHT] > img.shape[0] * 0.35]
    if not big or len(big) > 4:
        return ""
    ys, xs = np.where(np.isin(lab, big))
    glyph = np.where(mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1] > 0, 0, 255).astype(np.uint8)
    glyph = cv2.copyMakeBorder(glyph, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
    tiled = cv2.cvtColor(np.hstack([glyph] * 3), cv2.COLOR_GRAY2BGR)
    try:
        lines = _engine("windows").read(tiled)
    except Exception:
        return ""
    text = "".join("".join(l.text for l in lines).split()).translate(numparse._OCR_DIGIT)
    if not text or len(text) % 3:
        return ""
    k = len(text) // 3
    parts = {text[:k], text[k:2 * k], text[2 * k:]}
    part = parts.pop() if len(parts) == 1 else ""
    return part if part.replace(".", "").replace(",", "").isdigit() else ""


def _binarize(img: np.ndarray) -> np.ndarray:
    """High-contrast copy: dark text on white, which helps with outlined game fonts."""
    grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(grey, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if np.mean(bw) < 128:
        bw = 255 - bw
    return cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)


def warm(engine: str = "auto") -> None:
    read(np.full((60, 200, 3), 255, np.uint8), engine)
