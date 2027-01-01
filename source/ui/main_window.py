import json
import math
import os
import subprocess
import sys
import time

from PyQt5.QtCore import QEvent, QLibraryInfo, QProcess, QSize, QTimer, QTranslator, QUrl, Qt
from PyQt5.QtGui import QDesktopServices, QIcon, QKeySequence
from PyQt5.QtWidgets import (
    QAction,
    QActionGroup,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QShortcut,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from core.anti_check import CHAT_LIMIT
from core.boss_chat import BossChatOptions, POLICE, canonical_role
from core.critical_phrases import name_key
from core.day_watch import DayWatchWorker
from core.auth_store import AuthStore
from core.client import MafiaClient
from core.freeze_monitor import FreezePartyView, FreezeRequest
from core.live_log import LiveLogRequest, LiveLogView
from core.messages import Message, request_error
from core.paths import (
    TIMEOUT_CSV, default_export_path, ensure_user_json_file, get_app_data_dir, get_resource_path, get_user_data_path,
)
from core.refresh import DEFAULT_REFRESH_MS
from core.settings_store import SettingsStore
from core.player_marks import PlayerMarks
from core.vote_safety import VoteSafety
from core.vote_reactions import REACTIVE
from core.turn_closures import export_logs
from core.workers import (
    AntiAfkWorker, AntiCheckWorker, AntiFreezeWorker, CalcWorker, CloseClientWorker, FastVoteWorker, FinishOffWorker,
    LogMonitorWorker, SigninWorker,
)
from .anti_afk_page import AntiAfkPage
from .anti_freeze_page import AntiFreezePage
from .anti_afk_messages_editor import AntiAfkMessagesEditorDialog
from .auth_page import AuthPage
from .calc_page import CalcPage
from .controls import PageStack, resize_to_screen
from .find_freeze_page import FindFreezePage
from .vote_assist_page import VoteAssistPage
from .game_status import set_game_status
from .help_dialog import HelpDialog
from .language import LANGUAGES, MODE_NAMES, Language
from .live_log_page import LiveLogPage
from .mode_picker_page import ModePickerPage
from .party_sound import PartyStartSound


_ACTION_WORKERS = {
    "prefire": "fast_worker", "finishoff": "finish_off_worker", "antiafk": "anti_afk_worker",
    "antifreeze": "anti_freeze_worker", "anticheck": "anti_check_worker", "daywatch": "day_watch_worker",
}


_MODE_WORKERS = {
    "prefire": ("prefire", "finishoff", "daywatch"),
    "antifreeze": ("antifreeze", "anticheck"),
    "antiafk": ("antiafk",),
}


def _action_group(mode):
    if mode in {"antiafk", "antifreeze"}:
        return "chat"
    if mode == "prefire":
        return "vote"
    return None


class MainWindow(QMainWindow):
    def __init__(self, owner=None, window_id=0):
        super().__init__()
        self._owner = self if owner is None else owner
        self._window_id = window_id
        self._session_active = False
        self._workers_enabled = False
        if owner is None:
            self._windows = {0: self}
            self._next_window_id = 1
            self._session_final = None
            self._has_party_presence = False
            self._seen_parties = set()
        else:
            self.setAttribute(Qt.WA_DeleteOnClose)

        if owner is None:
            self.auth_path = get_user_data_path("auth.json")
            self.settings_path = get_user_data_path("settings.json")
            self.anti_afk_messages_path = get_user_data_path("anti_afk_messages.json")
            self._ensure_user_json_defaults()
            self.icon_paths = self._build_icon_paths()
            self._apply_app_icon()
            self._party_start_sound = PartyStartSound(self)
            self.auth_store = AuthStore(str(self.auth_path))
            self.settings_store = SettingsStore(str(self.settings_path))
            self.language = Language(self.settings_store.load().get("language"))
            self._qt_translator = QTranslator(self)
            self._has_qt_translation = False
            self._translate_qt_controls()
            self.client = MafiaClient()
        else:
            self.auth_path = owner.auth_path
            self.settings_path = owner.settings_path
            self.anti_afk_messages_path = owner.anti_afk_messages_path
            self.auth_store = owner.auth_store
            self.settings_store = owner.settings_store
            self.icon_paths = owner.icon_paths
            self.setWindowIcon(owner.windowIcon())
            self.language = owner.language
            self.client = owner.client

        self.player_marks = PlayerMarks(self.settings_store) if owner is None else owner.player_marks
        self.vote_safety = VoteSafety() if owner is None else owner.vote_safety
        self.player_marks.changed.connect(self._sync_vote_marks)

        self.capture_emergency_key = False
        self.emergency_key = self.settings_store.load_emergency_key(Qt.Key_F12) if owner is None else owner.emergency_key
        self.app_mode = None
        self._refresh_interval_value = DEFAULT_REFRESH_MS if owner is None else owner._refresh_interval_value
        self._calc_manual_id = ""
        self._calc_generation = 0
        self._freeze_generation = 0
        self._live_log_generation = 0
        self._live_log_manual_id = ""
        self._freeze_view = "", None, False
        self.fast_worker = None
        self.finish_off_worker = None
        self.day_watch_worker = None
        self._watch_modes = set()
        self.anti_afk_worker = None
        self.anti_freeze_worker = None
        self.anti_check_worker = None
        self.log_worker = None
        self.calc_worker = None
        self.auth_worker = None
        self.auth_payload = None
        self._retired_workers = set()
        self._closing_clients = set()
        self._closing = False
        self._final_client_close_started = False
        self.fast_vote_active = False
        self._finish_off_vote = None
        self.anti_afk_active = False
        self.anti_freeze_active = False
        self.anti_check_active = False
        self.last_game_state = {
            "in_game": False,
            "in_party": False,
            "party_id": "",
            "location": "",
            "players": [],
        }
        self._latest_queue_state = {}
        self._last_success_text = ""
        self._anti_afk_send_interval_seconds = 60
        self._anti_afk_next_send_at = None
        self._transient_error_active = False
        self._transient_from_monitor = False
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
        self.setMinimumWidth(420)
        resize_to_screen(self, 980, 720)
        if owner is None:
            self._load_auth()
            self._setup_emergency_shortcut()
        else:
            self._workers_enabled = owner._workers_enabled
            self._refresh_emergency_caption()
        QApplication.instance().installEventFilter(self)

    def _build_icon_paths(self):
        def _norm(relative_path):
            return str(get_resource_path(relative_path)).replace("\\", "/")

        return {
            "app": _norm("resources/icons/icon.svg"),
            "combobox": _norm("resources/icons/combobox.svg"),
            "select": _norm("resources/icons/select.svg"),
            "trash": _norm("resources/icons/trash.svg"),
            "copy": _norm("resources/icons/copy.svg"),
            "up": _norm("resources/icons/up.svg"),
            "down": _norm("resources/icons/down.svg"),
            "bell_off": _norm("resources/icons/bell-off.svg"),
            "bell_on": _norm("resources/icons/bell-on.svg"),
            "flag_ru": _norm("resources/icons/flag_ru.png"),
            "flag_en": _norm("resources/icons/flag_en.png"),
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
        self.stack = PageStack()
        self.setCentralWidget(self.stack)
        self.auth_page = AuthPage(self.language)
        self.mode_picker_page = ModePickerPage(self.language)
        self.session_page = VoteAssistPage(self.icon_paths, self.language)
        self.session_page.vote_safety = self.vote_safety
        self.anti_afk_page = AntiAfkPage(
            messages_path=str(self.anti_afk_messages_path), language=self.language,
        )
        self.anti_freeze_page = AntiFreezePage(self.language, self.settings_store)
        self.anti_freeze_page.vote_safety = self.vote_safety
        self.session_page.stop_list.changed.connect(self._refresh_protection_views)
        self.session_page.protection_settings_changed.connect(self._refresh_protection_views)
        self.find_freeze_page = FindFreezePage(self.icon_paths["copy"], self.language)
        self.calc_page = CalcPage(self.language)
        self.live_log_page = LiveLogPage(self.language, self.player_marks)
        self.stack.addWidget(self.auth_page)
        self.stack.addWidget(self.mode_picker_page)
        self.stack.addWidget(self.session_page)
        self.stack.addWidget(self.anti_afk_page)
        self.stack.addWidget(self.anti_freeze_page)
        self.stack.addWidget(self.find_freeze_page)
        self.stack.addWidget(self.calc_page)
        self.stack.addWidget(self.live_log_page)
        self.stack.setCurrentWidget(self.auth_page)

        self.auth_page.login_requested.connect(self.on_login_requested)
        self.mode_picker_page.mode_selected.connect(self._switch_app_mode)
        self.session_page.interval_changed.connect(self.on_interval_changed)
        self.session_page.start_requested.connect(self.on_start_requested)
        self.session_page.stop_requested.connect(self.on_stop_requested)
        self.session_page.emergency_setup_requested.connect(self.on_setup_emergency_key)
        self.session_page.finish_requested.connect(self.on_finish_off_start_requested)
        self.session_page.sequence_stop_requested.connect(self._stop_sequence)
        self.session_page.finish_stop_requested.connect(self._stop_finish)
        self.session_page.watch_requested.connect(self._start_day_watch)
        self.session_page.watch_stop_requested.connect(self._stop_day_watch)
        self.anti_afk_page.interval_changed.connect(self.on_interval_changed)
        self.anti_afk_page.start_requested.connect(self.on_anti_afk_start_requested)
        self.anti_afk_page.stop_requested.connect(self.on_stop_requested)
        self.anti_afk_page.emergency_setup_requested.connect(self.on_setup_emergency_key)
        self.anti_afk_page.edit_messages_requested.connect(self.on_edit_anti_afk_messages_requested)
        self.anti_freeze_page.interval_changed.connect(self.on_interval_changed)
        self.anti_freeze_page.start_requested.connect(self.on_anti_freeze_start_requested)
        self.anti_freeze_page.stop_requested.connect(self.on_stop_requested)
        self.anti_freeze_page.check_requested.connect(self._start_checks)
        self.anti_freeze_page.check_stop_requested.connect(self._stop_checks)
        self.anti_freeze_page.check_exclusions_changed.connect(self._update_check_exclusions)
        self.anti_freeze_page.emergency_setup_requested.connect(self.on_setup_emergency_key)
        self.calc_page.party_selected.connect(self._select_calc_party)
        self.find_freeze_page.party_selected.connect(self._select_freeze_party)
        self.find_freeze_page.follow_changed.connect(self._set_freeze_follow)
        self.live_log_page.party_selected.connect(self._request_live_log)
        self.live_log_page.retry_requested.connect(self._retry_live_log)

        self._build_menu_shell()
        self._set_session_shell(False)

    def _build_menu_shell(self):
        menu = self.menuBar()
        self.window_menu = menu.addMenu("")
        self.new_window_action = self.window_menu.addAction("")
        self.new_window_action.setShortcut(QKeySequence.New)
        self.new_window_action.setAutoRepeat(False)
        self.new_window_action.triggered.connect(self._open_mode_window)
        self.choose_mode_action = self.window_menu.addAction("")
        self.choose_mode_action.triggered.connect(self._show_mode_picker)

        self.modes_menu = menu.addMenu("")

        self.modes_group = QActionGroup(self)
        self.modes_group.setExclusive(True)
        self.fast_vote_action = QAction(self, checkable=True)
        self.anti_afk_action = QAction(self, checkable=True)
        self.anti_freeze_action = QAction(self, checkable=True)
        self.find_freeze_action = QAction(self, checkable=True)
        self.calc_action = QAction(self, checkable=True)
        self.live_log_action = QAction(self, checkable=True)
        self.mode_actions = {
            "prefire": self.fast_vote_action,
            "antifreeze": self.anti_freeze_action,
            "antiafk": self.anti_afk_action,
            "findfreeze": self.find_freeze_action,
            "calc": self.calc_action,
            "livelog": self.live_log_action,
        }
        for mode, action in self.mode_actions.items():
            action.triggered.connect(lambda _checked, mode=mode: self._switch_app_mode(mode))
            self.modes_group.addAction(action)
            self.modes_menu.addAction(action)
        self.help_menu = menu.addMenu("")
        self.help_menu.setObjectName("helpMenu")
        self.help_user_guide_action = QAction(self)
        self.help_user_guide_action.triggered.connect(self.on_open_user_guide)
        self.help_menu.addAction(self.help_user_guide_action)
        self.help_menu.addSeparator()
        self.export_logs_action = self.help_menu.addAction("")
        self.export_logs_action.triggered.connect(self._export_logs)
        self.open_data_folder_action = self.help_menu.addAction("")
        self.open_data_folder_action.triggered.connect(self._open_data_folder)

        corner_widget = QWidget()
        corner_layout = QHBoxLayout(corner_widget)
        corner_layout.setContentsMargins(0, 0, 4, 0)
        corner_layout.setSpacing(3)
        if self._owner is self:
            bell_icon = QIcon()
            bell_icon.addFile(self.icon_paths["bell_off"], state=QIcon.Off)
            bell_icon.addFile(self.icon_paths["bell_on"], state=QIcon.On)
            self.bell_action = QAction(bell_icon, "", self, checkable=True)
            self.bell_action.toggled.connect(self._on_bell_toggled)
        self.bell_button = QToolButton()
        self.bell_button.setObjectName("bellButton")
        self.bell_button.setDefaultAction(self._owner.bell_action)
        self.bell_button.setIconSize(QSize(20, 20))
        self.bell_button.setFixedSize(28, 28)
        self.bell_button.setFocusPolicy(Qt.TabFocus)
        corner_layout.addWidget(self.bell_button, alignment=Qt.AlignVCenter)

        self.language_button = QToolButton()
        self.language_button.setObjectName("languageButton")
        self.language_button.setIconSize(QSize(24, 16))
        self.language_button.setFixedSize(34, 28)
        self.language_button.setFocusPolicy(Qt.TabFocus)
        self.language_button.clicked.connect(self._toggle_language)
        corner_layout.addWidget(self.language_button, alignment=Qt.AlignVCenter)

        self.modes_button = QToolButton()
        self.modes_button.setObjectName("modesButton")
        self.modes_button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.modes_button.setFocusPolicy(Qt.TabFocus)
        self.modes_button.clicked.connect(self._show_mode_picker)
        corner_layout.addWidget(self.modes_button, alignment=Qt.AlignVCenter)

        self.logout_button = QToolButton()
        self.logout_button.setObjectName("logoutButton")
        self.logout_button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.logout_button.setFocusPolicy(Qt.TabFocus)
        self.logout_button.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)
        self.logout_button.clicked.connect(self.on_logout)
        corner_layout.addWidget(self.logout_button)
        corner_widget.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)
        corner_widget.setMinimumHeight(36)
        self.menuBar().setCornerWidget(corner_widget, Qt.TopRightCorner)
        self.language.changed.connect(self._retranslate_shell)
        self._retranslate_shell()

    def _retranslate_shell(self):
        tr = self.language.text
        self.window_menu.setTitle(tr("Window"))
        self.modes_menu.setTitle(tr("Mode"))
        self.modes_button.setText(tr("Mode"))
        self.modes_button.setToolTip(tr("Choose mode"))
        self.choose_mode_action.setText(tr("Choose mode"))
        self.new_window_action.setText(tr("New window"))
        for mode, action in self.mode_actions.items():
            action.setText(tr(MODE_NAMES[mode]))
        self.help_menu.setTitle(tr("Help"))
        self.help_user_guide_action.setText(tr("User guide"))
        self.export_logs_action.setText(tr("Export logs"))
        self.open_data_folder_action.setText(tr("Open data folder"))
        self.logout_button.setText(tr("Log out"))
        self.bell_button.setAccessibleName(tr("Party start sound"))
        if self._owner is self:
            self.bell_action.setText(tr("Party start sound"))
            self.bell_action.setToolTip(tr("Play a sound when your party starts"))
        code = self.language.code
        target = "en" if code == "ru" else "ru"
        caption = tr("Switch interface to {language}", language=tr(LANGUAGES[target]))
        self.language_button.setIcon(QIcon(self.icon_paths[f"flag_{code}"]))
        self.language_button.setToolTip(caption)
        self.language_button.setAccessibleName(caption)
        self._update_window_title()
        self._update_mode_actions()

    def _export_logs(self):
        tr = self.language.text
        title = tr("Export logs")
        try:
            if not get_user_data_path(TIMEOUT_CSV).is_file():
                QMessageBox.information(self, title, tr("No logs to export yet."))
                return
            dialog = QFileDialog(self, title, str(default_export_path()))
            dialog.setAcceptMode(QFileDialog.AcceptSave)
            dialog.setNameFilter(tr("CSV files (*.csv)"))
            dialog.setDefaultSuffix("csv")
            try:
                if dialog.exec_():
                    export_logs(dialog.selectedFiles()[0])
            finally:
                dialog.deleteLater()
        except OSError:
            QMessageBox.warning(self, title, tr("Could not export logs. Choose another CSV file and try again."))

    def _open_data_folder(self):
        tr = self.language.text
        try:
            folder = str(get_app_data_dir())
            if QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
                return
            # A minimal WSLg distro may have no desktop file manager.
            if sys.platform == "linux" and os.environ.get("WSL_DISTRO_NAME"):
                unc = subprocess.check_output(["wslpath", "-w", folder], text=True, timeout=2).strip()
                if unc and QProcess.startDetached("explorer.exe", [unc]):
                    return
        except (OSError, subprocess.SubprocessError):
            pass
        QMessageBox.warning(self, tr("Open data folder"), tr("Could not open the data folder."))

    def _translate_qt_controls(self):
        app = QApplication.instance()
        if self.language.code == "ru":
            path = QLibraryInfo.location(QLibraryInfo.TranslationsPath)
            if self._qt_translator.load("qtbase_ru", path):
                self._has_qt_translation = app.installTranslator(self._qt_translator)
        elif self._has_qt_translation:
            app.removeTranslator(self._qt_translator)
            self._has_qt_translation = False

    def _toggle_language(self):
        code = "en" if self.language.code == "ru" else "ru"
        self.language.select(code)
        self._owner._translate_qt_controls()
        for window in self._owner._windows.values():
            window._refresh_emergency_caption()
        try:
            self.settings_store.save_language(code)
        except OSError:
            self._show_save_error()
        self.stack.fade_in()

    def _show_save_error(self):
        QMessageBox.warning(self, "SnakePit", self.language.text("Failed to save the file."))

    def _on_bell_toggled(self, checked):
        if not checked:
            self._party_start_sound.stop()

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
            QCheckBox#rememberMe {
                color: #243447;
                spacing: 7px;
                padding: 3px 4px;
                border: 1px solid transparent;
                border-radius: 6px;
            }
            QCheckBox#rememberMe:hover { background: transparent; }
            QCheckBox#rememberMe:focus { border-color: transparent; }
            QCheckBox#rememberMe:disabled { color: #65768c; background: transparent; }
            QCheckBox#rememberMe::indicator {
                width: 14px;
                height: 14px;
                border: 1px solid #859ab4;
                border-radius: 4px;
                background: #ffffff;
            }
            QCheckBox#rememberMe::indicator:checked { background: #ddecff; border-color: #5681b6; }
            QCheckBox#rememberMe::indicator:disabled { background: #e8edf4; }
            QCheckBox { spacing: 7px; background: transparent; }
            QCheckBox::indicator {
                width: 15px;
                height: 15px;
                border: 1px solid #859ab4;
                border-radius: 4px;
                background: #ffffff;
            }
            QCheckBox::indicator:checked { background: #ddecff; border-color: #5681b6; }
            QCheckBox::indicator:disabled { background: #e8edf4; border-color: #b6c1ce; }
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
            QPushButton#partyOpenLog {
                padding: 2px 8px;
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
            QToolButton#logoutButton {
                background: #c62828;
                color: white;
                border: 1px solid #9a1f1f;
                font-weight: 600;
                border-radius: 8px;
                padding: 0 5px;
            }
            QToolButton#logoutButton:hover {
                background: #b71c1c;
            }
            QToolButton#logoutButton:pressed {
                background: #9d1717;
            }
            QToolButton#modesButton {
                min-height: 28px;
                padding: 0 5px;
                color: #60420d;
                background: #fff0c8;
                border: 1px solid #d5ab60;
                border-radius: 8px;
                font-weight: 600;
            }
            QToolButton#modesButton:hover {
                background: #ffe6a4;
            }
            QToolButton#modesButton:pressed {
                background: #f7d689;
            }
            QToolButton#modesButton:focus {
                border: 2px solid #805711;
                padding: 0 4px;
            }
            QToolButton#languageButton, QToolButton#bellButton {
                background: #e4edf9;
                border: 1px solid #a2b9d7;
                border-radius: 6px;
            }
            QToolButton#languageButton:hover, QToolButton#languageButton:pressed,
            QToolButton#bellButton:hover, QToolButton#bellButton:pressed {
                background: #d8e6f6;
            }
            QToolButton#bellButton:checked {
                background: #c9e2ff;
                border-color: #467fbd;
            }
            QToolButton#languageButton:focus, QToolButton#bellButton:focus {
                border-color: #2c7be5;
            }
            QTableWidget, QTableView#calcPlayers {
                border: 1px solid #d3dce8;
                border-radius: 9px;
                padding: 2px;
                gridline-color: #ecf1f7;
                background: #ffffff;
                alternate-background-color: #f8fbff;
            }
            QTableView#calcPlayers::item {
                padding: 0 5px;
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
                padding-left: 4px;
            }
            QMenuBar::item {
                height: 40px;
                padding: 0 2px;
                margin: 0;
                color: #243447;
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
            QMenu::item:disabled {
                background: transparent;
                color: #6d798a;
            }
            QMenu#helpMenu::separator { height: 6px; background: transparent; }
        """

        icon_style = f"""
            QCheckBox#rememberMe::indicator:checked {{
                image: url("{self.icon_paths['select']}");
            }}
            QCheckBox::indicator:checked {{
                image: url("{self.icon_paths['select']}");
            }}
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
        compact_style = """
            QMainWindow { background: #e9efee; color: #233b40; }
            QFrame#sessionBlock {
                background: #fbfdfc;
                border: 1px solid #cddbd8;
                border-radius: 12px;
            }
            QLabel#sectionTitle {
                color: #21443f;
                font-size: 15px;
                font-weight: 600;
            }
            QLabel#subtleText { color: #516761; }
            QPushButton {
                min-height: 23px;
                padding: 3px 10px;
                border-radius: 7px;
                border: 1px solid #bdceca;
                background: #f3f8f6;
                color: #29443f;
            }
            QPushButton:hover { background: #e6f1ed; }
            QPushButton:pressed { background: #d7e8e1; }
            QPushButton#primaryButton {
                background: #176b61;
                color: white;
                border-color: #14594f;
                font-weight: 600;
            }
            QPushButton#primaryButton:hover { background: #145e55; }
              QPushButton#primaryButton:disabled, QPushButton#primaryButton:disabled:hover {
                  background: #e4ebe7; border-color: #cbd9d1; color: #78897f;
              }
            QPushButton#dangerButton { background: #a63d48; border-color: #92333d; color: white; }
            QPushButton#dangerButton:hover { background: #91323c; }
              QPushButton#dangerButton:disabled, QPushButton#dangerButton:disabled:hover {
                  background: #e4ebe7; border-color: #cbd9d1; color: #78897f;
              }
            QPushButton#protectionButton:checked {
                background: #d9eee5; border-color: #8ebba6; color: #245c45;
            }
            QPushButton#protectionButton:!checked {
                background: #f9e9d4; border-color: #d5ad76; color: #754719;
            }
            QPushButton#playerChip {
                min-height: 20px; padding: 2px 6px; border-radius: 7px;
                background: #e7f2ee; border-color: #c1d9ce; color: #285447;
            }
            QPushButton:disabled {
                background: #e9eeec; color: #788782; border-color: #d3ddda;
            }
            QLineEdit, QComboBox, QSpinBox {
                min-height: 25px; padding-top: 2px; padding-bottom: 2px;
                border-color: #bdceca; border-radius: 7px;
                selection-background-color: #277c70;
            }
            QCheckBox, QCheckBox:hover, QCheckBox:pressed, QCheckBox:focus {
                background: transparent; border: 1px solid transparent;
                padding: 2px; spacing: 7px; color: #29443f;
            }
            QCheckBox::indicator { background: white; border: 1px solid #829c92; }
            QCheckBox::indicator:checked { background: #d5eadf; border-color: #54856f; }
            QScrollBar:vertical { width: 9px; background: transparent; margin: 0; }
            QScrollBar::handle:vertical { background: #b7c9c2; border-radius: 4px; min-height: 24px; }
            QScrollBar::handle:vertical:disabled { background: transparent; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
        """
        self.setStyleSheet(base_style + icon_style + compact_style)

    def _set_session_shell(self, active):
        self._session_active = active
        self.bell_button.setVisible(active)
        self.logout_button.setVisible(active)
        self.logout_button.setEnabled(active)
        self.modes_button.setVisible(active)
        self.window_menu.menuAction().setVisible(active)
        self.modes_menu.menuAction().setVisible(active)
        self.help_menu.menuAction().setVisible(True)
        self._update_window_title()
        self._update_mode_actions()

    def _update_window_title(self):
        title = self.language.text(MODE_NAMES.get(self.app_mode, "Choose a mode"))
        self.setWindowTitle(f"SnakePit · {title}" if self._session_active else "SnakePit")

    def _update_mode_actions(self):
        for mode, action in self.mode_actions.items():
            action.setChecked(self._session_active and mode == self.app_mode)
        self.choose_mode_action.setEnabled(self._session_active and self.app_mode is not None)
        self.new_window_action.setEnabled(self._session_active)

    def _show_mode_picker(self):
        if self._session_active and not self._closing:
            if self.stack.currentWidget() is self.mode_picker_page:
                self._dismiss_help()
                self.mode_picker_page.focus_selected()
            else:
                self._switch_app_mode(None)

    def _open_mode_window(self):
        if not self._session_active or self._closing or self._owner._closing:
            return None
        self._dismiss_help()
        owner = self._owner
        window_id = owner._next_window_id
        owner._next_window_id += 1
        window = MainWindow(owner, window_id)
        owner._windows[window_id] = window
        window._set_session_shell(True)
        window._freeze_view = owner._freeze_view
        window.on_game_state(owner.last_game_state)
        window._switch_app_mode(None)
        area = self.screen().availableGeometry()
        window.move(
            max(area.left(), min(self.x() + 32, area.right() - window.width() + 1)),
            max(area.top(), min(self.y() + 32, area.bottom() - window.height() + 1)),
        )
        window.show()
        window.mode_picker_page.focus_selected()
        return window

    def _page_for_app_mode(self, mode=None):
        target_mode = self.app_mode if mode is None else mode
        if target_mode is None:
            return self.mode_picker_page
        if target_mode == "antiafk":
            return self.anti_afk_page
        if target_mode == "antifreeze":
            return self.anti_freeze_page
        if target_mode == "findfreeze":
            return self.find_freeze_page
        if target_mode == "calc":
            return self.calc_page
        if target_mode == "livelog":
            return self.live_log_page
        return self.session_page

    def _set_status(self, text, is_error=False):
        page = self._page_for_app_mode()
        if page is self.session_page:
            page.set_fast_status(text, is_error=is_error)
        elif page is not self.mode_picker_page:
            page.set_status(text, is_error=is_error)

    def _sync_refresh_interval_controls(self, value):
        self.session_page.set_interval_value(value)
        self.anti_afk_page.set_interval_value(value)
        self.anti_freeze_page.set_interval_value(value)

    def _sync_emergency_shortcut_enabled(self):
        owner = self._owner
        owner.emergency_shortcut.setEnabled(any(window._has_active_process() for window in owner._windows.values()))

    def _has_active_process(self):
        return (
            self.fast_vote_active or self._finish_off_vote is not None or bool(self._watch_modes) or self.anti_afk_active
            or self.anti_freeze_active or self.anti_check_active
        )

    def _switch_app_mode(self, mode, *, transferred_mode=None):
        if (mode is not None and mode not in self.mode_actions) or not self._session_active or self._closing:
            return
        if mode == self.app_mode and self.stack.currentWidget() == self._page_for_app_mode():
            return
        self._dismiss_help()

        if group := _action_group(mode):
            for window in self._owner._windows.values():
                if window is not self and not window._closing and _action_group(window.app_mode) == group:
                    window._switch_app_mode(None, transferred_mode=window.app_mode)

        previous_mode = self.app_mode
        shared_party = ""
        if previous_mode == "livelog" and mode in {"calc", "findfreeze"}:
            shared_party = self.live_log_page.party_id
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        self._latest_queue_state = {}
        self._stop_process_for_mode(previous_mode, "")
        for action in _MODE_WORKERS.get(previous_mode, ()):
            self._retire_worker(_ACTION_WORKERS[action])
        self.capture_emergency_key = False

        self.app_mode = mode
        if mode is not None:
            self.mode_picker_page.select_mode(mode)
        self._update_mode_actions()
        self._update_window_title()
        self._sync_refresh_interval_controls(self._refresh_interval_value)
        self._sync_emergency_shortcut_enabled()
        self._start_action_worker(mode)

        if mode is None:
            self.mode_picker_page.set_transferred_mode(transferred_mode)
        elif mode == "prefire":
            page = self.session_page
            page.reset_selection_to_default()
            page.set_presence_state(self.last_game_state)
            self._sync_vote_marks(self.last_game_state.get("party_id"))
            self.session_page.refresh_stop_list()
            if page.turn_key and page.turn_key == self.client.finish_off_turn:
                page.lock_turn()
        elif mode == "antiafk":
            self.anti_afk_page.reset_selection_to_default()
            self.anti_afk_page.set_presence_state(self.last_game_state)
            self.anti_afk_page.set_status("")
        elif mode == "antifreeze":
            self.anti_freeze_page.reset_selection_to_default(keep_exclusions=True)
            self.anti_freeze_page.set_presence_state(self.last_game_state)
            self.anti_freeze_page.set_status("")
        elif mode == "findfreeze":
            page = self.find_freeze_page
            page.reset_selection_to_default()
            if self.last_game_state.get("party_id"):
                self._show_freeze_view(*self._freeze_view)
            page.set_status("")
            if shared_party:
                page.select_party(shared_party)
            else:
                self._request_freeze_party()
        elif mode == "calc":
            self.calc_page.set_presence_state(self.last_game_state)
            self._request_calc_party(shared_party)
        elif mode == "livelog":
            self._request_live_log("")

        self._refresh_emergency_caption()
        self._switch_page(self._page_for_app_mode())
        if mode is None:
            self.mode_picker_page.focus_selected()

    def _select_calc_party(self, game_id):
        if self.app_mode == "calc":
            self._request_calc_party(game_id)

    def _request_calc_party(self, game_id, *, keep_view=False):
        self._calc_manual_id = game_id
        self._calc_generation += 1
        if not keep_view:
            self.calc_page.begin_selection(game_id)
        worker = self._owner.calc_worker
        if worker is None and self._workers_enabled:
            worker = self._owner._start_calc_worker()
        if worker is not None:
            worker.set_request(self._window_id, (self._calc_generation, game_id))

    def on_calc_state(self, generation, view):
        if (
            self.app_mode == "calc" and generation == self._calc_generation
            and not self._closing
            and (not self._calc_manual_id or self._calc_manual_id == view.game_id)
        ):
            self.calc_page.present(view)

    def _select_freeze_party(self, game_id):
        if self.app_mode == "findfreeze":
            page = self.find_freeze_page
            if game_id == self._freeze_view[0]:
                self._show_freeze_view(*self._freeze_view)
            elif game_id != page.party_id or page.timeline is None:
                page.set_timeline(None, party_id=game_id)
            self._request_freeze_party()

    def _set_freeze_follow(self, checked):
        if self.app_mode == "findfreeze":
            if checked and self.last_game_state.get("party_id"):
                self._show_freeze_view(*self._freeze_view)
            self._request_freeze_party()

    def _request_freeze_party(self):
        page = self.find_freeze_page
        self._freeze_generation += 1
        follow = page.auto_advance.isChecked()
        request = FreezeRequest(self._freeze_generation, "" if follow else page.party_id, follow)
        worker = self._owner.calc_worker
        if worker is None and self._workers_enabled:
            worker = self._owner._start_calc_worker()
        if worker is not None:
            worker.set_request(self._window_id, request)

    def _on_freeze_state(self, generation, view):
        if self.app_mode != "findfreeze" or generation != self._freeze_generation or self._closing:
            return
        page = self.find_freeze_page
        page.set_parties(view.parties, catalogue_stale=view.catalogue_stale)
        if self._freeze_view[1] and view.game_id == self.last_game_state.get("party_id") == self._freeze_view[0]:
            self._show_freeze_view(*self._freeze_view, status=view.status)
        elif page.party_id == view.game_id and page.timeline and view.timeline is None and view.stale:
            self._show_freeze_view(view.game_id, page.timeline, not page.timeline.is_over)
        elif not (page.party_id == view.game_id and page.timeline and page.timeline.is_over
                  and (view.timeline is None or not view.timeline.is_over)):
            self._show_freeze_view(view.game_id, view.timeline, view.stale, status=view.status)

    def _request_live_log(self, game_id):
        if self.app_mode != "livelog" or self._closing:
            return
        self._live_log_manual_id = game_id
        self._live_log_generation += 1
        self.live_log_page.begin_selection(game_id)
        worker = self._owner.calc_worker
        if worker is None and self._workers_enabled:
            worker = self._owner._start_calc_worker()
        if worker is not None:
            worker.set_request(self._window_id, LiveLogRequest(self._live_log_generation, game_id))

    def _retry_live_log(self):
        self._request_live_log(self._live_log_manual_id)

    def _on_live_log_state(self, generation, view):
        if self.app_mode == "livelog" and generation == self._live_log_generation and not self._closing:
            self.live_log_page.present(view)

    def _stop_process_for_mode(self, mode, status_text):
        if mode == "livelog":
            self._live_log_manual_id = ""
            self.live_log_page.reset()
            if self._owner.calc_worker is not None:
                self._owner.calc_worker.set_request(self._window_id, None)
            return

        if mode == "calc":
            self._calc_manual_id = ""
            self.calc_page.reset()
            if self._owner.calc_worker is not None:
                self._owner.calc_worker.set_request(self._window_id, None)
            return

        if mode == "prefire":
            self.session_page.targets_combo.hidePopup()
            self.session_page.finish_target_combo.hidePopup()
            if self.fast_worker is not None and self.fast_vote_active:
                self.fast_worker.stop_voting(status_text)
            if self.day_watch_worker is not None:
                self.day_watch_worker.disarm(reason=status_text)
            self._watch_modes.clear()
            self.fast_vote_active = False
            if self.finish_off_worker is not None and self._finish_off_vote is not None:
                self.finish_off_worker.stop_voting()
            self._finish_off_vote = None
            self.session_page.set_schedule(None)
            self.session_page.set_status(status_text)
            self.session_page.set_running(False)
            return

        if mode == "findfreeze":
            self.find_freeze_page.reset()
            if self._owner.calc_worker is not None:
                self._owner.calc_worker.set_request(self._window_id, None)
            return

        if mode == "antiafk":
            if self.anti_afk_worker is not None and self.anti_afk_active:
                self.anti_afk_worker.stop_sending(status_text)
            self.anti_afk_active = False
            self.anti_afk_page.set_running(False)
            return

        if mode == "antifreeze":
            self._stop_checks()
            if self.anti_freeze_worker is not None and self.anti_freeze_active:
                self.anti_freeze_worker.stop_sending(status_text)
            self.anti_freeze_active = False
            self.anti_freeze_page.set_running(False)

    def _load_auth(self):
        self.auth_page.set_saved_auth(self.auth_store.load())

    def _setup_emergency_shortcut(self):
        self.emergency_shortcut = QShortcut(QKeySequence(self.emergency_key), self)
        self.emergency_shortcut.setContext(Qt.ApplicationShortcut)
        self.emergency_shortcut.activated.connect(self.on_emergency_triggered)
        self.emergency_shortcut.setEnabled(False)
        self._refresh_emergency_caption()

    def _refresh_emergency_caption(self):
        tr = self.language.text
        key_text = QKeySequence(self.emergency_key).toString(QKeySequence.NativeText) or tr("None")
        self.session_page.set_emergency_caption(key_text)
        self.anti_afk_page.set_emergency_caption(key_text)
        self.anti_freeze_page.set_emergency_caption(key_text)
        if self.capture_emergency_key:
            self._page_for_app_mode().set_emergency_caption(tr("Press a key…"))

    def on_login_requested(self, login, password, save_auth):
        owner = self._owner
        if self._closing or owner._closing or owner._session_active or owner.auth_worker is not None:
            return

        if not login or not password:
            self.auth_page.set_status("Enter your login and password.", is_error=True)
            return

        owner.auth_payload = {"login": login, "password": password, "save_auth": save_auth}
        for window in owner._windows.values():
            window.auth_page.clear_status()
            window.auth_page.set_loading(True)

        owner.auth_worker = SigninWorker(owner.client, login, password)
        owner.auth_worker.result_ready.connect(owner._on_signin_result)
        owner.auth_worker.finished.connect(owner._on_signin_worker_finished)
        owner.auth_worker.start()

    def _on_signin_result(self, result):
        if self._closing:
            return
        if not result["ok"]:
            message = "Could not sign in. Check your login and password."
            if not result.get("session_lost") and result.get("http_status") not in (401, 403):
                message = Message("Could not sign in. {reason}", reason=request_error(result))
            for window in self._windows.values():
                window.auth_page.set_status(message, is_error=True)
            return

        payload = self.auth_payload or {}
        login = payload.get("login", "")
        password = payload.get("password", "")
        save_auth = payload.get("save_auth", False)

        try:
            if save_auth:
                self.auth_store.save(login, password)
            else:
                self.auth_store.clear()
        except OSError:
            self._show_save_error()

        for window in self._windows.values():
            window.auth_page.clear_status()
            window.session_page.reset_selection_to_default()
            window.anti_afk_page.reset_selection_to_default()
            window.anti_freeze_page.reset_selection_to_default()
            window._sync_refresh_interval_controls(self._refresh_interval_value)
            window._set_session_shell(True)
            window._switch_app_mode(None)
        if result.get("in_game"):
            self._observe_party_presence(result.get("party_id"))
        self.start_workers()

    def _on_signin_worker_finished(self):
        if self.auth_worker is not None:
            self.auth_worker.deleteLater()
        self.auth_worker = None
        self.auth_payload = None
        for window in self._windows.values():
            window.auth_page.set_loading(False)
        self._complete_close_when_idle()

    def start_workers(self):
        self.stop_workers()
        for window in self._windows.values():
            window._workers_enabled = True
        monitor = LogMonitorWorker(self.client, self._refresh_interval_value)
        monitor.vote_safety = self.vote_safety
        self._start_worker("log_worker", monitor, (
            (monitor.game_state, self._publish_game_state),
            (monitor.log_finalized, self._publish_final),
            (monitor.monitor_error, self._publish_monitor_error),
            (monitor.session_expired, self.on_session_expired),
        ))
        self._start_action_worker(self.app_mode)

    def _start_action_worker(self, mode):
        for action in _MODE_WORKERS.get(mode, ()):
            self._start_single_worker(action)

    def _start_single_worker(self, mode):
        attr = _ACTION_WORKERS[mode]
        if not self._workers_enabled or attr is None or getattr(self, attr) is not None:
            return
        if mode == "prefire":
            worker = FastVoteWorker(self.client, self.vote_safety)
            worker.update_game_state(self.last_game_state)
            if self._owner.log_worker is not None:
                self._owner.log_worker.game_state.connect(worker.update_game_state, Qt.DirectConnection)
            worker.set_interval_ms(self._refresh_interval_value)
            handlers = (
                (worker.status_changed, self._on_fast_status),
                (worker.worker_error, self.on_worker_error),
                (worker.queue_state_changed, self.on_queue_state),
                (worker.active_changed, self.on_fast_active_changed),
                (worker.vote_done, self.on_vote_done),
                (worker.queue_completed, self.on_queue_completed),
            )
        elif mode == "finishoff":
            worker = FinishOffWorker(self.client, self.vote_safety)
            worker.update_game_state(self.last_game_state)
            if self._owner.log_worker is not None:
                self._owner.log_worker.game_state.connect(worker.update_game_state, Qt.DirectConnection)
            handlers = ((worker.plan_changed, self.on_finish_off_plan_changed), (worker.vote_finished, self.on_finish_off_vote_finished))
        elif mode == "daywatch":
            worker = DayWatchWorker(self.client, self.vote_safety)
            worker.update_game_state(self.last_game_state)
            if self._owner.log_worker is not None:
                self._owner.log_worker.game_state.connect(worker.update_game_state, Qt.DirectConnection)
                worker.day_form_requested.connect(self._owner.log_worker.request_day_form, Qt.DirectConnection)
            handlers = ((worker.state_changed, self._on_day_watch_state),
                        (worker.voted, self.on_vote_done), (worker.error, self.on_worker_error))
        elif mode == "antiafk":
            worker = AntiAfkWorker(self.client)
            handlers = (
                (worker.worker_error, self.on_anti_afk_worker_error),
                (worker.active_changed, self.on_anti_afk_active_changed),
                (worker.message_sent, self.on_anti_afk_message_sent),
            )
        elif mode == "anticheck":
            worker = AntiCheckWorker(self.client)
            worker.update_game_state(self.last_game_state)
            if self._owner.log_worker is not None:
                self._owner.log_worker.game_state.connect(worker.update_game_state, Qt.DirectConnection)
            handlers = (
                (worker.active_changed, self._checks_active_changed),
                (worker.status_changed, self.anti_freeze_page.set_check_status),
            )
        else:
            worker = AntiFreezeWorker(self.client)
            worker.update_game_state(self.last_game_state)
            if self._owner.log_worker is not None:
                self._owner.log_worker.game_state.connect(worker.update_game_state, Qt.DirectConnection)
            handlers = (
                (worker.worker_error, self.on_anti_freeze_worker_error),
                (worker.active_changed, self.on_anti_freeze_active_changed),
                (worker.message_sent, self.on_anti_freeze_message_sent),
            )
        self._start_worker(attr, worker, handlers)

    def _start_calc_worker(self):
        worker = CalcWorker(self.client, self.client.calc_reader(), self._refresh_interval_value)
        worker.update_game_state(self.last_game_state, recent_own_id=self._freeze_view[0])
        if self._session_final is not None:
            worker.remember_final(*self._session_final)
        self._start_worker("calc_worker", worker, ((worker.view_changed, self._publish_calc_state),))
        return worker

    def _publish_calc_state(self, window_id, generation, view):
        window = self._windows.get(window_id)
        if window is None:
            return
        if isinstance(view, FreezePartyView):
            window._on_freeze_state(generation, view)
        elif isinstance(view, LiveLogView):
            window._on_live_log_state(generation, view)
        else:
            window.on_calc_state(generation, view)

    def _publish_game_state(self, state):
        self._observe_party_presence(state.get("presence_party_id"))
        if self.calc_worker is not None:
            self.calc_worker.update_game_state(state)
        for window in self._windows.values():
            window.on_game_state(state)

    def _observe_party_presence(self, party_id):
        if party_id is None or not self._session_active or self._closing:
            return
        if party_id and party_id not in self._seen_parties:
            self._seen_parties.add(party_id)
            if self._has_party_presence and self.bell_action.isChecked():
                self._party_start_sound.play()
        self._has_party_presence = True

    def _publish_monitor_error(self, message):
        for window in self._windows.values():
            window.on_monitor_error(message)

    def _publish_final(self, log, timeline):
        self._session_final = log, timeline
        if self.calc_worker is not None:
            self.calc_worker.remember_final(log, timeline)
        for window in self._windows.values():
            window.on_log_finalized(log, timeline)

    def _start_worker(self, attr, worker, handlers):
        setattr(self, attr, worker)
        for signal, handler in handlers:
            signal.connect(lambda *args, handler=handler: handler(*args) if getattr(self, attr) is worker else None)
        worker.finished.connect(self._owner._on_worker_finished)
        worker.start()

    def _on_worker_finished(self):
        self._release_worker(self.sender())

    def _release_worker(self, worker):
        if worker not in self._retired_workers:
            return
        self._retired_workers.remove(worker)
        client = worker.client
        worker.deleteLater()
        if client is not self.client and all(old.client is not client for old in self._retired_workers):
            self._close_client_async(client)
        self._complete_close_when_idle()

    def _close_client_async(self, client):
        worker = CloseClientWorker(client)
        self._closing_clients.add(worker)
        worker.finished.connect(self._on_client_closed)
        worker.start()

    def _on_client_closed(self):
        worker = self.sender()
        self._closing_clients.remove(worker)
        worker.deleteLater()
        self._complete_close_when_idle()

    def _complete_close_when_idle(self):
        if self._closing and self.auth_worker is None and not self._retired_workers and not self._closing_clients:
            QTimer.singleShot(0, self.close)

    def _retire_worker(self, attr):
        worker = getattr(self, attr)
        if worker is None:
            return
        owner = self._owner
        setattr(self, attr, None)
        if attr in {"fast_worker", "finish_off_worker", "day_watch_worker", "anti_check_worker", "anti_freeze_worker"} and owner.log_worker is not None:
            owner.log_worker.game_state.disconnect(worker.update_game_state)
        owner._retired_workers.add(worker)
        worker.stop_thread()
        if not worker.isRunning():
            owner._release_worker(worker)

    def _close_auxiliary_windows(self):
        for window_id, window in list(self._windows.items()):
            if window_id:
                window.close()

    def stop_workers(self):
        self._workers_enabled = False
        self._cancel_status_timers()
        self._clear_transient_error(restore_status=False)
        for attr in (*_ACTION_WORKERS.values(), "calc_worker", "log_worker"):
            self._retire_worker(attr)
        self.fast_vote_active = False
        self._finish_off_vote = None
        self._watch_modes.clear()
        self.anti_afk_active = False
        self.anti_freeze_active = False
        self.anti_check_active = False
        self.anti_freeze_page.set_check_running(False)
        self.anti_freeze_page.set_check_status("")
        self._latest_queue_state = {}
        self._last_success_text = ""
        self._reset_anti_afk_countdown_state(stop_timer=True)
        self._sync_emergency_shortcut_enabled()
        self.session_page.set_running(False)
        self.anti_afk_page.set_running(False)
        self.anti_freeze_page.set_running(False)

    def _return_to_auth(self, message="", is_error=False):
        if self._closing or not self._session_active:
            return

        # Retire the other windows' workers before the shared monitor.
        for window in reversed(self._windows.values()):
            window.stop_workers()
        self._session_final = None
        self.bell_action.setChecked(False)
        self._has_party_presence = False
        self._seen_parties.clear()
        old_client, self.client = self.client, MafiaClient()
        if all(worker.client is not old_client for worker in self._retired_workers):
            self._close_client_async(old_client)
        self.on_interval_changed(DEFAULT_REFRESH_MS)
        for window in self._windows.values():
            window.client = self.client
            window._reset_for_auth(message, is_error)

    def _reset_for_auth(self, message, is_error):
        self._dismiss_help()
        self._calc_manual_id = ""
        self._calc_generation += 1
        self.calc_page.reset()
        self._freeze_generation += 1
        self._freeze_view = "", None, False
        self.find_freeze_page.reset()
        self._live_log_generation += 1
        self._live_log_manual_id = ""
        self.live_log_page.reset()
        self.last_game_state = {
            "in_game": False,
            "in_party": False,
            "party_id": "",
            "location": "",
            "players": [],
        }
        self.app_mode = None
        self.mode_picker_page.select_mode(None)
        self.mode_picker_page.set_transferred_mode(None)
        self.capture_emergency_key = False
        self._refresh_emergency_caption()
        self.session_page.reset_selection_to_default()
        self.anti_afk_page.reset_selection_to_default()
        self.anti_freeze_page.reset_selection_to_default()
        self.session_page.set_presence_state(self.last_game_state)
        self.anti_afk_page.set_presence_state(self.last_game_state)
        self.anti_freeze_page.set_presence_state(self.last_game_state)
        self.find_freeze_page.set_presence_state(self.last_game_state)
        self.session_page.set_fast_status("")
        self.anti_afk_page.set_status("")
        self.anti_freeze_page.set_status("")
        self._switch_page(self.auth_page)
        self._set_session_shell(False)
        self._load_auth()
        self.auth_page.set_status(message, is_error=is_error)

    def on_logout(self):
        self._owner._return_to_auth()

    def _ensure_help_dialog(self):
        if self.help_dialog is None:
            self.help_dialog = HelpDialog(self, self.language)
        return self.help_dialog

    def _dismiss_help(self):
        if self.help_dialog is not None and self.help_dialog.isVisible():
            self.help_dialog.close()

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
            language=self.language,
        )
        dialog.messages_saved.connect(self._refresh_anti_afk_messages)
        dialog.exec_()
        dialog.deleteLater()

    def _refresh_anti_afk_messages(self):
        self.anti_afk_page.reload_messages_from_file()

    def on_interval_changed(self, value):
        owner = self._owner
        for window in owner._windows.values():
            window._refresh_interval_value = value
            window._sync_refresh_interval_controls(value)
            if window.fast_worker is not None:
                window.fast_worker.set_interval_ms(value)
        if owner.log_worker is not None:
            owner.log_worker.set_interval_ms(value)
        if owner.calc_worker is not None:
            owner.calc_worker.set_interval_ms(value)

    def on_start_requested(self, payload):
        if self.app_mode != "prefire" or self.fast_vote_active:
            return
        if self.fast_worker is None:
            self.session_page.set_fast_status("Prefire is unavailable.", is_error=True)
            return

        if not self.last_game_state.get("in_party", False):
            self.session_page.set_fast_status("Join a party first.", is_error=True)
            return

        mode = payload["mode"]
        targets = payload["targets"]
        if mode in ("A", "B") and len(targets) != 1:
            self.session_page.set_fast_status("Select one target.", is_error=True)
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
        self.fast_vote_active = True
        self._sync_emergency_shortcut_enabled()
        if self.fast_worker.start_voting(
            mode, targets, self.last_game_state["party_id"],
            actions=payload.get("actions", ()), seconds=payload.get("seconds", 6),
            strict_order=payload.get("strict_order", False), repeat=payload.get("repeat", False),
        ) is False:
            self.on_fast_active_changed(False)
            self.session_page.set_fast_status("Select an open day with a fresh log.", is_error=True)
            return
        self.session_page.set_sequence_running(True)
        if mode in REACTIVE:
            self.session_page.set_fast_status("Watching for new votes.")
        else:
            self._show_waiting_status(self._latest_queue_state.get("next_target", ""))

    def on_finish_off_start_requested(self, payload):
        if self.app_mode != "prefire" or self._finish_off_vote is not None:
            return
        page = self.session_page
        if self.finish_off_worker is None:
            page.set_finish_result("FinishOff is unavailable.", is_error=True)
            return
        if not page._can_finish() or payload["target"] != page.finish_target_combo.currentText():
            return
        if page.turn_key == self.client.finish_off_turn:
            page.lock_turn()
            page.set_finish_result(FinishOffWorker.ALREADY_VOTED, is_error=True)
            return
        vote = self.finish_off_worker.start_voting(page.turn_timing, **payload)
        if vote is not None:
            self._finish_off_vote = vote
            page.set_status("")
            page.set_finish_running(True)
            self._sync_emergency_shortcut_enabled()
        else:
            page.set_finish_result("FinishOff is unavailable.", is_error=True)

    def _stop_sequence(self):
        if self.fast_worker is not None and self.fast_vote_active:
            self.fast_worker.stop_voting("Sequence stopped.")

    def _stop_finish(self, reason="Scheduled finish stopped."):
        if self.finish_off_worker is not None and self._finish_off_vote is not None:
            self.finish_off_worker.stop_voting()
        self._finish_off_vote = None
        self.session_page.set_finish_running(False)
        if reason:
            self.session_page.set_finish_result(reason, is_error=reason in (
                FinishOffWorker.DAY_ENDED, FinishOffWorker.TURN_ENDED))
        else:
            self.session_page.set_schedule(None)
        self._sync_emergency_shortcut_enabled()

    def _start_day_watch(self, mode, payload):
        if self.app_mode != "prefire" or self.day_watch_worker is None:
            return
        if not self.day_watch_worker.arm(mode, payload.get("target", ""), payload.get("seconds", 6)):
            self.session_page.set_watch_state(mode, False, "Select an open day with a fresh log.")

    def _stop_day_watch(self, mode):
        if self.day_watch_worker is not None:
            self.day_watch_worker.disarm(mode)

    def _on_day_watch_state(self, mode, active, status):
        self._watch_modes.add(mode) if active else self._watch_modes.discard(mode)
        self.session_page.set_watch_state(mode, active, status)
        self._sync_emergency_shortcut_enabled()

    def on_finish_off_plan_changed(self, vote, click_at):
        if self._finish_off_vote is vote and self.session_page.turn_key == vote.turn_key:
            self.session_page.set_schedule(click_at)

    def on_finish_off_vote_finished(self, vote, message, is_error):
        if self._finish_off_vote is vote:
            self._finish_off_vote = None
            self.session_page.set_finish_running(False)
            page = self.session_page
            if page.turn_key == vote.turn_key:
                if not is_error or message == FinishOffWorker.ALREADY_VOTED or page.turn_key == self.client.finish_off_turn:
                    page.lock_turn()
                    if self.day_watch_worker and vote.is_day:
                        self.day_watch_worker.disarm(reason="A vote was sent. Day reactions stopped.")
                page.set_finish_result(message, is_error=is_error)
            self._sync_emergency_shortcut_enabled()

    def on_anti_afk_start_requested(self, payload):
        if self.app_mode != "antiafk":
            return

        if self.anti_afk_worker is None:
            self.anti_afk_page.set_status("AntiAFK is unavailable.", is_error=True)
            return

        if not self.last_game_state.get("in_game", False):
            self.anti_afk_page.set_status("Not in game", is_error=True)
            return

        messages = payload.get("messages", [])
        if not messages:
            self.anti_afk_page.set_status("Select at least one message.", is_error=True)
            return

        send_interval_seconds = payload.get("send_interval_seconds", 60)
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        self._anti_afk_send_interval_seconds = min(300, max(30, int(send_interval_seconds)))
        self._anti_afk_next_send_at = None
        self._anti_afk_countdown_timer.stop()
        self.anti_afk_worker.start_sending(messages, send_interval_seconds, self.last_game_state["party_id"])
        self.anti_afk_page.set_running(True)
        self.anti_afk_page.set_status("Sending a message…")

    def _start_checks(self, options):
        page = self.anti_freeze_page
        if self.app_mode != "antifreeze" or not self.anti_check_worker or self.anti_check_active or self.anti_freeze_active:
            return
        if not options.phrase:
            page.set_check_status("Enter a message.", True)
            return
        names = self.last_game_state.get("players", ())
        if any(len(f"to[{name}] {options.phrase}") > CHAT_LIMIT for name in names if name_key(name) not in options.excluded):
            page.set_check_status("The reply must fit with each address (255 characters).", True)
            return
        page.set_check_status("Waiting for a fresh game log.")
        if not self.anti_check_worker.arm(options):
            page.set_check_status("Join a party first.", True)

    def _checks_active_changed(self, active):
        self.anti_check_active = active
        self.anti_freeze_page.set_check_running(active)
        self._sync_emergency_shortcut_enabled()
        if not active:
            self.anti_freeze_page.set_check_status("AntiCheck stopped.")

    def _update_check_exclusions(self, names):
        if self.anti_check_worker:
            self.anti_check_worker.set_excluded(names)

    def _stop_checks(self):
        if self.anti_check_worker is not None:
            self.anti_check_worker.stop_sending()
        elif self.anti_check_active:
            self._checks_active_changed(False)

    def on_anti_freeze_start_requested(self, payload):
        if self.app_mode != "antifreeze":
            return
        if self.anti_check_active or self.anti_freeze_active:
            return

        if self.anti_freeze_worker is None:
            self.anti_freeze_page.set_status("AntiFreeze is unavailable.", is_error=True)
            return

        if not self.last_game_state.get("in_game", False):
            self.anti_freeze_page.set_status("Not in game", is_error=True)
            return

        messages = payload.get("messages", (payload.get("message", ""),))
        messages = tuple(str(message).strip() for message in messages if str(message).strip())
        own_role = canonical_role(self.last_game_state.get("role"))
        police = own_role in POLICE
        send_check = bool(payload.get("send_check", False))
        if not messages and not (send_check and (police or not own_role)):
            self.anti_freeze_page.set_status("Enter a message.", is_error=True)
            return
        if any(len(message) > 255 for message in messages):
            self.anti_freeze_page.set_status(
                "Use at most 255 characters per message.",
                is_error=True,
            )
            return

        options = BossChatOptions(messages, send_check, bool(payload.get("whisper_partner", True)))
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        self.anti_freeze_worker.start_sending(options, None, self.last_game_state.get("party_id") or "")
        self.anti_freeze_page.set_running(True)
        self._show_anti_freeze_runtime_status()

    def on_reset_requested(self):
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        if self._finish_off_vote is not None:
            self._stop_process_for_mode("prefire", "Reset applied.")
        if self.fast_worker is not None and self.fast_vote_active:
            self.fast_worker.stop_voting("Reset applied.")
        self.session_page.clear_targets(reset_mode=False, clear_status=False)
        self.session_page.set_running(False)
        self.fast_vote_active = False
        self._sync_emergency_shortcut_enabled()
        self._latest_queue_state = {}
        self.session_page.set_fast_status("Targets reset.")

    def on_stop_requested(self):
        if self.app_mode == "antiafk":
            self._stop_active_process(
                "Messages stopped.",
                preserve_targets=True,
                anti_afk_transient_stop=True,
            )
        elif self.app_mode == "antifreeze":
            self._stop_active_process("Messages stopped.", preserve_targets=True)
        else:
            self._stop_active_process("Stopped.", preserve_targets=True)

    def on_setup_emergency_key(self):
        for window in self._owner._windows.values():
            if window.capture_emergency_key:
                window.capture_emergency_key = False
                window._refresh_emergency_caption()
        self.capture_emergency_key = True
        self._refresh_emergency_caption()

    def on_emergency_triggered(self):
        for window in self._owner._windows.values():
            if window._has_active_process():
                window._emergency_stop()

    def _emergency_stop(self):
        if self.app_mode == "antiafk":
            self._stop_active_process(
                "Messages stopped.",
                preserve_targets=True,
                anti_afk_transient_stop=True,
            )
            return
        if self.app_mode == "antifreeze":
            self._stop_checks()
            self._stop_active_process("Messages stopped.", preserve_targets=True)
            return
        self._stop_active_process("Emergency stop.", preserve_targets=True)

    def on_fast_active_changed(self, active):
        self.fast_vote_active = active
        self._sync_emergency_shortcut_enabled()
        self.session_page.set_sequence_running(active)

    def _on_fast_status(self, text):
        if text and text != "Prefire started." and not self._success_status_timer.isActive():
            self.session_page.set_fast_status(text)

    def _refresh_protection_views(self):
        for window in self._owner._windows.values():
            window.session_page._protection_changed()
            if window.day_watch_worker:
                window.day_watch_worker.refresh_protection()
            if window.finish_off_worker:
                window.finish_off_worker.refresh_protection()

    def _sync_vote_marks(self, party_id):
        if self.app_mode == "prefire" and party_id and party_id == self.vote_safety.party:
            self.vote_safety.set_marks(party_id, self.player_marks.for_party(party_id))
            self._refresh_protection_views()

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
        self._last_success_text = Message("Sent: {message}", message=message)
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
        self._last_success_text = Message("Sent: {message}", message=message)
        self.anti_freeze_page.set_status(self._last_success_text)

    def on_vote_done(self, payload):
        target = payload.get("target", "")
        if not target:
            return
        if self.client.finish_off_turn == self.session_page.turn_key:
            self.session_page.lock_turn()
            if self.day_watch_worker and self.session_page.turn_key and self.session_page.turn_key[2] == "day":
                self.day_watch_worker.disarm(reason="A vote was sent. Day reactions stopped.")
        if self._finish_off_vote is not None and self.client.finish_off_turn == self._finish_off_vote.turn_key:
            self._stop_finish("A vote was sent. Scheduled finish cancelled.")
        mode = payload.get("mode", "")
        has_more = payload.get("has_more", True)
        is_final_success = not has_more

        self._clear_transient_error(restore_status=False)
        status = "Voted for {target}. Voting complete." if is_final_success else "Voted for {target}."
        self._last_success_text = Message(status, target=target)
        self.session_page.set_fast_status(self._last_success_text)
        self._success_status_timer.stop()
        self._success_status_timer.start(2000)

    def on_queue_state(self, queue_state):
        if not queue_state.get("vote_active", False):
            return
        self._latest_queue_state = dict(queue_state)
        self.session_page.set_queue_state(queue_state)
        if self._transient_error_active or self._transient_error_timer.isActive():
            return
        if self._success_status_timer.isActive():
            return
        if queue_state.get("mode") not in REACTIVE:
            self._show_waiting_status(queue_state.get("next_target", ""))

    def on_queue_completed(self, payload):
        mode = payload.get("mode", "")
        preserve_targets = mode in ("A", "C") or mode in REACTIVE
        self._apply_stopped_ui("", preserve_targets=preserve_targets, show_status=False)
        if not self._success_status_timer.isActive():
            target = payload.get("target", "")
            if target:
                self._last_success_text = Message("Voted for {target}. Voting complete.", target=target)
                self.session_page.set_fast_status(self._last_success_text)
                self._success_status_timer.start(2000)
            else:
                self.session_page.set_fast_status("")

    def on_game_state(self, state):
        previous = self.last_game_state
        was_in_party = previous.get("in_party", False)
        was_in_game = previous.get("in_game", False)
        changed_party = previous.get("party_id") != state.get("party_id")
        players = state.get("players", [])
        if changed_party:
            if was_in_party and (self.fast_vote_active or self._finish_off_vote or self._watch_modes):
                self._stop_active_process("Party changed. Voting stopped.", preserve_targets=False)
            self._clear_transient_error(restore_status=False)
            self._cancel_status_timers()
            self._last_success_text = ""
            self.session_page.set_fast_status("")
            self.anti_afk_page.set_status("")
            self.anti_freeze_page.set_status("")
            self.find_freeze_page.set_status("")
            self.session_page.targets_combo.hidePopup()
            self.session_page.clear_targets()
            if self.app_mode == "calc" and not self._calc_manual_id:
                self._request_calc_party("", keep_view=True)
        elif self._transient_from_monitor and not state.get("stale"):
            self._clear_transient_error()
        self.last_game_state = state
        if self._owner.log_worker is None and self.anti_freeze_worker is not None:
            self.anti_freeze_worker.update_game_state(state)
        if self._owner.log_worker is None:
            self.vote_safety.observe(state)
        if self.app_mode == "prefire":
            if self._owner.log_worker is None:
                if self.fast_worker:
                    self.fast_worker.update_game_state(state)
                if self.finish_off_worker:
                    self.finish_off_worker.update_game_state(state)
                if self.day_watch_worker:
                    self.day_watch_worker.update_game_state(state)
            if changed_party:
                self._sync_vote_marks(state.get("party_id"))
            self.session_page.refresh_stop_list()
        if changed_party and self.app_mode == "antifreeze":
            self._show_anti_freeze_runtime_status()
        presence_changed = any(state.get(key) != previous.get(key) for key in ("in_game", "in_party", "party_id", "role", "location"))
        current_ping, latest_ping = previous.get("ping_ms"), state.get("ping_ms")
        ping_changed = (round(current_ping) if current_ping is not None else None) != (
            round(latest_ping) if latest_ping is not None else None
        )
        if players != previous.get("players", []) and not presence_changed:
            self.anti_freeze_page.set_presence_state(state)
        if presence_changed or ping_changed:
            for page in (self.anti_afk_page, self.anti_freeze_page):
                if presence_changed:
                    page.set_presence_state(state)
                else:
                    set_game_status(page.in_game_label, state.get("in_game", False), latest_ping)
            self.find_freeze_page.set_presence_state(state)
            if self.app_mode == "calc":
                self.calc_page.set_presence_state(state)
        if presence_changed or players != previous.get("players", []) or any(
            state.get(key) != previous.get(key) for key in (
                "turn_timing", "stale", "finish_off_acted", "finish_off_targets", "nickname", "own_status",
                "statuses", "zero_hp", "visible_roles", "team_envelopes",
            )
        ) or state.get("log") is not previous.get("log"):
            self.session_page.set_presence_state(state)
        elif ping_changed:
            set_game_status(self.session_page.in_game_label, state.get("in_game", False), latest_ping)
        vote = self._finish_off_vote
        if vote is not None and self.session_page.turn_key != vote.turn_key:
            message = ""
            timing = self.session_page.turn_timing
            if timing and timing.key[:2] == vote.turn_key[:2] and not state.get("finish_off_targets"):
                message = FinishOffWorker.DAY_ENDED if vote.is_day else FinishOffWorker.TURN_ENDED
            self._stop_finish(message)
            self._sync_emergency_shortcut_enabled()
        self._sync_freeze_timeline(state, changed_party=changed_party)

        log = state.get("log")
        if changed_party and was_in_party and not state.get("in_party") and log and log.is_over and log.game_id == previous.get("party_id"):
            self.on_game_over()
        elif self.fast_vote_active and was_in_party and changed_party:
            self._stop_active_process("Party changed. Prefire stopped.", preserve_targets=False)
        elif self.anti_afk_active and was_in_game and (changed_party or not state.get("in_game", False)):
            self._stop_active_process("The game location changed. Messages stopped.", preserve_targets=True)

    def _sync_freeze_timeline(self, state, *, changed_party):
        timeline = state.get("freeze_timeline")
        active_id = state.get("party_id") or ""
        known_party, previous, _ = self._freeze_view
        party_id = active_id or (timeline.game_id if timeline and timeline.is_over else known_party)
        if timeline and timeline.game_id != party_id:
            timeline = None
        if known_party == party_id and previous and (timeline is None or previous.is_over and not timeline.is_over):
            timeline = previous
        stale = bool(timeline and not timeline.is_over and (state.get("stale") or not active_id))
        self._freeze_view = party_id, timeline, stale
        if self.app_mode != "findfreeze":
            return
        page = self.find_freeze_page
        follow = page.auto_advance.isChecked()
        watching_live_party = bool(active_id and (follow or page.party_id == active_id))
        left_watched_party = changed_party and not active_id and page.party_id == party_id
        if watching_live_party or left_watched_party:
            self._show_freeze_view(*self._freeze_view)
        elif changed_party and page.timeline:
            page.clear_own_status()
        if changed_party and follow:
            self._request_freeze_party()

    def _show_freeze_view(self, party_id, timeline, stale, *, status=""):
        state = self.last_game_state
        belongs = bool(party_id and state.get("party_id") == party_id and not state.get("stale"))
        self.find_freeze_page.set_timeline(
            timeline, party_id=party_id, stale=stale, status=status,
            own_name=state.get("nickname", "") if belongs else "", own_status=state.get("own_status") if belongs else None,
        )

    def on_log_finalized(self, log, timeline):
        if timeline is None or log.game_id != timeline.game_id:
            return
        if log.game_id == self._freeze_view[0]:
            self._freeze_view = log.game_id, timeline, False
        if self.app_mode == "findfreeze" and self.find_freeze_page.party_id == log.game_id:
            self._show_freeze_view(log.game_id, timeline, False)

    def on_game_over(self):
        if self.anti_check_active:
            self._stop_checks()
        if self.app_mode not in _MODE_WORKERS or self.app_mode == "antifreeze" and self.anti_freeze_active:
            return
        self._clear_transient_error(restore_status=False)
        if self.app_mode == "prefire":
            self.session_page.phase_label.set_message("Game is over.")
            if self._finish_off_vote is not None or self._watch_modes:
                self._stop_active_process("Stopped.", preserve_targets=True)
                return
        if self.fast_worker is not None and self.fast_vote_active:
            self._stop_active_process("Game is over. Prefire stopped.", preserve_targets=False)
            return
        if self.anti_afk_worker is not None and self.anti_afk_active:
            self._stop_active_process("Game is over. Messages stopped.", preserve_targets=True)
            return
        self._set_status("Game is over.")

    def on_worker_error(self, text):
        self._show_transient_error(text)

    def on_anti_afk_worker_error(self, text):
        self._show_transient_error(text)

    def on_anti_freeze_worker_error(self, text):
        self._show_transient_error(text)

    def on_monitor_error(self, text):
        if self.app_mode == "prefire" and self.last_game_state.get("party_id"):
            self.session_page.phase_label.set_message("Waiting for a fresh game log.")
        elif self.app_mode not in (None, "calc", "prefire", "livelog") and not (self.app_mode == "findfreeze" and self.find_freeze_page.timeline):
            self._show_transient_error(text, from_monitor=True)

    def on_mode_switched(self, mode):
        _ = mode
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        self._latest_queue_state = {}

    def on_session_expired(self, text):
        self._owner._return_to_auth(text, is_error=True)

    def _apply_captured_key(self, key):
        if key == Qt.Key_Escape:
            self.capture_emergency_key = False
            self._refresh_emergency_caption()
            return True

        if key in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta):
            return True

        self.capture_emergency_key = False
        owner = self._owner
        owner.emergency_shortcut.setKey(QKeySequence(key))
        try:
            owner.settings_store.save_emergency_key(key)
        except OSError:
            self._show_save_error()
        for window in owner._windows.values():
            window.emergency_key = key
            window._refresh_emergency_caption()
        return True

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel and isinstance(obj, QWidget) and obj.window() is self:
            control = obj
            while control and not isinstance(control, (QComboBox, QAbstractSpinBox, QScrollArea)):
                control = control.parentWidget()
            if isinstance(control, (QComboBox, QAbstractSpinBox)):
                area = control.parentWidget()
                while area and not isinstance(area, QScrollArea):
                    area = area.parentWidget()
                if area:
                    bar = area.verticalScrollBar()
                    delta = event.pixelDelta().y()
                    if not delta:
                        delta = round(event.angleDelta().y() / 120 * bar.singleStep() * 3)
                    bar.setValue(bar.value() - delta)
                event.accept()
                return True
        # Qt can still deliver application events while a window is being destroyed.
        if event.type() == QEvent.KeyPress and getattr(self, "capture_emergency_key", False) and self.isActiveWindow():
            return self._apply_captured_key(event.key())
        return super().eventFilter(obj, event)

    def closeEvent(self, event):
        if not self._closing:
            self._closing = True
            self._dismiss_help()
            QApplication.instance().removeEventFilter(self)
            self.setEnabled(False)
            self.capture_emergency_key = False
            if self._owner is self:
                self._party_start_sound.stop()
                self._close_auxiliary_windows()
            else:
                self._stop_process_for_mode(self.app_mode, "")
            self.stop_workers()
        if self._owner is not self:
            self._owner._windows.pop(self._window_id, None)
            event.accept()
            return
        if self.auth_worker is not None or self._retired_workers or self._closing_clients:
            event.ignore()
        elif not self._final_client_close_started:
            self._final_client_close_started = True
            self._close_client_async(self.client)
            event.ignore()
        else:
            event.accept()

    def _show_waiting_status(self, target):
        if self._transient_error_active or self._transient_error_timer.isActive():
            return
        if target:
            self.session_page.set_fast_status(Message("Waiting to vote for {target}.", target=target))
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
        self._transient_from_monitor = False
        self._restore_runtime_status()

    def _cancel_status_timers(self):
        self._success_status_timer.stop()
        self._reset_anti_afk_countdown_state(stop_timer=True)

    def _show_transient_error(self, text, *, from_monitor=False):
        if from_monitor and self._transient_error_active and not self._transient_from_monitor:
            return
        self._transient_error_active = True
        self._transient_from_monitor = from_monitor
        self._set_status(text, is_error=True)
        self._transient_error_timer.start(2000)

    def _clear_transient_error(self, restore_status=True):
        if not self._transient_error_active:
            return
        self._transient_error_timer.stop()
        self._transient_error_active = False
        self._transient_from_monitor = False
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
    ):
        self._clear_transient_error(restore_status=False)
        self._cancel_status_timers()
        self._last_success_text = ""
        if self.app_mode == "prefire":
            self._stop_process_for_mode("prefire", status_text)
            self._apply_stopped_ui(status_text, preserve_targets=preserve_targets)
            return
        if self._finish_off_vote is not None:
            self._stop_process_for_mode("prefire", status_text)
            self._sync_emergency_shortcut_enabled()
            return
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
            self._apply_anti_freeze_stopped_ui(status_text)
            return

        if self.fast_worker is not None:
            self.fast_worker.stop_voting(status_text)
        self._apply_stopped_ui(status_text, preserve_targets=preserve_targets, show_status=True)

    def _apply_stopped_ui(self, status_text, preserve_targets, show_status=True):
        if preserve_targets:
            self.session_page.refresh_targets_view()
        else:
            self.session_page.clear_targets(reset_mode=False, clear_status=False)
        self.session_page.set_sequence_running(False)
        self.fast_vote_active = False
        self._sync_emergency_shortcut_enabled()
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

    def _apply_anti_freeze_stopped_ui(self, status_text):
        self.anti_freeze_active = False
        self._sync_emergency_shortcut_enabled()
        self.anti_freeze_page.set_running(False)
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
            self.anti_afk_page.set_status("Sending a message…")
            return
        seconds_left = math.ceil(max(0, self._anti_afk_next_send_at - time.monotonic()))
        self.anti_afk_page.set_status(Message("Next message in {seconds} sec", seconds=seconds_left))

    def _show_anti_freeze_runtime_status(self):
        if not self.anti_freeze_active:
            return
        if self._last_success_text:
            self.anti_freeze_page.set_status(self._last_success_text)
            return
        self.anti_freeze_page.set_status(
            "Waiting for the boss turn." if self.last_game_state.get("party_id") else "Waiting for the next party."
        )

    def _switch_page(self, page):
        if self.stack.currentWidget() is page:
            return
        self.stack.setCurrentWidget(page)
        self.stack.fade_in()
