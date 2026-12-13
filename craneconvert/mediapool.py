"""Media Pool: loads links (in parallel), thumbnails, waveforms, preview sources."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QMimeData, QProcess, QRectF, QSize, Qt, QTimer, QUrl, Signal, QObject
from PySide6.QtGui import QColor, QDrag, QFont, QImage, QPainter, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QStyle, QStyledItemDelegate, QToolButton, QVBoxLayout)

from . import config, ff, media, theme
from .waveform import WaveformLoader, source_args
from .workers import run_in_thread

log = logging.getLogger(__name__)
MIME_MEDIA = "application/x-craneconvert-media"


@dataclass
class MediaItem:
    id: int
    url: str
    status: str = "loading"        # loading | ready | error
    error: str = ""
    info: dict | None = None
    title: str = ""
    duration: float = 0.0
    fps: float = 30.0
    thumb: QImage | None = None
    thumb_gray: QImage | None = None
    thumb_area: int = 0
    peaks: object = None
    peak_rate: float = 50.0
    preview_url: QUrl | None = None
    preview_kind: str = ""
    note: str = ""
    mark_in: int | None = None
    mark_out: int | None = None
    retried: bool = False
    local: bool = False             # a file on disk rather than a link
    path: str | None = None         # downloaded copy of a web link (X, TikTok, Instagram, ...)
    real_thumb: bool = False        # thumb is a frame/cover, not the audio placeholder
    extra: dict = field(default_factory=dict)

    def frames(self, fps: int) -> int:
        return max(1, int(self.duration * fps))


def autocrop_letterbox(img: QImage) -> QImage:
    """YouTube's 4:3 thumbnails carry black bars around 16:9 content: drop them."""
    if img.isNull() or abs(img.width() / max(1, img.height()) - 4 / 3) > 0.05:
        return img
    small = img.scaled(64, 48, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    def band(y0, y1):
        vals = [QColor(small.pixel(x, y)).value() for y in range(y0, y1) for x in range(0, 64, 4)]
        return sum(vals) / len(vals)

    if band(0, 5) < 18 and band(43, 48) < 18:
        h = int(img.width() * 9 / 16)
        return img.copy(0, (img.height() - h) // 2, img.width(), h)
    return img


class MediaManager(QObject):
    itemAdded = Signal(int)
    itemChanged = Signal(int)
    itemReady = Signal(int)
    itemFailed = Signal(int)
    itemRemoved = Signal(int)
    previewChanged = Signal(int)
    entriesAdded = Signal(int, list)        # parent id, ids of the post's other videos
    _progress = Signal(int, float, str)     # from download threads
    MAX_LOADING = 3

    def __init__(self, ffmpeg: str, parent=None):
        super().__init__(parent)
        self.ffmpeg = ffmpeg
        self.net = QNetworkAccessManager(self)
        self.items: dict[int, MediaItem] = {}
        self.order: list[int] = []
        self._next = 1
        self._queue: list[int] = []
        self._loading = 0
        self._waves: dict[int, WaveformLoader] = {}
        self._procs: dict[int, QProcess] = {}
        self._files: list = []
        self._dirs: list = []
        self._cancel: dict[int, threading.Event] = {}
        self._progress.connect(self._on_progress)

    def get(self, mid: int | None) -> MediaItem | None:
        return self.items.get(mid) if mid is not None else None

    def ordered(self) -> list[MediaItem]:
        return [self.items[i] for i in self.order if i in self.items]

    # ------------------------------------------------------------ adding
    def add_urls(self, urls: list[str]) -> tuple[list[int], int]:
        """Returns (new ids, number of duplicates skipped)."""
        ids, dups = [], 0
        for raw in urls:
            url = raw.strip()
            if re.fullmatch(r"[\w-]{11}", url):
                url = f"https://www.youtube.com/watch?v={url}"
            if not media.is_url(url):
                continue
            vid = media.youtube_id(url)
            if any((vid and media.youtube_id(i.url) == vid) or i.url == url for i in self.items.values()):
                dups += 1
                continue
            mid = self._next
            self._next += 1
            item = MediaItem(mid, url, title=url)
            self.items[mid] = item
            self.order.append(mid)
            ids.append(mid)
            self.itemAdded.emit(mid)
            if vid:
                self._fetch_image(mid, f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg")
                self._fetch_oembed(mid, url)
            self._queue.append(mid)
        self._pump()
        return ids, dups

    def add_files(self, paths: list[str]) -> tuple[list[int], int]:
        """Local video/audio files. Returns (new ids, number of duplicates skipped)."""
        ids, dups = [], 0
        for raw in paths:
            p = Path(raw)
            if not p.is_file():
                continue
            path = str(p.resolve())
            if any(i.local and i.url.lower() == path.lower() for i in self.items.values()):
                dups += 1
                continue
            mid = self._next
            self._next += 1
            self.items[mid] = MediaItem(mid, path, title=p.stem, local=True)
            self.order.append(mid)
            ids.append(mid)
            self.itemAdded.emit(mid)
            self._queue.append(mid)
        self._pump()
        return ids, dups

    def _pump(self) -> None:
        while self._queue and self._loading < self.MAX_LOADING:
            mid = self._queue.pop(0)
            item = self.items.get(mid)
            if item is None:
                continue
            self._loading += 1
            url, ffmpeg = item.url, self.ffmpeg
            if item.local:
                run_in_thread(lambda u=url: media.probe_file(ffmpeg, u),
                              lambda info, err, mid=mid: self._on_info(mid, info, err))
            elif media.download_first(url):
                cancel = self._cancel[mid] = threading.Event()
                dest = config.CACHE_DIR / "web" / f"{os.getpid()}-{mid}"
                self._dirs.append(dest)
                item.note = "Downloading…"
                self.itemChanged.emit(mid)
                run_in_thread(lambda u=url, d=dest, c=cancel, m=mid: media.download_web(
                                  u, d, ffmpeg, progress=lambda pct, title: self._progress.emit(m, pct, title),
                                  cancel=c),
                              lambda res, err, mid=mid: self._on_download(mid, res, err))
            else:
                run_in_thread(lambda u=url: media.extract_info(u),
                              lambda info, err, mid=mid: self._on_info(mid, info, err))

    def _on_progress(self, mid: int, pct: float, title: str) -> None:
        item = self.items.get(mid)
        if item is None or item.status != "loading":
            return
        if title and item.title == item.url:
            item.title = title
        item.note = f"Downloading {pct:.0f}%" if pct >= 0 else "Downloading…"
        self.itemChanged.emit(mid)

    def _on_download(self, mid: int, result, err) -> None:
        self._loading -= 1
        self._cancel.pop(mid, None)
        self._pump()
        item = self.items.get(mid)
        if item is None or isinstance(err, media.Cancelled):
            return
        if err is not None or not result:
            item.status, item.note = "error", ""
            item.error = media.clean_error(err)
            if re.search(r"login|log in|cookies|sign in|private|age", item.error, re.I) and not media.COOKIES_BROWSER:
                item.error = re.sub(r"\s*Use --cookies.*$", "", item.error) + \
                    " — this post needs an account: turn on ⋯ → Sign-in cookies and add it again."
            log.warning("download failed %s: %s", item.url, item.error)
            self.itemChanged.emit(mid)
            self.itemFailed.emit(mid)
            return
        targets = [item]
        for n, (entry, _path, _pinfo) in enumerate(result[1:], 2):    # carousel / multi-video post
            nid = self._next
            self._next += 1
            url = entry.get("webpage_url") or item.url
            extra = MediaItem(nid, url if url != item.url else f"{item.url}#{n}", title=entry.get("title") or item.title)
            self.items[nid] = extra
            self.order.insert(self.order.index(mid) + n - 1, nid)
            targets.append(extra)
            self.itemAdded.emit(nid)
        if len(targets) > 1:
            self.entriesAdded.emit(mid, [t.id for t in targets[1:]])
        for target, (entry, path, pinfo) in zip(targets, result):
            self._apply_download(target, entry, path, pinfo)

    def _apply_download(self, item: MediaItem, entry: dict, path: str, info: dict) -> None:
        """A downloaded web video is handled like a local file, keeping the post's metadata."""
        info.update({"title": entry.get("title") or info["title"],
                     "uploader": entry.get("uploader") or entry.get("channel") or entry.get("uploader_id") or "",
                     "upload_date": entry.get("upload_date"), "webpage_url": entry.get("webpage_url") or item.url})
        item.info, item.path, item.note = info, path, ""
        item.title = (info["title"] or item.title)[:200]
        item.duration = float(info.get("duration") or entry.get("duration") or 0)
        self._files.append(Path(path))
        self._on_local_info(item)

    def _on_info(self, mid: int, info, err) -> None:
        self._loading -= 1
        self._pump()
        item = self.items.get(mid)
        if item is None:
            return
        if err is not None or not info:
            item.status = "error"
            item.error = media.clean_error(err)
            log.warning("load failed %s: %s", item.url, item.error)
            self.itemChanged.emit(mid)
            self.itemFailed.emit(mid)
            return
        item.info = info
        item.title = info.get("title") or item.title
        item.duration = float(info.get("duration") or 0)
        if item.local:
            self._on_local_info(item)
            return
        prev = media.pick_preview(info)
        best_v, _ = media.pick_video(info, None, "original")
        item.fps = float((best_v or prev or {}).get("fps") or 30) or 30.0
        if info.get("thumbnail"):
            self._fetch_image(mid, info["thumbnail"])
        wf = media.pick_wave_audio(info)
        chunk = ff.capabilities(self.ffmpeg).get("request_size", False)
        if wf is not None:
            loader = WaveformLoader(self.ffmpeg, self)
            loader.ready.connect(self._on_wave)
            self._waves[mid] = loader
            loader.start(mid, source_args(wf, chunk), item.duration, delay=media.wait_seconds(wf))
        if not media.has_video(info):
            src, kind = media.pick_audio(info), "audio"
        elif prev:
            src, kind = prev, "stream"
        else:
            src, kind = None, ""
            self._prepare_local(mid)
        if src is not None:
            # YouTube makes streams wait out a pre-roll ad (available_at); count it down in the pool
            wait = media.wait_seconds(src)
            item.preview_kind = kind
            if wait > 0.2:
                item.preview_url = None
                self._countdown(mid, time.time() + wait, QUrl(src["url"]), kind)
            else:
                item.preview_url = QUrl(src["url"])
        self._mark_ready(mid)        # usable on the timeline right away; renders wait for YouTube themselves
        self.itemChanged.emit(mid)

    def _countdown(self, mid: int, until: float, url: QUrl, kind: str) -> None:
        item = self.items.get(mid)
        if item is None:
            return
        left = until - time.time()
        if left <= 0:
            item.note = ""
            QTimer.singleShot(300, lambda: self._set_preview(mid, url, kind))
            self.itemChanged.emit(mid)
            return
        item.note = f"YouTube wait {left:.0f}s"
        self.itemChanged.emit(mid)
        QTimer.singleShot(500, lambda: self._countdown(mid, until, url, kind))

    def _on_local_info(self, item: MediaItem) -> None:
        mid, info = item.id, item.info
        f = info["formats"][0]
        src = f["url"]                      # the file on disk (an import, or a downloaded web video)
        item.fps = float(f.get("fps") or 30) or 30.0
        has_video = f.get("vcodec") != "none"
        item.preview_kind = "file" if has_video else "audio"
        item.preview_url = QUrl.fromLocalFile(src)
        if f.get("acodec") != "none":
            loader = WaveformLoader(self.ffmpeg, self)
            loader.ready.connect(self._on_wave)
            self._waves[mid] = loader
            loader.start(mid, ["-i", src], item.duration)
        if has_video or info.get("_cover"):
            # a frame 10% in for videos; the attached picture for audio with cover art (seeking would skip it)
            seek = ["-ss", f"{min(max(item.duration * 0.1, 0.0), 10.0):.2f}"] if has_video else []
            cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *seek, "-i", src,
                   "-map", "0:v:0", "-frames:v", "1", "-vf", "scale=480:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-"]
            run_in_thread(lambda: subprocess.run(cmd, capture_output=True, timeout=30,
                                                 creationflags=config.NO_WINDOW).stdout,
                          lambda data, err, mid=mid: self._on_local_thumb(mid, data))
        else:
            self._set_thumb(item, self._audio_tile(), real=False)
        self._mark_ready(mid)
        self.itemChanged.emit(mid)

    def _on_local_thumb(self, mid: int, data) -> None:
        item = self.items.get(mid)
        if item is None:
            return
        img = QImage.fromData(data) if data else QImage()
        if img.isNull():
            self._set_thumb(item, self._audio_tile(), real=False)
        else:
            self._set_thumb(item, img, real=True)
        self.itemChanged.emit(mid)

    def _set_thumb(self, item: MediaItem, img: QImage, real: bool) -> None:
        item.thumb, item.thumb_area, item.real_thumb = img, img.width() * img.height(), real
        item.thumb_gray = img.convertToFormat(QImage.Format_Grayscale8)

    @staticmethod
    def _audio_tile() -> QImage:
        img = QImage(320, 180, QImage.Format_RGB32)
        img.fill(QColor("#262626"))
        p = QPainter(img)
        theme.icon("music", "#9a9a9a", 64).paint(p, 128, 58, 64, 64)
        p.end()
        return img

    def _prepare_local_file_preview(self, mid: int) -> None:
        """Qt couldn't play this file directly: make a small H.264/AAC proxy for previewing."""
        item = self.items.get(mid)
        has_video = item.info["formats"][0].get("vcodec") != "none"
        out = config.CACHE_DIR / f"preview-{os.getpid()}-{mid}.{'mkv' if has_video else 'm4a'}"
        self._files.append(out)
        args = ["-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats",
                "-i", item.info["formats"][0]["url"]]
        if has_video:
            args += ["-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=-2:'min(480,ih)'", "-c:v", "libx264",
                     "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p"]
        else:
            args += ["-map", "0:a:0", "-vn"]
        args += ["-c:a", "aac", "-b:a", "128k", str(out)]
        item.preview_kind = "local-pending"
        self._run_preview_proc(mid, item, args, out, "file" if has_video else "audio")

    def _mark_ready(self, mid: int) -> None:
        item = self.items.get(mid)
        if item is not None and item.status == "loading":
            item.status = "ready"
            self.itemChanged.emit(mid)
            self.itemReady.emit(mid)

    def _set_preview(self, mid: int, url: QUrl | None, kind: str) -> None:
        item = self.items.get(mid)
        if item is not None:
            item.preview_url, item.preview_kind = url, kind
            self.previewChanged.emit(mid)

    def _on_wave(self, mid: int, peaks, rate: float) -> None:
        item = self.items.get(mid)
        if item is not None:
            item.peaks, item.peak_rate = peaks, rate
            self.itemChanged.emit(mid)

    # ------------------------------------------------------------ preview fallback
    def preview_failed(self, mid: int, msg: str) -> None:
        item = self.items.get(mid)
        if item is None or item.info is None or item.preview_kind == "local-pending":
            return
        log.info("preview failed for %s (%s): %s", mid, item.preview_kind, msg)
        if item.local or item.path:
            if item.preview_kind in ("file", "audio"):
                self._prepare_local_file_preview(mid)
            return
        if item.preview_kind == "stream":
            prev = media.pick_preview(item.info)
            wait = media.wait_seconds(prev)
            if wait > 0 and not item.retried:
                item.retried = True
                self._set_preview(mid, None, "stream")
                QTimer.singleShot(int(wait * 1000) + 300, lambda: self._set_preview(mid, QUrl(prev["url"]), "stream"))
                return
            self._prepare_local(mid)

    def _prepare_local(self, mid: int) -> None:
        item = self.items.get(mid)
        v, a = media.pick_preview_parts(item.info)
        if v is None:
            item.note = "No preview"
            self._set_preview(mid, None, "none")
            return
        item.preview_kind = "local-pending"
        item.preview_url = None
        out = config.CACHE_DIR / f"preview-{os.getpid()}-{mid}.mkv"
        self._files.append(out)
        chunk = ff.capabilities(self.ffmpeg).get("request_size", False)
        args = ["-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats"]
        args += ff.format_input(v, chunk_ok=chunk)
        if a:
            args += ff.format_input(a, chunk_ok=chunk)
        args += ["-map", "0:v:0", *(["-map", "1:a:0"] if a else []), "-c", "copy", "-f", "matroska", str(out)]
        self._run_preview_proc(mid, item, args, out, "local", wait=media.wait_seconds(v, a))

    def _run_preview_proc(self, mid: int, item: MediaItem, args: list[str], out, kind: str, wait: float = 0) -> None:
        """Run an ffmpeg preview job with progress in the pool tile; swap the preview in when done."""
        proc = QProcess(self)
        proc.setProgram(self.ffmpeg)
        proc.setArguments(args)
        buf = {"s": ""}
        dur = item.duration

        def on_out():
            buf["s"] += bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
            *lines, buf["s"] = buf["s"].split("\n")
            for line in lines:
                k, _, val = line.strip().partition("=")
                if k == "out_time_us" and val.isdigit() and dur > 0:
                    item.note = f"Preparing preview {min(100, int(val) / 1e6 / dur * 100):.0f}%"
                    self.itemChanged.emit(mid)

        def on_done(code, _st):
            self._procs.pop(mid, None)
            if mid not in self.items:
                return
            item.note = ""
            if code == 0 and out.exists():
                self._set_preview(mid, QUrl.fromLocalFile(str(out)), kind)
                item.preview_kind = kind + "-proxy" if kind in ("file", "audio") else kind
            else:
                item.note = "No preview"
                self._set_preview(mid, None, "none")
            self.itemChanged.emit(mid)

        proc.readyReadStandardOutput.connect(on_out)
        proc.finished.connect(on_done)
        self._procs[mid] = proc
        item.note = "Preparing preview…"
        self.itemChanged.emit(mid)
        if wait > 0:
            QTimer.singleShot(int(wait * 1000) + 300, proc.start)
        else:
            proc.start()

    # ------------------------------------------------------------ removal / shutdown
    def remove(self, mid: int) -> None:
        item = self.items.pop(mid, None)
        if item is None:
            return
        self.order = [i for i in self.order if i != mid]
        if mid in self._queue:
            self._queue.remove(mid)
        if mid in self._cancel:
            self._cancel[mid].set()                 # stop a running download
        w = self._waves.pop(mid, None)
        if w:
            w.cancel()
        p = self._procs.pop(mid, None)
        if p:
            p.kill()
        self.itemRemoved.emit(mid)

    def shutdown(self) -> None:
        for ev in self._cancel.values():
            ev.set()
        for w in self._waves.values():
            w.cancel()
        for p in self._procs.values():
            p.kill()
            p.waitForFinished(1500)
        for f in self._files:
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass
        import shutil
        for d in self._dirs:                        # downloaded X / TikTok / Instagram videos
            shutil.rmtree(d, ignore_errors=True)

    # ------------------------------------------------------------ network bits
    def _fetch_image(self, mid: int, url: str) -> None:
        reply = self.net.get(QNetworkRequest(QUrl(url)))
        reply.finished.connect(lambda r=reply: self._on_image(mid, r))

    def _on_image(self, mid: int, reply: QNetworkReply) -> None:
        ok = reply.error() == QNetworkReply.NetworkError.NoError
        data = bytes(reply.readAll())
        reply.deleteLater()
        item = self.items.get(mid)
        if item is None or not ok:
            return
        img = autocrop_letterbox(QImage.fromData(data))
        if img.isNull() or img.width() * img.height() <= item.thumb_area:
            return
        item.thumb, item.thumb_area = img, img.width() * img.height()
        item.thumb_gray = img.convertToFormat(QImage.Format_Grayscale8)
        self.itemChanged.emit(mid)

    def _fetch_oembed(self, mid: int, url: str) -> None:
        q = QUrl(f"https://www.youtube.com/oembed?format=json&url={quote(url, safe='')}")
        reply = self.net.get(QNetworkRequest(q))
        reply.finished.connect(lambda r=reply: self._on_oembed(mid, r))

    def _on_oembed(self, mid: int, reply: QNetworkReply) -> None:
        data = bytes(reply.readAll())
        reply.deleteLater()
        item = self.items.get(mid)
        if item is None or item.info is not None:
            return
        try:
            item.title = json.loads(data).get("title") or item.title
            self.itemChanged.emit(mid)
        except ValueError:
            pass


# ====================================================================== widgets
class LinkBox(QPlainTextEdit):
    """Paste one or many links (or file paths); Enter adds them (Shift+Enter = new line)."""
    submitted = Signal()
    filesDropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setPlaceholderText("Paste YouTube, X, TikTok or Instagram links, or file paths — then Enter")
        self.setFixedHeight(46)
        self.setTabChangesFocus(True)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ShiftModifier):
            self.submitted.emit()
            return
        super().keyPressEvent(e)

    def canInsertFromMimeData(self, source) -> bool:
        return source.hasUrls() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        files = [u.toLocalFile() for u in source.urls() if u.isLocalFile()] if source.hasUrls() else []
        if files:                                   # files dragged/pasted from Explorer: import them
            self.filesDropped.emit(files)
            return
        self.insertPlainText(source.text())


class PoolDelegate(QStyledItemDelegate):
    W, H = 148, 126

    def __init__(self, mm: MediaManager, parent=None):
        super().__init__(parent)
        self.mm = mm

    def sizeHint(self, _opt, _idx) -> QSize:
        return QSize(self.W, self.H)

    def paint(self, p: QPainter, opt, idx) -> None:
        item = self.mm.get(idx.data(Qt.UserRole))
        if item is None:
            return
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(opt.rect).adjusted(5, 5, -5, -5)
        th = QRectF(r.x(), r.y(), r.width(), r.width() * 9 / 16)
        p.fillRect(th, QColor("#0c0c0c"))
        if item.thumb is not None:
            s = item.thumb.size().scaled(th.size().toSize(), Qt.KeepAspectRatioByExpanding)
            src = QRectF(0, 0, item.thumb.width(), item.thumb.height())
            if s.width() > th.width():
                cut = (item.thumb.width() - item.thumb.height() * th.width() / th.height()) / 2
                src.adjust(cut, 0, -cut, 0)
            p.drawImage(th, item.thumb, src)
        selected = bool(opt.state & QStyle.State_Selected)
        f = QFont(opt.font)
        f.setPointSizeF(8)
        p.setFont(f)
        if item.status != "ready" or item.note:
            p.fillRect(th, QColor(0, 0, 0, 160))
            p.setPen(QColor("#e0e0e0" if item.status != "error" else "#ffffff"))
            txt = {"loading": "Loading…", "error": "Error"}.get(item.status, item.note)
            if item.note and item.status != "error":
                txt = item.note                     # e.g. "Downloading 40%", "YouTube wait 12s"
            p.drawText(th, Qt.AlignCenter, txt)
        if item.duration:
            d = media.fmt_time(item.duration * 1000, 0)
            w = p.fontMetrics().horizontalAdvance(d) + 8
            badge = QRectF(th.right() - w - 3, th.bottom() - 16, w, 13)
            p.fillRect(badge, QColor(0, 0, 0, 200))
            p.setPen(QColor("#f0f0f0"))
            p.drawText(badge, Qt.AlignCenter, d)
        if selected:
            p.setPen(QColor("#f0f0f0"))
            p.setBrush(Qt.NoBrush)
            p.drawRect(th.adjusted(-1, -1, 1, 1))
        p.setPen(QColor("#f0f0f0" if selected else "#c8c8c8"))
        tr = QRectF(r.x(), th.bottom() + 3, r.width(), r.bottom() - th.bottom() - 3)
        title = p.fontMetrics().elidedText(item.title, Qt.ElideRight, int(tr.width() * 2 - 12))
        p.drawText(tr, Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, title)
        p.restore()


class PoolList(QListWidget):
    def __init__(self, mm: MediaManager, parent=None):
        super().__init__(parent)
        self.mm = mm
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setUniformItemSizes(True)
        self.setSpacing(2)
        self.setWrapping(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setItemDelegate(PoolDelegate(mm, self))
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)

    def startDrag(self, _actions) -> None:
        ids = [it.data(Qt.UserRole) for it in self.selectedItems()]
        ids = [i for i in ids if self.mm.get(i) and self.mm.get(i).status == "ready"]
        if not ids:
            return
        md = QMimeData()
        md.setData(MIME_MEDIA, ",".join(map(str, ids)).encode())
        drag = QDrag(self)
        drag.setMimeData(md)
        first = self.mm.get(ids[0])
        if first.thumb is not None:
            drag.setPixmap(QPixmap.fromImage(first.thumb.scaledToWidth(120, Qt.SmoothTransformation)))
        drag.exec(Qt.CopyAction)


class MediaPoolPanel(QFrame):
    linksSubmitted = Signal(list)
    filesSubmitted = Signal(list)
    importRequested = Signal()

    def __init__(self, mm: MediaManager, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.mm = mm
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        head = QFrame()
        head.setObjectName("panelHead")
        head.setFixedHeight(26)
        hh = QHBoxLayout(head)
        hh.setContentsMargins(8, 0, 6, 0)
        self.title = QLabel("Media Pool")
        self.title.setObjectName("panelTitle")
        self.count = QLabel("")
        self.count.setObjectName("dim")
        hh.addWidget(self.title)
        hh.addStretch(1)
        hh.addWidget(self.count)
        v.addWidget(head)
        box = QHBoxLayout()
        box.setContentsMargins(6, 6, 6, 4)
        box.setSpacing(4)
        self.links = LinkBox()
        self.add_btn = QToolButton()
        self.add_btn.setIcon(theme.icon("add"))
        self.add_btn.setToolTip("Add the links (Enter)")
        self.add_btn.setFixedSize(30, 22)
        self.import_btn = QToolButton()
        self.import_btn.setIcon(theme.icon("folder"))
        self.import_btn.setToolTip("Import video / audio files (Ctrl+I) — or drag files in from Explorer")
        self.import_btn.setFixedSize(30, 22)
        btns = QVBoxLayout()
        btns.setSpacing(2)
        btns.addWidget(self.add_btn)
        btns.addWidget(self.import_btn)
        box.addWidget(self.links, 1)
        box.addLayout(btns)
        v.addLayout(box)
        self.list = PoolList(mm)
        v.addWidget(self.list, 1)
        self.links.submitted.connect(self._submit)
        self.links.filesDropped.connect(self.filesSubmitted)
        self.add_btn.clicked.connect(self._submit)
        self.import_btn.clicked.connect(self.importRequested)
        mm.itemAdded.connect(self._on_added)
        mm.itemChanged.connect(lambda _mid: self.list.viewport().update())
        mm.itemRemoved.connect(self._on_removed)

    def _submit(self) -> None:
        text = self.links.toPlainText()
        urls = media.find_urls(text)
        files = media.find_files(text)
        if not urls and not files and re.fullmatch(r"\s*[\w-]{11}\s*", text or ""):
            urls = [text.strip()]
        if urls or files:
            self.links.clear()
        if urls:
            self.linksSubmitted.emit(urls)
        if files:
            self.filesSubmitted.emit(files)

    def _on_added(self, mid: int) -> None:
        it = QListWidgetItem()
        it.setData(Qt.UserRole, mid)
        self.list.addItem(it)
        self._update_count()

    def _on_removed(self, mid: int) -> None:
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == mid:
                self.list.takeItem(i)
                break
        self._update_count()

    def _update_count(self) -> None:
        n = self.list.count()
        self.count.setText(f"{n} clip{'s' if n != 1 else ''}" if n else "")

    def selected_ids(self) -> list[int]:
        return [it.data(Qt.UserRole) for it in self.list.selectedItems()]

    def select(self, mid: int) -> None:
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setSelected(it.data(Qt.UserRole) == mid)
