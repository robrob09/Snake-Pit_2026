import os
from itertools import product
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEventLoop, QPoint, Qt
from PyQt5.QtWidgets import QApplication, QPushButton, QScrollArea, QToolButton

from test_calc import catalogue, game, listed
from app import configure_app_font
from core.calc import CalcView, calculate_day_lives
from core.finish_off import TurnTracker, LogReceipt
from core.freeze import FreezeTimeline, FreezeView, build_freeze_timeline
from core.live_log import LiveLogView, build_live_log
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
        configure_app_font(self.app)
        self.addCleanup(self.app.setFont, self.previous_font)
        with patch.object(MainWindow, "_ensure_user_json_defaults"), patch.object(MainWindow, "_load_auth"):
            self.window = MainWindow()
        self.addCleanup(self.window.client.close)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.stack.fade_in = lambda: None
        self.window._set_session_shell(True)
        self.window.show()
        self.app.processEvents()

    def verify_bounds(self, window, width, height):
        for _ in range(3):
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
        receipt = LogReceipt(1020, 38)
        state = {
            "in_game": True, "in_party": True, "party_id": log.game_id, "role": "Внебрачное дитя босса",
            "ping_ms": 245.6, "location": "Игровая площадь (Сумеречный переулок)", "players": list(names),
            "turn_timing": TurnTracker().observe(log, receipt, 200), "log_ping_ms": 38, "finish_off_targets": names,
            "log": log, "freeze_timeline": build_freeze_timeline(log),
        }
        self.window.on_game_state(state)
        sizes = ((320, 360), (420, 300), (480, 480), (609, 512), (610, 512), (980, 720), (1280, 720), (2752, 1152))
        for language, (width, height) in product(("en", "ru"), sizes):
            self.window.language.select(language)
            for mode in ("auth", None, "prefire", "antiafk", "antifreeze", "findfreeze", "calc", "livelog"):
                with self.subTest(language=language, mode=mode, width=width, height=height):
                    self.window.resize(width, height)
                    if mode == "auth":
                        self.window._switch_page(self.window.auth_page)
                        self.window._set_session_shell(False)
                    else:
                        self.window._set_session_shell(True)
                        self.window._switch_app_mode(mode)
                    if mode == "prefire":
                        self.window.session_page.queue_targets = list(names)
                        self.window.session_page.queue_actions = ["day"] * len(names)
                        self.window.session_page.refresh_targets_view()
                    if mode == "calc":
                        view = CalcView(catalogue(listed(101, long_name)), log.game_id, calculate_day_lives(log), "ready")
                        self.window.calc_page.present(view)
                    if mode == "livelog":
                        parties = catalogue(listed(101, long_name))
                        self.window.live_log_page.present(LiveLogView(parties, log.game_id, build_live_log(log), "ready"))
                    if mode == "antiafk":
                        self.window.anti_afk_page.message_table.set_messages(["Длинное сообщение " * 12 for _ in range(15)])
                    self.verify_bounds(self.window, max(width, 420), height)

    def test_minimum_width_for_assist_controls_and_important_feed_with_unread_messages(self):
        names = tuple(f"Игрок с длинным именем {i}" for i in range(13))
        log = game("01:21 [Игрок с длинным именем 1] я комиссар", players=names)
        state = dict(in_game=True, in_party=True, party_id=log.game_id, players=list(names),
                     role="Честный житель", ping_ms=42, log=log, finish_off_targets=names,
                     turn_timing=TurnTracker().observe(log, LogReceipt(1020, 38), 200))
        window = self.window
        window.resize(420, 596)
        window.on_game_state(state)
        for language in ("ru", "en"):
            window.language.select(language)
            vote = window.session_page
            chat = window.anti_freeze_page
            feed = window.live_log_page
            for mode, controls in (
                ("prefire", (vote.targets_combo, vote.start_button, vote.finish_button, vote.offset_spin, vote.stop_button)),
                ("antifreeze", (chat.message_input, chat.check_start, chat.check_stop, chat.reply_input,
                                chat.include_before, chat.include_whispers, chat.exclusions_label, chat.exclusions_button)),
                ("livelog", (feed.important_only, feed.jump, feed.roster_toggle, feed.transcript)),
            ):
                with self.subTest(mode=mode, language=language):
                    window._switch_app_mode(mode)
                    if mode == "prefire":
                        vote.targets_combo.setCurrentIndex(0)
                        vote.set_schedule(1278.1)
                    if mode == "antifreeze":
                        chat.legacy_checks_toggle.setChecked(True)
                        chat.reply_input.setText("MAF")
                        chat._excluded = names
                        chat._show_exclusions()
                        chat.set_check_running(True)
                        chat.set_check_status("Watching for checks")
                        chat.set_running(True)
                        chat.set_status("Message sent.")
                    if mode == "livelog":
                        feed.present(LiveLogView((), log.game_id, build_live_log(log), "ready"))
                        feed.important_only.setChecked(True)
                        feed._show_unread(123)
                    self.verify_bounds(window, 420, 596)
                    for control in controls:
                        self.assertTrue(control.isVisibleTo(window), type(control).__name__)
                        x = control.mapTo(window, QPoint()).x()
                        self.assertGreaterEqual(x, 0)
                        self.assertLessEqual(x + control.width(), window.width(), type(control).__name__)
                        self.assertGreater(control.width(), 0)
                    if mode == "livelog":
                        self.assertGreaterEqual(feed.transcript.viewport().height(), 4 * feed.transcript.fontMetrics().height())
                        self.assertIn("я комиссар", feed.transcript.toPlainText())
                        self.assertTrue(feed.roster_scroll.isVisibleTo(window))

    def test_mode_picker_cards_reflow_and_keep_their_labels_visible(self):
        picker = self.window.mode_picker_page
        self.window._switch_app_mode(None)
        widths = (420, 460, 609, *range(610, 1480, 52))
        sizes = tuple((width, 360 + (width % 5) * 60) for width in widths)
        for language, size in product(("en", "ru"), sizes):
            with self.subTest(language=language, size=size):
                self.window.language.select(language)
                self.window.resize(*size)
                self.verify_bounds(self.window, *size)
                first, second = list(picker.buttons.values())[:2]
                if size[0] < 610:
                    self.assertEqual(first.x(), second.x())
                    self.assertLess(first.y(), second.y())
                else:
                    self.assertEqual(first.y(), second.y())
                    self.assertLess(first.x(), second.x())
                for card in picker.buttons.values():
                    inset = card.title.mapTo(card, QPoint()).y()
                    self.assertIn(inset, range(7, 17))
                    self.assertGreaterEqual(card.height(), 54)
                    row = [other for other in picker.buttons.values()
                           if card.parentWidget() is other.parentWidget() and card.y() == other.y()]
                    required = max(other.title.heightForWidth(other.title.width())
                                   + other.description.heightForWidth(other.description.width()) + 18 for other in row)
                    self.assertLessEqual(card.height(), max(60, required + 3))
                    for label in (card.title, card.description):
                        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))

    def test_tall_windows_keep_analysis_cards_compact_after_resizes(self):
        picker = self.window.mode_picker_page
        self.window._switch_app_mode(None)
        widths = (420, 480, 609, 610, 615, 755, 980, 1120, 1440, 1920)
        heights = (720, 840, 480, 1050, 610)
        for lang, notice, width, height in product(("en", "ru"), (None, "antifreeze"), widths, heights):
            with self.subTest(lang=lang, notice=notice, width=width, height=height):
                self.window.language.select(lang)
                picker.set_transferred_mode(notice)
                self.window.resize(width, height)
                self.verify_bounds(self.window, width, height)
                for names in (("prefire", "antifreeze"), ("antiafk",), ("findfreeze", "calc"), ("livelog",)):
                    cards = [picker.buttons[name] for name in names]
                    for card in cards:
                        row = [other for other in cards if other.y() == card.y()]
                        required = max(other.layout().totalHeightForWidth(other.width()) for other in row)
                        self.assertLessEqual(card.height(), max(60, required + 3), card.accessibleName())
                        self.assertEqual(card.title.mapTo(card, QPoint()).y(), 8)
                        for label in (card.title, card.description):
                            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                bar = self.window.menuBar()
                corner = self.window.modes_button.parentWidget()
                buttons = (self.window.bell_button, self.window.language_button, self.window.modes_button, self.window.logout_button)
                for left, right in zip(buttons, buttons[1:]):
                    self.assertLess(left.geometry().right(), right.x())
                for button in buttons:
                    self.assertTrue(button.isVisibleTo(self.window))
                    self.assertTrue(corner.rect().contains(button.geometry()))
                self.assertLess(corner.geometry().right(), bar.width())
                overflow = bar.findChild(QToolButton, "qt_menubar_ext_button")
                extra_actions = overflow.menu().actions() if overflow is not None and overflow.isVisible() else ()
                for action in bar.actions():
                    if action not in extra_actions:
                        item = bar.actionGeometry(action)
                        self.assertFalse(item.isEmpty())
                        self.assertLess(item.right(), corner.x())

    def test_compact_windows_header_keeps_help_and_bell_visible(self):
        if self.app.platformName() != "windows":
            self.skipTest("Requires the native Windows menu metrics")
        window = self.window
        bar = window.menuBar()
        corner = window.bell_button.parentWidget()
        for language, mode, width, checked in product(
            ("ru", "en"), (None, *window.mode_actions), (420, 438, 523), (False, True),
        ):
            with self.subTest(language=language, mode=mode, width=width, checked=checked):
                window.language.select(language)
                window.resize(width, 420)
                window._switch_app_mode(mode)
                window.bell_button.setChecked(checked)
                self.verify_bounds(window, width, 420)
                overflow = bar.findChild(QToolButton, "qt_menubar_ext_button")
                self.assertFalse(overflow is not None and overflow.isVisible())
                self.assertGreaterEqual(bar.actionGeometry(window.window_menu.menuAction()).left(), 4)
                for action in bar.actions():
                    rect = bar.actionGeometry(action)
                    self.assertFalse(rect.isEmpty(), action.text())
                    self.assertTrue(bar.rect().contains(rect), action.text())
                    self.assertLess(rect.right(), corner.x(), action.text())
                for button in (window.bell_button, window.language_button, window.modes_button, window.logout_button):
                    self.assertTrue(button.isVisibleTo(window))
                    self.assertTrue(corner.rect().contains(button.geometry()))

    def test_freeze_status_uses_the_available_width(self):
        window = self.window
        window.language.select("ru")
        window._switch_app_mode("findfreeze")
        page = window.find_freeze_page
        view = FreezeView("waiting")
        timeline = FreezeTimeline("101", (), (), view, "", view.assessment, False)
        for width, stale in product((420, 523, 980), (False, True)):
            with self.subTest(width=width, stale=stale):
                window.resize(width, 420)
                page.set_timeline(timeline, stale=stale)
                self.verify_bounds(window, width, 420)
                label = page.boss_status
                self.assertEqual(label.text(), "В логе ещё нет хода босса")
                text_width = label.fontMetrics().horizontalAdvance(label.text())
                required = text_width
                if stale:
                    extra = page.stale_label
                    required += label.parentWidget().layout().spacing() + extra.fontMetrics().horizontalAdvance(extra.text())
                if label.parentWidget().width() >= required:
                    self.assertGreaterEqual(label.contentsRect().width(), text_width)

    def test_freeze_window_does_not_move_when_ping_gains_a_digit(self):
        window = self.window
        window.language.select("ru")
        window._switch_app_mode("findfreeze")
        page = window.find_freeze_page
        view = FreezeView("uncertain")
        timeline = FreezeTimeline("4721309", (), (), view, "", view.assessment, False)
        page.set_timeline(timeline)
        for width in (420, 523, 620, 980):
            window.resize(width, 420)
            baseline = None
            for ping in (29, 129, 33, 999, 27, 1000, 31):
                with self.subTest(width=width, ping=ping):
                    page.set_presence_state({"in_game": True, "ping_ms": ping})
                    # A narrow header can queue further layout passes as the scrollbar appears.
                    self.app.processEvents(QEventLoop.AllEvents, 1000)
                    self.verify_bounds(window, width, 420)
                    geometry = (page.turn_picker.mapTo(page, QPoint()), page.scroll.viewport().size(),
                                page.copy_line.mapTo(page, QPoint()), page.in_game_label.size())
                    if baseline is None:
                        baseline = geometry
                    self.assertEqual(geometry, baseline)
                    self.assertIn(str(ping), page.in_game_label.text())

    def test_tables_scroll_only_when_rows_do_not_fit(self):
        window = self.window
        window.language.select("ru")
        names = tuple(f"Игрок {i}" for i in range(22))
        log = game(players=names)
        window.on_game_state({"in_game": True, "in_party": True, "party_id": log.game_id, "players": list(names)})
        for mode in ("calc", "prefire", "antiafk"):
            with self.subTest(mode=mode):
                wide_size = (980, 720) if mode == "calc" else (1280, 1152)
                window.resize(*wide_size)
                window._switch_app_mode(mode)
                page = window.stack.currentWidget()
                if mode == "calc":
                    page.present(CalcView(catalogue(listed(101)), log.game_id, calculate_day_lives(log), "ready"))
                    table = page.table
                elif mode == "prefire":
                    page.queue_targets = list(names[:12])
                    page.queue_actions = ["day"] * len(page.queue_targets)
                    page.refresh_targets_view()
                    table = page.queue_table
                else:
                    table = page.message_table
                    table.set_messages(names[:12])
                self.verify_bounds(window, *wide_size)
                self.assertEqual(table.verticalScrollBar().maximum(), 0)
                # Vote Assist contains independent reaction cards below the queue.
                # The form can scroll while the queue itself displays every row.
                if mode != "prefire":
                    for scroll in page.findChildren(QScrollArea):
                        self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
                window.resize(420, 360)
                self.verify_bounds(window, 420, 360)
                self.assertTrue(table.verticalScrollBar().maximum() or any(
                    area.verticalScrollBar().maximum() for area in page.findChildren(QScrollArea)
                ))

    def test_small_message_editor_and_guide_keep_controls_and_content_visible(self):
        self.window.language.select("ru")
        guide = HelpDialog(self.window, self.window.language)
        guide.set_selected_mode("calc")
        editor = AntiAfkMessagesEditorDialog("", ["Привет"], self.window, self.window.language)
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
