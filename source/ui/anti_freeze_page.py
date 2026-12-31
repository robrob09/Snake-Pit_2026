from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QToolTip,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.anti_check import CheckOptions
from core.boss_chat import BossChatOptions, POLICE, canonical_role
from core.critical_phrases import name_key

from .controls import ResponsiveRow, scrollable_form
from .game_status import GameStatusGrid, set_game_status
from .language import Language, MessageLabel
from .vote_controls import PlayerDialog, StopList


class AntiFreezePage(QWidget):
    check_requested = pyqtSignal(object)
    check_stop_requested = pyqtSignal()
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

    def __init__(self, language=None, settings_store=None):
        super().__init__()
        self.language = language if language is not None else Language()
        self.settings_store = settings_store
        self._own_role = ""
        self._loading_messages = False
        self.is_in_game = False
        self.is_in_party = False
        self._running = False
        self._checking = False
        self._players = ()
        self._excluded = ()
        self.vote_safety = None
        self._build_ui()
        self._set_presence(in_game=False, in_party=False, party_id="", role="", location="")
        self._sync_control_states()
        self.language.changed.connect(self._retranslate)
        self._retranslate()

    def _build_ui(self):
        root = self.form_layout = scrollable_form(self, compact=True)
        root.setContentsMargins(14, 10, 14, 14)
        self.setStyleSheet("""
            QFrame#sessionBlock QPushButton { min-height: 28px; padding: 2px 8px; }
            QFrame#sessionBlock QLineEdit { padding: 1px 6px; }
        """)
        root.setSpacing(9)
        root.setAlignment(Qt.AlignTop)

        self.status_grid_widget = GameStatusGrid(self.language)
        self.status_grid_widget.grid.setVerticalSpacing(2)
        self.in_game_label = self.status_grid_widget.in_game_label
        self.party_label = self.status_grid_widget.party_label
        self.role_label = self.status_grid_widget.role_label
        self.location_label = self.status_grid_widget.location_label
        self.interval_spin = self.status_grid_widget.interval_spin
        self.status_grid_widget.interval_changed.connect(self.interval_changed.emit)
        self.stop_list = StopList(self.language)
        root.addWidget(self.stop_list)
        root.addWidget(self.status_grid_widget, 0, Qt.AlignTop)

        self.message_block = QFrame()
        self.message_block.setObjectName("sessionBlock")
        self.message_block.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        message_layout = QVBoxLayout(self.message_block)
        message_layout.setContentsMargins(8, 5, 8, 6)
        message_layout.setSpacing(3)
        self.freeze_heading = QLabel()
        self.freeze_heading.setStyleSheet("font-weight: 700")
        message_layout.addWidget(self.freeze_heading)

        controls_row = ResponsiveRow(spacing=4)
        self.add_message_button = QPushButton()
        self.add_message_button.setObjectName("secondaryButton")
        self.add_message_button.clicked.connect(self._add_message)
        controls_row.row.addWidget(self.add_message_button, 0, Qt.AlignLeft)

        self.reset_button = QPushButton()
        self.reset_button.setObjectName("secondaryButton")
        self.reset_button.clicked.connect(self._on_reset_clicked)
        self.reset_button.installEventFilter(self)
        controls_row.row.addWidget(self.reset_button, 0, Qt.AlignLeft)

        controls_row.row.addStretch(1)
        message_layout.addWidget(controls_row, 0, Qt.AlignTop)

        self.message_input = QLineEdit()
        self.message_input.setMaxLength(255)
        self.message_input.textChanged.connect(self._sync_control_states)
        self.message_input.returnPressed.connect(self._add_message)
        self.message_input.installEventFilter(self)
        message_layout.addWidget(self.message_input, 0, Qt.AlignTop)
        self.message_list = QListWidget()
        self.message_list.setMaximumHeight(110)
        self.message_list.itemChanged.connect(self._save_messages)
        self.message_list.itemChanged.connect(self._sync_control_states)
        self.message_list.currentRowChanged.connect(self._sync_control_states)
        message_layout.addWidget(self.message_list)
        self.remove_message_button = QPushButton()
        self.remove_message_button.setObjectName("secondaryButton")
        self.remove_message_button.clicked.connect(self._remove_message)
        message_layout.addWidget(self.remove_message_button, 0, Qt.AlignLeft)
        self._load_messages()

        self.police_block = QFrame()
        self.police_block.setObjectName("sessionBlock")
        police_layout = QVBoxLayout(self.police_block)
        police_layout.setContentsMargins(8, 5, 8, 6)
        police_layout.setSpacing(3)
        self.police_heading = QLabel()
        self.police_heading.setStyleSheet("font-weight: 700")
        self.police_heading.setWordWrap(True)
        police_layout.addWidget(self.police_heading)
        self.send_check = QCheckBox()
        self.send_check.setChecked(True)
        self.whisper_partner = QCheckBox()
        self.whisper_partner.setChecked(True)
        self.send_check.toggled.connect(self._sync_control_states)
        police_layout.addWidget(self.send_check)
        police_layout.addWidget(self.whisper_partner)
        self.budget_hint = QLabel()
        self.budget_hint.setWordWrap(True)
        police_layout.addWidget(self.budget_hint)
        message_layout.addWidget(self.police_block)

        self.actions_block = QFrame()
        self.actions_block.setObjectName("sessionBlock")
        self.actions_block.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.actions_layout = QVBoxLayout(self.actions_block)
        self.actions_layout.setContentsMargins(5, 1, 5, 1)
        self.actions_layout.setSpacing(6)

        self.start_stop_row_widget = QWidget()
        start_stop_row = QHBoxLayout(self.start_stop_row_widget)
        start_stop_row.setContentsMargins(0, 0, 0, 0)
        start_stop_row.setSpacing(8)

        self.start_button = QPushButton()
        self.start_button.setObjectName("primaryButton")
        self.start_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.start_button.clicked.connect(self._start_clicked)
        start_stop_row.addWidget(self.start_button)

        self.stop_button = QPushButton()
        self.stop_button.setObjectName("dangerButton")
        self.stop_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.stop_button.clicked.connect(self.stop_requested.emit)
        self.stop_button.setEnabled(False)
        start_stop_row.addWidget(self.stop_button)
        start_stop_row.addStretch(1)

        message_layout.addWidget(self.start_stop_row_widget)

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
        blocks_layout.setSpacing(3)
        blocks_layout.addWidget(self.message_block)
        # Retain the separate reply-to-chat tool in a collapsed section.
        self.legacy_checks_toggle = QToolButton()
        self.legacy_checks_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.legacy_checks_toggle.setArrowType(Qt.RightArrow)
        self.legacy_checks_toggle.setCheckable(True)
        blocks_layout.addWidget(self.legacy_checks_toggle)
        legacy = QVBoxLayout()
        legacy.setContentsMargins(0, 0, 0, 0)
        self._build_checks(legacy)
        self.legacy_checks_panel = QWidget()
        self.legacy_checks_panel.setLayout(legacy)
        self.legacy_checks_panel.hide()
        self.legacy_checks_toggle.toggled.connect(self._toggle_legacy_checks)
        blocks_layout.addWidget(self.legacy_checks_panel)
        blocks_layout.addWidget(self.actions_block)
        root.addWidget(self.blocks_grid_widget, 0, Qt.AlignTop)

        self.status_label = MessageLabel(self.language)
        self.status_label.setObjectName("statusLabel")
        self.status_label.setWordWrap(True)
        self.status_label.hide()
        message_layout.addWidget(self.status_label)

        root.addStretch(1)

    def _toggle_legacy_checks(self, visible):
        self.legacy_checks_panel.setVisible(visible)
        self.legacy_checks_toggle.setArrowType(Qt.DownArrow if visible else Qt.RightArrow)

    def _append_message(self, message, checked=True):
        item = QListWidgetItem(message, self.message_list)
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEditable)
        item.setCheckState(Qt.Checked if checked else Qt.Unchecked)

    def _load_messages(self):
        self._loading_messages = True
        self.message_list.blockSignals(True)
        try:
            saved = self.settings_store.boss_chat_messages() if self.settings_store else []
            for entry in saved:
                if isinstance(entry, dict) and isinstance(entry.get("text"), str) and entry["text"].strip():
                    self._append_message(entry["text"], entry.get("checked", True))
        finally:
            self.message_list.blockSignals(False)
            self._loading_messages = False

    def _save_messages(self, *_):
        if self._loading_messages or not self.settings_store:
            return
        entries = [{"text": self.message_list.item(i).text(), "checked": self.message_list.item(i).checkState() == Qt.Checked}
                   for i in range(self.message_list.count())]
        try:
            self.settings_store.save_boss_chat_messages(entries)
        except OSError:
            self.set_status("Could not save messages.", True)

    def _add_message(self):
        text = self.message_input.text().strip()
        if text and not self._running:
            self._loading_messages = True
            try:
                self._append_message(text)
            finally:
                self._loading_messages = False
            self._save_messages()
            self.message_input.clear()

    def _remove_message(self):
        if not self._running and self.message_list.currentRow() >= 0:
            self.message_list.takeItem(self.message_list.currentRow())
            self._save_messages()

    def _messages(self):
        messages = [self.message_list.item(i).text().strip() for i in range(self.message_list.count())
                    if self.message_list.item(i).checkState() == Qt.Checked]
        if draft := self.message_input.text().strip():
            messages.append(draft)
        return tuple(m for m in messages if m)

    def _build_checks(self, layout):
        panel = QFrame()
        panel.setObjectName("sessionBlock")
        form = QVBoxLayout(panel)
        form.setContentsMargins(8, 5, 8, 6)
        form.setSpacing(3)
        self.check_heading = QLabel()
        self.check_heading.setStyleSheet("font-weight: 700")
        form.addWidget(self.check_heading)
        self.reply_input = QLineEdit()
        self.reply_input.textChanged.connect(self._sync_control_states)
        form.addWidget(self.reply_input)
        options = ResponsiveRow(spacing=4)
        self.include_before = QCheckBox()
        self.include_whispers = QCheckBox()
        self.include_whispers.setChecked(True)
        options.row.addWidget(self.include_before)
        options.row.addWidget(self.include_whispers)
        options.row.addStretch()
        form.addWidget(options)
        excluded = QVBoxLayout()
        excluded.setSpacing(3)
        self.exclusions_label = QLabel()
        self.exclusions_label.setWordWrap(True)
        self.exclusions_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.exclusions_button = QPushButton()
        self.exclusions_button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.exclusions_button.setFixedWidth(140)
        self.exclusions_button.setObjectName("secondaryButton")
        self.exclusions_button.clicked.connect(self._edit_exclusions)
        excluded.addWidget(self.exclusions_label)
        excluded.addWidget(self.exclusions_button, 0, Qt.AlignLeft)
        form.addLayout(excluded)
        buttons = QHBoxLayout()
        self.check_start = QPushButton()
        self.check_start.setObjectName("primaryButton")
        self.check_start.clicked.connect(self._start_checks)
        self.check_stop = QPushButton()
        self.check_stop.setObjectName("dangerButton")
        self.check_stop.clicked.connect(self.check_stop_requested.emit)
        self.check_start.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.check_stop.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        buttons.addWidget(self.check_start)
        buttons.addWidget(self.check_stop)
        buttons.addStretch(1)
        form.addLayout(buttons)
        self.check_status = MessageLabel(self.language)
        self.check_status.setTextFormat(Qt.PlainText)
        self.check_status.setWordWrap(True)
        self.check_status.hide()
        form.addWidget(self.check_status)
        layout.addWidget(panel)

    def _excluded_names(self):
        return {name_key(name): name for name in self._excluded}

    def _edit_exclusions(self):
        if self._checking:
            return
        dialog = PlayerDialog(self.language, self)
        dialog.setWindowTitle(self.language.text("Excluded authors"))
        players = tuple(dict.fromkeys((*self._players, *self._excluded)))
        dialog.list.populate(players, self._excluded)
        dialog.root.addWidget(dialog.buttons)
        dialog.exec_()
        self._excluded = dialog.list.selected_names()
        self._show_exclusions()
        dialog.deleteLater()

    def _show_exclusions(self):
        caption = self.language.text("Excluded authors")
        self.exclusions_label.setText(f"{caption} · {len(self._excluded)}")
        self.exclusions_label.setToolTip(", ".join(self._excluded))

    def _start_checks(self):
        if self.check_start.isEnabled():
            self.check_requested.emit(CheckOptions(
                self.reply_input.text(), self.include_before.isChecked(), self.include_whispers.isChecked(),
                frozenset(self._excluded_names()),
            ))

    def set_check_running(self, active):
        self._checking = bool(active)
        self._sync_control_states()

    def set_check_status(self, text, is_error=False):
        self.check_status.setStyleSheet("color: #ac2430" if is_error else "color: #234f80")
        self.check_status.set_message(text)
        self.check_status.setVisible(bool(text))

    def _retranslate(self):
        tr = self.language.text
        self.freeze_heading.setText(tr("AntiFreeze"))
        self.check_heading.setText(tr("AntiCheck"))
        self.reply_input.setPlaceholderText(tr("Reply after to[nickname]"))
        self.reply_input.setAccessibleName(tr("Reply after to[nickname]"))
        self.include_before.setText(tr("Up to 3 s before"))
        self.include_before.setToolTip(tr("Reply when the transition appears in the log"))
        self.include_whispers.setText(tr("Include whispers"))
        self.include_whispers.setToolTip(tr("A visible result always counts as a check."))
        self.exclusions_button.setText(tr("Edit players"))
        self._show_exclusions()
        self.check_start.setText(tr("Start"))
        self.check_stop.setText(tr("Stop"))
        self.add_message_button.setText(tr("+ Add"))
        self.remove_message_button.setText(tr("Remove"))
        self.police_heading.setText(tr("Commissioner and sergeant"))
        self.send_check.setText(tr("Send check"))
        self.send_check.setToolTip(tr("Announce the new check"))
        self.whisper_partner.setText(tr("Whisper"))
        self.whisper_partner.setToolTip(tr("Whisper partner role to a safe check"))
        self.budget_hint.setText(tr("Up to two messages per boss turn. Check and partner whisper have priority."))
        self.message_input.setToolTip(tr("Use {nick}, {role}, private {role}, or private[Nick] text in check templates."))
        self.legacy_checks_toggle.setText(tr("AntiCheck"))
        self.legacy_checks_toggle.setToolTip(tr("Replies to other players"))
        self.reset_button.setText(tr("Reset"))
        self.message_input.setPlaceholderText(tr("Message"))
        self.start_button.setText(tr("Start"))
        self.stop_button.setText(tr("Stop"))
        self.emergency_label.setText(tr("Emergency key"))
        self._sync_control_states()

    def _sync_control_states(self):
        message_text = self.message_input.text()
        has_message = bool(self._messages())
        police = self._own_role in POLICE
        check_available = self.send_check.isChecked() and (police or not self._own_role)
        start_enabled = self.is_in_game and (has_message or check_available) and not (self._running or self._checking)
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

        self.check_start.setEnabled(self.is_in_party and bool(self.reply_input.text().strip())
                                    and not (self._checking or self._running))
        self.check_stop.setEnabled(self._checking)
        for widget in (self.reply_input, self.include_before, self.include_whispers):
            widget.setEnabled(not self._checking)
        self.exclusions_button.setEnabled(not self._checking and bool(self._players))
        self.interval_spin.setEnabled(not (self._running or self._checking))
        self.reset_button.setEnabled(not self._running)
        self.message_input.setEnabled(not self._running)
        self.message_list.setEnabled(not self._running)
        self.add_message_button.setEnabled(not self._running and bool(message_text.strip()))
        self.remove_message_button.setEnabled(not self._running and self.message_list.currentRow() >= 0)
        self.send_check.setEnabled(not self._running and (police or not self._own_role))
        self.whisper_partner.setEnabled(not self._running and check_available)

        self._set_edit_block_visual(self.reset_button, self._running)
        self._set_edit_block_visual(self.message_input, self._running, normal_cursor=Qt.IBeamCursor)
        blocked_tip = tr(self.BLOCKED_TOOLTIP_TEXT) if self._running else ""
        self.reset_button.setToolTip(blocked_tip)
        self.message_input.setToolTip(blocked_tip or tr("Use {nick}, {role}, private {role}, or private[Nick] text in check templates."))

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
        if widget.property("editBlocked") == blocked:
            return
        widget.setProperty("editBlocked", blocked)
        widget.setCursor(Qt.ForbiddenCursor if blocked else normal_cursor)
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()

    def _start_clicked(self):
        payload = {
            "messages": self._messages(),
            "send_check": self.send_check.isChecked(),
            "whisper_partner": self.whisper_partner.isChecked(),
        }
        self.start_requested.emit(payload)

    def _on_reset_clicked(self):
        if self._running:
            self._notify_edit_blocked(self.reset_button)
            return
        self.clear_message_input(clear_status=True)

    def set_presence_state(self, state):
        self._own_role = canonical_role(state.get("role"))
        self._players = tuple(state.get("players") or getattr(state.get("log"), "players", ()))
        if self.vote_safety:
            self.stop_list.refresh(self.vote_safety, state.get("party_id") or "")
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

    def reset_selection_to_default(self, *, keep_exclusions=False):
        self.set_check_running(False)
        self.reply_input.clear()
        if not keep_exclusions:
            self._excluded = ()
            self._show_exclusions()
        self.include_before.setChecked(False)
        self.include_whispers.setChecked(True)
        self.set_check_status("")
        self.send_check.setChecked(True)
        self.whisper_partner.setChecked(True)
        self.clear_message_input(clear_status=True)
        self.set_running(False)

    def eventFilter(self, obj, event):
        if self._running:
            guarded = {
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
