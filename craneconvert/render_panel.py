"""Render settings + render queue (a compact Resolve Deliver page)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import QSettings, QSize, QStandardPaths, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QProgressBar, QPushButton, QRadioButton, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)

from . import media, theme
from .jobs import Job


class ElideLabel(QLabel):
    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = text
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._refresh()

    def setFullText(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._refresh()

    def _refresh(self) -> None:
        super().setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(10, self.width())))


class JobRow(QFrame):
    def __init__(self, job: Job, parent=None):
        super().__init__(parent)
        self.setObjectName("jobrow")
        self.job = job
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 6, 4, 6)
        v.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(4)
        self.name = ElideLabel(job.spec.out_path.name)
        self.name.setStyleSheet("color: #e8e8e8; font-weight: 600;")
        self.cancel_btn = self._btn("close", "Cancel", job.cancel)
        self.open_btn = self._btn("open", "Open file", self.open_file)
        self.folder_btn = self._btn("folder", "Show in folder", self.show_in_folder)
        top.addWidget(self.name, 1)
        for b in (self.cancel_btn, self.open_btn, self.folder_btn):
            top.addWidget(b)
        v.addLayout(top)
        self.sub = ElideLabel("")
        self.sub.setObjectName("dim")
        v.addWidget(self.sub)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        v.addWidget(self.bar)
        job.changed.connect(self.refresh)
        self.refresh()

    def _btn(self, ic: str, tip: str, fn) -> QToolButton:
        b = QToolButton()
        b.setObjectName("flat")
        b.setIcon(theme.icon(ic, theme.C["TEXT"], 13))
        b.setToolTip(tip)
        b.setFocusPolicy(Qt.NoFocus)
        b.clicked.connect(fn)
        return b

    def refresh(self) -> None:
        j = self.job
        self.name.setFullText(j.spec.out_path.name)
        self.sub.setFullText(f"{j.spec.label} · {j.status}")
        self.sub.setStyleSheet("color: #ffffff; font-style: italic;" if j.state == "failed" else "")
        if j.state == "running" and j.percent < 0:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(max(0.0, j.percent) * 10))
        self.bar.setVisible(j.active)
        self.cancel_btn.setVisible(j.active)
        self.open_btn.setVisible(j.state == "done")
        self.folder_btn.setVisible(j.state == "done")
        if j.state == "failed":
            self.setToolTip(j.error)

    def open_file(self) -> None:
        if self.job.state == "done" and self.job.spec.out_path.exists():
            os.startfile(str(self.job.spec.out_path))

    def show_in_folder(self) -> None:
        p = self.job.spec.out_path
        if p.exists():
            subprocess.Popen(["explorer", "/select,", str(p)])

    def mouseDoubleClickEvent(self, _e):
        self.open_file()


def _section(text: str) -> QLabel:
    lbl = QLabel(text.upper())
    lbl.setObjectName("section")
    return lbl


class RenderPanel(QFrame):
    renderRequested = Signal()
    changed = Signal()

    def __init__(self, settings: QSettings, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.s = settings
        self._name_dirty = False
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        head = QFrame()
        head.setObjectName("panelHead")
        head.setFixedHeight(26)
        hh = QHBoxLayout(head)
        hh.setContentsMargins(8, 0, 8, 0)
        t = QLabel("Render Settings")
        t.setObjectName("panelTitle")
        hh.addWidget(t)
        v.addWidget(head)
        body = QWidget()
        b = QVBoxLayout(body)
        b.setContentsMargins(10, 4, 10, 8)
        b.setSpacing(4)

        b.addWidget(_section("Render"))
        rr = QHBoxLayout()
        self.single = QRadioButton("Single clip")
        self.individual = QRadioButton("Individual clips")
        self.single.setToolTip("The whole timeline (or In–Out range) as one file")
        self.individual.setToolTip("Every clip on the timeline as its own file")
        self.mode_group = QButtonGroup(self)
        for w in (self.single, self.individual):
            self.mode_group.addButton(w)
            rr.addWidget(w)
        rr.addStretch(1)
        b.addLayout(rr)

        b.addWidget(_section("Format"))
        fr = QHBoxLayout()
        fr.setSpacing(4)
        self.mp4_btn = QPushButton(theme.icon("video"), " MP4")
        self.mp3_btn = QPushButton(theme.icon("music"), " MP3")
        self.fmt_group = QButtonGroup(self)
        for w in (self.mp4_btn, self.mp3_btn):
            w.setCheckable(True)
            w.setFocusPolicy(Qt.NoFocus)
            self.fmt_group.addButton(w)
            fr.addWidget(w)
        b.addLayout(fr)

        b.addWidget(_section("Quality"))
        self.quality = QComboBox()
        self.quality.setFocusPolicy(Qt.NoFocus)
        b.addWidget(self.quality)
        self.codec_box = QWidget()
        cb = QVBoxLayout(self.codec_box)
        cb.setContentsMargins(0, 0, 0, 0)
        cb.setSpacing(4)
        cb.addWidget(_section("Video codec"))
        self.codec = QComboBox()
        self.codec.setFocusPolicy(Qt.NoFocus)
        self.codec.addItem("H.264 — plays everywhere", "h264")
        self.codec.addItem("Original — no re-encode", "original")
        cb.addWidget(self.codec)
        b.addWidget(self.codec_box)
        self.hint = QLabel("")
        self.hint.setObjectName("dim")
        self.hint.setWordWrap(True)
        b.addWidget(self.hint)

        b.addWidget(_section("Range"))
        rg = QHBoxLayout()
        self.whole = QRadioButton("Entire timeline")
        self.inout = QRadioButton("In/Out range")
        self.range_group = QButtonGroup(self)
        for w in (self.whole, self.inout):
            self.range_group.addButton(w)
            rg.addWidget(w)
        rg.addStretch(1)
        b.addLayout(rg)

        b.addWidget(_section("File name"))
        self.name = QLineEdit()
        self.name.setPlaceholderText("Uses the first clip's title")
        b.addWidget(self.name)
        b.addWidget(_section("Location"))
        lr = QHBoxLayout()
        lr.setSpacing(4)
        self.folder_btn = QPushButton()
        self.folder_btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.folder_btn.setStyleSheet("text-align: left;")
        self.folder_btn.setFocusPolicy(Qt.NoFocus)
        self.open_folder = QToolButton()
        self.open_folder.setIcon(theme.icon("folder"))
        self.open_folder.setToolTip("Open the folder")
        self.open_folder.setFocusPolicy(Qt.NoFocus)
        lr.addWidget(self.folder_btn, 1)
        lr.addWidget(self.open_folder)
        b.addLayout(lr)
        b.addSpacing(6)
        self.est = QLabel("")
        self.est.setObjectName("dim")
        b.addWidget(self.est)
        self.render_btn = QPushButton("Render")
        self.render_btn.setObjectName("primary")
        self.render_btn.setFocusPolicy(Qt.NoFocus)
        b.addWidget(self.render_btn)

        qh = QHBoxLayout()
        qh.addWidget(_section("Render queue"))
        qh.addStretch(1)
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setFocusPolicy(Qt.NoFocus)
        self.clear_btn.setStyleSheet("padding: 1px 8px;")
        qh.addWidget(self.clear_btn)
        b.addLayout(qh)
        self.queue = QListWidget()
        self.queue.setSelectionMode(QListWidget.NoSelection)
        self.queue.setFocusPolicy(Qt.NoFocus)
        self.queue.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.queue.setSpacing(2)
        b.addWidget(self.queue, 1)
        v.addWidget(body, 1)

        # restore
        default_dir = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation) or str(Path.home())
        self.folder = str(Path(str(self.s.value("render/folder", default_dir))))
        self._update_folder()
        (self.individual if self.s.value("render/mode", "single") == "individual" else self.single).setChecked(True)
        (self.mp3_btn if self.s.value("render/kind", "mp4") == "mp3" else self.mp4_btn).setChecked(True)
        self.codec.setCurrentIndex(max(0, self.codec.findData(self.s.value("render/codec", "h264"))))
        self.whole.setChecked(True)
        self._heights: list[tuple[int, float]] = []
        self._populate_quality()

        self.mode_group.buttonToggled.connect(self._on_change)
        self.fmt_group.buttonToggled.connect(self._on_change)
        self.range_group.buttonToggled.connect(self._on_change)
        self.quality.currentIndexChanged.connect(self._on_quality)
        self.codec.currentIndexChanged.connect(self._on_change)
        self.name.textEdited.connect(lambda _t: setattr(self, "_name_dirty", True))
        self.folder_btn.clicked.connect(self._choose_folder)
        self.open_folder.clicked.connect(lambda: Path(self.folder).exists() and os.startfile(self.folder))
        self.render_btn.clicked.connect(self.renderRequested)
        self._on_change()

    # ------------------------------------------------------------ values
    @property
    def kind(self) -> str:
        return "mp3" if self.mp3_btn.isChecked() else "mp4"

    @property
    def mode(self) -> str:
        return "individual" if self.individual.isChecked() else "single"

    def values(self) -> dict:
        return {"mode": self.mode, "kind": self.kind, "quality": self.quality.currentData(),
                "codec": self.codec.currentData() if self.codec.isEnabled() else "h264",
                "inout": self.inout.isChecked(), "name": self.name.text().strip(), "folder": self.folder}

    def set_heights(self, heights: list[tuple[int, float]]) -> None:
        if heights != self._heights:
            self._heights = heights
            self._populate_quality()

    def suggest_name(self, name: str) -> None:
        if not self._name_dirty:
            self.name.setText(media.sanitize_filename(name) if name else "")
            self.name.setCursorPosition(0)

    def set_estimate(self, text: str) -> None:
        self.est.setText(text)

    def add_job(self, job: Job) -> None:
        row = JobRow(job)
        it = QListWidgetItem()
        it.setSizeHint(QSize(10, row.sizeHint().height()))
        self.queue.insertItem(0, it)
        self.queue.setItemWidget(it, row)
        self.queue.scrollToTop()

    def remove_jobs(self, jobs: set) -> None:
        for i in range(self.queue.count() - 1, -1, -1):
            w = self.queue.itemWidget(self.queue.item(i))
            if w is not None and w.job in jobs:
                self.queue.takeItem(i)
                w.deleteLater()

    # ------------------------------------------------------------ internals
    def _populate_quality(self) -> None:
        q = self.quality
        q.blockSignals(True)
        q.clear()
        if self.kind == "mp3":
            for label, val in (("320 kbps", 320), ("256 kbps", 256), ("192 kbps", 192), ("128 kbps", 128)):
                q.addItem(label, val)
            q.setCurrentIndex(max(0, q.findData(int(self.s.value("render/kbps", 320)))))
        else:
            heights = self._heights or [(2160, 60), (1440, 60), (1080, 60), (720, 30), (480, 30)]
            tags = {4320: "8K", 2160: "4K", 1440: "2K", 1080: "HD", 720: "HD"}
            for h, fps in heights:
                q.addItem(f"{h}p{int(fps) if fps and fps > 30 else ''}" + (f"  ·  {tags[h]}" if h in tags else ""), h)
            want = int(self.s.value("render/height", 1080))
            idx = next((i for i in range(q.count()) if q.itemData(i) <= want), q.count() - 1)
            q.setCurrentIndex(max(0, idx))
        q.blockSignals(False)

    def _on_quality(self, _i=None) -> None:
        if self.kind == "mp3":
            self.s.setValue("render/kbps", self.quality.currentData())
        elif self.quality.currentData():
            self.s.setValue("render/height", self.quality.currentData())
        self.changed.emit()

    def _on_change(self, *_a) -> None:
        mp4 = self.kind == "mp4"
        if (self.quality.count() and self.quality.itemData(0) in (320, 256, 192, 128)) == mp4:
            self._populate_quality()
        self.codec_box.setVisible(mp4)
        single = self.mode == "single"
        self.codec.setEnabled(not single)
        if mp4 and single:
            self.hint.setText("Single clip joins every timeline part into one file, frame-accurate, "
                              "encoded to H.264 on the GPU.")
        elif mp4 and self.codec.currentData() == "original":
            self.hint.setText("Stream copy, no quality loss. Cuts snap to the nearest keyframe. "
                              "Audio-only files come out as MP3.")
        elif mp4:
            self.hint.setText("Frame-accurate cuts, H.264 on the GPU. Untrimmed H.264 sources are copied. "
                              "Audio-only files come out as MP3.")
        else:
            self.hint.setText("Sample-accurate MP3 with title, artist and cover art.")
        self.s.setValue("render/mode", self.mode)
        self.s.setValue("render/kind", self.kind)
        self.s.setValue("render/codec", self.codec.currentData())
        self.changed.emit()

    def _update_folder(self) -> None:
        self.folder_btn.setText(self.folder_btn.fontMetrics().elidedText(self.folder, Qt.ElideMiddle, 200))
        self.folder_btn.setToolTip(self.folder)

    def _choose_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Render to", self.folder)
        if d:
            self.folder = str(Path(d))
            self.s.setValue("render/folder", self.folder)
            self._update_folder()
