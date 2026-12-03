from itertools import product
from pathlib import Path
import os
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from test_calc import catalogue, game, hit, listed
from test_log_integration import game_state
from test_log_parser import page, system

from core.freeze import build_freeze_timeline
from core.log_parser import LogPageParser
from core.workers import CalcWorker
from ui.main_window import MainWindow


MODES = ("prefire", "finishoff", "antiafk", "antifreeze", "findfreeze", "calc")
READ_ONLY = {"findfreeze", "calc"}


class ModeWindowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        paths = patch("ui.main_window.get_user_data_path", side_effect=lambda name: Path(folder.name) / name)
        paths.start()
        self.addCleanup(paths.stop)
        with patch.object(MainWindow, "_ensure_user_json_defaults"):
            self.window = MainWindow()
        self.initial_client = self.window.client
        self.addCleanup(self.close_window)
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window._set_session_shell(True)
        self.window._switch_app_mode("prefire")
        self.window.show()
        self.app.processEvents()

    def close_window(self):
        self.window.close()
        deadline = time.monotonic() + 2
        while self.window.isVisible() and time.monotonic() < deadline:
            QTest.qWait(5)
        self.assertFalse(self.window.isVisible())
        self.window.deleteLater()

    def test_mode_menu_pairs_in_both_languages_and_three_window_sizes(self):
        root = self.window
        sizes = ((640, 360), (980, 720), (1280, 800))
        for language, size, first, second in product(("en", "ru"), sizes, MODES, MODES):
            with self.subTest(language=language, size=size, current=first, requested=second):
                root.language.select(language)
                root.resize(*size)
                root._switch_app_mode(first)
                action = root.new_window_actions[second]
                blocked = first == second and first not in READ_ONLY
                self.assertEqual(action.isEnabled(), not blocked)
                if blocked:
                    with patch("ui.main_window.QToolTip.showText") as tip:
                        self.assertIsNone(root._open_mode_window(second))
                    self.assertIn(action.text(), tip.call_args.args[1])
                    action.trigger()
                    self.assertEqual(len(root._windows), 1)
                    continue

                action.trigger()
                child = next(iter(window for serial, window in root._windows.items() if serial != 0))
                self.assertEqual((root.app_mode, child.app_mode), (first, second))
                self.assertIs(child.client, self.initial_client)
                self.assertIs(child.language, root.language)
                self.assertIsNone(child.log_worker)
                self.assertIn(action.text(), child.windowTitle())
                self.assertEqual(root.mode_actions[second].isEnabled(), second in READ_ONLY)
                if second not in READ_ONLY:
                    with patch("ui.main_window.QToolTip.showText") as tip:
                        root._switch_app_mode(second)
                    self.assertTrue(tip.called)
                    self.assertEqual(root.app_mode, first)
                child.close()
                self.assertTrue(root.new_window_actions[second].isEnabled())
                self.assertEqual(len(root._windows), 1)
                self.app.processEvents()

    def test_clicking_a_disabled_menu_row_shows_a_translated_notification(self):
        visible_menu = self.window.new_window_menu
        action = self.window.new_window_actions["prefire"]
        for lang in ("en", "ru"):
            self.window.language.select(lang)
            visible_menu.popup(self.window.mapToGlobal(QPoint(10, 30)))
            self.app.processEvents()
            with patch("ui.main_window.QToolTip.showText") as tip:
                QTest.mouseClick(visible_menu, Qt.LeftButton, pos=visible_menu.actionGeometry(action).center())
            self.assertFalse(action.isEnabled())
            tip.assert_called_once()
            self.assertEqual(tip.call_args.args[1], self.window._mode_open_message("prefire"))
            self.assertEqual(len(self.window._windows), 1)
            visible_menu.hide()

    def test_occupied_action_modes_are_blocked_in_200_distinct_window_contexts(self):
        root = self.window
        root._switch_app_mode("calc")
        observer = root._open_mode_window("findfreeze")
        positions = ((16, 16), (32, 24), (61, 40), (105, 68), (128, 88))
        sizes = ((640, 360), (683, 512), (980, 720), (1280, 800), (1440, 900))
        for mode in MODES[:4]:
            opened = root._open_mode_window(mode)
            for locale, position, size in product(("en", "ru"), positions, sizes):
                with self.subTest(mode=mode, locale=locale, position=position, size=size):
                    root.language.select(locale)
                    observer.move(*position)
                    observer.resize(*size)
                    self.assertFalse(observer.mode_actions[mode].isEnabled())
                    self.assertFalse(observer.new_window_actions[mode].isEnabled())
                    self.assertIn(observer.new_window_actions[mode].text(), observer.new_window_actions[mode].toolTip())
                    observer.new_window_actions[mode].trigger()
                    self.assertIs(root._mode_window(mode), opened)
                    self.assertEqual(len(root._windows), 3)
            opened.close()
            self.assertTrue(observer.new_window_actions[mode].isEnabled())

    def test_two_freeze_views_keep_independent_turn_selection(self):
        rows = ["Ход 1", system("58:15", "День начался."), system("58:31", "Договориться не смогли."),
                "Ход 2", system("58:40", "День начался.")]
        timeline = build_freeze_timeline(LogPageParser.parse(page(rows)))
        self.window._publish_game_state(dict(game_state(), freeze_timeline=timeline))
        first = self.window._open_mode_window("findfreeze")
        second = first._open_mode_window("findfreeze")
        self.assertIsNot(first.find_freeze_page, second.find_freeze_page)
        first.find_freeze_page.turn_picker.setCurrentIndex(0)
        self.assertEqual(second.find_freeze_page.turn_picker.currentData(), ("day", 2))
        rows.extend([system("59:01", "Договориться не смогли."), "Ход 3", system("59:07", "День начался.")])
        fresh = build_freeze_timeline(LogPageParser.parse(page(rows)))
        self.window._publish_game_state(dict(game_state(), freeze_timeline=fresh))
        self.assertEqual(first.find_freeze_page.turn_picker.currentData(), ("day", 1))
        self.assertEqual(second.find_freeze_page.turn_picker.currentData(), ("day", 3))
        first.close()
        self.assertTrue(second.isVisible())
        self.assertTrue(self.window.isVisible())

    def test_two_calculators_keep_requests_and_game_log_caches_separate_for_200_updates(self):
        client = Mock()
        client.fetch_current_parties.return_value = {"ok": True, "parties": catalogue(listed(101), listed(202))}
        client.fetch_display_name.return_value = {"ok": True, "nickname": "Оля"}
        worker = self.window.calc_worker = CalcWorker(client, client)
        worker.view_changed.connect(self.window._publish_calc_state)
        left = self.window._open_mode_window("calc")
        right = self.window._open_mode_window("calc")
        left.calc_page.party_selected.emit("101")
        right.calc_page.party_selected.emit("202")
        logs = {}
        client.fetch_log_state.side_effect = lambda party: {"ok": True, "log": logs[party]}
        for serial, (damage_left, damage_right) in enumerate(product(range(1, 21), range(1, 11))):
            with self.subTest(update=serial):
                logs["101"] = game(hit("Лера", damage_left), game_id="101")
                logs["202"] = game(hit("Лера", damage_right), game_id="202")
                worker._poll(serial)
                self.assertEqual((left.calc_page._view.game_id, right.calc_page._view.game_id), ("101", "202"))
                self.assertEqual(left.calc_page.model.players[0].hp, 20 - damage_left)
                self.assertEqual(right.calc_page.model.players[0].hp, 20 - damage_right)
        client.fetch_log_state.reset_mock()
        right.calc_page.party_selected.emit("101")
        worker._poll(201)
        client.fetch_log_state.assert_called_once_with("101")
        self.assertEqual(left.calc_page.model.players, right.calc_page.model.players)
        left.close()
        worker._poll(202)
        self.assertEqual(set(worker._requests), {right._window_id})
        self.assertEqual(right.calc_page._view.game_id, "101")

    def test_shared_hotkey_stops_all_workers_and_expired_session_closes_secondary_windows(self):
        root = self.window
        child = root._open_mode_window("antiafk")
        root.fast_worker, child.anti_afk_worker = Mock(), Mock()
        root.fast_worker.isRunning.return_value = False
        child.anti_afk_worker.isRunning.return_value = False
        root.on_fast_active_changed(True)
        child.on_anti_afk_active_changed(True)
        child.on_setup_emergency_key()
        child._apply_captured_key(Qt.Key_F9)
        self.assertEqual((root.emergency_key, child.emergency_key), (Qt.Key_F9, Qt.Key_F9))
        self.assertTrue(root.emergency_shortcut.isEnabled())
        child.on_interval_changed(160)
        self.assertEqual(root.session_page.interval_spin.value(), 160)
        self.assertEqual(child.anti_afk_page.interval_spin.value(), 160)
        root.on_emergency_triggered()
        root.fast_worker.stop_voting.assert_called_once_with("Emergency stop.")
        child.anti_afk_worker.stop_sending.assert_called_once_with("Messages stopped.")
        root.fast_worker = child.anti_afk_worker = None
        root.on_session_expired("Connection lost. Please sign in again.")
        self.assertEqual(list(root._windows), [0])
        self.assertIs(root.stack.currentWidget(), root.auth_page)
        self.assertEqual(root.auth_page.status_label.text(), "Connection lost. Please sign in again.")
