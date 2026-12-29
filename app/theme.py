"""Visual defaults for the operator console process only."""

from qt_compat import C, G, W

from monitor_ui import BLUE, lab_art, lab_icon, ui_family


STYLE = """
QWidget {font-size:14px; color:#263439; selection-color:white; selection-background-color:#076f86;}
QMainWindow, QWidget#canvas, QWidget#paper, QScrollArea, QScrollArea > QWidget > QWidget {background:#ffffff;}
QDialog, QMessageBox {background:#fff;}
QFrame#batchBanner {background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #e8f7fa,stop:1 #f4fbfc);
    border:1px solid #bfe4ec; border-radius:13px;}
QFrame#safety {background:#fff9f5; border:1px solid #eccfbc; border-radius:11px;}
QFrame#notice {background:#fff8ed; border:1px solid #f1d6ad; border-radius:10px;}
QFrame#notice QLabel {color:#884512;}
QFrame#details {background:#f5f9fa; border:1px solid #dde8eb; border-radius:10px;}
QLabel#batchTitle {font-size:18px; font-weight:600; color:#183941;}
QLabel#metric {font-size:16px; font-weight:600; color:#144754;}
QLabel#minor {font-size:12px; color:#52686f;}
QLabel#formTitle {font-size:15px; font-weight:600; color:#24393f;}
QLabel#formCaption {font-size:13px; color:#49616a;}
QLabel#tile {background:#fff; border:1px solid #bfe5ee; border-radius:11px;}
QLabel#statusText {font-size:13px; color:#06677b;}
QComboBox#demoMode {font-size:13px; font-weight:600; color:#00647a; background:#e6f7fa; border-color:#b0dfe9;}
QComboBox#realMode {font-size:13px; font-weight:600; color:#a6382e; background:#fff0ed; border-color:#e8b6ad;}
QWidget#dense QLineEdit, QWidget#dense QComboBox, QWidget#dense QSpinBox {min-height:19px; padding-top:4px;
    padding-bottom:4px; font-size:13px;}
QWidget#dense QCheckBox, QWidget#dense QPushButton {font-size:13px;}
QWidget#dense QLabel#formTitle {font-size:14px;}
QWidget#dense QLabel#formCaption {font-size:12px;}
QWidget#dense QLabel#batchTitle {font-size:16px;}
QWidget#dense QLabel#metric {font-size:14px;}
QWidget#dense QLabel#title {font-size:21px;}
QWidget#dense QPushButton#primary, QWidget#dense QPushButton#real {min-height:20px; padding:5px 14px;}
QWidget#dense QPushButton#quiet {padding:3px 5px;}
QFrame#sidebar {background:#f1f5f6; border:0; border-right:1px solid #dce5e8;}
QLabel#brand {font-size:17px; font-weight:600; color:#253238;}
QLabel#sideTitle {font-size:12px; color:#5f7076; padding:0 10px;}
QLabel#title {font-size:25px; font-weight:600; color:#1f3036;}
QLabel#section {font-size:16px; font-weight:600; color:#22343a;}
QLabel#summary, QLabel#muted, QLabel#status {font-size:13px; color:#566b73;}
QLabel#caption {font-size:12px; color:#526870;}
QLabel#status {padding:7px 18px; color:#334b53; background:#f5f8f9;}
QLabel#attention {font-size:13px; color:#995017;}
QFrame#rule {background:#dde6e9; border:none;}
QFrame#card {background:#ffffff; border:1px solid #d9e4e8; border-radius:12px;}
QFrame#switcher {background:#ecf1f3; border:1px solid #e6edef; border-radius:8px;}
QPushButton, QComboBox, QLineEdit, QSpinBox {
    background:#fff; border:1px solid #cbd8dd; border-radius:7px; min-height:20px; padding:5px 10px;}
QComboBox {padding-right:24px;}
QComboBox::drop-down {width:22px; border:0;}
QComboBox::down-arrow {image:none;}
QSpinBox {padding-right:26px;}
QSpinBox::up-button, QSpinBox::down-button {subcontrol-origin:border; border:0; width:26px; background:transparent;}
QSpinBox::up-button {subcontrol-position:top right;}
QSpinBox::down-button {subcontrol-position:bottom right;}
QSpinBox::up-arrow, QSpinBox::down-arrow {image:none;}
QComboBox QAbstractItemView, QMenu {background:#ffffff; outline:0; border:1px solid #d6e1e6; padding:5px;}
QComboBox QAbstractItemView::item, QMenu::item {min-height:26px; padding:5px 16px; border-radius:5px;}
QMenu::item:disabled {color:#a4a4ac;}
QMenu::item:selected, QComboBox QAbstractItemView::item:selected {background:#076f86; color:white;}
QMenu::separator {height:1px; margin:5px 8px; background:#dde6e9;}
QPushButton {padding:5px 13px; color:#263a41;}
QPushButton#quiet {background:transparent; border-color:transparent; color:#006b82; padding:5px 8px;}
QPushButton#warning {color:#bd3026;}
QPushButton:hover, QComboBox:hover {background:#f4fafb; border-color:#91bac6;}
QPushButton:pressed {background:#e1f1f4;}
QPushButton#quiet:hover {background:#e5f6f9;}
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus {border-color:#2998b1;}
QPushButton#primary, QPushButton#real {background:#076f86; color:white; border:1px solid #05687d;
    min-height:22px; padding:6px 18px; border-radius:8px;}
QPushButton#primary:hover {background:#005e73; border-color:#005e73;}
QPushButton#primary:pressed {background:#004d60;}
QPushButton#real {background:#d23a30; border-color:#b8352b;}
QPushButton#real:hover {background:#ba3026;}
QPushButton#warning:hover {background:#ffefed; border-color:#e5b3ad;}
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#real:disabled,
QComboBox:disabled, QLineEdit:disabled {color:#96969c; background:#f1f5f6; border-color:#e6e6e8;}
QPushButton#nav, QPushButton#utility {
    background:transparent; border:0; border-radius:8px; padding:8px 12px; text-align:left; color:#35474e;}
QPushButton#nav:hover, QPushButton#utility:hover {background:#e3edef;}
QPushButton#nav:checked {background:#d4eff5; color:#035a6e; font-weight:600;}
QPushButton#utility {font-size:13px; color:#405860;}
QPushButton#segment {border:1px solid transparent; padding:2px 12px; border-radius:6px;
    background:transparent; font-size:13px; color:#495f67;}
QPushButton#segment:hover {background:#efeff1;}
QPushButton#segment:checked {background:#fff; border-color:#d9d9dc; color:#075c70;}
QPushButton#expand {background:transparent; border:0; padding:4px 1px; text-align:left; color:#2e434b;}
QPushButton#expand:hover {color:#006c82;}
QPushButton#more {font-size:19px; padding:0; border-radius:16px; background:#f2f2f4; border:0;}
QPushButton#more::menu-indicator {image:none; width:0;}
QPushButton#more:hover {background:#d8e3e7;}
QCheckBox {spacing:8px; min-height:22px;}
QCheckBox:disabled, QLabel:disabled {color:#929299;}
QCheckBox::indicator {width:16px; height:16px; border:0; background:transparent;}
QTableWidget {border:1px solid #d8e3e7; border-radius:9px; gridline-color:#e6edef;
    background:white; alternate-background-color:#f7fafb; selection-background-color:#def3f7;
    selection-color:#075c70; outline:0;}
QTableWidget::item {padding:0 10px;}
QTableWidget::item:selected {background:#def3f7; color:#07596b;}
QTableWidget::item:focus {border:1px solid #36a5be; padding:0 9px; border-radius:4px;}
QTableWidget QLineEdit {padding:0 8px; border-radius:4px; border:1px solid #076f86; background:white;}
QHeaderView::section {padding:8px 6px; background:#f2f6f7; color:#4e636c; border:0;
    border-bottom:1px solid #d9e3e7; font-size:13px;}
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
    palette.setColor(G.QPalette.ColorRole.Highlight, G.QColor("#076f86"))
    palette.setColor(G.QPalette.ColorRole.PlaceholderText, G.QColor("#78878e"))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)
    app.setWindowIcon(lab_icon())


def restyle(widget, name):
    if widget.objectName() == name:
        return
    widget.setObjectName(name)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class LabSignature(W.QWidget):
    """Show the complete name on the expanded rail; use the same mark when compact."""
    def __init__(self):
        super().__init__()
        self.setFixedHeight(110)
        self.setAccessibleName("人类嗅觉实验室 · Human Olfaction Laboratory · IPCAS")
        self.setToolTip(self.accessibleName())

    def paintEvent(self, event):
        p = G.QPainter(self)
        p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        p.setRenderHint(G.QPainter.RenderHint.SmoothPixmapTransform)
        if self.width() < 100 or lab_art().isNull():
            lab_icon().paint(p, C.QRect((self.width()-34)//2, 0, 34, 34))
            return
        p.setPen(G.QPen(G.QColor("#e0e9ec"), 1))
        p.setBrush(G.QColor("white"))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 10, 10)
        # The supplied square has generous blank space above and below the logo.
        art = C.QRect(33, 322, 1942, 1356)
        size = art.size().scaled(self.width()-14, self.height()-10, C.Qt.AspectRatioMode.KeepAspectRatio)
        dest = C.QRect(C.QPoint(), size)
        dest.moveCenter(self.rect().center())
        # Qt's single-pass paint scaling can lose thin strokes at sidebar size.
        # Cache one high-quality rendering at this monitor's pixel density.
        pixels = size * self.devicePixelRatioF()
        if getattr(self, "_pixel_size", None) != pixels:
            self._preview = lab_art().copy(art).scaled(
                pixels, C.Qt.AspectRatioMode.KeepAspectRatio, C.Qt.TransformationMode.SmoothTransformation)
            self._pixel_size = pixels
        p.drawPixmap(dest, self._preview)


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
    """Paint the native spin targets consistently under Qt style sheets."""
    def paintEvent(self, event):
        super().paintEvent(event)
        option = W.QStyleOptionSpinBox()
        self.initStyleOption(option)
        painter = G.QPainter(self)
        painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        for control, step, sign in ((W.QStyle.SubControl.SC_SpinBoxUp, self.StepEnabledFlag.StepUpEnabled, -1),
                                    (W.QStyle.SubControl.SC_SpinBoxDown, self.StepEnabledFlag.StepDownEnabled, 1)):
            area = self.style().subControlRect(W.QStyle.ComplexControl.CC_SpinBox, option, control, self)
            shade = "#56727c" if self.isEnabled() and option.stepEnabled & step else "#b7c2d3"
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
        color = "#076f86" if active else "#97adb5"
        if not self.isEnabled():
            color = "#b2bfd2" if self.isChecked() else "#d9e1ed"
        painter.setPen(G.QPen(G.QColor(color), 1.3))
        painter.setBrush(G.QColor(color if self.isChecked() else "#fff" if self.isEnabled() else "#f4f6fa"))
        painter.drawRoundedRect(C.QRectF(0.75, 0.75, 14.5, 14.5), 3.5, 3.5)
        if self.isChecked():
            painter.setPen(G.QPen(G.QColor("#fff"), 1.8, C.Qt.PenStyle.SolidLine,
                                  C.Qt.PenCapStyle.RoundCap, C.Qt.PenJoinStyle.RoundJoin))
            painter.drawPolyline(G.QPolygonF([C.QPointF(4, 8), C.QPointF(7, 11), C.QPointF(12, 5)]))


def icon(kind, color="#516b73"):
    """Qt line icons and the bundled laboratory mark."""
    if kind == "logo":
        return lab_icon()
    result = G.QIcon()
    for mode, shade in ((G.QIcon.Mode.Normal, color), (G.QIcon.Mode.Selected, "#065e70"),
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

        if kind == "box":
            stroke((12, 2), (21, 7), (21, 17), (12, 22), (3, 17), (3, 7), (12, 2))
            stroke((3, 7), (12, 12), (21, 7))
            stroke((12, 12), (12, 22))
            stroke((7.5, 4.5), (16.5, 9.5), (16.5, 13))
        elif kind == "lock":
            p.drawRoundedRect(C.QRectF(5, 10, 14, 11), 2, 2)
            p.drawArc(C.QRectF(8, 3, 8, 10), 0, 180*16)
            stroke((8, 8), (8, 10))
            stroke((16, 8), (16, 10))
        elif kind == "info":
            p.drawEllipse(C.QPointF(12, 12), 9, 9)
            stroke((12, 11), (12, 16))
            stroke((12, 7.5), (12, 8))
        elif kind == "stats":
            for x, height in ((4, 7), (9, 15), (14, 11), (19, 17)):
                stroke((x, 20), (x, 20-height))
        elif kind == "sync":
            stroke((3, 10), (3, 7), (20, 7), (16, 3))
            stroke((21, 14), (21, 17), (4, 17), (8, 21))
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
