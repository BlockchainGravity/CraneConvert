"""Source viewer and Timeline viewer panels (Resolve dual-viewer layout)."""
from __future__ import annotations

from PySide6.QtCore import QElapsedTimer, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from . import media, theme
from .player import PreviewPlayer, VideoCanvas, start_source_drag


class Scrubber(QWidget):
    """Viewer jog bar: position, in/out range, click/drag to seek."""
    seekRequested = Signal(float, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(16)
        self.total = 0
        self.pos = 0.0
        self.mark_in: int | None = None
        self.mark_out: int | None = None
        self._drag = False

    def set_state(self, total: int, pos: float, mark_in=None, mark_out=None) -> None:
        self.total, self.pos, self.mark_in, self.mark_out = total, pos, mark_in, mark_out
        self.update()

    def _x(self, f: float) -> float:
        return 6 + (self.width() - 12) * (f / self.total if self.total else 0)

    def _f(self, x: float) -> float:
        return max(0.0, min(float(self.total), (x - 6) / max(1, self.width() - 12) * self.total))

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#181818"))
        mid = self.height() / 2
        p.fillRect(QRectF(6, mid - 1.5, self.width() - 12, 3), QColor("#333333"))
        if self.total:
            a = self.mark_in if self.mark_in is not None else 0
            b = self.mark_out if self.mark_out is not None else self.total
            if self.mark_in is not None or self.mark_out is not None:
                p.fillRect(QRectF(self._x(a), mid - 3, self._x(b) - self._x(a), 6), QColor("#6a6a6a"))
            x = self._x(self.pos)
            p.fillRect(QRectF(x - 1, 2, 2, self.height() - 4), QColor("#f0f0f0"))

    def mousePressEvent(self, e) -> None:
        if self.total and e.button() == Qt.LeftButton:
            self._drag = True
            self.seekRequested.emit(self._f(e.position().x()), False)

    def mouseMoveEvent(self, e) -> None:
        if self._drag:
            self.seekRequested.emit(self._f(e.position().x()), False)

    def mouseReleaseEvent(self, e) -> None:
        if self._drag:
            self._drag = False
            self.seekRequested.emit(self._f(e.position().x()), True)


def _tb(icon_name: str, tip: str, size: int = 15) -> QToolButton:
    b = QToolButton()
    b.setObjectName("flat")
    b.setIcon(theme.icon(icon_name, theme.C["TEXT"], size))
    b.setToolTip(tip)
    b.setFocusPolicy(Qt.NoFocus)
    b.setFixedSize(26, 24)
    return b


class ViewerPanel(QFrame):
    activated = Signal()

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        head = QFrame()
        head.setObjectName("panelHead")
        head.setFixedHeight(26)
        hh = QHBoxLayout(head)
        hh.setContentsMargins(8, 0, 8, 0)
        self.title = QLabel(title)
        self.title.setObjectName("panelTitle")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.tc = QLabel("00:00:00:00")
        self.tc.setObjectName("tc")
        hh.addWidget(self.title, 1)
        hh.addWidget(self.tc)
        v.addWidget(head)
        self.canvas = VideoCanvas()
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        v.addWidget(self.canvas, 1)
        self.scrub = Scrubber()
        v.addWidget(self.scrub)
        bar = QFrame()
        bar.setObjectName("panelHead")
        bar.setFixedHeight(32)
        self.bar = QHBoxLayout(bar)
        self.bar.setContentsMargins(6, 0, 6, 0)
        self.bar.setSpacing(2)
        self.in_btn = _tb("in", "Mark In (I)")
        self.out_btn = _tb("out", "Mark Out")
        self.prev_btn = _tb("prev", "Previous edit / start (Up)")
        self.rev_btn = _tb("reverse", "Play reverse (J)")
        self.stop_btn = _tb("stop", "Stop (K)")
        self.play_btn = _tb("play", "Play / pause (Space)")
        self.next_btn = _tb("next", "Next edit / end (Down)")
        self.loop_btn = _tb("loop", "Loop (Ctrl+/)")
        self.loop_btn.setCheckable(True)
        self.dur = QLabel("")
        self.dur.setObjectName("dim")
        self.dur.setFont(theme.tabular(self.dur.font()))
        self.bar.addWidget(self.in_btn)
        self.bar.addWidget(self.out_btn)
        self.bar.addWidget(self.dur)
        self.bar.addStretch(1)
        for b in (self.prev_btn, self.rev_btn, self.stop_btn, self.play_btn, self.next_btn):
            self.bar.addWidget(b)
        self.bar.addStretch(1)
        self.bar.addWidget(self.loop_btn)
        v.addWidget(bar)
        self.canvas.clicked.connect(self.activated)
        self.set_active(False)

    def set_active(self, on: bool) -> None:
        self.title.setProperty("active", "true" if on else "false")
        self.title.style().unpolish(self.title)
        self.title.style().polish(self.title)
        self.setStyleSheet("QFrame#panel { border: 1px solid %s; }" % ("#5a5a5a" if on else "#0a0a0a"))

    def set_playing(self, playing: bool) -> None:
        self.play_btn.setIcon(theme.icon("pause" if playing else "play", theme.C["TEXT"], 15))

    def mousePressEvent(self, e) -> None:
        self.activated.emit()
        super().mousePressEvent(e)


class SourceViewer(ViewerPanel):
    """Shows one Media Pool clip; marks In/Out; drag or F9/F10/F12/Shift+F12 to edit."""
    appendRequested = Signal()

    def __init__(self, mm, timeline, parent=None):
        super().__init__("Source", parent)
        self.mm = mm
        self.tl = timeline
        self.media_id: int | None = None
        self.player = PreviewPlayer(self)
        self.player.frameReady.connect(lambda: self.canvas.set_image(self.player.image))
        self.player.mp.positionChanged.connect(lambda _ms: self.refresh())
        self.player.mp.playbackStateChanged.connect(lambda _s: self.set_playing(self.player.is_playing()))
        self.player.failed.connect(lambda msg: self.media_id and self.mm.preview_failed(self.media_id, msg))
        self.append_btn = _tb("append", "Append to end of timeline (Shift+F12) · F9 insert · F10 overwrite · "
                                        "F12 place on top · or drag the picture onto the timeline")
        self.bar.insertWidget(self.bar.count() - 1, self.append_btn)
        self.append_btn.clicked.connect(self.appendRequested)
        self.canvas.drag_enabled = True
        self.canvas.dragOut.connect(self._drag_out)
        self.canvas.set_message("Select a clip in the Media Pool")
        self._rev = QTimer(self)
        self._rev.setInterval(90)
        self._rev.timeout.connect(self._rev_tick)
        self._rev_clock = QElapsedTimer()
        self.play_btn.clicked.connect(self.toggle)
        self.stop_btn.clicked.connect(self.stop)
        self.rev_btn.clicked.connect(self.play_reverse)
        self.prev_btn.clicked.connect(self.go_start)
        self.next_btn.clicked.connect(self.go_end)
        self.in_btn.clicked.connect(self.mark_in)
        self.out_btn.clicked.connect(self.mark_out)
        self.scrub.seekRequested.connect(lambda f, final: self.seek(f))
        mm.previewChanged.connect(self._on_preview_changed)
        mm.itemChanged.connect(self._on_item_changed)

    @property
    def item(self):
        return self.mm.get(self.media_id)

    def length(self) -> int:
        return self.item.frames(self.tl.fps) if self.item else 0

    def position(self) -> float:
        return self.player.position() * self.tl.fps / 1000.0

    def load(self, mid: int | None, frame: float | None = None) -> None:
        if mid != self.media_id:
            self.stop()
            self.media_id = mid
            self.canvas.set_image(None)
            item = self.item
            self.player.set_source(item.preview_url if item else None)
            self.title.setText(item.title if item else "Source")
            self.title.setToolTip(item.title if item else "")
        self._update_message()
        if frame is not None:
            self.seek(frame)
        self.refresh()

    def _update_message(self) -> None:
        item = self.item
        if item is None:
            self.canvas.set_message("Select a clip in the Media Pool")
        elif item.status == "error":
            self.canvas.set_message(f"Couldn't load this link\n{item.error}", item.thumb)
        elif item.preview_url is None:
            self.canvas.set_message(item.note or "Loading…", item.thumb)
        else:
            self.canvas.set_message("", item.thumb if item.preview_kind.startswith("audio") else None)

    def _on_preview_changed(self, mid: int) -> None:
        if mid == self.media_id:
            item = self.item
            pos = self.player.position()
            self.player.set_source(item.preview_url)
            if pos:
                self.player.seek(pos)
            self._update_message()

    def _on_item_changed(self, mid: int) -> None:
        if mid == self.media_id:
            self.title.setText(self.item.title)
            self._update_message()
            self.refresh()

    def refresh(self) -> None:
        item = self.item
        n = self.length()
        pos = self.position()
        self.tc.setText(media.tc(pos, self.tl.fps))
        self.scrub.set_state(n, pos, item.mark_in if item else None, item.mark_out if item else None)
        if item and (item.mark_in is not None or item.mark_out is not None):
            a, b = self.range()
            self.dur.setText(f"  {media.tc(b - a, self.tl.fps)}")
        else:
            self.dur.setText("")

    def range(self) -> tuple[int, int]:
        item = self.item
        n = self.length()
        a = item.mark_in if item and item.mark_in is not None else 0
        b = item.mark_out if item and item.mark_out is not None else n
        return (a, b) if b > a else (0, n)

    # transport
    def seek(self, frame: float) -> None:
        if self.item is None:
            return
        self.player.seek(max(0.0, min(frame, self.length())) * 1000.0 / self.tl.fps)
        self.refresh()

    def toggle(self) -> None:
        if self._rev.isActive():
            self._rev.stop()
        if self.player.is_playing():
            self.player.pause()
        elif self.item is not None and self.player.src is not None:
            self.player.play()

    def stop(self) -> None:
        self._rev.stop()
        self.player.pause()
        self.set_playing(False)

    def play_reverse(self) -> None:
        if self.item is None:
            return
        self.player.pause()
        self._rev_clock.restart()
        self._rev.start()
        self.set_playing(True)

    def _rev_tick(self) -> None:
        f = self.position() - self._rev_clock.restart() * self.tl.fps / 1000.0
        if f <= 0:
            self.stop()
            f = 0
        self.seek(f)

    def step(self, n: int) -> None:
        self.stop()
        self.seek(round(self.position()) + n)

    def go_start(self) -> None:
        if self.item:
            self.seek(self.item.mark_in if self.item.mark_in is not None else 0)

    def go_end(self) -> None:
        if self.item:
            self.seek(self.item.mark_out if self.item.mark_out is not None else self.length())

    def mark_in(self) -> None:
        if self.item:
            self.item.mark_in = int(round(self.position()))
            if self.item.mark_out is not None and self.item.mark_out <= self.item.mark_in:
                self.item.mark_out = None
            self.refresh()

    def mark_out(self) -> None:
        if self.item:
            self.item.mark_out = int(round(self.position()))
            if self.item.mark_in is not None and self.item.mark_in >= self.item.mark_out:
                self.item.mark_in = None
            self.refresh()

    def mark_clip(self) -> None:
        if self.item:
            self.item.mark_in, self.item.mark_out = 0, self.length()
            self.refresh()

    def _drag_out(self) -> None:
        item = self.item
        if item is None or item.status != "ready":
            return
        a, b = self.range()
        pm = QPixmap.fromImage(item.thumb.scaledToWidth(120)) if item.thumb is not None else None
        start_source_drag(self, item.id, a, b, pm)


class TimelineViewer(ViewerPanel):
    def __init__(self, playback, timeline, parent=None):
        super().__init__("Timeline 1", parent)
        self.pb = playback
        self.tl = timeline
        self.canvas.set_message("Add links to the Media Pool — they stack onto the timeline")
        playback.imageChanged.connect(self._on_image)
        playback.playingChanged.connect(self.set_playing)
        self.scrub.seekRequested.connect(lambda f, final: self.pb.seek(f))

    def _status_text(self) -> str:
        if not self.tl.clips:
            return "Add links to the Media Pool — they stack onto the timeline"
        c = self.pb.active_clip
        if self.pb.image is None and c is not None:
            item = self.pb.mm.get(c.media_id)
            if item is not None and item.preview_url is None:
                return item.note or "Loading preview…"
        return ""

    def _on_image(self) -> None:
        c = self.pb.active_clip
        item = self.pb.mm.get(c.media_id) if c is not None else None
        poster = item.thumb if item is not None and item.preview_kind.startswith("audio") else None
        self.canvas.set_message(self._status_text(), poster)
        self.canvas.dim = max(0.0, 1.0 - self.pb.video_gain)
        self.canvas.set_image(self.pb.image)

    def refresh(self) -> None:
        self.tc.setText(media.tc(self.pb.pos, self.tl.fps))
        self.scrub.set_state(self.tl.end(), self.pb.pos, self.tl.mark_in, self.tl.mark_out)
        if self.tl.mark_in is not None or self.tl.mark_out is not None:
            a = self.tl.mark_in or 0
            b = self.tl.mark_out if self.tl.mark_out is not None else self.tl.end()
            self.dur.setText(f"  {media.tc(max(0, b - a), self.tl.fps)}")
        else:
            self.dur.setText("")
        if not self.tl.clips:
            self.canvas.set_image(None)
        msg = self._status_text()
        if msg != self.canvas.message:
            self.canvas.set_message(msg)
