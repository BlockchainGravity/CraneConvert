"""Monochrome Resolve-style theme: palette, stylesheet, drawn icons and cursors."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QCursor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPalette,
                           QPen, QPixmap, QPolygonF)
from PySide6.QtWidgets import QApplication, QStyleFactory

from . import config

C = {
    "WIN": "#141414", "PANEL": "#1c1c1c", "HEAD": "#232323", "FIELD": "#101010", "LINE": "#2e2e2e",
    "EDGE": "#0a0a0a", "BTN": "#2a2a2a", "BTNH": "#343434", "BTNON": "#4c4c4c", "TEXT": "#d4d4d4",
    "DIM": "#8a8a8a", "FAINT": "#5a5a5a", "WHITE": "#f0f0f0",
}

QSS = """
QWidget { color: @TEXT; font-family: 'Segoe UI'; font-size: 9pt; }
QMainWindow, QWidget#root { background: @WIN; }
QFrame#panel { background: @PANEL; border: 1px solid @EDGE; }
QFrame#panelHead { background: @HEAD; border: none; border-bottom: 1px solid @EDGE; }
QLabel { background: transparent; }
QLabel#panelTitle { color: @DIM; font-weight: 600; }
QLabel#panelTitle[active="true"] { color: @WHITE; }
QLabel#tc { color: @WHITE; font-family: 'Consolas'; font-size: 11pt; }
QLabel#dim { color: @DIM; }
QLabel#appName { color: @WHITE; font-weight: 600; font-size: 10pt; letter-spacing: 1px; }
QLabel#section { color: @DIM; font-size: 8pt; font-weight: 600; padding-top: 6px; }
QLineEdit, QPlainTextEdit { background: @FIELD; border: 1px solid @LINE; border-radius: 3px; padding: 4px 6px;
                            selection-background-color: #5a5a5a; selection-color: #ffffff; }
QLineEdit:focus, QPlainTextEdit:focus { border: 1px solid #8c8c8c; }
QPushButton, QToolButton { background: @BTN; border: 1px solid @EDGE; border-radius: 3px; padding: 4px 10px; }
QPushButton:hover, QToolButton:hover { background: @BTNH; }
QPushButton:pressed, QToolButton:pressed { background: #222222; }
QPushButton:checked, QToolButton:checked { background: @BTNON; border: 1px solid #6a6a6a; }
QPushButton:disabled, QToolButton:disabled { color: @FAINT; background: #202020; }
QToolButton#tool { background: transparent; border: 1px solid transparent; padding: 3px; border-radius: 3px; }
QToolButton#tool:hover { background: #2c2c2c; }
QToolButton#tool:checked { background: #3e3e3e; border: 1px solid #5c5c5c; }
QToolButton#flat { background: transparent; border: none; padding: 3px; }
QToolButton#flat:hover { background: #2c2c2c; }
QToolButton::menu-indicator { image: none; width: 0; }
QPushButton#primary { background: #e6e6e6; color: #0c0c0c; border: none; font-weight: 600; padding: 8px; font-size: 10pt; }
QPushButton#primary:hover { background: #ffffff; }
QPushButton#primary:disabled { background: #3a3a3a; color: #777777; }
QComboBox { background: @FIELD; border: 1px solid @LINE; border-radius: 3px; padding: 3px 8px; }
QComboBox:hover { border-color: #555555; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right; width: 22px; border: none; }
QComboBox::down-arrow { image: url(@ARROW); width: 10px; height: 10px; }
QComboBox QAbstractItemView { background: #202020; border: 1px solid @EDGE; outline: 0;
                              selection-background-color: #4a4a4a; selection-color: #ffffff; }
QRadioButton, QCheckBox { spacing: 6px; }
QRadioButton::indicator { width: 11px; height: 11px; border-radius: 6px; border: 1px solid #6a6a6a;
                          background: #101010; }
QRadioButton::indicator:hover { border-color: #a0a0a0; }
QRadioButton::indicator:checked { border: 1px solid #e0e0e0;
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
                                stop:0 #f0f0f0, stop:0.5 #f0f0f0, stop:0.6 #101010, stop:1 #101010); }
QCheckBox::indicator { width: 12px; height: 12px; }
QProgressBar { background: @FIELD; border: none; border-radius: 2px; min-height: 4px; max-height: 4px; }
QProgressBar::chunk { background: #d8d8d8; border-radius: 2px; }
QSlider::groove:horizontal { height: 3px; background: #333333; border-radius: 1px; }
QSlider::sub-page:horizontal { background: #bdbdbd; border-radius: 1px; }
QSlider::handle:horizontal { background: #f0f0f0; width: 10px; height: 10px; margin: -4px 0; border-radius: 5px; }
QListWidget { background: @PANEL; border: none; outline: 0; }
QListWidget::item { border: none; background: transparent; }
QListWidget::item:selected { background: transparent; }
QFrame#jobrow { background: #222222; border: 1px solid @EDGE; border-radius: 3px; }
QScrollBar:vertical { background: @PANEL; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #3a3a3a; min-height: 20px; border-radius: 4px; margin: 2px; }
QScrollBar:horizontal { background: @PANEL; height: 10px; margin: 0; }
QScrollBar::handle:horizontal { background: #3a3a3a; min-width: 20px; border-radius: 4px; margin: 2px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QMenu { background: #202020; border: 1px solid @EDGE; padding: 4px; }
QMenu::item { padding: 5px 22px 5px 10px; }
QMenu::item:selected { background: #3c3c3c; }
QMenu::item:disabled { color: @FAINT; }
QMenu::separator { height: 1px; background: @LINE; margin: 4px 6px; }
QStatusBar { background: @WIN; color: @DIM; border-top: 1px solid @EDGE; }
QStatusBar::item { border: none; }
QToolTip { background: #202020; color: @TEXT; border: 1px solid #3a3a3a; padding: 4px; }
QSplitter::handle { background: @WIN; }
QMessageBox { background: @PANEL; }
"""

_glyph_font: str | None = None
GLYPH = {
    "play": 0xE768, "pause": 0xE769, "stop": 0xE71A, "prev": 0xE892, "next": 0xE893, "loop": 0xE8EE,
    "volume": 0xE767, "mute": 0xE74F, "zoomin": 0xE8A3, "zoomout": 0xE71F, "fit": 0xE9A6, "add": 0xE710,
    "folder": 0xE838, "open": 0xE8A7, "close": 0xE711, "more": 0xE712, "music": 0xEC4F, "video": 0xE714,
    "undo": 0xE7A7, "redo": 0xE7A6, "chevron": 0xE70D, "link": 0xE71B,
}


def apply(app: QApplication) -> None:
    app.setStyle(QStyleFactory.create("Fusion"))
    pal = QPalette()
    for role, col in ((QPalette.Window, C["WIN"]), (QPalette.WindowText, C["TEXT"]), (QPalette.Base, C["FIELD"]),
                      (QPalette.AlternateBase, C["PANEL"]), (QPalette.Text, C["TEXT"]), (QPalette.Button, C["BTN"]),
                      (QPalette.ButtonText, C["TEXT"]), (QPalette.Highlight, "#5a5a5a"),
                      (QPalette.HighlightedText, "#ffffff"), (QPalette.ToolTipBase, "#202020"),
                      (QPalette.ToolTipText, C["TEXT"]), (QPalette.PlaceholderText, C["FAINT"]),
                      (QPalette.Link, C["WHITE"])):
        pal.setColor(role, QColor(col))
    app.setPalette(pal)
    arrow = config.DATA_DIR / "chevron-mono.png"
    if not arrow.exists():
        icon("chevron", C["DIM"], 20).pixmap(20, 20).save(str(arrow))
    qss = QSS.replace("@ARROW", arrow.as_posix())
    for k in sorted(C, key=len, reverse=True):
        qss = qss.replace("@" + k, C[k])
    app.setStyleSheet(qss)


def _font() -> str:
    global _glyph_font
    if _glyph_font is None:
        fams = set(QFontDatabase.families())
        _glyph_font = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in fams), "Segoe UI Symbol")
    return _glyph_font


def _paint_icon(name: str, p: QPainter, s: float, color: QColor) -> None:
    """Custom-drawn editing icons (Resolve-like shapes)."""
    p.setRenderHint(QPainter.Antialiasing)
    if name == "select":                        # arrow pointer
        pts = [(0.30, 0.12), (0.30, 0.80), (0.46, 0.64), (0.58, 0.90), (0.68, 0.85), (0.56, 0.60), (0.78, 0.60)]
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawPolygon(QPolygonF([QPointF(x * s, y * s) for x, y in pts]))
    elif name == "blade":                       # razor blade with centre slot
        p.save()
        p.translate(s / 2, s / 2)
        p.rotate(-35)
        body = QPainterPath()
        body.addRoundedRect(QRectF(-0.40 * s, -0.20 * s, 0.80 * s, 0.40 * s), 0.05 * s, 0.05 * s)
        slot = QPainterPath()
        slot.addRoundedRect(QRectF(-0.24 * s, -0.045 * s, 0.48 * s, 0.09 * s), 0.04 * s, 0.04 * s)
        slot.addEllipse(QPointF(-0.27 * s, 0), 0.07 * s, 0.07 * s)
        slot.addEllipse(QPointF(0.27 * s, 0), 0.07 * s, 0.07 * s)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawPath(body.subtracted(slot))
        p.restore()
    elif name == "magnet":                      # horseshoe magnet, poles down
        w = 0.17 * s
        path = QPainterPath()
        r_out, r_in = 0.34 * s, 0.34 * s - w
        cx, cy = 0.5 * s, 0.44 * s
        path.moveTo(cx - r_out, 0.86 * s)
        path.lineTo(cx - r_out, cy)
        path.arcTo(QRectF(cx - r_out, cy - r_out, 2 * r_out, 2 * r_out), 180, -180)
        path.lineTo(cx + r_out, 0.86 * s)
        path.lineTo(cx + r_in, 0.86 * s)
        path.lineTo(cx + r_in, cy)
        path.arcTo(QRectF(cx - r_in, cy - r_in, 2 * r_in, 2 * r_in), 0, 180)
        path.lineTo(cx - r_in, 0.86 * s)
        path.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawPath(path)
        p.setBrush(QColor(0, 0, 0, 150))         # pole bands
        p.drawRect(QRectF(cx - r_out, 0.68 * s, w, 0.05 * s))
        p.drawRect(QRectF(cx + r_in, 0.68 * s, w, 0.05 * s))
    elif name == "reverse":
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawPolygon(QPolygonF([QPointF(0.72 * s, 0.2 * s), QPointF(0.72 * s, 0.8 * s), QPointF(0.24 * s, 0.5 * s)]))
    elif name in ("in", "out"):
        pen = QPen(color, max(1.2, 0.09 * s))
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        x0, x1 = (0.36, 0.62) if name == "in" else (0.64, 0.38)
        p.drawLine(QPointF(x0 * s, 0.18 * s), QPointF(x0 * s, 0.82 * s))
        p.drawLine(QPointF(x0 * s, 0.18 * s), QPointF(x1 * s, 0.18 * s))
        p.drawLine(QPointF(x0 * s, 0.82 * s), QPointF(x1 * s, 0.82 * s))
    elif name == "append":
        pen = QPen(color, max(1.2, 0.08 * s))
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(0.12 * s, 0.30 * s, 0.42 * s, 0.40 * s))
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawPolygon(QPolygonF([QPointF(0.62 * s, 0.30 * s), QPointF(0.62 * s, 0.70 * s), QPointF(0.90 * s, 0.50 * s)]))


def icon(name: str, color: str = C["TEXT"], px: int = 16) -> QIcon:
    ic = QIcon()
    for scale in (1, 2):
        pm = QPixmap(px * scale, px * scale)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        if name in GLYPH:
            p.setRenderHint(QPainter.TextAntialiasing)
            f = QFont(_font())
            f.setPixelSize(int(px * scale * 0.8))
            p.setFont(f)
            p.setPen(QColor(color))
            p.drawText(pm.rect(), Qt.AlignCenter, chr(GLYPH[name]))
        else:
            _paint_icon(name, p, px * scale, QColor(color))
        p.end()
        pm.setDevicePixelRatio(scale)
        ic.addPixmap(pm)
    return ic


def blade_cursor() -> QCursor:
    s = 28
    pm = QPixmap(s, s)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.save()
    p.translate(1.2, 1.2)
    _paint_icon("blade", p, s - 4, QColor(0, 0, 0, 200))   # shadow for contrast on light clips
    p.restore()
    _paint_icon("blade", p, s - 4, QColor("#ffffff"))
    p.end()
    return QCursor(pm, s // 2 - 2, s // 2 - 2)


def tabular(font: QFont) -> QFont:
    try:
        font.setFeature(QFont.Tag("tnum"), 1)
    except Exception:
        pass
    return font
