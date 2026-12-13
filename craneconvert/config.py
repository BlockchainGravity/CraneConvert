"""Paths, tool discovery and other process-wide constants."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "CraneConvert"
APP_ID = "CraneConvert.App"  # Windows AppUserModelID: ties the window to the pinned shortcut

FROZEN = bool(getattr(sys, "frozen", False))          # running from the packaged build
if FROZEN:
    APP_DIR = Path(sys.executable).resolve().parent    # install folder (CraneConvert.exe, bin\)
    RES_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))  # bundled resources
else:
    APP_DIR = Path(__file__).resolve().parent.parent
    RES_DIR = APP_DIR
ICON_PATH = RES_DIR / "assets" / "craneconvert.ico"
BIN_DIR = APP_DIR / "bin"                              # bundled ffmpeg.exe / deno.exe

DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_NAME
CACHE_DIR = DATA_DIR / "cache"
WORK_DIR = DATA_DIR / "work"
PYLIB_DIR = DATA_DIR / "pylib"                         # newer yt-dlp for the packaged build
LOG_PATH = DATA_DIR / "craneconvert.log"

NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # subprocess.CREATE_NO_WINDOW


def ensure_dirs() -> None:
    for d in (DATA_DIR, CACHE_DIR, WORK_DIR):
        d.mkdir(parents=True, exist_ok=True)


def venv_python() -> str:
    """Console python of the running environment (for `python -m yt_dlp`)."""
    exe = Path(sys.executable)
    cand = exe.with_name("python.exe")
    return str(cand if cand.exists() else exe)


def ytdlp_command() -> tuple[str, list[str]]:
    """Program + leading args that run the yt-dlp CLI (fallback downloads)."""
    if FROZEN:
        return str(APP_DIR / "craneconvert-ytdlp.exe"), []
    return venv_python(), ["-m", "yt_dlp"]


def find_ffmpeg() -> str | None:
    local = BIN_DIR / "ffmpeg.exe"
    if local.exists():
        return str(local)
    found = shutil.which("ffmpeg")
    if found:
        return found
    winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if winget.is_dir():
        for pkg in winget.iterdir():
            if "ffmpeg" in pkg.name.lower():
                for exe in pkg.glob("*/bin/ffmpeg.exe"):
                    return str(exe)
    return None


def find_deno() -> str | None:
    local = BIN_DIR / "deno.exe"
    if local.exists():
        return str(local)
    found = shutil.which("deno")
    if found:
        return found
    cand = Path.home() / ".deno" / "bin" / "deno.exe"
    return str(cand) if cand.exists() else None


def find_node() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base and (Path(base) / "nodejs" / "node.exe").exists():
            return str(Path(base) / "nodejs" / "node.exe")
    return None


def find_uv() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    cand = Path.home() / ".local" / "bin" / "uv.exe"
    return str(cand) if cand.exists() else None


def js_runtimes() -> dict:
    """yt-dlp needs a JS runtime for YouTube: the bundled deno first, node as a fallback."""
    deno = find_deno()
    rt: dict = {"deno": {"path": deno} if deno else {}}
    node = find_node()
    if node:
        rt["node"] = {"path": node}
    return rt


def js_runtime_cli() -> list[str]:
    args: list[str] = []
    deno = find_deno()
    if deno:
        args += ["--js-runtimes", f"deno:{deno}"]
    node = find_node()
    if node:
        args += ["--js-runtimes", f"node:{node}"]
    return args
