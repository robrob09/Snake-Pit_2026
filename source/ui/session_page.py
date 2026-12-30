from PyQt5.QtCore import QEvent, QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyle,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .controls import ResponsiveRow, scrollable_form
from .game_status import GameStatusGrid, set_game_status
from .language import Language, MessageLabel
from .queue_table import TargetQueueTable


class SessionPage(QWidget):
    BLOCKED_TOOLTIP_TEXT = "Stop to change targets."
    TARGET_MODES = {"A": "Single once (A)", "B": "Single loop (B)", "C": "Multiple targets (C)"}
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

    def __init__(self, icon_paths=None, language=None):
        super().__init__()
        self.language = language if language is not None else Language()
        self.icon_paths = icon_paths or {}
        self.queue_targets = []
        self.queue_actions = []
        self.is_in_party = False
        self._running = False
        self._single_target = ""
        self._last_mode_index = 0
        self._last_target_index = -1
        self._build_ui()
        self._set_presence(in_game=False, in_party=False, party_id="", role="", location="")
        self._last_mode_index = self.target_mode_combo.currentIndex()
        self._apply_mode_ui()
        self.language.changed.connect(self._retranslate)
        self._retranslate()

    def _build_ui(self):
        root = self.form_layout = scrollable_form(self)
        root.setContentsMargins(18, 12, 18, 18)
        root.setSpacing(10)
        root.setAlignment(Qt.AlignTop)

        self.status_grid_widget = GameStatusGrid(self.language)
        self.in_game_label = self.status_grid_widget.in_game_label
        self.party_label = self.status_grid_widget.party_label
        self.role_label = self.status_grid_widget.role_label
        self.location_label = self.status_grid_widget.location_label
        self.interval_spin = self.status_grid_widget.interval_spin
        self.status_grid_widget.interval_changed.connect(self.interval_changed.emit)
        root.addWidget(self.status_grid_widget, 0, Qt.AlignTop)

        self.target_mode_row_widget = ResponsiveRow()
        target_mode_row = self.target_mode_row_widget.row
        self.target_mode_label = QLabel()
        self.target_mode_label.setWordWrap(True)
        target_mode_row.addWidget(self.target_mode_label)

        self.target_mode_combo = QComboBox()
        self.target_mode_combo.setMaximumWidth(240)
        self.target_mode_label.setBuddy(self.target_mode_combo)
        for key, name in self.TARGET_MODES.items():
            self.target_mode_combo.addItem(name, key)
        self.target_mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.target_mode_combo.installEventFilter(self)
        target_mode_row.addWidget(self.target_mode_combo)
        target_mode_row.addStretch(1)
        root.addWidget(self.target_mode_row_widget, 0, Qt.AlignTop)

        self.targets_block = QFrame()
        self.targets_block.setObjectName("sessionBlock")
        self.targets_block.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        targets_layout = QVBoxLayout(self.targets_block)
        targets_layout.setContentsMargins(10, 10, 10, 10)
        targets_layout.setSpacing(8)

        self.target_controls_widget = QWidget()
        self.target_controls_widget.setMaximumWidth(460)
        target_controls_layout = QHBoxLayout(self.target_controls_widget)
        target_controls_layout.setContentsMargins(0, 0, 0, 0)
        target_controls_layout.setSpacing(8)

        self.target_label = QLabel()
        self.target_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        target_controls_layout.addWidget(self.target_label, 0, Qt.AlignVCenter)

        self.targets_combo = QComboBox()
        self.targets_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.targets_combo.setMinimumContentsLength(6)
        self.targets_combo.setMaximumWidth(380)
        self.targets_combo.currentIndexChanged.connect(self._on_target_combo_changed)
        self.targets_combo.installEventFilter(self)
        self.target_label.setBuddy(self.targets_combo)
        target_controls_layout.addWidget(self.targets_combo, 1, Qt.AlignTop)
        self.target_label.setMinimumHeight(self.targets_combo.sizeHint().height())

        self.target_actions_widget = ResponsiveRow()
        # _arrange_target_row reserves the button widths only when they fit.
        # Otherwise let ResponsiveRow stack them inside the scroll viewport.
        target_actions = self.target_actions_widget.row
        self.add_button = QPushButton()
        self.add_button.setObjectName("secondaryButton")
        self.add_button.clicked.connect(self._add_target)
        self.add_button.installEventFilter(self)
        target_actions.addWidget(self.add_button)

        self.reset_button = QPushButton()
        self.reset_button.setObjectName("secondaryButton")
        self.reset_button.clicked.connect(self._reset_targets)
        self.reset_button.installEventFilter(self)
        target_actions.addWidget(self.reset_button)
        target_actions.addStretch(1)

        self.target_row = QBoxLayout(QBoxLayout.TopToBottom)
        self.target_row.setSpacing(5)
        self.target_row.addWidget(self.target_controls_widget)
        self.target_row.addWidget(self.target_actions_widget)
        targets_layout.addLayout(self.target_row)

        self.queue_table = TargetQueueTable(self.language, trash_icon_path=self.icon_paths.get("trash", ""))
        self.queue_table.remove_requested.connect(self._remove_target_at)
        self.queue_table.interaction_blocked.connect(lambda: self._notify_edit_blocked(self.queue_table))
        targets_layout.addWidget(self.queue_table, 0, Qt.AlignTop)

        self.actions_block = QFrame()
        self.actions_block.setObjectName("sessionBlock")
        self.actions_block.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.actions_layout = QVBoxLayout(self.actions_block)
        self.actions_layout.setContentsMargins(10, 10, 10, 12)
        self.actions_layout.setSpacing(6)

        self.start_stop_row_widget = QWidget()
        start_stop_row = QHBoxLayout(self.start_stop_row_widget)
        start_stop_row.setContentsMargins(0, 0, 0, 0)
        start_stop_row.setSpacing(8)

        self.start_button = QPushButton()
        self.start_button.setObjectName("primaryButton")
        self.start_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.start_button.clicked.connect(self._start_clicked)
        start_stop_row.addWidget(self.start_button, 1)

        self.stop_button = QPushButton()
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
        self.emergency_label = QLabel()
        self.emergency_label.setWordWrap(True)
        self.emergency_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        emergency_row.addWidget(self.emergency_label)

        self.emergency_button = QPushButton("F12")
        self.emergency_button.setMaximumWidth(130)
        self.emergency_button.setObjectName("secondaryButton")
        self.emergency_button.clicked.connect(self.emergency_setup_requested.emit)
        emergency_row.addWidget(self.emergency_button)
        emergency_row.addStretch(1)

        self.actions_layout.addWidget(self.emergency_row_widget, 0, Qt.AlignTop)

        self.blocks_grid_widget = QWidget()
        blocks_layout = QVBoxLayout(self.blocks_grid_widget)
        blocks_layout.setContentsMargins(0, 0, 0, 0)
        blocks_layout.setSpacing(10)
        blocks_layout.addWidget(self.targets_block)
        blocks_layout.addWidget(self.actions_block)
        root.addWidget(self.blocks_grid_widget, 0, Qt.AlignTop)

        self.status_label = MessageLabel(self.language)
        self.status_label.setObjectName("statusLabel")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label, 0, Qt.AlignTop)

        root.addStretch(1)

    def _retranslate(self):
        tr = self.language.text
        self.target_mode_label.setText(tr("Target mode"))
        with QSignalBlocker(self.target_mode_combo):
            for index, name in enumerate(self.TARGET_MODES.values()):
                self.target_mode_combo.setItemText(index, tr(name))
        self.target_label.setText(tr("Target"))
        self.add_button.setText(tr("Add"))
        self.reset_button.setText(tr("Reset"))
        self.start_button.setText(tr("Start"))
        self.stop_button.setText(tr("Stop"))
        self.emergency_label.setText(tr("Emergency key"))
        self._sync_control_states()
        self._arrange_target_row()

    def _arrange_target_row(self):
        outer = self.form_layout.contentsMargins()
        inner = self.targets_block.layout().contentsMargins()
        scrollbar = self.style().pixelMetric(QStyle.PM_ScrollBarExtent)
        available = self.width() - outer.left() - outer.right() - inner.left() - inner.right() - scrollbar - 2
        required = (
            self.target_controls_widget.minimumSizeHint().width()
            + self.target_actions_widget.horizontal_minimum_width()
            + self.target_row.spacing()
        )
        # ResponsiveRow otherwise yields all of its width to the expanding
        # player selector when the form gains a scrollbar during a resize.
        # A mode switch invalidates the layout's contentsRect until the next
        # Qt pass. The frame itself already knows its usable width.
        inside = self.targets_block.contentsRect().width() - inner.left() - inner.right()
        fits = min(available, inside) >= required
        minimum = self.target_actions_widget.horizontal_minimum_width() if fits else 0
        if self.target_actions_widget.minimumWidth() != minimum:
            self.target_actions_widget.setMinimumWidth(minimum)
        self.target_row.setStretch(0, int(fits))
        self.target_row.setDirection(QBoxLayout.LeftToRight if fits else QBoxLayout.TopToBottom)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_target_row()

    def _mode(self):
        return self.target_mode_combo.currentData()

    def _selected_target(self):
        return self._single_target.strip()

    def _render_queue_config(self):
        if self._mode() == "C":
            self.queue_table.set_queue_config(self._queue_labels(self.queue_targets, self.queue_actions))

    def _queue_labels(self, targets, actions):
        return targets

    def _selected_action(self):
        return ""

    def _apply_mode_ui(self):
        queue_mode = self._mode() == "C"
        self.add_button.setVisible(queue_mode)
        self.queue_table.setVisible(queue_mode)
        self.queue_table.set_removable(queue_mode and not self._running)
        self._sync_control_states()
        self._render_queue_config()
        self._arrange_target_row()

    def _sync_control_states(self):
        has_party_controls = self.is_in_party
        mode = self._mode()
        queue_mode = mode == "C"

        start_enabled = self._can_start()
        stop_enabled = has_party_controls and self._running

        self.start_button.setEnabled(start_enabled)
        self.stop_button.setEnabled(stop_enabled)
        tr = self.language.text
        self.start_button.setToolTip(tr("Already started") if has_party_controls and self._running else "")
        self.stop_button.setToolTip(tr("Not started") if has_party_controls and not self._running else "")

        self.target_mode_combo.setEnabled(has_party_controls)
        self.targets_combo.setEnabled(has_party_controls)
        self.add_button.setEnabled(has_party_controls and queue_mode)
        self.reset_button.setEnabled(has_party_controls)
        self.interval_spin.setEnabled(not self._running)

        self.queue_table.setEnabled(has_party_controls and queue_mode)
        queue_edit_blocked = self._running and queue_mode and has_party_controls
        self.queue_table.set_removable(queue_mode and not self._running)
        blocked_tip = tr(self.BLOCKED_TOOLTIP_TEXT) if self._running else ""
        self.queue_table.set_interaction_blocked(queue_edit_blocked, blocked_tip if queue_edit_blocked else "")

        controls_blocked = self._running and has_party_controls
        self._set_edit_block_visual(self.targets_combo, controls_blocked)
        self._set_edit_block_visual(self.add_button, controls_blocked and queue_mode)
        self._set_edit_block_visual(self.reset_button, controls_blocked)
        self._set_edit_block_visual(self.queue_table, controls_blocked and queue_mode)
        self._set_edit_block_visual(self.queue_table.viewport(), controls_blocked and queue_mode)

        self.target_mode_combo.setToolTip(blocked_tip)
        self.targets_combo.setToolTip(blocked_tip)
        self.add_button.setToolTip(blocked_tip if queue_mode else "")
        self.reset_button.setToolTip(blocked_tip)
        self.queue_table.setToolTip(blocked_tip if queue_mode and self._running else "")

    def _can_start(self):
        return self.is_in_party and not self._running

    def _notify_edit_blocked(self, widget=None):
        target_widget = widget if widget is not None else self
        QToolTip.showText(QCursor.pos(), self.language.text(self.BLOCKED_TOOLTIP_TEXT), target_widget)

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
        if widget.property("editBlocked") == blocked:
            return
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
        self.queue_actions = []
        self._single_target = ""
        self._clear_combo_selection()
        if reset_mode:
            self.target_mode_combo.blockSignals(True)
            self.target_mode_combo.setCurrentIndex(0)
            self.target_mode_combo.blockSignals(False)
            self._last_mode_index = 0
        self._apply_mode_ui()
        if clear_status:
            self.set_fast_status("")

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
        self.queue_actions.append(self._selected_action())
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
        if row < len(self.queue_actions):
            self.queue_actions.pop(row)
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
        if mode == "C" and any(self.queue_actions):
            payload["actions"] = self.queue_actions.copy()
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
                self._single_target = ""
        else:
            self.targets_combo.setCurrentIndex(-1)
            self._last_target_index = -1

        self.targets_combo.blockSignals(False)

        if self.targets_combo.currentIndex() >= 0:
            self._single_target = self.targets_combo.currentText().strip()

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

        self.status_grid_widget.set_party_details(in_party, party_id, role, location, self._role_color(role))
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
            self.set_fast_status("")

        self._sync_control_states()

    def set_fast_status(self, text, is_error=False):
        color = "#b71c1c" if is_error else "#263238"
        self.status_label.setStyleSheet(f"color: {color};")
        self.status_label.set_message(text)
        self.status_label.setVisible(bool(text))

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
            labels = self._queue_labels(queue_state.get("queue", ()), queue_state.get("actions", ()))
            self.queue_table.set_queue_state(dict(queue_state, queue=labels))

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
