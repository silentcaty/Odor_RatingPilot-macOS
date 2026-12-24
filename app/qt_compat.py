"""Qt binding used by the bundled PsychoPy on each platform.

Scoped Qt enums and exec() work in both PyQt 5.15.6 and 6.11. Keep
binding-specific imports and API differences in this module.
"""
import os
from pathlib import Path
import sys

MACOS = sys.platform == "darwin"
if MACOS:
    from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W
    from PyQt6.QtGui import QAction
else:
    from PyQt5 import QtCore as C, QtGui as G, QtWidgets as W
    from PyQt5.QtWidgets import QAction
QT6 = C.QT_VERSION >= 0x060000


def enable_high_dpi():
    """Call before creating the application. Qt 6 scales automatically."""
    if not QT6 and W.QApplication.instance() is None:
        W.QApplication.setAttribute(C.Qt.AA_EnableHighDpiScaling)
        W.QApplication.setAttribute(C.Qt.AA_UseHighDpiPixmaps)


def font_families():
    database = G.QFontDatabase if QT6 else G.QFontDatabase()
    # The Windows offscreen plugin can start with an empty font database.
    if sys.platform == "win32" and W.QApplication.platformName() == "offscreen" and not database.families():
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for name in ("msyh.ttc", "msyhbd.ttc", "msyh.ttf", "simhei.ttf"):
            path = fonts / name
            if path.is_file():
                database.addApplicationFont(str(path))
    return set(database.families())


def event_point(event):
    """Return a local QPoint for a mouse or wheel event."""
    return event.position().toPoint() if QT6 else event.pos()
