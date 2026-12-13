"""CraneConvert main window: a stripped-down Resolve Edit page for clipping links."""
from __future__ import annotations

import logging
import os
import re
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import QProcess, QSettings, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu,
                               QMessageBox, QSplitter, QToolButton, QVBoxLayout, QWidget)

from . import __version__, config, ff, keymap, media, theme, updater
from .jobs import ENC_LABEL, JobManager, Segment, SourceSpec, TimelineSpec
from .mediapool import MediaManager, MediaPoolPanel
from .model import Timeline, span_fades
from .player import TimelinePlayback
from .render_panel import RenderPanel
from .timeline_view import TimelineToolbar, TimelineView
from .viewers import SourceViewer, TimelineViewer
from .winshell import TaskbarProgress
from .workers import run_in_thread

log = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, ffmpeg: str):
        super().__init__()
        self.setWindowTitle("CraneConvert")
        if config.ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(config.ICON_PATH)))
        self.setMinimumSize(1200, 760)
        self.setAcceptDrops(True)
        self.ffmpeg = ffmpeg
        self.settings = QSettings()
        self.caps: dict | None = None
        self.tl = Timeline()
        self.mm = MediaManager(ffmpeg, self)
        self.pb = TimelinePlayback(self.tl, self.mm, self)
        self.jobs = JobManager(ffmpeg, self)
        self.active = "timeline"
        self._append_queue: list[int] = []
        self._convert_pending: list[tuple[int, str | None]] = []   # (media id, kind) waiting to load
        self._clipboard: list[tuple] = []
        self._clipboard_text: str | None = None
        self._last_clip: str | None = None
        self._stop_at: int | None = None
        self._taskbar: TaskbarProgress | None = None
        self._upd_proc: QProcess | None = None
        self._dirty = False
        self._seek_pending: float | None = None
        self._seek_timer = QTimer(self)
        self._seek_timer.setSingleShot(True)
        self._seek_timer.setInterval(40)
        self._seek_timer.timeout.connect(self._apply_seek)
        self._build()
        self._wire()
        self._make_shortcuts()
        self._restore()
        run_in_thread(lambda: ff.capabilities(ffmpeg), self._on_caps)
        QTimer.singleShot(600, self._check_clipboard)
        QTimer.singleShot(15000, self._maybe_auto_update)

    # ================================================================ layout
    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        header = QFrame()
        header.setObjectName("panelHead")
        header.setFixedHeight(32)
        hh = QHBoxLayout(header)
        hh.setContentsMargins(10, 0, 6, 0)
        logo = QLabel()
        if config.ICON_PATH.exists():
            logo.setPixmap(QIcon(str(config.ICON_PATH)).pixmap(18, 18))
        name = QLabel("CRANECONVERT")
        name.setObjectName("appName")
        self.tl_info = QLabel("Timeline 1")
        self.tl_info.setObjectName("dim")
        self.menu_btn = QToolButton()
        self.menu_btn.setObjectName("flat")
        self.menu_btn.setIcon(theme.icon("more"))
        self.menu_btn.setPopupMode(QToolButton.InstantPopup)
        self.menu_btn.setMenu(self._build_menu())
        self.menu_btn.setFocusPolicy(Qt.NoFocus)
        hh.addWidget(logo)
        hh.addSpacing(6)
        hh.addWidget(name)
        hh.addStretch(1)
        hh.addWidget(self.tl_info)
        hh.addStretch(1)
        hh.addWidget(self.menu_btn)
        v.addWidget(header)

        self.pool = MediaPoolPanel(self.mm)
        self.source = SourceViewer(self.mm, self.tl)
        self.source.loop_btn.hide()
        self.tlviewer = TimelineViewer(self.pb, self.tl)
        self.render = RenderPanel(self.settings)
        self.top_split = QSplitter(Qt.Horizontal)
        for w in (self.pool, self.source, self.tlviewer, self.render):
            self.top_split.addWidget(w)
        self.top_split.setChildrenCollapsible(False)
        self.top_split.setHandleWidth(3)
        self.top_split.setStretchFactor(1, 1)
        self.top_split.setStretchFactor(2, 1)

        bottom = QFrame()
        bottom.setObjectName("panel")
        bv = QVBoxLayout(bottom)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(0)
        self.toolbar = TimelineToolbar()
        self.view = TimelineView(self.tl, self.mm)
        bv.addWidget(self.toolbar)
        bv.addWidget(self.view, 1)

        self.main_split = QSplitter(Qt.Vertical)
        self.main_split.addWidget(self.top_split)
        self.main_split.addWidget(bottom)
        self.main_split.setChildrenCollapsible(False)
        self.main_split.setHandleWidth(3)
        v.addWidget(self.main_split, 1)

        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.enc_lbl = QLabel("")
        self.enc_lbl.setObjectName("dim")
        sb.addPermanentWidget(self.enc_lbl)

    def _build_menu(self) -> QMenu:
        m = QMenu(self)
        m.addAction("Add links from clipboard\tCtrl+V", self._paste_links_from_clipboard)
        m.addAction("Import media files…\tCtrl+I", self.import_dialog)
        m.addAction("Convert files to MP4 / MP3…", self.convert_dialog)
        m.addSeparator()
        self.act_autoappend = m.addAction("Append new links to the timeline")
        self.act_autoappend.setCheckable(True)
        self.act_autoadd = m.addAction("Auto-add copied YouTube / X / TikTok / Instagram links")
        self.act_autoadd.setCheckable(True)
        cm = m.addMenu("Sign-in cookies for private / age-restricted posts")
        self.cookie_group = []
        for label, value in (("Off", ""), ("Firefox", "firefox"), ("Chrome", "chrome"), ("Edge", "edge"),
                             ("Brave", "brave"), ("Opera", "opera"), ("Vivaldi", "vivaldi")):
            act = cm.addAction(label)
            act.setCheckable(True)
            act.setData(value)
            act.triggered.connect(lambda _c=False, v=value: self.set_cookies_browser(v))
            self.cookie_group.append(act)
        cm.addSeparator()
        note = cm.addAction("Uses your browser's logins (Firefox works best on Windows)")
        note.setEnabled(False)
        self.act_autoupdate = m.addAction("Keep yt-dlp updated automatically")
        self.act_autoupdate.setCheckable(True)
        m.addSeparator()
        m.addAction("Update yt-dlp now", lambda: self.update_ytdlp(False))
        m.addAction("Open log file", lambda: config.LOG_PATH.exists() and os.startfile(str(config.LOG_PATH)))
        m.addSeparator()
        m.addAction("Keyboard shortcuts", self._show_shortcuts)
        m.addAction("About CraneConvert", self._show_about)
        return m

    def _wire(self) -> None:
        self.pool.linksSubmitted.connect(self.add_links)
        self.pool.filesSubmitted.connect(self.import_files)
        self.pool.importRequested.connect(self.import_dialog)
        self.view.filesDropped.connect(self.import_files)
        self.pool.list.itemSelectionChanged.connect(self._on_pool_selection)
        self.pool.list.itemDoubleClicked.connect(lambda it: self._open_in_source(it.data(Qt.UserRole)))
        self.pool.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.pool.list.customContextMenuRequested.connect(self._pool_menu)
        self.mm.itemReady.connect(self._on_item_ready)
        self.mm.itemFailed.connect(self._on_item_failed)
        self.mm.entriesAdded.connect(self._on_entries_added)
        self.mm.itemChanged.connect(lambda _mid: self.view.update())
        self.mm.previewChanged.connect(self.pb.source_changed)
        self.source.activated.connect(lambda: self.set_active("source"))
        self.source.appendRequested.connect(lambda: self.edit_from_source("append"))
        self.tlviewer.activated.connect(lambda: self.set_active("timeline"))
        self.view.activated.connect(lambda: self.set_active("timeline"))
        self.view.seekRequested.connect(self._seek_timeline)
        self.view.mediaDropped.connect(self._on_media_dropped)
        self.view.sourceDropped.connect(self._on_source_dropped)
        self.view.linksDropped.connect(self.add_links)
        self.view.clipDoubleClicked.connect(self._match_clip)
        self.view.contextMenuRequested.connect(self._timeline_menu)
        self.view.edited.connect(lambda what: self.statusBar().showMessage(what, 2000))
        self.pb.positionChanged.connect(self._on_pb_pos)
        self.tl.changed.connect(self._on_tl_changed)
        tv = self.tlviewer
        tv.play_btn.clicked.connect(lambda: (self.set_active("timeline"), self.pb.toggle()))
        tv.stop_btn.clicked.connect(self.pb.pause)
        tv.rev_btn.clicked.connect(lambda: (self.set_active("timeline"), self.pb.play_reverse()))
        tv.prev_btn.clicked.connect(lambda: (self.set_active("timeline"), self.prev_edit()))
        tv.next_btn.clicked.connect(lambda: (self.set_active("timeline"), self.next_edit()))
        tv.in_btn.clicked.connect(lambda: (self.set_active("timeline"), self.mark_in()))
        tv.out_btn.clicked.connect(lambda: (self.set_active("timeline"), self.mark_out()))
        tv.loop_btn.toggled.connect(lambda on: setattr(self.pb, "loop", on))
        self.toolbar.toolChanged.connect(self.set_tool)
        self.toolbar.snappingChanged.connect(self.set_snapping)
        self.toolbar.zoomRequested.connect(self.zoom)
        self.toolbar.volumeChanged.connect(self.set_volume)
        self.render.renderRequested.connect(self.do_render)
        self.render.changed.connect(self._update_estimate)
        self.render.clear_btn.clicked.connect(lambda: self.render.remove_jobs(set(self.jobs.clear_finished())))
        self.jobs.jobAdded.connect(self.render.add_job)
        self.jobs.progressChanged.connect(self._on_jobs_progress)
        self.jobs.jobFinished.connect(self._on_job_finished)
        self.act_autoappend.toggled.connect(lambda v: self.settings.setValue("autoappend", v))
        self.act_autoadd.toggled.connect(lambda v: self.settings.setValue("autoadd", v))
        self.act_autoupdate.toggled.connect(lambda v: self.settings.setValue("autoupdate", v))
        QGuiApplication.instance().applicationStateChanged.connect(self._on_app_state)

    def _make_shortcuts(self) -> None:
        actions = {
            "select_tool": lambda: self.set_tool("select"),
            "blade_tool": lambda: self.set_tool("blade"),
            "snapping": lambda: self.set_snapping(not self.view.snapping),
            "split": self.split_at_playhead,
            "delete": lambda: self.delete_selected(False),
            "ripple_delete": lambda: self.delete_selected(True),
            "undo": self.undo, "redo": self.redo,
            "play": self.toggle_play, "reverse": self.play_reverse, "stop": self.stop,
            "step_back": lambda: self.step(-1), "step_fwd": lambda: self.step(1),
            "prev_edit": self.prev_edit, "next_edit": self.next_edit,
            "start": self.go_start, "end": self.go_end,
            "first_frame": self.first_frame, "last_frame": self.last_frame,
            "nudge_back": lambda: self.nudge(-1), "nudge_fwd": lambda: self.nudge(1),
            "nudge_back5": lambda: self.nudge(-5), "nudge_fwd5": lambda: self.nudge(5),
            "mark_in": self.mark_in, "mark_clip": self.mark_clip,
            "enable": self.toggle_enable, "match_frame": self.match_frame,
            "fade_in_playhead": lambda: self.fade_to_playhead("in"),
            "fade_out_playhead": lambda: self.fade_to_playhead("out"),
            "select_at_playhead": self.select_at_playhead, "select_all": self.select_all,
            "deselect": self.deselect_all,
            "copy": lambda: self.copy_clips(cut=False), "cut": lambda: self.copy_clips(cut=True),
            "ripple_cut": lambda: self.copy_clips(cut=True, ripple=True),
            "paste": lambda: self.paste(False), "paste_insert": lambda: self.paste(True),
            "insert": lambda: self.edit_from_source("insert"),
            "overwrite": lambda: self.edit_from_source("overwrite"),
            "place_on_top": lambda: self.edit_from_source("place_on_top"),
            "append": lambda: self.edit_from_source("append"),
            "zoom_in": lambda: self.zoom("in"), "zoom_out": lambda: self.zoom("out"),
            "zoom_fit": lambda: self.zoom("fit"),
            "loop": self.tlviewer.loop_btn.toggle, "play_in_out": self.play_in_out,
            "import": self.import_dialog,
            "focus_pool": lambda: self.pool.list.setFocus(),
            "focus_source": lambda: self.set_active("source"),
            "focus_timeline": lambda: (self.set_active("timeline"), self.view.setFocus()),
            "focus_timeline_viewer": lambda: self.set_active("timeline"),
        }
        self._shortcuts = []
        for name, keys in keymap.KEYS.items():
            fn = actions[name]
            for k in keys:
                sc = QShortcut(QKeySequence(k), self)
                sc.setContext(Qt.WindowShortcut)
                sc.activated.connect(fn)
                self._shortcuts.append(sc)

    def _restore(self) -> None:
        s = self.settings
        self.act_autoappend.setChecked(s.value("autoappend", True, type=bool))
        self.act_autoadd.setChecked(s.value("autoadd", True, type=bool))
        self.act_autoupdate.setChecked(s.value("autoupdate", True, type=bool))
        self.set_cookies_browser(str(s.value("cookies_browser", "") or ""), quiet=True)
        self.toolbar.vol.setValue(int(s.value("volume", 80)))
        self.set_volume(self.toolbar.vol.value(), False)
        self.set_snapping(s.value("snapping", True, type=bool))
        self.set_tool("select")
        geo = s.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1680, 1000)
        if s.value("split_top") is not None:
            self.top_split.restoreState(s.value("split_top"))
        else:
            self.top_split.setSizes([300, 520, 520, 290])
        if s.value("split_main") is not None:
            self.main_split.restoreState(s.value("split_main"))
        else:
            self.main_split.setSizes([560, 400])
        self.set_active("timeline")
        self._on_tl_changed()

    # ================================================================ links
    def add_links(self, urls: list[str]) -> None:
        ids, dups = self.mm.add_urls(urls)
        self._append_queue += ids
        msg = f"Adding {len(ids)} link{'s' if len(ids) != 1 else ''}…" if ids else ""
        if dups:
            msg += f"  ({dups} already in the Media Pool)"
        if msg:
            self.statusBar().showMessage(msg.strip(), 5000)

    def set_cookies_browser(self, browser: str, quiet: bool = False) -> None:
        """yt-dlp reads this browser's logins (Instagram / X posts that need an account)."""
        media.COOKIES_BROWSER = browser or None
        self.settings.setValue("cookies_browser", browser)
        for act in self.cookie_group:
            act.setChecked(act.data() == browser)
        if not quiet:
            self.statusBar().showMessage(f"Sign-in cookies: {browser.capitalize() if browser else 'off'}", 5000)

    def _on_entries_added(self, parent: int, ids: list) -> None:
        """A post held several videos: queue them right after the first so they stack in order."""
        if parent in self._append_queue:
            i = self._append_queue.index(parent) + 1
            self._append_queue[i:i] = ids
        self.statusBar().showMessage(f"This post has {len(ids) + 1} videos — adding them all.", 5000)

    def _paste_links_from_clipboard(self) -> None:
        urls = media.find_urls(QGuiApplication.clipboard().text())
        if urls:
            self.add_links(urls)
        else:
            self.statusBar().showMessage("No links on the clipboard.", 4000)

    # ================================================================ local files
    @staticmethod
    def _media_filter() -> str:
        v = " ".join("*" + e for e in media.VIDEO_EXTS)
        a = " ".join("*" + e for e in media.AUDIO_EXTS)
        return f"Video and audio ({v} {a});;Video ({v});;Audio ({a});;All files (*.*)"

    def _pick_files(self, title: str) -> list[str]:
        start = str(self.settings.value("import_dir", "") or "")
        files, _ = QFileDialog.getOpenFileNames(self, title, start, self._media_filter())
        if files:
            self.settings.setValue("import_dir", str(Path(files[0]).parent))
        return files

    def import_dialog(self) -> None:
        files = self._pick_files("Import media")
        if files:
            self.import_files(files)

    def import_files(self, paths: list[str]) -> None:
        """Local video/audio files go to the Media Pool and (like links) onto the timeline."""
        ids, dups = self.mm.add_files(paths)
        self._append_queue += ids
        msg = f"Importing {len(ids)} file{'s' if len(ids) != 1 else ''}…" if ids else ""
        if dups:
            msg += f"  ({dups} already in the Media Pool)"
        if msg:
            self.statusBar().showMessage(msg.strip(), 5000)

    def convert_dialog(self) -> None:
        """Pick files and convert each whole file: video → MP4, audio → MP3 (no timeline needed)."""
        files = self._pick_files("Convert to MP4 / MP3")
        if not files:
            return
        ids, _dups = self.mm.add_files(files)
        wanted = {str(Path(f).resolve()).lower() for f in files}
        existing = [i.id for i in self.mm.ordered() if i.local and i.url.lower() in wanted and i.id not in ids]
        self._convert_pending += [(mid, None) for mid in ids + existing]
        self.statusBar().showMessage(f"Converting {len(files)} file{'s' if len(files) != 1 else ''} → "
                                     f"{self.render.folder}  (video → MP4, audio → MP3)", 8000)
        self._process_convert_queue()

    def convert_items(self, ids: list[int], kind: str | None) -> None:
        self._convert_pending += [(mid, kind) for mid in ids]
        self._process_convert_queue()

    def _process_convert_queue(self) -> None:
        still = []
        for mid, kind in self._convert_pending:
            item = self.mm.get(mid)
            if item is None or item.status == "error":
                if item is not None:
                    self.statusBar().showMessage(f"Can't convert {Path(item.url).name}: {item.error}", 10000)
                continue
            if item.status != "ready":
                still.append((mid, kind))
                continue
            self._queue_conversion(item, kind)
        self._convert_pending = still

    def _queue_conversion(self, item, kind: str | None) -> None:
        info = item.info
        has_v = media.has_video(info)
        kind = kind or ("mp4" if has_v else "mp3")
        if kind == "mp4" and not has_v:
            kind = "mp3"                                  # audio-only source: MP3 is the only sensible output
        if kind == "mp3" and not media.has_audio(info):
            self.statusBar().showMessage(f"'{item.title[:60]}' has no sound — nothing to put in an MP3.", 8000)
            return
        folder = Path(self.render.folder)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as ex:
            QMessageBox.warning(self, "CraneConvert", f"Can't save to that folder:\n{ex}")
            return
        taken = self.jobs.active_targets()
        stem = media.sanitize_filename(item.title)
        first = folder / f"{stem}.{kind}"
        if item.local and (first.exists() or str(first) in taken):
            stem = f"{stem} ({Path(item.url).suffix.lstrip('.').lower()})"   # e.g. song.wav + song.flac
        out = media.unique_path(folder, stem, kind, taken)
        # files (imported or downloaded X/TikTok/Instagram videos) keep their own resolution
        height = None if media.is_local(info) else int(self.settings.value("render/height", 1080))
        self.jobs.add(SourceSpec(page=item.url, info=info, kind=kind, start_s=0.0, end_s=item.duration,
                                 trimmed=False, out_path=out, title=item.title,
                                 artist=info.get("uploader") or "", mp3_kbps=int(self.settings.value("render/kbps", 320)),
                                 max_height=height, codec_mode="h264",
                                 cover=self._cover_for(item.id) if kind == "mp3" else None))

    def _on_item_ready(self, mid: int) -> None:
        item = self.mm.get(mid)
        if item is None:
            return
        if not self.tl.clips:
            fps = media.timeline_fps(item.fps)
            if fps != self.tl.fps:
                self.tl.fps = fps
                for it in self.mm.ordered():
                    if it.status == "ready":
                        self.tl.media_len[it.id] = it.frames(fps)
        self.tl.media_len[mid] = item.frames(self.tl.fps)
        self._process_append_queue()
        self._process_convert_queue()
        if self.source.media_id == mid:
            self.source.load(mid)
        self._on_tl_changed()

    def _on_item_failed(self, mid: int) -> None:
        item = self.mm.get(mid)
        if item is not None:
            name = Path(item.url).name if item.local else item.url
            self.statusBar().showMessage(f"Couldn't load {name}: {item.error}", 10000)
        self._process_append_queue()
        self._process_convert_queue()

    def _process_append_queue(self) -> None:
        appended = False
        while self._append_queue:
            item = self.mm.get(self._append_queue[0])
            if item is not None and item.status == "loading":
                break
            self._append_queue.pop(0)
            if item is None or item.status != "ready" or not self.act_autoappend.isChecked():
                continue
            vis_end = self.view._f(self.view.width())
            self.tl.checkpoint()
            self.tl.append(item.id, 0, item.frames(self.tl.fps))
            appended = True
        if appended:
            self.tl.commit()
            if self.tl.end() > vis_end or self.view.ppf * self.tl.end() < (self.view.width() - 200) * 0.3:
                self.view.zoom_fit()

    # ================================================================ panels
    def set_active(self, which: str) -> None:
        if which == "source" and self.source.media_id is None:
            which = "timeline"
        if which != self.active:
            if which == "source":
                self.pb.pause()
            else:
                self.source.stop()
        self.active = which
        self.source.set_active(which == "source")
        self.tlviewer.set_active(which == "timeline")

    def _on_pool_selection(self) -> None:
        ids = self.pool.selected_ids()
        if len(ids) == 1:
            self._open_in_source(ids[0])

    def _open_in_source(self, mid: int, frame: float | None = None) -> None:
        self.source.load(mid, frame)
        self.set_active("source")

    def _pool_menu(self, pos) -> None:
        it = self.pool.list.itemAt(pos)
        if it is None:
            m = QMenu(self)
            m.addAction("Add links from clipboard", self._paste_links_from_clipboard)
            m.exec(self.pool.list.mapToGlobal(pos))
            return
        mid = it.data(Qt.UserRole)
        item = self.mm.get(mid)
        sel = self.pool.selected_ids()
        targets = [i for i in (sel if mid in sel else [mid])
                   if self.mm.get(i) is not None and self.mm.get(i).status == "ready"]
        n = len(targets)
        m = QMenu(self)
        a = m.addAction("Append to timeline", lambda: self._append_media(mid))
        a.setEnabled(item is not None and item.status == "ready")
        m.addAction("Open in Source viewer", lambda: self._open_in_source(mid))
        m.addSeparator()
        vids = [i for i in targets if media.has_video(self.mm.get(i).info)]
        c4 = m.addAction(f"Convert to MP4{f' ({len(vids)})' if len(vids) > 1 else ''}",
                         lambda: self.convert_items(vids, "mp4"))
        c4.setEnabled(bool(vids))
        auds = [i for i in targets if media.has_audio(self.mm.get(i).info)]
        c3 = m.addAction(f"Convert to MP3{f' ({len(auds)})' if len(auds) > 1 else ''}"
                         + ("" if auds or not targets else "  (no sound)"), lambda: self.convert_items(auds, "mp3"))
        c3.setEnabled(bool(auds))
        m.addSeparator()
        if item is not None and item.local:
            m.addAction("Show file in Explorer", lambda: subprocess.Popen(["explorer", "/select,", item.url]))
        else:
            m.addAction("Copy link", lambda: QGuiApplication.clipboard().setText(item.url))
        m.addSeparator()
        m.addAction("Remove from Media Pool", lambda: self._remove_media(mid))
        m.exec(self.pool.list.mapToGlobal(pos))

    def _append_media(self, mid: int) -> None:
        item = self.mm.get(mid)
        if item is None or item.status != "ready":
            return
        a = item.mark_in or 0
        b = item.mark_out if item.mark_out is not None else item.frames(self.tl.fps)
        self.tl.checkpoint()
        c = self.tl.append(mid, a, max(1, b - a))
        self.tl.commit()
        self.pb.seek(c.end)

    def _remove_media(self, mid: int) -> None:
        used = any(c.media_id == mid for c in self.tl.clips)
        if used and QMessageBox.question(self, "CraneConvert", "This clip is used on the timeline.\n"
                                         "Remove it from the timeline too?") != QMessageBox.Yes:
            return
        if used:
            self.tl.checkpoint()
            self.tl.remove_media(mid)
            self.tl.commit()
        if self.source.media_id == mid:
            self.source.load(None)
        if mid in self._append_queue:
            self._append_queue.remove(mid)
        self.pb.drop_media(mid)
        self.mm.remove(mid)

    # ================================================================ transport
    def toggle_play(self) -> None:
        (self.source.toggle if self.active == "source" else self.pb.toggle)()

    def play_reverse(self) -> None:
        (self.source.play_reverse if self.active == "source" else self.pb.play_reverse)()

    def stop(self) -> None:
        (self.source.stop if self.active == "source" else self.pb.pause)()

    def step(self, n: int) -> None:
        if self.active == "source":
            self.source.step(n)
        else:
            self.pb.pause()
            self.pb.seek(round(self.pb.pos) + n)

    def prev_edit(self) -> None:
        if self.active == "source":
            self.source.go_start()
            return
        f = round(self.pb.pos)
        self.pb.seek(max((p for p in self.tl.edit_points() if p < f), default=0))

    def next_edit(self) -> None:
        if self.active == "source":
            self.source.go_end()
            return
        f = round(self.pb.pos)
        self.pb.seek(min((p for p in self.tl.edit_points() if p > f), default=self.tl.end()))

    def go_start(self) -> None:
        if self.active == "source":
            self.source.seek(0)
        else:
            self.pb.seek(0)

    def go_end(self) -> None:
        if self.active == "source":
            self.source.seek(self.source.length())
        else:
            self.pb.seek(self.tl.end())

    def first_frame(self) -> None:
        if self.active == "source":
            self.source.go_start()
            return
        c = self.tl.topmost_at(self.pb.pos)
        if c is not None:
            self.pb.seek(c.start)

    def last_frame(self) -> None:
        if self.active == "source":
            self.source.go_end()
            return
        c = self.tl.topmost_at(self.pb.pos)
        if c is not None:
            self.pb.seek(c.end - 1)

    def mark_in(self) -> None:
        if self.active == "source":
            self.source.mark_in()
            return
        f = int(round(self.pb.pos))
        self.tl.mark_in = f
        if self.tl.mark_out is not None and self.tl.mark_out <= f:
            self.tl.mark_out = None
        self.tl.changed.emit()

    def mark_out(self) -> None:
        if self.active == "source":
            self.source.mark_out()
            return
        f = int(round(self.pb.pos))
        self.tl.mark_out = f
        if self.tl.mark_in is not None and self.tl.mark_in >= f:
            self.tl.mark_in = None
        self.tl.changed.emit()

    def mark_clip(self) -> None:
        if self.active == "source":
            self.source.mark_clip()
            return
        c = self.tl.topmost_at(self.pb.pos)
        if c is not None:
            self.tl.mark_in, self.tl.mark_out = c.start, c.end
            self.tl.changed.emit()

    def play_in_out(self) -> None:
        if self.active == "source":
            self.source.go_start()
            self.source.toggle()
            return
        self.pb.seek(self.tl.mark_in or 0)
        self._stop_at = self.tl.mark_out
        self.pb.play()

    def _seek_timeline(self, f: float, final: bool) -> None:
        self.set_active("timeline")
        self.view.set_playhead(f)
        self._seek_pending = f
        if final:
            self._seek_timer.stop()
            self._apply_seek()
        elif not self._seek_timer.isActive():
            self._seek_timer.start()

    def _apply_seek(self) -> None:
        if self._seek_pending is not None:
            f, self._seek_pending = self._seek_pending, None
            self.pb.seek(f)

    def _on_pb_pos(self, pos: float) -> None:
        if self._stop_at is not None and self.pb.playing and pos >= self._stop_at:
            self._stop_at = None
            self.pb.pause()
        if self._seek_pending is None:
            self.view.set_playhead(pos, follow=self.pb.playing)
        self.tlviewer.refresh()

    # ================================================================ editing
    def _sel(self) -> set[int]:
        return set(self.view.selected)

    def _edit(self, what: str, fn) -> None:
        self.tl.checkpoint()
        fn()
        self.tl.commit()
        self.statusBar().showMessage(what, 2000)

    def set_tool(self, tool: str) -> None:
        self.view.set_tool(tool)
        self.toolbar.show_tool(tool)

    def set_snapping(self, on: bool) -> None:
        self.view.snapping = on
        self.toolbar.show_snapping(on)
        self.settings.setValue("snapping", on)
        self.statusBar().showMessage(f"Snapping {'on' if on else 'off'}", 1500)

    def zoom(self, how: str) -> None:
        if how == "fit":
            self.view.zoom_fit()
        else:
            self.view.zoom_by(1.4 if how == "in" else 1 / 1.4)

    def set_volume(self, v: int, muted: bool) -> None:
        lin = (v / 100) ** 2
        self.pb.set_volume(lin, muted)
        self.source.player.set_volume(lin, muted)
        self.settings.setValue("volume", v)

    def split_at_playhead(self) -> None:
        f = int(round(self.pb.pos))
        under = {c.id for c in self.tl.clips if c.start < f < c.end}
        if not under:
            return
        ids = (self._sel() & under) or None
        self._edit("Split", lambda: self.tl.split_at(f, ids))

    def delete_selected(self, ripple: bool) -> None:
        ids = self._sel()
        if ids:
            self._edit("Ripple delete" if ripple else "Delete", lambda: self.tl.delete(ids, ripple))
            self.view.selected.clear()

    def nudge(self, n: int) -> None:
        ids = self._sel()
        if ids:
            self._edit("Nudge", lambda: self.tl.move(ids, n, 0))

    def toggle_enable(self) -> None:
        ids = self._sel()
        if not ids:
            c = self.tl.topmost_at(self.pb.pos, enabled_only=False)
            ids = {c.id} if c else set()
        if ids:
            self._edit("Enable / disable", lambda: self.tl.set_enabled(ids))

    def _target_clips(self) -> list:
        sel = [c for c in self.tl.clips if c.id in self.view.selected]
        if sel:
            return sel
        c = self.tl.topmost_at(self.pb.pos, enabled_only=False)
        return [c] if c else []

    def fade_to_playhead(self, which: str) -> None:
        """Resolve's Fade In/Out to Playhead: video and audio fades end/start at the playhead."""
        f = int(round(self.pb.pos))
        clips = [c for c in self._target_clips() if c.start < f < c.end]
        if not clips:
            return

        def do():
            for c in clips:
                n = f - c.start if which == "in" else c.end - f
                for lane in ("v", "a"):
                    c.set_fade(lane, which, n)

        self._edit(f"Fade {which} to playhead", do)

    def clear_fades(self) -> None:
        clips = [c for c in self._target_clips() if c.has_fades]
        if clips:
            def do():
                for c in clips:
                    c.vfi = c.vfo = c.afi = c.afo = 0
            self._edit("Clear fades", do)

    def select_at_playhead(self) -> None:
        c = self.tl.topmost_at(self.pb.pos, enabled_only=False)
        self.view.selected = {c.id} if c else set()
        self.view.update()

    def select_all(self) -> None:
        self.view.selected = {c.id for c in self.tl.clips}
        self.view.update()

    def deselect_all(self) -> None:
        self.view.selected = set()
        self.view.update()

    def copy_clips(self, cut: bool, ripple: bool = False) -> None:
        sel = [c for c in self.tl.clips if c.id in self.view.selected]
        if not sel:
            return
        s0, t0 = min(c.start for c in sel), min(c.track for c in sel)
        self._clipboard = [(c.media_id, c.src_in, c.length, c.track - t0, c.start - s0) for c in sel]
        self._clipboard_text = QGuiApplication.clipboard().text()
        if cut:
            ids = {c.id for c in sel}
            self._edit("Ripple cut" if ripple else "Cut", lambda: self.tl.delete(ids, ripple))
            self.view.selected.clear()

    def paste(self, insert: bool) -> None:
        md = QGuiApplication.clipboard().mimeData()
        files = [u.toLocalFile() for u in md.urls() if u.isLocalFile()] if md is not None and md.hasUrls() else []
        if files:                                         # files copied in Explorer
            self.import_files(files)
            return
        text = QGuiApplication.clipboard().text()
        files = media.find_files(text)
        if files and text != self._clipboard_text:
            self.import_files(files)
            return
        urls = media.find_urls(text)
        if urls and text != self._clipboard_text:
            self.add_links(urls)
            return
        if not self._clipboard:
            return
        f = int(round(self.pb.pos))
        total = max(st + ln for _m, _s, ln, _t, st in self._clipboard)

        def do():
            if insert:
                self.tl.split_at(f)
                for c in self.tl.clips:
                    if c.start >= f:
                        c.start += total
            for mid, src, ln, tr, st in self._clipboard:
                if self.mm.get(mid) is not None:
                    self.tl.place(mid, tr, f + st, src, ln)

        self._edit("Paste insert" if insert else "Paste", do)
        self.pb.seek(f + total)

    def edit_from_source(self, how: str) -> None:
        mid = self.source.media_id
        item = self.mm.get(mid)
        if item is None or item.status != "ready":
            self.statusBar().showMessage("Load a clip in the Source viewer first.", 3000)
            return
        a, b = self.source.range()
        n = max(1, b - a)
        f = int(round(self.pb.pos))
        made = {}

        def do():
            if how == "append":
                made["c"] = self.tl.append(mid, a, n)
            elif how == "insert":
                made["c"] = self.tl.insert(mid, a, n, f)
            elif how == "overwrite":
                made["c"] = self.tl.place(mid, 0, f, a, n)
            else:
                made["c"] = self.tl.place_on_top(mid, a, n, f)

        self._edit({"append": "Append", "insert": "Insert", "overwrite": "Overwrite",
                    "place_on_top": "Place on top"}[how], do)
        self.set_active("timeline")
        self.pb.seek(made["c"].end)

    def _on_media_dropped(self, ids: list, track: int, frame: int) -> None:
        def do():
            f = frame
            for mid in ids:
                item = self.mm.get(mid)
                if item is None or item.status != "ready":
                    continue
                a = item.mark_in or 0
                b = item.mark_out if item.mark_out is not None else item.frames(self.tl.fps)
                c = self.tl.place(mid, track, f, a, max(1, b - a))
                f = c.end

        self._edit("Add to timeline", do)

    def _on_source_dropped(self, mid: int, a: int, b: int, track: int, frame: int) -> None:
        if self.mm.get(mid) is not None:
            self._edit("Add to timeline", lambda: self.tl.place(mid, track, frame, a, max(1, b - a)))

    def match_frame(self) -> None:
        c = self.tl.topmost_at(self.pb.pos)
        if c is not None:
            self._match_clip(c.id)

    def _match_clip(self, cid: int) -> None:
        c = self.tl.get(cid)
        if c is None:
            return
        f = min(max(self.pb.pos, c.start), c.end - 1)
        self.pool.list.blockSignals(True)
        self.pool.select(c.media_id)
        self.pool.list.blockSignals(False)
        self._open_in_source(c.media_id, c.src_in + (f - c.start))

    def undo(self) -> None:
        if self.tl.undo():
            self.statusBar().showMessage("Undo", 1500)

    def redo(self) -> None:
        if self.tl.redo():
            self.statusBar().showMessage("Redo", 1500)

    def _timeline_menu(self, pos, cid: int) -> None:
        m = QMenu(self)
        if cid:
            m.addAction("Split at playhead\tCtrl+B", self.split_at_playhead)
            m.addAction("Delete\tBackspace", lambda: self.delete_selected(False))
            m.addAction("Ripple delete\tDel", lambda: self.delete_selected(True))
            m.addAction("Enable / disable\tD", self.toggle_enable)
            m.addSeparator()
            m.addAction("Fade in to playhead\tShift+Alt+D", lambda: self.fade_to_playhead("in"))
            m.addAction("Fade out to playhead\tShift+Alt+G", lambda: self.fade_to_playhead("out"))
            c = self.tl.get(cid)
            cf = m.addAction("Clear fades", self.clear_fades)
            cf.setEnabled(c is not None and c.has_fades)
            m.addSeparator()
            m.addAction("Copy\tCtrl+C", lambda: self.copy_clips(False))
            m.addAction("Cut\tCtrl+X", lambda: self.copy_clips(True))
            m.addAction("Open in Source viewer\tF", lambda: self._match_clip(cid))
        else:
            p = m.addAction("Paste\tCtrl+V", lambda: self.paste(False))
            p.setEnabled(bool(self._clipboard))
            m.addAction("Select all\tCtrl+A", self.select_all)
        m.exec(pos)

    def _on_tl_changed(self) -> None:
        self._dirty = True
        if not self.pb.playing:
            self.pb.refresh()
        self.tlviewer.refresh()
        end = self.tl.end()
        self.tl_info.setText(f"Timeline 1   ·   {self.tl.fps} fps   ·   {media.tc(end, self.tl.fps)}")
        used = []
        for c in sorted(self.tl.clips, key=lambda c: c.start):
            if c.media_id not in used:
                used.append(c.media_id)
        heights: dict[int, float] = {}
        for mid in used:
            item = self.mm.get(mid)
            if item and item.info:
                for h, fps in media.video_heights(item.info):
                    heights[h] = max(heights.get(h, 0), fps)
        self.render.set_heights(sorted(heights.items(), reverse=True))
        first = self.mm.get(used[0]) if used else None
        self.render.suggest_name(first.title if first else "")
        self._update_estimate()

    # ================================================================ render
    def _render_range(self, inout: bool) -> tuple[int, int]:
        end = self.tl.end()
        if inout:
            a = self.tl.mark_in or 0
            b = self.tl.mark_out if self.tl.mark_out is not None else end
            return max(0, a), min(end, b)
        return 0, end

    def _update_estimate(self) -> None:
        v = self.render.values()
        a, b = self._render_range(v["inout"])
        if b <= a:
            self.render.set_estimate("Timeline is empty" if not self.tl.clips else "Nothing in range")
            self.render.render_btn.setEnabled(False)
            return
        self.render.render_btn.setEnabled(True)
        fps = self.tl.fps
        if v["mode"] == "single":
            parts = len([s for s in self.tl.segments(a, b) if s[2] is not None])
            self.render.set_estimate(f"{media.tc(b - a, fps)}  ·  {parts} part{'s' if parts != 1 else ''} → 1 file")
        else:
            n = len([c for c in self.tl.clips if c.enabled and c.end > a and c.start < b])
            self.render.set_estimate(f"{n} clip{'s' if n != 1 else ''} → {n} file{'s' if n != 1 else ''}")

    def _cover_for(self, mid: int) -> Path | None:
        item = self.mm.get(mid)
        if item is None or item.thumb is None or (item.local and not item.real_thumb):
            return None                                   # no cover for local audio without artwork
        p = config.WORK_DIR / f"cover-{os.getpid()}-{int(time.time() * 1000)}-{mid}.jpg"
        return p if item.thumb.save(str(p), "JPG", 92) else None

    def do_render(self) -> None:
        v = self.render.values()
        a, b = self._render_range(v["inout"])
        if b <= a:
            return
        fps = self.tl.fps
        folder = Path(v["folder"])
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as ex:
            QMessageBox.warning(self, "CraneConvert", f"Can't render to that folder:\n{ex}")
            return
        kind = v["kind"]
        kbps = int(v["quality"] or 320) if kind == "mp3" else int(self.settings.value("render/kbps", 320))
        base = media.sanitize_filename(v["name"] or "Timeline 1")
        taken = set(self.jobs.active_targets())
        made = skipped = 0
        if v["mode"] == "single":
            segs = self.tl.segments(a, b)
            segments, pages, first_mid = [], {}, None
            for s0, s1, c in segs:
                if c is None:
                    segments.append(Segment(dur=(s1 - s0) / fps))
                    continue
                item = self.mm.get(c.media_id)
                pages[item.url] = item.info
                first_mid = first_mid or c.media_id
                segments.append(Segment(dur=(s1 - s0) / fps, page=item.url, src=(c.src_in + s0 - c.start) / fps,
                                        fades=span_fades(c, s0, s1, fps)))
            if not pages:
                self.statusBar().showMessage("Nothing to render in that range.", 4000)
                return
            if kind == "mp4" and not any(media.has_video(i) for i in pages.values()):
                kind = "mp3"                              # nothing but audio on the timeline
            out = media.unique_path(folder, base, kind, taken)
            cover = self._cover_for(first_mid) if kind == "mp3" else None
            if len(segments) == 1:                       # one plain range: fastest path, may stream-copy
                item = self.mm.get(first_mid)
                s = segments[0]
                whole = s.src <= 0.001 and abs(s.dur - item.duration) < 1.5 / fps
                spec = SourceSpec(page=item.url, info=item.info, kind=kind, start_s=s.src, end_s=s.src + s.dur,
                                  trimmed=not whole, out_path=out, title=v["name"] or item.title,
                                  artist=item.info.get("uploader") or "", mp3_kbps=kbps,
                                  max_height=v["quality"] if kind == "mp4" else None, codec_mode="h264", cover=cover,
                                  fades=s.fades)
            else:
                spec = TimelineSpec(segments=segments, pages=pages, kind=kind, fps=fps, out_path=out,
                                    title=v["name"] or "Timeline 1", mp3_kbps=kbps,
                                    max_height=int(v["quality"] or 1080) if kind == "mp4" else 1080, cover=cover)
            self.jobs.add(spec)
            made = 1
        else:
            clips = sorted((c for c in self.tl.clips if c.enabled and c.end > a and c.start < b),
                           key=lambda c: (c.start, c.track))
            for i, c in enumerate(clips, 1):
                item = self.mm.get(c.media_id)
                if item is None or item.info is None:
                    continue
                s0, s1 = max(c.start, a), min(c.end, b)
                src0 = c.src_in + (s0 - c.start)
                src1 = src0 + (s1 - s0)
                whole = src0 == 0 and src1 >= item.frames(fps) - 1
                ck = "mp3" if kind == "mp4" and not media.has_video(item.info) else kind   # audio files → MP3
                if ck == "mp3" and not media.has_audio(item.info):
                    skipped += 1                                                       # silent video
                    continue
                out = media.unique_path(folder, f"{base} {i:02d}" if len(clips) > 1 else base, ck, taken)
                taken.add(str(out))
                spec = SourceSpec(page=item.url, info=item.info, kind=ck, start_s=src0 / fps,
                                  end_s=(item.duration if whole else src1 / fps), trimmed=not whole, out_path=out,
                                  title=item.title, artist=item.info.get("uploader") or "",
                                  mp3_kbps=kbps,
                                  max_height=v["quality"] if ck == "mp4" else None,
                                  codec_mode=v["codec"] or "h264",
                                  cover=self._cover_for(c.media_id) if ck == "mp3" else None,
                                  fades=span_fades(c, s0, s1, fps))
                self.jobs.add(spec)
                made += 1
        self._dirty = False
        note = f"  ({skipped} silent clip{'s' if skipped != 1 else ''} skipped — no sound for an MP3)" if skipped else ""
        self.statusBar().showMessage(f"Rendering {made} file{'s' if made != 1 else ''} → {folder}{note}", 8000)

    def _on_jobs_progress(self, n: int, pct: float) -> None:
        if self._taskbar is None:
            self._taskbar = TaskbarProgress(int(self.winId()))
        if n == 0:
            self._taskbar.set(TaskbarProgress.NOPROGRESS)
        elif pct < 0:
            self._taskbar.set(TaskbarProgress.INDETERMINATE)
        else:
            self._taskbar.set(TaskbarProgress.NORMAL, pct)

    def _on_job_finished(self, job) -> None:
        if job.state == "done":
            self.statusBar().showMessage(f"Rendered {job.spec.out_path.name}  ({job.status})", 8000)
        elif job.state == "failed":
            log.warning("render failed: %s — %s", job.spec.out_path.name, job.error)
            self.statusBar().showMessage(f"Render failed: {job.spec.out_path.name} — {job.error}", 12000)
        if job.state in ("done", "failed") and not self.isActiveWindow():
            QApplication.alert(self, 0)

    # ================================================================ misc
    def _on_caps(self, caps, _err) -> None:
        self.caps = caps or {}
        enc = self.caps.get("encoder", "libx264")
        self.enc_lbl.setText(f"{'GPU encode: NVENC' if enc == 'h264_nvenc' else 'CPU encode'}   ·   "
                             f"CraneConvert {__version__}")

    def _on_app_state(self, state) -> None:
        if state == Qt.ApplicationActive:
            QTimer.singleShot(80, self._check_clipboard)

    def _check_clipboard(self) -> None:
        if not self.act_autoadd.isChecked():
            return
        text = QGuiApplication.clipboard().text().strip()
        if not text or len(text) > 20000 or text == self._last_clip or text == self._clipboard_text:
            return
        self._last_clip = text
        urls = [u for u in media.find_urls(text) if media.site_of(u)]   # YouTube, X, TikTok, Instagram
        if urls:
            self.add_links(urls)

    def bring_to_front(self, msg: str = "") -> None:
        """Called for a second launch: msg holds links and/or file paths (one per line)."""
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        if msg:
            self.open_args(msg.splitlines())

    def open_args(self, args: list[str]) -> None:
        files = [a for a in args if a and Path(a).is_file()]
        urls = [u for a in args if a not in files for u in media.find_urls(a)]
        if files:
            self.import_files(files)
        if urls:
            self.add_links(urls)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasText():
            e.acceptProposedAction()

    def dropEvent(self, e):
        md = e.mimeData()
        files = [u.toLocalFile() for u in md.urls() if u.isLocalFile()] if md.hasUrls() else []
        if files:
            self.import_files(files)
            return
        text = md.text() if md.hasText() else "\n".join(u.toString() for u in md.urls())
        urls = media.find_urls(text)
        if urls:
            self.add_links(urls)

    def _maybe_auto_update(self) -> None:
        last = float(self.settings.value("last_update_check", 0) or 0)
        if self.act_autoupdate.isChecked() and time.time() - last > 86400:
            self.update_ytdlp(silent=True)

    def update_ytdlp(self, silent: bool = False) -> None:
        if self._upd_proc is not None:
            return
        self.settings.setValue("last_update_check", time.time())
        if config.FROZEN:                       # packaged build: unpack newer wheels from PyPI
            self._upd_proc = True
            if not silent:
                self.statusBar().showMessage("Checking for a newer yt-dlp…")
            cur = media.ytdlp_version()
            run_in_thread(lambda: updater.check_and_update(cur),
                          lambda new, err: self._on_frozen_update(new, err, silent))
            return
        uv, py = config.find_uv(), config.venv_python()
        if uv:
            prog, args = uv, ["pip", "install", "--python", py, "-U", "yt-dlp[default]"]
        else:
            prog, args = py, ["-m", "pip", "install", "-U", "yt-dlp[default]"]
        p = QProcess(self)
        p.setProgram(prog)
        p.setArguments(args)
        p.setProcessChannelMode(QProcess.MergedChannels)
        p.finished.connect(lambda code, _st: self._on_update_done(p, code, silent))
        self._upd_proc = p
        self.settings.setValue("last_update_check", time.time())
        p.start()
        if not silent:
            self.statusBar().showMessage("Updating yt-dlp…")

    def _on_frozen_update(self, new, err, silent: bool) -> None:
        self._upd_proc = None
        if err is not None:
            log.warning("yt-dlp update failed: %s", err)
            if not silent:
                self.statusBar().showMessage(f"yt-dlp update failed: {err}", 12000)
        elif new:
            self.statusBar().showMessage(f"yt-dlp {new} downloaded — restart CraneConvert to use it.", 15000)
        elif not silent:
            self.statusBar().showMessage(f"yt-dlp is up to date ({media.ytdlp_version()}).", 8000)

    def _on_update_done(self, p: QProcess, code: int, silent: bool) -> None:
        out = bytes(p.readAll()).decode("utf-8", "replace")
        self._upd_proc = None
        m = re.search(r"\+ yt-dlp==(\S+)", out) or re.search(r"Successfully installed .*?yt-dlp-(\S+)", out)
        if m:
            msg = f"yt-dlp updated to {m.group(1)} — restart CraneConvert to use it for loading links."
        elif code == 0:
            msg = f"yt-dlp is up to date ({media.ytdlp_version()})."
        else:
            msg = "yt-dlp update failed — see the log (⋯ → Open log file)."
            log.warning("yt-dlp update output:\n%s", out[-3000:])
        if m or not silent:
            self.statusBar().showMessage(msg, 15000)

    def _show_shortcuts(self) -> None:
        html = ("<p>Laid out like DaVinci Resolve's edit keys (Selection on <b>O</b>, Snapping on <b>P</b>).</p>"
                "<table cellspacing=5>"
                + "".join(f"<tr><td><b>{k}</b></td><td>{d}</td></tr>" for k, d in keymap.HELP) + "</table>")
        QMessageBox.information(self, "Keyboard shortcuts", html)

    def _show_about(self) -> None:
        caps = self.caps or {}
        QMessageBox.information(
            self, "About CraneConvert",
            f"<b>CraneConvert {__version__}</b><br>Clip links on a Resolve-style timeline and render MP3 / MP4."
            f"<br><br>yt-dlp {media.ytdlp_version()}<br>{caps.get('version', '')}<br>"
            f"Encoder: {caps.get('encoder', '?')}<br>ffmpeg: {self.ffmpeg}<br><br>Log: {config.LOG_PATH}")

    def closeEvent(self, e):
        active = self.jobs.active()
        if active:
            if QMessageBox.question(self, "CraneConvert", f"{len(active)} render(s) still running.\n"
                                    "Quit and cancel them?") != QMessageBox.Yes:
                e.ignore()
                return
            self.jobs.cancel_all()
        elif self._dirty and self.tl.clips:
            if QMessageBox.question(self, "CraneConvert", "Quit CraneConvert?\n"
                                    "The timeline isn't saved and will be cleared.") != QMessageBox.Yes:
                e.ignore()
                return
        self.pb.pause()
        self.source.stop()
        self.mm.shutdown()
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("split_top", self.top_split.saveState())
        self.settings.setValue("split_main", self.main_split.saveState())
        e.accept()
