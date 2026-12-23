"""Visual defaults for the operator console process only."""

from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W

from monitor_ui import ui_family


STYLE = """
QWidget {font-size:14px; color:#232326; selection-color:white; selection-background-color:#007aff;}
QMainWindow, QWidget#canvas, QWidget#paper, QScrollArea, QScrollArea > QWidget > QWidget {background:#ffffff;}
QDialog, QMessageBox {background:#f7f7f9;}
QFrame#sidebar {background:#f3f3f5; border:0; border-right:1px solid #e1e1e5;}
QLabel#brand {font-size:17px; font-weight:600; color:#202023;}
QLabel#sideTitle {font-size:12px; color:#81818a; padding:0 10px;}
QLabel#title {font-size:25px; font-weight:600; color:#18181a;}
QLabel#section {font-size:16px; font-weight:600; color:#212125;}
QLabel#summary, QLabel#muted, QLabel#status {font-size:13px; color:#696971;}
QLabel#caption {font-size:12px; color:#787880;}
QLabel#status {padding:7px 18px; color:#414146; background:#f7f7f9;}
QLabel#attention {font-size:13px; color:#995017;}
QFrame#rule {background:#e6e6e9; border:none;}
QFrame#card {background:#f6f6f8; border:1px solid #eeeeef; border-radius:12px;}
QFrame#switcher {background:#ebebee; border:1px solid #e4e4e6; border-radius:8px;}
QPushButton, QComboBox, QLineEdit, QSpinBox {
    background:#fff; border:1px solid #d2d2d7; border-radius:7px; min-height:20px; padding:5px 10px;}
QComboBox {padding-right:24px;}
QComboBox::drop-down {width:22px; border:0;}
QComboBox::down-arrow {image:none;}
QSpinBox {padding-right:26px;}
QSpinBox::up-button, QSpinBox::down-button {subcontrol-origin:border; border:0; width:26px; background:transparent;}
QSpinBox::up-button {subcontrol-position:top right;}
QSpinBox::down-button {subcontrol-position:bottom right;}
QSpinBox::up-arrow, QSpinBox::down-arrow {image:none;}
QComboBox QAbstractItemView, QMenu {background:#ffffff; outline:0; border:1px solid #dedee2; padding:5px;}
QComboBox QAbstractItemView::item, QMenu::item {min-height:26px; padding:5px 16px; border-radius:5px;}
QMenu::item:disabled {color:#a4a4ac;}
QMenu::item:selected, QComboBox QAbstractItemView::item:selected {background:#007aff; color:white;}
QMenu::separator {height:1px; margin:5px 8px; background:#e6e6e9;}
QPushButton {padding:5px 13px; color:#29292c;}
QPushButton#quiet {background:transparent; border-color:transparent; color:#0069d9; padding:5px 8px;}
QPushButton#warning {color:#bd3026;}
QPushButton:hover, QComboBox:hover {background:#f7f7f8; border-color:#bcbcc1;}
QPushButton:pressed {background:#e9e9eb;}
QPushButton#quiet:hover {background:#eaeff5;}
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus {border-color:#55a6ff;}
QPushButton#primary, QPushButton#real {background:#007aff; color:white; border:1px solid #0074ef;
    min-height:22px; padding:6px 18px; border-radius:8px;}
QPushButton#primary:hover {background:#006ce3; border-color:#006ce3;}
QPushButton#primary:pressed {background:#005fc8;}
QPushButton#real {background:#d23a30; border-color:#b8352b;}
QPushButton#real:hover {background:#ba3026;}
QPushButton#warning:hover {background:#ffefed; border-color:#e5b3ad;}
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#real:disabled,
QComboBox:disabled, QLineEdit:disabled {color:#96969c; background:#f3f3f5; border-color:#e6e6e8;}
QPushButton#nav, QPushButton#utility {
    background:transparent; border:0; border-radius:8px; padding:8px 12px; text-align:left; color:#303035;}
QPushButton#nav:hover, QPushButton#utility:hover {background:#e7e7ea;}
QPushButton#nav:checked {background:#007aff; color:white;}
QPushButton#utility {font-size:13px; color:#4c4c52;}
QPushButton#segment {border:1px solid transparent; padding:2px 12px; border-radius:6px;
    background:transparent; font-size:13px; color:#45454d;}
QPushButton#segment:hover {background:#efeff1;}
QPushButton#segment:checked {background:#fff; border-color:#d9d9dc; color:#1d1d20;}
QPushButton#expand {background:transparent; border:0; padding:4px 1px; text-align:left; color:#26262b;}
QPushButton#expand:hover {color:#0071e3;}
QPushButton#more {font-size:19px; padding:0; border-radius:16px; background:#f2f2f4; border:0;}
QPushButton#more::menu-indicator {image:none; width:0;}
QPushButton#more:hover {background:#e5e5e8;}
QCheckBox {spacing:8px; min-height:22px;}
QCheckBox:disabled, QLabel:disabled {color:#929299;}
QCheckBox::indicator {width:16px; height:16px; border:0; background:transparent;}
QTableWidget {border:1px solid #e5e5e8; border-radius:9px; gridline-color:#efeff2;
    background:white; alternate-background-color:#f8f8fa; selection-background-color:#e1efff;
    selection-color:#0b4c9a; outline:0;}
QTableWidget::item {padding:0 10px;}
QTableWidget::item:selected {background:#e0efff; color:#004eaa;}
QTableWidget::item:focus {border:1px solid #3795f7; padding:0 9px; border-radius:4px;}
QTableWidget QLineEdit {padding:0 8px; border-radius:4px; border:1px solid #007aff; background:white;}
QHeaderView::section {padding:8px 6px; background:#f1f1f3; color:#62626a; border:0;
    border-bottom:1px solid #dedee0; font-size:13px;}
QPlainTextEdit {border:1px solid #e1e1e6; border-radius:8px; background:#fcfcfd; padding:10px;}
QScrollBar:vertical {width:12px; background:transparent; margin:0;}
QScrollBar:horizontal {height:12px; background:transparent; margin:0;}
QScrollBar::handle {background:#c6c6cb; border-radius:4px; margin:2px; min-height:26px; min-width:26px;}
QScrollBar::handle:hover {background:#a9a9ae;}
QScrollBar::add-line, QScrollBar::sub-line {height:0; width:0;}
QScrollBar::add-page, QScrollBar::sub-page {background:transparent;}
"""


def setup_theme(app):
    app.setStyle("Fusion")
    font = G.QFont(ui_family())
    font.setStyleStrategy(G.QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(G.QFont.HintingPreference.PreferVerticalHinting)
    app.setFont(font)
    palette = app.style().standardPalette()
    palette.setColor(G.QPalette.ColorRole.Highlight, G.QColor("#007aff"))
    palette.setColor(G.QPalette.ColorRole.PlaceholderText, G.QColor("#86868b"))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


def label(text, name="muted"):
    widget = W.QLabel(text)
    widget.setObjectName(name)
    widget.setTextFormat(C.Qt.TextFormat.PlainText)
    return widget


def separator(vertical=False):
    line = W.QFrame()
    line.setObjectName("rule")
    if vertical:
        line.setFixedWidth(1)
    else:
        line.setFixedHeight(1)
    return line


class CountBox(W.QSpinBox):
    """Paint the native spin targets consistently under Qt 6 style sheets."""
    def paintEvent(self, event):
        super().paintEvent(event)
        option = W.QStyleOptionSpinBox()
        self.initStyleOption(option)
        painter = G.QPainter(self)
        painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        for control, step, sign in ((W.QStyle.SubControl.SC_SpinBoxUp, self.StepEnabledFlag.StepUpEnabled, -1),
                                    (W.QStyle.SubControl.SC_SpinBoxDown, self.StepEnabledFlag.StepDownEnabled, 1)):
            area = self.style().subControlRect(W.QStyle.ComplexControl.CC_SpinBox, option, control, self)
            shade = "#526988" if self.isEnabled() and option.stepEnabled & step else "#b7c2d3"
            painter.setPen(G.QPen(G.QColor(shade), 1.6, C.Qt.PenStyle.SolidLine,
                                  C.Qt.PenCapStyle.RoundCap, C.Qt.PenJoinStyle.RoundJoin))
            x, y = area.center().x() - 2, area.center().y() - sign * 2
            painter.drawPolyline(G.QPolygonF([
                C.QPointF(x-3.5, y-sign*1.5), C.QPointF(x, y+sign*1.5), C.QPointF(x+3.5, y-sign*1.5)]))


class CheckBox(W.QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        option = W.QStyleOptionButton()
        self.initStyleOption(option)
        area = self.style().subElementRect(W.QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        painter = G.QPainter(self)
        painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        painter.translate(area.topLeft())
        painter.scale(area.width()/16, area.height()/16)
        active = self.isChecked() or self.hasFocus() or self.underMouse()
        color = "#007aff" if active else "#9cacc2"
        if not self.isEnabled():
            color = "#b2bfd2" if self.isChecked() else "#d9e1ed"
        painter.setPen(G.QPen(G.QColor(color), 1.3))
        painter.setBrush(G.QColor(color if self.isChecked() else "#fff" if self.isEnabled() else "#f4f6fa"))
        painter.drawRoundedRect(C.QRectF(0.75, 0.75, 14.5, 14.5), 3.5, 3.5)
        if self.isChecked():
            painter.setPen(G.QPen(G.QColor("#fff"), 1.8, C.Qt.PenStyle.SolidLine,
                                  C.Qt.PenCapStyle.RoundCap, C.Qt.PenJoinStyle.RoundJoin))
            painter.drawPolyline(G.QPolygonF([C.QPointF(4, 8), C.QPointF(7, 11), C.QPointF(12, 5)]))


def icon(kind, color="#516987"):
    """Simple scalable line icons, drawn with Qt without external assets."""
    result = G.QIcon()
    for mode, shade in ((G.QIcon.Mode.Normal, color), (G.QIcon.Mode.Selected, "#2754c8"),
                        (G.QIcon.Mode.Disabled, "#a0aec0")):
        pix = G.QPixmap(72, 72)
        pix.setDevicePixelRatio(3)
        pix.fill(C.Qt.GlobalColor.transparent)
        p = G.QPainter(pix)
        p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        pen = G.QPen(G.QColor(shade), 1.7, C.Qt.PenStyle.SolidLine, C.Qt.PenCapStyle.RoundCap, C.Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)

        def stroke(*points):
            p.drawPolyline(G.QPolygonF([C.QPointF(x, y) for x, y in points]))

        if kind == "logo":
            p.setPen(C.Qt.PenStyle.NoPen)
            gradient = G.QLinearGradient(0, 0, 22, 24)
            gradient.setColorAt(0., G.QColor("#42B9FF"))
            gradient.setColorAt(.6, G.QColor("#067BFB"))
            gradient.setColorAt(1., G.QColor("#525BE5"))
            p.setBrush(gradient)
            p.drawRoundedRect(C.QRectF(0, 0, 24, 24), 6, 6)
            pen.setColor(G.QColor("#ffffff"))
            p.setPen(pen)
            for x, h in ((5, 2), (8.5, 5), (12, 7), (15.5, 4), (19, 1.5)):
                stroke((x, 12-h), (x, 12+h))
        elif kind == "folder":
            stroke((3, 18), (3, 5), (9, 5), (11, 8), (21, 8), (21, 19), (3, 19), (3, 18))
            stroke((3, 11), (21, 11))
        elif kind == "manual":
            p.drawRoundedRect(C.QRectF(5, 3, 14, 18), 2, 2)
            stroke((9, 3), (9, 21))
            stroke((12, 8), (16, 8))
        elif kind == "sheet":
            p.drawRoundedRect(C.QRectF(3, 4, 18, 16), 2, 2)
            stroke((3, 9), (21, 9))
            stroke((3, 14.5), (21, 14.5))
            stroke((10, 9), (10, 20))
        elif kind == "task":
            for y, x in ((5, 15), (12, 8), (19, 13)):
                stroke((3, y), (x-2, y))
                p.drawEllipse(C.QPointF(x, y), 2, 2)
                stroke((x+2, y), (21, y))
        elif kind == "signal":
            stroke((2, 12), (6, 12), (9, 4), (14, 20), (17, 12), (22, 12))
        elif kind == "forward":
            stroke((9, 5), (16, 12), (9, 19))
        elif kind == "down":
            stroke((5, 9), (12, 16), (19, 9))
        elif kind == "play":
            p.setBrush(G.QColor(shade))
            p.drawPolygon(G.QPolygonF([C.QPointF(7, 4), C.QPointF(19, 12), C.QPointF(7, 20)]))
        p.end()
        result.addPixmap(pix, mode)
    return result
