"""Render jobs.

Fast path: one ffmpeg process reads only the needed byte ranges straight from
the stream URLs, cuts frame-accurately, encodes (or copies) and writes the file.
Fallback: yt-dlp downloads the streams in full, then the same ffmpeg command
runs on the local files.

Two kinds of spec feed the same Job engine:
  SourceSpec   - one range of one link        (Resolve "Individual clips")
  TimelineSpec - the flattened timeline       (Resolve "Single clip")
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from . import config, ff, media
from .workers import run_in_thread

log = logging.getLogger(__name__)

ENC_ARGS = {
    "h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "19",
                   "-b:v", "0", "-spatial-aq", "1", "-pix_fmt", "yuv420p"],
    "libx264": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"],
}
ENC_LABEL = {"h264_nvenc": "NVENC", "libx264": "CPU"}
STALL_SECONDS = 45
MAX_PARALLEL = 3


@dataclass
class Plan:
    inputs: list            # {"fmt", "page", "ss", "t", "fallback"} | {"lavfi", "t"} | {"path"}
    out_args: list
    duration: float
    action: str
    filter: str | None = None


def _meta(title: str, artist: str, comment: str, info: dict | None) -> list[str]:
    m = ["-map_metadata", "-1", "-map_chapters", "-1", "-metadata", f"title={title}",
         "-metadata", f"artist={artist}", "-metadata", f"comment={comment}"]
    year = str((info or {}).get("upload_date") or "")[:4]
    if year.isdigit():
        m += ["-metadata", f"date={year}"]
    return m


def _fade_filters(fades: dict | None, lane: str) -> list[str]:
    """ffmpeg fade/afade filters from {v_in, v_out, a_in, a_out: (start_s, dur_s) | None}."""
    if not fades:
        return []
    name = "fade" if lane == "v" else "afade"
    out = []
    for which in ("in", "out"):
        ramp = fades.get(f"{lane}_{which}")
        if ramp and ramp[1] > 0:
            out.append(f"{name}=t={which}:st={max(0.0, ramp[0]):.4f}:d={ramp[1]:.4f}")
    return out


def _cover_args(cover_index: int) -> list[str]:
    return ["-map", f"{cover_index}:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic",
            "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]


# ====================================================================== specs
@dataclass
class SourceSpec:
    """One range [start_s, end_s) of one link."""
    page: str
    info: dict
    kind: str                 # mp3 | mp4
    start_s: float
    end_s: float
    trimmed: bool
    out_path: Path
    title: str
    artist: str
    mp3_kbps: int = 320
    max_height: int | None = None
    codec_mode: str = "h264"  # h264 | original
    cover: Path | None = None
    fades: dict | None = None  # {v_in, v_out, a_in, a_out: (start_s, dur_s)} relative to start_s

    @property
    def label(self) -> str:
        q = f"MP3 {self.mp3_kbps}k" if self.kind == "mp3" else (
            f"MP4 {self.max_height}p" if self.max_height else "MP4")
        if self.kind == "mp4" and self.codec_mode == "original":
            q += " original"
        return f"{q} · {media.fmt_time((self.end_s - self.start_s) * 1000, 1)}"

    def infos(self) -> dict[str, dict]:
        return {self.page: self.info}

    def set_info(self, page: str, info: dict) -> None:
        self.info = info

    def build(self, caps: dict) -> Plan:
        info = self.info
        local = media.is_local(info)
        ss = self.start_s if self.trimmed else 0.0
        dur = self.end_s - self.start_s
        t = dur if self.trimmed else None
        meta = _meta(self.title, self.artist, "" if local else self.page, info)
        if self.kind == "mp3":
            a = media.pick_audio(info)
            if not a or a.get("acodec") == "none":
                raise RuntimeError("No audio stream found in this source.")
            inputs = [{"fmt": a, "page": self.page, "ss": ss, "t": t, "fallback": "bestaudio/best"}]
            af = _fade_filters(self.fades, "a")
            if a.get("acodec") == "mp3" and not self.trimmed and not af:
                out = ["-map", "0:a:0", "-c:a", "copy"]          # already MP3: no generation loss
            else:
                out = ["-map", "0:a:0", "-c:a", "libmp3lame", "-b:a", f"{self.mp3_kbps}k", "-ac", "2"]
            if af:
                out += ["-af", ",".join(af)]
            if self.cover and self.cover.exists():
                inputs.append({"path": str(self.cover)})
                out += _cover_args(1)
            out += ["-id3v2_version", "3", *meta, "-f", "mp3"]
            return Plan(inputs, out, dur, "Converting")

        v, single = media.pick_video(info, self.max_height, self.codec_mode)
        if not v or v.get("vcodec") == "none":
            raise RuntimeError("No video stream found in this source.")
        original = self.codec_mode == "original"
        a = v if single else media.pick_audio(info, prefer_aac=original or not self.trimmed)
        if a is not None and a.get("acodec") == "none":
            a = None                                            # silent video
        vf, af = _fade_filters(self.fades, "v"), _fade_filters(self.fades, "a")
        if local and self.max_height and (v.get("height") or 0) > self.max_height:
            vf = [f"scale=-2:{self.max_height}"] + vf           # a local file has only one resolution
        v_copy = not vf and (original or (not self.trimmed and str(v.get("vcodec") or "").startswith("avc1")))
        if not v_copy and not any(f.startswith("scale=") for f in vf):
            vf = ["scale=trunc(iw/2)*2:trunc(ih/2)*2"] + vf    # H.264 4:2:0 needs even dimensions
        a_copy = not af and (original or (not self.trimmed and a is not None
                                          and str(a.get("acodec") or "").startswith("mp4a")))
        hcap = self.max_height or 4320
        inputs = [{"fmt": v, "page": self.page, "ss": ss, "t": t,
                   "fallback": f"bestvideo[height<={hcap}]/best[height<={hcap}]"}]
        if not single and a is not None:
            inputs.append({"fmt": a, "page": self.page, "ss": ss, "t": t, "fallback": "bestaudio"})
        out = ["-map", "0:v:0"]
        if a is not None:
            out += ["-map", f"{0 if single else 1}:a:0?"]
        enc = caps.get("encoder", "libx264")
        if vf:
            out += ["-vf", ",".join(vf)]
        if af:
            out += ["-af", ",".join(af)]
        out += ["-c:v", "copy"] if v_copy else ENC_ARGS[enc]
        out += ["-c:a", "copy"] if a_copy else ["-c:a", "aac", "-b:a", "192k"]
        out += [*meta, "-movflags", "+faststart", "-f", "mp4"]
        action = "Downloading" if (v_copy and a_copy) else f"Encoding ({ENC_LABEL.get(enc, enc)})"
        return Plan(inputs, out, dur, action)


@dataclass
class Segment:
    dur: float                 # seconds
    page: str | None = None    # None = gap (black + silence)
    src: float = 0.0           # source start, seconds
    fades: dict | None = None  # ramps relative to the segment start (see model.span_fades)


@dataclass
class TimelineSpec:
    """The flattened timeline rendered into one file."""
    segments: list
    pages: dict                # page -> info
    kind: str
    fps: int
    out_path: Path
    title: str
    artist: str = ""
    mp3_kbps: int = 320
    max_height: int = 1080
    cover: Path | None = None
    frame: tuple = field(default=(0, 0))   # (W, H), filled by build

    @property
    def label(self) -> str:
        total = sum(s.dur for s in self.segments)
        q = f"MP3 {self.mp3_kbps}k" if self.kind == "mp3" else f"MP4 {self.max_height}p"
        return f"{q} · timeline {media.fmt_time(total * 1000, 1)} · {len(self.segments)} part(s)"

    def infos(self) -> dict[str, dict]:
        return self.pages

    def set_info(self, page: str, info: dict) -> None:
        self.pages[page] = info

    def _frame_size(self) -> tuple[int, int]:
        hcap = self.max_height or 1080
        ar = 16 / 9
        for s in self.segments:
            if s.page:
                v, _ = media.pick_video(self.pages[s.page], hcap, "original")
                if v and v.get("width") and v.get("height"):
                    ar = v["width"] / v["height"]
                break

        def even(x):
            return max(2, int(round(x / 2)) * 2)

        return (even(hcap * ar), hcap) if ar >= 1 else (hcap, even(hcap / ar))

    def build(self, caps: dict) -> Plan:
        mp4 = self.kind == "mp4"
        W, H = self._frame_size() if mp4 else (0, 0)
        self.frame = (W, H)
        fps = self.fps
        inputs: list[dict] = []
        filt: list[str] = []
        first_info = None
        for i, s in enumerate(self.segments):
            d = f"{s.dur:.6f}"
            if s.page is None:
                if mp4:
                    inputs.append({"lavfi": f"color=c=black:s={W}x{H}:r={fps}", "t": s.dur})
                    filt.append(f"[{len(inputs) - 1}:v]format=yuv420p,setsar=1[v{i}]")
                inputs.append({"lavfi": "anullsrc=r=48000:cl=stereo", "t": s.dur})
                filt.append(f"[{len(inputs) - 1}:a]aformat=sample_fmts=fltp:sample_rates=48000:"
                            f"channel_layouts=stereo[a{i}]")
                continue
            info = self.pages[s.page]
            first_info = first_info or info
            v, single = media.pick_video(info, self.max_height, "original")
            has_v = v is not None and v.get("vcodec") != "none"
            if mp4 and has_v:
                inputs.append({"fmt": v, "page": s.page, "ss": s.src, "t": s.dur,
                               "fallback": f"bestvideo[height<={self.max_height}]/best"})
                vi = len(inputs) - 1
                vfade = "".join("," + f for f in _fade_filters(s.fades, "v"))
                filt.append(f"[{vi}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={fps},format=yuv420p,"
                            f"tpad=stop_mode=clone:stop_duration=2,trim=duration={d},setpts=PTS-STARTPTS"
                            f"{vfade}[v{i}]")
            elif mp4:   # audio-only source (WAV, a Discord voice message, ...) in a video render: black picture
                inputs.append({"lavfi": f"color=c=black:s={W}x{H}:r={fps}", "t": s.dur})
                filt.append(f"[{len(inputs) - 1}:v]format=yuv420p,setsar=1[v{i}]")
            if mp4 and has_v and single and v.get("acodec") != "none":
                ai = vi                                       # one stream carries both
            else:
                a = media.pick_audio(info)
                if a is not None and a.get("acodec") != "none":
                    inputs.append({"fmt": a, "page": s.page, "ss": s.src, "t": s.dur, "fallback": "bestaudio/best"})
                else:   # silent source: silence keeps every part the same shape for the concat
                    inputs.append({"lavfi": "anullsrc=r=48000:cl=stereo", "t": s.dur})
                ai = len(inputs) - 1
            afade = "".join("," + f for f in _fade_filters(s.fades, "a"))
            filt.append(f"[{ai}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                        f"apad,atrim=duration={d},asetpts=PTS-STARTPTS{afade}[a{i}]")
        n = len(self.segments)
        if mp4:
            filt.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vo][ao]")
        else:
            filt.append("".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[ao]")
        meta = _meta(self.title, self.artist, "CraneConvert timeline", first_info)
        total = sum(s.dur for s in self.segments)
        if mp4:
            enc = caps.get("encoder", "libx264")
            out = ["-map", "[vo]", "-map", "[ao]", *ENC_ARGS[enc], "-c:a", "aac", "-b:a", "192k",
                   *meta, "-movflags", "+faststart", "-f", "mp4"]
            action = f"Rendering ({ENC_LABEL.get(enc, enc)})"
        else:
            out = ["-map", "[ao]", "-c:a", "libmp3lame", "-b:a", f"{self.mp3_kbps}k"]
            if self.cover and self.cover.exists():
                inputs.append({"path": str(self.cover)})
                out += _cover_args(len(inputs) - 1)
            out += ["-id3v2_version", "3", *meta, "-f", "mp3"]
            action = "Rendering"
        return Plan(inputs, out, total, action, ";".join(filt))


# ====================================================================== ffmpeg args
def _input_args(plan: Plan, caps: dict, local: dict | None) -> list[str]:
    args: list[str] = []
    for inp in plan.inputs:
        if "lavfi" in inp:
            args += ["-f", "lavfi", "-t", f"{inp['t']:.6f}", "-i", inp["lavfi"]]
            continue
        pre: list[str] = []
        if inp.get("ss"):
            pre += ["-ss", f"{inp['ss']:.6f}"]
        if inp.get("t"):
            pre += ["-t", f"{inp['t']:.6f}"]
        if "fmt" in inp and local is None:
            f = inp["fmt"]
            http = media._is_https(f)
            a = ff.input_args(f["url"], is_url=True, headers=media.header_blob(f), http=http,
                              chunked=caps.get("request_size", False) and media.is_chunkable(f))
            args += a[:-2] + pre + a[-2:]
        elif "fmt" in inp:
            args += pre + ["-i", local[(inp["page"], inp["fmt"]["format_id"])]]
        else:
            args += pre + ["-i", inp["path"]]
    if plan.filter:
        args += ["-filter_complex", plan.filter]
    return args


def _num(s: str) -> float | None:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def kill_tree(pid: int) -> None:
    if pid:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                       creationflags=config.NO_WINDOW)


# ====================================================================== job engine
class Job(QObject):
    changed = Signal()
    finished = Signal(object)
    _next_id = 0

    def __init__(self, spec, ffmpeg: str, parent=None):
        super().__init__(parent)
        Job._next_id += 1
        self.id = Job._next_id
        self.spec = spec
        self.ffmpeg = ffmpeg
        self.state = "queued"       # queued | running | done | failed | canceled
        self.status = "Queued"
        self.percent = 0.0
        self.error = ""
        self.plan: Plan | None = None
        self._caps: dict = {}
        self._proc: QProcess | None = None
        self._phase = ""
        self._buf = ""
        self._err = ""
        self._speed = ""
        self._work: Path | None = None
        self._tmp: Path | None = None
        self._t0 = 0.0
        self._emitted = False
        self._local: dict = {}
        self._dl_queue: list = []
        self._dl_total = 0
        self._last_mark = None
        self._last_progress = 0.0
        self._watch = QTimer(self)
        self._watch.setInterval(4000)
        self._watch.timeout.connect(self._check_stall)

    @property
    def active(self) -> bool:
        return self.state in ("queued", "running")

    # ------------------------------------------------------------ public
    def start(self) -> None:
        if self.state != "queued":
            return
        self.state = "running"
        self._t0 = time.monotonic()
        stale = [p for p, i in self.spec.infos().items()
                 if not media.is_local(i) and time.time() - i.get("_fetched", 0) > 3 * 3600]
        if stale:
            self._set("Refreshing links…", -1)
            self._refresh(stale)
        else:
            self._start_direct()

    def cancel(self) -> None:
        if not self.active:
            return
        self.state = "canceled"
        self._watch.stop()
        proc = self._proc
        if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
            if self._phase == "download":
                kill_tree(int(proc.processId()))
            proc.kill()
            proc.waitForFinished(3000)
        self._finish("canceled", "Canceled")

    # ------------------------------------------------------------ pipeline
    def _set(self, status=None, percent=None) -> None:
        if status is not None:
            self.status = status
        if percent is not None:
            self.percent = percent
        self.changed.emit()

    def _refresh(self, pages: list[str]) -> None:
        if self.state != "running":
            return
        if not pages:
            self._start_direct()
            return
        page = pages[0]

        def done(info, err):
            if info:
                self.spec.set_info(page, info)
            self._refresh(pages[1:])

        run_in_thread(lambda: media.extract_info(page), done)

    def _start_direct(self) -> None:
        if self.state != "running":
            return
        self._caps = ff.capabilities(self.ffmpeg)
        try:
            self.plan = self.spec.build(self._caps)
        except Exception as e:
            log.exception("plan failed")
            self._finish("failed", str(e))
            return
        self._phase = "direct"
        wait = media.wait_seconds(*[inp["fmt"] for inp in self.plan.inputs if "fmt" in inp])
        if wait > 0.2:
            self._set(f"Waiting for YouTube ({wait:.0f}s)…", -1)
            QTimer.singleShot(int(wait * 1000) + 300, self._direct_after_wait)
        else:
            self._run_ffmpeg(None)

    def _direct_after_wait(self) -> None:
        if self.state == "running" and self._proc is None:
            self._run_ffmpeg(None)

    def _run_ffmpeg(self, local: dict | None) -> None:
        self._tmp = self.spec.out_path.with_name(self.spec.out_path.name + ".part")
        args = ["-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats"]
        args += _input_args(self.plan, self._caps, local)
        args += [*self.plan.out_args, str(self._tmp)]
        self._speed = ""
        self._spawn(self.ffmpeg, args, self._on_ff_out)
        self._set(f"{self.plan.action}…", 0.0)

    def _start_fallback(self) -> None:
        infos = self.spec.infos()
        groups: dict[str, list] = {}
        self._local = {}
        for inp in self.plan.inputs:
            if "fmt" not in inp:
                continue
            if media.is_local(infos.get(inp["page"])):          # local files are already "downloaded"
                self._local[(inp["page"], inp["fmt"]["format_id"])] = inp["fmt"]["url"]
                continue
            key = (inp["fmt"]["format_id"], inp["fallback"])
            if key not in groups.setdefault(inp["page"], []):
                groups[inp["page"]].append(key)
        if not groups:                                          # nothing to re-download: a real ffmpeg error
            self._finish("failed", self._error_text(1))
            return
        log.warning("direct route failed (%s); falling back to yt-dlp download", self._err.strip()[-600:])
        self._phase = "download"
        self._work = config.WORK_DIR / f"job{self.id}-{int(time.time())}"
        self._work.mkdir(parents=True, exist_ok=True)
        self._dl_queue = list(groups.items())
        self._dl_total = len(self._dl_queue)
        self._next_download()

    def _next_download(self) -> None:
        if not self._dl_queue:
            self._phase = "local"
            self._run_ffmpeg(self._local)
            return
        page, fids = self._dl_queue[0]
        k = self._dl_total - len(self._dl_queue)
        out_dir = self._work / f"p{k}"
        out_dir.mkdir(exist_ok=True)
        tpl = ("download:@@%(progress.downloaded_bytes)s|%(progress.total_bytes,progress.total_bytes_estimate)s"
               "|%(progress.speed)s")
        selector = ",".join(f"{fid}/{fb}" for fid, fb in fids)
        prog, pre = config.ytdlp_command()
        args = [*pre, "--no-playlist", "--no-warnings", "--newline", "--color", "never",
                "-N", "4", "--no-mtime", *config.js_runtime_cli(), *media.cookies_cli(), "-f", selector,
                "-o", str(out_dir / "%(format_id)s.%(ext)s"), "--progress-template", tpl, page]
        self._spawn(prog, args, self._on_dl_out)
        self._set(f"Downloading source {k + 1}/{self._dl_total}…", 0.0)

    def _after_download(self) -> None:
        page, fids = self._dl_queue.pop(0)
        k = self._dl_total - len(self._dl_queue) - 1
        files = sorted((p for p in (self._work / f"p{k}").iterdir()
                        if p.is_file() and not p.name.endswith((".part", ".ytdl"))),
                       key=lambda p: p.stat().st_mtime)
        by_stem = {p.stem: p for p in files}
        wanted = {fid for fid, _ in fids}
        rest = [p for p in files if p.stem not in wanted]
        for fid, _ in fids:
            p = by_stem.get(fid) or (rest.pop(0) if rest else None)
            if p is None:
                self._finish("failed", "Download finished but a stream file is missing.")
                return
            self._local[(page, fid)] = str(p)
        self._next_download()

    def _complete(self) -> None:
        final = self.spec.out_path
        if final.exists():
            final = media.unique_path(final.parent, final.stem, final.suffix[1:])
        os.replace(self._tmp, final)
        self.spec.out_path = final
        size = final.stat().st_size
        self._finish("done", f"Done in {time.monotonic() - self._t0:.1f}s · {media.human_size(size)}")

    def _finish(self, state: str, text: str) -> None:
        if self._emitted:
            return
        self._emitted = True
        self._watch.stop()
        self.state = state
        if state == "failed":
            self.error = text
        if state == "done":
            self.percent = 100.0
        self.status = text
        self._cleanup()
        self.changed.emit()
        self.finished.emit(self)

    def _cleanup(self) -> None:
        if self.state == "running":
            return
        if self._tmp and self._tmp.exists():
            try:
                self._tmp.unlink()
            except OSError:
                pass
        if self._work:
            shutil.rmtree(self._work, ignore_errors=True)
        cover = getattr(self.spec, "cover", None)
        if cover:
            try:
                cover.unlink(missing_ok=True)
            except OSError:
                pass

    # ------------------------------------------------------------ process plumbing
    def _spawn(self, program: str, args: list[str], on_out) -> None:
        proc = QProcess(self)
        proc.setProgram(program)
        proc.setArguments(args)
        proc.readyReadStandardOutput.connect(on_out)
        proc.readyReadStandardError.connect(self._on_err)
        proc.finished.connect(self._on_proc_done)
        proc.errorOccurred.connect(self._on_proc_error)
        self._proc = proc
        self._buf = ""
        self._err = ""
        self._last_mark = None
        self._last_progress = time.monotonic()
        proc.start()
        self._watch.start()

    def _lines(self) -> list[str]:
        self._buf += bytes(self._proc.readAllStandardOutput()).decode("utf-8", "replace")
        *lines, self._buf = self._buf.replace("\r", "\n").split("\n")
        return lines

    def _on_err(self) -> None:
        if self._proc is not None:
            data = bytes(self._proc.readAllStandardError()).decode("utf-8", "replace")
            self._err = (self._err + data)[-4000:]

    def _on_ff_out(self) -> None:
        if self._proc is None:
            return
        dur = self.plan.duration
        for line in self._lines():
            k, _, v = line.strip().partition("=")
            if k == "out_time_us" and v.lstrip("-").isdigit():
                t = max(0, int(v)) / 1e6
                if t != self._last_mark:
                    self._last_mark = t
                    self._last_progress = time.monotonic()
                self.percent = min(99.5, t / dur * 100) if dur > 0 else -1
            elif k == "speed":
                self._speed = v.strip()
            elif k == "progress":
                spd = f" · {self._speed}" if self._speed and self._speed != "N/A" else ""
                self._set(f"{self.plan.action}{spd}")

    def _on_dl_out(self) -> None:
        if self._proc is None:
            return
        for line in self._lines():
            if not line.startswith("@@"):
                continue
            parts = line[2:].strip().split("|")
            if len(parts) < 3:
                continue
            down, tot, spd = (_num(p) for p in parts[:3])
            self._last_progress = time.monotonic()
            k = self._dl_total - len(self._dl_queue) + 1
            pct = min(99.0, (down or 0) / tot * 100) if tot else -1
            self._set(f"Downloading source {k}/{self._dl_total}"
                      f"{f' · {media.human_size(spd)}/s' if spd else ''}", pct)

    def _on_proc_error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._err += f"\nFailed to start {self._proc.program() if self._proc else ''}"
            self._on_proc_done(-1, QProcess.ExitStatus.CrashExit)

    def _on_proc_done(self, code, status) -> None:
        if self._proc is None:
            return
        self._on_err()
        self._proc = None
        self._watch.stop()
        if self.state != "running":
            self._cleanup()
            return
        if self._phase in ("direct", "local"):
            ok = (code == 0 and status == QProcess.ExitStatus.NormalExit
                  and self._tmp.exists() and self._tmp.stat().st_size > 0)
            if ok:
                self._complete()
            elif self._phase == "direct":
                self._start_fallback()
            else:
                self._finish("failed", self._error_text(code))
        elif self._phase == "download":
            if code == 0:
                self._after_download()
            else:
                self._finish("failed", self._error_text(code))

    def _check_stall(self) -> None:
        if self._proc is not None and time.monotonic() - self._last_progress > STALL_SECONDS:
            log.warning("job %s stalled in phase %s", self.id, self._phase)
            self._err += "\nNo progress for a while (stalled)."
            if self._phase == "download":
                kill_tree(int(self._proc.processId()))
            self._proc.kill()

    def _error_text(self, code) -> str:
        lines = [ln.strip() for ln in self._err.splitlines() if ln.strip()]
        return media.clean_error(lines[-1] if lines else f"Failed (exit code {code})")


class JobManager(QObject):
    progressChanged = Signal(int, float)   # active count, mean percent (-1 = indeterminate)
    jobAdded = Signal(object)
    jobFinished = Signal(object)

    def __init__(self, ffmpeg: str, parent=None):
        super().__init__(parent)
        self.ffmpeg = ffmpeg
        self.jobs: list[Job] = []

    def add(self, spec) -> Job:
        job = Job(spec, self.ffmpeg, self)
        self.jobs.append(job)
        job.changed.connect(self._emit_progress)
        job.finished.connect(self._on_finished)
        self.jobAdded.emit(job)
        self._pump()
        self._emit_progress()
        return job

    def active(self) -> list[Job]:
        return [j for j in self.jobs if j.active]

    def active_targets(self) -> set[str]:
        return {str(j.spec.out_path) for j in self.active()}

    def cancel_all(self) -> None:
        for j in list(self.jobs):
            j.cancel()

    def clear_finished(self) -> list[Job]:
        gone = [j for j in self.jobs if not j.active]
        self.jobs = [j for j in self.jobs if j.active]
        return gone

    def _pump(self) -> None:
        running = sum(1 for j in self.jobs if j.state == "running")
        for j in self.jobs:
            if running >= MAX_PARALLEL:
                break
            if j.state == "queued":
                j.start()
                running += 1

    def _on_finished(self, job: Job) -> None:
        self._pump()
        self._emit_progress()
        self.jobFinished.emit(job)

    def _emit_progress(self) -> None:
        act = self.active()
        if not act:
            self.progressChanged.emit(0, 0.0)
        elif any(j.percent < 0 for j in act):
            self.progressChanged.emit(len(act), -1.0)
        else:
            self.progressChanged.emit(len(act), sum(j.percent for j in act) / len(act))
