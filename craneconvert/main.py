"""Entry point: logging, single instance, app + window."""
from __future__ import annotations

import logging
import logging.handlers
import os
import sys
import threading
import time


def _setup_logging() -> None:
    from . import config

    handler = logging.handlers.RotatingFileHandler(config.LOG_PATH, maxBytes=1_000_000, backupCount=1,
                                                   encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    class _ToLog:
        def __init__(self, level):
            self.level = level

        def write(self, s):
            if s.strip():
                logging.getLogger("stdio").log(self.level, s.rstrip())

        def flush(self):
            pass

    if sys.stdout is None:          # pythonw: no console
        sys.stdout = _ToLog(logging.INFO)
    if sys.stderr is None:
        sys.stderr = _ToLog(logging.WARNING)
    sys.excepthook = lambda *exc: logging.getLogger("crash").error("Unhandled exception", exc_info=exc)


def _cleanup_old_files() -> None:
    import shutil

    from . import config

    cutoff = time.time() - 12 * 3600
    for d in (config.CACHE_DIR, config.WORK_DIR):
        for p in d.iterdir():
            try:
                if p.stat().st_mtime < cutoff:
                    shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink()
            except OSError:
                pass


def _prewarm() -> None:
    """Import yt-dlp in the background so the first link loads faster."""
    try:
        import yt_dlp  # noqa: F401
        from yt_dlp.extractor import youtube  # noqa: F401
    except Exception:
        logging.getLogger(__name__).exception("prewarm failed")


def _selftest(app, win, out_dir: str, url: str) -> None:
    """--selftest OUT URL: load a link, wait for a real preview frame, render an MP4, write
    OUT/selftest.json and quit. Verifies a packaged build end to end."""
    import json
    from pathlib import Path

    from PySide6.QtCore import QTimer

    from . import config, ff, media

    t0 = time.monotonic()
    res = {"url": url, "frozen": config.FROZEN, "ffmpeg": win.ffmpeg, "deno": config.find_deno(),
           "yt_dlp": None, "preview_frame": False, "render": None, "ok": False}
    st = {"stage": "load"}
    win.render.folder = out_dir
    if Path(url).is_file():
        win.import_files([url])          # a local file (video or audio) instead of a link
    else:
        win.add_links([url])

    def finish(err=None):
        res["seconds"] = round(time.monotonic() - t0, 1)
        res["error"] = err
        res["yt_dlp"] = media.ytdlp_version()
        res["encoder"] = ff.capabilities(win.ffmpeg).get("encoder")
        Path(out_dir, "selftest.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
        win.jobs.cancel_all()
        win._dirty = False
        app.quit()

    def poll():
        if time.monotonic() - t0 > 240:
            return finish(f"timeout in stage {st['stage']}")
        if st["stage"] == "load" and win.tl.clips:
            st["stage"] = "preview"
        if st["stage"] == "preview":
            win.pb.seek(win.tl.fps * 2)
            item = win.mm.get(win.tl.clips[0].media_id)
            player = win.pb.active_player
            audio_ready = (item is not None and item.preview_kind.startswith("audio")
                           and player is not None and player.ready)
            if win.pb.image is not None or audio_ready:
                res["preview_frame"] = True
                st["stage"] = "render"
                r = win.render
                r.single.setChecked(True)
                r.mp4_btn.setChecked(True)
                r.quality.setCurrentIndex(max(0, r.quality.findData(720)))
                r.name.setText("selftest")
                c = win.tl.clips[0]
                win.tl.mark_in, win.tl.mark_out = c.start + win.tl.fps * 2, c.start + win.tl.fps * 6
                r.inout.setChecked(True)
                win.do_render()
            elif time.monotonic() - t0 > 120:
                st["stage"] = "render-no-preview"
                res["preview_frame"] = False
        if st["stage"] == "render" and win.jobs.jobs and not win.jobs.active():
            j = win.jobs.jobs[0]
            res["render"] = {"state": j.state, "status": j.status, "error": j.error,
                             "file": str(j.spec.out_path) if j.state == "done" else None}
            res["ok"] = j.state == "done" and res["preview_frame"]
            return finish()
        if st["stage"] == "render-no-preview":
            return finish("no preview frame")
        QTimer.singleShot(250, poll)

    QTimer.singleShot(250, poll)


_MUTEX = None


def main() -> int:
    from . import config, media, updater, winshell

    config.ensure_dirs()
    _setup_logging()
    updater.activate()                 # newer yt-dlp downloaded by the packaged build, if any
    winshell.set_app_id(config.APP_ID)
    os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")
    threading.Thread(target=_prewarm, daemon=True).start()
    selftest = None
    if "--selftest" in sys.argv:
        i = sys.argv.index("--selftest")
        selftest = (sys.argv[i + 1], sys.argv[i + 2])
        sys.argv = sys.argv[:i]

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication(sys.argv)
    app.setOrganizationName("CraneConvertSelftest" if selftest else "CraneConvert")
    app.setApplicationName("CraneConvert")
    if config.ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(config.ICON_PATH)))

    from pathlib import Path

    # links and files from the command line ("Open with CraneConvert", files dropped on the exe)
    open_args = [a for a in sys.argv[1:] if media.is_url(a) or Path(a).is_file()]
    server_name = f"CraneConvert-{os.environ.get('USERNAME', 'user')}" + ("-selftest" if selftest else "")
    # Explorer starts one process per file for "Open with" on a multi-selection: a named mutex
    # decides who owns the window; everyone else hands its files to that instance.
    global _MUTEX
    import ctypes
    _MUTEX = ctypes.windll.kernel32.CreateMutexW(None, False, f"Local\\{server_name}")
    other = ctypes.windll.kernel32.GetLastError() == 183          # ERROR_ALREADY_EXISTS
    deadline = time.monotonic() + (10.0 if other else 0.3)
    while True:
        sock = QLocalSocket()
        sock.connectToServer(server_name)
        if sock.waitForConnected(300):     # already running: hand over and quit
            sock.write(("\n".join(open_args) or "show").encode("utf-8"))
            sock.flush()
            sock.waitForBytesWritten(1000)
            sock.disconnectFromServer()
            return 0
        if time.monotonic() > deadline:
            break                          # nobody answered: become the main instance
        time.sleep(0.15)

    from . import app as app_mod, theme, workers

    workers.init()
    theme.apply(app)
    ffmpeg = config.find_ffmpeg()
    if not ffmpeg:
        QMessageBox.critical(None, "CraneConvert", "ffmpeg wasn't found.\n\nInstall it (winget install Gyan.FFmpeg) "
                                               f"or put ffmpeg.exe in {config.APP_DIR / 'bin'}.")
        return 1

    win = app_mod.MainWindow(ffmpeg)
    win.show()

    QLocalServer.removeServer(server_name)
    server = QLocalServer()
    server.listen(server_name)

    def on_conn():
        conn = server.nextPendingConnection()
        if conn is None:
            return

        def read():
            msg = bytes(conn.readAll()).decode("utf-8", "replace").strip()
            win.bring_to_front("" if msg == "show" else msg)
            conn.disconnectFromServer()

        conn.readyRead.connect(read)

    server.newConnection.connect(on_conn)
    threading.Thread(target=_cleanup_old_files, daemon=True).start()
    if selftest:
        win.act_autoadd.setChecked(False)
        win.act_autoupdate.setChecked(False)
        win.toolbar.mute_btn.setChecked(True)
        _selftest(app, win, *selftest)
    elif open_args:
        QTimer.singleShot(0, lambda: win.open_args(open_args))
    return app.exec()
