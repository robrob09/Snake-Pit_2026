from html import escape

from PyQt5.QtCore import QEvent, QSignalBlocker, QSize, QTimer, Qt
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

from core.messages import Message

from .controls import PopupComboBox
from .game_status import ROLE_NAMES, set_game_status
from .language import Language, MessageLabel


BOSS_LABELS = {
    "idle": "Boss did not act",
    "boss_turn": "Boss’s turn",
    "acted": "Boss acted",
    "uncertain": "Boss may not have acted",
    "new_freeze": "Boss froze a new player",
    "released": "Boss acted",
    "jailed": "Boss is jailed",
    "dead": "Boss is dead",
    "left": "Boss left the party",
    "incomplete": "Log incomplete",
}
DEPARTURE_REASONS = {
    "death": "Died before confirming activity",
    "jail": "Jailed before confirming activity",
    "automatic_jail": "Jailed before confirming activity",
    "timeout": "Timed out before confirming activity",
    "exit": "Left before confirming activity",
}
STATE_LABELS = {
    "white": "Outside the candidate list",
    "possible": "Possibly frozen",
    "eliminated": "Departed candidate",
    "confirmed": "Confirmed freeze",
}


def _turn_title(turn, tr):
    if turn.kind == "night_result":
        return tr("Night result for turn {turn}", turn=turn.first)
    if turn.kind == "auto_night":
        return tr("Turn {turn} (automatic night)", turn=turn.first)
    if turn.first != turn.last:
        return tr("Turns {first}–{last}", first=turn.first, last=turn.last)
    return tr("Turn {turn}", turn=turn.first)


def _turn_row(turns, key):
    if key is None:
        return -1
    kind, number = key
    fallback = -1
    for index, turn in enumerate(turns):
        if turn.first <= number <= turn.last:
            if turn.kind == kind:
                return index
            if fallback == -1:
                fallback = index
    return fallback


def _summary(view, players, tr):
    assessment = view.assessment
    confirmed = {player.name for player in (*assessment.confirmed, *assessment.eliminated) if player.confirmed}
    departed = {
        player.name: tr(DEPARTURE_REASONS[player.reason])
        for player in assessment.eliminated if not player.confirmed
    }
    pending = {player.name for player in assessment.possible}
    death_note = tr("No activity by the time the boss died") if view.at_boss_death else ""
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
            possible.append(f"[{name}] ({note.lower()})" if note else f"[{name}]")

    parts = []
    if view.status in ("jailed", "dead", "left"):
        parts.append(tr(BOSS_LABELS[view.status]) + ".")
    role = ROLE_NAMES.get(assessment.role)
    if role and (exact or possible):
        parts.append(tr("{role} is frozen", role=tr(role)) + ": " + tr(" or ").join(exact or possible))
    else:
        if exact:
            heading = tr("Confirmed freeze" if len(exact) == 1 else "Confirmed freezes")
            parts.append(f"{heading}: " + ", ".join(exact))
        if possible:
            if assessment.absence_possible:
                none = "nobody (the freeze may have failed)" if view.status == "acted" else "nobody (the boss may not have acted)"
                possible.insert(0, tr(none))
            parts.append(tr("Possible freezes") + ": " + ", ".join(possible))
    if not parts:
        if view.status == "idle":
            parts.append(tr("Boss did not act. Nobody was frozen."))
        elif view.status == "released":
            parts.append(tr("The freeze was lifted."))
        elif view.status in {"acted", "uncertain", "incomplete"}:
            parts.append(tr("The log does not show who was frozen."))
    summary = ". ".join(part.rstrip(".") for part in parts[:-1])
    if parts:
        summary = f"{summary}. {parts[-1]}" if summary else parts[-1]
    return summary, cards


class _PlayerCard(QLabel):
    def __init__(self, name, parent, language):
        super().__init__(parent)
        self.language = language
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
        label = self.language.text(STATE_LABELS[state])
        description = f"{label}. {note}" if note else label
        if self.accessibleDescription() != description:
            self.setAccessibleDescription(description)
            self.setToolTip(f"<qt>{escape(self.nickname)}<br>{escape(description)}</qt>")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self.nickname, Qt.ElideRight, max(0, self.width() - 20)))


class FindFreezePage(QWidget):
    def __init__(self, copy_icon, language=None):
        super().__init__()
        self.language = language if language is not None else Language()
        self.party_id = ""
        self.timeline = None
        self._manual_turn = None
        self._stale = False
        self._cards = {}
        self._columns = 0
        self._build_ui(copy_icon)
        self.set_presence_state({})
        self.language.changed.connect(self._retranslate)
        self._retranslate()

    def _build_ui(self, copy_icon):
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        header = QHBoxLayout()
        self.in_game_label = MessageLabel(self.language)
        self.party_label = MessageLabel(self.language)
        self.in_game_label.setWordWrap(True)
        self.party_label.setWordWrap(True)
        self.party_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        header.addWidget(self.in_game_label)
        header.addStretch(1)
        header.addWidget(self.party_label)
        root.addLayout(header)
        frame = QFrame()
        frame.setObjectName("sessionBlock")
        root.addWidget(frame)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        controls = QHBoxLayout()
        controls.setSpacing(14)
        self.turn_picker = PopupComboBox()
        self.turn_picker.setMinimumContentsLength(6)
        self.turn_picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.turn_picker.setMaxVisibleItems(10)
        self.auto_advance = QCheckBox()
        self.auto_advance.setChecked(True)
        controls.addWidget(self.turn_picker, 1)
        controls.addWidget(self.auto_advance)
        layout.addLayout(controls)
        self.turn_picker.currentIndexChanged.connect(self._remember_manual_turn)
        self.turn_picker.activated[int].connect(self._turn_selected)
        self.turn_picker.popup_closed.connect(lambda: QTimer.singleShot(0, self._follow_latest))
        self.auto_advance.toggled.connect(self._toggle_auto_advance)

        status_row = QHBoxLayout()
        self.boss_status = QLabel()
        self.boss_status.setObjectName("freezeBossStatus")
        self.boss_status.setWordWrap(True)
        self.stale_label = QLabel()
        self.stale_label.setObjectName("freezeStale")
        status_row.addWidget(self.boss_status)
        status_row.addStretch(1)
        status_row.addWidget(self.stale_label)
        layout.addLayout(status_row)
        self.error_label = MessageLabel(self.language)
        self.error_label.setObjectName("freezeError")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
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
        self.copy_button = QPushButton(QIcon(copy_icon), "")
        self.copy_button.setObjectName("freezeCopy")
        self.copy_button.setIconSize(QSize(20, 20))
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(self.copy_line.text()))
        footer.addWidget(self.copy_line, 1)
        footer.addWidget(self.copy_button)
        layout.addLayout(footer)

        self.setStyleSheet("""
            QLabel#freezeBossStatus { color: #243447; }
            QLabel#freezeStale { color: #825619; }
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

    def _retranslate(self):
        tr = self.language.text
        self.in_game_label.setToolTip(tr("Round-trip time to the game server"))
        self.turn_picker.setAccessibleName(tr("Turn"))
        self.turn_picker.setPlaceholderText(tr("Turn"))
        self.auto_advance.setText(tr("Auto-follow"))
        self.auto_advance.setToolTip(tr("Open new turns automatically"))
        self.stale_label.setText(tr("Last known state"))
        self.stale_label.setToolTip(tr("The log is out of date."))
        self.scroll.setAccessibleName(tr("Players"))
        self.copy_line.setAccessibleName(tr("Freeze summary"))
        self.copy_button.setToolTip(tr("Copy summary"))
        self.copy_button.setAccessibleName(tr("Copy summary"))
        if self.timeline is not None:
            self._update_turns(same_game=True)
        self._render()

    def set_status(self, text, is_error=False):
        self.error_label.set_message(text if is_error else "")
        self.error_label.setVisible(bool(text and is_error))

    def set_presence_state(self, state):
        set_game_status(self.in_game_label, state.get("in_game", False), state.get("ping_ms"))

    def set_timeline(self, timeline, *, party_id=None, stale=False):
        if party_id is None:
            party_id = timeline.game_id if timeline else ""
        same_game = party_id == self.party_id
        if same_game and timeline is self.timeline and stale == self._stale:
            return
        if not same_game:
            self.turn_picker.hidePopup()
            self.scroll.verticalScrollBar().setValue(0)
            with QSignalBlocker(self.auto_advance):
                self.auto_advance.setChecked(True)
            self._manual_turn = None
            self.party_id = party_id
            self.party_label.set_message(Message("Party №{party}", party=party_id) if party_id else "")
        self.timeline = timeline
        self._stale = stale
        self._update_turns(same_game)
        players = timeline.players if timeline else ()
        if tuple(self._cards) != players:
            for card in self._cards.values():
                self.grid.removeWidget(card)
                card.hide()
                card.deleteLater()
            self._cards = {name: _PlayerCard(name, self.cards_host, self.language) for name in players}
            self._reflow(force=True)
        self._render()

    def _update_turns(self, same_game):
        picker = self.turn_picker
        selected = (self._manual_turn or picker.currentData()) if same_game else None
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
                title = _turn_title(turn, self.language.text)
                if picker.itemData(row) != turn.key:
                    while picker.count() > row:
                        picker.removeItem(picker.count() - 1)
                    picker.addItem(title, turn.key)
                elif picker.itemText(row) != title:
                    picker.setItemText(row, title)
            while picker.count() > len(turns):
                picker.removeItem(picker.count() - 1)
            row = _turn_row(turns, selected)
            if row == -1 or self.auto_advance.isChecked() and not picker.popup_open:
                row = len(turns) - 1
            if picker.currentIndex() != row:
                picker.setCurrentIndex(row)
            picker.setEnabled(bool(turns))
        if picker.popup_open:
            focused_row = _turn_row(turns, focused)
            if focused_row >= 0:
                view.setCurrentIndex(picker.model().index(focused_row, 0))
            scroll.setValue(offset)

    def _turn_selected(self, row):
        latest = row == self.turn_picker.count() - 1
        with QSignalBlocker(self.auto_advance):
            self.auto_advance.setChecked(latest)
        self._manual_turn = None if latest else self.turn_picker.itemData(row)
        self._render()

    def _remember_manual_turn(self):
        if not self.auto_advance.isChecked():
            self._manual_turn = self.turn_picker.currentData()

    def _toggle_auto_advance(self, checked):
        self._manual_turn = None if checked else self.turn_picker.currentData()
        self._follow_latest()

    def _follow_latest(self):
        if not self.turn_picker.popup_open:
            if self.auto_advance.isChecked():
                self.turn_picker.setCurrentIndex(self.turn_picker.count() - 1)
            self._render()

    def reset_selection_to_default(self):
        self.turn_picker.hidePopup()
        self.scroll.verticalScrollBar().setValue(0)
        with QSignalBlocker(self.auto_advance):
            self.auto_advance.setChecked(True)
        self._manual_turn = None
        self._follow_latest()

    def _render(self):
        self.stale_label.setVisible(self._stale and self.timeline is not None)
        if self.timeline is None:
            status = "Waiting for game log" if self.party_id else ""
            summary, results = "", {}
            bold = False
        else:
            row = self.turn_picker.currentIndex()
            turns = self.timeline.turns
            view = turns[row].view if 0 <= row < len(turns) else self.timeline.current
            bold = bool(self.timeline.night_status and self.auto_advance.isChecked() and row == len(turns) - 1)
            status = BOSS_LABELS[self.timeline.night_status if bold else view.status]
            summary, results = _summary(view, self.timeline.players, self.language.text)
        self.boss_status.setText(self.language.text(status))
        if self.boss_status.font().bold() != bold:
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
