"""Resolve-style timeline: stacked V/A tracks, Selection + Blade tools, snapping."""
from __future__ import annotations

import math

from PySide6.QtCore import QLineF, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollBar, QSlider, QToolButton, QWidget

from . import media, theme
from .mediapool import MIME_MEDIA
from .player import MIME_SOURCE

COL = {
    "bg": QColor("#171717"), "ruler": QColor("#1f1f1f"), "head": QColor("#1e1e1e"), "headbox": QColor("#252525"),
    "vrow": QColor("#1c1c1c"), "arow": QColor("#1a1a1a"), "line": QColor("#101010"), "tick": QColor("#5e5e5e"),
    "label": QColor("#9a9a9a"), "vclip": QColor("#666666"), "vstrip": QColor("#909090"), "aclip": QColor("#3f3f3f"),
    "astrip": QColor("#545454"), "wave": QColor("#d0d0d0"), "dark": QColor("#0c0c0c"), "light": QColor("#e8e8e8"),
    "white": QColor("#f2f2f2"), "inout": QColor("#555555"), "div": QColor("#0d0d0d"),
}


class TimelineView(QWidget):
    seekRequested = Signal(float, bool)
    activated = Signal()
    selectionChanged = Signal()
    mediaDropped = Signal(list, int, int)            # media ids, track, frame
    sourceDropped = Signal(int, int, int, int, int)  # media id, src_in, src_out, track, frame
    linksDropped = Signal(list)
    filesDropped = Signal(list)
    clipDoubleClicked = Signal(int)
    contextMenuRequested = Signal(object, int)       # global pos, clip id (0 = empty area)
    edited = Signal(str)

    HEADER_W, RULER_H, VROW, AROW, DIV, SB_H = 128, 30, 60, 48, 5, 12
    SNAP_PX, EDGE_PX = 8, 6

    def __init__(self, timeline, media_mgr, parent=None):
        super().__init__(parent)
        self.tl = timeline
        self.mm = media_mgr
        self.ppf = 3.0              # pixels per frame
        self.scroll = 0.0           # frame at the left edge
        self.vscroll = 0.0
        self.tool = "select"        # select | blade
        self.snapping = True
        self.playhead = 0.0
        self.selected: set[int] = set()
        self._drag: dict | None = None
        self._hover: QPointF | None = None
        self._hover_lane: tuple[int, str] | None = None   # (clip id, 'v'|'a') showing fade handles
        self._snap_frame: float | None = None
        self._drop: tuple | None = None
        self._blade_cursor = theme.blade_cursor()
        self._tc_font = QFont("Consolas", 12)
        self._small = QFont("Segoe UI", 8)
        self._bold = QFont("Segoe UI", 10, QFont.DemiBold)
        self.hbar = QScrollBar(Qt.Horizontal, self)
        self.hbar.valueChanged.connect(self._on_hbar)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setMinimumHeight(220)
        timeline.changed.connect(self._on_model)

    # ================================================================ geometry
    def _vis_frames(self) -> float:
        return max(1.0, (self.width() - self.HEADER_W) / self.ppf)

    def _x(self, f: float) -> float:
        return self.HEADER_W + (f - self.scroll) * self.ppf

    def _f(self, x: float) -> float:
        return self.scroll + (x - self.HEADER_W) / self.ppf

    def _div_y(self) -> float:
        n = self.tl.tracks
        avail = self.height() - self.RULER_H - self.SB_H
        vh = max((n + 1) * self.VROW, (avail - self.DIV) * 0.56)
        return self.RULER_H + vh - self.vscroll

    def _max_vscroll(self) -> float:
        n = self.tl.tracks
        avail = self.height() - self.RULER_H - self.SB_H
        vh = max((n + 1) * self.VROW, (avail - self.DIV) * 0.56)
        return max(0.0, vh + self.DIV + n * self.AROW + 10 - avail)

    def _vrow(self, track: int) -> QRectF:
        return QRectF(self.HEADER_W, self._div_y() - (track + 1) * self.VROW, self.width() - self.HEADER_W, self.VROW)

    def _arow(self, track: int) -> QRectF:
        return QRectF(self.HEADER_W, self._div_y() + self.DIV + track * self.AROW,
                      self.width() - self.HEADER_W, self.AROW)

    def _lane_at(self, y: float) -> tuple[str, int] | None:
        if y < self.RULER_H:
            return None
        d = self._div_y()
        if y < d:
            return "v", max(0, min(self.tl.tracks, int((d - y) // self.VROW)))
        if y < d + self.DIV:
            return "v", 0
        return "a", max(0, min(self.tl.tracks, int((y - d - self.DIV) // self.AROW)))

    def _rects(self, start: float, length: int, track: int) -> tuple[QRectF, QRectF]:
        x0, x1 = self._x(start), self._x(start + length)
        v, a = self._vrow(track), self._arow(track)
        return (QRectF(x0, v.top() + 1, x1 - x0, v.height() - 2),
                QRectF(x0, a.top() + 1, x1 - x0, a.height() - 2))

    FADE_ZONE_H, FADE_ZONE_W = 12, 7

    def _fade_zone(self, c, lane: str, r: QRectF, pos: QPointF) -> str | None:
        """Resolve-style fade handles live in the top corners of each clip lane."""
        if r.width() < 24 or pos.y() - r.top() > self.FADE_ZONE_H:
            return None
        fi, fo = c.fade(lane)
        d_in = abs(pos.x() - self._x(c.start + fi))
        d_out = abs(pos.x() - self._x(c.end - fo))
        if min(d_in, d_out) > self.FADE_ZONE_W:
            return None
        return "fadein" if d_in <= d_out else "fadeout"

    def _hit(self, pos: QPointF):
        """(clip, lane, edge|None) under the mouse; edge = start | end | fadein | fadeout."""
        for c in sorted(self.tl.clips, key=lambda c: -c.track):
            vr, ar = self._rects(c.start, c.length, c.track)
            for lane, r in (("v", vr), ("a", ar)):
                if r.contains(pos):
                    edge = None
                    if self.tool == "select":
                        fz = self._fade_zone(c, lane, r, pos)
                        if fz:
                            return c, lane, fz
                    if self.tool == "select" and r.width() > 3 * self.EDGE_PX:
                        if pos.x() - r.left() <= self.EDGE_PX:
                            edge = "start"
                        elif r.right() - pos.x() <= self.EDGE_PX:
                            edge = "end"
                    return c, lane, edge
        return None, None, None

    # ================================================================ view control
    def _on_model(self) -> None:
        self.selected &= {c.id for c in self.tl.clips}
        self.vscroll = min(self.vscroll, self._max_vscroll())
        self._update_hbar()
        self.update()

    def _update_hbar(self) -> None:
        vis = self._vis_frames()
        total = max(self.tl.end() + vis * 0.5, vis)
        self.hbar.blockSignals(True)
        self.hbar.setRange(0, int(max(0.0, total - vis)))
        self.hbar.setPageStep(int(vis))
        self.hbar.setSingleStep(max(1, int(vis / 20)))
        self.hbar.setValue(int(self.scroll))
        self.hbar.blockSignals(False)

    def _on_hbar(self, v: int) -> None:
        self.scroll = float(v)
        self.update()

    def resizeEvent(self, e) -> None:
        self.hbar.setGeometry(self.HEADER_W, self.height() - self.SB_H, self.width() - self.HEADER_W, self.SB_H)
        self._update_hbar()
        super().resizeEvent(e)

    def zoom_by(self, factor: float, anchor: float | None = None) -> None:
        if anchor is None:
            anchor = self.playhead
        ax = self._x(anchor)
        lo = (self.width() - self.HEADER_W - 20) / max(self.tl.end() * 4.0, self.tl.fps * 20.0)
        self.ppf = max(lo, min(24.0, self.ppf * factor))
        self.scroll = max(0.0, anchor - (ax - self.HEADER_W) / self.ppf)
        self._update_hbar()
        self.update()

    def zoom_fit(self) -> None:
        end = max(self.tl.end(), self.tl.fps * 5)
        self.ppf = max(0.01, (self.width() - self.HEADER_W - 24) / end)
        self.scroll = 0.0
        self._update_hbar()
        self.update()

    def set_playhead(self, f: float, follow: bool = False) -> None:
        old = self.playhead
        self.playhead = f
        if follow:
            x = self._x(f)
            if x > self.width() - 24 or x < self.HEADER_W:
                self.scroll = max(0.0, f - self._vis_frames() * 0.08)
                self._update_hbar()
                self.update()
                return
        x0, x1 = self._x(old), self._x(f)
        self.update(int(min(x0, x1)) - 8, 0, int(abs(x1 - x0)) + 16, self.height())
        self.update(0, 0, self.HEADER_W, self.RULER_H)

    def set_tool(self, tool: str) -> None:
        self.tool = tool
        self._refresh_cursor()
        self.update()

    # ================================================================ painting
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), COL["bg"])
        n = self.tl.tracks
        body = QRectF(self.HEADER_W, self.RULER_H, w - self.HEADER_W, h - self.RULER_H - self.SB_H)
        p.save()
        p.setClipRect(body)
        for t in range(n):
            vr, ar = self._vrow(t), self._arow(t)
            p.fillRect(vr, COL["vrow"])
            p.fillRect(ar, COL["arow"])
            p.fillRect(QRectF(vr.left(), vr.top(), vr.width(), 1), COL["line"])
            p.fillRect(QRectF(ar.left(), ar.bottom() - 1, ar.width(), 1), COL["line"])
        d = self._div_y()
        p.fillRect(QRectF(self.HEADER_W, d, w, self.DIV), COL["div"])
        if self.tl.mark_in is not None or self.tl.mark_out is not None:
            a = self.tl.mark_in or 0
            b = self.tl.mark_out if self.tl.mark_out is not None else self.tl.end()
            p.fillRect(QRectF(self._x(a), self.RULER_H, self._x(b) - self._x(a), h), QColor(255, 255, 255, 10))
        moving = self._drag and self._drag.get("kind") == "move"
        for c in self.tl.clips:
            if moving and c.id in self._drag["orig"]:
                continue
            self._draw_clip(p, c, c.start, c.track)
        if moving:
            for cid, (s0, t0) in self._drag["orig"].items():
                c = self.tl.get(cid)
                if c is not None:
                    self._draw_clip(p, c, s0 + self._drag["df"], t0 + self._drag["dt"], ghost=True)
        self._draw_overlays(p)
        p.restore()
        self._draw_ruler(p)
        self._draw_headers(p)
        self._draw_playhead(p)

    def _draw_clip(self, p: QPainter, c, start: float, track: int, ghost: bool = False) -> None:
        vr, ar = self._rects(start, c.length, track)
        if vr.right() < self.HEADER_W or vr.left() > self.width():
            return
        item = self.mm.get(c.media_id)
        name = item.title if item else "?"
        sel = c.id in self.selected
        p.setOpacity(0.4 if not c.enabled else (0.8 if ghost else 1.0))
        strip_h = 15
        # video lane
        p.fillRect(vr, COL["vclip"])
        vs = QRectF(vr.left(), vr.top(), vr.width(), strip_h)
        p.fillRect(vs, COL["vstrip"])
        if item is not None and item.thumb_gray is not None and vr.width() > 12:
            th_h = vr.height() - strip_h - 2
            th_w = th_h * 16 / 9
            vis_w = min(th_w, vr.width() - 2)
            tr = QRectF(vr.left() + 1, vs.bottom() + 1, vis_w, th_h)
            img = item.thumb_gray
            p.drawImage(tr, img, QRectF(0, 0, img.width() * vis_w / th_w, img.height()))
        # audio lane
        p.fillRect(ar, COL["aclip"])
        as_ = QRectF(ar.left(), ar.top(), ar.width(), strip_h)
        p.fillRect(as_, COL["astrip"])
        if item is not None and item.peaks is not None:
            self._draw_wave(p, item, c, start, QRectF(ar.left(), as_.bottom(), ar.width(), ar.height() - strip_h))
        # names
        p.setFont(self._small)
        if vr.width() > 24:
            p.setPen(COL["dark"])
            txt = p.fontMetrics().elidedText(name, Qt.ElideRight, int(vr.width() - 8))
            p.drawText(vs.adjusted(4, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, txt)
            p.setPen(COL["light"])
            p.drawText(as_.adjusted(4, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, txt)
        if not c.enabled:
            p.setOpacity(1.0)
            hatch = QBrush(QColor(0, 0, 0, 120), Qt.BDiagPattern)
            p.fillRect(vr, hatch)
            p.fillRect(ar, hatch)
        p.setOpacity(1.0)
        self._draw_fades(p, c, start, vr, ar, ghost)
        pen = QPen(COL["white"] if sel else QColor("#0a0a0a"), 2 if sel else 1)
        pen.setJoinStyle(Qt.MiterJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        off = 1 if sel else 0.5
        p.drawRect(vr.adjusted(off, off, -off, -off))
        p.drawRect(ar.adjusted(off, off, -off, -off))

    def _draw_fades(self, p: QPainter, c, start: float, vr: QRectF, ar: QRectF, ghost: bool) -> None:
        drag = self._drag if self._drag and self._drag.get("kind") == "fade" else None
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        for lane, r in (("v", vr), ("a", ar)):
            fi, fo = c.fade(lane)
            xin, xout = self._x(start + fi), self._x(start + c.length - fo)
            if fi > 0:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, 125))
                p.drawPolygon(QPolygonF([r.topLeft(), QPointF(xin, r.top()), r.bottomLeft()]))
                p.setPen(QPen(QColor("#e6e6e6"), 1))
                p.drawLine(QLineF(r.left(), r.bottom(), xin, r.top()))
            if fo > 0:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, 125))
                p.drawPolygon(QPolygonF([QPointF(xout, r.top()), r.topRight(), r.bottomRight()]))
                p.setPen(QPen(QColor("#e6e6e6"), 1))
                p.drawLine(QLineF(xout, r.top(), r.right(), r.bottom()))
            hovered = self._hover_lane == (c.id, lane) or (drag and drag["cid"] == c.id and drag["lane"] == lane)
            if hovered and not ghost and r.width() >= 24:
                p.setPen(QPen(QColor("#0a0a0a"), 1))
                p.setBrush(COL["white"])
                for x in (xin, xout):
                    p.drawRect(QRectF(x - 3.5, r.top() + 0.5, 7, 10))
        p.restore()

    def _draw_wave(self, p: QPainter, item, c, start: float, r: QRectF) -> None:
        import numpy as np

        x0, x1 = max(r.left(), float(self.HEADER_W)), min(r.right(), float(self.width()))
        if x1 - x0 < 2:
            return
        fps = self.tl.fps
        rate = item.peak_rate
        peaks = item.peaks
        n = int((x1 - x0) // 2)
        if n < 1:
            return
        t0 = (c.src_in + self._f(x0) - start) / fps
        t1 = (c.src_in + self._f(x1) - start) / fps
        idx = np.clip(np.floor(np.linspace(t0 * rate, t1 * rate, n + 1)).astype(np.int64), 0, len(peaks) - 1)
        starts = idx[:-1]
        hi = int(min(len(peaks), max(int(idx[-1]) + 1, int(starts[-1]) + 1)))
        amp = np.maximum.reduceat(peaks[:hi], starts)
        mid, half = r.center().y(), r.height() / 2 - 2
        p.setPen(QPen(COL["wave"], 1))
        p.drawLines([QLineF(x0 + i * 2, mid - a * half, x0 + i * 2, mid + a * half + 0.5)
                     for i, a in enumerate(amp.tolist())])

    def _draw_overlays(self, p: QPainter) -> None:
        h = self.height() - self.SB_H
        if self._snap_frame is not None:
            pen = QPen(COL["white"], 1, Qt.DashLine)
            p.setPen(pen)
            x = self._x(self._snap_frame)
            p.drawLine(QLineF(x, self.RULER_H, x, h))
        if self.tool == "blade" and self._hover is not None and self._drag is None:
            c, _lane, _e = self._hit(self._hover)
            if c is not None:
                f = self._blade_frame(self._hover.x())
                vr, ar = self._rects(c.start, c.length, c.track)
                x = self._x(f)
                p.setPen(QPen(COL["white"], 1))
                p.drawLine(QLineF(x, vr.top(), x, vr.bottom()))
                p.drawLine(QLineF(x, ar.top(), x, ar.bottom()))
        if self._drag and self._drag.get("kind") == "fade":
            d = self._drag
            c = self.tl.get(d["cid"])
            if c is not None:
                fi, fo = c.fade(d["lane"])
                frames = fi if d["which"] == "in" else fo
                x = self._x(c.start + fi) if d["which"] == "in" else self._x(c.end - fo)
                vr, ar = self._rects(c.start, c.length, c.track)
                r = vr if d["lane"] == "v" else ar
                txt = f"{'Video' if d['lane'] == 'v' else 'Audio'} fade {d['which']}  {media.tc(frames, self.tl.fps)}"
                p.setFont(self._small)
                w = p.fontMetrics().horizontalAdvance(txt) + 12
                box = QRectF(min(max(x - w / 2, self.HEADER_W + 2), self.width() - w - 2), r.top() - 20, w, 17)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(12, 12, 12, 235))
                p.drawRect(box)
                p.setPen(COL["white"])
                p.drawText(box, Qt.AlignCenter, txt)
        if self._drag and self._drag.get("kind") == "band":
            d = self._drag
            r = QRectF(QPointF(d["x0"], d["y0"]), QPointF(d["x1"], d["y1"])).normalized()
            p.fillRect(r, QColor(255, 255, 255, 18))
            p.setPen(QPen(COL["white"], 1, Qt.DashLine))
            p.drawRect(r)
        if self._drop is not None:
            track, frame, lengths = self._drop
            p.setPen(QPen(COL["white"], 1.5))
            p.setBrush(QColor(255, 255, 255, 25))
            f = frame
            for ln in lengths:
                vr, ar = self._rects(f, ln, track)
                p.drawRect(vr)
                p.drawRect(ar)
                f += ln

    def _draw_ruler(self, p: QPainter) -> None:
        w = self.width()
        p.fillRect(QRectF(self.HEADER_W, 0, w - self.HEADER_W, self.RULER_H), COL["ruler"])
        p.fillRect(QRectF(self.HEADER_W, self.RULER_H - 1, w, 1), COL["line"])
        fps = self.tl.fps
        steps = [1, 2, 5, 10, fps // 2, fps, 2 * fps, 5 * fps, 10 * fps, 15 * fps, 30 * fps, 60 * fps,
                 120 * fps, 300 * fps, 600 * fps, 900 * fps, 1800 * fps, 3600 * fps]
        step = next((s for s in steps if s > 0 and s * self.ppf >= 96), steps[-1])
        minor = step / 4 if step >= 4 else step
        p.setFont(self._small)
        f = math.floor(self.scroll / minor) * minor
        end_f = self._f(w)
        while f <= end_f:
            x = self._x(f)
            if x >= self.HEADER_W:
                major = abs(f / step - round(f / step)) < 1e-6
                p.setPen(COL["tick"])
                p.drawLine(QLineF(x, self.RULER_H - (10 if major else 5), x, self.RULER_H - 1))
                if major:
                    p.setPen(COL["label"])
                    p.drawText(QRectF(x + 3, 2, 90, 14), Qt.AlignLeft | Qt.AlignVCenter, media.tc(f, fps))
            f += minor
        if self.tl.mark_in is not None or self.tl.mark_out is not None:
            a = self.tl.mark_in or 0
            b = self.tl.mark_out if self.tl.mark_out is not None else self.tl.end()
            xa, xb = max(self._x(a), self.HEADER_W), self._x(b)
            p.fillRect(QRectF(xa, self.RULER_H - 6, max(0.0, xb - xa), 5), COL["inout"])

    def _draw_headers(self, p: QPainter) -> None:
        h = self.height()
        p.fillRect(QRectF(0, 0, self.HEADER_W, h), COL["head"])
        p.fillRect(QRectF(self.HEADER_W - 1, 0, 1, h), COL["line"])
        p.setFont(self._tc_font)
        p.setPen(COL["white"])
        p.drawText(QRectF(8, 0, self.HEADER_W - 12, self.RULER_H), Qt.AlignVCenter | Qt.AlignLeft,
                   media.tc(self.playhead, self.tl.fps))
        p.save()
        p.setClipRect(QRectF(0, self.RULER_H, self.HEADER_W, h - self.RULER_H))
        for t in range(self.tl.tracks):
            for lane, r in (("V", self._vrow(t)), ("A", self._arow(t))):
                box = QRectF(2, r.top() + 1, self.HEADER_W - 5, r.height() - 2)
                p.fillRect(box, COL["headbox"])
                p.setFont(self._bold)
                p.setPen(COL["white"])
                p.drawText(box.adjusted(8, 4, 0, 0), Qt.AlignLeft | Qt.AlignTop, f"{lane}{t + 1}")
                p.setFont(self._small)
                p.setPen(COL["label"])
                p.drawText(box.adjusted(36, 6, 0, 0), Qt.AlignLeft | Qt.AlignTop,
                           f"{'Video' if lane == 'V' else 'Audio'} {t + 1}")
        p.restore()

    def _draw_playhead(self, p: QPainter) -> None:
        x = self._x(self.playhead)
        if x < self.HEADER_W - 1 or x > self.width():
            return
        p.setPen(QPen(COL["white"], 1))
        p.drawLine(QLineF(x, self.RULER_H - 2, x, self.height() - self.SB_H))
        p.setPen(Qt.NoPen)
        p.setBrush(COL["white"])
        p.drawPolygon(QPolygonF([QPointF(x - 6, 2), QPointF(x + 6, 2), QPointF(x + 6, self.RULER_H - 12),
                                 QPointF(x, self.RULER_H - 4), QPointF(x - 6, self.RULER_H - 12)]))

    # ================================================================ snapping
    def _targets(self, exclude=()) -> list[float]:
        t = [0.0, self.playhead]
        for c in self.tl.clips:
            if c.id not in exclude:
                t += [c.start, c.end]
        t += [m for m in (self.tl.mark_in, self.tl.mark_out) if m is not None]
        return t

    def _snap(self, frames: list[float], exclude=(), targets=None) -> tuple[float, float | None]:
        if not self.snapping:
            return 0.0, None
        targets = self._targets(exclude) if targets is None else targets
        best = None
        for f in frames:
            for t in targets:
                d = t - f
                if abs(d) * self.ppf <= self.SNAP_PX and (best is None or abs(d) < abs(best[0])):
                    best = (d, t)
        return best if best else (0.0, None)

    def _blade_frame(self, x: float) -> int:
        f = self._f(x)
        if self.snapping and abs(x - self._x(self.playhead)) <= self.SNAP_PX:
            return int(round(self.playhead))
        return int(round(f))

    # ================================================================ mouse
    def _refresh_cursor(self, pos: QPointF | None = None) -> None:
        if self.tool == "blade" and pos is not None and pos.y() > self.RULER_H and pos.x() > self.HEADER_W:
            self.setCursor(self._blade_cursor)
            return
        if pos is not None and self.tool == "select":
            _c, _l, edge = self._hit(pos)
            if edge in ("fadein", "fadeout"):
                self.setCursor(Qt.SizeHorCursor)
                return
            if edge:
                self.setCursor(Qt.SplitHCursor)
                return
        self.setCursor(Qt.ArrowCursor)

    def mousePressEvent(self, e) -> None:
        self.activated.emit()
        pos = e.position()
        x, y = pos.x(), pos.y()
        if x < self.HEADER_W:
            return
        if y < self.RULER_H:
            if e.button() == Qt.LeftButton:
                self._drag = {"kind": "scrub", "targets": self._targets()}
                self._scrub(x, False)
            return
        clip, lane, edge = self._hit(pos)
        if e.button() == Qt.RightButton:
            if clip is not None and clip.id not in self.selected:
                self.selected = {clip.id}
                self.selectionChanged.emit()
                self.update()
            self.contextMenuRequested.emit(e.globalPosition().toPoint(), clip.id if clip else 0)
            return
        if e.button() != Qt.LeftButton:
            return
        if self.tool == "blade":
            if clip is not None:
                f = self._blade_frame(x)
                if clip.start < f < clip.end:
                    self.tl.checkpoint()
                    self.tl.split_at(f, {clip.id})
                    self.tl.commit()
                    self.edited.emit("Blade")
            return
        mods = e.modifiers()
        if clip is not None and edge in ("fadein", "fadeout"):
            self.tl.checkpoint()
            self.selected = {clip.id}
            self._drag = {"kind": "fade", "cid": clip.id, "lane": lane, "which": edge[4:],
                          "orig": (clip.vfi, clip.vfo, clip.afi, clip.afo)}
        elif clip is not None and edge:
            self.tl.checkpoint()
            self.selected = {clip.id}
            self._drag = {"kind": "trim", "cid": clip.id, "edge": edge, "x0": x,
                          "orig": (clip.start, clip.src_in, clip.length), "targets": self._targets({clip.id})}
        elif clip is not None:
            if mods & Qt.ControlModifier:
                self.selected ^= {clip.id}
            elif mods & Qt.ShiftModifier:
                self.selected |= {clip.id}
            elif clip.id not in self.selected:
                self.selected = {clip.id}
            self._drag = {"kind": "press", "x0": x, "y0": y, "lane0": (lane, clip.track)}
        else:
            if not mods & (Qt.ControlModifier | Qt.ShiftModifier):
                self.selected = set()
            self._drag = {"kind": "band", "x0": x, "y0": y, "x1": x, "y1": y, "base": set(self.selected)}
        self.selectionChanged.emit()
        self.update()

    def _scrub(self, x: float, final: bool) -> None:
        f = max(0.0, self._f(x))
        d, sf = self._snap([f], targets=[t for t in self._drag["targets"] if t != self.playhead])
        self._snap_frame = sf
        self.seekRequested.emit(round(f + d), final)

    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        self._hover = pos
        d = self._drag
        if d is None:
            self._refresh_cursor(pos)
            c, lane, _e = self._hit(pos) if pos.y() > self.RULER_H else (None, None, None)
            hover = (c.id, lane) if (c is not None and self.tool == "select") else None
            if hover != self._hover_lane:
                self._hover_lane = hover
                self.update()
            elif self.tool == "blade":
                self.update()
            return
        kind = d["kind"]
        if kind == "fade":
            c = self.tl.get(d["cid"])
            if c is None:
                return
            f = self._f(pos.x())
            self._snap_frame = None
            if self.snapping and abs(pos.x() - self._x(self.playhead)) <= self.SNAP_PX:
                f = self.playhead
                self._snap_frame = f
            fi, fo = c.fade(d["lane"])
            if d["which"] == "in":
                c.set_fade(d["lane"], "in", min(round(f - c.start), c.length - fo))
            else:
                c.set_fade(d["lane"], "out", min(round(c.end - f), c.length - fi))
            self.tl.changed.emit()
            return
        if kind == "scrub":
            self._scrub(pos.x(), False)
        elif kind == "press":
            if abs(pos.x() - d["x0"]) + abs(pos.y() - d["y0"]) > 4:
                d.update(kind="move", df=0, dt=0, orig={c.id: (c.start, c.track) for c in self.tl.clips
                                                        if c.id in self.selected})
                d["targets"] = self._targets(set(d["orig"]))
        if d["kind"] == "move":
            df = round((pos.x() - d["x0"]) / self.ppf)
            orig = d["orig"]
            min_start = min(s for s, _t in orig.values())
            df = max(df, -min_start)
            edges = []
            for cid, (s0, _t0) in orig.items():
                c = self.tl.get(cid)
                edges += [s0 + df, s0 + df + c.length]
            sd, sf = self._snap(edges, targets=d["targets"])
            df = max(int(round(df + sd)), -min_start)
            self._snap_frame = sf
            lane0, t0 = d["lane0"]
            here = self._lane_at(pos.y())
            dt = d["dt"]
            if here is not None and here[0] == lane0:
                dt = here[1] - t0
            dt = max(dt, -min(t for _s, t in orig.values()))
            d["df"], d["dt"] = df, dt
            self.update()
        elif kind == "trim":
            c = self.tl.get(d["cid"])
            if c is None:
                return
            c.start, c.src_in, c.length = d["orig"]
            edge_f = (d["orig"][0] if d["edge"] == "start" else d["orig"][0] + d["orig"][2])
            f = edge_f + round((pos.x() - d["x0"]) / self.ppf)
            sd, sf = self._snap([f], targets=d["targets"])
            self._snap_frame = sf
            self.tl.trim(c.id, d["edge"], int(round(f + sd)))
            self.tl.changed.emit()
        elif kind == "band":
            d["x1"], d["y1"] = pos.x(), pos.y()
            r = QRectF(QPointF(d["x0"], d["y0"]), QPointF(d["x1"], d["y1"])).normalized()
            hit = set()
            for c in self.tl.clips:
                vr, ar = self._rects(c.start, c.length, c.track)
                if r.intersects(vr) or r.intersects(ar):
                    hit.add(c.id)
            self.selected = d["base"] | hit
            self.selectionChanged.emit()
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        d, self._drag = self._drag, None
        self._snap_frame = None
        if d is None:
            return
        kind = d["kind"]
        if kind == "scrub":
            f = max(0.0, self._f(e.position().x()))
            self.seekRequested.emit(round(f), True)
        elif kind == "move" and (d["df"] or d["dt"]):
            self.tl.checkpoint()
            self.tl.move(set(d["orig"]), d["df"], d["dt"])
            self.tl.commit()
            self.edited.emit("Move")
        elif kind == "trim":
            c = self.tl.get(d["cid"])
            if c is not None and (c.start, c.src_in, c.length) == d["orig"]:
                self.tl.drop_checkpoint()
            else:
                self.tl.commit()
                self.edited.emit("Trim")
        elif kind == "fade":
            c = self.tl.get(d["cid"])
            if c is not None and (c.vfi, c.vfo, c.afi, c.afo) == d["orig"]:
                self.tl.drop_checkpoint()
            else:
                self.tl.commit()
                self.edited.emit("Fade")
        self.update()

    def mouseDoubleClickEvent(self, e) -> None:
        clip, _l, _e = self._hit(e.position())
        if clip is not None and self.tool == "select":
            self.clipDoubleClicked.emit(clip.id)

    def leaveEvent(self, _e) -> None:
        self._hover = None
        self._hover_lane = None
        self.update()

    def wheelEvent(self, e) -> None:
        d = e.angleDelta()
        steps = (d.y() or d.x()) / 120.0
        mods = e.modifiers()
        if mods & (Qt.ControlModifier | Qt.AltModifier):
            self.zoom_by(1.25 ** steps, self._f(e.position().x()))
        elif mods & Qt.ShiftModifier:
            self.vscroll = max(0.0, min(self._max_vscroll(), self.vscroll - steps * 30))
            self.update()
        else:
            self.scroll = max(0.0, self.scroll - steps * 90 / self.ppf)
            self._update_hbar()
            self.update()
        e.accept()

    # ================================================================ drag & drop
    def _drop_lengths(self, md) -> tuple[list[int], tuple] | None:
        if md.hasFormat(MIME_MEDIA):
            ids = [int(x) for x in bytes(md.data(MIME_MEDIA)).decode().split(",") if x]
            items = [self.mm.get(i) for i in ids]
            lens = []
            for it in items:
                if it is None:
                    continue
                a = it.mark_in or 0
                b = it.mark_out if it.mark_out is not None else it.frames(self.tl.fps)
                lens.append(max(1, b - a))
            return lens, ("media", ids)
        if md.hasFormat(MIME_SOURCE):
            mid, a, b = (int(x) for x in bytes(md.data(MIME_SOURCE)).decode().split(","))
            return [max(1, b - a)], ("source", mid, a, b)
        return None

    def dragEnterEvent(self, e) -> None:
        md = e.mimeData()
        if md.hasFormat(MIME_MEDIA) or md.hasFormat(MIME_SOURCE) or md.hasUrls() or md.hasText():
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:
        info = self._drop_lengths(e.mimeData())
        if info is not None:
            lens, _ = info
            pos = e.position()
            lane = self._lane_at(pos.y()) or ("v", 0)
            f = max(0, round(self._f(pos.x())))
            sd, sf = self._snap([f, f + sum(lens)])
            self._snap_frame = sf
            self._drop = (lane[1], int(max(0, f + sd)), lens)
            self.update()
        e.acceptProposedAction()

    def dragLeaveEvent(self, _e) -> None:
        self._drop = None
        self._snap_frame = None
        self.update()

    def dropEvent(self, e) -> None:
        md = e.mimeData()
        info = self._drop_lengths(md)
        drop, self._drop, self._snap_frame = self._drop, None, None
        if info is not None and drop is not None:
            _lens, what = info
            track, frame, _ = drop
            if what[0] == "media":
                self.mediaDropped.emit(what[1], track, frame)
            else:
                self.sourceDropped.emit(what[1], what[2], what[3], track, frame)
        else:
            files = [u.toLocalFile() for u in md.urls() if u.isLocalFile()] if md.hasUrls() else []
            if files:
                self.filesDropped.emit(files)
            else:
                text = md.text() if md.hasText() else "\n".join(u.toString() for u in md.urls())
                urls = media.find_urls(text)
                if urls:
                    self.linksDropped.emit(urls)
        e.acceptProposedAction()
        self.update()


class TimelineToolbar(QFrame):
    """The strip between the viewers and the timeline: tools, snapping, zoom, volume."""
    toolChanged = Signal(str)
    snappingChanged = Signal(bool)
    zoomRequested = Signal(str)      # in | out | fit
    volumeChanged = Signal(int, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panelHead")
        self.setFixedHeight(36)
        h = QHBoxLayout(self)
        h.setContentsMargins(8, 0, 8, 0)
        h.setSpacing(4)

        def tool(name: str, tip: str, size=18) -> QToolButton:
            b = QToolButton()
            b.setObjectName("tool")
            b.setIcon(theme.icon(name, theme.C["WHITE"], size))
            b.setIconSize(QSize(size, size))
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedSize(32, 28)
            return b

        self.select_btn = tool("select", "Selection Mode (O)")
        self.blade_btn = tool("blade", "Blade Edit Mode (B)")
        self.snap_btn = tool("magnet", "Snapping (P)")
        for b in (self.select_btn, self.blade_btn):
            h.addWidget(b)
        sep = QFrame()
        sep.setFixedSize(1, 20)
        sep.setStyleSheet("background: #3a3a3a;")
        h.addSpacing(6)
        h.addWidget(sep)
        h.addSpacing(6)
        h.addWidget(self.snap_btn)
        h.addStretch(1)
        self.zoom_out = QToolButton()
        self.zoom_out.setObjectName("flat")
        self.zoom_out.setIcon(theme.icon("zoomout"))
        self.zoom_out.setToolTip("Zoom out (Ctrl+-)")
        self.zoom_in = QToolButton()
        self.zoom_in.setObjectName("flat")
        self.zoom_in.setIcon(theme.icon("zoomin"))
        self.zoom_in.setToolTip("Zoom in (Ctrl+=)")
        self.fit_btn = QToolButton()
        self.fit_btn.setObjectName("flat")
        self.fit_btn.setIcon(theme.icon("fit"))
        self.fit_btn.setToolTip("Zoom to fit (Shift+Z)")
        for b in (self.zoom_out, self.zoom_in, self.fit_btn):
            b.setFocusPolicy(Qt.NoFocus)
            h.addWidget(b)
        h.addSpacing(14)
        self.mute_btn = QToolButton()
        self.mute_btn.setObjectName("flat")
        self.mute_btn.setCheckable(True)
        self.mute_btn.setFocusPolicy(Qt.NoFocus)
        self.mute_btn.setToolTip("Mute preview audio")
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setFixedWidth(90)
        self.vol.setFocusPolicy(Qt.NoFocus)
        h.addWidget(self.mute_btn)
        h.addWidget(self.vol)
        self.select_btn.clicked.connect(lambda: self.toolChanged.emit("select"))
        self.blade_btn.clicked.connect(lambda: self.toolChanged.emit("blade"))
        self.snap_btn.toggled.connect(self.snappingChanged)
        self.zoom_out.clicked.connect(lambda: self.zoomRequested.emit("out"))
        self.zoom_in.clicked.connect(lambda: self.zoomRequested.emit("in"))
        self.fit_btn.clicked.connect(lambda: self.zoomRequested.emit("fit"))
        self.vol.valueChanged.connect(lambda v: self.volumeChanged.emit(v, self.mute_btn.isChecked()))
        self.mute_btn.toggled.connect(lambda m: (self._mute_icon(), self.volumeChanged.emit(self.vol.value(), m)))
        self._mute_icon()

    def _mute_icon(self) -> None:
        self.mute_btn.setIcon(theme.icon("mute" if self.mute_btn.isChecked() else "volume"))

    def show_tool(self, tool: str) -> None:
        self.select_btn.setChecked(tool == "select")
        self.blade_btn.setChecked(tool == "blade")

    def show_snapping(self, on: bool) -> None:
        self.snap_btn.blockSignals(True)
        self.snap_btn.setChecked(on)
        self.snap_btn.blockSignals(False)
