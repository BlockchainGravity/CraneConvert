"""For running from a source checkout: (re)draw the app icon and create Start Menu /
Desktop shortcuts that start CraneConvert.pyw with the project venv.
(Normal users should use the installer from the GitHub releases page instead.)

Run with the venv's python:  .venv\\Scripts\\python.exe dev_shortcuts.py
The shortcuts carry the same AppUserModelID the app sets at runtime, so the
running window and a pinned taskbar button are the same item.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from craneconvert import config  # noqa: E402


def draw_icon(size: int):
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPolygonF

    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 256.0
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0.0, QColor("#3a3a3a"))
    g.setColorAt(1.0, QColor("#0e0e0e"))
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    m = 8 * s if size >= 32 else 0.5
    p.drawRoundedRect(QRectF(m, m, size - 2 * m, size - 2 * m), 58 * s, 58 * s)
    p.setBrush(QColor("#ffffff"))
    if size >= 32:
        tri = [QPointF(106 * s, 84 * s), QPointF(106 * s, 172 * s), QPointF(176 * s, 128 * s)]
        bw, top, bot = 16 * s, 66 * s, 190 * s
        for x0, flip in ((50 * s, False), (190 * s, True)):        # trim brackets [ ]
            p.drawRoundedRect(QRectF(x0, top, bw, bot - top), 4 * s, 4 * s)
            arm = QRectF(x0 if not flip else x0 - 18 * s, top, bw + 18 * s, bw)
            p.drawRoundedRect(arm, 4 * s, 4 * s)
            p.drawRoundedRect(QRectF(arm.left(), bot - bw, arm.width(), bw), 4 * s, 4 * s)
    else:
        tri = [QPointF(88 * s, 64 * s), QPointF(88 * s, 192 * s), QPointF(196 * s, 128 * s)]
    p.drawPolygon(QPolygonF(tri))
    p.end()
    return img


def write_ico(path: Path) -> None:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice

    entries = []
    for sz in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        draw_icon(sz).save(buf, "PNG")
        entries.append((sz, bytes(ba)))
    header = struct.pack("<HHH", 0, 1, len(entries))
    offset = 6 + 16 * len(entries)
    dirs, blobs = b"", b""
    for sz, png in entries:
        w = 0 if sz >= 256 else sz
        dirs += struct.pack("<BBBBHHII", w, w, 0, 0, 1, 32, len(png), offset + len(blobs))
        blobs += png
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + dirs + blobs)


def make_shortcut(lnk: Path, target: str, args: str, workdir: str, icon: str, app_id: str, desc: str) -> None:
    import pythoncom
    from win32com.propsys import propsys, pscon
    from win32com.shell import shell

    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                      shell.IID_IShellLink)
    link.SetPath(target)
    link.SetArguments(args)
    link.SetWorkingDirectory(workdir)
    link.SetIconLocation(icon, 0)
    link.SetDescription(desc)
    store = link.QueryInterface(propsys.IID_IPropertyStore)
    store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(app_id, pythoncom.VT_LPWSTR))
    store.Commit()
    lnk.parent.mkdir(parents=True, exist_ok=True)
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(lnk), 0)


def main() -> None:
    from PySide6.QtGui import QGuiApplication
    from win32com.shell import shell, shellcon

    _app = QGuiApplication(sys.argv)
    write_ico(config.ICON_PATH)
    print("icon:", config.ICON_PATH)

    pythonw = HERE / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.exists():
        pythonw = Path(sys.executable).with_name("pythonw.exe")
    script = HERE / "CraneConvert.pyw"
    programs = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAMS, None, 0))
    desktop = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_DESKTOPDIRECTORY, None, 0))
    for folder in (programs, desktop):
        old = folder / "TubeTrim.lnk"
        if old.exists():
            old.unlink()
            print("removed old shortcut:", old)
        lnk = folder / "CraneConvert.lnk"
        make_shortcut(lnk, str(pythonw), f'"{script}"', str(HERE), str(config.ICON_PATH), config.APP_ID,
                      "Clip links on a Resolve-style timeline and render MP3 / MP4")
        print("shortcut:", lnk)


if __name__ == "__main__":
    main()
