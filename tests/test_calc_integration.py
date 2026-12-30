from datetime import timedelta
import json
import os
import unittest
from unittest.mock import Mock, patch

import requests

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QPointF, Qt
from PyQt5.QtGui import QFontMetrics, QMouseEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from test_calc import PLAYERS, catalogue, game, hit, jail, listed
from core.calc import CalcView, calculate_day_lives
from core.client import MafiaClient
from core.freeze_monitor import FreezeRequest
from core.workers import CalcWorker
from ui.calc_page import MAX_NICKNAME_EXPANSION, PLAYER_ROLE, CalcPage
from ui.language import Language
from ui.main_window import MainWindow


def reply(body, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = body.encode("utf-8")
    response.headers["Content-Type"] = "text/html; charset=utf-8"
    response.elapsed = timedelta(milliseconds=28)
    return response


class CalcHttpTests(unittest.TestCase):
    def setUp(self):
        self.client = MafiaClient()
        self.addCleanup(self.client.close)
        self.client.session.get = Mock()
        self.client.log_session.get = Mock()

    def test_public_catalogue_uses_public_session_and_official_arguments(self):
        games = [listed(50, "Паспорт"), listed(51, "Вера", street="ul4")]
        self.client.log_session.get.return_value = reply(json.dumps({"r": "ok", "games": games}))
        result = self.client.fetch_current_parties()
        self.assertEqual([item.game_id for item in result["parties"]], ["50"])
        self.assertEqual([(item.game_id, item.street_code) for item in result["all_parties"]], [("51", "ul4"), ("50", "ul3")])
        call = self.client.log_session.get.call_args
        self.assertEqual(call.args, (self.client.api_url,))
        self.assertEqual(call.kwargs["params"], {"action": "log", "param": "current"})
        self.client.session.get.assert_not_called()

    def test_identity_comes_from_authenticated_chat_not_public_data(self):
        self.client.session.get.return_value = reply("<script>const myName = 'Паспорт';</script>")
        self.assertEqual(self.client.fetch_display_name()["nickname"], "Паспорт")
        self.assertEqual(self.client.session.get.call_args.args, (self.client.chat_page_url,))
        self.client.log_session.get.assert_not_called()

    def test_identity_invalid_response_or_expired_session_has_no_guessed_name(self):
        self.client.session.get.side_effect = [reply("missing identity"), reply("<input name=login><input name=pass>")]
        self.assertFalse(self.client.fetch_display_name()["ok"])
        self.assertTrue(self.client.fetch_display_name()["session_lost"])

    def test_catalogue_rate_limit_shares_retry_after_with_log(self):
        limited = reply("", 429)
        limited.headers["Retry-After"] = "10"
        self.client.log_session.get.return_value = limited
        self.assertGreaterEqual(self.client.fetch_current_parties()["retry_after"], 10)
        self.assertEqual(self.client.fetch_log_state("101")["error_kind"], "backoff")
        self.client.log_session.get.assert_called_once()


class CalcWorkerTests(unittest.TestCase):
    def test_old_request_cannot_emit_after_switch_during_log_fetch(self):
        client = Mock()
        client.fetch_display_name.return_value = {"ok": True, "nickname": ""}
        client.fetch_current_parties.return_value = {"ok": True, "parties": catalogue(listed(101), listed(102))}
        worker = CalcWorker(client, client)
        emissions = []
        worker.view_changed.connect(lambda window, generation, view: emissions.append((window, generation, view.game_id)))
        worker.set_request(0, (1, "101"))

        def get_log(gid):
            if gid == "101":
                worker.set_request(0, (2, "102"))
            return {"ok": True, "log": game(game_id=gid)}

        client.fetch_log_state.side_effect = get_log
        worker._poll(0)
        self.assertEqual(emissions, [])
        worker._poll(1)
        self.assertEqual(emissions, [(0, 2, "102")])
        worker.set_request(0, None)
        worker._poll(2)
        self.assertEqual(client.fetch_log_state.call_count, 2)


class CalcUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widget = CalcPage(Language("ru"))
        self.widget.resize(640, 300)
        self.widget.show()
        self.addCleanup(self.widget.close)
        self.app.processEvents()
        self.parties = catalogue(listed(101, "Лера"), listed(102, "Даша", vip=True))

    def present(self, log, *, nickname=""):
        self.widget.present(CalcView(self.parties, log.game_id, calculate_day_lives(log, nickname), "ready"))
        self.app.processEvents()

    def test_zero_and_departure_are_bold_italic_and_jail_shows_role_with_name(self):
        self.present(game(hit("Лера", 20)))
        hp = self.widget.model.index(0, 1)
        self.assertEqual(hp.data(), "0")
        for column in range(self.widget.model.columnCount()):
            index = self.widget.model.index(0, column)
            self.assertTrue(index.data(Qt.FontRole).italic())
            self.assertTrue(index.data(Qt.FontRole).bold())
            self.assertIsNone(index.data(Qt.BackgroundRole))
        self.assertEqual(self.widget.model.index(0, 0).data(PLAYER_ROLE), "")
        self.assertIsNone(self.widget.model.index(1, 1).data(Qt.FontRole))
        self.assertTrue(self.widget.table.alternatingRowColors())
        self.assertAlmostEqual(self.widget.table.font().pointSizeF(), self.app.font().pointSizeF())
        self.assertLess(hp.data(Qt.FontRole).pointSizeF(), self.widget.table.font().pointSizeF())
        self.present(game(hit("Лера", 20), jail("Лера", "Бандитка")))
        self.assertEqual(self.widget.model.index(0, 0).data(), PLAYERS[1])
        bottom = self.widget.model.rowCount() - 1
        hp = self.widget.model.index(bottom, 1)
        self.assertEqual(hp.data(), "#")
        self.assertEqual(self.widget.model.index(bottom, 0).data(PLAYER_ROLE), "Мафия")
        self.assertIn("Мафия", hp.data(Qt.ToolTipRole))
        self.assertTrue(hp.data(Qt.FontRole).italic())
        self.assertTrue(hp.data(Qt.FontRole).bold())

    def test_departures_tint_both_cells_by_revealed_role(self):
        self.present(game(
            jail("Лера", "Бандитка"),
            jail("Даша", "Честная"),
            jail("Борис", "Маньяк"),
            jail("Кармелита", "Ниндзя"),
            "00:59 [ОМОНОВЕЦ] Врач Иван убит мафией.",
        ))
        model = self.widget.model
        expected = (
            ("Мафия", "#", 355), ("Честный", "#", 218), ("Маньяк", "#", 266),
            ("Ниндзя", "#", 44), ("Врач", "🪦", 218),
        )
        for row, (label, mark, expected_hue) in enumerate(expected, start=model.rowCount() - len(expected)):
            with self.subTest(role=label):
                player, lives = model.index(row, 0), model.index(row, 1)
                self.assertEqual((player.data(PLAYER_ROLE), lives.data()), (label, mark))
                color = player.data(Qt.BackgroundRole).color()
                self.assertLess(abs(color.hue() - expected_hue), 8)
                self.assertTrue(0 < color.alpha() < 128)
                self.assertEqual(lives.data(Qt.BackgroundRole).color(), color)
        self.assertIsNone(model.index(0, 0).data(Qt.BackgroundRole))
        self.assertEqual(model.index(model.rowCount() - 1, 0).data(Qt.BackgroundRole),
                         model.index(model.rowCount() - 4, 0).data(Qt.BackgroundRole))

    def test_death_and_timeout_show_icon_and_role(self):
        self.present(game(
            "00:30 [ОМОНОВЕЦ] Маньяк Лера убита мафией.",
            "00:31 [ОМОНОВЕЦ] Врач Даша вышла из партии по тайм-ауту.",
        ))
        for row, sign, hint, role in ((0, "🪦", "Убит", "Маньяк"), (1, "🕒", "Тайм-аут", "Врач")):
            with self.subTest(sign=sign):
                row += self.widget.model.rowCount() - 2
                index = self.widget.model.index(row, 1)
                self.assertEqual(index.data(), sign)
                self.assertIn(hint, index.data(Qt.AccessibleTextRole))
                self.assertEqual(self.widget.model.index(row, 0).data(PLAYER_ROLE), role)
                self.assertTrue(self.widget.model.index(row, 0).data(Qt.FontRole).italic())
                self.assertGreaterEqual(self.widget.table.rowHeight(row), QFontMetrics(index.data(Qt.FontRole)).height())

    def test_table_keeps_columns_and_bottom_row_after_resize_and_refresh(self):
        long_name = "Очень длинный ник игрока " * 10 + "X"
        players = ("Паспорт", long_name, *(f"Игрок {n}" for n in range(20)))
        self.present(game(players=players), nickname="Паспорт")
        self.widget.resize(490, 250)
        self.app.processEvents()
        table, model = self.widget.table, self.widget.model
        self.assertEqual(model.columnCount(), 2)
        self.assertLess(table.columnWidth(1), table.columnWidth(0) // 2)
        self.assertEqual(model.index(21, 0).data(), "Паспорт")
        self.assertIn(long_name, model.index(0, 0).data(Qt.ToolTipRole))
        self.assertGreater(table.verticalScrollBar().maximum(), 0)
        table.setFocus()
        table.setCurrentIndex(model.index(0, 0))
        QTest.keyClick(table, Qt.Key_End, Qt.ControlModifier)
        self.present(game(hit("Паспорт", 2, actor=long_name), players=players), nickname="Паспорт")
        self.assertEqual(model.index(21, 1).data(), "28")
        self.assertTrue(table.viewport().rect().contains(table.visualRect(model.index(21, 0))))
        self.assertEqual(table.horizontalScrollBar().maximum(), 0)

    def test_table_uses_two_thirds_and_expands_only_when_content_requires_it(self):
        self.widget.resize(1100, 450)
        self.present(game())
        table = self.widget.table
        available = self.widget.width() - 36
        usual_width = round(available * 2 / 3)
        self.assertEqual(table.width(), usual_width)
        self.assertEqual(table.x(), 18)

        name = "Ш" * ((usual_width - 24) // table.fontMetrics().horizontalAdvance("Ш"))
        self.present(game(jail(PLAYERS[1], "Внебрачная дочь босса"), players=(name, *PLAYERS[1:])))
        child = self.widget.model.index(self.widget.model.rowCount() - 1, 0)
        self.assertEqual(child.data(PLAYER_ROLE), "ВДБ")
        self.assertIn("Внебрачное дитя босса", child.data(Qt.ToolTipRole))
        self.assertGreater(table.width(), usual_width)
        self.assertLess(table.width(), usual_width + MAX_NICKNAME_EXPANSION)
        self.assertGreaterEqual(table.columnWidth(0), table.sizeHintForColumn(0))
        self.widget.language.select("en")
        self.app.processEvents()
        self.assertEqual(child.data(PLAYER_ROLE), "Boss’s child")
        self.assertGreaterEqual(table.columnWidth(0), table.sizeHintForColumn(0))

        self.present(game(players=(name * 4, *PLAYERS[1:])))
        self.assertEqual(table.width(), usual_width + MAX_NICKNAME_EXPANSION)

        self.present(game())
        self.assertEqual(table.width(), usual_width)

    def test_overflowing_nickname_scrolls_without_moving_aligned_roles(self):
        name = "Широкий ник игрока " * 8 + "конец"
        self.present(game(jail(name), jail(PLAYERS[1], "Комиссар"), players=(name, *PLAYERS[1:])))
        table = self.widget.table
        viewport = table.viewport()
        delegate = table.itemDelegateForColumn(0)
        table.scrollToBottom()
        count = self.widget.model.rowCount()
        first, second = (table.visualRect(self.widget.model.index(row, 0))
                         for row in range(count - 2, count))
        name_rect, role_rect = delegate._label_rects(first, True)
        self.assertEqual(role_rect.left(), delegate._label_rects(second, True)[1].left())
        self.assertLess(role_rect.width(), name_rect.width())
        move = QMouseEvent(QEvent.MouseMove, QPointF(name_rect.center()), Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        with patch.object(delegate, "_draw_label", wraps=delegate._draw_label) as draw_label:
            QApplication.sendEvent(viewport, move)
            QTest.qWait(delegate.SCROLL_PAUSE_MS + 150)
            viewport.grab()
            name_draws = [call for call in draw_label.call_args_list if call.args[3] == name]
            self.assertTrue(any(call.args[2].left() < name_rect.left() and not call.kwargs["elide"] for call in name_draws))
            role_draws = [call for call in draw_label.call_args_list if call.args[3] == "Честный"]
            self.assertTrue(role_draws)
            self.assertTrue(all(call.args[2] == role_rect for call in role_draws))

            draw_label.reset_mock()
            QApplication.sendEvent(viewport, QEvent(QEvent.Leave))
            viewport.grab()
            self.assertTrue(any(call.args[2:4] == (name_rect, name) and not call.kwargs for call in draw_label.call_args_list))

    def test_party_picker_keyboard_selection_always_emits_an_explicit_id(self):
        self.present(game())
        emitted = []
        self.widget.party_selected.connect(emitted.append)
        picker = self.widget.party_picker
        picker.setFocus()
        QTest.keyClick(picker, Qt.Key_Up)
        QTest.keyClick(picker, Qt.Key_Down)
        self.assertEqual(emitted, ["102", "101"])

    def test_picker_shows_unique_party_numbers_with_no_time_or_separator(self):
        picker = self.widget.party_picker
        emitted = []
        self.widget.party_selected.connect(emitted.append)
        self.present(game())
        self.assertEqual([picker.itemText(row) for row in range(picker.count())], ["Автовыбор", "№102 ВИП", "№101"])
        self.assertEqual(picker.currentText(), "№101")
        self.assertEqual(emitted, [])
        self.widget.set_presence_state({"in_game": True, "ping_ms": 28})
        self.assertEqual(self.widget.in_game_label.text(), "В игре · Пинг 28 мс")
        self.widget.set_presence_state({"in_game": True})
        self.assertEqual(self.widget.in_game_label.text(), "В игре")

    def test_manual_number_can_be_submitted_with_enter_or_check(self):
        emitted = []
        self.widget.party_selected.connect(emitted.append)
        field, button = self.widget.party_input, self.widget.party_submit
        for invalid in ("", "0", "000", "abc", "1" * 21):
            field.setText(invalid)
            self.assertFalse(button.isEnabled())
            QTest.keyClick(field, Qt.Key_Return)
        self.assertEqual(emitted, [])

        field.setText("004718922")
        self.present(game())
        self.assertEqual(field.text(), "004718922")
        self.assertEqual(emitted, [])
        QTest.keyClick(field, Qt.Key_Return)
        self.assertEqual((emitted, field.text()), (["4718922"], "4718922"))
        field.setText("4718923")
        QTest.mouseClick(button, Qt.LeftButton)
        self.assertEqual((emitted, field.text()), (["4718922", "4718923"], "4718923"))

    def test_empty_current_party_keeps_auto_selection_and_table_clears(self):
        self.present(game())
        self.widget.present(CalcView((), "", (), "empty"))
        self.assertEqual(self.widget.party_picker.currentText(), "Автовыбор")
        self.assertEqual(self.widget.party_picker.currentData(), "")
        self.assertEqual(self.widget.status_label.text(), "")
        self.assertTrue(self.widget.party_picker.isEnabled())
        self.assertEqual(self.widget.model.rowCount(), 0)

    def test_popup_does_not_change_items_while_open_and_keeps_manual_result_in_list(self):
        self.present(game())
        picker = self.widget.party_picker
        picker.showPopup()
        view = CalcView(catalogue(listed(103)), "101", calculate_day_lives(game(finished=True)), "finished")
        self.widget.present(view)
        self.assertNotEqual(picker.findData("102"), -1)
        picker.hidePopup()
        self.app.processEvents()
        self.assertEqual(picker.findData("102"), -1)
        self.assertNotEqual(picker.findData("103"), -1)
        self.assertEqual(picker.currentData(), "101")

    def test_reentering_calc_uses_auto_and_drops_queued_state_from_previous_view(self):
        with patch.object(MainWindow, "_ensure_user_json_defaults"), patch.object(MainWindow, "_load_auth"):
            window = MainWindow()
        self.addCleanup(window.client.close)
        self.addCleanup(window.deleteLater)
        window._set_session_shell(True)
        monitor = Mock()
        window.calc_worker = monitor
        window.calc_action.trigger()
        self.assertIs(window.stack.currentWidget(), window.calc_page)
        old_generation = monitor.set_request.call_args.args[1][0]
        window.calc_page.party_selected.emit("102")
        manual_request = monitor.set_request.call_args.args[1]
        self.assertEqual(manual_request[1], "102")
        view = CalcView(self.parties, "101", calculate_day_lives(game()), "ready")
        window.on_calc_state(old_generation, view)
        window.on_calc_state(manual_request[0], view)
        self.assertEqual(window.calc_page.model.rowCount(), 0)
        window.language.select("ru")
        self.assertEqual(window.calc_page.party_picker.currentData(), "102")
        self.assertEqual(monitor.set_request.call_args.args, (0, manual_request))
        window.find_freeze_action.trigger()
        monitor.set_request.assert_any_call(0, None)
        self.assertIsInstance(monitor.set_request.call_args.args[1], FreezeRequest)
        window.calc_action.trigger()
        reopened = monitor.set_request.call_args.args[1]
        self.assertEqual(reopened[1], "")
        self.assertNotEqual(reopened[0], manual_request[0])
        window.on_calc_state(manual_request[0], view)
        self.assertEqual(window.calc_page.model.rowCount(), 0)
        window.calc_worker = None
