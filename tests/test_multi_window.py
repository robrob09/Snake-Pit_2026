from itertools import product
from pathlib import Path
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QPoint, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QScrollArea

from test_calc import catalogue, game, hit, listed
from test_log_integration import game_state
from test_log_parser import page, system

from core.freeze import build_freeze_timeline
from core.log_parser import LogPageParser
from core.workers import CalcWorker, AntiCheckWorker
from ui.main_window import MainWindow


MODES = ("prefire", "antifreeze", "antiafk", "findfreeze", "calc", "livelog")
READ_ONLY = {"findfreeze", "calc", "livelog"}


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
        deadline = time.monotonic() + 5
        while self.window.isVisible() and time.monotonic() < deadline:
            QTest.qWait(5)
        self.assertFalse(self.window.isVisible(), (self.window._retired_workers, self.window._closing_clients))
        self.window.deleteLater()

    def open_picker(self, parent=None):
        parent = self.window if parent is None else parent
        owner = self.window
        before = set(owner._windows)
        parent.new_window_action.trigger()
        serial, = owner._windows.keys() - before
        child = owner._windows[serial]
        self.assertIs(child.stack.currentWidget(), child.mode_picker_page)
        self.assertIsNone(child.app_mode)
        return child

    def wait_for(self, condition):
        deadline = time.monotonic() + 2
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(5)
        self.assertTrue(condition())

    def test_application_event_filter_tolerates_window_teardown(self):
        del self.window.capture_emergency_key
        try:
            self.assertFalse(self.window.eventFilter(self.window, QEvent(QEvent.User)))
            self.assertFalse(self.window.eventFilter(self.window, QEvent(QEvent.KeyPress)))
        finally:
            self.window.capture_emergency_key = False

    def test_new_window_mode_pairs_in_both_languages_and_three_window_sizes(self):
        root = self.window
        sizes = ((640, 360), (980, 720), (1280, 800))
        for language, size, first, second in product(("en", "ru"), sizes, MODES, MODES):
            with self.subTest(language=language, size=size, current=first, requested=second):
                root.language.select(language)
                root.resize(*size)
                root._switch_app_mode(first)
                child = self.open_picker()
                self.assertEqual(root.app_mode, first)
                self.assertIs(child.client, self.initial_client)
                self.assertIs(child.language, root.language)
                self.assertIsNone(child.log_worker)
                button = child.mode_picker_page.buttons[second]
                button.click()
                self.assertEqual(child.app_mode, second)
                self.assertTrue(child.mode_actions[second].isChecked())
                self.assertIn(button.accessibleName(), child.windowTitle())
                if (first == second == "prefire") or {first, second} <= {"antiafk", "antifreeze"}:
                    self.assertIsNone(root.app_mode)
                    self.assertIs(root.stack.currentWidget(), root.mode_picker_page)
                    self.assertIn(root.mode_actions[first].text(), root.mode_picker_page.notice.text())
                    self.assertFalse(any(action.isChecked() for action in root.mode_actions.values()))
                else:
                    self.assertEqual(root.app_mode, first)
                child.close()
                self.assertEqual(len(root._windows), 1)
                self.app.processEvents()
                self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_clicking_new_window_in_menu_opens_the_picker_directly(self):
        visible_menu = self.window.window_menu
        action = self.window.new_window_action
        for lang in ("en", "ru"):
            self.window.language.select(lang)
            visible_menu.popup(self.window.mapToGlobal(QPoint(10, 30)))
            self.app.processEvents()
            self.assertIsNone(action.menu())
            QTest.mouseClick(visible_menu, Qt.LeftButton, pos=visible_menu.actionGeometry(action).center())
            child, = [window for key, window in self.window._windows.items() if key != 0]
            self.assertIs(child.stack.currentWidget(), child.mode_picker_page)
            self.assertEqual(list(child.mode_picker_page.buttons), list(MODES))
            self.assertEqual(self.window.app_mode, "prefire")
            child.close()

    def test_window_menu_and_modes_button_return_to_picker_in_both_languages(self):
        root = self.window
        bar = root.menuBar()
        self.assertEqual(bar.actions(), [root.window_menu.menuAction(), root.modes_menu.menuAction(), root.help_menu.menuAction()])
        self.assertEqual(root.window_menu.actions(), [root.new_window_action, root.choose_mode_action])
        self.assertEqual(root.modes_menu.actions(), list(root.mode_actions.values()))
        for language, size, mode in product(("en", "ru"), ((420, 300), (620, 720), (980, 600), (1280, 900)), MODES):
            with self.subTest(language=language, size=size, mode=mode):
                root.language.select(language)
                root.resize(*size)
                root.mode_actions[mode].trigger()
                root.window_menu.popup(root.mapToGlobal(QPoint(10, 30)))
                self.app.processEvents()
                item = root.window_menu.actionGeometry(root.choose_mode_action)
                QTest.mouseClick(root.window_menu, Qt.LeftButton, pos=item.center())
                self.assertIs(root.stack.currentWidget(), root.mode_picker_page)
                self.assertFalse(root.choose_mode_action.isEnabled())
                button = root.mode_picker_page.buttons[mode]
                self.assertEqual(root.mode_picker_page.focusWidget(), button)
                self.assertEqual([key for key, card in root.mode_picker_page.buttons.items() if card.isChecked()], [mode])
                root.mode_actions[mode].trigger()
                QTest.mouseClick(root.modes_button, Qt.LeftButton)
                self.assertIs(root.stack.currentWidget(), root.mode_picker_page)
                self.assertTrue(root.modes_button.isEnabled())
                self.assertEqual(root.mode_picker_page.focusWidget(), button)
                self.app.processEvents()
                viewport = root.mode_picker_page.findChild(QScrollArea).viewport()
                self.assertTrue(viewport.rect().contains(button.geometry().translated(
                    button.parentWidget().mapTo(viewport, QPoint())
                )))
                self.assertEqual(len(root._windows), 1)

    def test_returning_to_the_picker_restores_each_windows_own_selection(self):
        root = self.window
        root.resize(420, 300)
        root.modes_button.click()
        scroll = root.mode_picker_page.findChild(QScrollArea)
        previous = root.mode_picker_page.buttons["antifreeze"]
        scroll.ensureWidgetVisible(previous)
        QTest.mouseClick(previous, Qt.LeftButton)
        self.assertEqual(root.app_mode, "antifreeze")
        child = self.open_picker()
        self.assertFalse(any(card.isChecked() for card in child.mode_picker_page.buttons.values()))
        child.mode_picker_page.buttons["antiafk"].click()
        self.assertIs(root.stack.currentWidget(), root.mode_picker_page)
        self.assertTrue(previous.isChecked())
        self.assertTrue(root.mode_picker_page.notice.isVisible())
        self.app.processEvents()
        viewport = scroll.viewport()
        self.assertTrue(viewport.rect().contains(previous.geometry().translated(
            previous.parentWidget().mapTo(viewport, QPoint())
        )))
        QTest.keyClick(previous, Qt.Key_Return)
        self.assertEqual(root.app_mode, "antifreeze")
        self.assertIs(child.stack.currentWidget(), child.mode_picker_page)
        self.assertTrue(child.mode_picker_page.buttons["antiafk"].isChecked())
        root.modes_button.click()
        self.assertIs(root.mode_picker_page.focusWidget(), previous)
        self.assertTrue(previous.isChecked())
        child.close()

    def test_top_menu_and_picker_transfer_action_groups_across_window_contexts(self):
        root = self.window
        root._switch_app_mode("calc")
        observer = self.open_picker()
        positions = ((16, 16), (32, 24), (61, 40), (105, 68), (128, 88))
        sizes = ((640, 360), (683, 512), (980, 720), (1280, 800), (1440, 900))
        for mode in MODES[:3]:
            opened = self.open_picker()
            opened.mode_picker_page.buttons[mode].click()
            for locale, position, size in product(("en", "ru"), positions, sizes):
                with self.subTest(mode=mode, locale=locale, position=position, size=size):
                    root.language.select(locale)
                    observer.move(*position)
                    observer.resize(*size)
                    observer.mode_actions[mode].trigger()
                    self.assertEqual(observer.app_mode, mode)
                    self.assertIs(opened.stack.currentWidget(), opened.mode_picker_page)
                    self.assertTrue(opened.mode_picker_page.notice.text())
                    self.assertEqual(root.app_mode, "calc")
                    opened.mode_picker_page.buttons[mode].click()
                    self.assertEqual(opened.app_mode, mode)
                    self.assertIs(observer.stack.currentWidget(), observer.mode_picker_page)
                    self.assertEqual(len(root._windows), 3)
            opened.close()

    def test_successful_sign_in_starts_on_the_picker_with_only_the_monitor(self):
        root = self.window
        root._switch_page(root.auth_page)
        root._set_session_shell(False)
        root.new_window_action.trigger()
        self.assertEqual(list(root._windows), [0])
        with patch.object(root, "_start_worker") as start_worker:
            root._on_signin_result({"ok": True})
        self.assertIsNone(root.app_mode)
        self.assertIs(root.stack.currentWidget(), root.mode_picker_page)
        self.assertEqual([call.args[0] for call in start_worker.call_args_list], ["log_worker"])

    def test_logout_keeps_all_windows_and_sign_in_from_a_secondary_window_is_shared(self):
        root = self.window
        child = self.open_picker()
        other = self.open_picker(child)
        child.calc_action.trigger()
        other.find_freeze_action.trigger()
        windows = (root, child, other)
        geometries = [window.geometry() for window in windows]

        child.logout_button.click()
        self.app.processEvents()
        self.assertEqual(tuple(root._windows.values()), windows)
        self.assertIsNot(root.client, self.initial_client)
        for window, geometry in zip(windows, geometries):
            self.assertTrue(window.isVisible())
            self.assertEqual(window.geometry(), geometry)
            self.assertIs(window.stack.currentWidget(), window.auth_page)
            self.assertIs(window.client, root.client)
            self.assertFalse(window._workers_enabled)
            self.assertIsNone(window.app_mode)
            self.assertEqual(window.auth_page.status_label.text(), "")

        child.auth_page.login_edit.setText("player")
        child.auth_page.password_edit.setText("example-password")
        presence = dict(game_state(""), ping_ms=1)
        with patch.object(root.client, "signin", side_effect=[{"ok": False, "http_status": 401}, {"ok": True}]) as signin:
            with patch.object(root.client, "fetch_presence_state", return_value=presence):
                child.auth_page.login_button.click()
                self.assertTrue(all(not window.auth_page.login_button.isEnabled() for window in windows))
                self.wait_for(lambda: root.auth_worker is None)
                for window in windows:
                    self.assertIs(window.stack.currentWidget(), window.auth_page)
                    self.assertTrue(window.auth_page.status_label.text())
                    self.assertTrue(window.auth_page.login_button.isEnabled())

                child.auth_page.login_button.click()
                self.wait_for(lambda: other.last_game_state.get("ping_ms") == 1)
                self.wait_for(lambda: root.auth_worker is None)
                self.assertIsNotNone(root.log_worker)
                for window in windows:
                    self.assertIs(window.stack.currentWidget(), window.mode_picker_page)
                    self.assertTrue(window._workers_enabled)
                self.assertIsNone(child.log_worker)
                self.assertIsNone(other.log_worker)
                child.fast_vote_action.trigger()
                self.assertIsNotNone(child.fast_worker)
                self.assertIsNotNone(child.finish_off_worker)
                root.logout_button.click()
                self.assertIsNone(child.finish_off_worker)
                self.assertIsNone(root.log_worker)

        self.assertEqual([call.args for call in signin.call_args_list], [("player", "example-password")] * 2)
        self.assertEqual(tuple(root._windows.values()), windows)
        for window in windows:
            self.assertTrue(window.isVisible())
            self.assertIs(window.stack.currentWidget(), window.auth_page)

    def test_connection_loss_and_session_expiry_return_every_window_to_sign_in(self):
        root = self.window
        windows = (root, self.open_picker(), self.open_picker())
        for failure in ({"error_kind": "disconnected"}, {"session_lost": True}):
            with self.subTest(failure=failure):
                for window in windows:
                    window._set_session_shell(True)
                client = root.client
                with patch.object(client, "fetch_presence_state", return_value={"ok": False, **failure}):
                    root.start_workers()
                    self.wait_for(lambda: not root._session_active)
                self.assertEqual(tuple(root._windows.values()), windows)
                self.assertIsNot(root.client, client)
                for window in windows:
                    self.assertTrue(window.isVisible())
                    self.assertIs(window.stack.currentWidget(), window.auth_page)
                    self.assertIs(window.client, root.client)
                    self.assertIsNone(window.log_worker)
                    self.assertEqual(window.auth_page.status_label.text(), "Connection lost. Please sign in again.")

    def test_cards_activate_with_keyboard_and_the_menu_returns_to_the_picker(self):
        root = self.window
        root.choose_mode_action.trigger()
        button = root.mode_picker_page.buttons["findfreeze"]
        self.assertTrue(button.accessibleName())
        self.assertTrue(button.accessibleDescription())
        QTest.keyClick(button, Qt.Key_Return)
        self.assertIs(root.stack.currentWidget(), root.find_freeze_page)
        root.choose_mode_action.trigger()
        QTest.keyClick(root.mode_picker_page.buttons["calc"], Qt.Key_Space)
        self.assertIs(root.stack.currentWidget(), root.calc_page)

    def test_help_navigation_via_cards_and_top_menu_in_240_contexts_each(self):
        root = self.window
        sizes = ((372, 350), (540, 420), (640, 360), (740, 520), (1160, 720))
        scroll = root.mode_picker_page.findChild(QScrollArea)
        for language, size, requested, topic in product(("en", "ru"), sizes, MODES, MODES[1:5]):
            with self.subTest(language=language, size=size, requested=requested, topic=topic):
                root.language.select(language)
                root.resize(*size)
                for entry in ("menu", "card"):
                    root.choose_mode_action.trigger()
                    root.on_open_user_guide()
                    help_dialog = root.help_dialog
                    help_dialog.mode_combo.setCurrentIndex(help_dialog.mode_combo.findData(topic))
                    self.assertTrue(help_dialog.isVisible())
                    self.assertFalse(help_dialog.isModal())
                    self.assertIs(root.stack.currentWidget(), root.mode_picker_page)
                    QTest.mouseClick(root.mode_picker_page.heading, Qt.LeftButton)
                    self.assertTrue(help_dialog.isVisible())
                    self.assertIsNone(root.app_mode)
                    if entry == "menu":
                        root.mode_actions[requested].trigger()
                    else:
                        card = root.mode_picker_page.buttons[requested]
                        self.app.processEvents()
                        scroll.ensureWidgetVisible(card)
                        QTest.mouseClick(card, Qt.LeftButton, pos=card.title.mapTo(card, card.title.rect().center()))
                    self.assertFalse(help_dialog.isVisible())
                    self.assertIs(root.stack.currentWidget(), root._page_for_app_mode())
                    self.assertTrue(root.mode_actions[requested].isChecked())
                root.on_open_user_guide()
                self.assertEqual(root.help_dialog.mode_combo.currentData(), requested)
                QTest.keyClick(root.help_dialog, Qt.Key_Escape)
                self.assertFalse(root.help_dialog.isVisible())
                self.assertEqual(root.app_mode, requested)

    def test_open_help_stays_local_until_navigation_or_window_close(self):
        root = self.window
        for language, mode in product(("en", "ru"), MODES):
            root.language.select(language)
            root._switch_app_mode(mode)
            root.on_open_user_guide()
            guide = root.help_dialog
            root.mode_actions[mode].trigger()
            self.assertTrue(guide.isVisible())
            child = self.open_picker()
            self.assertFalse(guide.isVisible())
            root.on_open_user_guide()
            child.on_open_user_guide()
            action = child.mode_actions["antifreeze"]
            menu = child.modes_menu
            menu.popup(child.mapToGlobal(QPoint(10, 30)))
            self.app.processEvents()
            QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
            self.assertEqual(child.app_mode, "antifreeze")
            self.assertFalse(child.help_dialog.isVisible())
            self.assertEqual(guide.isVisible(), mode in READ_ONLY or mode == "prefire")
            if mode in {"antiafk", "antifreeze"}:
                self.assertIs(root.stack.currentWidget(), root.mode_picker_page)
                self.assertTrue(root.mode_picker_page.notice.isVisible())
            child.on_open_user_guide()
            child.close()
            self.assertFalse(child.help_dialog.isVisible())
        root.on_open_user_guide()
        root.on_logout()
        self.assertFalse(root.help_dialog.isVisible())
        self.assertIs(root.stack.currentWidget(), root.auth_page)

    def test_expensive_freeze_view_updates_only_when_visible_and_opens_at_latest_turn(self):
        root = self.window
        observer = self.open_picker()
        root.find_freeze_action.trigger()
        observer.calc_action.trigger()
        player_view = root.find_freeze_page
        closed_view = observer.find_freeze_page
        rows = ["Ход 1", system("58:15", "День начался.")]
        with patch.object(closed_view, "set_timeline", wraps=closed_view.set_timeline) as render:
            for index in range(220):
                source = [*rows, system("58:16", f"Анна — сообщение {index}")]
                log = LogPageParser.parse(page(source))
                timeline = build_freeze_timeline(log)
                root._publish_game_state(dict(game_state(), log=log, freeze_timeline=timeline))
                self.assertIs(player_view.timeline, timeline)
            render.assert_not_called()
            observer.find_freeze_action.trigger()
            self.assertIs(closed_view.timeline, timeline)
            render.assert_called_once()
            self.assertEqual(closed_view.turn_picker.currentData(), player_view.turn_picker.currentData())
        observer.close()

    def test_staggered_calculators_share_metadata_across_240_refreshes(self):
        client = Mock()
        published = []
        worker = CalcWorker(client, client)
        worker.view_changed.connect(lambda window, generation, view: published.append((window, generation, view)))
        client.fetch_current_parties.return_value = {"ok": True, "parties": catalogue(listed(101, "Лера"))}
        client.fetch_display_name.return_value = {"ok": True, "nickname": "Лера"}
        client.fetch_log_state.return_value = {"ok": True, "log": game(hit("Лера", 2))}
        for batch in range(40):
            for opened in range(6):
                generation = batch * 6 + opened + 1
                worker.set_request(opened, (generation, "101"))
                worker._poll(batch + opened / 8)
                window_id, request_id, view = published[-1]
                self.assertEqual((window_id, request_id, view.game_id), (opened, generation, "101"))
                worker.set_request(opened, None)
            self.assertEqual(client.fetch_current_parties.call_count, batch + 1)
            self.assertEqual(client.fetch_display_name.call_count, batch + 1)
        self.assertEqual(client.fetch_log_state.call_count, 240)

    def test_two_freeze_views_keep_independent_turn_selection(self):
        rows = ["Ход 1", system("58:15", "День начался."), system("58:31", "Договориться не смогли."),
                "Ход 2", system("58:40", "День начался.")]
        timeline = build_freeze_timeline(LogPageParser.parse(page(rows)))
        self.window._publish_game_state(dict(game_state(), freeze_timeline=timeline))
        first = self.open_picker()
        second = self.open_picker(first)
        first.mode_picker_page.buttons["findfreeze"].click()
        second.mode_picker_page.buttons["findfreeze"].click()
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
        left, right = self.open_picker(), self.open_picker()
        left.mode_picker_page.buttons["calc"].click()
        right.mode_picker_page.buttons["calc"].click()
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

    def test_vote_and_chat_actions_coexist_and_the_shared_key_stops_both(self):
        root = self.window
        child = self.open_picker()
        child.mode_picker_page.buttons["antifreeze"].click()
        self.assertEqual((root.app_mode, child.app_mode), ("prefire", "antifreeze"))
        self.assertIsNot(root.session_page, child.anti_freeze_page)
        root.fast_worker, child.anti_freeze_worker = Mock(), Mock()
        child.anti_check_worker = Mock()
        child.anti_check_worker.stop_sending.side_effect = lambda: child._checks_active_changed(False)
        for worker in (root.fast_worker, child.anti_freeze_worker, child.anti_check_worker):
            worker.isRunning.return_value = False
        root.on_fast_active_changed(True)
        child.on_anti_freeze_active_changed(True)
        child._checks_active_changed(True)
        child.anti_freeze_page.stop_button.click()
        self.assertTrue(root.fast_vote_active)
        self.assertTrue(child.anti_check_active)
        child.anti_check_worker.stop_sending.assert_not_called()
        child.on_anti_freeze_active_changed(True)
        root.on_emergency_triggered()
        root.fast_worker.stop_voting.assert_called_once()
        child.anti_check_worker.stop_sending.assert_called_once()
        self.assertEqual(child.anti_freeze_worker.stop_sending.call_count, 2)
        self.assertFalse(root._has_active_process() or child._has_active_process())
        child.close()

    def test_check_form_defaults_and_exact_excluded_names(self):
        window = self.window
        window._switch_app_mode("antifreeze")
        window.on_game_state(dict(game_state(), players=["Даша", "Даша 2", "Мягкий знак"]))
        page = window.anti_freeze_page
        self.assertTrue(page.include_whispers.isChecked())
        self.assertFalse(page.include_before.isChecked())
        page.include_before.click()
        page.include_whispers.click()
        from PyQt5.QtCore import QTimer, Qt
        from PyQt5.QtWidgets import QApplication

        def select_players():
            dialog = QApplication.activeModalWidget()
            dialog.list.item(1).setCheckState(Qt.Checked)
            dialog.list.item(2).setCheckState(Qt.Checked)
            dialog.accept()

        QTimer.singleShot(0, select_players)
        page.exclusions_button.click()
        self.assertEqual(set(page._excluded_names()), {"даша 2", "мягкий знак"})
        page.reply_input.setText("  MAF  ")
        worker = window.anti_check_worker = AntiCheckWorker(Mock())
        worker.update_game_state(window.last_game_state)
        worker.active_changed.connect(window._checks_active_changed)
        page.check_start.click()
        options = worker._session.options
        self.assertEqual(options.excluded, {"даша 2", "мягкий знак"})
        self.assertEqual((options.phrase, options.before, options.whispers), ("MAF", True, False))
        self.assertFalse(page.reply_input.isEnabled())
        self.assertTrue(page.exclusions_button.isEnabled())
        self.assertTrue(window._has_active_process())
        page.check_stop.click()
        self.assertIsNone(worker._session)
        self.assertTrue(page.reply_input.isEnabled())
        window._switch_app_mode("livelog")
        window._switch_app_mode("antifreeze")
        self.assertEqual(set(page._excluded_names()), options.excluded)
        self.assertFalse(page.check_stop.isEnabled())

    def test_refresh_interval_remains_editable_while_modes_are_running(self):
        root = self.window
        child = self.open_picker()
        child.mode_picker_page.buttons["antiafk"].click()
        root.on_fast_active_changed(True)
        child.on_anti_afk_active_changed(True)
        child.anti_freeze_page.set_running(True)
        child.anti_freeze_page.set_check_running(True)
        pages = (root.session_page, child.anti_afk_page, child.anti_freeze_page)
        fast, log, calc = Mock(), Mock(), Mock()
        try:
            with (patch.object(root, "fast_worker", fast), patch.object(root, "log_worker", log),
                  patch.object(root, "calc_worker", calc)):
                for page in pages:
                    self.assertTrue(page.interval_spin.isEnabled())
                    page.interval_spin.stepUp()
                    value = page.interval_spin.value()
                    for window in (root, child):
                        for other in (window.session_page, window.anti_afk_page, window.anti_freeze_page):
                            self.assertEqual(other.interval_spin.value(), value)
                    fast.set_interval_ms.assert_called_with(value)
                    log.set_interval_ms.assert_called_with(value)
                    calc.set_interval_ms.assert_called_with(value)
                child.anti_freeze_page.set_running(False)
                self.assertTrue(child.anti_freeze_page.interval_spin.isEnabled())
                child.anti_freeze_page.interval_spin.stepDown()
                fast.set_interval_ms.assert_called_with(child.anti_freeze_page.interval_spin.value())
        finally:
            root.on_fast_active_changed(False)
            child.on_anti_afk_active_changed(False)
            child.anti_freeze_page.set_check_running(False)
            child.anti_freeze_page.set_running(False)

    def test_shared_hotkey_stops_the_active_window(self):
        root = self.window
        child = self.open_picker()
        child.mode_picker_page.buttons["antiafk"].click()
        child.anti_afk_worker = Mock()
        child.anti_afk_worker.isRunning.return_value = False
        child.on_anti_afk_active_changed(True)
        child.on_setup_emergency_key()
        child._apply_captured_key(Qt.Key_F9)
        self.assertEqual((root.emergency_key, child.emergency_key), (Qt.Key_F9, Qt.Key_F9))
        self.assertTrue(root.emergency_shortcut.isEnabled())
        child.on_interval_changed(160)
        self.assertEqual(root.session_page.interval_spin.value(), 160)
        self.assertEqual(child.anti_afk_page.interval_spin.value(), 160)
        root.on_emergency_triggered()
        child.anti_afk_worker.stop_sending.assert_called_once_with("Messages stopped.")

    def test_opening_the_picker_preserves_the_worker_until_another_game_mode_is_selected(self):
        root = self.window
        visited, release = threading.Event(), threading.Event()
        sent = []

        def guarded_message(message, _party, can_send):
            visited.set()
            release.wait(2)
            if can_send():
                sent.append(message)
            return {"ok": False, "error": "message cancelled"}

        root._workers_enabled = True
        root._switch_app_mode("antifreeze")
        day_rows = ["Ход № 1.", system("00:01", "Наступил день.")]
        root.on_game_state(dict(game_state(), role="Честный", log=LogPageParser.parse(page(day_rows))))
        with patch.object(root.client, "send_chat_message", side_effect=guarded_message):
            root.on_anti_freeze_start_requested({"message": "test", "send_interval_ms": 300})
            worker = root.anti_freeze_worker
            try:
                root.on_game_state(dict(game_state(), role="Честный", log=LogPageParser.parse(page([
                    *day_rows, system("00:02", "Наступила ночь. Ход босса."),
                ]))))
                self.assertTrue(visited.wait(1))
                child = self.open_picker()
                self.assertTrue(root.anti_freeze_active)
                self.assertIs(root.anti_freeze_worker, worker)
                child.mode_picker_page.buttons["prefire"].click()
                self.assertTrue(root.anti_freeze_active)
                self.assertIs(root.anti_freeze_worker, worker)
                self.assertIsNotNone(child.fast_worker)
                self.assertIsNotNone(child.finish_off_worker)
                child.mode_picker_page.buttons["antiafk"].click()
                self.assertIs(root.stack.currentWidget(), root.mode_picker_page)
                self.assertFalse(root.anti_freeze_active)
                self.assertIsNone(root.anti_freeze_worker)
                self.assertIsNotNone(child.anti_afk_worker)
            finally:
                release.set()
                self.assertTrue(worker.wait(1800))
        self.assertEqual(sent, [])
