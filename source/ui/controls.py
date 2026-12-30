import re

from PyQt5.QtCore import QEasingCurve, QEvent, QRegularExpression, QSignalBlocker, QTimer, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QPainter, QRegularExpressionValidator
from PyQt5.QtWidgets import (
    QApplication, QBoxLayout, QComboBox, QFrame, QHBoxLayout, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
    QStackedWidget, QStyle, QVBoxLayout, QWidget,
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
        if event.type() == QEvent.Resize:
            fits = self.width() >= self.horizontal_minimum_width()
            direction = QBoxLayout.LeftToRight if fits else QBoxLayout.TopToBottom
            if direction != self.row.direction():
                self.row.setDirection(direction)
        return super().event(event)


class PartySelector(ResponsiveRow):
    party_selected = pyqtSignal(str)
    invalid_entry = pyqtSignal()
    _LOG_ID = re.compile(r"(?:№\s*|https://(?:www\.)?mafiaonline\.ru/log/)?([1-9][0-9]{0,18})/?", re.I)

    def __init__(self, language, picker_name, *, auto_choice=False, paste_link=False, party_label=None):
        super().__init__()
        self.language = language
        self._picker_name = picker_name
        self._auto_choice = auto_choice
        self._paste_link = paste_link
        self._party_label = party_label
        self._parties = ()
        self._selected = ""
        self._items = ()

        self.picker = PopupComboBox()
        self.picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.picker.setMinimumContentsLength(8)
        self.picker.setMaxVisibleItems(10)
        self.picker.activated[int].connect(self._select_party)
        self.picker.popup_closed.connect(lambda: QTimer.singleShot(0, self._update_picker))
        self.row.addWidget(self.picker)

        form = QHBoxLayout()
        self.field = QLineEdit()
        if not paste_link:
            self.field.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{1,20}"), self.field))
        self.submit = QPushButton("✓")
        self.submit.setObjectName("partyOpenLog")
        self.submit.setFixedWidth(42)
        self.submit.setEnabled(False)
        self.field.textChanged.connect(self._update_submit)
        self.field.returnPressed.connect(self._submit_party)
        self.submit.clicked.connect(self._submit_party)
        form.addWidget(self.field)
        form.addWidget(self.submit)
        self.row.addLayout(form)
        self.language.changed.connect(self._retranslate)
        self._retranslate()

    def _retranslate(self):
        tr = self.language.text
        self.picker.setAccessibleName(tr(self._picker_name))
        party_number = tr("Party number")
        placeholder = tr("Party number or link") if self._paste_link else party_number
        self.field.setPlaceholderText(placeholder)
        self.field.setAccessibleName(party_number)
        minimum_width = self.field.fontMetrics().horizontalAdvance(placeholder) + 24
        if self._paste_link:
            minimum_width = min(minimum_width, 184)
        self.field.setMaximumWidth(max(164, minimum_width))
        self.field.setMinimumWidth(minimum_width)
        self.submit.setAccessibleName(tr("Open log"))
        self.submit.setToolTip(tr("Open log"))
        self._update_picker()

    def present(self, parties, selected):
        self._parties, self._selected = parties, selected
        self._update_picker()

    def reset(self):
        self.picker.hidePopup()
        self.field.clear()
        self.present((), "")

    def _select_party(self, index):
        value = self.picker.itemData(index)
        if value is not None and (value or self._auto_choice):
            if self._auto_choice:
                self.field.setText(value)
            self.party_selected.emit(value)

    def _entered_id(self):
        if self._paste_link:
            match = self._LOG_ID.fullmatch(self.field.text().strip())
            return match[1] if match else ""
        return self.field.text().lstrip("0") if self.field.hasAcceptableInput() else ""

    def _update_submit(self):
        self.submit.setEnabled(bool(self.field.text().strip() if self._paste_link else self._entered_id()))

    def _submit_party(self):
        if game_id := self._entered_id():
            self.field.setText(game_id if self._auto_choice else "")
            self.party_selected.emit(game_id)
        elif self._paste_link and self.field.text().strip():
            self.invalid_entry.emit()

    def _update_picker(self):
        if self.picker.popup_open:
            return
        vip = " " + self.language.text("VIP")
        items = [(self.language.text("Automatic selection"), "")] if self._auto_choice else []
        for party in self._parties:
            label = self._party_label(party) if self._party_label else f"№{party.game_id}{vip if party.vip else ''}"
            items.append((label, party.game_id))
        if self._selected and all(value != self._selected for _, value in items):
            items.append((f"№{self._selected}", self._selected))
        with QSignalBlocker(self.picker):
            if items != self._items:
                self.picker.clear()
                for text, value in items:
                    self.picker.addItem(text, value)
                self._items = items
            self.picker.setCurrentIndex(self.picker.findData(self._selected))
            self.picker.setEnabled(bool(items))


class _FormBody(QWidget):
    def heightForWidth(self, width):
        # Keep the form at the viewport height while a list can still shrink.
        return self.layout().minimumHeightForWidth(width)


def scrollable_form(page, *, compact=False):
    outer = QVBoxLayout(page)
    outer.setContentsMargins(0, 0, 0, 0)
    scroll = QScrollArea()
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    if compact:
        # Reserve a stable gutter so showing the scrollbar cannot change the
        # available width and repeatedly reflow the form.
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
    body = _FormBody()
    if compact:
        body.setMaximumWidth(760)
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
