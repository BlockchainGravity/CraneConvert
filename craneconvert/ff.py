"""ffmpeg helpers: capability probing and input-argument building."""
from __future__ import annotations

import logging
import subprocess
import threading

from . import media
from .config import NO_WINDOW

log = logging.getLogger(__name__)

CHUNK = 10 * 1024 * 1024

_lock = threading.Lock()
_caps: dict[str, dict] = {}


def _run(cmd: list[str], timeout: float = 20) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                          timeout=timeout, creationflags=NO_WINDOW)


def capabilities(ffmpeg: str) -> dict:
    """Probe once per process: hardware H.264 encoder, chunked HTTP support, version."""
    with _lock:
        if ffmpeg in _caps:
            return _caps[ffmpeg]
        caps = {"encoder": "libx264", "request_size": False, "version": ""}
        try:
            caps["version"] = (_run([ffmpeg, "-version"]).stdout.splitlines() or [""])[0]
            caps["request_size"] = "request_size" in _run([ffmpeg, "-hide_banner", "-h", "protocol=http"]).stdout
            r = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                      "-i", "color=c=black:s=320x240:d=0.2", "-c:v", "h264_nvenc", "-f", "null", "-"])
            if r.returncode == 0:
                caps["encoder"] = "h264_nvenc"
        except Exception:
            log.exception("ffmpeg capability probe failed")
        log.info("ffmpeg caps: %s", caps)
        _caps[ffmpeg] = caps
        return caps


def input_args(src: str, *, is_url: bool, headers: str | None = None, http: bool = False,
               chunked: bool = False, ss: float = 0.0) -> list[str]:
    a: list[str] = []
    if is_url:
        if headers:
            a += ["-headers", headers]
        if http:
            if chunked:
                a += ["-request_size", str(CHUNK), "-multiple_requests", "1"]
            a += ["-reconnect", "1", "-reconnect_on_network_error", "1",
                  "-reconnect_delay_max", "8", "-rw_timeout", "20000000"]
    if ss > 0:
        a += ["-ss", f"{ss:.3f}"]
    return a + ["-i", src]


def format_input(f: dict, *, ss: float = 0.0, chunk_ok: bool = True) -> list[str]:
    http = media._is_https(f)
    return input_args(f["url"], is_url=True, headers=media.header_blob(f), http=http,
                      chunked=chunk_ok and media.is_chunkable(f), ss=ss)
