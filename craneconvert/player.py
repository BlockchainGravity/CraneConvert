"""Preview players, the video canvas and timeline playback."""
from __future__ import annotations

import logging

from PySide6.QtCore import QElapsedTimer, QMimeData, QObject, QPoint, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QImage, QPainter
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import QWidget

from .model import fade_gain

log = logging.getLogger(__name__)
MIME_SOURCE = "application/x-craneconvert-source"


class PreviewPlayer(QObject):
    """QMediaPlayer + audio + a video sink that hands out QImages."""
    frameReady = Signal()
    readyChanged = Signal(bool)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mp = QMediaPlayer(self)
        self.ao = QAudioOutput(self)
        self.sink = QVideoSink(self)
        self.mp.setAudioOutput(self.ao)
        self.mp.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self._on_frame)
        self.mp.mediaStatusChanged.connect(self._on_status)
        self.mp.errorOccurred.connect(self._on_error)
        self.image: QImage | None = None
        self.ready = False
        self.src: QUrl | None = None
        self._want_play = False
        self._pending: int | None = None

    def set_source(self, url: QUrl | None) -> None:
        if url == self.src:
            return
        self.src = url
        self.ready = False
        self.image = None
        self._want_play = False
        self.mp.setSource(url if url is not None else QUrl())

    def _on_status(self, st) -> None:
        M = QMediaPlayer.MediaStatus
        if st in (M.LoadedMedia, M.BufferedMedia) and not self.ready:
            self.ready = True
            if not self._want_play:
                self.mp.pause()           # paused state renders a frame
            if self._pending is not None:
                self.mp.setPosition(self._pending)
                self._pending = None
            self.readyChanged.emit(True)
        elif st == M.InvalidMedia:
            self.failed.emit("invalid media")

    def _on_error(self, err, msg: str) -> None:
        if err != QMediaPlayer.Error.NoError:
            self.failed.emit(msg)

    def _on_frame(self, frame) -> None:
        if frame.isValid():
            img = frame.toImage()
            if not img.isNull():
                self.image = img
                self.frameReady.emit()

    def position(self) -> int:
        return self._pending if self._pending is not None else self.mp.position()

    def seek(self, ms: float) -> None:
        ms = max(0, int(ms))
        if not self.ready:
            self._pending = ms
        self.mp.setPosition(ms)

    def play(self) -> None:
        self._want_play = True
        self.mp.play()

    def pause(self) -> None:
        self._want_play = False
        if self.mp.playbackState() == QMediaPlayer.PlaybackState.PlayingState or not self.ready:
            self.mp.pause()

    def is_playing(self) -> bool:
        return self.mp.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def set_volume(self, v: float, muted: bool) -> None:
        self.ao.setVolume(v)
        self.ao.setMuted(muted)


class VideoCanvas(QWidget):
    """Paints the current frame letterboxed on black; optional message overlay."""
    clicked = Signal()
    dragOut = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image: QImage | None = None
        self.message = ""
        self.poster: QImage | None = None
        self.dim = 0.0                      # 0 = normal, 1 = black (fade preview)
        self.setMinimumSize(240, 135)
        self._press: QPoint | None = None
        self.drag_enabled = False

    def set_image(self, img: QImage | None) -> None:
        self.image = img
        self.update()

    def set_message(self, text: str, poster: QImage | None = None) -> None:
        self.message, self.poster = text, poster
        self.update()

    def set_dim(self, dim: float) -> None:
        dim = max(0.0, min(1.0, dim))
        if abs(dim - self.dim) > 0.003:
            self.dim = dim
            self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000000"))
        img = self.image if self.image is not None else self.poster
        if img is not None and not img.isNull():
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            s = img.size().scaled(self.size(), Qt.KeepAspectRatio)
            r = QRectF((self.width() - s.width()) / 2, (self.height() - s.height()) / 2, s.width(), s.height())
            p.drawImage(r, img)
            if self.dim > 0.003:
                p.fillRect(r, QColor(0, 0, 0, int(self.dim * 255)))
        if self.message:
            if img is not None:
                p.fillRect(self.rect(), QColor(0, 0, 0, 150))
            f = QFont(self.font())
            f.setPointSizeF(10.5)
            p.setFont(f)
            p.setPen(QColor("#9a9a9a"))
            p.drawText(self.rect().adjusted(20, 0, -20, 0), Qt.AlignCenter | Qt.TextWordWrap, self.message)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._press = e.position().toPoint()

    def mouseMoveEvent(self, e) -> None:
        if self.drag_enabled and self._press is not None and \
                (e.position().toPoint() - self._press).manhattanLength() > 8:
            self._press = None
            self.dragOut.emit()

    def mouseReleaseEvent(self, e) -> None:
        if self._press is not None and e.button() == Qt.LeftButton:
            self.clicked.emit()
        self._press = None


def start_source_drag(widget: QWidget, media_id: int, src_in: int, src_out: int, pixmap=None) -> None:
    md = QMimeData()
    md.setData(MIME_SOURCE, f"{media_id},{src_in},{src_out}".encode())
    drag = QDrag(widget)
    drag.setMimeData(md)
    if pixmap is not None:
        drag.setPixmap(pixmap)
    drag.exec(Qt.CopyAction)


class TimelinePlayback(QObject):
    """Plays the timeline by driving one preview player per link and switching
    at edit points; the next clip's player is pre-rolled so cuts are quick."""
    positionChanged = Signal(float)
    imageChanged = Signal()
    playingChanged = Signal(bool)

    def __init__(self, timeline, media_mgr, parent=None):
        super().__init__(parent)
        self.tl = timeline
        self.mm = media_mgr
        self.players: dict[int, PreviewPlayer] = {}
        self.pos = 0.0
        self.playing = False
        self.reverse = False
        self.loop = False
        self.active_clip = None
        self.active_player: PreviewPlayer | None = None
        self.image: QImage | None = None
        self.volume = 0.64
        self.muted = False
        self.video_gain = 1.0               # fade level of the visible clip (1 = full)
        self.timer = QTimer(self)
        self.timer.setInterval(15)
        self.timer.timeout.connect(self._tick)
        self.clock = QElapsedTimer()
        self.clock_base = 0.0
        self._last_reverse_seek = 0.0

    # ------------------------------------------------------------ players
    def player_for(self, media_id: int) -> PreviewPlayer | None:
        p = self.players.get(media_id)
        if p is None:
            item = self.mm.get(media_id)
            if item is None or item.preview_url is None:
                return None
            p = PreviewPlayer(self)
            p.set_volume(self.volume, self.muted)
            p.frameReady.connect(lambda p=p: self._on_frame(p))
            p.failed.connect(lambda msg, mid=media_id: self.mm.preview_failed(mid, msg))
            p.set_source(item.preview_url)
            self.players[media_id] = p
        return p

    def source_changed(self, media_id: int) -> None:
        p = self.players.get(media_id)
        item = self.mm.get(media_id)
        if p is not None and item is not None:
            p.set_source(item.preview_url)
        if p is None or self.active_player is p or (
                self.active_clip is not None and self.active_clip.media_id == media_id):
            self._sync(seek=True)            # creates the player now that a preview exists

    def drop_media(self, media_id: int) -> None:
        p = self.players.pop(media_id, None)
        if p is not None:
            if p is self.active_player:
                self.active_player = None
            p.mp.stop()
            p.deleteLater()

    def set_volume(self, v: float, muted: bool) -> None:
        self.volume, self.muted = v, muted
        for p in self.players.values():
            p.set_volume(v, muted)
        self._apply_fades()

    def _on_frame(self, p: PreviewPlayer) -> None:
        if p is self.active_player:
            self.image = p.image
            self.imageChanged.emit()

    # ------------------------------------------------------------ transport
    def seek(self, frame: float) -> None:
        self.pos = max(0.0, min(float(frame), float(max(self.tl.end(), 0))))
        self._sync(seek=True)
        self.positionChanged.emit(self.pos)

    def refresh(self) -> None:
        """Timeline edited: show what is now under the playhead."""
        self.pos = min(self.pos, float(self.tl.end()))
        self._sync(seek=False)
        self.positionChanged.emit(self.pos)

    def play(self) -> None:
        end = self.tl.end()
        if end <= 0:
            return
        if self.pos >= end - 1:
            self.pos = 0.0
        self.playing, self.reverse = True, False
        self.timer.setInterval(15)
        self._sync(seek=False)
        self.timer.start()
        self.playingChanged.emit(True)

    def play_reverse(self) -> None:
        if self.tl.end() <= 0:
            return
        if self.active_player:
            self.active_player.pause()
        self.playing, self.reverse = True, True
        self.clock_base = self.pos
        self.clock.restart()
        self.timer.setInterval(90)
        self.timer.start()
        self.playingChanged.emit(True)

    def pause(self) -> None:
        was = self.playing
        self.playing = self.reverse = False
        self.timer.stop()
        for p in self.players.values():
            p.pause()
        if was:
            self.playingChanged.emit(False)

    def toggle(self) -> None:
        if self.playing:
            self.pause()
        else:
            self.play()

    # ------------------------------------------------------------ engine
    def _src_ms(self, clip, frame: float) -> float:
        return (clip.src_in + (frame - clip.start)) * 1000.0 / self.tl.fps

    def _sync(self, seek: bool) -> None:
        clip = self.tl.topmost_at(self.pos)
        self.active_clip = clip
        self.clock_base = self.pos
        self.clock.restart()
        if clip is None:
            if self.active_player:
                self.active_player.pause()
            self.active_player = None
            self.image = None
            self.imageChanged.emit()
            return
        p = self.player_for(clip.media_id)
        if p is not self.active_player:
            if self.active_player:
                self.active_player.pause()
            self.active_player = p
            if p is not None:              # audio-only players have no frames: don't keep the last clip's
                self.image = p.image
                self.imageChanged.emit()
        if p is None:
            self.image = None
            self.imageChanged.emit()
            return
        target = self._src_ms(clip, self.pos)
        if seek or abs(p.position() - target) > 150:
            p.seek(target)
        if self.playing and not self.reverse:
            p.play()
        else:
            p.pause()
        self._apply_fades()

    def _apply_fades(self) -> None:
        """Preview the clip's fades: video level for the viewer, audio level on the player."""
        c = self.active_clip
        gv = fade_gain(c, self.pos, "v") if c is not None else 1.0
        ga = fade_gain(c, self.pos, "a") if c is not None else 1.0
        if abs(gv - self.video_gain) > 0.003:
            self.video_gain = gv
            self.imageChanged.emit()
        p = self.active_player
        if p is not None:
            want = self.volume * ga
            if abs(p.ao.volume() - want) > 0.003:
                p.ao.setVolume(want)

    def _tick(self) -> None:
        fps = self.tl.fps
        end = self.tl.end()
        if self.reverse:                         # J: step backwards by wall-clock time
            self.pos = max(0.0, self.clock_base - self.clock.elapsed() * fps / 1000.0)
            self._sync(seek=True)                # also resets clock_base/clock
            if self.pos <= 0:
                self.pause()
            self.positionChanged.emit(self.pos)
            return
        clip, p = self.active_clip, self.active_player
        if clip is not None and p is not None:
            if p.ready and p.is_playing():       # else: loading/buffering after a seek, hold
                self.pos = clip.start + (p.position() * fps / 1000.0 - clip.src_in)
        else:                                    # gap, or no preview for this link: run on the clock
            self.pos = self.clock_base + self.clock.elapsed() * fps / 1000.0
        if self.pos >= end:
            if self.loop and end > 0:
                self.seek(self.tl.mark_in or 0)
                self.play()
                return
            self.pos = float(end)
            self.pause()
            self.positionChanged.emit(self.pos)
            return
        top = self.tl.topmost_at(self.pos)
        if top is not clip:
            if top is not None and clip is not None and top.media_id == clip.media_id and top.offset == clip.offset:
                self.active_clip = top           # blade cut that plays straight through
            else:
                self._sync(seek=True)
        self._apply_fades()
        self._preroll()
        self.positionChanged.emit(self.pos)

    def _preroll(self) -> None:
        clip = self.active_clip
        if clip is None:
            nxt = next((c for c in sorted(self.tl.clips, key=lambda c: c.start)
                        if c.enabled and c.start >= self.pos), None)
            boundary = nxt.start if nxt else None
        else:
            boundary = clip.end
            nxt = self.tl.topmost_at(boundary)
        if nxt is None or boundary is None or boundary - self.pos > self.tl.fps * 1.2:
            return
        if clip is not None and nxt.media_id == clip.media_id:
            return
        q = self.player_for(nxt.media_id)
        if q is not None and not q.is_playing():
            target = self._src_ms(nxt, nxt.start)
            if abs(q.position() - target) > 120:
                q.seek(target)
