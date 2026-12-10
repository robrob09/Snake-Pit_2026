from datetime import datetime
import time

from PyQt5.QtCore import QSignalBlocker, Qt
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSpinBox

from core.finish_off import LIVE_OFFSET_MS, MAX_OFFSET_MS, MIN_OFFSET_MS
from core.messages import Message
from core.refresh import REFRESH_STEP_MS

from .controls import ResponsiveRow
from .language import MessageLabel
from .session_page import SessionPage


_NIGHT_LABELS = {
    "boss": "Boss turn · {minutes} min",
    "commissioner": "Commissioner turn · {minutes} min",
    "yakuza": "Yakuza turn · {minutes} min",
    "lawyer": "Lawyer turn · {minutes} min",
}


class FinishOffPage(SessionPage):
    def __init__(self, icon_paths, language=None):
        self._automatic_offset = True
        self.turn_timing = None
        self._stale = False
        self._acted = False
        self._targets = ()
        super().__init__(icon_paths, language)

    def _build_ui(self):
        super()._build_ui()
        self.phase_label = MessageLabel(self.language)
        self.phase_label.setWordWrap(True)
        root = self.form_layout
        root.insertWidget(root.indexOf(self.blocks_grid_widget), self.phase_label)

        offset_row = ResponsiveRow()
        offset_value = QHBoxLayout()
        offset_row.row.addLayout(offset_value)
        self.offset_label = QLabel()
        self.offset_label.setWordWrap(True)
        self.offset_spin = QSpinBox()
        self.offset_spin.setRange(MIN_OFFSET_MS, MAX_OFFSET_MS)
        self.offset_spin.setSingleStep(REFRESH_STEP_MS)
        self.offset_spin.setMinimumWidth(90)
        self.offset_spin.setKeyboardTracking(False)
        self.offset_spin.setValue(LIVE_OFFSET_MS)
        self.offset_label.setBuddy(self.offset_spin)
        offset_value.addWidget(self.offset_label)
        offset_value.addWidget(self.offset_spin)
        self.offset_unit = QLabel()
        offset_value.addWidget(self.offset_unit)

        self.reset_offset_button = QPushButton()
        self.reset_offset_button.setObjectName("secondaryButton")
        self.reset_offset_button.clicked.connect(self._reset_offset)
        offset_row.row.addWidget(self.reset_offset_button, 0, Qt.AlignLeft)
        offset_row.row.addStretch(1)
        self.targets_block.layout().addWidget(offset_row)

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

    def _retranslate(self):
        super()._retranslate()
        tr = self.language.text
        self.offset_label.setText(tr("Offset"))
        self.offset_unit.setText(tr("ms"))
        self.offset_spin.setToolTip(tr("Milliseconds before or after the estimated end of the turn"))
        self.reset_offset_button.setText(tr("Reset offset"))
        self.reset_offset_button.setAccessibleName(tr("Use the automatic offset"))
        self.reset_offset_button.setToolTip(tr("Use the automatic offset"))
        self.schedule_label.setToolTip(tr("Scheduled send time in your local time zone"))

    def _can_start(self):
        return (
            super()._can_start() and not (self._stale or self._acted)
            and self.turn_timing is not None and self.turn_timing.phase.is_open
            and self.turn_timing.started_at is not None and self.targets_combo.currentIndex() >= 0
        )

    def _sync_start(self):
        self.start_button.setEnabled(self._can_start())

    def _sync_control_states(self):
        super()._sync_control_states()
        self.offset_spin.setEnabled(not self._running)
        self.reset_offset_button.setEnabled(not self._running)

    def _set_party_controls_visible(self, visible, *, clear_status=False):
        available = (
            visible and not self._stale and not self._acted and bool(self._targets)
            and self.turn_timing is not None and self.turn_timing.phase.is_open
        )
        if not available:
            self.targets_combo.hidePopup()
        super()._set_party_controls_visible(available, clear_status=False)
        self.target_mode_row_widget.hide()
        self.actions_block.setVisible(available)

    @property
    def turn_key(self):
        return self.turn_timing.key if self.turn_timing else None

    def set_presence_state(self, state):
        previous_turn = self.turn_key
        party_id = state.get("party_id") if state.get("in_party") else ""
        timing = state.get("turn_timing")
        self.turn_timing = timing if timing and timing.party_id == party_id else None
        self._acted = (self.turn_key == previous_turn and self._acted) or bool(state.get("finish_off_acted"))
        if self.turn_key != previous_turn:
            self.set_status("")
            self.set_schedule(None)
        self._stale = state.get("stale", False)
        targets = state.get("finish_off_targets", ())
        if targets != self._targets:
            self._targets = targets
            self.set_available_players(targets)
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
        timing = self.turn_timing
        if not party_id:
            return ""
        if self._stale or timing is None:
            return "Waiting for a fresh game log."
        phase = timing.phase
        if phase.is_open:
            text = "Day {number} · {minutes} min" if phase.name == "day" else _NIGHT_LABELS.get(phase.name, "Night · {minutes} min")
            caption = Message(text, number=phase.number, minutes=timing.duration_seconds // 60)
            return Message("{phase} · Already acted", phase=caption) if self._acted else caption
        if phase.name == "closed":
            return Message("Day {number} has ended.", number=phase.number)
        if phase.name in {"auto_night", "night_closed"}:
            return "Waiting for the next turn."
        if phase.name == "over":
            return "Game is over."
        return "The first game day has not started yet."

    def lock_turn(self):
        self._acted = True
        self._set_party_controls_visible(False)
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
        self._reset_offset()

    def _start_clicked(self):
        if self._can_start():
            self.offset_spin.interpretText()
            offset_ms = None if self._automatic_offset else self.offset_spin.value()
            self.start_requested.emit({"target": self.targets_combo.currentText(), "offset_ms": offset_ms})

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
