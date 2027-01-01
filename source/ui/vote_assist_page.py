"""Vote planning and independent day reactions."""

import time
from datetime import datetime
from math import ceil

from PyQt5.QtCore import QSignalBlocker, QTimer, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QSpinBox, QVBoxLayout, QWidget,
)

from core.finish_off import LIVE_OFFSET_MS, MAX_OFFSET_MS, MIN_OFFSET_MS
from core.messages import Message
from core.refresh import REFRESH_STEP_MS
from core.vote_reactions import can_arm_next_reply, day_open
from core.vote_safety import action_for_state, key, own_role, phase_choices
from .controls import ResponsiveRow, scrollable_form
from .game_status import GameStatusGrid, set_game_status
from .finish_off_page import phase_message
from .language import MessageLabel
from .queue_table import TargetQueueTable
from .vote_controls import ACTION_CAPTIONS, ModeProtection, StopList


def _button(name="secondaryButton"):
    button = QPushButton()
    button.setObjectName(name)
    button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    return button


def _card():
    frame = QFrame()
    frame.setObjectName("sessionBlock")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 11, 14, 12)
    layout.setSpacing(8)
    return frame, layout


def _row():
    row = QHBoxLayout()
    row.setSpacing(8)
    return row


def _players_combo():
    combo = QComboBox()
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(7)
    combo.setMaximumWidth(260)
    combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    combo.setMaxVisibleItems(12)
    combo.setPlaceholderText("—")
    return combo


def _fill_players(combo, players):
    current = combo.currentText() if combo.currentIndex() >= 0 else ""
    existing = tuple(combo.itemText(i) for i in range(combo.count()))
    if existing == players:
        return
    combo.hidePopup()
    with QSignalBlocker(combo):
        combo.clear()
        combo.addItems(players)
        combo.setCurrentIndex(combo.findText(current) if current else -1)


class ReactionCard(QFrame):
    requested = pyqtSignal(str, object)
    stopped = pyqtSignal(str)
    protection_changed = pyqtSignal()

    def __init__(self, mode, caption, hint, language):
        super().__init__()
        self.mode, self.caption, self.hint, self.language = mode, caption, hint, language
        self.active = False
        self.setObjectName("sessionBlock")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 11)
        layout.setSpacing(6)
        header = _row()
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.title.setObjectName("sectionTitle")
        header.addWidget(self.title, 1)
        self.toggle = _button("primaryButton")
        self.toggle.clicked.connect(self._clicked)
        header.addWidget(self.toggle)
        layout.addLayout(header)
        self.protection = ModeProtection(mode, language)
        self.protection.changed.connect(self.protection_changed)
        layout.addWidget(self.protection)
        self.description = QLabel()
        self.description.setWordWrap(True)
        self.description.setObjectName("subtleText")
        layout.addWidget(self.description)
        self.target = None
        self.seconds = None
        if mode != "reply":
            controls = _row()
            self.target = _players_combo()
            self.target.currentIndexChanged.connect(self.sync)
            controls.addWidget(self.target, 1)
            if mode == "equalize":
                self.seconds = QSpinBox()
                self.seconds.setMinimum(1)
                self.seconds.setValue(6)
                self.seconds.setMaximumWidth(96)
                controls.addWidget(self.seconds)
            controls.addStretch(1)
            layout.addLayout(controls)
        self.status = MessageLabel(language)
        self.status.setWordWrap(True)
        self.status.setObjectName("subtleText")
        self.status.hide()
        layout.addWidget(self.status)
        self._ready = False
        language.changed.connect(self.retranslate)
        self.retranslate()

    def retranslate(self):
        tr = self.language.text
        self.title.setText(tr(self.caption))
        self.description.setText(tr(self.hint))
        if self.target is not None:
            self.target.setAccessibleName(tr("Target"))
        if self.seconds:
            self.seconds.setSuffix(" " + tr("s"))
            self.seconds.setAccessibleName(tr("Last seconds"))
        self.sync()

    def sync(self, *_):
        self.toggle.setText(self.language.text("Stop" if self.active else "Watch"))
        self.toggle.setObjectName("dangerButton" if self.active else "primaryButton")
        self.toggle.setEnabled(self.active or self._ready and (self.target is None or self.target.currentIndex() >= 0))
        if self.target is not None:
            self.target.setEnabled(not self.active)
        if self.seconds:
            self.seconds.setEnabled(not self.active)

    def _clicked(self):
        if self.active:
            self.stopped.emit(self.mode)
        else:
            self.requested.emit(self.mode, {
                "target": self.target.currentText() if self.target is not None else "",
                "seconds": self.seconds.value() if self.seconds else 6,
            })

    def set_state(self, active, status):
        self.active = active
        self.status.set_message(status)
        self.status.setVisible(bool(status))
        self.sync()

    def present(self, players, ready, maximum=None):
        self._ready = ready
        if self.target is not None:
            _fill_players(self.target, players)
        if self.seconds and maximum:
            self.seconds.setMaximum(maximum)
        self.sync()


class VoteAssistPage(QWidget):
    start_requested = pyqtSignal(object)
    stop_requested = pyqtSignal()
    sequence_stop_requested = pyqtSignal()
    finish_requested = pyqtSignal(object)
    finish_stop_requested = pyqtSignal()
    watch_requested = pyqtSignal(str, object)
    watch_stop_requested = pyqtSignal(str)
    interval_changed = pyqtSignal(int)
    emergency_setup_requested = pyqtSignal()
    protection_settings_changed = pyqtSignal()

    def __init__(self, icon_paths, language):
        super().__init__()
        self.language = language
        self.vote_safety = None
        self._state = {}
        self._role = ""
        self._party_id = ""
        self._sequence_running = self._finish_running = False
        self._acted = False
        self._automatic_offset = True
        self.queue_targets, self.queue_actions = [], []
        self.turn_timing = None
        root = self.form_layout = scrollable_form(self, compact=True)
        root.setContentsMargins(14, 10, 14, 14)
        root.setSpacing(9)
        root.setAlignment(Qt.AlignTop)

        self.stop_list = StopList(language)
        self.stop_list.changed.connect(self._protection_changed)
        root.addWidget(self.stop_list)
        self.status_grid_widget = GameStatusGrid(language)
        self.in_game_label = self.status_grid_widget.in_game_label
        self.party_label = self.status_grid_widget.party_label
        self.role_label = self.status_grid_widget.role_label
        self.interval_spin = self.status_grid_widget.interval_spin
        self.status_grid_widget.interval_changed.connect(self.interval_changed)
        root.addWidget(self.status_grid_widget)
        self.phase_label = MessageLabel(language)
        self.phase_label.setObjectName("subtleText")
        self.phase_label.setWordWrap(True)
        root.addWidget(self.phase_label)

        self.sequence_card, sequence = _card()
        self.sequence_title = QLabel()
        self.sequence_title.setObjectName("sectionTitle")
        sequence.addWidget(self.sequence_title)
        self.sequence_protection = ModeProtection("sequence", language)
        self.sequence_protection.changed.connect(self._mode_protection_changed)
        sequence.addWidget(self.sequence_protection)
        self.sequence_hint = QLabel()
        self.sequence_hint.setObjectName("subtleText")
        self.sequence_hint.setWordWrap(True)
        sequence.addWidget(self.sequence_hint)
        fields_widget = ResponsiveRow(spacing=8)
        fields = fields_widget.row
        self.phase_combo = QComboBox()
        self.phase_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.phase_combo.setMinimumContentsLength(4)
        self.phase_combo.setMaximumWidth(160)
        fields.addWidget(self.phase_combo)
        self.targets_combo = _players_combo()
        fields.addWidget(self.targets_combo, 1)
        self.add_button = _button()
        self.add_button.clicked.connect(self._add)
        fields.addWidget(self.add_button)
        fields.addStretch(1)
        sequence.addWidget(fields_widget)
        self.empty_sequence = QLabel()
        self.empty_sequence.setWordWrap(True)
        self.empty_sequence.setObjectName("subtleText")
        sequence.addWidget(self.empty_sequence)
        self.queue_table = TargetQueueTable(language, icon_paths.get("trash", ""))
        self.queue_table.header_caption = "Action · player"
        self.queue_table._retranslate()
        self.queue_table.remove_requested.connect(self._remove)
        sequence.addWidget(self.queue_table)
        self.repeat = QCheckBox()
        sequence.addWidget(self.repeat, 0, Qt.AlignLeft)
        actions_widget = ResponsiveRow()
        actions = actions_widget.row
        self.start_button = _button("primaryButton")
        self.start_button.clicked.connect(self._toggle_sequence)
        self.reset_button = _button()
        self.reset_button.clicked.connect(self._clear_sequence)
        actions.addWidget(self.start_button)
        actions.addWidget(self.reset_button)
        actions.addStretch(1)
        sequence.addWidget(actions_widget)
        root.addWidget(self.sequence_card)

        self.finish_card, finish = _card()
        self.finish_title = QLabel()
        self.finish_title.setObjectName("sectionTitle")
        finish.addWidget(self.finish_title)
        self.finish_protection = ModeProtection("finish", language)
        self.finish_protection.changed.connect(self._mode_protection_changed)
        finish.addWidget(self.finish_protection)
        self.finish_target_combo = _players_combo()
        finish.addWidget(self.finish_target_combo, 0, Qt.AlignLeft)
        self.finish_role = MessageLabel(language)
        self.finish_role.setWordWrap(True)
        self.finish_role.setStyleSheet("color: #246b52")
        self.finish_role.hide()
        finish.addWidget(self.finish_role)
        offset_widget = ResponsiveRow(spacing=8)
        offset = offset_widget.row
        self.offset_label = QLabel()
        self.offset_spin = QSpinBox()
        self.offset_spin.setRange(MIN_OFFSET_MS, MAX_OFFSET_MS)
        self.offset_spin.setSingleStep(REFRESH_STEP_MS)
        self.offset_spin.setMaximumWidth(125)
        self.offset_spin.setKeyboardTracking(False)
        self.offset_spin.lineEdit().textEdited.connect(self._manual_offset)
        self.offset_spin.valueChanged.connect(self._manual_offset)
        self.reset_offset_button = _button()
        self.reset_offset_button.clicked.connect(self._reset_offset)
        offset.addWidget(self.offset_label)
        offset.addWidget(self.offset_spin)
        self.offset_unit = QLabel("ms")
        offset.addWidget(self.offset_unit)
        offset.addWidget(self.reset_offset_button)
        offset.addStretch(1)
        finish.addWidget(offset_widget)
        self.finish_button = _button("primaryButton")
        self.finish_button.clicked.connect(self._toggle_finish)
        self.finish_now_button = _button("primaryButton")
        self.finish_now_button.clicked.connect(self._finish_now)
        finish_actions = ResponsiveRow(spacing=8)
        finish_actions.row.addWidget(self.finish_button)
        finish_actions.row.addWidget(self.finish_now_button)
        finish_actions.row.addStretch(1)
        finish.addWidget(finish_actions)
        self._finish_timer = QTimer(self)
        self._finish_timer.setSingleShot(True)
        self._finish_timer.setTimerType(Qt.PreciseTimer)
        self._finish_timer.timeout.connect(self._sync_finish_buttons)
        self.schedule_label = MessageLabel(language)
        self.schedule_label.setWordWrap(True)
        self.schedule_label.setObjectName("subtleText")
        self.schedule_label.hide()
        finish.addWidget(self.schedule_label)
        self.finish_feedback = MessageLabel(language)
        self.finish_feedback.setWordWrap(True)
        self.finish_feedback.hide()
        finish.addWidget(self.finish_feedback)
        self.offset_warning = MessageLabel(language)
        self.offset_warning.setWordWrap(True)
        self.offset_warning.setStyleSheet("color: #905200")
        self.offset_warning.hide()
        finish.addWidget(self.offset_warning)
        root.addWidget(self.finish_card)

        self.watch_cards = {}
        for mode, caption, hint in (
            ("reply", "Auto reply", "Reply to the first eligible vote against you. Can be armed before the day starts."),
            ("together", "Jail together", "Join the vote that decides the selected player's jail."),
            ("follow", "Follow a player", "Copy the selected player's next day vote."),
            ("join", "Vote with others", "Vote for the selected player as soon as someone else votes for them."),
            ("equalize", "Anti-finish", "Tie a losing vote during the last seconds of the day."),
        ):
            card = ReactionCard(mode, caption, hint, language)
            card.requested.connect(self.watch_requested)
            card.stopped.connect(self.watch_stop_requested)
            card.protection_changed.connect(self._mode_protection_changed)
            self.watch_cards[mode] = card
            root.addWidget(card)

        footer_widget = ResponsiveRow(spacing=8)
        footer = footer_widget.row
        self.stop_button = _button("dangerButton")
        self.stop_button.clicked.connect(self.stop_requested)
        self.emergency_button = _button()
        self.emergency_button.clicked.connect(self.emergency_setup_requested)
        self.emergency_label = QLabel()
        footer.addWidget(self.stop_button)
        footer.addStretch(1)
        footer.addWidget(self.emergency_label)
        footer.addWidget(self.emergency_button)
        root.addWidget(footer_widget)
        self.status_label = MessageLabel(language)
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self.targets_combo.currentIndexChanged.connect(self._sync)
        self.finish_target_combo.currentIndexChanged.connect(self._sync)
        self.phase_combo.currentIndexChanged.connect(self._refresh_players)
        language.changed.connect(self._retranslate)
        self._retranslate()
        self.set_presence_state({})

    def _retranslate(self):
        tr = self.language.text
        for widget, text in (
            (self.sequence_title, "Sequence"), (self.sequence_hint, "Add a day or night action in the order you want it to run."),
            (self.empty_sequence, "No actions added yet."), (self.add_button, "+ Add"),
            (self.repeat, "Repeat sequence"), (self.reset_button, "Clear"),
            (self.finish_title, "Finish off"), (self.offset_label, "Time offset"),
            (self.finish_now_button, "Finish now"),
            (self.reset_offset_button, "Reset time"), (self.stop_button, "Stop all"),
            (self.emergency_label, "Emergency key"),
        ):
            widget.setText(tr(text))
        self.targets_combo.setAccessibleName(tr("Target"))
        self.finish_target_combo.setAccessibleName(tr("Finish-off target"))
        self.phase_combo.setAccessibleName(tr("When to act"))
        self.offset_spin.setToolTip(tr("Milliseconds before or after the estimated end of the turn"))
        self.offset_unit.setText(tr("ms"))
        self._fill_phases()
        self._render_sequence()
        self._sync()

    @property
    def turn_key(self):
        return self.turn_timing.key if self.turn_timing else None

    def _fill_phases(self):
        chosen = self.phase_combo.currentData() or "day"
        with QSignalBlocker(self.phase_combo):
            self.phase_combo.clear()
            for action in phase_choices(self._role):
                self.phase_combo.addItem(self.language.text(ACTION_CAPTIONS[action]), action)
            self.phase_combo.setCurrentIndex(max(0, self.phase_combo.findData(chosen)))

    def _add(self):
        target = self.targets_combo.currentText() if self.targets_combo.currentIndex() >= 0 else ""
        action = self.phase_combo.currentData() or "day"
        safety = self.vote_safety.snapshot("sequence") if self.vote_safety else None
        if not target or self._sequence_running or safety and safety.reason(target, action):
            return
        self.queue_targets.append(target)
        self.queue_actions.append(action)
        self._render_sequence()
        self._sync()

    def _remove(self, index):
        if self._sequence_running or not 0 <= index < len(self.queue_targets):
            return
        self.queue_targets.pop(index)
        self.queue_actions.pop(index)
        self._render_sequence()
        self._sync()

    def _clear_sequence(self):
        if not self._sequence_running:
            self.queue_targets.clear()
            self.queue_actions.clear()
            self._render_sequence()
            self._sync()

    def _render_sequence(self):
        labels = [f"{self.language.text(ACTION_CAPTIONS[action])} · {target}"
                  for target, action in zip(self.queue_targets, self.queue_actions)]
        self.queue_table.set_queue_config(labels)
        self.queue_table.setVisible(bool(labels))
        self.empty_sequence.setVisible(not labels)

    def _toggle_sequence(self):
        if self._sequence_running:
            self.sequence_stop_requested.emit()
        elif self.queue_targets:
            self.start_requested.emit({
                "mode": "C", "targets": self.queue_targets.copy(),
                "actions": self.queue_actions.copy(), "strict_order": True, "repeat": self.repeat.isChecked(),
            })

    def _toggle_finish(self):
        if self._finish_running:
            self.finish_stop_requested.emit()
        elif self._can_finish():
            self.offset_spin.interpretText()
            self.finish_requested.emit({
                "target": self.finish_target_combo.currentText(),
                "offset_ms": None if self._automatic_offset else self.offset_spin.value(),
            })

    def _finish_now(self):
        if not self._finish_running and self._can_finish() and self.turn_timing.last_day_window(time.monotonic()):
            self.finish_requested.emit({
                "target": self.finish_target_combo.currentText(), "offset_ms": None, "immediate": True,
            })

    def _sync_finish_buttons(self):
        self._finish_timer.stop()
        timing, now = self.turn_timing, time.monotonic()
        ready = not self._finish_running and self._can_finish()
        last = ready and timing.last_day_window(now)
        self.finish_now_button.setVisible(last)
        self.finish_now_button.setEnabled(last)
        can_schedule = ready
        if ready and timing.phase.name == "day":
            offset = timing.default_offset_ms if self._automatic_offset else self.offset_spin.value()
            scheduled = timing.click_at(offset, 0)
            end = timing.click_at(0, 0)
            can_schedule = now < scheduled
            boundaries = (timing.click_at(timing.default_offset_ms, 0), scheduled, end)
            upcoming = [stamp for stamp in boundaries if stamp > now]
            if upcoming:
                self._finish_timer.start(ceil((min(upcoming) - now) * 1000))
        self.finish_button.setEnabled(self._finish_running or can_schedule)
        self._show_offset_warning()

    def _manual_offset(self, *_):
        self._automatic_offset = False
        self._sync_finish_buttons()

    def _reset_offset(self):
        self._automatic_offset = True
        with QSignalBlocker(self.offset_spin):
            self.offset_spin.setValue(self.turn_timing.default_offset_ms if self.turn_timing else LIVE_OFFSET_MS)
        self._sync_finish_buttons()

    def _show_offset_warning(self):
        timing = self.turn_timing
        warn = (not self._automatic_offset and timing and timing.phase.is_open and not self._acted
                and self.finish_button.isEnabled()
                and self.offset_spin.value() > timing.default_offset_ms)
        if warn:
            self.offset_warning.set_message(Message(
                "The turn may close before the vote. The automatic offset is {offset} ms.",
                offset=timing.default_offset_ms))
        self.offset_warning.setVisible(bool(warn))

    def _can_finish(self):
        timing = self.turn_timing
        return bool(self._party_id and timing and timing.phase.is_open and timing.started_at is not None
                    and not self._state.get("stale") and not self._acted
                    and not (self.vote_safety and self.vote_safety.snapshot().actor_blocked(self._state))
                    and self.finish_target_combo.currentIndex() >= 0
                    and self.finish_target_combo.currentText() in self._state.get("finish_off_targets", ()))

    def _sync(self, *_):
        tr = self.language.text
        safety = self.vote_safety.snapshot() if self.vote_safety else None
        sequence_safety = self.vote_safety.snapshot("sequence") if self.vote_safety else None
        queue_reason = next((reason for n, a in zip(self.queue_targets, self.queue_actions)
                             if sequence_safety and (reason := sequence_safety.reason(n, a))), "")
        self.start_button.setText(tr("Stop" if self._sequence_running else "Run sequence"))
        self.start_button.setObjectName("dangerButton" if self._sequence_running else "primaryButton")
        self.start_button.setEnabled(self._sequence_running or bool(self._party_id and self.queue_targets and not queue_reason))
        self.start_button.setToolTip(tr(queue_reason))
        for widget in (self.phase_combo, self.targets_combo, self.repeat):
            widget.setEnabled(bool(self._party_id) and not self._sequence_running)
        self.add_button.setEnabled(bool(self._party_id) and not self._sequence_running and self.targets_combo.currentIndex() >= 0)
        self.reset_button.setEnabled(bool(self.queue_targets) and not self._sequence_running)
        self.queue_table.set_removable(not self._sequence_running)
        self.finish_button.setText(tr("Stop" if self._finish_running else "Schedule finish"))
        self.finish_button.setObjectName("dangerButton" if self._finish_running else "primaryButton")
        name = key(self.finish_target_combo.currentText())
        child = bool(safety and name in safety.children)
        if child:
            self.finish_role.set_message(
                "Chat check · Boss’s child · City team. The stop list allows this vote."
                if name in safety.reported_children else "Boss’s child · City team. The stop list allows this vote.")
        self.finish_role.setVisible(child)
        self._sync_finish_buttons()
        self.finish_button.setToolTip(tr("You are out of play.") if safety and safety.actor_blocked(self._state) else "")
        self.finish_target_combo.setEnabled(bool(self._party_id) and not self._finish_running)
        self.offset_spin.setEnabled(not self._finish_running)
        self.reset_offset_button.setEnabled(not self._finish_running)
        self.stop_button.setEnabled(self._sequence_running or self._finish_running or any(c.active for c in self.watch_cards.values()))

    def _protection_changed(self):
        self.refresh_stop_list()
        self._refresh_players()

    def _mode_protection_changed(self):
        self._protection_changed()
        self.protection_settings_changed.emit()

    def _refresh_players(self):
        safety = self.vote_safety.snapshot() if self.vote_safety else None
        players = tuple(self._state.get("players") or ())
        action = self.phase_combo.currentData() or "day"

        def allowed_for(action, mode):
            policy = self.vote_safety.snapshot(mode) if self.vote_safety else None
            return tuple(n for n in players if not safety or (
                key(n) not in safety.unavailable and (key(n) != safety.own or action == "doctor")
                and not policy.reason(n, action)))

        followed = tuple(n for n in players if not safety or
                         key(n) != safety.own and key(n) not in safety.departed)
        protected = tuple(n for n in followed if not safety or key(n) not in safety.unavailable)
        _fill_players(self.targets_combo, allowed_for(action, "sequence"))
        _fill_players(self.finish_target_combo, allowed_for(action_for_state(self._state), "finish"))
        ready = bool(day_open(self._state) and self._state.get("nickname") and not self._acted
                     and not (safety and safety.actor_blocked(self._state)))
        maximum = self.turn_timing.duration_seconds if self.turn_timing and self.turn_timing.phase.name == "day" else None
        watch_players = {"follow": followed, "equalize": protected}
        for mode, card in self.watch_cards.items():
            early = mode == "reply" and can_arm_next_reply(self._state, safety)
            card.present(watch_players.get(mode, allowed_for("day", mode)), ready or early, maximum)
        self._sync()

    def refresh_stop_list(self):
        if self.vote_safety:
            self.stop_list.refresh(self.vote_safety, self._party_id)
        for control in (self.sequence_protection, self.finish_protection,
                        *(card.protection for card in self.watch_cards.values())):
            control.refresh(self.vote_safety, self._party_id)

    def set_presence_state(self, state):
        prior_turn, prior_acted = self.turn_key, self._acted
        prior_party = self._party_id
        self._state = state
        self._party_id = state.get("party_id") or "" if state.get("in_party") else ""
        if self._party_id != prior_party:
            for combo in (self.targets_combo, self.finish_target_combo,
                          *(card.target for card in self.watch_cards.values() if card.target is not None)):
                combo.hidePopup()
                with QSignalBlocker(combo):
                    combo.setCurrentIndex(-1)
        role = own_role(state.get("role"))
        if role != self._role:
            self._role = role
            self._fill_phases()
        timing = state.get("turn_timing")
        self.turn_timing = timing if timing and timing.party_id == self._party_id else None
        self._acted = bool(state.get("finish_off_acted") or prior_acted and prior_turn == self.turn_key)
        if self.turn_key != prior_turn:
            if not self._sequence_running and not self._finish_running:
                self.set_fast_status("")
            self.set_schedule(None)
        set_game_status(self.in_game_label, state.get("in_game", False), state.get("ping_ms"))
        self.status_grid_widget.set_party_details(bool(self._party_id), self._party_id, state.get("role", ""),
                                                 state.get("location", ""), "#246b52")
        if not self._party_id:
            self.party_label.set_message("")
        self.phase_label.set_message(phase_message(self.turn_timing, self._party_id,
                                                   stale=state.get("stale", False), acted=self._acted))
        self.refresh_stop_list()
        self._refresh_players()
        if self._automatic_offset:
            self._reset_offset()

    def set_sequence_running(self, running):
        self._sequence_running = bool(running)
        self._sync()

    def set_finish_running(self, running):
        self._finish_running = bool(running)
        if running:
            self.set_schedule(None)
        self._sync()

    def set_watch_state(self, mode, active, status):
        self.watch_cards[mode].set_state(active, status)
        self._sync()

    def set_running(self, running):
        self.set_sequence_running(running)
        if not running:
            self.set_finish_running(False)
            for card in self.watch_cards.values():
                card.set_state(False, "")
            self._sync()

    def set_queue_state(self, state):
        labels = [f"{self.language.text(ACTION_CAPTIONS.get(action, action))} · {target}"
                  for target, action in zip(state.get("queue", ()), state.get("actions", ()))]
        self.queue_table.set_queue_state(dict(state, queue=labels))

    def refresh_targets_view(self):
        self._render_sequence()

    def clear_targets(self, **_):
        self.queue_targets.clear()
        self.queue_actions.clear()
        self.targets_combo.setCurrentIndex(-1)
        self.finish_target_combo.setCurrentIndex(-1)
        for card in self.watch_cards.values():
            if card.target is not None:
                card.target.setCurrentIndex(-1)
        self._render_sequence()
        self._sync()

    def reset_selection_to_default(self):
        self.clear_targets()
        self.repeat.setChecked(False)
        self._reset_offset()
        self.set_running(False)
        self.set_fast_status("")

    def set_interval_value(self, value):
        with QSignalBlocker(self.interval_spin):
            self.interval_spin.setValue(value)

    def set_fast_status(self, text, is_error=False):
        self.status_label.setStyleSheet("color: #a52c3b" if is_error else "color: #36546c")
        self.status_label.set_message(text)

    set_status = set_fast_status

    def set_schedule(self, click_at):
        self.finish_feedback.set_message("")
        self.finish_feedback.hide()
        if click_at is None:
            self.schedule_label.set_message("")
            self.schedule_label.hide()
            return
        local_time = datetime.fromtimestamp(time.time() + click_at - time.monotonic())
        if self.turn_timing and self.turn_timing.estimated:
            self.schedule_label.set_message(Message("Approximate send time {time}", time=local_time.strftime("%H:%M:%S")))
        else:
            self.schedule_label.set_message(Message("Click will be performed at {time}", time=local_time.strftime("%H:%M:%S.%f")[:-3]))
        self.schedule_label.show()

    def set_finish_result(self, message, is_error=False):
        self.set_schedule(None)
        self.finish_feedback.setStyleSheet("color: #a52c3b" if is_error else "color: #36546c")
        self.finish_feedback.set_message(message)
        self.finish_feedback.setVisible(bool(message))
        self.set_status(message, is_error=is_error)

    def set_emergency_caption(self, text):
        self.emergency_button.setText(text)

    def lock_turn(self):
        self._acted = True
        self._refresh_players()
