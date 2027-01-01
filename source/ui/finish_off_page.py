from datetime import datetime
import time

from PyQt5.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSpinBox, QWidget

from core.finish_off import LIVE_OFFSET_MS, MAX_OFFSET_MS, MIN_OFFSET_MS
from core.messages import Message
from core.refresh import REFRESH_STEP_MS
from core.vote_safety import Protection, action_for_state, key, own_role, phase_choices, protection_mode
from core.vote_reactions import REACTIVE, day_open

from .language import MessageLabel
from .controls import ResponsiveRow
from .session_page import SessionPage
from .vote_controls import ACTION_CAPTIONS, ModeProtection, StopList


_NIGHT_LABELS = {
    "boss": "Boss turn · {minutes} min",
    "commissioner": "Commissioner turn · {minutes} min",
    "yakuza": "Yakuza turn · {minutes} min",
    "lawyer": "Lawyer turn · {minutes} min",
}


def phase_message(timing, party_id, *, stale=False, acted=False):
    if not party_id:
        return ""
    if stale or timing is None:
        return "Waiting for a fresh game log."
    phase = timing.phase
    if phase.is_open:
        text = "Day {number} · {minutes} min" if phase.name == "day" else _NIGHT_LABELS.get(phase.name, "Night · {minutes} min")
        caption = Message(text, number=phase.number, minutes=timing.duration_seconds // 60)
        return Message("{phase} · Already acted", phase=caption) if acted else caption
    if phase.name == "closed":
        return Message("Day {number} has ended.", number=phase.number)
    if phase.name in {"auto_night", "night_closed"}:
        return "Waiting for the next turn."
    if phase.name == "over":
        return "Game is over."
    return "The first game day has not started yet."


class FinishOffPage(SessionPage):
    """Vote Assist shares SessionPage targets and stops both strategies together."""

    finish_requested = pyqtSignal(object)
    TARGET_MODES = {
        **SessionPage.TARGET_MODES,
        "equalize": "Anti-finish", "reply": "Auto reply", "together": "Jail together", "follow": "Follow a player",
        "join": "Vote with others",
    }

    def __init__(self, icon_paths, language=None):
        self._automatic_offset = True
        self.turn_timing = None
        self._stale = False
        self._acted = False
        self._targets = ()
        self._role = ""
        self._party_id = ""
        self._state = {}
        self._all_players = ()
        self._blocked_selection = ""
        self.vote_safety = None
        super().__init__(icon_paths, language)

    def _build_ui(self):
        super()._build_ui()
        self.phase_label = MessageLabel(self.language)
        self.phase_label.setWordWrap(True)
        root = self.form_layout
        turn_row = ResponsiveRow(spacing=5)
        turn_row.row.addWidget(self.phase_label, 1)
        root.insertWidget(root.indexOf(self.blocks_grid_widget), turn_row)
        self.stop_list = StopList(self.language)
        self.stop_list.changed.connect(self._protection_changed)
        self.mode_protection = ModeProtection("A", self.language)
        self.mode_protection.changed.connect(self._protection_changed)
        self.finish_protection = ModeProtection("finish", self.language)
        self.finish_protection.changed.connect(self._protection_changed)
        self.target_mode_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target_mode_combo.setMinimumContentsLength(4)
        self.target_mode_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.target_mode_row_widget.row.setStretch(1, 1)
        self.target_mode_row_widget.row.setStretch(2, 0)
        root.insertWidget(root.indexOf(self.target_mode_row_widget), self.stop_list)
        root.insertWidget(root.indexOf(self.target_mode_row_widget) + 1, self.mode_protection)
        self.phase_combo = QComboBox()
        self.phase_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.phase_combo.setMinimumContentsLength(5)
        self.phase_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.phase_combo.currentIndexChanged.connect(self._refresh_targets)
        self.targets_block.layout().insertWidget(0, self.phase_combo)
        self.seconds_row = QWidget()
        seconds = QHBoxLayout(self.seconds_row)
        seconds.setContentsMargins(0, 0, 0, 0)
        self.seconds_label = QLabel()
        self.seconds_label.setWordWrap(True)
        self.seconds_spin = QSpinBox()
        # A day with an explicit duration supplies the actual upper boundary.
        self.seconds_spin.setMinimum(1)
        self.seconds_spin.setValue(6)
        self.seconds_label.setBuddy(self.seconds_spin)
        seconds.addWidget(self.seconds_label)
        seconds.addWidget(self.seconds_spin)
        seconds.addStretch(1)
        turn_row.row.addWidget(self.seconds_row)
        self.mode_hint = QLabel()
        self.mode_hint.setWordWrap(True)
        root.insertWidget(root.indexOf(self.status_label) + 1, self.mode_hint)

        self.offset_controls = ResponsiveRow(spacing=5)
        self.offset_row = self.offset_controls.row
        offset_value = self.offset_row
        offset_value.setSpacing(5)
        self.offset_label = QLabel()
        self.offset_label.setWordWrap(True)
        self.offset_spin = QSpinBox()
        self.offset_spin.setRange(MIN_OFFSET_MS, MAX_OFFSET_MS)
        self.offset_spin.setSingleStep(REFRESH_STEP_MS)
        self.offset_spin.setMinimumWidth(90)
        self.offset_spin.setKeyboardTracking(False)
        self.offset_spin.setValue(LIVE_OFFSET_MS)
        self.offset_label.setBuddy(self.offset_spin)
        self.offset_input = QWidget()
        fields = QHBoxLayout(self.offset_input)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(4)
        fields.addWidget(self.offset_label)
        fields.addWidget(self.offset_spin)
        self.offset_unit = QLabel()
        fields.addWidget(self.offset_unit)
        fields.addStretch(1)
        offset_value.addWidget(self.offset_input)
        buttons = QHBoxLayout()

        self.reset_offset_button = QPushButton()
        self.reset_offset_button.setObjectName("secondaryButton")
        self.reset_offset_button.clicked.connect(self._reset_offset)
        buttons.addWidget(self.reset_offset_button)
        self.finish_button = QPushButton()
        self.finish_button.setObjectName("secondaryButton")
        self.finish_button.clicked.connect(self._finish_clicked)
        buttons.addWidget(self.finish_button)
        offset_value.addLayout(buttons)
        offset_value.addStretch(1)
        self.actions_layout.insertWidget(1, self.offset_controls)
        self.actions_layout.insertWidget(2, self.finish_protection)
        self.form_layout.setContentsMargins(12, 8, 12, 10)
        self.form_layout.setSpacing(5)
        self.targets_block.layout().setContentsMargins(8, 6, 8, 6)
        self.targets_block.layout().setSpacing(4)
        self.actions_layout.setContentsMargins(8, 6, 8, 6)
        self.blocks_grid_widget.layout().setSpacing(5)
        self.targets_combo.setMinimumContentsLength(4)

        self.timing_warning = MessageLabel(self.language)
        self.timing_warning.setStyleSheet("color: #8a6d00;")
        self.timing_warning.setWordWrap(True)
        self.timing_warning.hide()
        self.targets_block.layout().addWidget(self.timing_warning)

        self.schedule_label = MessageLabel(self.language)
        self.schedule_label.setWordWrap(True)
        self.targets_block.layout().addWidget(self.schedule_label)
        self.set_schedule(None)

        self.offset_spin.lineEdit().textEdited.connect(self._mark_manual_offset)
        self.offset_spin.valueChanged.connect(self._mark_manual_offset)
        self.targets_combo.currentIndexChanged.connect(self._sync_start)
        self.targets_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def _retranslate(self):
        super()._retranslate()
        tr = self.language.text
        self.start_button.setText(tr("Auto vote"))
        self.finish_button.setText(tr("Finish off"))
        self.finish_button.setToolTip(tr("Vote near turn end for the selected target"))
        self.offset_label.setText(tr("Offset"))
        self.offset_unit.setText(tr("ms"))
        self.offset_spin.setToolTip(tr("Milliseconds before or after the estimated end of the turn"))
        self.reset_offset_button.setText(tr("Auto"))
        self.reset_offset_button.setAccessibleName(tr("Use the automatic offset"))
        self.reset_offset_button.setToolTip(tr("Use the automatic offset"))
        self.schedule_label.setToolTip(tr("Scheduled send time in your local time zone"))
        self.phase_combo.setAccessibleName(tr("When to act"))
        self.seconds_label.setText(tr("Last seconds"))
        self.seconds_spin.setSuffix(tr(" s"))
        self._fill_phases()
        self._render_queue_config()

    def _fill_phases(self):
        selected = self._selected_action()
        with QSignalBlocker(self.phase_combo):
            self.phase_combo.clear()
            for value in ("", *phase_choices(self._role)):
                self.phase_combo.addItem(self.language.text(ACTION_CAPTIONS[value]), value)
            self.phase_combo.setCurrentIndex(max(0, self.phase_combo.findData(selected)))

    def _selected_action(self):
        return self.phase_combo.currentData() or ""

    def _queue_labels(self, targets, actions):
        return [f"{name} · {self.language.text(ACTION_CAPTIONS[actions[i]])}"
                if i < len(actions) and actions[i] else name for i, name in enumerate(targets)]

    def refresh_stop_list(self):
        if self.vote_safety:
            self.stop_list.refresh(self.vote_safety, self._party_id)
        self.mode_protection.mode = protection_mode(self._mode())
        self.mode_protection.refresh(self.vote_safety, self._party_id)
        self.finish_protection.refresh(self.vote_safety, self._party_id)
        if self.vote_safety:
            self._refresh_targets()
            self._sync_start()

    def _start_clicked(self):
        mode = self._mode()
        if mode not in REACTIVE:
            super()._start_clicked()
            return
        if not self._can_start() or not self.start_button.isEnabled():
            return
        self.seconds_spin.interpretText()
        targets = [] if mode == "reply" else [self._selected_target()]
        self.start_requested.emit({"mode": mode, "targets": targets, "seconds": self.seconds_spin.value()})

    def _can_finish(self):
        return (
            super()._can_start() and self._mode() in ("A", "B")
            and not (self.vote_safety and self.vote_safety.snapshot("finish").reason(
                self.targets_combo.currentText(), action_for_state(self._state)))
            and not self._actor_blocked()
            and self.targets_combo.currentText() in self._targets and not (self._stale or self._acted)
            and self.turn_timing is not None and self.turn_timing.phase.is_open
            and self.turn_timing.started_at is not None and self.targets_combo.currentIndex() >= 0
        )

    def _actor_blocked(self):
        safety = self.vote_safety.snapshot() if self.vote_safety else Protection()
        return safety.actor_blocked(self._state)

    def _sync_start(self):
        self.finish_button.setEnabled(self._can_finish())
        mode = self._mode()
        selected = self._selected_target()
        # A protected ally can be watched or saved. The stop list only
        # prohibits acting on them as a destination.
        blocked = self._forbidden(selected) if mode in ("A", "B", "together", "join") else ""
        if mode in REACTIVE:
            ready = (day_open(self._state) and not self._acted and bool(self._state.get("nickname"))
                     and not self._actor_blocked()
                     and (mode == "reply" or bool(selected)))
        elif mode == "C":
            ready = bool(self.queue_targets) and not any(
                self._forbidden(name, action) for name, action in zip(self.queue_targets, self.queue_actions))
        else:
            ready = bool(selected)
        self.start_button.setEnabled(self._can_start() and ready and not blocked)
        hint = "Already started" if self._running else blocked or self._blocked_selection
        if not hint and mode == "C":
            hint = next((self._forbidden(name, action) for name, action in zip(self.queue_targets, self.queue_actions)
                         if self._forbidden(name, action)), "")
        if not hint and mode in REACTIVE and not day_open(self._state):
            hint = "Select an open day with a fresh log."
        self.start_button.setToolTip(self.language.text(hint or ""))

    def _forbidden(self, name, action=None):
        action = action or (self._selected_action() if self._mode() == "C" else "") or action_for_state(self._state)
        return self.vote_safety.snapshot(protection_mode(self._mode())).reason(name, action) if self.vote_safety and name else ""

    def _sync_control_states(self):
        super()._sync_control_states()
        self.target_mode_combo.setEnabled(not self._running)
        self._sync_start()
        self.stop_button.setEnabled(self._running)
        mode = self._mode()
        # The offset belongs to the manual end-of-turn action.
        timed = mode in ("A", "B")
        self.offset_controls.setVisible(timed)
        for field in (self.offset_label, self.offset_spin, self.offset_unit, self.reset_offset_button, self.finish_button):
            field.setVisible(timed)
        self.phase_combo.setVisible(mode == "C")
        self.phase_combo.setEnabled(not self._running)
        self.seconds_row.setVisible(mode == "equalize")
        self.seconds_spin.setEnabled(not self._running)
        self.target_controls_widget.setVisible(mode != "reply")
        self.target_actions_widget.setVisible(mode != "reply")
        self.target_label.setText(self.language.text({
            "equalize": "Protect", "follow": "Follow", "together": "Jail",
        }.get(mode, "Target")))
        self.target_label.setWordWrap(True)
        self._arrange_target_row()
        self.start_button.setText(self.language.text("Watch" if mode in REACTIVE else "Auto vote"))
        hints = {
            "equalize": "Tie only a losing vote. Marked mafia first.",
            "reply": "Vote once for the next player who votes against you.",
            "follow": "Copy this player's next day vote.",
            "join": "Vote for the selected player as soon as someone else votes for them.",
            "together": "Join the vote that clinches this target while the form is open.",
        }
        self.mode_hint.setText(self.language.text(hints.get(mode, "")))
        self.target_mode_combo.setToolTip(self.mode_hint.text())
        self.target_mode_combo.setAccessibleDescription(self.mode_hint.text())
        self.mode_hint.setVisible(mode in REACTIVE)
        self.offset_spin.setEnabled(not self._running)
        self.reset_offset_button.setEnabled(not self._running)

    def _set_party_controls_visible(self, visible, *, clear_status=False):
        super()._set_party_controls_visible(visible, clear_status=clear_status)
        self.stop_list.show()
        self.target_mode_row_widget.show()
        self.targets_block.show()
        self.actions_block.show()

    def _on_mode_changed(self):
        self._blocked_selection = ""
        super()._on_mode_changed()
        if hasattr(self, "mode_protection"):
            self.refresh_stop_list()
        self._refresh_targets()

    def _on_target_combo_changed(self):
        self._blocked_selection = ""
        super()._on_target_combo_changed()

    def _protection_changed(self):
        self._refresh_targets()
        self._sync_start()

    def _refresh_targets(self):
        safety = self.vote_safety.snapshot(protection_mode(self._mode())) if self.vote_safety else None
        protected_allowed = self._mode() in ("equalize", "follow")
        action = (self._selected_action() if self._mode() == "C" else "") or action_for_state(self._state)
        excluded = (safety.departed if self._mode() == "follow" else safety.unavailable) if safety else ()
        players = tuple(name for name in self._all_players if not safety or (
            key(name) not in excluded and (key(name) != safety.own or action == "doctor")
            and (protected_allowed or not safety.reason(name, action))
        ))
        current = tuple(self.targets_combo.itemText(i) for i in range(self.targets_combo.count()))
        if players != current:
            selected = self._selected_target()
            if selected and selected not in players and safety:
                self._blocked_selection = safety.reason(selected, action)
            super().set_available_players(players)
            self._sync_start()

    def _render_queue_config(self):
        super()._render_queue_config()
        self._sync_start()

    @property
    def turn_key(self):
        return self.turn_timing.key if self.turn_timing else None

    def set_presence_state(self, state):
        previous_turn = self.turn_key
        party_id = state.get("party_id") if state.get("in_party") else ""
        self._state = state
        self._party_id = party_id
        self.refresh_stop_list()
        role = own_role(state.get("role"))
        if role != self._role:
            self._role = role
            self._fill_phases()
            if not self._running:
                self._render_queue_config()
        timing = state.get("turn_timing")
        if timing and timing.phase.name == "day":
            self.seconds_spin.setMaximum(timing.duration_seconds)
        self.turn_timing = timing if timing and timing.party_id == party_id else None
        self._acted = (self.turn_key == previous_turn and self._acted) or bool(state.get("finish_off_acted"))
        if self.turn_key != previous_turn:
            if not self._running:
                self.set_status("")
            self.set_schedule(None)
        self._stale = state.get("stale", False)
        targets = state.get("finish_off_targets", ())
        self._targets = targets
        self.location_label.setVisible(bool(state.get("location")) or not party_id)
        self._all_players = tuple(dict.fromkeys((*targets, *(state.get("players") or ()))))
        self._refresh_targets()
        self.phase_label.set_message(self._phase_message(party_id))
        timing = self.turn_timing
        warning = ""
        if timing and timing.phase.is_open and not self._stale and not timing.observed_live:
            warning = "The turn start was estimated from the log." if timing.estimated else "The log has no usable start time for this turn."
        self.timing_warning.set_message(warning)
        self.timing_warning.setVisible(bool(warning))
        self._apply_default_offset()
        super().set_presence_state(state)
        if not party_id:
            self.party_label.set_message("")

    def _phase_message(self, party_id):
        return phase_message(self.turn_timing, party_id, stale=self._stale, acted=self._acted)

    def lock_turn(self):
        self._acted = True
        self._sync_start()
        self.phase_label.set_message(self._phase_message(self.turn_timing.party_id))

    def set_available_players(self, players):
        super().set_available_players(players)
        self._sync_start()

    def _mark_manual_offset(self):
        self._automatic_offset = False

    def _reset_offset(self):
        self._automatic_offset = True
        self._apply_default_offset()

    def _apply_default_offset(self):
        if self._automatic_offset:
            timing = self.turn_timing
            with QSignalBlocker(self.offset_spin):
                self.offset_spin.setValue(timing.default_offset_ms if timing else LIVE_OFFSET_MS)

    def reset_selection_to_default(self):
        super().reset_selection_to_default()
        self.phase_combo.setCurrentIndex(0)
        self._reset_offset()

    def _finish_clicked(self):
        if self._can_finish():
            self.offset_spin.interpretText()
            offset_ms = None if self._automatic_offset else self.offset_spin.value()
            self.finish_requested.emit({"target": self.targets_combo.currentText(), "offset_ms": offset_ms})

    def set_schedule(self, click_at):
        if click_at is not None:
            local_time = datetime.fromtimestamp(time.time() + click_at - time.monotonic())
            if self.turn_timing and self.turn_timing.estimated:
                self.schedule_label.set_message(Message("Approximate send time {time}", time=local_time.strftime("%H:%M:%S")))
            else:
                clock = local_time.strftime("%H:%M:%S.%f")[:-3]
                self.schedule_label.set_message(Message("Click will be performed at {time}", time=clock))
        else:
            self.schedule_label.set_message("")
        self.schedule_label.setVisible(click_at is not None)

    def set_running(self, running):
        super().set_running(running)
        if not running:
            self.set_schedule(None)

    def set_status(self, text, is_error=False):
        self.set_fast_status(text, is_error)
