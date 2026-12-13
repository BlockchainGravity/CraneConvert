"""Background waveform: ffmpeg decodes a small audio stream to low-rate PCM,
numpy turns it into a peak envelope for the trim timeline."""
from __future__ import annotations

import logging
import subprocess
import threading
import time

from PySide6.QtCore import QObject, Signal

from . import ff
from .config import NO_WINDOW

log = logging.getLogger(__name__)


class WaveformLoader(QObject):
    ready = Signal(int, object, float)   # token, peaks (np.float32 0..1), peaks per second

    def __init__(self, ffmpeg: str, parent=None):
        super().__init__(parent)
        self.ffmpeg = ffmpeg
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._token: int | None = None

    def cancel(self) -> None:
        with self._lock:
            proc, self._proc, self._token = self._proc, None, None
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass

    def start(self, token: int, src_args: list[str], duration_s: float, delay: float = 0.0) -> None:
        self.cancel()
        with self._lock:
            self._token = token
        threading.Thread(target=self._run, args=(token, src_args, duration_s, delay), daemon=True).start()

    def _run(self, token: int, src_args: list[str], duration_s: float, delay: float) -> None:
        try:
            import numpy as np

            end = time.monotonic() + delay
            while time.monotonic() < end:          # stream not available yet
                if self._token != token:
                    return
                time.sleep(0.1)

            long = duration_s > 3 * 3600
            sr, hop = (500, 50) if long else (2000, 40)        # envelope at 10 Hz / 50 Hz
            cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *src_args,
                   "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "pipe:1"]
            data = b""
            for attempt, backoff in enumerate((0, 3, 8)):       # a 403 right after load is usually transient
                if backoff:
                    end = time.monotonic() + backoff
                    while time.monotonic() < end:
                        if self._token != token:
                            return
                        time.sleep(0.1)
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        creationflags=NO_WINDOW)
                with self._lock:
                    if self._token != token:
                        proc.kill()
                        return
                    self._proc = proc
                data, err = proc.communicate()
                with self._lock:
                    if self._token != token:
                        return
                    self._proc = None
                if len(data) > hop * 2:
                    break
                log.info("waveform attempt %d failed: %s", attempt + 1,
                         err.decode("utf-8", "replace").strip().splitlines()[-1:] or "no data")
            x = np.frombuffer(data, dtype="<i2")
            n = len(x) // hop * hop
            if n == 0:
                return
            x = x[:n].reshape(-1, hop)
            env = np.maximum(x.max(axis=1).astype(np.int32), -x.min(axis=1).astype(np.int32))
            env = env.astype(np.float32) / 32768.0
            ref = float(np.percentile(env, 99.5)) or 1.0
            env = np.clip(env / ref, 0.0, 1.0) ** 0.8
            self.ready.emit(token, env.astype(np.float32), sr / hop)
        except Exception:
            log.exception("waveform failed")


def source_args(fmt: dict, chunk_ok: bool) -> list[str]:
    return ff.format_input(fmt, chunk_ok=chunk_ok)
