# CraneConvert

A fast Windows clipper and converter, laid out like DaVinci Resolve's Edit page.
Paste **YouTube, X (Twitter), TikTok or Instagram** links, or drop in local
video and audio files. Cut them on a timeline and render MP4 or MP3. It can
also simply convert a file: any video to MP4, any audio to MP3.

![CraneConvert](docs/screenshot.png)

## Features

- **Resolve-style Edit page**: Media Pool, Source viewer, Timeline viewer,
  render settings and a multi-track timeline, in grey, white and black.
- **Several links at once**: paste a block of links. They load in parallel and
  stack onto the timeline in order. Drag clips onto V2/A2 and above; the top
  track wins.
- **X, TikTok and Instagram**: paste post links (or just copy them). They're
  downloaded up front, with a progress bar on the Media Pool tile. Posts with
  several videos, such as X posts and Instagram carousels, add every video.
  Other sites supported by yt-dlp work when pasted too.
- **Local files too**: drag files in from Explorer, press **Ctrl+I**, paste
  them, or use *Open with → CraneConvert*. They work like links: preview,
  timeline, trims, fades and renders.
- **Converter**: right-click files in the Media Pool and choose **Convert to
  MP4 / MP3**, or use ⋯ → *Convert files to MP4 / MP3…*. Videos (MKV, MOV, AVI,
  WebM, WMV, FLV, MTS, GIF…) become H.264 MP4 at their original resolution, and
  audio becomes MP3. Audio includes WAV, FLAC, OGG/Opus (such as Discord voice
  messages), M4A, WMA, AIFF and AC3. H.264/AAC sources are remuxed without
  re-encoding, and MP3 sources are copied.
- **Selection, Blade and Snapping tools** with Resolve-style keys, plus
  ripple delete, undo/redo, nudging, insert/overwrite/append and match frame.
- **Fade handles**: drag the top corners of a clip to fade video or audio, as in
  Resolve. Shift+Alt+D / Shift+Alt+G fade to the playhead.
- **Instant preview**: streams play straight away, with waveforms on the audio
  tracks.
- **Render like Resolve's Deliver page**: *Single clip* (the whole timeline or
  an In/Out range as one file) or *Individual clips* (every clip as its own
  file).
- **Fast renders**:
  - Only the parts you keep are downloaded, as ranged requests straight from
    the stream.
  - Cuts are frame-accurate.
  - Video is encoded on the GPU with NVENC (CPU x264 otherwise).
  - Untrimmed H.264 is stream-copied.
- **MP3 tagging**: MP3s get title, artist and cover art.
- **Taskbar integration**: shows render progress, and the app can be pinned.
  yt-dlp keeps itself up to date.

## Install

Download **CraneConvert-Setup-x.y.z.exe** from
[Releases](https://github.com/BlockchainGravity/CraneConvert/releases) and run
it. It installs per-user with no admin prompt. To pin it, start CraneConvert,
then right-click its taskbar icon and choose **Pin to taskbar**.

Requirements: Windows 10/11 x64. An NVIDIA GPU is optional; it's used for fast
H.264 encoding. The installer bundles ffmpeg and Deno, the JavaScript runtime
yt-dlp needs for YouTube.

## Using it

1. Paste one or more links into the Media Pool box and press Enter. You can
   also press Ctrl+V anywhere, or just copy YouTube links. For local files,
   drag them in or press Ctrl+I. Everything appends to the timeline.
   - To only convert files, right-click them in the Media Pool and choose
     **Convert to MP4 / MP3**.
2. Cut with the **Blade** (B) or **Ctrl+B** at the playhead. Delete pieces with
   **Backspace** (leaves a gap) or **Del** (ripple).
3. Drag clip edges to trim, and drag a clip's **top corners** to fade.
4. Pick **Single clip** or **Individual clips**, MP4 or MP3, then **Render**.

| Key | Action |
|---|---|
| O / B / P | Selection tool / Blade tool / Snapping |
| Ctrl+B, Ctrl+\ | Split at playhead |
| Backspace / Del | Delete / Ripple delete |
| Space · J · K | Play-pause · reverse · stop |
| ← → · ↑ ↓ | Step frame · previous/next edit |
| I · X | Mark In · Mark Clip |
| , . (Shift: ×5) | Nudge clip |
| Shift+Alt+D / G | Fade in / out to playhead |
| F9 / F10 / F12 / Shift+F12 | Insert / Overwrite / Place on top / Append |
| Ctrl+Z, \` / Ctrl+Shift+Z | Undo / Redo |
| Ctrl+= / Ctrl+- / Shift+Z | Zoom timeline |

The full list is under ⋯ → Keyboard shortcuts. The keys follow a DaVinci
Resolve layout where Selection is on **O** and Snapping on **P**.

## Build from source

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.venv\Scripts\pythonw.exe CraneConvert.pyw        # run from source (needs ffmpeg on PATH)
powershell -File packaging\build.ps1              # PyInstaller build + Inno Setup installer
```

The build script downloads ffmpeg (gyan.dev essentials) and Deno once,
checks their SHA-256, builds `dist\CraneConvert` and writes
`packaging\Output\CraneConvert-Setup-<version>.exe`. It needs Inno Setup 6.

To check a build end to end, run
`CraneConvert.exe --selftest <out-folder> <url>`. It loads the link, waits for
a real preview frame, renders an MP4 and writes `selftest.json`.

## Notes

- Right after a link loads, YouTube sometimes holds back its streams for a few
  seconds, as long as a pre-roll ad. The Media Pool shows a countdown, and
  renders wait for it automatically.
- If links stop loading, use ⋯ → **Update yt-dlp now**.
- Some Instagram and X posts are only visible when logged in. Turn on
  ⋯ → **Sign-in cookies** and pick the browser you're logged in with; Firefox
  works best on Windows. Some TikToks are region-locked.
- Only download content you have the right to download.

## License

MIT; see [LICENSE](LICENSE). The installer bundles third-party components
under their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

The screenshot shows *Big Buck Bunny* © Blender Foundation,
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
