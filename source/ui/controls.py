from PyQt5.QtCore import QEasingCurve, QEvent, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QPainter
from PyQt5.QtWidgets import (
    QApplication, QBoxLayout, QComboBox, QFrame, QScrollArea, QSizePolicy, QStackedWidget, QStyle, QVBoxLayout, QWidget,
)


class PopupComboBox(QComboBox):
    popup_closed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.popup_open = False

    def showPopup(self):
        if self.count():
            self.popup_open = True
            super().showPopup()

    def hidePopup(self):
        was_open = self.popup_open
        self.popup_open = False
        super().hidePopup()
        if was_open:
            self.popup_closed.emit()


class PageStack(QStackedWidget):
    def __init__(self):
        super().__init__()
        self.currentChanged.connect(self.updateGeometry)
        self._fade = _PageFade(self)

    def minimumSizeHint(self):
        page = self.currentWidget()
        return super().minimumSizeHint() if page is None else page.minimumSizeHint()

    def fade_in(self):
        self._fade.stop()
        duration = self.style().styleHint(QStyle.SH_Widget_Animation_Duration)
        if self.isVisible() and duration > 0 and QApplication.isEffectEnabled(Qt.UI_General):
            self._fade.start(min(160, duration))

    def resizeEvent(self, event):
        self._fade.stop()
        super().resizeEvent(event)


class _PageFade(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self._animation = QVariantAnimation(self)
        self._animation.setStartValue(0.2)
        self._animation.setEndValue(0.0)
        self._animation.setEasingCurve(QEasingCurve.OutCubic)
        self._animation.valueChanged.connect(lambda _opacity: self.update())
        self._animation.finished.connect(self.hide)

    def start(self, duration):
        self.setGeometry(self.parentWidget().rect())
        self._animation.setDuration(duration)
        self._animation.start()
        self.raise_()
        self.show()

    def stop(self):
        self._animation.stop()
        self.hide()

    def paintEvent(self, event):
        color = self.window().palette().window().color()
        color.setAlphaF(self._animation.currentValue())
        painter = QPainter(self)
        painter.fillRect(event.rect(), color)


class ResponsiveRow(QWidget):
    def __init__(self, spacing=8):
        super().__init__()
        self.row = QBoxLayout(QBoxLayout.LeftToRight, self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(spacing)
        # Let the parent provide the available width before choosing a direction.
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def horizontal_minimum_width(self):
        items = (self.row.itemAt(index) for index in range(self.row.count()))
        widths = [item.minimumSize().width() for item in items if not item.isEmpty()]
        return sum(widths) + max(0, len(widths) - 1) * self.row.spacing()

    def event(self, event):
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest):
            fits = self.width() >= self.horizontal_minimum_width()
            direction = QBoxLayout.LeftToRight if fits else QBoxLayout.TopToBottom
            if direction != self.row.direction():
                self.row.setDirection(direction)
        return super().event(event)


class _FormBody(QWidget):
    def heightForWidth(self, width):
        # Keep the form at the viewport height while a list can still shrink.
        return self.layout().minimumHeightForWidth(width)


def scrollable_form(page):
    outer = QVBoxLayout(page)
    outer.setContentsMargins(0, 0, 0, 0)
    scroll = QScrollArea()
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    body = _FormBody()
    layout = QVBoxLayout(body)
    scroll.setWidget(body)
    outer.addWidget(scroll)
    return layout


def resize_to_screen(window, width, height):
    screen = (window.parentWidget() or window).screen()
    if screen is not None:
        area = screen.availableGeometry()
        width = min(width, area.width() - 24)
        height = min(height, area.height() - 48)
    window.resize(width, height)
