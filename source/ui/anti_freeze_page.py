from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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


class AntiFreezePage(QWidget):
    BLOCKED_TOOLTIP_TEXT = "Stop to edit the message."
    EMPTY_MESSAGE_TOOLTIP = "Enter a message."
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

    def __init__(self, language=None):
        super().__init__()
        self.language = language if language is not None else Language()
        self.is_in_game = False
        self.is_in_party = False
        self._running = False
        self._build_ui()
        self._set_presence(in_game=False, in_party=False, party_id="", role="", location="")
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

        self.message_block = QFrame()
        self.message_block.setObjectName("sessionBlock")
        self.message_block.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        message_layout = QVBoxLayout(self.message_block)
        message_layout.setContentsMargins(10, 10, 10, 10)
        message_layout.setSpacing(8)

        controls_row = QWidget()
        controls_layout = QHBoxLayout(controls_row)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(8)
        self.send_interval_label = QLabel()
        self.send_interval_label.setWordWrap(True)
        controls_layout.addWidget(self.send_interval_label, 0, Qt.AlignVCenter)

        self.send_interval_spin = QSpinBox()
        self.send_interval_spin.setRange(200, 1000)
        self.send_interval_spin.setSingleStep(100)
        self.send_interval_spin.setValue(300)
        self.send_interval_label.setBuddy(self.send_interval_spin)
        self.send_interval_spin.setMaximumWidth(130)
        self.send_interval_spin.lineEdit().setFocusPolicy(Qt.NoFocus)
        self.send_interval_spin.lineEdit().setReadOnly(True)
        self.send_interval_spin.installEventFilter(self)
        controls_layout.addWidget(self.send_interval_spin, 0, Qt.AlignVCenter)

        self.reset_button = QPushButton()
        self.reset_button.setObjectName("secondaryButton")
        self.reset_button.clicked.connect(self._on_reset_clicked)
        self.reset_button.installEventFilter(self)
        controls_layout.addWidget(self.reset_button, 0, Qt.AlignVCenter)

        controls_layout.addStretch(1)
        message_layout.addWidget(controls_row, 0, Qt.AlignTop)

        self.message_input = QLineEdit()
        self.message_input.textChanged.connect(self._sync_control_states)
        self.message_input.installEventFilter(self)
        message_layout.addWidget(self.message_input, 0, Qt.AlignTop)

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
        blocks_layout.addWidget(self.message_block)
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
        self.send_interval_label.setText(tr("Send interval"))
        self.send_interval_spin.setSuffix(" " + tr("ms"))
        self.reset_button.setText(tr("Reset"))
        self.message_input.setPlaceholderText(tr("Message"))
        self.start_button.setText(tr("Start"))
        self.stop_button.setText(tr("Stop"))
        self.emergency_label.setText(tr("Emergency key"))
        self._sync_control_states()
        self._sync_actions_block_height()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_actions_block_height()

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
        message_text = self.message_input.text()
        has_message = bool(message_text.strip())
        start_enabled = self.is_in_game and has_message and not self._running
        stop_enabled = self._running

        self.start_button.setEnabled(start_enabled)
        self.stop_button.setEnabled(stop_enabled)

        tr = self.language.text
        if self._running:
            self.start_button.setToolTip(tr("Already started"))
        elif not has_message:
            self.start_button.setToolTip(tr(self.EMPTY_MESSAGE_TOOLTIP))
        else:
            self.start_button.setToolTip("")
        self.stop_button.setToolTip(tr("Not started") if not self._running else "")

        self.interval_spin.setEnabled(not self._running)
        self.send_interval_spin.setEnabled(not self._running)
        self.reset_button.setEnabled(not self._running)
        self.message_input.setEnabled(not self._running)

        self._set_edit_block_visual(self.send_interval_spin, self._running)
        self._set_edit_block_visual(self.reset_button, self._running)
        self._set_edit_block_visual(self.message_input, self._running, normal_cursor=Qt.IBeamCursor)
        blocked_tip = tr(self.BLOCKED_TOOLTIP_TEXT) if self._running else ""
        self.send_interval_spin.setToolTip(blocked_tip)
        self.reset_button.setToolTip(blocked_tip)
        self.message_input.setToolTip(blocked_tip)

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
    def _set_edit_block_visual(widget, blocked, normal_cursor=Qt.ArrowCursor):
        widget.setProperty("editBlocked", blocked)
        widget.setCursor(Qt.ForbiddenCursor if blocked else normal_cursor)
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()

    def _start_clicked(self):
        payload = {
            "message": self.message_input.text(),
            "send_interval_ms": self.send_interval_spin.value(),
        }
        self.start_requested.emit(payload)

    def _on_reset_clicked(self):
        if self._running:
            self._notify_edit_blocked(self.reset_button)
            return
        self.clear_message_input(clear_status=True)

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

    def clear_message_input(self, clear_status=False):
        self.message_input.blockSignals(True)
        self.message_input.clear()
        self.message_input.blockSignals(False)
        if clear_status:
            self.set_status("")
        self._sync_control_states()

    def reset_selection_to_default(self):
        self.send_interval_spin.setValue(300)
        self.clear_message_input(clear_status=True)
        self.set_running(False)

    def eventFilter(self, obj, event):
        if self._running:
            guarded = {
                self.send_interval_spin,
                self.reset_button,
                self.message_input,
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
