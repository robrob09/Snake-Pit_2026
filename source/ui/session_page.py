from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from core.refresh import DEFAULT_REFRESH_MS, MAX_REFRESH_MS, REFRESH_STEP_MS

from .game_status import set_game_status
from .queue_table import TargetQueueTable


class SessionPage(QWidget):
    BLOCKED_TOOLTIP_TEXT = "Break the process to edit targets."
    ROLE_COLOR_NEUTRAL = "#4b5563"
    ROLE_COLOR_POSITIVE = "#2e7d32"
    ROLE_COLOR_NEGATIVE = "#8e3b46"
    ROLE_COLOR_THIRD = "#6d4c9a"
    POSITIVE_ROLES = {
        "честный",
        "комиссар",
        "сержант",
        "всб",
        "телохранитель",
        "шериф",
    }
    NEGATIVE_ROLES = {
        "босс",
        "мафия",
        "хулиган",
        "адвокат",
    }
    THIRD_PARTY_ROLES = {
        "ниндзя якудза",
        "ниндзя",
        "самурай",
        "самурай якудза",
        "маньяк",
    }

    start_requested = pyqtSignal(object)
    stop_requested = pyqtSignal()
    reset_requested = pyqtSignal()
    interval_changed = pyqtSignal(int)
    emergency_setup_requested = pyqtSignal()
    mode_switched = pyqtSignal(str)
    edit_blocked = pyqtSignal(str)

    def __init__(self, icon_paths=None):
        super().__init__()
        self.icon_paths = icon_paths or {}
        self.queue_targets = []
        self.is_in_party = False
        self._running = False
        self._single_target = ""
        self._last_mode_index = 0
        self._last_target_index = -1
        self._build_ui()
        self._set_presence(in_game=False, in_party=False, party_id="", role="", location="")
        self._last_mode_index = self.target_mode_combo.currentIndex()
        self._apply_mode_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 12, 18, 18)
        root.setSpacing(10)
        root.setAlignment(Qt.AlignTop)

        self.status_grid_widget = QWidget()
        self.status_grid_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        status_grid = QGridLayout(self.status_grid_widget)
        status_grid.setContentsMargins(0, 0, 0, 0)
        status_grid.setHorizontalSpacing(14)
        status_grid.setVerticalSpacing(8)
        status_grid.setRowMinimumHeight(0, 36)
        status_grid.setRowMinimumHeight(1, 36)
        for col in range(3):
            status_grid.setColumnStretch(col, 1)

        self.in_game_label = QLabel("")
        self.in_game_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.in_game_label.setToolTip("HTTP round-trip time to the game server")
        status_grid.addWidget(self.in_game_label, 0, 0, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)

        self.party_label = QLabel("")
        self.party_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        status_grid.addWidget(self.party_label, 0, 1, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)

        self.role_label = QLabel("")
        self.role_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        status_grid.addWidget(self.role_label, 0, 2, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)

        self.location_label = QLabel("-")
        self.location_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        status_grid.addWidget(self.location_label, 1, 0, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)

        interval_block = QWidget()
        interval_layout = QHBoxLayout(interval_block)
        interval_layout.setContentsMargins(0, 0, 0, 0)
        interval_layout.setSpacing(8)
        interval_layout.addWidget(QLabel("Refresh interval:"), 0, Qt.AlignVCenter)

        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(REFRESH_STEP_MS, MAX_REFRESH_MS)
        self.interval_spin.setSingleStep(REFRESH_STEP_MS)
        self.interval_spin.setValue(DEFAULT_REFRESH_MS)
        self.interval_spin.setSuffix("")
        self.interval_spin.setMaximumWidth(120)
        self.interval_spin.valueChanged.connect(self.interval_changed.emit)
        interval_layout.addWidget(self.interval_spin, 0, Qt.AlignVCenter)
        interval_layout.addWidget(QLabel("ms"), 0, Qt.AlignVCenter)
        interval_layout.addStretch(1)

        status_grid.addWidget(interval_block, 1, 1, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)

        self.bottom_right_label = QLabel("")
        self.bottom_right_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        status_grid.addWidget(self.bottom_right_label, 1, 2, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)

        root.addWidget(self.status_grid_widget, 0, Qt.AlignTop)

        self.target_mode_row_widget = QWidget()
        target_mode_row = QHBoxLayout(self.target_mode_row_widget)
        target_mode_row.setContentsMargins(0, 0, 0, 0)
        target_mode_row.setSpacing(8)
        target_mode_row.addWidget(QLabel("Target mode"))

        self.target_mode_combo = QComboBox()
        self.target_mode_combo.setMaximumWidth(220)
        self.target_mode_combo.addItem("Single once (A)", "A")
        self.target_mode_combo.addItem("Single loop (B)", "B")
        self.target_mode_combo.addItem("Multiple targets (C)", "C")
        self.target_mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.target_mode_combo.installEventFilter(self)
        target_mode_row.addWidget(self.target_mode_combo)
        target_mode_row.addStretch(1)
        root.addWidget(self.target_mode_row_widget, 0, Qt.AlignTop)

        self.targets_block = QFrame()
        self.targets_block.setObjectName("sessionBlock")
        self.targets_block.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        targets_layout = QVBoxLayout(self.targets_block)
        targets_layout.setContentsMargins(10, 10, 10, 10)
        targets_layout.setSpacing(8)

        self.target_controls_widget = QWidget()
        target_controls_layout = QHBoxLayout(self.target_controls_widget)
        target_controls_layout.setContentsMargins(0, 0, 0, 0)
        target_controls_layout.setSpacing(8)

        self.target_label = QLabel("Target")
        self.target_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        target_controls_layout.addWidget(self.target_label, 0, Qt.AlignVCenter)

        self.targets_combo = QComboBox()
        self.targets_combo.setMinimumWidth(260)
        self.targets_combo.setMaximumWidth(380)
        self.targets_combo.currentIndexChanged.connect(self._on_target_combo_changed)
        self.targets_combo.installEventFilter(self)
        target_controls_layout.addWidget(self.targets_combo, 0, Qt.AlignTop)
        self.target_label.setMinimumHeight(self.targets_combo.sizeHint().height())

        self.add_button = QPushButton("Add")
        self.add_button.setMaximumWidth(72)
        self.add_button.setObjectName("secondaryButton")
        self.add_button.clicked.connect(self._add_target)
        self.add_button.installEventFilter(self)
        target_controls_layout.addWidget(self.add_button, 0, Qt.AlignTop)

        self.reset_button = QPushButton("Reset")
        self.reset_button.setMaximumWidth(72)
        self.reset_button.setObjectName("secondaryButton")
        self.reset_button.clicked.connect(self._reset_targets)
        self.reset_button.installEventFilter(self)
        target_controls_layout.addWidget(self.reset_button, 0, Qt.AlignTop)
        target_controls_layout.addStretch(1)

        targets_layout.addWidget(self.target_controls_widget, 0, Qt.AlignTop)

        self.queue_table = TargetQueueTable(trash_icon_path=self.icon_paths.get("trash", ""))
        self.queue_table.remove_requested.connect(self._remove_target_at)
        self.queue_table.interaction_blocked.connect(lambda: self._notify_edit_blocked(self.queue_table))
        self.queue_table.installEventFilter(self)
        self.queue_table.viewport().installEventFilter(self)
        targets_layout.addWidget(self.queue_table, 0, Qt.AlignTop)

        self.next_target_label = QLabel("Next target: -")
        targets_layout.addWidget(self.next_target_label, 0, Qt.AlignTop)

        self.actions_block = QFrame()
        self.actions_block.setObjectName("sessionBlock")
        self.actions_block.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.actions_layout = QVBoxLayout(self.actions_block)
        self.actions_layout.setContentsMargins(10, 10, 10, 12)
        self.actions_layout.setSpacing(6)

        self.start_stop_row_widget = QWidget()
        start_stop_row = QHBoxLayout(self.start_stop_row_widget)
        start_stop_row.setContentsMargins(0, 0, 0, 0)
        start_stop_row.setSpacing(8)

        self.start_button = QPushButton("Start")
        self.start_button.setObjectName("primaryButton")
        self.start_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.start_button.clicked.connect(self._start_clicked)
        start_stop_row.addWidget(self.start_button, 1)

        self.stop_button = QPushButton("Stop")
        self.stop_button.setObjectName("dangerButton")
        self.stop_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.stop_button.clicked.connect(self.stop_requested.emit)
        self.stop_button.setEnabled(False)
        start_stop_row.addWidget(self.stop_button, 1)

        self.actions_layout.addWidget(self.start_stop_row_widget, 0, Qt.AlignTop)

        self.emergency_row_widget = QWidget()
        emergency_row = QHBoxLayout(self.emergency_row_widget)
        emergency_row.setContentsMargins(0, 0, 0, 0)
        emergency_row.setSpacing(8)

        emergency_row.addStretch(1)
        self.emergency_label = QLabel("Emergency key")
        emergency_row.addWidget(self.emergency_label)

        self.emergency_button = QPushButton("F12")
        self.emergency_button.setMaximumWidth(130)
        self.emergency_button.setObjectName("secondaryButton")
        self.emergency_button.clicked.connect(self.emergency_setup_requested.emit)
        emergency_row.addWidget(self.emergency_button)
        emergency_row.addStretch(1)

        self.actions_layout.addWidget(self.emergency_row_widget, 0, Qt.AlignTop)

        self.blocks_grid_widget = QWidget()
        blocks_grid = QGridLayout(self.blocks_grid_widget)
        blocks_grid.setContentsMargins(0, 0, 0, 0)
        blocks_grid.setHorizontalSpacing(10)
        blocks_grid.setVerticalSpacing(10)
        for col in range(3):
            blocks_grid.setColumnStretch(col, 1)

        blocks_grid.addWidget(self.targets_block, 0, 0, 1, 2)
        blocks_grid.addWidget(self.actions_block, 1, 0, 1, 2)
        root.addWidget(self.blocks_grid_widget, 0, Qt.AlignTop)

        self.status_label = QLabel("")
        self.status_label.setObjectName("statusLabel")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label, 0, Qt.AlignTop)

        root.addStretch(1)

    def _mode(self):
        return self.target_mode_combo.currentData()

    def _selected_target(self):
        return self._single_target.strip()

    def _render_queue_config(self):
        if self._mode() == "C":
            self.queue_table.set_queue_config(self.queue_targets)
            self.set_next_target(self.queue_targets[0] if self.queue_targets else "")
        else:
            self.set_next_target(self._selected_target())

    def _apply_mode_ui(self):
        queue_mode = self._mode() == "C"
        self.add_button.setVisible(queue_mode)
        self.queue_table.setVisible(queue_mode)
        self.queue_table.set_removable(queue_mode and not self._running)
        self._sync_control_states()
        self._render_queue_config()

    def _sync_actions_block_height(self):
        visible_rows = []
        if not self.start_stop_row_widget.isHidden():
            visible_rows.append(self.start_stop_row_widget.sizeHint().height())
        if not self.emergency_row_widget.isHidden():
            visible_rows.append(self.emergency_row_widget.sizeHint().height())

        spacing = self.actions_layout.spacing() if len(visible_rows) > 1 else 0
        margins = self.actions_layout.contentsMargins()
        total_height = sum(visible_rows) + spacing + margins.top() + margins.bottom() + 4
        self.actions_block.setFixedHeight(max(total_height, 1))

    def _sync_control_states(self):
        has_party_controls = self.is_in_party
        mode = self._mode()
        queue_mode = mode == "C"

        start_enabled = self._can_start()
        stop_enabled = has_party_controls and self._running

        self.start_button.setEnabled(start_enabled)
        self.stop_button.setEnabled(stop_enabled)
        self.start_button.setToolTip("Already started" if has_party_controls and self._running else "")
        self.stop_button.setToolTip("Not started" if has_party_controls and not self._running else "")

        self.target_mode_combo.setEnabled(has_party_controls)
        self.targets_combo.setEnabled(has_party_controls)
        self.add_button.setEnabled(has_party_controls and queue_mode)
        self.reset_button.setEnabled(has_party_controls)
        self.interval_spin.setEnabled(not self._running)

        self.queue_table.setEnabled(has_party_controls and queue_mode)
        queue_edit_blocked = self._running and queue_mode and has_party_controls
        self.queue_table.set_removable(queue_mode and not self._running)
        self.queue_table.set_interaction_blocked(queue_edit_blocked, self.BLOCKED_TOOLTIP_TEXT if queue_edit_blocked else "")

        controls_blocked = self._running and has_party_controls
        self._set_edit_block_visual(self.targets_combo, controls_blocked)
        self._set_edit_block_visual(self.add_button, controls_blocked and queue_mode)
        self._set_edit_block_visual(self.reset_button, controls_blocked)
        self._set_edit_block_visual(self.queue_table, controls_blocked and queue_mode)
        self._set_edit_block_visual(self.queue_table.viewport(), controls_blocked and queue_mode)

        blocked_tip = self.BLOCKED_TOOLTIP_TEXT if self._running else ""
        self.target_mode_combo.setToolTip(blocked_tip)
        self.targets_combo.setToolTip(blocked_tip)
        self.add_button.setToolTip(blocked_tip if queue_mode else "")
        self.reset_button.setToolTip(blocked_tip)
        self.queue_table.setToolTip(blocked_tip if queue_mode and self._running else "")

    def _can_start(self):
        return self.is_in_party and not self._running

    def _notify_edit_blocked(self, widget=None):
        target_widget = widget if widget is not None else self
        QToolTip.showText(QCursor.pos(), self.BLOCKED_TOOLTIP_TEXT, target_widget)

    @staticmethod
    def _normalize_role(role):
        return str(role or "").strip().casefold()

    def _role_color(self, role):
        normalized = self._normalize_role(role)
        if normalized in self.POSITIVE_ROLES:
            return self.ROLE_COLOR_POSITIVE
        if normalized in self.NEGATIVE_ROLES:
            return self.ROLE_COLOR_NEGATIVE
        if normalized in self.THIRD_PARTY_ROLES:
            return self.ROLE_COLOR_THIRD
        return self.ROLE_COLOR_NEUTRAL

    @staticmethod
    def _set_edit_block_visual(widget, blocked):
        widget.setProperty("editBlocked", blocked)
        widget.setCursor(Qt.ForbiddenCursor if blocked else Qt.ArrowCursor)
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()

    def _clear_combo_selection(self):
        self.targets_combo.blockSignals(True)
        self.targets_combo.setCurrentIndex(-1)
        self.targets_combo.blockSignals(False)
        self._last_target_index = -1

    def clear_targets(self, reset_mode=False, clear_status=False):
        self.queue_targets = []
        self._single_target = ""
        self._clear_combo_selection()
        if reset_mode:
            self.target_mode_combo.blockSignals(True)
            self.target_mode_combo.setCurrentIndex(0)
            self.target_mode_combo.blockSignals(False)
            self._last_mode_index = 0
        self._apply_mode_ui()
        if clear_status:
            self.status_label.setText("")

    def _on_mode_changed(self):
        if self._running:
            self.target_mode_combo.blockSignals(True)
            self.target_mode_combo.setCurrentIndex(self._last_mode_index)
            self.target_mode_combo.blockSignals(False)
            self._notify_edit_blocked(self.target_mode_combo)
            return

        self.clear_targets(reset_mode=False, clear_status=True)
        self._last_mode_index = self.target_mode_combo.currentIndex()
        self.mode_switched.emit(self._mode())

    def _on_target_combo_changed(self):
        if self._running:
            self.targets_combo.blockSignals(True)
            self.targets_combo.setCurrentIndex(self._last_target_index)
            self.targets_combo.blockSignals(False)
            self._notify_edit_blocked(self.targets_combo)
            return

        self._last_target_index = self.targets_combo.currentIndex()
        self._single_target = self.targets_combo.currentText().strip()
        if self._mode() in ("A", "B"):
            self.set_next_target(self._single_target)

    def _add_target(self):
        if self._running:
            self._notify_edit_blocked(self.add_button)
            return
        if self._mode() != "C":
            return

        name = self.targets_combo.currentText().strip()
        if not name:
            return

        self.queue_targets.append(name)
        self._render_queue_config()

    def _remove_target_at(self, row):
        if self._running:
            self._notify_edit_blocked(self.queue_table)
            return
        if self._mode() != "C":
            return
        if row < 0 or row >= len(self.queue_targets):
            return

        self.queue_targets.pop(row)
        self._render_queue_config()

    def _reset_targets(self):
        if self._running:
            self._notify_edit_blocked(self.reset_button)
            return
        self.clear_targets(reset_mode=False, clear_status=True)
        self.reset_requested.emit()

    def _start_clicked(self):
        mode = self._mode()
        if mode in ("A", "B"):
            target = self._selected_target()
            targets = [target] if target else []
        else:
            targets = self.queue_targets.copy()
        payload = {"mode": mode, "targets": targets}
        self.start_requested.emit(payload)

    def set_available_players(self, players):
        desired = self._selected_target()

        self.targets_combo.blockSignals(True)
        self.targets_combo.clear()
        self.targets_combo.addItems(players)

        if desired:
            index = self.targets_combo.findText(desired)
            if index >= 0:
                self.targets_combo.setCurrentIndex(index)
                self._last_target_index = index
            else:
                self.targets_combo.setCurrentIndex(-1)
                self._last_target_index = -1
        else:
            self.targets_combo.setCurrentIndex(-1)
            self._last_target_index = -1

        self.targets_combo.blockSignals(False)

        if self.targets_combo.currentIndex() >= 0:
            self._single_target = self.targets_combo.currentText().strip()

        if self._mode() in ("A", "B") and not self._running:
            self.set_next_target(self._selected_target())

    def set_presence_state(self, state):
        self._set_presence(
            in_game=state.get("in_game", False),
            in_party=state.get("in_party", False),
            party_id=state.get("party_id", ""),
            role=state.get("role", ""),
            location=state.get("location", ""),
            ping_ms=state.get("ping_ms"),
        )

    def _set_presence(self, in_game, in_party, party_id, role, location, ping_ms=None):
        set_game_status(self.in_game_label, in_game, ping_ms)

        if in_party:
            self.party_label.setText(f"In party: {party_id or '-'}")
            self.role_label.setText(f"Role: {role or '-'}")
            self.role_label.setStyleSheet(f"color: {self._role_color(role)}; font-weight: 600;")
        else:
            self.party_label.setText("Not in party")
            self.role_label.setText("")
            self.role_label.setStyleSheet("")

        self.location_label.setText(location or "-")
        self._set_party_controls_visible(in_party)

    def _set_party_controls_visible(self, visible, *, clear_status=True):
        self.is_in_party = visible
        self.target_mode_row_widget.setVisible(visible)
        self.targets_block.setVisible(visible)

        self.start_stop_row_widget.setVisible(visible)
        self.emergency_row_widget.setVisible(True)
        self.start_button.setVisible(visible)
        self.stop_button.setVisible(visible)

        if not visible and clear_status:
            self.status_label.setText("")

        self._sync_control_states()
        self._sync_actions_block_height()

    def set_fast_status(self, text, is_error=False):
        color = "#b71c1c" if is_error else "#263238"
        self.status_label.setStyleSheet(f"color: {color};")
        self.status_label.setText(text)

    def set_next_target(self, target):
        if target:
            self.next_target_label.setText(f"Next target: <b>{target}</b>")
        else:
            self.next_target_label.setText("Next target: -")

    def set_emergency_caption(self, text):
        self.emergency_button.setText(text)

    def set_running(self, running):
        self._running = running
        self._sync_control_states()

    def set_interval_value(self, value):
        self.interval_spin.blockSignals(True)
        self.interval_spin.setValue(value)
        self.interval_spin.blockSignals(False)

    def set_queue_state(self, queue_state):
        if self._mode() == "C":
            self.queue_table.set_queue_state(queue_state)
        self.set_next_target(queue_state.get("next_target", ""))

    def refresh_targets_view(self):
        self._render_queue_config()

    def reset_selection_to_default(self):
        self.clear_targets(reset_mode=True, clear_status=True)
        self.set_running(False)

    def eventFilter(self, obj, event):
        if self._running and self.is_in_party:
            guarded = {
                self.target_mode_combo,
                self.targets_combo,
                self.add_button,
                self.reset_button,
                self.queue_table,
                self.queue_table.viewport(),
            }
            if obj in guarded:
                if event.type() in (QEvent.Enter, QEvent.HoverEnter):
                    self._notify_edit_blocked(obj)
                    return False
                if event.type() in (
                    QEvent.MouseButtonPress,
                    QEvent.MouseButtonDblClick,
                    QEvent.Wheel,
                    QEvent.KeyPress,
                    QEvent.ContextMenu,
                ):
                    self._notify_edit_blocked(obj)
                    return True
        return super().eventFilter(obj, event)
