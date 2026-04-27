import json
import math
import os
import time

from PyQt5.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QTimer, Qt
from PyQt5.QtGui import QIcon, QKeySequence
from PyQt5.QtWidgets import (
    QAction,
    QActionGroup,
    QApplication,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QShortcut,
    QSizePolicy,
    QStackedWidget,
    QWidget,
)

from core.auth_store import AuthStore
from core.client import MafiaClient
from core.paths import ensure_user_json_file, get_resource_path, get_user_data_path
from core.settings_store import SettingsStore
from core.workers import AntiAfkWorker, AntiFreezeWorker, FastVoteWorker, LogMonitorWorker, SigninWorker
from .anti_afk_page import AntiAfkPage
from .anti_freeze_page import AntiFreezePage
from .anti_afk_messages_editor import AntiAfkMessagesEditorDialog
from .auth_page import AuthPage
from .help_dialog import HelpDialog
from .session_page import SessionPage


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SnakePit App")
        self.resize(980, 720)

        self.auth_path = get_user_data_path("auth.json")
        self.settings_path = get_user_data_path("settings.json")
        self.anti_afk_messages_path = get_user_data_path("anti_afk_messages.json")
        self._ensure_user_json_defaults()
        self.icon_paths = self._build_icon_paths()
        self._apply_app_icon()
        self.auth_store = AuthStore(str(self.auth_path))
        self.settings_store = SettingsStore(str(self.settings_path))
        self.client = MafiaClient()

        self.capture_emergency_key = False
        self.emergency_key = self.settings_store.load_emergency_key(Qt.Key_F12)
        self.app_mode = "prefire"
        self._refresh_interval_value = 20
        self.fast_worker = None
        self.anti_afk_worker = None
        self.anti_freeze_worker = None
        self.log_worker = None
        self.auth_worker = None
        self.auth_payload = None
        self.fast_vote_active = False
        self.anti_afk_active = False
        self.anti_freeze_active = False
        self.last_game_state = {
            "in_game": False,
            "in_party": False,
            "party_id": "",
            "location": "",
            "players": [],
        }
        self._page_fade_animation = None
        self._latest_queue_state = {}
        self._last_success_text = ""
        self._anti_afk_send_interval_seconds = 60
        self._anti_afk_next_send_at = None
        self._pending_auth_message = ""
        self._transient_error_active = False
        self.help_dialog = None

        self._success_status_timer = QTimer(self)
        self._success_status_timer.setSingleShot(True)
        self._success_status_timer.timeout.connect(self._on_success_status_timeout)

        self._transient_error_timer = QTimer(self)
        self._transient_error_timer.setSingleShot(True)
        self._transient_error_timer.timeout.connect(self._on_transient_error_timeout)

        self._anti_afk_countdown_timer = QTimer(self)
        self._anti_afk_countdown_timer.timeout.connect(self._on_anti_afk_countdown_tick)

        self._build_ui()
        self._apply_styles()
        self._load_auth()
        self._setup_emergency_shortcut()
        QApplication.instance().installEventFilter(self)

    def _build_icon_paths(self):
        def _norm(relative_path):
            return str(get_resource_path(relative_path)).replace("\\", "/")

        return {
            "app": _norm("resources/icons/icon.svg"),
            "combobox": _norm("resources/icons/combobox.svg"),
            "select": _norm("resources/icons/select.svg"),
            "trash": _norm("resources/icons/trash.svg"),
            "up": _norm("resources/icons/up.svg"),
            "down": _norm("resources/icons/down.svg"),
        }

    def _load_default_anti_afk_messages(self):
        try:
            with get_resource_path("resources/default_anti_afk_messages.json").open(
                "r", encoding="utf-8"
            ) as file:
                payload = json.load(file)
        except (OSError, ValueError, TypeError):
            return list(AntiAfkPage.DEFAULT_MESSAGES)

        if isinstance(payload, list) and all(isinstance(item, str) for item in payload):
            return payload
        return list(AntiAfkPage.DEFAULT_MESSAGES)

    def _ensure_user_json_defaults(self):
        ensure_user_json_file("auth.json", {})
        ensure_user_json_file("settings.json", {})
        ensure_user_json_file(
            "anti_afk_messages.json", self._load_default_anti_afk_messages()
        )

    def _apply_app_icon(self):
        icon_path = self.icon_paths.get("app", "")
        if not icon_path or not os.path.exists(icon_path):
            return

        icon = QIcon(icon_path)
        if icon.isNull():
            return

        app = QApplication.instance()
        if app is not None:
            app.setWindowIcon(icon)
        self.setWindowIcon(icon)

    def _build_ui(self):
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.auth_page = AuthPage()
        self.session_page = SessionPage(icon_paths=self.icon_paths)
        self.anti_afk_page = AntiAfkPage(
            messages_path=str(self.anti_afk_messages_path)
        )
        self.anti_freeze_page = AntiFreezePage()
        self.session_page.interval_spin.lineEdit().setFocusPolicy(Qt.NoFocus)
        self.session_page.interval_spin.lineEdit().setReadOnly(True)
        self.stack.addWidget(self.auth_page)
        self.stack.addWidget(self.session_page)
        self.stack.addWidget(self.anti_afk_page)
        self.stack.addWidget(self.anti_freeze_page)
        self.stack.setCurrentWidget(self.auth_page)

        self.auth_page.login_requested.connect(self.on_login_requested)
        self.session_page.interval_changed.connect(self.on_interval_changed)
        self.session_page.start_requested.connect(self.on_start_requested)
        self.session_page.stop_requested.connect(self.on_stop_requested)
        self.session_page.reset_requested.connect(self.on_reset_requested)
        self.session_page.emergency_setup_requested.connect(self.on_setup_emergency_key)
        self.session_page.mode_switched.connect(self.on_mode_switched)
        self.anti_afk_page.interval_changed.connect(self.on_interval_changed)
        self.anti_afk_page.start_requested.connect(self.on_anti_afk_start_requested)
        self.anti_afk_page.stop_requested.connect(self.on_stop_requested)
        self.anti_afk_page.emergency_setup_requested.connect(self.on_setup_emergency_key)
        self.anti_afk_page.edit_messages_requested.connect(self.on_edit_anti_afk_messages_requested)
        self.anti_freeze_page.interval_changed.connect(self.on_interval_changed)
        self.anti_freeze_page.start_requested.connect(self.on_anti_freeze_start_requested)
        self.anti_freeze_page.stop_requested.connect(self.on_stop_requested)
        self.anti_freeze_page.emergency_setup_requested.connect(self.on_setup_emergency_key)

        self._build_menu_shell()
        self._set_session_shell(False)

    def _build_menu_shell(self):
        menu = self.menuBar()
        self.modes_menu = menu.addMenu("Modes")

        self.modes_group = QActionGroup(self)
        self.modes_group.setExclusive(True)
        self.fast_vote_action = QAction("Prefire", self, checkable=True)
        self.fast_vote_action.setChecked(True)
        self.fast_vote_action.triggered.connect(self._on_mode_fast_vote)
        self.modes_group.addAction(self.fast_vote_action)
        self.modes_menu.addAction(self.fast_vote_action)

        self.anti_afk_action = QAction("AntiAFK", self, checkable=True)
        self.anti_afk_action.triggered.connect(self._on_mode_anti_afk)
        self.modes_group.addAction(self.anti_afk_action)
        self.modes_menu.addAction(self.anti_afk_action)

        self.anti_freeze_action = QAction("AntiFreeze", self, checkable=True)
        self.anti_freeze_action.triggered.connect(self._on_mode_anti_freeze)
        self.modes_group.addAction(self.anti_freeze_action)
        self.modes_menu.addAction(self.anti_freeze_action)

        self.help_menu = menu.addMenu("Help")
        self.help_user_guide_action = QAction("User guide", self)
        self.help_user_guide_action.triggered.connect(self.on_open_user_guide)
        self.help_menu.addAction(self.help_user_guide_action)

        corner_widget = QWidget()
        corner_layout = QHBoxLayout(corner_widget)
        corner_layout.setContentsMargins(0, 0, 8, 0)
        corner_layout.setSpacing(0)
        self.logout_button = QPushButton("Log out")
        self.logout_button.setObjectName("logoutButton")
        self.logout_button.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)
        self.logout_button.clicked.connect(self.on_logout)
        corner_layout.addWidget(self.logout_button)
        corner_widget.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)
        corner_widget.setMinimumHeight(36)
        self.menuBar().setCornerWidget(corner_widget, Qt.TopRightCorner)

    def _apply_styles(self):
        base_style = """
            QMainWindow {
                background: #eef2f7;
            }
            QFrame#authCard, QFrame#sessionBlock {
                background: #fbfcfe;
                border: 1px solid #d8e1ed;
                border-radius: 14px;
            }
            QLabel#authTitle {
                font-size: 20px;
                font-weight: 600;
                color: #1f2937;
            }
            QPushButton {
                min-height: 30px;
                border: 1px solid #b8c5d7;
                border-radius: 8px;
                background: #f6f9fd;
                color: #243447;
                padding: 4px 12px;
            }
            QPushButton:hover {
                background: #edf4fb;
            }
            QPushButton:pressed {
                background: #dde9f8;
            }
            QPushButton:disabled {
                background: #e8edf4;
                border: 1px solid #ccd5e2;
                color: #8b97a8;
            }
            QPushButton:disabled:hover, QPushButton:disabled:pressed {
                background: #e8edf4;
            }
            QPushButton#primaryButton {
                background: #2c7be5;
                border: 1px solid #1f64bd;
                color: #ffffff;
                font-weight: 600;
            }
            QPushButton#primaryButton:hover {
                background: #256ed0;
            }
            QPushButton#primaryButton:pressed {
                background: #1f5eb3;
            }
            QPushButton#primaryButton:disabled {
                background: #d2dbe8;
                border: 1px solid #bcc8db;
                color: #7d8ea7;
            }
            QPushButton#primaryButton:disabled:hover, QPushButton#primaryButton:disabled:pressed {
                background: #d2dbe8;
            }
            QPushButton#secondaryButton {
                background: #f4f7fb;
            }
            QPushButton#dangerButton {
                background: #e53935;
                border: 1px solid #b92a28;
                color: #ffffff;
                font-weight: 600;
            }
            QPushButton#dangerButton:hover {
                background: #d6302d;
            }
            QPushButton#dangerButton:pressed {
                background: #be2927;
            }
            QPushButton#dangerButton:disabled {
                background: #e5e8ec;
                border: 1px solid #d0d6de;
                color: #8c96a3;
            }
            QPushButton#dangerButton:disabled:hover, QPushButton#dangerButton:disabled:pressed {
                background: #e5e8ec;
            }
            QLineEdit, QComboBox, QSpinBox {
                min-height: 30px;
                padding: 2px 8px;
                border: 1px solid #b8c5d7;
                border-radius: 8px;
                background: #ffffff;
                selection-background-color: #2c7be5;
            }
            QComboBox {
                padding-right: 28px;
            }
            QComboBox::drop-down {
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 22px;
                border-left: 1px solid #d8e1ed;
                margin: 2px 2px 2px 0;
                border-top-right-radius: 6px;
                border-bottom-right-radius: 6px;
                background: #f5f8fd;
            }
            QSpinBox {
                padding-right: 30px;
            }
            QSpinBox::up-button, QSpinBox::down-button {
                subcontrol-origin: border;
                width: 18px;
                border-left: 1px solid #d8e1ed;
                margin-right: 2px;
                background: #f5f8fd;
            }
            QSpinBox::up-button {
                subcontrol-position: top right;
                margin-top: 2px;
                border-top-right-radius: 7px;
            }
            QSpinBox::down-button {
                subcontrol-position: bottom right;
                margin-bottom: 2px;
                border-bottom-right-radius: 7px;
            }
            QComboBox QAbstractItemView {
                background: #fbfcfe;
                border: 1px solid #d3dce8;
                border-radius: 8px;
                outline: none;
                padding: 4px;
                selection-background-color: #e4edf9;
                selection-color: #1f2937;
            }
            QComboBox QAbstractItemView::item {
                min-height: 24px;
                padding: 4px 8px;
                border-radius: 6px;
            }
            QComboBox QAbstractItemView::item:hover {
                background: #edf4fb;
            }
            QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
                border: 1px solid #2c7be5;
            }
            QComboBox[editBlocked="true"] {
                background: #f0f3f7;
                border: 1px solid #cfd8e4;
                color: #7a8698;
            }
            QComboBox[editBlocked="true"]::drop-down {
                background: #eceff3;
                border-left: 1px solid #d6dde7;
            }
            QPushButton[editBlocked="true"] {
                background: #edf1f6;
                border: 1px solid #cfd7e2;
                color: #7f8b9c;
            }
            QPushButton[editBlocked="true"]:hover, QPushButton[editBlocked="true"]:pressed {
                background: #edf1f6;
            }
            QPushButton#logoutButton {
                background: #c62828;
                color: white;
                border: 1px solid #9a1f1f;
                font-weight: 600;
                padding: 0 12px;
            }
            QPushButton#logoutButton:hover {
                background: #b71c1c;
            }
            QPushButton#logoutButton:pressed {
                background: #9d1717;
            }
            QTableWidget {
                border: 1px solid #d3dce8;
                gridline-color: #ecf1f7;
                background: #ffffff;
                alternate-background-color: #f8fbff;
            }
            QTableWidget[editBlocked="true"] {
                border: 1px solid #cfd8e4;
                background: #f3f6fa;
                alternate-background-color: #eef2f7;
                color: #7d8899;
            }
            QHeaderView::section {
                background: #eef3f9;
                border: none;
                border-bottom: 1px solid #d3dce8;
                padding: 6px;
                color: #4a5568;
                font-weight: 600;
            }
            QLabel#statusLabel {
                color: #334155;
            }
            QMenuBar {
                height: 40px;
                background: #f6f9fd;
            }
            QMenuBar::item {
                height: 40px;
                padding: 0 11px;
                margin: 0 2px;
            }
            QMenuBar::item:selected {
                background: #e4edf9;
            }
            QMenu {
                background: #fbfcfe;
                border: 1px solid #d3dce8;
                border-radius: 0px;
                padding: 6px;
            }
            QMenu::item {
                padding: 6px 12px;
                border-radius: 6px;
                color: #243447;
            }
            QMenu::item:selected {
                background: #e4edf9;
                color: #1f2937;
            }
        """

        icon_style = f"""
            QComboBox::down-arrow {{
                image: url("{self.icon_paths['combobox']}");
                width: 12px;
                height: 12px;
            }}
            QSpinBox::up-arrow {{
                image: url("{self.icon_paths['up']}");
                width: 10px;
                height: 10px;
            }}
            QSpinBox::down-arrow {{
                image: url("{self.icon_paths['down']}");
                width: 10px;
                height: 10px;
            }}
            QMenu::indicator {{
                width: 14px;
                height: 14px;
                margin-left: 4px;
                margin-right: 6px;
            }}
            QMenu::indicator:checked {{
                image: url("{self.icon_paths['select']}");
            }}
            QMenu::indicator:unchecked {{
                image: none;
            }}
        """
        self.setStyleSheet(base_style + icon_style)

    def _on_mode_fast_vote(self, checked=False):
        if checked:
            self._switch_app_mode("prefire")

    def _on_mode_anti_afk(self, checked=False):
        if checked:
            self._switch_app_mode("antiafk")

    def _on_mode_anti_freeze(self, checked=False):
        if checked:
            self._switch_app_mode("antifreeze")

    def _set_session_shell(self, active):
        self.logout_button.setVisible(active)
        self.logout_button.setEnabled(active)
        self.modes_menu.menuAction().setVisible(active)
        self.help_menu.menuAction().setVisible(True)

    def _page_for_app_mode(self, mode=None):
        target_mode = mode or self.app_mode
        if target_mode == "antiafk":
            return self.anti_afk_page
        if target_mode == "antifreeze":
            return self.anti_freeze_page
        return self.session_page

    def _set_status(self, text, is_error=False):
        page = self._page_for_app_mode()
        if page in (self.anti_afk_page, self.anti_freeze_page):
            page.set_status(text, is_error=is_error)
        else:
            page.set_fast_status(text, is_error=is_error)

    def _set_checked_app_mode(self, mode):
        self.fast_vote_action.setChecked(mode == "prefire")
        self.anti_afk_action.setChecked(mode == "antiafk")
        self.anti_freeze_action.setChecked(mode == "antifreeze")

    def _sync_refresh_interval_controls(self, value):
        self.session_page.set_interval_value(value)
        self.anti_afk_page.set_interval_value(value)
        self.anti_freeze_page.set_interval_value(value)

    def _sync_emergency_shortcut_enabled(self):
        self.emergency_shortcut.setEnabled(
            self.fast_vote_active or self.anti_afk_active or self.anti_freeze_active
        )

    def _switch_app_mode(self, mode):
        if mode not in ("prefire", "antiafk", "antifreeze"):
            return
        if mode == self.app_mode and self.stack.currentWidget() == self._page_for_app_mode(mode):
            return

        previous_mode = self.app_mode
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        self._latest_queue_state = {}
        self._stop_process_for_mode(previous_mode, "")

        self.app_mode = mode
        self._set_checked_app_mode(mode)
        self._sync_refresh_interval_controls(self._refresh_interval_value)

        if mode == "prefire":
            self.session_page.reset_selection_to_default()
            self.session_page.set_presence_state(self.last_game_state)
            self.session_page.set_available_players(self.last_game_state.get("players", []))
            self.session_page.set_fast_status("Mode: Prefire")
        elif mode == "antiafk":
            self.anti_afk_page.reset_selection_to_default()
            self.anti_afk_page.set_presence_state(self.last_game_state)
            self.anti_afk_page.set_status("")
        else:
            self.anti_freeze_page.reset_selection_to_default()
            self.anti_freeze_page.set_presence_state(self.last_game_state)
            self.anti_freeze_page.set_status("")

        self._refresh_emergency_caption()
        self._switch_page(self._page_for_app_mode(mode))
        if self.help_dialog is not None:
            self.help_dialog.set_selected_mode(mode)

    def _stop_process_for_mode(self, mode, status_text):
        if mode == "prefire":
            if self.fast_worker is not None and self.fast_vote_active:
                self.fast_worker.stop_voting(status_text)
            self.fast_vote_active = False
            self.session_page.set_running(False)
            return

        if mode == "antiafk":
            if self.anti_afk_worker is not None and self.anti_afk_active:
                self.anti_afk_worker.stop_sending(status_text)
            self.anti_afk_active = False
            self.anti_afk_page.set_running(False)
            return

        if self.anti_freeze_worker is not None and self.anti_freeze_active:
            self.anti_freeze_worker.stop_sending(status_text)
        self.anti_freeze_active = False
        self.anti_freeze_page.set_running(False)
        self.anti_freeze_page.clear_message_input(clear_status=True)

    def _load_auth(self):
        self.auth_page.set_saved_auth(self.auth_store.load())

    def _setup_emergency_shortcut(self):
        self.emergency_shortcut = QShortcut(QKeySequence(self.emergency_key), self)
        self.emergency_shortcut.setContext(Qt.ApplicationShortcut)
        self.emergency_shortcut.activated.connect(self.on_emergency_triggered)
        self.emergency_shortcut.setEnabled(False)
        self._refresh_emergency_caption()

    def _refresh_emergency_caption(self):
        key_text = QKeySequence(self.emergency_key).toString() or "None"
        self.session_page.set_emergency_caption(key_text)
        self.anti_afk_page.set_emergency_caption(key_text)
        self.anti_freeze_page.set_emergency_caption(key_text)

    def on_login_requested(self, login, password, save_auth):
        if self.auth_worker is not None and self.auth_worker.isRunning():
            return

        if not login or not password:
            self.auth_page.set_status("Error while authorization: login/password required", is_error=True)
            return

        self.auth_payload = {"login": login, "password": password, "save_auth": save_auth}
        self.auth_page.set_status("")
        self.auth_page.set_loading(True)

        self.auth_worker = SigninWorker(self.client, login, password)
        self.auth_worker.result_ready.connect(self._on_signin_result)
        self.auth_worker.finished.connect(self._on_signin_worker_finished)
        self.auth_worker.start()

    def _on_signin_result(self, result):
        self.auth_page.set_loading(False)

        if not result["ok"]:
            self.auth_page.set_status(f"Error while authorization: {result['error']}", is_error=True)
            return

        payload = self.auth_payload or {}
        login = payload.get("login", "")
        password = payload.get("password", "")
        save_auth = payload.get("save_auth", False)

        if save_auth:
            self.auth_store.save(login, password)
        else:
            self.auth_store.clear()

        self.auth_page.set_status("")
        self.app_mode = "prefire"
        self._set_checked_app_mode("prefire")
        self.session_page.reset_selection_to_default()
        self.anti_afk_page.reset_selection_to_default()
        self.anti_freeze_page.reset_selection_to_default()
        self._sync_refresh_interval_controls(self._refresh_interval_value)
        self._switch_page(self.session_page)
        self._set_session_shell(True)
        self.start_workers()

    def _on_signin_worker_finished(self):
        if self.auth_worker is not None:
            self.auth_worker.deleteLater()
        self.auth_worker = None
        self.auth_payload = None
        self.auth_page.set_loading(False)

    def start_workers(self):
        self.stop_workers()
        self._latest_queue_state = {}
        self._last_success_text = ""
        self._pending_auth_message = ""
        self._transient_error_active = False

        self.fast_worker = FastVoteWorker(self.client)
        self.fast_worker.worker_error.connect(self.on_worker_error)
        self.fast_worker.queue_state_changed.connect(self.on_queue_state)
        self.fast_worker.active_changed.connect(self.on_fast_active_changed)
        self.fast_worker.vote_done.connect(self.on_vote_done)
        self.fast_worker.queue_completed.connect(self.on_queue_completed)
        self.fast_worker.start()
        self.fast_worker.set_interval_ms(self._refresh_interval_value)

        self.anti_afk_worker = AntiAfkWorker(self.client)
        self.anti_afk_worker.worker_error.connect(self.on_anti_afk_worker_error)
        self.anti_afk_worker.active_changed.connect(self.on_anti_afk_active_changed)
        self.anti_afk_worker.message_sent.connect(self.on_anti_afk_message_sent)
        self.anti_afk_worker.start()

        self.anti_freeze_worker = AntiFreezeWorker(self.client)
        self.anti_freeze_worker.worker_error.connect(self.on_anti_freeze_worker_error)
        self.anti_freeze_worker.active_changed.connect(self.on_anti_freeze_active_changed)
        self.anti_freeze_worker.message_sent.connect(self.on_anti_freeze_message_sent)
        self.anti_freeze_worker.start()

        self.log_worker = LogMonitorWorker(self.client)
        self.log_worker.game_state.connect(self.on_game_state)
        self.log_worker.players_changed.connect(self.session_page.set_available_players)
        self.log_worker.game_over.connect(self.on_game_over)
        self.log_worker.monitor_error.connect(self.on_monitor_error)
        self.log_worker.session_expired.connect(self.on_session_expired)
        self.log_worker.start()

    def stop_workers(self, cancel_transient=True):
        self._cancel_status_timers(include_transient=cancel_transient)
        if self.fast_worker is not None:
            self.fast_worker.stop_thread()
            self.fast_worker.wait(1500)
            self.fast_worker = None
        if self.anti_afk_worker is not None:
            self.anti_afk_worker.stop_thread()
            self.anti_afk_worker.wait(1500)
            self.anti_afk_worker = None
        if self.anti_freeze_worker is not None:
            self.anti_freeze_worker.stop_thread()
            self.anti_freeze_worker.wait(1500)
            self.anti_freeze_worker = None
        if self.log_worker is not None:
            self.log_worker.stop_thread()
            self.log_worker.wait(1500)
            self.log_worker = None
        self.fast_vote_active = False
        self.anti_afk_active = False
        self.anti_freeze_active = False
        self._latest_queue_state = {}
        self._last_success_text = ""
        self._reset_anti_afk_countdown_state(stop_timer=True)
        self.emergency_shortcut.setEnabled(False)
        self.session_page.set_running(False)
        self.anti_afk_page.set_running(False)
        self.anti_freeze_page.set_running(False)

    def _return_to_auth(self, message="", is_error=False):
        self.stop_workers(cancel_transient=True)
        self.client.logout()
        self._pending_auth_message = ""
        self._transient_error_active = False
        self.last_game_state = {
            "in_game": False,
            "in_party": False,
            "party_id": "",
            "location": "",
            "players": [],
        }
        self.app_mode = "prefire"
        self._set_checked_app_mode("prefire")
        self.session_page.reset_selection_to_default()
        self.anti_afk_page.reset_selection_to_default()
        self.anti_freeze_page.reset_selection_to_default()
        self.session_page.set_presence_state(self.last_game_state)
        self.anti_afk_page.set_presence_state(self.last_game_state)
        self.anti_freeze_page.set_presence_state(self.last_game_state)
        self.session_page.set_available_players([])
        self.session_page.set_fast_status("")
        self.anti_afk_page.set_status("")
        self.anti_freeze_page.set_status("")
        self._switch_page(self.auth_page)
        self._set_session_shell(False)
        self._load_auth()
        self.auth_page.set_loading(False)
        self.auth_page.set_status(message, is_error=is_error)

    def on_logout(self):
        self._return_to_auth("")

    def _ensure_help_dialog(self):
        if self.help_dialog is None:
            self.help_dialog = HelpDialog(self)
        return self.help_dialog

    def on_open_user_guide(self):
        dialog = self._ensure_help_dialog()
        dialog.set_selected_mode(self.app_mode)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def on_edit_anti_afk_messages_requested(self):
        if self.anti_afk_active:
            return

        dialog = AntiAfkMessagesEditorDialog(
            messages_path=self.anti_afk_page.messages_path,
            default_messages=self.anti_afk_page.DEFAULT_MESSAGES,
            parent=self,
        )
        dialog.messages_saved.connect(self._refresh_anti_afk_messages)
        dialog.exec_()

    def _refresh_anti_afk_messages(self):
        self.anti_afk_page.reload_messages_from_file()

    def on_interval_changed(self, value):
        self._refresh_interval_value = value
        self._sync_refresh_interval_controls(value)
        if self.fast_worker is not None:
            self.fast_worker.set_interval_ms(value)

    def on_start_requested(self, payload):
        if self.app_mode != "prefire":
            return
        if self.fast_worker is None:
            self.session_page.set_fast_status("Prefire worker is not running.", is_error=True)
            return

        if not self.last_game_state.get("in_party", False):
            self.session_page.set_fast_status("In game not in party.", is_error=True)
            return

        mode = payload["mode"]
        targets = payload["targets"]
        if mode in ("A", "B") and len(targets) != 1:
            self.session_page.set_fast_status(f"Mode {mode} requires exactly one target.", is_error=True)
            return
        if mode == "C" and not targets:
            self.session_page.set_fast_status("Select at least one target.", is_error=True)
            return

        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        self._latest_queue_state = {
            "mode": mode,
            "next_target": targets[0] if targets else "",
            "vote_active": True,
        }
        self.fast_worker.start_voting(mode, targets)
        self.session_page.set_running(True)
        self._show_waiting_status(self._latest_queue_state.get("next_target", ""))

    def on_anti_afk_start_requested(self, payload):
        if self.app_mode != "antiafk":
            return

        if self.anti_afk_worker is None:
            self.anti_afk_page.set_status("AntiAFK worker is not running.", is_error=True)
            return

        if not self.last_game_state.get("in_game", False):
            self.anti_afk_page.set_status("Not in game.", is_error=True)
            return

        messages = payload.get("messages", [])
        if not messages:
            self.anti_afk_page.set_status("Select at least one AntiAFK message.", is_error=True)
            return

        send_interval_seconds = payload.get("send_interval_seconds", 60)
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        self._anti_afk_send_interval_seconds = min(300, max(30, int(send_interval_seconds)))
        self._anti_afk_next_send_at = None
        self._anti_afk_countdown_timer.stop()
        self.anti_afk_worker.start_sending(messages, send_interval_seconds)
        self.anti_afk_page.set_running(True)
        self.anti_afk_page.set_status("Sending AntiAFK message...")

    def on_anti_freeze_start_requested(self, payload):
        if self.app_mode != "antifreeze":
            return

        if self.anti_freeze_worker is None:
            self.anti_freeze_page.set_status("AntiFreeze worker is not running.", is_error=True)
            return

        if not self.last_game_state.get("in_game", False):
            self.anti_freeze_page.set_status("Not in game.", is_error=True)
            return

        message = str(payload.get("message", "")).strip()
        if not message:
            self.anti_freeze_page.set_status("Enter a message.", is_error=True)
            return
        if len(message) > 255:
            self.anti_freeze_page.set_status(
                "Maximum string length (255 characters) exceeded",
                is_error=True,
            )
            return

        send_interval_ms = payload.get("send_interval_ms", 300)
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        self.anti_freeze_worker.start_sending(message, send_interval_ms)
        self.anti_freeze_page.set_running(True)
        self.anti_freeze_page.set_status("Sending AntiFreeze message...")

    def on_reset_requested(self):
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        if self.fast_worker is not None and self.fast_vote_active:
            self.fast_worker.stop_voting("Reset applied.")
        self.session_page.clear_targets(reset_mode=False, clear_status=False)
        self.session_page.set_running(False)
        self._latest_queue_state = {}
        self.session_page.set_fast_status("Targets reset.")

    def on_stop_requested(self):
        if self.app_mode == "antiafk":
            self._stop_active_process(
                "AntiAFK stopped",
                preserve_targets=True,
                anti_afk_transient_stop=True,
            )
        elif self.app_mode == "antifreeze":
            self._stop_active_process("AntiFreeze stopped", preserve_targets=True)
        else:
            self._stop_active_process("Stopped.", preserve_targets=True)

    def on_setup_emergency_key(self):
        self.capture_emergency_key = True
        self._page_for_app_mode().set_emergency_caption("Press key...")

    def on_emergency_triggered(self):
        if self.app_mode == "antiafk":
            self._stop_active_process(
                "AntiAFK stopped",
                preserve_targets=True,
                anti_afk_transient_stop=True,
            )
            return
        if self.app_mode == "antifreeze":
            self._stop_active_process("AntiFreeze stopped", preserve_targets=True)
            return
        self._stop_active_process("Emergency stop.", preserve_targets=True)

    def on_fast_active_changed(self, active):
        self.fast_vote_active = active
        self._sync_emergency_shortcut_enabled()
        self.session_page.set_running(active)

    def on_anti_afk_active_changed(self, active):
        self.anti_afk_active = active
        self._sync_emergency_shortcut_enabled()
        self.anti_afk_page.set_running(active)
        if not active:
            self._reset_anti_afk_countdown_state(stop_timer=True)

    def on_anti_freeze_active_changed(self, active):
        self.anti_freeze_active = active
        self._sync_emergency_shortcut_enabled()
        self.anti_freeze_page.set_running(active)

    def on_anti_afk_message_sent(self, message):
        if not self.anti_afk_active:
            return
        self._clear_transient_error(restore_status=False)
        self._success_status_timer.stop()
        self._last_success_text = f"Sent: {message}"
        self._anti_afk_next_send_at = time.monotonic() + self._anti_afk_send_interval_seconds
        self.anti_afk_page.set_status(self._last_success_text)
        self._success_status_timer.start(2000)
        if not self._anti_afk_countdown_timer.isActive():
            self._anti_afk_countdown_timer.start(250)

    def on_anti_freeze_message_sent(self, message):
        if not self.anti_freeze_active:
            return
        self._clear_transient_error(restore_status=False)
        self._success_status_timer.stop()
        self._last_success_text = f"Sent: {message}"
        self.anti_freeze_page.set_status(self._last_success_text)

    def on_vote_done(self, payload):
        target = payload.get("target", "")
        if not target:
            return
        mode = payload.get("mode", "")
        has_more = payload.get("has_more", True)
        is_final_success = mode in ("A", "C") and not has_more

        self._clear_transient_error(restore_status=False)
        if is_final_success:
            self._last_success_text = f"<i>{target} voted. All targets voted successfully.</i>"
        else:
            self._last_success_text = f"<i>{target} voted</i>"
        self.session_page.set_fast_status(self._last_success_text)
        self._success_status_timer.stop()
        self._success_status_timer.start(2000)

    def on_queue_state(self, queue_state):
        if self._pending_auth_message:
            return
        if not queue_state.get("vote_active", False):
            return
        self._latest_queue_state = dict(queue_state)
        self.session_page.set_queue_state(queue_state)
        if self._transient_error_active or self._transient_error_timer.isActive():
            return
        if self._success_status_timer.isActive():
            return
        self._show_waiting_status(queue_state.get("next_target", ""))

    def on_queue_completed(self, payload):
        mode = payload.get("mode", "")
        preserve_targets = mode in ("A", "C")
        self._apply_stopped_ui("", preserve_targets=preserve_targets, show_status=False)
        if not self._success_status_timer.isActive():
            target = payload.get("target", "")
            if target:
                self._last_success_text = f"<i>{target} voted. All targets voted successfully.</i>"
                self.session_page.set_fast_status(self._last_success_text)
                self._success_status_timer.start(2000)
            else:
                self.session_page.set_fast_status("")

    def on_game_state(self, state):
        if self._pending_auth_message:
            return
        self._clear_transient_error()
        was_in_party = self.last_game_state.get("in_party", False)
        was_in_game = self.last_game_state.get("in_game", False)
        self.last_game_state = state
        self.session_page.set_presence_state(state)
        self.anti_afk_page.set_presence_state(state)
        self.anti_freeze_page.set_presence_state(state)

        if self.fast_vote_active and was_in_party and not state.get("in_party", False):
            self._stop_active_process("Not in party. Prefire stopped.", preserve_targets=False)
        if self.anti_afk_active and was_in_game and not state.get("in_game", False):
            self._stop_active_process("Not in game. AntiAFK stopped.", preserve_targets=True)
        if self.anti_freeze_active and was_in_game and not state.get("in_game", False):
            self._stop_active_process(
                "Not in game. AntiFreeze stopped.",
                preserve_targets=True,
                clear_anti_freeze_message=True,
            )

    def on_game_over(self):
        self._clear_transient_error(restore_status=False)
        if self.fast_worker is not None and self.fast_vote_active:
            self._stop_active_process("Game is over. Prefire stopped.", preserve_targets=False)
            return
        if self.anti_afk_worker is not None and self.anti_afk_active:
            self._stop_active_process("Game is over. AntiAFK stopped.", preserve_targets=True)
            return
        if self.anti_freeze_worker is not None and self.anti_freeze_active:
            self._stop_active_process(
                "Game is over. AntiFreeze stopped.",
                preserve_targets=True,
                clear_anti_freeze_message=True,
            )
            return
        self._set_status("Game is over.")

    def on_worker_error(self, text):
        self._show_transient_error(text)

    def on_anti_afk_worker_error(self, text):
        self._show_transient_error(text)

    def on_anti_freeze_worker_error(self, text):
        self._show_transient_error(text)

    def on_monitor_error(self, text):
        self._show_transient_error(text)

    def on_mode_switched(self, mode):
        _ = mode
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        self._latest_queue_state = {}

    def on_session_expired(self, text):
        self.stop_workers(cancel_transient=False)
        self._show_transient_error(text, pending_auth_message=text)

    def _apply_captured_key(self, key):
        if key == Qt.Key_Escape:
            self.capture_emergency_key = False
            self._refresh_emergency_caption()
            return True

        if key in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta):
            return True

        self.capture_emergency_key = False
        self.emergency_key = key
        self.emergency_shortcut.setKey(QKeySequence(self.emergency_key))
        self.settings_store.save_emergency_key(self.emergency_key)
        self._refresh_emergency_caption()
        return True

    def eventFilter(self, obj, event):
        if self.capture_emergency_key and event.type() == QEvent.KeyPress:
            return self._apply_captured_key(event.key())
        return super().eventFilter(obj, event)

    def closeEvent(self, event):
        self.stop_workers()
        if self.auth_worker is not None and self.auth_worker.isRunning():
            self.auth_worker.wait(1500)
        event.accept()

    def _show_waiting_status(self, target):
        if self._transient_error_active or self._transient_error_timer.isActive():
            return
        if target:
            self.session_page.set_fast_status(f"waiting to vote {target}")
        else:
            self.session_page.set_fast_status("")

    def _on_success_status_timeout(self):
        self._last_success_text = ""
        if self._transient_error_active or self._transient_error_timer.isActive():
            return

        if self.fast_vote_active:
            self._show_waiting_status(self._latest_queue_state.get("next_target", ""))
            return
        if self.anti_afk_active:
            self._show_anti_afk_countdown_status()
            return
        if self.anti_freeze_active:
            self._show_anti_freeze_runtime_status()
            return

        self._set_status("")

    def _on_anti_afk_countdown_tick(self):
        if not self.anti_afk_active:
            self._anti_afk_countdown_timer.stop()
            return
        if self._transient_error_active or self._transient_error_timer.isActive():
            return
        if self._success_status_timer.isActive():
            return
        self._show_anti_afk_countdown_status()

    def _on_transient_error_timeout(self):
        self._transient_error_active = False
        if self._pending_auth_message:
            message = self._pending_auth_message
            self._pending_auth_message = ""
            self._return_to_auth(message, is_error=True)
            return
        self._restore_runtime_status()

    def _cancel_status_timers(self, include_transient=False):
        self._success_status_timer.stop()
        self._reset_anti_afk_countdown_state(stop_timer=True)
        if include_transient:
            self._transient_error_timer.stop()
            self._transient_error_active = False
            self._pending_auth_message = ""

    def _show_transient_error(self, text, pending_auth_message=""):
        if pending_auth_message:
            self._pending_auth_message = pending_auth_message
        self._transient_error_active = True
        self._set_status(text, is_error=True)
        self._transient_error_timer.start(2000)

    def _clear_transient_error(self, restore_status=True):
        if not (self._transient_error_active or self._transient_error_timer.isActive() or self._pending_auth_message):
            return
        self._transient_error_timer.stop()
        self._transient_error_active = False
        self._pending_auth_message = ""
        if restore_status:
            self._restore_runtime_status()

    def _restore_runtime_status(self):
        if self._success_status_timer.isActive() and self._last_success_text:
            self._set_status(self._last_success_text)
            return
        if self.fast_vote_active:
            self._show_waiting_status(self._latest_queue_state.get("next_target", ""))
            return
        if self.anti_afk_active:
            self._show_anti_afk_countdown_status()
            return
        if self.anti_freeze_active:
            self._show_anti_freeze_runtime_status()
            return
        self._set_status("")

    def _stop_active_process(
        self,
        status_text,
        preserve_targets,
        anti_afk_transient_stop=False,
        clear_anti_freeze_message=False,
    ):
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        if self.app_mode == "antiafk":
            if self.anti_afk_worker is not None:
                self.anti_afk_worker.stop_sending(status_text)
            self._apply_anti_afk_stopped_ui(
                status_text,
                show_status=True,
                transient=anti_afk_transient_stop,
            )
            return

        if self.app_mode == "antifreeze":
            if self.anti_freeze_worker is not None:
                self.anti_freeze_worker.stop_sending(status_text)
            self._apply_anti_freeze_stopped_ui(
                status_text,
                show_status=True,
                clear_message=clear_anti_freeze_message,
            )
            return

        if self.fast_worker is not None:
            self.fast_worker.stop_voting(status_text)
        self._apply_stopped_ui(status_text, preserve_targets=preserve_targets, show_status=True)

    def _apply_stopped_ui(self, status_text, preserve_targets, show_status=True):
        if preserve_targets:
            self.session_page.refresh_targets_view()
        else:
            self.session_page.clear_targets(reset_mode=False, clear_status=False)
        self.session_page.set_running(False)
        self._latest_queue_state = {}
        if show_status:
            self.session_page.set_fast_status(status_text)

    def _apply_anti_afk_stopped_ui(self, status_text, show_status=True, transient=False):
        self._reset_anti_afk_countdown_state(stop_timer=True)
        self.anti_afk_active = False
        self._sync_emergency_shortcut_enabled()
        self.anti_afk_page.set_running(False)
        if show_status:
            self.anti_afk_page.set_status(status_text)
            if transient:
                self._last_success_text = status_text
                self._success_status_timer.stop()
                self._success_status_timer.start(2000)

    def _apply_anti_freeze_stopped_ui(self, status_text, show_status=True, clear_message=False):
        self.anti_freeze_active = False
        self._sync_emergency_shortcut_enabled()
        self.anti_freeze_page.set_running(False)
        if clear_message:
            self.anti_freeze_page.clear_message_input(clear_status=False)
        if show_status:
            self.anti_freeze_page.set_status(status_text)

    def _reset_anti_afk_countdown_state(self, stop_timer=False):
        if stop_timer:
            self._anti_afk_countdown_timer.stop()
        self._anti_afk_next_send_at = None

    def _show_anti_afk_countdown_status(self):
        if not self.anti_afk_active:
            return
        if self._success_status_timer.isActive():
            return
        if self._anti_afk_next_send_at is None:
            self.anti_afk_page.set_status("Sending AntiAFK message...")
            return
        seconds_left = math.ceil(max(0, self._anti_afk_next_send_at - time.monotonic()))
        self.anti_afk_page.set_status(f"Next message in {seconds_left} sec")

    def _show_anti_freeze_runtime_status(self):
        if not self.anti_freeze_active:
            return
        if self._last_success_text:
            self.anti_freeze_page.set_status(self._last_success_text)
            return
        self.anti_freeze_page.set_status("Sending AntiFreeze message...")

    def _switch_page(self, page):
        self.stack.setCurrentWidget(page)
        self._animate_page(page)

    def _animate_page(self, page):
        effect = QGraphicsOpacityEffect(page)
        page.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(220)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.OutCubic)

        def clear_effect():
            page.setGraphicsEffect(None)

        animation.finished.connect(clear_effect)
        self._page_fade_animation = animation
        animation.start()
