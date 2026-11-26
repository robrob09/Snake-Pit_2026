import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QPushButton, QScrollArea

from test_calc import catalogue, game, listed
from core.calc import CalcView, calculate_day_lives
from core.finish_off import DayTracker, LogReceipt
from core.freeze import build_freeze_timeline
from ui.anti_afk_messages_editor import AntiAfkMessagesEditorDialog
from ui.help_dialog import HelpDialog
from ui.main_window import MainWindow


class WindowLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
            QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.previous_font = self.app.font()
        font = self.app.font()
        font.setPointSizeF(round((font.pointSizeF() or 10) * 1.21, 1))
        self.app.setFont(font)
        self.addCleanup(self.app.setFont, self.previous_font)
        with patch.object(MainWindow, "_ensure_user_json_defaults"), patch.object(MainWindow, "_load_auth"):
            self.window = MainWindow()
        self.addCleanup(self.window.client.close)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window._animate_page = lambda page: None
        self.window._set_session_shell(True)
        self.window.show()
        self.app.processEvents()

    def verify_bounds(self, window, width, height):
        self.app.processEvents()
        self.assertEqual((window.width(), window.height()), (width, height))
        for scroll in window.findChildren(QScrollArea):
            if scroll.isVisibleTo(window) and scroll.widget() is not None:
                self.assertLessEqual(scroll.widget().width(), scroll.viewport().width() + 1, type(scroll.parentWidget()).__name__)
        for button in window.findChildren(QPushButton):
            if button.isVisibleTo(window):
                rect = button.geometry()
                self.assertGreater(rect.width(), 0, button.text())
                self.assertGreater(rect.height(), 0, button.text())
                self.assertLessEqual(rect.right(), button.parentWidget().rect().right(), button.text())

    def test_all_modes_fit_standard_compact_and_ultrawide_windows(self):
        long_name = "Очень длинный игровой ник " * 6 + "Паспорт"
        names = (long_name, *(f"Игрок {i}" for i in range(21)))
        log = game(players=names)
        receipt = LogReceipt(1020, log.started_at.timestamp() + 20, 38)
        state = {
            "in_game": True, "in_party": True, "party_id": log.game_id, "role": "Внебрачное дитя босса",
            "ping_ms": 245.6, "location": "Игровая площадь (Сумеречный переулок)", "players": list(names),
            "day_timing": DayTracker().observe(log, receipt, 200), "log_ping_ms": 38,
            "log": log, "freeze_timeline": build_freeze_timeline(log),
        }
        self.window.on_game_state(state)
        self.window.anti_afk_page.message_table.set_messages(["Длинное сообщение " * 12 for _ in range(15)])
        for width, height in ((640, 360), (683, 512), (1092, 614), (1280, 720), (1920, 1080), (2752, 1152)):
            for mode in ("auth", "prefire", "finishoff", "antiafk", "antifreeze", "findfreeze", "calc"):
                with self.subTest(mode=mode, width=width, height=height):
                    self.window.resize(width, height)
                    if mode == "auth":
                        self.window._switch_page(self.window.auth_page)
                        self.window._set_session_shell(False)
                    else:
                        self.window._set_session_shell(True)
                        self.window._switch_app_mode(mode)
                    if mode == "prefire":
                        self.window.session_page.target_mode_combo.setCurrentIndex(2)
                        self.window.session_page.set_available_players(list(names))
                        self.window.session_page.queue_table.set_queue_config(names)
                    if mode == "calc":
                        view = CalcView(catalogue(listed(101, long_name)), log.game_id, calculate_day_lives(log), "ready")
                        self.window.calc_page.present(view, "")
                    self.verify_bounds(self.window, width, height)

    def test_small_message_editor_and_guide_keep_controls_and_content_visible(self):
        guide = HelpDialog(self.window)
        guide.set_selected_mode("calc")
        editor = AntiAfkMessagesEditorDialog("", ["Привет"], self.window)
        editor.error_label.setText("Не удалось сохранить сообщение. " * 7)
        editor.error_label.show()
        for dialog in (guide, editor):
            with self.subTest(dialog=type(dialog).__name__):
                dialog.setAttribute(Qt.WA_DontShowOnScreen)
                dialog.show()
                dialog.resize(640, 360)
                self.verify_bounds(dialog, 640, 360)
                dialog.hide()
                dialog.deleteLater()
