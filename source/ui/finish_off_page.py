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


class FinishOffPage(SessionPage):
    def __init__(self, icon_paths, language=None):
        self._automatic_offset = True
        self.day_timing = None
        self._stale = False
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
        self.offset_spin.setToolTip(tr("Milliseconds before or after the estimated end of the day"))
        self.reset_offset_button.setText(tr("Reset offset"))
        self.reset_offset_button.setAccessibleName(tr("Use the automatic offset"))
        self.reset_offset_button.setToolTip(tr("Use the automatic offset"))
        self.schedule_label.setToolTip(tr("Scheduled send time in your local time zone"))

    def _can_start(self):
        return (
            super()._can_start() and not self._stale and self.day_timing is not None
            and self.day_timing.started_at is not None and self.targets_combo.currentIndex() >= 0
        )

    def _sync_start(self):
        self.start_button.setEnabled(self._can_start())

    def _sync_control_states(self):
        super()._sync_control_states()
        self.offset_spin.setEnabled(not self._running)
        self.reset_offset_button.setEnabled(not self._running)

    def _set_party_controls_visible(self, visible, *, clear_status=False):
        available = visible and self.day_timing is not None and self.day_timing.phase.name == "day"
        super()._set_party_controls_visible(available, clear_status=clear_status)
        self.target_mode_row_widget.hide()
        self.actions_block.setVisible(available)

    @property
    def day_key(self):
        day = self.day_timing
        return (day.party_id, day.phase.number) if day and day.phase.number else None

    def set_presence_state(self, state):
        previous_day = self.day_key
        party_id = state.get("party_id") if state.get("in_party") else ""
        day = state.get("day_timing")
        self.day_timing = day if day and day.party_id == party_id else None
        if self.day_key != previous_day:
            self.set_status("")
            self.set_schedule(None)
        self._stale = state.get("stale", False)
        day = self.day_timing
        phase = day.phase.name if day else "waiting"
        if not party_id:
            text = ""
        elif self._stale or day is None:
            text = "Waiting for a fresh game log."
        elif phase == "day":
            text = Message("Day {number} · {minutes} min", number=day.phase.number, minutes=day.duration_seconds // 60)
        elif phase == "night":
            text = "It is night."
        elif phase == "closed":
            text = Message("Day {number} has ended.", number=day.phase.number)
        elif phase == "over":
            text = "Game is over."
        else:
            text = "The first game day has not started yet."
        self.phase_label.set_message(text)
        if phase == "day" and not self._stale and not day.observed_live:
            warning = "The day start was estimated from the log." if day.estimated else "The log has no usable start time for this day."
        else:
            warning = ""
        self.timing_warning.set_message(warning)
        self.timing_warning.setVisible(bool(warning))
        self._apply_default_offset()
        super().set_presence_state(state)
        if not party_id:
            self.party_label.set_message("")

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
            day = self.day_timing
            with QSignalBlocker(self.offset_spin):
                self.offset_spin.setValue(day.default_offset_ms if day else LIVE_OFFSET_MS)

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
            if self.day_timing and self.day_timing.estimated:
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
