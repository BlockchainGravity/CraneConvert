"""yt-dlp extraction, stream selection and small formatting helpers."""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

YT_ID_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?(?:[^#\s]*&)?v=|shorts/|live/|embed/|v/)|youtu\.be/)([\w-]{11})")
URL_RE = re.compile(r"^https?://\S+$", re.I)
OK_PROTOCOLS = {"https", "http", "m3u8", "m3u8_native", "file"}

# Local files: anything ffmpeg can read works; these just populate the file dialog and Open-with.
VIDEO_EXTS = [".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".flv", ".m4v", ".mpg", ".mpeg", ".ts", ".mts",
              ".m2ts", ".3gp", ".3g2", ".ogv", ".vob", ".mxf", ".f4v", ".asf", ".divx", ".rm", ".rmvb", ".gif"]
AUDIO_EXTS = [".mp3", ".wav", ".flac", ".ogg", ".opus", ".oga", ".m4a", ".aac", ".wma", ".aiff", ".aif",
              ".alac", ".amr", ".ac3", ".eac3", ".dts", ".mka", ".weba", ".caf", ".spx", ".mp2", ".ape", ".wv"]
MEDIA_EXTS = VIDEO_EXTS + AUDIO_EXTS
_TAGS = {"h264": "avc1", "hevc": "hvc1", "av1": "av01", "vp9": "vp09", "vp8": "vp8",   # yt-dlp-style codec names
         "aac": "mp4a", "mp3": "mp3", "opus": "opus", "vorbis": "vorbis", "flac": "flac"}


SITES = {   # links we recognise (auto-add from the clipboard); any other yt-dlp site works when pasted
    "youtube": re.compile(r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)/", re.I),
    "x": re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/[^/\s]+/status/\d+", re.I),
    "tiktok": re.compile(r"https?://(?:(?:www|m)\.)?tiktok\.com/(?:@[^/\s]+/(?:video|photo)/\d+|t/\w+)"
                         r"|https?://(?:vm|vt)\.tiktok\.com/\w+", re.I),
    "instagram": re.compile(r"https?://(?:www\.)?instagram\.com/(?:[^/\s]+/)?(?:p|reels?|tv)/[\w-]+", re.I),
}
COOKIES_BROWSER: str | None = None   # set by the app: sign-in cookies for private / age-restricted posts


def site_of(url: str | None) -> str | None:
    for name, rx in SITES.items():
        if rx.match((url or "").strip()):
            return name
    return None


def download_first(url: str) -> bool:
    """Non-YouTube links are downloaded up front: their CDNs want session cookies/headers that
    the preview player and direct ranged reads can't send, and the clips are short anyway."""
    return is_url(url) and site_of(url) != "youtube"


def _ydl_opts() -> dict:
    o = {"quiet": True, "no_warnings": True, "socket_timeout": 20, "logger": _YdlLogger(),
         "js_runtimes": config.js_runtimes()}
    if COOKIES_BROWSER:
        o["cookiesfrombrowser"] = (COOKIES_BROWSER,)
    return o


def cookies_cli() -> list[str]:
    return ["--cookies-from-browser", COOKIES_BROWSER] if COOKIES_BROWSER else []


# ---------------------------------------------------------------- text helpers
def youtube_id(text: str | None) -> str | None:
    m = YT_ID_RE.search(text or "")
    return m.group(1) if m else None


def is_url(text: str | None) -> bool:
    return bool(URL_RE.match((text or "").strip()))


def fmt_time(ms: float | None, decimals: int = 2) -> str:
    if ms is None:
        return "--"
    neg = ms < 0
    q = 10 ** decimals
    total = round(abs(ms) / 1000.0 * q) / q
    h = int(total // 3600)
    m = int((total % 3600) // 60)
    s = total - h * 3600 - m * 60
    sec = f"{s:0{3 + decimals}.{decimals}f}" if decimals else f"{int(round(s)):02d}"
    out = f"{h}:{m:02d}:{sec}" if h else f"{m}:{sec}"
    return "-" + out if neg else out


def parse_time(text: str | None) -> int | None:
    """'83.5', '1:23.5', '1:02:03', '1m23.5s', '2h3m' -> milliseconds."""
    t = (text or "").strip().lower().replace(",", ".")
    if not t:
        return None
    try:
        if ":" in t or re.fullmatch(r"\d+(\.\d+)?", t):
            parts = t.split(":")
            if len(parts) > 3 or any(p == "" for p in parts):
                return None
            secs = 0.0
            for p in parts:
                secs = secs * 60 + float(p)
            return int(round(secs * 1000))
        m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?\s*(?:(\d+(?:\.\d+)?)m)?\s*(?:(\d+(?:\.\d+)?)s)?", t)
        if m and any(m.groups()):
            h, mi, s = (float(g) if g else 0.0 for g in m.groups())
            return int(round((h * 3600 + mi * 60 + s) * 1000))
    except ValueError:
        pass
    return None


_URL_FIND = re.compile(r"https?://[^\s<>\"']+", re.I)


def find_urls(text: str | None) -> list[str]:
    """Every link in a pasted block (newlines, spaces or commas between them)."""
    out = []
    for u in _URL_FIND.findall(text or ""):
        u = u.rstrip(").,;]")
        if u not in out:
            out.append(u)
    return out


def timeline_fps(src_fps: float | None) -> int:
    """Resolve-style timeline rate picked from the first clip."""
    f = float(src_fps or 30)
    return min((24, 25, 30, 50, 60), key=lambda r: abs(r - f))


def tc(frame: float, fps: int) -> str:
    """HH:MM:SS:FF timecode."""
    f = max(0, int(round(frame)))
    fps = max(1, int(fps))
    s, ff = divmod(f, fps)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{h:02d}:{m:02d}:{s:02d}:{ff:02d}"


def human_size(n: float | None) -> str:
    if not n:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def sanitize_filename(name: str | None, maxlen: int = 150) -> str:
    s = _BAD_CHARS.sub(" ", name or "")
    s = re.sub(r"\s+", " ", s).strip(" .")
    if not s:
        s = "download"
    if s.split(".")[0].upper() in _RESERVED:
        s = "_" + s
    return s[:maxlen].rstrip(" .") or "download"


def unique_path(folder: Path, stem: str, ext: str, taken=()) -> Path:
    taken = {t.lower() for t in taken}
    p = folder / f"{stem}.{ext}"
    i = 2
    while p.exists() or str(p).lower() in taken or Path(str(p) + ".part").exists():
        p = folder / f"{stem} ({i}).{ext}"
        i += 1
    return p


# ---------------------------------------------------------------- extraction
class _YdlLogger:
    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        log.debug("yt-dlp: %s", msg)

    def error(self, msg):
        log.info("yt-dlp: %s", msg)


def extract_info(url: str) -> dict:
    """Blocking. Run on a worker thread."""
    import yt_dlp

    opts = _ydl_opts() | {"noplaylist": True, "playlist_items": "1", "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if info.get("_type") in ("playlist", "multi_video"):
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise RuntimeError("This playlist has no playable videos.")
        info = entries[0]
    if info.get("is_live"):
        raise RuntimeError("Live streams can't be converted while they're live.")
    if not info.get("formats") and info.get("url"):
        info["formats"] = [dict(info)]
    info["_fetched"] = time.time()
    return info


def is_local(info: dict | None) -> bool:
    return bool(info and info.get("_local"))


def find_files(text: str | None) -> list[str]:
    """Existing file paths in pasted text: one per line, quotes optional, file:/// URLs ok."""
    from urllib.parse import unquote, urlparse

    out = []
    for raw in (text or "").replace("\r", "\n").split("\n"):
        s = raw.strip().strip('"').strip("'")
        if s.lower().startswith("file:///"):
            s = unquote(urlparse(s).path).lstrip("/")
        if s and len(s) < 1000 and not is_url(s):
            p = Path(s)
            if p.is_file() and str(p) not in out:
                out.append(str(p))
    return out


def probe_file(ffmpeg: str, path: str) -> dict:
    """Blocking. Read a local media file with ffmpeg and build a yt-dlp-like info dict
    (one 'file' format) so the rest of the pipeline treats it like a link."""
    import subprocess

    r = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-i", path], capture_output=True, text=True,
                       errors="replace", timeout=60, creationflags=config.NO_WINDOW)
    err = r.stderr
    v = a = None
    cover = False
    for line in err.splitlines():
        m = re.match(r"\s*Stream #\d+:\d+\S*: (Video|Audio): (\w+)", line)
        if not m:
            continue
        kind, codec = m.group(1), m.group(2).lower()
        if kind == "Video":
            if "attached pic" in line:
                cover = True
                continue
            if v is None:
                size = re.search(r", (\d{2,5})x(\d{2,5})", line)
                fps = re.search(r"([\d.]+) fps", line) or re.search(r"([\d.]+) tbr", line)
                v = {"codec": codec, "w": int(size.group(1)) if size else None,
                     "h": int(size.group(2)) if size else None, "fps": float(fps.group(1)) if fps else None}
        elif a is None:
            ch = 1 if " mono" in line else 6 if "5.1" in line else 8 if "7.1" in line else 2
            a = {"codec": codec, "ch": ch}
    if v is None and a is None:
        raise RuntimeError("Not a video or audio file ffmpeg can read.")
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", err)
    duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    br = re.search(r"bitrate: (\d+) kb/s", err)
    p = Path(path)
    fmt = {"format_id": "file", "url": str(p), "protocol": "file", "ext": p.suffix.lstrip(".").lower(),
           "vcodec": _TAGS.get(v["codec"], v["codec"]) if v else "none",
           "acodec": _TAGS.get(a["codec"], a["codec"]) if a else "none",
           "width": v["w"] if v else None, "height": v["h"] if v else None, "fps": v["fps"] if v else None,
           "audio_channels": a["ch"] if a else None, "tbr": float(br.group(1)) if br else None,
           "filesize": p.stat().st_size}
    return {"id": str(p), "title": p.stem, "duration": duration, "formats": [fmt], "uploader": "",
            "webpage_url": str(p), "_local": True, "_cover": cover, "_fetched": time.time()}


class Cancelled(Exception):
    pass


def download_web(url: str, dest: Path, ffmpeg: str, progress=None, cancel=None, max_items: int = 20) -> list:
    """Blocking. Extract and download an X / TikTok / Instagram (or other) link in ONE yt-dlp pass,
    so the site's cookies and headers are reused. Returns [(entry_info, file_path, probe_info)]
    for every video in the post (an X post or Instagram carousel can hold several)."""
    import yt_dlp

    dest.mkdir(parents=True, exist_ok=True)

    def hook(d):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if progress is not None and d.get("status") == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate")
            fi, fc = d.get("fragment_index"), d.get("fragment_count")
            pct = (d.get("downloaded_bytes") or 0) / tot * 100 if tot else (fi / fc * 100 if fi and fc else -1)
            progress(min(99.0, pct), (d.get("info_dict") or {}).get("title") or "")

    opts = _ydl_opts() | {
        "outtmpl": str(dest / "%(id)s.%(ext)s"), "format": "bv*+ba/b", "merge_output_format": "mkv",
        "ffmpeg_location": ffmpeg, "progress_hooks": [hook], "playlist_items": f"1:{max_items}",
        "concurrent_fragment_downloads": 4, "overwrites": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    entries = [e for e in (info.get("entries") or []) if e] if info.get("_type") in ("playlist", "multi_video") \
        else [info]
    out = []
    for e in entries:
        reqs = e.get("requested_downloads") or []
        path = (reqs[0].get("filepath") if reqs else None) or e.get("filepath") or e.get("_filename")
        if path and Path(path).is_file():
            out.append((e, path, probe_file(ffmpeg, path)))
    if not out:
        raise RuntimeError("No video found in this post.")
    return out


def clean_error(err) -> str:
    s = re.sub(r"\x1b\[[0-9;]*m", "", str(err))
    s = s.replace("ERROR: ", "")
    s = re.sub(r"^\[[\w:]+\]\s*[\w-]+:\s*", "", s.strip())
    return s.strip() or "Unknown error"


def ytdlp_version() -> str:
    try:
        from yt_dlp.version import __version__
        return __version__
    except Exception:
        return "?"


# ---------------------------------------------------------------- stream selection
# yt-dlp returns formats sorted worst -> best, so "last match" means "best match".
def _formats(info: dict) -> list[dict]:
    return [f for f in (info.get("formats") or [])
            if f.get("url") and f.get("ext") != "mhtml"
            and (f.get("protocol") or "https") in OK_PROTOCOLS]


def _is_https(f: dict) -> bool:
    return (f.get("protocol") or "https") in ("https", "http")


def audio_only(f: dict) -> bool:
    return f.get("vcodec") == "none" and f.get("acodec") != "none"


def video_only(f: dict) -> bool:
    return f.get("acodec") == "none" and f.get("vcodec") != "none"


def muxed(f: dict) -> bool:
    return f.get("vcodec") != "none" and f.get("acodec") != "none"


def _clean_audio(auds: list[dict]) -> list[dict]:
    stereo = [f for f in auds if (f.get("audio_channels") or 2) <= 2] or auds
    plain = [f for f in stereo
             if "drc" not in str(f.get("format_id", "")).lower()
             and not str(f.get("acodec") or "").startswith("iamf")] or stereo
    return [f for f in plain if _is_https(f)] or plain


def pick_audio(info: dict, prefer_aac: bool = False) -> dict | None:
    fs = _formats(info)
    auds = [f for f in fs if audio_only(f)]
    if not auds:
        mx = [f for f in fs if muxed(f)]
        return mx[-1] if mx else None
    auds = _clean_audio(auds)
    if prefer_aac:
        aac = [f for f in auds if str(f.get("acodec") or "").startswith("mp4a") or f.get("ext") == "m4a"]
        if aac:
            return aac[-1]
    return auds[-1]


def has_video(info: dict) -> bool:
    return any(f.get("vcodec") != "none" for f in _formats(info))


def has_audio(info: dict) -> bool:
    return any(f.get("acodec") != "none" for f in _formats(info))


def pick_video(info: dict, max_h: int | None, mode: str) -> tuple[dict | None, bool]:
    """Returns (format, single) where single=True means it already carries audio."""
    fs = _formats(info)
    vids = [f for f in fs if video_only(f)]
    single = False
    if not vids:
        vids = [f for f in fs if muxed(f)]
        single = True
    if not vids:
        return None, False
    if mode == "h264":  # H.264 output: avoid HDR sources (no tone mapping)
        vids = [f for f in vids if (f.get("dynamic_range") or "SDR") == "SDR"] or vids
    under = [f for f in vids if max_h is None or (f.get("height") or 0) <= max_h]
    if not under:
        lo = min(f.get("height") or 0 for f in vids)
        under = [f for f in vids if (f.get("height") or 0) == lo]
    top = max(f.get("height") or 0 for f in under)
    at = [f for f in under if (f.get("height") or 0) == top]
    at = [f for f in at if _is_https(f)] or at
    if mode == "h264":
        avc = [f for f in at if str(f.get("vcodec") or "").startswith("avc1")]
        if avc:
            return avc[-1], single
    return at[-1], single


def video_heights(info: dict) -> list[tuple[int, float]]:
    """[(height, max fps)] best first."""
    fs = _formats(info)
    vids = [f for f in fs if video_only(f)] or [f for f in fs if muxed(f) and f.get("height")]
    best: dict[int, float] = {}
    for f in vids:
        h = f.get("height") or 0
        if h > 0:
            best[h] = max(best.get(h, 0), f.get("fps") or 0)
    return sorted(best.items(), reverse=True)


def pick_preview(info: dict) -> dict | None:
    """A progressive (audio+video) https stream Qt can play directly."""
    cands = [f for f in _formats(info) if muxed(f) and _is_https(f) and (f.get("height") or 0) <= 720]
    return cands[-1] if cands else None


def pick_preview_parts(info: dict) -> tuple[dict | None, dict | None]:
    fs = _formats(info)
    vids = [f for f in fs if video_only(f) and _is_https(f) and (f.get("dynamic_range") or "SDR") == "SDR"]
    low = [f for f in vids if (f.get("height") or 0) <= 480]
    if not low and vids:
        h = min(f.get("height") or 0 for f in vids)
        low = [f for f in vids if (f.get("height") or 0) == h]
    avc = [f for f in low if str(f.get("vcodec") or "").startswith("avc1")]
    v = (avc or low)[-1] if (avc or low) else None
    auds = _clean_audio([f for f in fs if audio_only(f)])
    a = min(auds, key=lambda f: f.get("tbr") or 1e9) if auds else None
    return v, a


def pick_wave_audio(info: dict) -> dict | None:
    """Smallest decent audio stream: only used to draw the waveform."""
    fs = _formats(info)
    auds = _clean_audio([f for f in fs if audio_only(f)])
    if auds:
        return min(auds, key=lambda f: f.get("tbr") or 1e9)
    mx = [f for f in fs if muxed(f)]
    return min(mx, key=lambda f: f.get("tbr") or 1e9) if mx else None


def est_bytes(f: dict | None, seconds: float, duration: float) -> float:
    if not f:
        return 0.0
    tbr = f.get("tbr") or f.get("vbr") or f.get("abr")
    if tbr:
        return tbr * 1000 / 8 * seconds
    size = f.get("filesize") or f.get("filesize_approx")
    if size and duration:
        return size * seconds / duration
    return 0.0


def wait_seconds(*fmts: dict | None) -> float:
    """YouTube can enforce a short pre-playback wait: stream URLs return 403
    until the format's `available_at` time (yt-dlp sleeps for it too)."""
    at = max([f.get("available_at") or 0 for f in fmts if f] or [0])
    return max(0.0, at - time.time())


def header_blob(f: dict) -> str | None:
    h = f.get("http_headers") or {}
    return "".join(f"{k}: {v}\r\n" for k, v in h.items()) or None


def is_chunkable(f: dict) -> bool:
    """YouTube throttles open-ended range requests to ~playback speed; closed
    10 MB ranges download at full line speed (measured 10-60x faster)."""
    return _is_https(f) and "googlevideo.com" in (f.get("url") or "")
