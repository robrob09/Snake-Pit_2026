import json
import os
from collections import defaultdict, deque

from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .controls import scrollable_form
from .game_status import GameStatusGrid, set_game_status
from .language import Language, MessageLabel

from .queue_table import AntiAfkMessageTable


class AntiAfkPage(QWidget):
    BLOCKED_TOOLTIP_TEXT = "Stop to change messages."
    EMPTY_SELECTION_TOOLTIP = "Select at least one message."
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

    def __init__(self, messages_path="", language=None):
        super().__init__()
        self.language = language if language is not None else Language()
        self.messages_path = messages_path
        self.is_in_game = False
        self.is_in_party = False
        self._running = False
        self._messages = self._load_messages()
        self._build_ui()
        self._set_presence(in_game=False, in_party=False, party_id="", role="", location="")
        self.message_table.set_messages(self._messages)
        self._sync_control_states()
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

        self.messages_block = QFrame()
        self.messages_block.setObjectName("sessionBlock")
        self.messages_block.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        messages_layout = QVBoxLayout(self.messages_block)
        messages_layout.setContentsMargins(10, 10, 10, 10)
        messages_layout.setSpacing(8)

        controls_row = QWidget()
        controls_layout = QHBoxLayout(controls_row)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(8)
        self.send_interval_label = QLabel()
        controls_layout.addWidget(self.send_interval_label, 0, Qt.AlignVCenter)

        self.send_interval_spin = QSpinBox()
        self.send_interval_spin.setRange(30, 300)
        self.send_interval_spin.setSingleStep(30)
        self.send_interval_spin.setValue(60)
        self.send_interval_label.setBuddy(self.send_interval_spin)
        self.send_interval_spin.setMaximumWidth(130)
        self.send_interval_spin.lineEdit().setFocusPolicy(Qt.NoFocus)
        self.send_interval_spin.lineEdit().setReadOnly(True)
        self.send_interval_spin.installEventFilter(self)
        controls_layout.addWidget(self.send_interval_spin, 0, Qt.AlignVCenter)

        self.edit_messages_button = QPushButton()
        self.edit_messages_button.clicked.connect(lambda _: self.edit_messages_requested.emit())
        self.edit_messages_button.installEventFilter(self)
        controls_layout.addWidget(self.edit_messages_button, 0, Qt.AlignVCenter)

        controls_layout.addStretch(1)
        messages_layout.addWidget(controls_row, 0, Qt.AlignTop)

        self.message_table = AntiAfkMessageTable(self.language)
        self.message_table.checked_changed.connect(self._sync_control_states)
        self.message_table.interaction_blocked.connect(lambda: self._notify_edit_blocked(self.message_table))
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
        blocks_layout.addWidget(self.messages_block)
        blocks_layout.addWidget(self.actions_block)
        root.addWidget(self.blocks_grid_widget, 0, Qt.AlignTop)

        self.status_label = MessageLabel(self.language)
        self.status_label.setObjectName("statusLabel")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label, 0, Qt.AlignTop)

        root.addStretch(1)
        self._sync_actions_block_height()

    def _retranslate(self):
        tr = self.language.text
        self.send_interval_label.setText(tr("Send every"))
        self.send_interval_spin.setSuffix(" " + tr("sec"))
        self.send_interval_spin.setAccessibleName(tr("Send interval"))
        self.edit_messages_button.setText(tr("Edit"))
        self.edit_messages_button.setAccessibleName(tr("Edit messages"))
        self.start_button.setText(tr("Start"))
        self.stop_button.setText(tr("Stop"))
        self.emergency_label.setText(tr("Emergency key"))
        self._sync_control_states()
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

        tr = self.language.text
        if self._running:
            self.start_button.setToolTip(tr("Already started"))
        elif not has_messages:
            self.start_button.setToolTip(tr(self.EMPTY_SELECTION_TOOLTIP))
        else:
            self.start_button.setToolTip("")
        self.stop_button.setToolTip(tr("Not started") if not self._running else "")

        self.interval_spin.setEnabled(not self._running)
        self.send_interval_spin.setEnabled(not self._running)
        self.edit_messages_button.setEnabled(not self._running)

        blocked_tip = tr(self.BLOCKED_TOOLTIP_TEXT) if self._running else ""
        self.message_table.set_interaction_blocked(self._running, blocked_tip)

        self._set_edit_block_visual(self.send_interval_spin, self._running)
        self._set_edit_block_visual(self.edit_messages_button, self._running)
        self._set_edit_block_visual(self.message_table, self._running)
        self._set_edit_block_visual(self.message_table.viewport(), self._running)
        self.send_interval_spin.setToolTip(blocked_tip)
        self.edit_messages_button.setToolTip(blocked_tip)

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

        self.status_grid_widget.set_party_details(in_party, party_id, role, location, self._role_color(role))
        self._sync_control_states()

    def set_status(self, text, is_error=False):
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

    def reset_selection_to_default(self):
        self._messages = self._load_messages()
        self.message_table.set_messages(self._messages)
        self.send_interval_spin.setValue(60)
        self.set_running(False)
        self.set_status("")

    def reload_messages_from_file(self):
        previous = defaultdict(deque)
        for message, checked in zip(self._messages, self.message_table.checked_state()):
            previous[message].append(checked)
        self._messages = self._load_messages()
        checks = [previous[message].popleft() if previous[message] else True for message in self._messages]
        self.message_table.set_messages(self._messages, checks)
        self._sync_control_states()

    def eventFilter(self, obj, event):
        if self._running:
            guarded = {
                self.send_interval_spin,
                self.edit_messages_button,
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
