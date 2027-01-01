"""Main-thread Qt splash for the console only. Never imported by the trial runner."""
from concurrent.futures import ThreadPoolExecutor
import os
from queue import Empty, SimpleQueue
from time import perf_counter

from qt_compat import C, G, W, enable_high_dpi, font_families
from desktop_entry import icon_image, try_launcher
from launch_art import DURATION, R, dot, draw_logo, ramp


class Cancelled(Exception):
    """The operator closed the splash. Finish any file replacement before exiting."""


def reduced_motion():
    # An explicit local option also works on lab PCs with Windows effects off.
    return os.environ.get("ODOR_REDUCED_MOTION") == "1"


def _text(p, box, family, size, color, title, *, bold=False, right=False):
    font = G.QFont(family)
    font.setPixelSize(size)
    if bold:
        font.setWeight(G.QFont.Weight.DemiBold)
    p.setFont(font)
    p.setPen(G.QColor(color))
    align = C.Qt.AlignmentFlag
    p.drawText(box, align.AlignVCenter | (align.AlignRight if right else align.AlignLeft), title)


class Opening(W.QWidget):
    """A logo performance and a separate, honest description of the current work."""

    WIDTH, HEIGHT, MARGIN = 572, 398, 18

    def __init__(self, root):
        flags = C.Qt.WindowType
        super().__init__(None, flags.Window | flags.FramelessWindowHint | flags.NoDropShadowWindowHint)
        self.root = root
        self.setObjectName("odorOpening")
        self.setWindowTitle("气味评分实验")
        self.setAccessibleName("气味评分实验启动中。点击或按空格跳过动画。")
        self.setAttribute(C.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowIcon(G.QIcon(G.QPixmap.fromImage(icon_image(128))))
        self.setMouseTracking(True)
        self._pointer_moved = False
        available = font_families()
        self.family = next((f for f in ("PingFang SC", "Microsoft YaHei UI", "Microsoft YaHei",
                                        "微软雅黑", "Noto Sans CJK SC", "SimHei") if f in available),
                           self.font().family())
        self.version = self._version()
        self.status = "正在启动"
        self.cancelled = False
        self.still = reduced_motion()
        self.skipped = self.still
        self.elapsed = 0.
        self._background = None
        self._scale = 1.
        screen = W.QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self._scale = max(.1, min(1., area.width() / (self.WIDTH + 2 * self.MARGIN),
                                     area.height() / (self.HEIGHT + 2 * self.MARGIN)))
        self.setFixedSize(int((self.WIDTH + 2 * self.MARGIN) * self._scale),
                          int((self.HEIGHT + 2 * self.MARGIN) * self._scale))
        if screen is not None:
            self.move(area.center() - self.rect().center())

    def _version(self):
        try:
            return "v" + (self.root / "VERSION").read_text(encoding="utf-8-sig").strip()
        except OSError:
            return ""

    def skip(self):
        self.skipped = True
        self.update()

    def mouseMoveEvent(self, event):
        self._pointer_moved = True
        super().mouseMoveEvent(event)

    def keyPressEvent(self, event):
        key = C.Qt.Key
        if event.key() in (key.Key_Return, key.Key_Enter, key.Key_Space, key.Key_Escape):
            self.skip()
            event.accept()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == C.Qt.MouseButton.LeftButton:
            self.skip()
            event.accept()
        else:
            super().mousePressEvent(event)

    def closeEvent(self, event):
        self.cancelled = True
        self.skip()
        event.accept()

    def _paper(self, density):
        pixmap = G.QPixmap(round(self.width() * density), round(self.height() * density))
        pixmap.setDevicePixelRatio(density)
        pixmap.fill(C.Qt.GlobalColor.transparent)
        p = G.QPainter(pixmap)
        try:
            p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
            p.scale(self._scale, self._scale)
            p.translate(self.MARGIN, self.MARGIN)
            rect = R(.5, .5, self.WIDTH - 1, self.HEIGHT - 1)
            p.setPen(C.Qt.PenStyle.NoPen)
            for i in range(14, 0, -1):
                p.setBrush(G.QColor(19, 46, 53, round(6 * (1 - i / 15) + 1)))
                p.drawRoundedRect(rect.adjusted(-i, 4-i, i, 4+i), 22+i, 22+i)
            p.setPen(G.QPen(G.QColor("#DBE6EA"), 1))
            p.setBrush(G.QColor("white"))
            p.drawRoundedRect(rect, 22, 22)
            p.setPen(G.QPen(G.QColor("#E4ECEF"), 1))
            p.drawLine(C.QPointF(28, 338.5), C.QPointF(self.WIDTH-28, 338.5))
        finally:
            p.end()
        return pixmap

    def paintEvent(self, event):
        density = self.devicePixelRatioF()
        if self._background is None or self._background.devicePixelRatioF() != density:
            self._background = self._paper(density)
        p = G.QPainter(self)
        try:
            p.drawPixmap(0, 0, self._background)
            p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
            p.setRenderHint(G.QPainter.RenderHint.TextAntialiasing)
            p.scale(self._scale, self._scale)
            p.translate(self.MARGIN, self.MARGIN)
            t = DURATION if self.skipped else min(DURATION, self.elapsed)
            p.setOpacity(.62 + .38 * ramp(t, 0, .17))
            draw_logo(p, R(82, 31, 408, 276), t)
            p.setOpacity(1.)
            if self._pointer_moved and self.underMouse() and t < DURATION:
                _text(p, R(474, 12, 75, 24), self.family, 12, "#5D7A85", "点击跳过", right=True)
            _text(p, R(29, 339, 115, 58), self.family, 15, "#273E46", "气味评分实验", bold=True)
            _text(p, R(135, 340, 135, 57), self.family, 12, "#647C85", self.version)
            _text(p, R(250, 339, 256, 58), self.family, 13, "#44646C", self.status, right=True)
            for i in range(3):
                phase = (self.elapsed * .85 - .14 * i) % 1
                pulse = .72 if self.still else .5 + .5 * ramp(1 - abs(phase * 2 - 1))
                p.setOpacity(pulse)
                dot(p, 519 + i * 10, 368, 1.9 + pulse, "#209AB8")
        finally:
            p.end()

    def during(self, check):
        """Wait responsively for the updater, with a skippable 2.68 s animation."""
        messages = SimpleQueue()

        def background():
            changed = check(messages.put)
            messages.put("正在准备控制台")
            try_launcher(self.root)
            return changed

        loop = C.QEventLoop()
        timer = C.QTimer()
        timer.setTimerType(C.Qt.TimerType.PreciseTimer)
        self.show()
        self.repaint()
        start = perf_counter()
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="odor-start") as pool:
            future = pool.submit(background)

            def tick():
                self.elapsed = perf_counter() - start
                try:
                    while True:
                        self.status = messages.get_nowait()
                except Empty:
                    pass
                if future.done():
                    self.status = "正在打开控制台"
                    if self.skipped or self.elapsed >= DURATION:
                        loop.quit()
                self.update()

            timer.timeout.connect(tick)
            timer.start(32 if self.still else 16)
            try:
                loop.exec()
            finally:
                timer.stop()
            result = future.result()
        if self.cancelled:
            raise Cancelled()
        self.version = self._version()
        self.repaint()
        return result


def _application(root):
    enable_high_dpi()
    app = W.QApplication.instance() or W.QApplication([])
    app.setApplicationDisplayName("气味评分实验")
    app.setQuitOnLastWindowClosed(False)
    app.opening = Opening(root)
    app.setWindowIcon(app.opening.windowIcon())
    return app


def start(root, main):
    from auto_update import launch
    app = _application(root)
    try:
        result = launch(root, True, main, prepare=app.opening.during)
        if result and getattr(app, "opening", None) is not None:
            app.opening.hide()
            W.QMessageBox.warning(None, "暂时无法启动", "请等更新结束，检查材料和配置后再试。可运行 02 环境检查。")
        return result
    except Cancelled:
        return 0
    finally:
        if getattr(app, "opening", None) is not None:
            app.opening.hide()


def show_console(root):
    # A v5.9.4 launcher can hand off directly to the new main after updating.
    # In that case prepare the visual entry once, without another update.
    app = W.QApplication.instance()
    if app is None:
        app = _application(root)
        try:
            app.opening.during(lambda notify: False)
        except Cancelled:
            return 0
    from workbench import main
    return main()
