from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from test_find_freeze import BOSS, DAY_2, history
from test_finish_off import CLOSE, DAY_1, NIGHT, snapshot, with_timing
from test_log_integration import game_state
from test_log_parser import system

from PyQt5.QtCore import QEvent, QSize, Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QCheckBox, QToolButton

from core.finish_off import DayTiming, read_day_phase
from core.messages import Message, request_error
from core.refresh import DEFAULT_REFRESH_MS
from ui.anti_afk_messages_editor import AntiAfkMessagesEditorDialog
from ui.main_window import MainWindow


class LanguageAndSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.settings = self.data / "settings.json"
        self.settings.write_text(json.dumps({"emergency_hotkey": "F10", "finish_off_offset_ms": -4174}), encoding="utf-8")
        self.window = self.make_window()

    def make_window(self):
        with (
            patch("ui.main_window.get_user_data_path", side_effect=lambda name: self.data / name),
            patch.object(MainWindow, "_ensure_user_json_defaults"),
        ):
            window = MainWindow()
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose_window, window)
        return window

    def dispose_window(self, window):
        window.language.select("en")
        window._translate_qt_controls()
        window._finish_page_animation()
        window.hide()
        window.client.close()
        window.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def switch_language(self, code):
        QTest.mouseClick(self.window.language_button, Qt.LeftButton)
        self.assertEqual(self.window.language.code, code)
        self.app.processEvents()
        size = QSize(24, 16)
        visible_icon = self.window.language_button.icon().pixmap(size).toImage()
        expected_icon = QIcon(self.window.icon_paths[f"flag_{code}"]).pixmap(size).toImage()
        self.assertEqual(visible_icon, expected_icon)

    def test_login_flag_toggles_language_and_keeps_form_input(self):
        window, page = self.window, self.window.auth_page
        page.login_edit.setText("Test player")
        page.password_edit.setText("test-password")
        page.toggle_password()
        page.save_checkbox.setChecked(True)
        window.on_login_requested("", "", False)

        self.assertTrue(window.logout_button.isHidden())
        self.assertTrue(window.modes_button.isHidden())
        self.assertFalse(window.window_menu.menuAction().isVisible())
        self.assertEqual(window.findChildren(QToolButton, "languageButton"), [window.language_button])
        self.assertTrue(window.language_button.isVisible())
        self.assertEqual(window.language_button.accessibleName(), "Switch interface to Russian")
        self.switch_language("ru")
        self.assertIn("Английский", window.language_button.accessibleName())
        self.assertIs(window.stack.currentWidget(), page)
        self.assertEqual(page.title.text(), "Вход")
        self.assertEqual(page.password_toggle_button.text(), "Скрыть")
        self.assertEqual(page.status_label.text(), "Введите логин и пароль.")
        self.assertEqual(page.login_edit.text(), "Test player")
        self.assertEqual(page.password_edit.text(), "test-password")
        self.assertTrue(page.save_checkbox.isChecked())
        menu = page.login_edit.createStandardContextMenu()
        self.assertIn("Копировать", [action.text().split("\t")[0].replace("&", "") for action in menu.actions()])
        menu.deleteLater()
        self.assertEqual(self.window.settings_store.load()["emergency_hotkey"], "F10")
        restored = self.make_window()
        self.assertEqual(restored.language.code, "ru")
        self.assertEqual(restored.auth_page.login_button.text(), "Войти")
        restored.language.select("en")
        restored._translate_qt_controls()

        page.set_loading(True)
        for code in ("en", "ru", "en"):
            self.switch_language(code)
        self.assertEqual(page.login_button.text(), "Signing in…")
        self.assertFalse(page.login_button.isEnabled())
        self.assertEqual(window.settings_store.load()["language"], "en")
        QTest.qWait(240)
        self.assertIsNone(page.graphicsEffect())

    def test_signed_in_shell_help_and_errors_use_selected_language(self):
        window = self.window
        window._set_session_shell(True)
        window.anti_afk_action.trigger()
        window.on_game_state(dict(game_state(), ping_ms=27.6))
        guide = window._ensure_help_dialog()
        guide.set_selected_mode("calc")
        editor = AntiAfkMessagesEditorDialog("", ["Hello"], window, window.language)
        editor.editor.setPlainText("[1]")
        self.assertFalse(editor._save_current_content())
        window.on_anti_afk_worker_error(Message("Could not send a message. {reason}", reason=request_error({"error_kind": "dns"})))

        self.switch_language("ru")
        self.assertTrue(window.anti_afk_action.isChecked())
        self.assertEqual(window.modes_menu.title(), "Режимы")
        self.assertEqual(window.window_menu.title(), "Окно")
        self.assertEqual([action.text() for action in window.window_menu.actions()], ["Новое окно", "Выбрать режим"])
        self.assertEqual([action.text() for action in window.modes_group.actions()], [
            "Автоголосование", "Добив", "Анти-АФК", "Антимороз", "Поиск мороза", "Калькулятор",
        ])
        self.assertEqual(window.logout_button.text(), "Выйти")
        self.assertEqual(window.modes_button.text(), "Режимы")
        self.assertLess(window.language_button.geometry().right(), window.modes_button.geometry().left())
        self.assertLess(window.modes_button.geometry().right(), window.logout_button.geometry().left())
        self.assertEqual(window.anti_afk_page.in_game_label.text(), "В игре · Пинг 28 мс")
        self.assertIn("Не удалось найти сервер игры.", window.anti_afk_page.status_label.text())
        self.assertEqual(guide.mode_combo.currentData(), "calc")
        self.assertEqual(guide.mode_combo.currentText(), "Калькулятор")
        self.assertIn("Ноль полужирным курсивом", guide.content.text())
        self.assertEqual(editor.close_button.text(), "Закрыть")
        self.assertEqual(editor.error_label.text(), "Введите список по примеру в помощи.")
        self.assertEqual(editor.editor.toPlainText(), "[1]")

    def test_finishoff_manual_edit_wins_over_polling_and_language_until_reentry(self):
        window = self.window
        window._set_session_shell(True)
        phase = read_day_phase(snapshot(DAY_1))
        missed = DayTiming("101", phase, 120)
        live = replace(missed, started_at=time.monotonic())
        window.on_game_state(with_timing(missed, players=["Анна"]))
        window.finish_off_action.trigger()
        page = window.finish_off_page
        self.assertEqual(page.offset_spin.value(), -2000)

        field = page.offset_spin.lineEdit()
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, "-1537")
        window.on_game_state(with_timing(live, players=["Анна"]))
        self.switch_language("ru")
        self.assertEqual(field.text(), "-1537")
        QTest.keyClick(field, Qt.Key_Return)

        night = replace(live, phase=read_day_phase(snapshot([*DAY_1, CLOSE, NIGHT])))
        window.on_game_state(with_timing(night, players=["Анна"]))
        window.on_game_state(with_timing(live, players=["Анна"]))
        page.targets_combo.setCurrentIndex(page.targets_combo.findText("Анна"))
        self.assertEqual(page.offset_spin.value(), -1537)
        worker = window.finish_off_worker = Mock()
        page.start_button.click()
        worker.start_voting.assert_called_once_with(live, "Анна", -1537)
        page.set_schedule(time.monotonic() + 20)
        self.switch_language("en")
        self.assertTrue(page.schedule_label.text().startswith("Click will be performed at "))
        worker.stop_voting.assert_not_called()
        page.stop_button.click()
        self.assertEqual(page.offset_spin.value(), -1537)
        window.finish_off_action.trigger()
        self.assertEqual(page.offset_spin.value(), -1537)

        window.anti_afk_action.trigger()
        window.finish_off_action.trigger()
        self.assertEqual(page.offset_spin.value(), -2000)
        self.assertEqual(page.targets_combo.currentIndex(), -1)
        self.assertEqual(window.settings_store.load()["finish_off_offset_ms"], -4174)

    def test_chat_settings_last_while_open_and_reset_when_returning(self):
        window = self.window
        window._set_session_shell(True)
        window.on_game_state(game_state())
        window.anti_afk_action.trigger()
        afk = window.anti_afk_page
        afk.send_interval_spin.setValue(120)
        afk.interval_spin.setValue(DEFAULT_REFRESH_MS + 40)
        afk.message_table.cellWidget(0, 0).findChild(QCheckBox).setChecked(False)
        unchecked = afk._messages[0]
        new_messages = [afk._messages[1], unchecked, "Новое сообщение"]
        window.anti_afk_messages_path.write_text(json.dumps(new_messages, ensure_ascii=False), encoding="utf-8")
        window._refresh_anti_afk_messages()
        self.switch_language("ru")
        window.on_game_state(dict(game_state(), ping_ms=25))
        self.assertEqual(afk.message_table.checked_state(), [True, False, True])
        self.assertEqual(afk.send_interval_spin.value(), 120)

        window.anti_freeze_action.trigger()
        freeze = window.anti_freeze_page
        self.assertEqual(freeze.interval_spin.value(), DEFAULT_REFRESH_MS + 40)
        freeze.send_interval_spin.setValue(700)
        freeze.message_input.setText("Мой текст")
        worker = window.anti_freeze_worker = Mock()
        freeze.start_button.click()
        window.on_anti_freeze_active_changed(True)
        self.switch_language("en")
        worker.start_sending.assert_called_once_with("Мой текст", 700, "101")
        worker.stop_sending.assert_not_called()
        window.on_game_over()
        self.assertEqual(freeze.message_input.text(), "Мой текст")
        self.assertEqual(freeze.send_interval_spin.value(), 700)

        window.anti_afk_action.trigger()
        self.assertEqual(afk.send_interval_spin.value(), 60)
        self.assertEqual(afk.message_table.checked_messages(), new_messages)
        window.anti_freeze_action.trigger()
        self.assertEqual(freeze.send_interval_spin.value(), 300)
        self.assertEqual(freeze.message_input.text(), "")

    def test_freeze_history_keeps_manual_turn_across_locale_change(self):
        window = self.window
        window._set_session_shell(True)
        window.find_freeze_action.trigger()
        page = window.find_freeze_page
        rows = [BOSS, system("59:39", "Ход мафии."), *DAY_2, "Ход № 3.", system("00:31", "Наступил день.")]
        page.set_timeline(history(rows))
        picker = page.turn_picker
        self.assertGreater(picker.count(), 1)
        picker.setCurrentIndex(0)
        picker.activated[int].emit(0)
        manual = picker.currentData()
        self.switch_language("ru")
        self.assertFalse(page.auto_advance.isChecked())
        self.assertEqual(picker.currentData(), manual)
        self.assertIn("Ход", picker.itemText(picker.count() - 1))
        window.calc_action.trigger()
        window.find_freeze_action.trigger()
        self.assertTrue(page.auto_advance.isChecked())
        self.assertEqual(picker.currentIndex(), picker.count() - 1)

    def test_prefire_keeps_queue_through_roster_refresh_and_resets_on_logout(self):
        window = self.window
        window._set_session_shell(True)
        window.on_game_state(dict(game_state(), players=["Анна", "Борис"]))
        window.fast_vote_action.trigger()
        page = window.session_page
        page.target_mode_combo.setCurrentIndex(page.target_mode_combo.findData("C"))
        page.targets_combo.setCurrentIndex(page.targets_combo.findText("Анна"))
        page.add_button.click()
        page.interval_spin.setValue(DEFAULT_REFRESH_MS + 40)

        page.set_available_players(["Борис", "Анна"])
        self.switch_language("ru")
        self.assertEqual(page.targets_combo.currentText(), "Анна")
        self.assertEqual(page.target_mode_combo.currentData(), "C")
        self.assertEqual(page.queue_targets, ["Анна"])
        self.assertEqual(page.queue_table.horizontalHeaderItem(0).text(), "Очередь целей")

        with patch.object(window, "_close_client_async", side_effect=lambda client: client.close()):
            window.logout_button.click()
        self.assertIs(window.stack.currentWidget(), window.auth_page)
        self.assertEqual(window.auth_page.login_button.text(), "Войти")
        self.assertEqual(page.target_mode_combo.currentData(), "A")
        self.assertEqual(page.queue_targets, [])
        self.assertEqual(page.interval_spin.value(), DEFAULT_REFRESH_MS)
        self.assertEqual(page.emergency_button.text(), "F10")
