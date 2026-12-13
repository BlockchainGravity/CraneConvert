"""yt-dlp updates for the packaged build.

YouTube changes often, so yt-dlp needs frequent updates. A frozen app can't
pip-install, but yt-dlp (and yt-dlp-ejs) are pure Python: newer wheels from PyPI
are unpacked to %LOCALAPPDATA%\\CraneConvert\\pylib\\<version> and put first on
sys.path at startup (before anything imports yt_dlp).
"""
from __future__ import annotations

import io
import json
import logging
import re
import shutil
import sys
import urllib.request
import zipfile

from . import config

log = logging.getLogger(__name__)
_UA = {"User-Agent": "CraneConvert-updater"}


def vkey(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "0"))


def bundled_version() -> str:
    f = config.RES_DIR / "bundled_ytdlp.txt"
    return f.read_text(encoding="utf-8").strip() if f.exists() else "0"


def activate() -> str | None:
    """Put the newest downloaded yt-dlp first on sys.path if it beats the bundled one."""
    if not config.FROZEN or not config.PYLIB_DIR.is_dir():
        return None
    dirs = [d for d in config.PYLIB_DIR.iterdir() if (d / "yt_dlp" / "version.py").exists()]
    best = max(dirs, key=lambda d: vkey(d.name), default=None)
    if best is not None and vkey(best.name) > vkey(bundled_version()):
        sys.path.insert(0, str(best))
        return best.name
    return None


def _get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=_UA), timeout=30) as r:
        return r.read()


def _wheel_url(meta: dict) -> str:
    for f in meta.get("urls") or []:
        if f.get("filename", "").endswith("py3-none-any.whl"):
            return f["url"]
    raise RuntimeError("no pure-Python wheel on PyPI")


def check_and_update(current: str) -> str | None:
    """Blocking. Returns the new version when one was installed, else None."""
    meta = json.loads(_get("https://pypi.org/pypi/yt-dlp/json"))
    latest = meta["info"]["version"]
    if vkey(latest) <= vkey(current):
        return None
    config.PYLIB_DIR.mkdir(parents=True, exist_ok=True)
    tmp = config.PYLIB_DIR / f"{latest}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    zipfile.ZipFile(io.BytesIO(_get(_wheel_url(meta)))).extractall(tmp)
    req = " ".join(r for r in (meta["info"].get("requires_dist") or []) if r.startswith("yt-dlp-ejs"))
    m = re.search(r"yt-dlp-ejs\s*==\s*([\w.]+)", req)
    if m:
        ejs = json.loads(_get(f"https://pypi.org/pypi/yt-dlp-ejs/{m.group(1)}/json"))
        zipfile.ZipFile(io.BytesIO(_get(_wheel_url(ejs)))).extractall(tmp)
    target = config.PYLIB_DIR / latest
    shutil.rmtree(target, ignore_errors=True)
    tmp.rename(target)
    for d in config.PYLIB_DIR.iterdir():          # keep only the newest
        if d != target and d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
    log.info("yt-dlp %s unpacked to %s", latest, target)
    return latest
