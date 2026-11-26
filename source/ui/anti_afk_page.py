import json
import os

from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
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

from .queue_table import AntiAfkMessageTable


class AntiAfkPage(QWidget):
    BLOCKED_TOOLTIP_TEXT = "Break the process to edit messages."
    EMPTY_SELECTION_TOOLTIP = "Select at least one AntiAFK message."
    DEFAULT_MESSAGES = [
        "\u044d\u0442\u043e \u043f\u0440\u043e\u0431\u043d\u043e\u0435 \u0441\u043e\u043e\u0431\u0449\u0435\u043d\u0438\u0435 \u043e\u0442 \u043f\u0440\u043e\u0433\u0440\u0430\u043c\u043c\u044b",
        "\u044f \u0442\u0443\u0442",
        "\u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u0441\u0432\u044f\u0437\u0438",
        "\u043d\u0430\u0431\u043b\u044e\u0434\u0430\u044e \u0437\u0430 \u0438\u0433\u0440\u043e\u0439",
    ]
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
    interval_changed = pyqtSignal(int)
    emergency_setup_requested = pyqtSignal()
    edit_messages_requested = pyqtSignal()

    def __init__(self, messages_path=""):
        super().__init__()
        self.messages_path = messages_path
        self.is_in_game = False
        self.is_in_party = False
        self._running = False
        self._messages = self._load_messages()
        self._build_ui()
        self._set_presence(in_game=False, in_party=False, party_id="", role="", location="")
        self.message_table.set_messages(self._messages)
        self._sync_control_states()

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
        self.interval_spin.lineEdit().setFocusPolicy(Qt.NoFocus)
        self.interval_spin.lineEdit().setReadOnly(True)
        self.interval_spin.valueChanged.connect(self.interval_changed.emit)
        interval_layout.addWidget(self.interval_spin, 0, Qt.AlignVCenter)
        interval_layout.addWidget(QLabel("ms"), 0, Qt.AlignVCenter)
        interval_layout.addStretch(1)

        status_grid.addWidget(interval_block, 1, 1, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)

        self.bottom_right_label = QLabel("")
        self.bottom_right_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        status_grid.addWidget(self.bottom_right_label, 1, 2, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)

        root.addWidget(self.status_grid_widget, 0, Qt.AlignTop)

        self.messages_block = QFrame()
        self.messages_block.setObjectName("sessionBlock")
        self.messages_block.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        messages_layout = QVBoxLayout(self.messages_block)
        messages_layout.setContentsMargins(10, 10, 10, 10)
        messages_layout.setSpacing(8)

        controls_row = QWidget()
        controls_layout = QHBoxLayout(controls_row)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(8)
        controls_layout.addWidget(QLabel("Send interval"), 0, Qt.AlignVCenter)

        self.send_interval_spin = QSpinBox()
        self.send_interval_spin.setRange(30, 300)
        self.send_interval_spin.setSingleStep(30)
        self.send_interval_spin.setValue(60)
        self.send_interval_spin.setSuffix(" sec")
        self.send_interval_spin.setMaximumWidth(130)
        self.send_interval_spin.lineEdit().setFocusPolicy(Qt.NoFocus)
        self.send_interval_spin.lineEdit().setReadOnly(True)
        self.send_interval_spin.installEventFilter(self)
        controls_layout.addWidget(self.send_interval_spin, 0, Qt.AlignVCenter)

        self.edit_messages_button = QPushButton("Edit")
        self.edit_messages_button.clicked.connect(lambda _: self.edit_messages_requested.emit())
        self.edit_messages_button.installEventFilter(self)
        controls_layout.addWidget(self.edit_messages_button, 0, Qt.AlignVCenter)

        controls_layout.addStretch(1)
        messages_layout.addWidget(controls_row, 0, Qt.AlignTop)

        self.message_table = AntiAfkMessageTable()
        self.message_table.checked_changed.connect(self._sync_control_states)
        self.message_table.interaction_blocked.connect(lambda: self._notify_edit_blocked(self.message_table))
        self.message_table.installEventFilter(self)
        self.message_table.viewport().installEventFilter(self)
        messages_layout.addWidget(self.message_table, 0, Qt.AlignTop)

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

        blocks_grid.addWidget(self.messages_block, 0, 0, 1, 2)
        blocks_grid.addWidget(self.actions_block, 1, 0, 1, 2)
        root.addWidget(self.blocks_grid_widget, 0, Qt.AlignTop)

        self.status_label = QLabel("")
        self.status_label.setObjectName("statusLabel")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label, 0, Qt.AlignTop)

        root.addStretch(1)
        self._sync_actions_block_height()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_actions_block_height()

    def _load_messages(self):
        if self.messages_path and os.path.exists(self.messages_path):
            try:
                with open(self.messages_path, "r", encoding="utf-8") as file:
                    payload = json.load(file)
            except (OSError, ValueError):
                payload = None
            if isinstance(payload, list):
                messages = [item.strip() for item in payload if isinstance(item, str) and item.strip()]
                if messages:
                    return messages
        return list(self.DEFAULT_MESSAGES)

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
        has_messages = self.message_table.has_checked_messages()
        start_enabled = self.is_in_game and has_messages and not self._running
        stop_enabled = self._running

        self.start_button.setEnabled(start_enabled)
        self.stop_button.setEnabled(stop_enabled)

        if self._running:
            self.start_button.setToolTip("Already started")
        elif not has_messages:
            self.start_button.setToolTip(self.EMPTY_SELECTION_TOOLTIP)
        else:
            self.start_button.setToolTip("")
        self.stop_button.setToolTip("Not started" if not self._running else "")

        self.interval_spin.setEnabled(not self._running)
        self.send_interval_spin.setEnabled(not self._running)
        self.edit_messages_button.setEnabled(not self._running)

        self.message_table.set_interaction_blocked(
            self._running,
            self.BLOCKED_TOOLTIP_TEXT if self._running else "",
        )

        self._set_edit_block_visual(self.send_interval_spin, self._running)
        self._set_edit_block_visual(self.edit_messages_button, self._running)
        self._set_edit_block_visual(self.message_table, self._running)
        self._set_edit_block_visual(self.message_table.viewport(), self._running)
        self.send_interval_spin.setToolTip(self.BLOCKED_TOOLTIP_TEXT if self._running else "")
        self.edit_messages_button.setToolTip(self.BLOCKED_TOOLTIP_TEXT if self._running else "")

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

    def _start_clicked(self):
        payload = {
            "messages": self.message_table.checked_messages(),
            "send_interval_seconds": self.send_interval_spin.value(),
        }
        self.start_requested.emit(payload)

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
        self.is_in_game = in_game
        self.is_in_party = in_party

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
        self._sync_control_states()

    def set_status(self, text, is_error=False):
        color = "#b71c1c" if is_error else "#263238"
        self.status_label.setStyleSheet(f"color: {color};")
        self.status_label.setText(text)

    def set_emergency_caption(self, text):
        self.emergency_button.setText(text)

    def set_running(self, running):
        self._running = running
        self._sync_control_states()

    def set_interval_value(self, value):
        self.interval_spin.blockSignals(True)
        self.interval_spin.setValue(value)
        self.interval_spin.blockSignals(False)

    def reset_selection_to_default(self):
        self._messages = self._load_messages()
        self.message_table.set_messages(self._messages)
        self.send_interval_spin.setValue(60)
        self.set_running(False)
        self.set_status("")

    def reload_messages_from_file(self):
        self._messages = self._load_messages()
        self.message_table.set_messages(self._messages)
        self._sync_control_states()

    def eventFilter(self, obj, event):
        if self._running:
            guarded = {
                self.send_interval_spin,
                self.edit_messages_button,
                self.message_table,
                self.message_table.viewport(),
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
