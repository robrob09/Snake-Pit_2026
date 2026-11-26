from datetime import datetime
import time

from PyQt5.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSpinBox

from core.finish_off import LIVE_OFFSET_MS, MAX_OFFSET_MS, MIN_OFFSET_MS

from .session_page import SessionPage


class FinishOffPage(SessionPage):
    offset_changed = pyqtSignal(object)

    def __init__(self, icon_paths, saved_offset=None):
        if type(saved_offset) is not int or not MIN_OFFSET_MS <= saved_offset <= MAX_OFFSET_MS:
            saved_offset = None
        self._saved_offset = saved_offset
        self._automatic_offset = saved_offset is None
        self.day_timing = None
        self._stale = False
        super().__init__(icon_paths)

    def _build_ui(self):
        super()._build_ui()
        self.next_target_label.hide()
        self.status_label.setTextFormat(Qt.PlainText)

        self.phase_label = QLabel("The first game day has not started yet.")
        self.phase_label.setWordWrap(True)
        root = self.form_layout
        root.insertWidget(root.indexOf(self.blocks_grid_widget), self.phase_label)

        offset_row = QHBoxLayout()
        offset_label = QLabel("Time offset")
        self.offset_spin = QSpinBox()
        self.offset_spin.setRange(MIN_OFFSET_MS, MAX_OFFSET_MS)
        self.offset_spin.setSingleStep(1)
        self.offset_spin.setSuffix(" ms")
        self.offset_spin.setMinimumWidth(112)
        self.offset_spin.setKeyboardTracking(False)
        self.offset_spin.setValue(LIVE_OFFSET_MS if self._automatic_offset else self._saved_offset)
        self.offset_spin.setToolTip("Milliseconds before or after the estimated end of the day")
        offset_label.setBuddy(self.offset_spin)
        offset_row.addWidget(offset_label)
        offset_row.addWidget(self.offset_spin)

        self.reset_offset_button = QPushButton("Reset to default")
        self.reset_offset_button.setObjectName("secondaryButton")
        self.reset_offset_button.clicked.connect(self._reset_offset)
        offset_row.addStretch(1)
        self.targets_block.layout().addLayout(offset_row)
        self.targets_block.layout().addWidget(self.reset_offset_button, alignment=Qt.AlignLeft)

        self.timing_warning = QLabel("The exact end time of this day cannot be calculated.")
        self.timing_warning.setStyleSheet("color: #8a6d00;")
        self.timing_warning.setWordWrap(True)
        self.timing_warning.hide()
        self.targets_block.layout().addWidget(self.timing_warning)

        self.schedule_label = QLabel()
        self.schedule_label.setWordWrap(True)
        self.schedule_label.setToolTip("Scheduled send time in your local time zone")
        self.targets_block.layout().addWidget(self.schedule_label)
        self.set_schedule(None)

        self.offset_spin.lineEdit().textEdited.connect(self._mark_manual_offset)
        self.offset_spin.valueChanged.connect(self._change_offset)
        self.offset_spin.editingFinished.connect(self._save_manual_offset)
        self.targets_combo.currentIndexChanged.connect(self._sync_start)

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

    def set_presence_state(self, state):
        self.day_timing = state.get("day_timing")
        self._stale = state.get("stale", False)
        day = self.day_timing
        phase = day.phase.name if day else "waiting"
        if self._stale:
            text = "Waiting for a fresh game log."
        elif phase == "day":
            text = f"Day {day.phase.number} · {day.duration_seconds // 60} min"
        elif phase == "night":
            text = "It is night."
        elif phase == "closed":
            text = f"Day {day.phase.number} has ended."
        elif phase == "over":
            text = "Game is over."
        else:
            text = "The first game day has not started yet."
        self.phase_label.setText(text)
        self.timing_warning.setVisible(phase == "day" and not day.observed_live)
        self._apply_default_offset()
        super().set_presence_state(state)

    def set_available_players(self, players):
        super().set_available_players(players)
        self._sync_start()

    def _apply_default_offset(self):
        if self._automatic_offset:
            day = self.day_timing
            with QSignalBlocker(self.offset_spin):
                self.offset_spin.setValue(day.default_offset_ms if day else LIVE_OFFSET_MS)

    def _mark_manual_offset(self):
        self._automatic_offset = False

    def _change_offset(self):
        self._mark_manual_offset()
        self._save_manual_offset()

    def _save_manual_offset(self):
        if not self._automatic_offset and self._saved_offset != self.offset_spin.value():
            self._saved_offset = self.offset_spin.value()
            self.offset_changed.emit(self._saved_offset)

    def _reset_offset(self):
        self._automatic_offset = True
        if self._saved_offset is not None:
            self._saved_offset = None
            self.offset_changed.emit(None)
        self._apply_default_offset()

    def _start_clicked(self):
        if self._can_start():
            self.offset_spin.interpretText()
            self._save_manual_offset()
            offset_ms = None if self._automatic_offset else self.offset_spin.value()
            self.start_requested.emit({"target": self.targets_combo.currentText(), "offset_ms": offset_ms})

    def set_schedule(self, click_at):
        if click_at is not None:
            local_time = datetime.fromtimestamp(time.time() + click_at - time.monotonic())
            self.schedule_label.setText(f"Click will be performed at {local_time.strftime('%H:%M:%S.%f')[:-3]}")
        else:
            self.schedule_label.clear()
        self.schedule_label.setVisible(click_at is not None)

    def set_running(self, running):
        super().set_running(running)
        if not running:
            self.set_schedule(None)

    def set_status(self, text, is_error=False):
        self.set_fast_status(text, is_error)
