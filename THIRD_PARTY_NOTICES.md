# Third-party notices

CraneConvert's own source code is MIT-licensed (see `LICENSE`). The Windows
installer also ships the components below, each under its own license.

| Component | License | Where it is | Source |
|---|---|---|---|
| FFmpeg (gyan.dev "release essentials" build) | GPL-3.0 | `bin\ffmpeg.exe` — a separate program CraneConvert runs; license text in `bin\FFMPEG-LICENSE.txt` | https://ffmpeg.org/download.html · build details https://www.gyan.dev/ffmpeg/builds/ |
| Deno | MIT | `bin\deno.exe` — JavaScript runtime used by yt-dlp for YouTube | https://github.com/denoland/deno |
| Qt 6 / PySide6 / Shiboken6 (incl. Qt Multimedia's FFmpeg libraries) | LGPL-3.0 | shared libraries in the install folder; they can be replaced with compatible builds | https://code.qt.io · https://wiki.qt.io/Qt_for_Python |
| yt-dlp | Unlicense | bundled Python package | https://github.com/yt-dlp/yt-dlp |
| yt-dlp-ejs | Unlicense AND MIT AND ISC | bundled Python package | https://github.com/yt-dlp/ejs |
| Python | PSF-2.0 | runtime | https://www.python.org |
| NumPy | BSD-3-Clause (and others) | bundled | https://numpy.org |
| requests, urllib3, charset-normalizer, idna, certifi, brotli, websockets, pycryptodomex | Apache-2.0 / MIT / BSD / MPL-2.0 | bundled (yt-dlp dependencies) | PyPI |

GPL-3.0 FFmpeg: the corresponding source is available from the FFmpeg project
(link above); gyan.dev documents the exact build configuration. To use a
different FFmpeg, replace `bin\ffmpeg.exe` with your own build.

The packaged app updates yt-dlp by downloading newer official wheels from
PyPI into `%LOCALAPPDATA%\CraneConvert\pylib`.
