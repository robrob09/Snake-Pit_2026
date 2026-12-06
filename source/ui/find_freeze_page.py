from html import escape

from PyQt5.QtCore import QElapsedTimer, QEvent, QSignalBlocker, QSize, QTimer, Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.messages import Message

from .controls import PopupComboBox, ResponsiveRow, scrollable_form
from .game_status import ROLE_NAMES, set_game_status
from .language import Language, MessageLabel


BOSS_LABELS = {
    "no_boss": "No boss in this party",
    "idle": "Boss did not act",
    "boss_turn": "Boss’s turn",
    "acted": "Boss acted",
    "failed": "Boss could not freeze anyone",
    "uncertain": "Boss may not have acted",
    "new_freeze": "Boss froze a new player",
    "released": "The freeze was lifted",
    "jailed": "Boss is jailed",
    "dead": "Boss is dead",
    "left": "Boss left the party",
    "incomplete": "Log incomplete",
}
DEPARTURE_REASONS = {
    "death": ("may have died while frozen", "died while frozen"),
    "jail": ("may have been jailed while frozen", "was jailed while frozen"),
    "automatic_jail": ("may have been jailed while frozen", "was jailed while frozen"),
    "timeout": ("may have timed out while frozen", "timed out while frozen"),
    "exit": ("may have left while frozen", "left while frozen"),
}
STATE_LABELS = {
    "possible": "Possibly frozen",
    "known": "Confirmed freeze",
    "confirmed": "Confirmed freeze",
}


def _turn_title(turn, tr, *, upcoming=False):
    if upcoming:
        return tr("Turn {turn} (upcoming)", turn=turn.first)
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
    confirmed = {p.name for p in (*assessment.confirmed, *assessment.eliminated) if p.confirmed}
    departed = {p.name: p for p in assessment.eliminated}
    pending = {p.name for p in assessment.possible} | (departed.keys() - confirmed)
    unique = len(confirmed) == 1 and not pending and not assessment.absence_possible
    death_note = tr("did not speak by the time the boss died") if view.at_boss_death else ""
    cards = {}
    exact = []
    possible = []
    for name in players:
        if name not in confirmed and name not in pending:
            continue
        known = name in confirmed
        removal = departed.get(name)
        note = "" if known else death_note
        if removal:
            note = tr(DEPARTURE_REASONS[removal.reason][int(known)])
        state = "possible"
        if known:
            state = "confirmed" if unique else "known"
        cards[name] = state, note
        (exact if known else possible).append(f"[{name}] ({note})" if note else f"[{name}]")

    parts = []
    if view.status in ("jailed", "dead", "left"):
        parts.append(tr(BOSS_LABELS[view.status]) + ".")
        if view.released_on_departure:
            parts.append(tr("The freeze was lifted."))
    role = ROLE_NAMES.get(assessment.role)
    if role and not departed and not view.released_on_departure and (exact or possible):
        parts.append(tr("{role} is frozen", role=tr(role)) + ": " + tr(" or ").join(exact or possible))
    else:
        if exact:
            heading = tr("Confirmed freeze" if len(exact) == 1 else "Confirmed freezes")
            parts.append(f"{heading}: " + ", ".join(exact))
        if possible:
            single = len(possible) == 1
            heading = tr("Possible freeze" if single else "Possible freezes")
            if not single and assessment.absence_possible and view.status == "uncertain":
                possible.insert(0, tr("nobody (the boss may not have acted)"))
            parts.append(heading + ": " + ", ".join(possible))
            if single and assessment.absence_possible:
                reason = "Boss may not have acted" if view.status == "uncertain" else "The freeze is not yet confirmed"
                parts.append(tr(reason) + ".")
    if not parts:
        if view.status == "idle":
            parts.append(tr("Boss did not act. Nobody was frozen."))
        elif view.status == "failed":
            parts.append(tr("Boss could not freeze anyone. Nobody was frozen."))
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
        self.hide()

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


class _SummaryLine(QPlainTextEdit):
    PAUSE_MS = 400
    PIXELS_PER_SECOND = 75

    def __init__(self):
        super().__init__()
        self.setObjectName("freezeSummary")
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(self.fontMetrics().height() + 20)
        self._hovered = False
        self._hover_time = QElapsedTimer()
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._scroll_text)
        self.horizontalScrollBar().rangeChanged.connect(self._restart_scroll)

    def text(self):
        return self.toPlainText()

    def setText(self, text):
        if text != self.text():
            self.setPlainText(text)
            self._restart_scroll()

    def _restart_scroll(self):
        bar = self.horizontalScrollBar()
        bar.setValue(0)
        self._timer.stop()
        if self._hovered and bar.maximum():
            self._hover_time.start()
            self._timer.start()

    def _scroll_text(self):
        bar = self.horizontalScrollBar()
        elapsed = max(0, self._hover_time.elapsed() - self.PAUSE_MS)
        bar.setValue(round(elapsed * self.PIXELS_PER_SECOND / 1000))
        if bar.value() == bar.maximum():
            self._timer.stop()

    def enterEvent(self, event):
        super().enterEvent(event)
        self._hovered = True
        self._restart_scroll()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._hovered = False
        self._restart_scroll()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._hovered = False
        self._restart_scroll()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange:
            self.setFixedHeight(self.fontMetrics().height() + 20)


class FindFreezePage(QWidget):
    def __init__(self, copy_icon, language=None):
        super().__init__()
        self.language = language if language is not None else Language()
        self.party_id = ""
        self.timeline = None
        self._manual_turn = None
        self._manual_selection_locked = False
        self._stale = False
        self._cards = {}
        self._visible_cards = ()
        self._columns = 0
        self._build_ui(copy_icon)
        self.set_presence_state({})
        self.language.changed.connect(self._retranslate)
        self._retranslate()

    def _build_ui(self, copy_icon):
        root = scrollable_form(self)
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

        controls = ResponsiveRow(spacing=14)
        self.turn_picker = PopupComboBox()
        self.turn_picker.setMinimumContentsLength(6)
        self.turn_picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.turn_picker.setMaxVisibleItems(10)
        self.auto_advance = QCheckBox()
        self.auto_advance.setChecked(True)
        controls.row.addWidget(self.turn_picker, 1)
        controls.row.addWidget(self.auto_advance)
        layout.addWidget(controls)
        self.turn_picker.currentIndexChanged.connect(self._turn_selected)
        self.turn_picker.popup_closed.connect(lambda: QTimer.singleShot(0, self._follow_latest))
        self.auto_advance.toggled.connect(self._toggle_auto_advance)

        status_row = QHBoxLayout()
        self.boss_status = QLabel()
        self.boss_status.setObjectName("freezeBossStatus")
        self.boss_status.setTextFormat(Qt.PlainText)
        self.boss_status.setWordWrap(True)
        self.stale_label = QLabel()
        self.stale_label.setObjectName("freezeStale")
        status_row.addWidget(self.boss_status)
        status_row.addStretch(1)
        status_row.addWidget(self.stale_label)
        layout.addLayout(status_row)
        self.turn_notice = QLabel()
        self.turn_notice.setObjectName("freezeTurnNotice")
        self.turn_notice.setTextFormat(Qt.PlainText)
        self.turn_notice.setWordWrap(True)
        self.turn_notice.hide()
        layout.addWidget(self.turn_notice)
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
        self.copy_line = _SummaryLine()
        self.copy_button = QPushButton(QIcon(copy_icon), "")
        self.copy_button.setObjectName("freezeCopy")
        self.copy_button.setIconSize(QSize(20, 20))
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(self.copy_line.text()))
        footer.addWidget(self.copy_line, 1)
        footer.addWidget(self.copy_button)
        layout.addLayout(footer)

        self.setStyleSheet("""
            QLabel#freezeBossStatus { color: #243447; }
            QLabel#freezeTurnNotice { color: #243447; font-weight: 700; }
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
            QLabel#freezePlayer[freezeState="confirmed"] {
                background: rgba(78, 177, 109, 43);
                border-color: #95c9a5;
            }
            QPlainTextEdit#freezeSummary {
                border: 1px solid #b8c5d7;
                border-radius: 8px;
                padding: 4px 6px;
                background: #ffffff;
                selection-background-color: #2c7be5;
            }
            QPlainTextEdit#freezeSummary:focus { border-color: #2c7be5; }
            QPushButton#freezeCopy { min-width: 32px; min-height: 30px; padding: 2px; }
        """)

    def _retranslate(self):
        tr = self.language.text
        self.in_game_label.setToolTip(tr("Round-trip time to the game server"))
        self.turn_picker.setAccessibleName(tr("Turn"))
        self.turn_picker.setPlaceholderText(tr("Turn"))
        self.auto_advance.setText(tr("Auto-follow"))
        self._update_auto_follow_tooltip()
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
            self._visible_cards = ()
        self._render()

    def _choices(self):
        if self.timeline is None:
            return ()
        if self.timeline.upcoming:
            return (*self.timeline.turns, self.timeline.upcoming)
        return self.timeline.turns

    def _latest_row(self):
        return len(self.timeline.turns) - 1 if self.timeline else -1

    def _update_turns(self, same_game):
        picker = self.turn_picker
        selected = (self._manual_turn or picker.currentData()) if same_game else None
        view = picker.view()
        focused = view.currentIndex().data(Qt.UserRole) if picker.popup_open else None
        scroll = view.verticalScrollBar()
        offset = scroll.value()
        turns = self._choices()
        latest = self._latest_row()
        with QSignalBlocker(picker):
            if not same_game:
                picker.clear()
            # Normal polling extends the last range or appends a new item. If a
            # revised archive changes a boundary, replace only the affected suffix.
            for row, turn in enumerate(turns):
                title = _turn_title(turn, self.language.text, upcoming=row > latest)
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
                row = latest
            if picker.currentIndex() != row:
                picker.setCurrentIndex(row)
            picker.setEnabled(bool(turns))
        if picker.popup_open:
            focused_row = _turn_row(turns, focused)
            if focused_row >= 0:
                view.setCurrentIndex(picker.model().index(focused_row, 0))
            scroll.setValue(offset)

    def _turn_selected(self, row):
        if row < 0:
            return
        with QSignalBlocker(self.auto_advance):
            self.auto_advance.setChecked(False)
        self._manual_selection_locked = True
        self._manual_turn = self.turn_picker.itemData(row)
        self.auto_advance.setEnabled(False)
        self._update_auto_follow_tooltip()
        self._render()

    def _update_auto_follow_tooltip(self):
        hint = "Auto-follow resumes when you reopen FindFreeze" if self._manual_selection_locked else "Open new turns automatically"
        self.auto_advance.setToolTip(self.language.text(hint))

    def _toggle_auto_advance(self, checked):
        if checked and self._manual_selection_locked:
            with QSignalBlocker(self.auto_advance):
                self.auto_advance.setChecked(False)
            return
        self._manual_turn = None if checked else self.turn_picker.currentData()
        self._follow_latest()

    def _follow_latest(self):
        if not self.turn_picker.popup_open:
            if self.auto_advance.isChecked():
                with QSignalBlocker(self.turn_picker):
                    self.turn_picker.setCurrentIndex(self._latest_row())
            self._render()

    def reset_selection_to_default(self):
        self.turn_picker.hidePopup()
        self.scroll.verticalScrollBar().setValue(0)
        self._manual_selection_locked = False
        with QSignalBlocker(self.auto_advance):
            self.auto_advance.setChecked(True)
        self.auto_advance.setEnabled(True)
        self._update_auto_follow_tooltip()
        self._manual_turn = None
        self._follow_latest()

    def _render(self):
        tr = self.language.text
        self.stale_label.setVisible(self._stale and self.timeline is not None)
        notice = ""
        bold = False
        if self.timeline is None:
            status = "Waiting for game log" if self.party_id else ""
            summary, results = "", {}
        else:
            row = self.turn_picker.currentIndex()
            choices = self._choices()
            latest = self._latest_row()
            view = choices[row].view if 0 <= row < len(choices) else self.timeline.current
            night = self.timeline.night_status
            bold = night == "boss_turn" and row == latest
            status = BOSS_LABELS[night if bold else view.status]
            summary, results = _summary(view, self.timeline.players, tr)
            shows_freeze = bool(results) or view.assessment.has_freeze
            if upcoming := self.timeline.upcoming:
                if row > latest:
                    notice = tr("Turn {turn} is upcoming", turn=upcoming.first)
                else:
                    event = "Boss acted. A new freeze is possible" if night == "acted" else BOSS_LABELS[night]
                    caption = "{event}. See turn {turn}."
                    if shows_freeze:
                        caption = "{event}. See turn {turn}. The displayed freeze is no longer active."
                    notice = tr(
                        caption,
                        event=tr(event), turn=upcoming.first,
                    )
            elif night == "boss_turn" and latest >= 0:
                if shows_freeze:
                    notice = tr("Boss’s turn for the next freeze. The displayed freeze is no longer active.")
            elif 0 <= row < latest and not self.timeline.is_over:
                notice = tr("Current turn: {turn}", turn=str(choices[latest].last))
        self.boss_status.setText(tr(status))
        if self.boss_status.font().bold() != bold:
            font = self.boss_status.font()
            font.setBold(bold)
            self.boss_status.setFont(font)
        self.turn_notice.setText(notice)
        self.turn_notice.setVisible(bool(notice))
        self.copy_line.setText(summary)
        self.copy_button.setEnabled(bool(summary))
        for name, result in results.items():
            self._cards[name].set_result(*result)
        visible = tuple(results)
        if visible != self._visible_cards:
            self._visible_cards = visible
            self._reflow(force=True)

    def _reflow(self, *, force=False):
        columns = max(1, (self.scroll.viewport().width() + 8) // 158)
        if columns == self._columns and not force:
            return
        while self.grid.count():
            self.grid.takeAt(0).widget().hide()
        for column in range(max(columns, self._columns)):
            self.grid.setColumnStretch(column, int(column < columns))
        self._columns = columns
        for index, name in enumerate(self._visible_cards):
            row, column = divmod(index, columns)
            card = self._cards[name]
            self.grid.addWidget(card, row, column)
            card.show()

    def eventFilter(self, obj, event):
        if obj is self.scroll.viewport() and event.type() == QEvent.Resize:
            self._reflow()
        return super().eventFilter(obj, event)
