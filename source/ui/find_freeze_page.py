from html import escape

from PyQt5.QtCore import QElapsedTimer, QEvent, QRect, QSignalBlocker, QSize, QTimer, Qt, pyqtSignal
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

from core.freeze import FreezeView

from .controls import PartySelector, PopupComboBox, ResponsiveRow, scrollable_form
from .game_status import GameStatusLabel, ROLE_NAMES, set_game_status
from .language import Language, MessageLabel


BOSS_LABELS = {
    "waiting": "No boss turn in the log yet",
    "no_boss": "No boss in this party",
    "idle": "No freeze this turn",
    "no_freeze_by_votes": "No freeze this turn. With a freeze, voting would have closed earlier",
    "boss_turn": "Boss’s turn",
    "acted": "Boss acted",
    "failed": "Boss could not freeze anyone",
    "uncertain": "Boss may not have acted",
    "new_freeze": "New freeze confirmed",
    "released": "The freeze was lifted",
    "jailed": "Boss is jailed",
    "dead": "Boss is dead",
    "timeout": "Boss timed out",
    "left": "Boss left the party",
    "incomplete": "Log incomplete",
    "unknown": "Boss turn result unclear",
    "unmatched_target": "Freeze target is missing from the roster",
}
DEPARTURE_ACTION_STATUSES = {"uncertain", "idle", "no_freeze_by_votes", "failed", "unknown", "incomplete", "unmatched_target"}
DEPARTURE_REASONS = {
    "death": "died while frozen",
    "jail": "was jailed while frozen",
    "automatic_jail": "was jailed while frozen",
    "timeout": "timed out while frozen",
    "exit": "left while frozen",
}
STATE_LABELS = {
    "possible": "Possibly frozen",
    "known": "Confirmed freeze",
    "confirmed": "Confirmed freeze",
    "historical": "Previous freeze",
    "quiet": "No activity",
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


def _summary(view, players, tr, *, own_name="", own_status=None):
    assessment = view.assessment
    confirmed = {p.name for p in assessment.confirmed}
    retired = {p.name: p.reason for p in assessment.eliminated}
    departed = {p.name: p.reason for p in assessment.eliminated if p.confirmed}
    possible_deaths = {p.name for p in assessment.eliminated if not p.confirmed and p.reason == "death"}
    past = set(departed)
    pending = {p.name for p in assessment.possible} | possible_deaths
    if view.departure_snapshot:
        past.update(confirmed)
        confirmed.clear()
    own = next((name for name in players if name.casefold() == own_name.casefold()), "") if own_name else ""
    own_frozen = own_status == "frozen" and not view.departure_snapshot
    own_frozen = own if own_frozen else ""
    if own_frozen in past:
        # A previous departure or release must not label a current personal status.
        past.discard(own_frozen)
        confirmed.add(own_frozen)
    personally_clear = (
        own_status == "alive" and not view.departure_snapshot
        and own in (confirmed | pending) and own not in retired
    )
    unique = assessment.unique_target
    if personally_clear:
        own_was_candidate = own in pending
        confirmed.discard(own)
        pending.discard(own)
        if own == unique:
            unique = ""
        remaining = pending | (retired.keys() - past)
        if own_was_candidate and len(remaining) == 1 and not (confirmed or past or assessment.absence_possible):
            unique = next(iter(remaining))
            if unique in retired:
                departed[unique] = retired[unique]
                past.add(unique)
            else:
                confirmed.add(unique)
            pending.discard(unique)
    cards = {}
    exact, possible, previous = [], [], []

    def player_label(name):
        label = f"[{name}]"
        return f"{label} ({tr('you are frozen')})" if name == own_frozen else label

    for name in players:
        if name in confirmed:
            cards[name] = "confirmed" if name == unique else "known", ""
            exact.append(player_label(name))
        elif name in pending:
            note = tr("may have died while frozen") if name in possible_deaths else ""
            cards[name] = "possible", note
            possible.append(f"({note}) {player_label(name)}" if note else player_label(name))
        elif name in past:
            note = tr(DEPARTURE_REASONS[departed[name]]) if name in departed else tr("The freeze was lifted")
            cards[name] = "confirmed" if name == unique else "historical", note
            previous.append(f"{player_label(name)} ({note})" if name in departed else player_label(name))
    if own_frozen:
        note = tr("you are frozen")
        if own_frozen not in cards:
            cards[own_frozen] = "confirmed", ""
            exact.append(player_label(own_frozen))
        state, existing_note = cards[own_frozen]
        cards[own_frozen] = state, f"{existing_note} · {note}" if existing_note else note, True
    if personally_clear:
        cards[own] = "quiet", tr("No activity"), True

    parts = []
    if view.status in ("jailed", "dead", "timeout", "left"):
        parts.append(tr(BOSS_LABELS[view.status]) + ".")
        if view.before_departure in DEPARTURE_ACTION_STATUSES:
            parts.append(tr(BOSS_LABELS[view.before_departure]).rstrip(".") + ".")
        if view.released_on_departure:
            parts.append(tr("The freeze was lifted."))
    role = ROLE_NAMES.get(assessment.role)
    if role and (exact or possible):
        heading = "{role} was frozen" if view.departure_snapshot else "{role} is frozen"
        parts.append(tr(heading, role=tr(role)) + ": " + tr(" or ").join(exact or possible))
    else:
        if exact:
            heading = tr("Confirmed freeze" if len(exact) == 1 else "Confirmed freezes")
            parts.append(f"{heading}: " + ", ".join(exact))
        if possible:
            heading = tr("Possible freeze" if len(possible) == 1 else "Possible freezes")
            parts.append(heading + ": " + ", ".join(possible))
            if assessment.absence_possible and not view.departure_snapshot:
                reason = "Boss may not have acted" if view.status == "uncertain" else "The freeze is not yet confirmed"
                parts.append(tr(reason) + ".")
    if possible and view.departure_snapshot:
        parts.append(tr("The freeze target could not be established."))
    if previous:
        heading = tr("{role} was frozen", role=tr(role)) if role and not exact else tr("Previous freeze")
        parts.append(f"{heading}: " + ", ".join(previous))
    elif role and not (exact or possible):
        key = "{role} was frozen" if view.departure_snapshot else "Freeze role is {role}"
        parts.append(tr(key, role=tr(role)) + ".")
        if view.status == "unmatched_target":
            parts.append(tr(BOSS_LABELS[view.status]) + ".")
    if not parts:
        if assessment.eliminated and view.status in {"acted", "uncertain", "unknown"}:
            parts.append(tr("No active freeze candidates") + ".")
        elif view.status == "acted":
            parts.append(tr("The log does not show who was frozen.") if assessment.has_freeze else tr("The freeze is not yet confirmed") + ".")
        elif view.status == "boss_turn":
            parts.append(tr("The freeze summary will update after the boss turn."))
        else:
            parts.append(tr(BOSS_LABELS[view.status]) + ".")
    if personally_clear:
        parts.append(f"[{own}] ({tr('No activity')})")
    summary = ". ".join(part.rstrip(".") for part in parts[:-1])
    if parts:
        summary = f"{summary}. {parts[-1]}" if summary else parts[-1]
    return summary, cards


class _PlayerCard(QLabel):
    def __init__(self, name, parent, language):
        super().__init__(parent)
        self.language = language
        self.nickname = name
        self._caption_note = ""
        self.setObjectName("freezePlayer")
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumHeight(self.fontMetrics().height() + 18)
        self.setAccessibleName(name)
        self.hide()

    def set_result(self, state, note, show_note=False):
        if self.property("freezeState") != state:
            self.setProperty("freezeState", state)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()
        label = self.language.text(STATE_LABELS[state])
        description = f"{label}. {note}" if note and note != label else label
        if self.accessibleDescription() != description:
            self.setAccessibleDescription(description)
            self.setToolTip(f"<qt>{escape(self.nickname)}<br>{escape(description)}</qt>")
        caption = note if show_note else ""
        if caption != self._caption_note:
            self._caption_note = caption
            self._set_caption()

    def _set_caption(self):
        metrics = self.fontMetrics()
        width = max(1, self.width() - 20)
        name = metrics.elidedText(self.nickname, Qt.ElideRight, width)
        height = metrics.height() + 18
        if self._caption_note:
            caption = f"({self._caption_note})"
            height += metrics.boundingRect(QRect(0, 0, width, 0), Qt.TextWordWrap, caption).height()
            name += "\n" + caption
        if self.minimumHeight() != height:
            self.setMinimumHeight(height)
        if self.text() != name:
            self.setText(name)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._set_caption()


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
    party_selected = pyqtSignal(str)
    follow_changed = pyqtSignal(bool)

    def __init__(self, copy_icon, language=None):
        super().__init__()
        self.language = language if language is not None else Language()
        self.party_id = ""
        self.timeline = None
        self._parties = ()
        self._catalogue_stale = False
        self._party_status = ""
        self._manual_turn = None
        self._stale = False
        self._own_freeze = "", None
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
        header = self.party_controls = PartySelector(self.language, "Current parties")
        self.party_picker, self.party_input, self.party_submit = header.picker, header.field, header.submit
        header.party_selected.connect(self.select_party)
        self.in_game_label = GameStatusLabel(self.language)
        header.row.addStretch(1)
        header.row.addWidget(self.in_game_label)
        root.addWidget(header)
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

        status_row = ResponsiveRow()
        self.boss_status = QLabel()
        self.boss_status.setObjectName("freezeBossStatus")
        self.boss_status.setTextFormat(Qt.PlainText)
        self.boss_status.setWordWrap(True)
        self.stale_label = QLabel()
        self.stale_label.setObjectName("freezeStale")
        self.stale_label.setWordWrap(True)
        status_row.row.addWidget(self.boss_status, 1)
        status_row.row.addWidget(self.stale_label)
        layout.addWidget(status_row)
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

        recipients = QHBoxLayout()
        recipients.setSpacing(8)
        self.address_line = _SummaryLine()
        self.address_button = QPushButton(QIcon(copy_icon), "")
        self.address_button.setObjectName("freezeCopy")
        self.address_button.setIconSize(QSize(20, 20))
        self.address_button.clicked.connect(lambda: QApplication.clipboard().setText(self.address_line.text()))
        recipients.addWidget(self.address_line, 1)
        recipients.addWidget(self.address_button)
        layout.addLayout(recipients)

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
        self.party_picker.setToolTip(tr("The party list is out of date.") if self._catalogue_stale else "")
        self.turn_picker.setAccessibleName(tr("Turn"))
        self.turn_picker.setPlaceholderText(tr("Turn"))
        self.auto_advance.setText(tr("Auto-follow"))
        self._update_auto_follow_tooltip()
        self.stale_label.setText(tr("Last known state"))
        self.stale_label.setToolTip(tr("The log is out of date."))
        self.scroll.setAccessibleName(tr("Players"))
        self.address_line.setAccessibleName(tr("Freeze recipients"))
        self.address_button.setToolTip(tr("Copy recipients"))
        self.address_button.setAccessibleName(tr("Copy recipients"))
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

    def set_parties(self, parties, *, catalogue_stale=False):
        self._parties = parties
        self._catalogue_stale = catalogue_stale
        self.party_picker.setToolTip(self.language.text("The party list is out of date.") if catalogue_stale else "")
        self.party_controls.present(parties, self.party_id)

    def clear_own_status(self):
        if self._own_freeze != ("", None):
            self._own_freeze = "", None
            self._render()

    def set_timeline(self, timeline, *, party_id=None, stale=False, own_name="", own_status=None, status=""):
        if party_id is None:
            party_id = timeline.game_id if timeline else ""
        same_game = party_id == self.party_id
        own_freeze = own_name, own_status
        if same_game and timeline is self.timeline and stale == self._stale:
            if own_freeze != self._own_freeze or status != self._party_status:
                self._own_freeze = own_freeze
                self._party_status = status
                self._render()
            return
        if not same_game:
            self.turn_picker.hidePopup()
            self.scroll.verticalScrollBar().setValue(0)
            self._manual_turn = None
            self.party_id = party_id
            self.party_controls.present(self._parties, party_id)
        self.timeline = timeline
        self._stale = stale
        self._own_freeze = own_freeze
        self._party_status = status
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
        if row < 0:
            return
        was_following = self.auto_advance.isChecked()
        self._lock_selection()
        self._manual_turn = self.turn_picker.itemData(row)
        if was_following:
            self.follow_changed.emit(False)
        self._render()

    def select_party(self, party_id):
        self._lock_selection()
        self.party_selected.emit(party_id)

    def _lock_selection(self):
        with QSignalBlocker(self.auto_advance):
            self.auto_advance.setChecked(False)
        self._update_auto_follow_tooltip()

    def _update_auto_follow_tooltip(self):
        self.auto_advance.setToolTip(self.language.text("Follow current parties and turns automatically"))

    def _toggle_auto_advance(self, checked):
        self._manual_turn = None if checked else self.turn_picker.currentData()
        self._follow_latest()
        self.follow_changed.emit(checked)

    def _follow_latest(self):
        if not self.turn_picker.popup_open:
            if self.auto_advance.isChecked():
                with QSignalBlocker(self.turn_picker):
                    self.turn_picker.setCurrentIndex(self.turn_picker.count() - 1)
            self._render()

    def reset_selection_to_default(self):
        self.turn_picker.hidePopup()
        self.scroll.verticalScrollBar().setValue(0)
        with QSignalBlocker(self.auto_advance):
            self.auto_advance.setChecked(True)
        self.auto_advance.setEnabled(True)
        self._update_auto_follow_tooltip()
        self._manual_turn = None
        self._follow_latest()

    def reset(self):
        self.party_controls.reset()
        self.set_parties(())
        self.set_timeline(None)
        self.set_status("")
        self.reset_selection_to_default()

    def _render(self):
        tr = self.language.text
        self.stale_label.setVisible(self._stale and self.timeline is not None)
        notice = ""
        bold = False
        if self.timeline is None:
            status = self._party_status or ("Waiting for game log" if self.party_id else "")
            summary, results = "", {}
        else:
            row = self.turn_picker.currentIndex()
            choices = self._choices()
            latest = self._latest_row()
            view = choices[row].view if 0 <= row < len(choices) else self.timeline.current
            night = self.timeline.night_status
            bold = night == "boss_turn" and row == latest and self.auto_advance.isChecked()
            if bold:
                view = FreezeView("boss_turn")
            upcoming = self.timeline.upcoming
            status = BOSS_LABELS[night if upcoming and row > latest else view.status]
            historical = 0 <= row < len(choices) and (row < len(choices) - 1 or night == "boss_turn" and not bold)
            own_name, own_status = ("", None) if historical or self._stale or self.timeline.is_over else self._own_freeze
            summary, results = _summary(view, self.timeline.players, tr, own_name=own_name, own_status=own_status)
            if historical:
                summary = f"{_turn_title(choices[row], tr)}. {summary}"
            if self._stale:
                summary = f"{tr('Last known state')}. {summary}"
            if upcoming:
                if row > latest:
                    notice = tr("Turn {turn} is upcoming", turn=upcoming.first)
                else:
                    notice = tr("Current freeze summary is under turn {turn}", turn=upcoming.first)
            elif night == "boss_turn" and historical:
                notice = tr("A new boss turn is in progress")
            elif 0 <= row < latest and not self.timeline.is_over:
                notice = tr("Current turn: {turn}", turn=str(choices[latest].last))
        status_text = tr(status)
        if self.timeline is not None and view.before_departure in DEPARTURE_ACTION_STATUSES:
            status_text += ". " + tr(BOSS_LABELS[view.before_departure])
        self.boss_status.setText(status_text)
        if self.boss_status.font().bold() != bold:
            font = self.boss_status.font()
            font.setBold(bold)
            self.boss_status.setFont(font)
        self.turn_notice.setText(notice)
        self.turn_notice.setVisible(bool(notice))
        self.copy_line.setText(summary)
        self.copy_button.setEnabled(bool(summary))
        retired = {p.name for p in view.assessment.eliminated} if self.timeline else set()
        recipients = " ".join(
            f"to[{name}]" for name, card in results.items()
            if card[0] in {"possible", "confirmed", "known"} and name not in retired
        )
        if self.timeline and view.departure_snapshot:
            recipients = ""
        self.address_line.setText(recipients)
        self.address_button.setEnabled(bool(recipients))
        self.address_line.setVisible(bool(recipients))
        self.address_button.setVisible(bool(recipients))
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
