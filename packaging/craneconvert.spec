# PyInstaller spec: one folder with two executables sharing the same libraries.
#   CraneConvert.exe        windowed app
#   craneconvert-ytdlp.exe  console yt-dlp CLI (used for fallback downloads)
# Build with packaging\build.ps1 (it also adds ffmpeg/deno to bin\ and makes the installer).
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
ICON = str(ROOT / "assets" / "craneconvert.ico")

EXCLUDES = [
    "tkinter", "unittest", "pydoc_data", "IPython", "matplotlib", "pytest",
    "mutagen",   # GPL; yt-dlp only uses it for tag embedding, which CraneConvert doesn't use
    "win32com", "pythoncom", "pywintypes", "win32api",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQuick3D",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel", "PySide6.QtWebSockets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtGraphs", "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtSql", "PySide6.QtTest",
    "PySide6.QtDesigner", "PySide6.QtBluetooth", "PySide6.QtPositioning", "PySide6.QtLocation",
    "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtNfc", "PySide6.QtRemoteObjects",
    "PySide6.QtScxml", "PySide6.QtTextToSpeech", "PySide6.QtHelp", "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets", "PySide6.QtSvgWidgets", "PySide6.QtXml", "PySide6.QtConcurrent",
]

datas = [(ICON, "assets"), (str(ROOT / "packaging" / "build" / "bundled_ytdlp.txt"), ".")]
datas += collect_data_files("yt_dlp_ejs")
hidden = collect_submodules("yt_dlp_ejs")

app = Analysis([str(ROOT / "CraneConvert.pyw")], pathex=[str(ROOT)], datas=datas,
               hiddenimports=hidden, excludes=EXCLUDES, noarchive=False)
cli = Analysis([str(ROOT / "ytdlp_helper.py")], pathex=[str(ROOT)], datas=datas,
               hiddenimports=hidden, excludes=EXCLUDES + ["PySide6", "shiboken6", "numpy"], noarchive=False)

app_exe = EXE(PYZ(app.pure), app.scripts, [], exclude_binaries=True, name="CraneConvert",
              console=False, icon=ICON, upx=False)
cli_exe = EXE(PYZ(cli.pure), cli.scripts, [], exclude_binaries=True, name="craneconvert-ytdlp",
              console=True, icon=ICON, upx=False)

COLLECT(app_exe, app.binaries, app.datas, cli_exe, cli.binaries, cli.datas,
        name="CraneConvert", upx=False)
