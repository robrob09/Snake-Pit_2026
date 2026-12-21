from PyQt5.QtCore import QPointF, QRectF, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from core.messages import Message
from .controls import scrollable_form
from .language import MODE_NAMES, MessageLabel


_DESCRIPTIONS = {
    "prefire": "Vote for a target or a queue.",
    "finishoff": "Time a vote for late in the day.",
    "antiafk": "Send messages on a timer.",
    "antifreeze": "Repeat a single message.",
    "findfreeze": "Freeze candidates and turn history.",
    "calc": "Track lives in Twilight Alley.",
    "livelog": "Party messages, lives and freeze.",
}
_GROUPS = (
    ("Game modes", ("prefire", "finishoff", "antiafk", "antifreeze")),
    ("Game analysis", ("findfreeze", "calc", "livelog")),
)


class _ModeIcon(QWidget):
    def __init__(self, mode, analysis):
        super().__init__()
        self.mode = mode
        self.ink = QColor("#14665e" if analysis else "#245da5")
        self.fill = QColor("#e8f5f2" if analysis else "#eaf2fe")
        self.setFixedSize(34, 34)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self.fill)
        painter.drawRoundedRect(QRectF(0, 0, 34, 34), 8, 8)
        painter.translate(5, 5)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(self.ink, 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        if self.mode == "prefire":
            painter.drawEllipse(QRectF(4, 4, 16, 16))
            painter.drawEllipse(QRectF(10, 10, 4, 4))
            for x1, y1, x2, y2 in ((12, 2, 12, 6), (12, 18, 12, 22), (2, 12, 6, 12), (18, 12, 22, 12)):
                painter.drawLine(x1, y1, x2, y2)
        elif self.mode == "finishoff":
            painter.drawEllipse(QRectF(3, 3, 18, 18))
            painter.drawLine(12, 7, 12, 12)
            painter.drawLine(12, 12, 16, 14)
        elif self.mode == "antiafk":
            painter.drawRoundedRect(QRectF(3, 4, 18, 13), 3, 3)
            painter.drawPolyline(QPointF(7, 17), QPointF(7, 21), QPointF(11, 17))
            painter.drawLine(7, 9, 17, 9)
            painter.drawLine(7, 12, 14, 12)
        elif self.mode == "antifreeze":
            painter.drawLine(12, 3, 12, 21)
            painter.drawLine(4, 7, 20, 17)
            painter.drawLine(4, 17, 20, 7)
            painter.drawPolyline(QPointF(9, 5), QPointF(12, 8), QPointF(15, 5))
            painter.drawPolyline(QPointF(9, 19), QPointF(12, 16), QPointF(15, 19))
        elif self.mode == "findfreeze":
            painter.drawEllipse(QRectF(3, 3, 13, 13))
            painter.drawLine(14, 14, 21, 21)
        elif self.mode == "calc":
            painter.drawRoundedRect(QRectF(5, 2, 14, 20), 2, 2)
            painter.drawLine(8, 7, 16, 7)
            for y in (12, 16):
                for x in (9, 15):
                    painter.drawPoint(x, y)
        elif self.mode == "livelog":
            painter.drawRoundedRect(QRectF(3, 3, 18, 18), 3, 3)
            for y in (8, 12, 16):
                painter.drawPoint(7, y)
                painter.drawLine(11, y, 17, y)


class _ModeCard(QPushButton):
    def __init__(self, mode, analysis):
        super().__init__()
        self.setObjectName("modeCard")
        self.setProperty("analysis", analysis)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)
        icon = _ModeIcon(mode, analysis)
        layout.addWidget(icon, alignment=Qt.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.title = QLabel()
        self.title.setObjectName("modeCardTitle")
        self.title.setWordWrap(True)
        self.description = QLabel()
        self.description.setObjectName("modeCardDescription")
        self.description.setWordWrap(True)
        text.addWidget(self.title)
        text.addWidget(self.description)
        text.addStretch()
        layout.addLayout(text, 1)
        self.chevron = QLabel("›")
        self.chevron.setObjectName("modeCardChevron")
        layout.addWidget(self.chevron, alignment=Qt.AlignVCenter)
        for child in (icon, self.title, self.description, self.chevron):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)

    def set_caption(self, title, description):
        self.title.setText(title)
        self.description.setText(description)
        self.setAccessibleName(title)
        self.setAccessibleDescription(description)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
        else:
            super().keyPressEvent(event)


class ModePickerPage(QWidget):
    mode_selected = pyqtSignal(str)

    def __init__(self, language):
        super().__init__()
        self.language = language
        self.buttons = {}
        self._selected_button = None
        self._sections = []
        self._columns = 0

        outer = scrollable_form(self)
        self._scroll = self.findChild(QScrollArea)
        self._scroll.setObjectName("modePickerScroll")
        self._scroll.viewport().setObjectName("modePickerViewport")
        self._scroll.widget().setObjectName("modePickerBody")
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self._scroll_to_focus)
        outer.setContentsMargins(20, 16, 20, 16)
        contents = QWidget()
        contents.setMaximumWidth(752)
        centre = QHBoxLayout()
        centre.addStretch()
        # Let the row fill the viewport, with the cards using their natural height.
        centre.addWidget(contents, 100, Qt.AlignTop)
        centre.addStretch()
        outer.addLayout(centre, 1)

        layout = QVBoxLayout(contents)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.heading = QLabel()
        self.heading.setObjectName("modePickerHeading")
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)
        self.notice = MessageLabel(language)
        self.notice.setObjectName("modePickerNotice")
        self.notice.setWordWrap(True)
        self.notice.hide()
        layout.addWidget(self.notice)

        for index, (caption, modes) in enumerate(_GROUPS):
            heading = QLabel()
            heading.setObjectName("modePickerGroup")
            section = QVBoxLayout()
            section.setSpacing(6)
            section.addWidget(heading)
            grid = QGridLayout()
            grid.setSpacing(8)
            section.addLayout(grid)
            layout.addLayout(section)
            self._sections.append((caption, heading, grid, modes))
            for mode in modes:
                button = _ModeCard(mode, analysis=index == 1)
                button.clicked.connect(lambda _checked, key=mode: self.mode_selected.emit(key))
                self.buttons[mode] = button

        self.setStyleSheet("""
            QScrollArea#modePickerScroll, QWidget#modePickerViewport, QWidget#modePickerBody {
                background: #eef2f7;
            }
            QLabel#modePickerHeading { color: #17283e; font-size: 24px; font-weight: 700; }
            QLabel#modePickerGroup { color: #3e526c; font-size: 13px; font-weight: 600; }
            QLabel#modePickerNotice {
                background: #e5eefb; color: #244570; border-radius: 8px; padding: 8px 12px;
            }
            QPushButton#modeCard {
                background: #ffffff; border: 1px solid #d6e0ed; border-radius: 8px; min-height: 54px; padding: 0;
            }
            QPushButton#modeCard:hover { background: #f7faff; border-color: #9ebae0; }
            QPushButton#modeCard[analysis="true"]:hover { background: #f3fbfa; border-color: #91bfb8; }
            QPushButton#modeCard:checked { background: #e8f1ff; border-color: #628ec5; }
            QPushButton#modeCard[analysis="true"]:checked { background: #e3f3ef; border-color: #548e85; }
            QPushButton#modeCard:pressed, QPushButton#modeCard[analysis="true"]:pressed { background: #eaf2fa; }
            QPushButton#modeCard:focus, QPushButton#modeCard[analysis="true"]:focus { border: 2px solid #2365bd; }
            QLabel#modeCardTitle { color: #17283e; font-size: 15px; font-weight: 600; }
            QLabel#modeCardDescription { color: #445973; font-size: 13px; }
            QLabel#modeCardChevron { color: #526e90; font-size: 20px; }
        """)
        self._set_columns(2)
        self.language.changed.connect(self._retranslate)
        self._retranslate()

    def _retranslate(self):
        tr = self.language.text
        self.heading.setText(tr("Choose a mode"))
        for caption, heading, _, _ in self._sections:
            heading.setText(tr(caption))
        for mode, button in self.buttons.items():
            button.set_caption(tr(MODE_NAMES[mode]), tr(_DESCRIPTIONS[mode]))

    def _set_columns(self, columns):
        if columns == self._columns:
            return
        self._columns = columns
        for _, _, grid, modes in self._sections:
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, int(columns == 2))
            for index, mode in enumerate(modes):
                button = self.buttons[mode]
                grid.removeWidget(button)
                grid.addWidget(button, index // columns, index % columns)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        self._set_columns(2 if width >= 610 else 1)

    def select_mode(self, mode):
        button = self.buttons.get(mode)
        if self._selected_button is not None and self._selected_button is not button:
            self._selected_button.setChecked(False)
        self._selected_button = button
        if button is not None:
            button.setChecked(True)

    def focus_selected(self):
        button = self._selected_button or next(iter(self.buttons.values()))
        button.setFocus(Qt.OtherFocusReason)
        # A newly shown transfer notice can move the cards during layout.
        self._scroll_timer.start(0)

    def _scroll_to_focus(self):
        button = self.focusWidget()
        if self.isVisible() and button in self.buttons.values():
            self._scroll.ensureWidgetVisible(button)

    def set_transferred_mode(self, mode):
        message = Message(
            "Closed {mode} here after switching modes in another window.", mode=Message(MODE_NAMES[mode]),
        ) if mode else ""
        self.notice.set_message(message)
        self.notice.setVisible(bool(mode))
