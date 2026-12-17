"""Low-bitrate session video with ffmpeg."""
from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

from .events import EventLog
from .winutil import Rect


class Recorder:
    def __init__(self, cfg: dict, out_path: Path, log: EventLog):
        r = cfg.get("record", {})
        self.enabled = bool(r.get("enabled", True))
        self.backend = r.get("backend", "gdigrab")
        self.fps = int(r.get("fps", 15))
        self.crf = int(r.get("crf", 32))
        self.out_path = out_path
        self.log = log
        self.proc: subprocess.Popen | None = None
        self.started_at: float | None = None

    def _cmd(self, rect: Rect, backend: str) -> list[str]:
        w, h = rect.width - rect.width % 2, rect.height - rect.height % 2
        enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", str(self.crf), "-pix_fmt", "yuv420p",
               "-vf", "scale='min(1280,iw)':-2", "-movflags", "+frag_keyframe+empty_moov", str(self.out_path)]
        if backend == "ddagrab":
            src = (f"ddagrab=output_idx=0:framerate={self.fps}:offset_x={max(0, rect.left)}:"
                   f"offset_y={max(0, rect.top)}:video_size={w}x{h},hwdownload,format=bgra")
            return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", src] + enc
        return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "gdigrab", "-framerate", str(self.fps),
                "-offset_x", str(rect.left), "-offset_y", str(rect.top), "-video_size", f"{w}x{h}",
                "-draw_mouse", "1", "-i", "desktop"] + enc

    def start(self, rect: Rect) -> bool:
        if not self.enabled:
            return False
        if not shutil.which("ffmpeg"):
            self.log.log("record_error", error="ffmpeg not on PATH")
            return False
        order = [self.backend] + [b for b in ("gdigrab", "ddagrab") if b != self.backend]
        for backend in order:
            flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
            proc = subprocess.Popen(self._cmd(rect, backend), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE, creationflags=flags)
            time.sleep(1.0)
            if proc.poll() is None:
                self.proc = proc
                self.started_at = time.time() - 0.5
                self.log.log("record_start", backend=backend, rect=rect.as_tuple(), file=self.out_path.name,
                             video_t0=self.started_at)
                return True
            err = (proc.stderr.read() or b"").decode(errors="replace")[-400:] if proc.stderr else ""
            self.log.log("record_error", backend=backend, error=err)
        return False

    def stop(self) -> None:
        if not self.proc:
            return
        try:
            if self.proc.stdin:
                self.proc.stdin.write(b"q")
                self.proc.stdin.flush()
                self.proc.stdin.close()
            self.proc.wait(timeout=15)
        except Exception:
            self.proc.kill()
        self.log.log("record_stop", file=self.out_path.name)
        self.proc = None
