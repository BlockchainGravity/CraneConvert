"""Timeline model: linked video+audio clips on stacked tracks (V1/A1, V2/A2, ...).

All times are integer frames at the timeline rate. Clips on the same track never
overlap; placing over existing material overwrites it (Resolve's default).
For playback/render the highest enabled track wins at any instant.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, replace

from PySide6.QtCore import QObject, Signal

_ids = itertools.count(1)


def new_id() -> int:
    return next(_ids)


@dataclass
class Clip:
    id: int
    media_id: int
    track: int        # 0 = V1/A1
    start: int        # timeline frame
    src_in: int       # source frame (timeline rate)
    length: int
    enabled: bool = True
    vfi: int = 0      # video fade in / out (frames) - Resolve's top-corner fade handles
    vfo: int = 0
    afi: int = 0      # audio fade in / out (frames)
    afo: int = 0

    @property
    def end(self) -> int:
        return self.start + self.length

    def fade(self, lane: str) -> tuple[int, int]:
        return (self.vfi, self.vfo) if lane == "v" else (self.afi, self.afo)

    def set_fade(self, lane: str, which: str, frames: int) -> None:
        setattr(self, f"{lane}f{'i' if which == 'in' else 'o'}", max(0, int(frames)))
        self.clamp_fades()

    def clamp_fades(self) -> None:
        for lane in ("v", "a"):
            fi, fo = self.fade(lane)
            fi = max(0, min(fi, self.length))
            fo = max(0, min(fo, self.length - fi))
            setattr(self, f"{lane}fi", fi)
            setattr(self, f"{lane}fo", fo)

    @property
    def has_fades(self) -> bool:
        return bool(self.vfi or self.vfo or self.afi or self.afo)

    @property
    def offset(self) -> int:
        """Timeline frame minus source frame: equal offsets on the same media = seamless."""
        return self.start - self.src_in


def fade_gain(c: Clip, frame: float, lane: str) -> float:
    """Linear fade level (0..1) of a clip's video ('v') or audio ('a') at a timeline frame."""
    fi, fo = c.fade(lane)
    g = 1.0
    if fi > 0 and frame - c.start < fi:
        g = min(g, max(0.0, (frame - c.start) / fi))
    if fo > 0 and c.end - frame < fo:
        g = min(g, max(0.0, (c.end - frame) / fo))
    return g


def span_fades(c: Clip, s0: int, s1: int, fps: float) -> dict:
    """Fade ramps of clip c inside the span [s0, s1), as (start, duration) seconds relative to s0.
    Keys v_in, v_out, a_in, a_out; None when there is no ramp in the span."""
    out = {}
    for lane in ("v", "a"):
        fi, fo = c.fade(lane)
        fin = fout = None
        if fi and s0 < c.start + fi and s1 > c.start:
            a = max(s0, c.start)
            fin = ((a - s0) / fps, (c.start + fi - a) / fps)
        if fo and s1 > c.end - fo and s0 < c.end:
            a = max(s0, c.end - fo)
            fout = ((a - s0) / fps, max(1, min(s1, c.end) - a) / fps)
        out[f"{lane}_in"], out[f"{lane}_out"] = fin, fout
    return out


class Timeline(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.fps = 30
        self.clips: list[Clip] = []
        self.tracks = 1
        self.mark_in: int | None = None
        self.mark_out: int | None = None
        self.media_len: dict[int, int] = {}   # media id -> length in frames
        self._undo: list = []
        self._redo: list = []

    # ------------------------------------------------------------ undo
    def _state(self):
        return [replace(c) for c in self.clips], self.mark_in, self.mark_out

    def checkpoint(self) -> None:
        self._undo.append(self._state())
        del self._undo[:-300]
        self._redo.clear()

    def drop_checkpoint(self) -> None:
        if self._undo:
            self._undo.pop()

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._state())
        self.clips, self.mark_in, self.mark_out = self._undo.pop()
        self.commit()
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._state())
        self.clips, self.mark_in, self.mark_out = self._redo.pop()
        self.commit()
        return True

    def commit(self) -> None:
        self.clips = [c for c in self.clips if c.length > 0]
        for c in self.clips:
            c.clamp_fades()
        self.tracks = max(1, max((c.track for c in self.clips), default=0) + 1)
        self.changed.emit()

    # ------------------------------------------------------------ queries
    def end(self) -> int:
        return max((c.end for c in self.clips), default=0)

    def get(self, cid: int) -> Clip | None:
        return next((c for c in self.clips if c.id == cid), None)

    def on_track(self, track: int) -> list[Clip]:
        return sorted((c for c in self.clips if c.track == track), key=lambda c: c.start)

    def topmost_at(self, frame: float, enabled_only: bool = True) -> Clip | None:
        best = None
        for c in self.clips:
            if c.start <= frame < c.end and (c.enabled or not enabled_only):
                if best is None or c.track > best.track:
                    best = c
        return best

    def clips_at(self, frame: float) -> list[Clip]:
        return [c for c in self.clips if c.start <= frame < c.end]

    def edit_points(self) -> list[int]:
        return sorted({0, *(c.start for c in self.clips), *(c.end for c in self.clips)})

    def max_len(self, c: Clip) -> int:
        return self.media_len.get(c.media_id, 10 ** 9)

    def segments(self, start: int, end: int) -> list[tuple[int, int, Clip | None]]:
        """Flatten [start, end) into (t0, t1, topmost clip or None for a gap)."""
        live = [c for c in self.clips if c.enabled and c.end > start and c.start < end]
        pts = sorted({start, end, *(min(end, max(start, x)) for c in live for x in (c.start, c.end))})
        out: list[tuple[int, int, Clip | None]] = []
        for a, b in zip(pts, pts[1:]):
            if b <= a:
                continue
            top = max((c for c in live if c.start <= a and c.end >= b), key=lambda c: c.track, default=None)
            if out:
                pa, _pb, prev = out[-1]
                seamless = prev is top or (prev is not None and top is not None
                                           and prev.media_id == top.media_id and prev.offset == top.offset
                                           and not (prev.vfo or prev.afo or top.has_fades))
                if seamless:      # same clip, or a blade cut that still plays continuously
                    out[-1] = (pa, b, prev)
                    continue
            out.append((a, b, top))
        return out

    # ------------------------------------------------------------ edits (caller checkpoints + commits)
    def clear_region(self, track: int, start: int, end: int, exclude=()) -> None:
        if end <= start:
            return
        out = []
        for c in self.clips:
            if c.track != track or c.id in exclude or c.end <= start or c.start >= end:
                out.append(c)
                continue
            if c.start < start:                       # keeps its head: lose the fade-out
                out.append(replace(c, length=start - c.start, vfo=0, afo=0))
                if c.end > end:
                    out.append(replace(c, id=new_id(), start=end, src_in=c.src_in + (end - c.start),
                                       length=c.end - end, vfi=0, afi=0))
            elif c.end > end:                         # keeps its tail: lose the fade-in
                out.append(replace(c, start=end, src_in=c.src_in + (end - c.start), length=c.end - end,
                                   vfi=0, afi=0))
        self.clips = out

    def place(self, media_id: int, track: int, start: int, src_in: int, length: int) -> Clip:
        start = max(0, start)
        self.clear_region(track, start, start + length)
        c = Clip(new_id(), media_id, max(0, track), start, src_in, length)
        self.clips.append(c)
        return c

    def append(self, media_id: int, src_in: int, length: int) -> Clip:
        return self.place(media_id, 0, self.end(), src_in, length)

    def insert(self, media_id: int, src_in: int, length: int, frame: int, track: int = 0) -> Clip:
        self.split_at(frame)
        for c in self.clips:
            if c.start >= frame:
                c.start += length
        return self.place(media_id, track, frame, src_in, length)

    def place_on_top(self, media_id: int, src_in: int, length: int, frame: int) -> Clip:
        busy = [c.track for c in self.clips if c.start < frame + length and c.end > frame]
        return self.place(media_id, (max(busy) + 1) if busy else 0, frame, src_in, length)

    def split_at(self, frame: int, ids=None) -> list[int]:
        made = []
        for c in list(self.clips):
            if (ids is None or c.id in ids) and c.start < frame < c.end:
                right = replace(c, id=new_id(), start=frame, src_in=c.src_in + (frame - c.start),
                                length=c.end - frame, vfi=0, afi=0)
                c.length = frame - c.start
                c.vfo = c.afo = 0
                c.clamp_fades()
                right.clamp_fades()
                self.clips.append(right)
                made.append(right.id)
        return made

    def delete(self, ids, ripple: bool = False) -> None:
        gone = [c for c in self.clips if c.id in ids]
        self.clips = [c for c in self.clips if c.id not in ids]
        if not ripple:
            return
        for g in sorted(gone, key=lambda c: c.start, reverse=True):
            straddle = any(c.start < g.end and c.end > g.start for c in self.clips)
            for c in self.clips:
                if c.start >= g.end and (not straddle or c.track == g.track):
                    c.start -= g.length

    def move(self, ids, dframe: int, dtrack: int) -> None:
        moving = [c for c in self.clips if c.id in ids]
        if not moving:
            return
        dframe = max(dframe, -min(c.start for c in moving))
        dtrack = max(dtrack, -min(c.track for c in moving))
        for c in moving:
            c.start += dframe
            c.track += dtrack
        for c in moving:
            self.clear_region(c.track, c.start, c.end, exclude=set(ids))

    def trim(self, cid: int, edge: str, frame: int) -> None:
        c = self.get(cid)
        if c is None:
            return
        same = [o for o in self.clips if o.track == c.track and o.id != c.id]
        left = max((o.end for o in same if o.end <= c.start), default=0)
        right = min((o.start for o in same if o.start >= c.end), default=10 ** 9)
        if edge == "start":
            new = max(left, c.start - c.src_in, min(frame, c.end - 1))
            d = new - c.start
            c.start, c.src_in, c.length = new, c.src_in + d, c.length - d
        else:
            new = min(right, c.start + self.max_len(c) - c.src_in, max(frame, c.start + 1))
            c.length = new - c.start

    def set_enabled(self, ids, value: bool | None = None) -> None:
        sel = [c for c in self.clips if c.id in ids]
        if value is None:
            value = not all(c.enabled for c in sel)
        for c in sel:
            c.enabled = value

    def remove_media(self, media_id: int) -> None:
        self.clips = [c for c in self.clips if c.media_id != media_id]
