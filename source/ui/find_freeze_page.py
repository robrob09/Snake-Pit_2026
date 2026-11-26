from html import escape

from PyQt5.QtCore import QEvent, QSignalBlocker, QSize, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .game_status import set_game_status


BOSS_LABELS = {
    "idle": "Boss did not act",
    "boss_turn": "Boss's turn",
    "acted": "Boss (сходил)",
    "uncertain": "Boss (мог не сходить)",
    "new_freeze": "Boss сделал новый мороз",
    "released": "Boss (сходил)",
    "jailed": "Boss is jailed",
    "dead": "Boss is dead",
    "left": "Boss left the game",
    "incomplete": "Log incomplete",
}
DEPARTED_LABELS = {"jailed": "Босс посажен.", "dead": "Босс умер.", "left": "Босс вышел из партии."}
ROLE_LABELS = {
    "boss": "Босс",
    "commissioner": "Комиссар",
    "sergeant": "Сержант",
    "doctor": "Врач",
    "maniac": "Маньяк",
    "hooligan": "Хулиган",
    "lawyer": "Адвокат",
    "sheriff": "Шериф",
    "guard": "Телохранитель",
    "ninja": "Ниндзя",
    "samurai": "Самурай",
}
DEPARTURE_REASONS = {
    "death": "умер без свидетельств о присутствии",
    "jail": "был посажен без свидетельств о присутствии",
    "automatic_jail": "был посажен без свидетельств о присутствии",
    "timeout": "вышел по тайм-ауту без свидетельств о присутствии",
    "exit": "вышел без свидетельств о присутствии",
}
STATE_LABELS = {
    "white": "Вне списка кандидатов",
    "possible": "Возможный мороз",
    "eliminated": "Выбывший кандидат",
    "confirmed": "Точный мороз",
}


def _turn_title(turn):
    if turn.kind == "night_result":
        return f"Итог ночи хода {turn.first}"
    if turn.kind == "auto_night":
        return f"Ход {turn.first} (автоночь)"
    if turn.first != turn.last:
        return f"Ходы {turn.first}–{turn.last}"
    return f"Ход {turn.first}"


def _summary(view, players):
    assessment = view.assessment
    confirmed = {player.name for player in (*assessment.confirmed, *assessment.eliminated) if player.confirmed}
    departed = {
        player.name: DEPARTURE_REASONS[player.reason]
        for player in assessment.eliminated if not player.confirmed
    }
    pending = {player.name for player in assessment.possible}
    death_note = "не отписался на момент смерти босса" if view.at_boss_death else ""
    cards = {}
    exact = []
    possible = []
    for name in players:
        if name in confirmed:
            cards[name] = "confirmed", ""
            exact.append(f"[{name}]")
        elif name in pending or name in departed:
            note = departed.get(name, death_note)
            cards[name] = ("eliminated" if name in departed else "possible"), note
            possible.append(f"[{name}] ({note})" if note else f"[{name}]")

    parts = []
    if view.status in DEPARTED_LABELS:
        parts.append(DEPARTED_LABELS[view.status])
    role = ROLE_LABELS.get(assessment.role)
    if role and (exact or possible):
        parts.append(f"{role} в морозе: " + (" или ".join(exact or possible)))
    else:
        if exact:
            heading = "Точный мороз" if len(exact) == 1 else "Точные морозы"
            parts.append(f"{heading}: " + ", ".join(exact))
        if possible:
            if assessment.absence_possible:
                none = "мороз мог не состояться" if view.status == "acted" else "босс мог не сходить"
                possible.insert(0, f"никто ({none})")
            parts.append("Возможные морозы: " + ", ".join(possible))
    if not parts:
        if view.status == "idle":
            parts.append("Босс не сходил, мороза не было.")
        elif view.status == "released":
            parts.append("Мороз снят.")
        elif view.status in {"acted", "uncertain", "incomplete"}:
            parts.append("Недостаточно данных для определения мороза.")
    summary = ". ".join(part.rstrip(".") for part in parts[:-1])
    if parts:
        summary = f"{summary}. {parts[-1]}" if summary else parts[-1]
    return summary, cards


class _TurnPicker(QComboBox):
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


class _PlayerCard(QLabel):
    def __init__(self, name, parent):
        super().__init__(parent)
        self.nickname = name
        self.setObjectName("freezePlayer")
        self.setTextFormat(Qt.PlainText)
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumHeight(self.fontMetrics().height() + 18)
        self.setAccessibleName(name)
        self.set_result("white", "")

    def set_result(self, state, note):
        if self.property("freezeState") != state:
            self.setProperty("freezeState", state)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()
        description = f"{STATE_LABELS[state]}. {note}" if note else STATE_LABELS[state]
        if self.accessibleDescription() != description:
            self.setAccessibleDescription(description)
            self.setToolTip(f"<qt>{escape(self.nickname)}<br>{escape(description)}</qt>")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self.nickname, Qt.ElideRight, max(0, self.width() - 20)))


class FindFreezePage(QWidget):
    def __init__(self, copy_icon):
        super().__init__()
        self.timeline = None
        self._stale = False
        self._cards = {}
        self._columns = 0
        self._build_ui(copy_icon)
        self.set_presence_state({})
        self._render()

    def _build_ui(self, copy_icon):
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        self.in_game_label = QLabel()
        self.in_game_label.setToolTip("HTTP round-trip time to the game server")
        root.addWidget(self.in_game_label)
        frame = QFrame()
        frame.setObjectName("sessionBlock")
        root.addWidget(frame)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        controls = QHBoxLayout()
        controls.setSpacing(14)
        self.turn_picker = _TurnPicker()
        self.turn_picker.setAccessibleName("Ход партии")
        self.turn_picker.setMinimumContentsLength(14)
        self.turn_picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.turn_picker.setPlaceholderText("Ход партии")
        self.turn_picker.setMaxVisibleItems(10)
        self.auto_advance = QCheckBox("Автопереход")
        self.auto_advance.setChecked(True)
        self.auto_advance.setToolTip("Открывать новый ход автоматически")
        controls.addWidget(self.turn_picker)
        controls.addWidget(self.auto_advance)
        controls.addStretch(1)
        layout.addLayout(controls)
        self.turn_picker.activated[int].connect(self._turn_selected)
        self.turn_picker.popup_closed.connect(lambda: QTimer.singleShot(0, self._follow_latest))
        self.auto_advance.toggled.connect(self._follow_latest)

        status_row = QHBoxLayout()
        self.boss_status = QLabel()
        self.boss_status.setObjectName("freezeBossStatus")
        self.stale_label = QLabel("Последний снимок")
        self.stale_label.setObjectName("freezeStale")
        self.stale_label.setToolTip("Обновление лога задерживается")
        status_row.addWidget(self.boss_status)
        status_row.addStretch(1)
        status_row.addWidget(self.stale_label)
        layout.addLayout(status_row)
        self.error_label = QLabel()
        self.error_label.setObjectName("freezeError")
        self.error_label.setTextFormat(Qt.PlainText)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setAccessibleName("Игроки")
        self.cards_host = QWidget()
        self.cards_host.setObjectName("freezeCards")
        self.grid = QGridLayout(self.cards_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(8)
        self.grid.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(self.cards_host)
        self.scroll.viewport().installEventFilter(self)
        layout.addWidget(self.scroll, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.copy_line = QLineEdit()
        self.copy_line.setReadOnly(True)
        self.copy_line.setAccessibleName("Сводка о морозе")
        self.copy_button = QPushButton(QIcon(copy_icon), "")
        self.copy_button.setObjectName("freezeCopy")
        self.copy_button.setIconSize(QSize(20, 20))
        self.copy_button.setToolTip("Скопировать")
        self.copy_button.setAccessibleName("Скопировать сводку")
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(self.copy_line.text()))
        footer.addWidget(self.copy_line, 1)
        footer.addWidget(self.copy_button)
        layout.addLayout(footer)

        self.setStyleSheet("""
            QLabel#freezeBossStatus { font-size: 17px; color: #243447; }
            QLabel#freezeStale { font-size: 14px; color: #825619; }
            QLabel#freezeError { color: #9f2626; }
            QScrollArea, QWidget#freezeCards { background: transparent; }
            QLabel#freezePlayer {
                border: 1px solid #d8e1ed;
                border-radius: 9px;
                background: #ffffff;
                color: #243447;
                padding: 0 9px;
            }
            QLabel#freezePlayer[freezeState="possible"] { background: #e2e8f0; border-color: #c2cddd; }
            QLabel#freezePlayer[freezeState="eliminated"] { background: #fee2e2; border-color: #e8a3a3; }
            QLabel#freezePlayer[freezeState="confirmed"] { background: #dcf5e5; border-color: #95c9a5; }
            QPushButton#freezeCopy { min-width: 32px; min-height: 30px; padding: 2px; }
        """)

    def set_status(self, text, is_error=False):
        self.error_label.setText(text if is_error else "")
        self.error_label.setVisible(bool(text and is_error))

    def set_presence_state(self, state):
        set_game_status(self.in_game_label, state.get("in_game", False), state.get("ping_ms"))

    def set_timeline(self, timeline, *, stale=False):
        if timeline is self.timeline and stale == self._stale:
            return
        previous = self.timeline
        same_game = previous and timeline and previous.game_id == timeline.game_id
        if not same_game:
            self.turn_picker.hidePopup()
            self.scroll.verticalScrollBar().setValue(0)
        self.timeline = timeline
        self._stale = stale
        self._update_turns(same_game)
        players = timeline.players if timeline else ()
        if tuple(self._cards) != players:
            for card in self._cards.values():
                self.grid.removeWidget(card)
                card.hide()
                card.deleteLater()
            self._cards = {name: _PlayerCard(name, self.cards_host) for name in players}
            self._reflow(force=True)
        self._render()

    def _update_turns(self, same_game):
        picker = self.turn_picker
        selected = picker.currentData() if same_game else None
        view = picker.view()
        focused = view.currentIndex().data(Qt.UserRole) if picker.popup_open else None
        scroll = view.verticalScrollBar()
        offset = scroll.value()
        turns = self.timeline.turns if self.timeline else ()
        with QSignalBlocker(picker):
            if not same_game:
                picker.clear()
            # Normal polling extends the last range or appends a new item. If a
            # revised archive changes a boundary, replace only the affected suffix.
            for row, turn in enumerate(turns):
                title = _turn_title(turn)
                if picker.itemData(row) != turn.key:
                    while picker.count() > row:
                        picker.removeItem(picker.count() - 1)
                    picker.addItem(title, turn.key)
                elif picker.itemText(row) != title:
                    picker.setItemText(row, title)
            while picker.count() > len(turns):
                picker.removeItem(picker.count() - 1)
            row = picker.findData(selected) if selected is not None else -1
            if row == -1 and selected is not None:
                kind, number = selected
                row = next((idx for idx, turn in enumerate(turns) if turn.kind == kind and turn.first <= number <= turn.last), -1)
            if row == -1 or self.auto_advance.isChecked() and not picker.popup_open:
                row = len(turns) - 1
            if picker.currentIndex() != row:
                picker.setCurrentIndex(row)
            picker.setEnabled(bool(turns))
        if picker.popup_open:
            focused_row = picker.findData(focused)
            if focused_row >= 0:
                view.setCurrentIndex(picker.model().index(focused_row, 0))
            scroll.setValue(offset)

    def _turn_selected(self, row):
        if row < self.turn_picker.count() - 1:
            self.auto_advance.setChecked(False)
        self._render()

    def _follow_latest(self):
        if self.auto_advance.isChecked() and not self.turn_picker.popup_open:
            self.turn_picker.setCurrentIndex(self.turn_picker.count() - 1)
            self._render()

    def _render(self):
        self.stale_label.setVisible(self._stale)
        if self.timeline is None:
            status, summary, results = "Waiting for game log", "", {}
            bold = False
        else:
            row = self.turn_picker.currentIndex()
            turns = self.timeline.turns
            view = turns[row].view if 0 <= row < len(turns) else self.timeline.current
            bold = bool(self.timeline.night_status and (not turns or row == len(turns) - 1))
            status = BOSS_LABELS[self.timeline.night_status if bold else view.status]
            summary, results = _summary(view, self.timeline.players)
        self.boss_status.setText(status)
        font = self.boss_status.font()
        font.setBold(bold)
        self.boss_status.setFont(font)
        if self.copy_line.text() != summary:
            self.copy_line.setText(summary)
            self.copy_line.setCursorPosition(0)
        self.copy_button.setEnabled(bool(summary))
        for name, card in self._cards.items():
            card.set_result(*results.get(name, ("white", "")))

    def _reflow(self, *, force=False):
        columns = max(1, (self.scroll.viewport().width() + 8) // 158)
        if columns == self._columns and not force:
            return
        while self.grid.count():
            self.grid.takeAt(0)
        for column in range(max(columns, self._columns)):
            self.grid.setColumnStretch(column, int(column < columns))
        self._columns = columns
        for index, card in enumerate(self._cards.values()):
            row, column = divmod(index, columns)
            self.grid.addWidget(card, row, column)
            card.show()

    def eventFilter(self, obj, event):
        if obj is self.scroll.viewport() and event.type() == QEvent.Resize:
            self._reflow()
        return super().eventFilter(obj, event)
