from contextlib import ExitStack
from dataclasses import replace
from itertools import product
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from core.freeze import build_freeze_timeline
from core.log_parser import LogPageParser
from core.workers import AntiFreezeWorker, CalcWorker, LogMonitorWorker
from test_calc import catalogue, game, hit, listed
from test_log_integration import response
from test_log_parser import page, system
from ui.language import MODE_NAMES
from ui.main_window import MainWindow
from ui.party_sound import PartyStartSound


SQUARE = "Игровая площадь"
CROSSES = "Улица Крещения"
WAITING = "Улица Ожидания"
TWILIGHT = "Сумеречный переулок"
JUSTICE = "Улица Правосудия"
SUN = "Улица Восходящего солнца"


def log_state(log):
    timeline = build_freeze_timeline(log)
    return {"ok": True, "log": log, "players": list(log.players), "is_over": log.is_over,
            "freeze": timeline.assessment, "freeze_timeline": timeline}


class PartyLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        data_dir = Path(contexts.enter_context(TemporaryDirectory()))
        contexts.enter_context(patch("ui.party_sound.get_user_data_path", side_effect=lambda name: data_dir / name))
        contexts.enter_context(patch("core.workers.TurnClosureLog"))
        with patch.object(MainWindow, "_ensure_user_json_defaults"), patch.object(MainWindow, "_load_auth"):
            self.window = MainWindow()
        self.window.client.session = Mock()
        self.window.client.presence_session = Mock()
        self.window.client.session.post.return_value = response(200, "")
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.stack.fade_in = lambda: None
        self.window._set_session_shell(True)
        self.window._switch_app_mode(None)
        self.window.language.select("en")
        self.window.show()
        self.client = self.window.client
        self.monitor = LogMonitorWorker(self.client)
        self.monitor.game_state.connect(self.window._publish_game_state)
        self.monitor.log_finalized.connect(self.window._publish_final)
        self.sound = contexts.enter_context(patch.object(self.window._party_start_sound, "play"))
        self.addCleanup(self.client.close)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)

    def set_payload(self, n, street):
        self.client.presence_session.get.return_value = response(200, json.dumps({"n": n, "ul": SQUARE, "ul_or": street}))

    def presence(self, n, street=SQUARE):
        self.set_payload(n, street)
        state = self.client.fetch_presence_state()
        self.assertTrue(state["ok"], state)
        return self.client.game_state_from_presence(state, {})

    def publish(self, n, street=SQUARE):
        self.monitor._publish_presence(self.presence(n, street))

    def publish_chat_phase(self, party, street, *, boss=False):
        rows = ["Ход № 1.", system("00:01", "Наступил день.")]
        if boss:
            rows.append(system("00:02", "Наступила ночь. Ход босса."))
        state = self.presence(party, street)
        state.update(role="Честный", game_id=str(party), log=LogPageParser.parse(page(rows, game_id=party)))
        self.window.on_game_state(state)

    def wait_for(self, condition, timeout=2):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(5)
        self.assertTrue(condition())

    def test_bell_across_105_mode_street_and_entry_sequences(self):
        cases = product((None, *MODE_NAMES), (CROSSES, WAITING, TWILIGHT, JUSTICE, SUN), ("square", "exit", "missed_square"))
        for index, (mode, street, entry) in enumerate(cases, 1):
            with self.subTest(mode=mode, street=street, entry=entry):
                self.window.bell_action.setChecked(False)
                self.window._has_party_presence = False
                self.window._seen_parties.clear()
                self.sound.reset_mock()
                self.window._switch_app_mode(mode)
                old, new = index * 10, index * 10 + 1
                self.publish(0 if entry == "square" else old, WAITING)
                self.window.bell_button.click()
                self.publish(0 if entry != "missed_square" else old, WAITING)
                self.sound.assert_not_called()
                self.publish(new, street)
                self.sound.assert_called_once_with()
                self.publish(str(new).zfill(8), street)
                state = self.presence(new, street)
                self.window._publish_game_state(dict(state, role="Комиссар", can_vote=True))
                self.window._publish_game_state(dict(state, stale=True, ping_ms=None))
                self.publish(0, CROSSES)
                self.publish(new, street)
                self.sound.assert_called_once_with()
                self.assertEqual(self.window.app_mode, mode)

    def test_bell_ignores_initial_party_muted_starts_log_events_and_public_views(self):
        window = self.window
        self.assertFalse(window.bell_button.isChecked())
        window.bell_button.click()
        active = self.presence(101, TWILIGHT)
        self.monitor._publish_presence(active)
        for line in ("Честный Анна убита.", "Честный Анна отправлен в тюрьму.", "Босс Борис морозит Анна."):
            log = LogPageParser.parse(page([system("58:25", line)]))
            self.window._publish_game_state(dict(active, log=log))
            self.assertEqual(self.window.last_game_state["party_id"], "101")
        final = game(game_id="101", finished=True)
        self.window._publish_game_state(dict(active, party_id="", in_party=False, log=final))
        self.window._publish_final(final, build_freeze_timeline(final))
        window._switch_app_mode("calc")
        window._select_calc_party("9999")
        self.publish(101, TWILIGHT)
        self.publish(0)
        window.bell_button.click()
        self.publish(102, CROSSES)
        window.bell_button.click()
        self.publish(102, CROSSES)
        self.sound.assert_not_called()
        self.publish(0)
        self.publish(103, JUSTICE)
        self.sound.assert_called_once_with()

    def test_shared_bell_stays_muted_at_sign_in_and_rings_once_for_two_windows(self):
        window = self.window
        child = window._open_mode_window()
        self.addCleanup(child.close)
        self.assertFalse(child.bell_button.isChecked())
        self.publish(0)
        child.bell_button.click()
        self.assertTrue(window.bell_button.isChecked())
        self.publish(103, TWILIGHT)
        self.sound.assert_called_once_with()
        window.on_logout()
        self.addCleanup(window.client.close)
        self.assertFalse(window.bell_button.isChecked())
        self.assertFalse(child.bell_button.isChecked())
        self.assertFalse(child.bell_button.isVisible())
        self.wait_for(lambda: not window._closing_clients)

    def test_cached_and_malformed_presence_cannot_start_or_end_a_party(self):
        self.publish(0)
        self.window.bell_button.click()
        for payload, cached in (({"n": 201}, True), ({"n": "not a party", "ul": SQUARE}, False),
                                ({"n": True, "ul": SQUARE}, False), ({"u": []}, False)):
            with self.subTest(payload=payload, cached=cached):
                reply = response(200, json.dumps(payload))
                if cached:
                    reply.headers["Age"] = "15"
                self.client.presence_session.get.return_value = reply
                self.assertFalse(self.client.fetch_presence_state()["ok"])
                self.assertEqual(self.window.last_game_state["party_id"], "")
                self.sound.assert_not_called()
        self.publish(201, TWILIGHT)
        self.sound.assert_called_once_with()

    def test_quick_square_and_new_party_publish_while_old_log_is_blocked(self):
        old_log = log_state(game(game_id="101"))
        new_log = log_state(game(game_id="103"))
        fetching = threading.Event()
        release = threading.Event()

        def fetch_log(party):
            if party == "101":
                fetching.set()
                release.wait(5)
                return old_log
            return new_log

        self.client.fetch_log_state = Mock(side_effect=fetch_log)
        self.client.fetch_vote_state = Mock(return_value={"ok": True, "game_id": "", "options": []})
        archive = self.client.calc_reader = Mock()
        archive.return_value.fetch_log_state.return_value = {"ok": False, "error_kind": "backoff"}
        archive.return_value.fetch_current_parties.return_value = {"ok": True, "parties": ()}
        self.window._switch_app_mode("findfreeze")
        self.window.on_interval_changed(40)
        self.set_payload(101, TWILIGHT)
        self.window.start_workers()
        try:
            self.wait_for(lambda: fetching.is_set() and self.window.last_game_state["party_id"] == "101")
            self.window.bell_button.click()
            self.set_payload(0, SQUARE)
            self.wait_for(lambda: not self.window.last_game_state["party_id"])
            self.set_payload(103, TWILIGHT)
            self.wait_for(lambda: self.window.last_game_state["party_id"] == "103")
            self.sound.assert_called_once_with()
            self.assertEqual(self.window.find_freeze_page.boss_status.text(), "Waiting for game log")
            release.set()
            self.wait_for(lambda: self.window.find_freeze_page.timeline is new_log["freeze_timeline"])
            self.assertEqual(self.window.find_freeze_page.party_id, "103")
            self.sound.assert_called_once_with()
        finally:
            release.set()
            self.window.stop_workers()
            self.wait_for(lambda: not self.window._retired_workers)

    def test_antifreeze_is_armed_on_square_and_waits_for_each_boss_turn(self):
        window = self.window
        worker = window.anti_freeze_worker = AntiFreezeWorker(self.client)
        worker.active_changed.connect(window.on_anti_freeze_active_changed)
        worker.message_sent.connect(window.on_anti_freeze_message_sent)
        self.publish(0)
        window._switch_app_mode("antifreeze")
        worker.start()
        try:
            with patch.object(self.client, "send_chat_message", wraps=self.client.send_chat_message) as send:
                window.on_anti_freeze_start_requested({"message": "Hello", "send_interval_ms": 1000})
                QTest.qWait(40)
                send.assert_not_called()
                self.assertTrue(window.anti_freeze_active)
                self.assertEqual(window.anti_freeze_page.status_label.text(), "Waiting for the next party.")
                for posted, (party, street) in enumerate(((101, TWILIGHT), (102, CROSSES), (103, SUN)), 1):
                    with self.subTest(party=party):
                        self.publish(party, street)
                        self.publish_chat_phase(party, street)
                        self.assertEqual(send.call_count, posted - 1)
                        self.publish_chat_phase(party, street, boss=True)
                        self.wait_for(lambda: self.client.session.post.call_count == posted)
                        self.assertEqual(send.call_args.args[:2], ("Hello", str(party)))
                        self.publish(0, WAITING)
                        self.assertIsNotNone(worker._session)
                        self.assertFalse(worker._state.get("party_id"))
                        self.assertEqual(window.anti_freeze_page.status_label.text(), "Waiting for the next party.")
                self.assertEqual(self.client.session.post.call_count, 3)
                window.on_stop_requested()
                self.publish(104, TWILIGHT)
                QTest.qWait(40)
                self.assertEqual(self.client.session.post.call_count, 3)
        finally:
            worker.stop_thread()
            self.assertTrue(worker.wait(2000))

    def test_antifreeze_discards_a_delayed_send_result_from_the_party_we_left(self):
        sending = threading.Event()
        release = threading.Event()
        posted = []

        def delayed_send(message, party, can_send):
            if party == "101":
                sending.set()
                release.wait(5)
                return {"ok": False, "uncertain": True}
            if can_send():
                posted.append((message, party))
            return {"ok": True}

        self.client.send_chat_message = Mock(side_effect=delayed_send)
        window = self.window
        worker = window.anti_freeze_worker = AntiFreezeWorker(self.client)
        worker.active_changed.connect(window.on_anti_freeze_active_changed)
        self.publish(101, TWILIGHT)
        self.publish_chat_phase(101, TWILIGHT)
        window._switch_app_mode("antifreeze")
        worker.start()
        try:
            window.on_anti_freeze_start_requested({"message": "Hello", "send_interval_ms": 1000})
            self.publish_chat_phase(101, TWILIGHT, boss=True)
            self.wait_for(sending.is_set)
            self.publish(0)
            self.publish(102, CROSSES)
            self.publish_chat_phase(102, CROSSES)
            self.publish_chat_phase(102, CROSSES, boss=True)
            release.set()
            self.wait_for(lambda: bool(posted))
            self.assertEqual(posted, [("Hello", "102")])
            self.assertTrue(window.anti_freeze_active)
        finally:
            release.set()
            worker.stop_thread()
            self.assertTrue(worker.wait(2000))

    def test_calc_keeps_overview_outside_twilight_and_picks_the_next_own_twilight(self):
        a = game(hit("Лера", 7), game_id="101")
        crosses = game(game_id="102", street=CROSSES)
        b = game(hit("Лера", 4), game_id="103")
        public = Mock()
        public.fetch_display_name.return_value = {"ok": True, "nickname": "Паспорт"}
        public.fetch_current_parties.return_value = {"ok": True, "parties": catalogue(listed(101, "Паспорт"), listed(104, "Паспорт"))}
        public.fetch_log_state.return_value = log_state(a)
        self.client.fetch_log_state = Mock(side_effect=lambda party: log_state({"101": a, "102": crosses, "103": b}[party]))
        calc = self.window.calc_worker = CalcWorker(public, public)
        calc.view_changed.connect(self.window._publish_calc_state)
        self.window._switch_app_mode("calc")
        calc_page = self.window.calc_page

        def advance(party, street, at):
            state = self.presence(party, street)
            self.monitor._publish_presence(state)
            self.monitor._publish(self.monitor._party_state(self.monitor._presence, at))
            calc._poll(at)

        advance(101, TWILIGHT, 0)
        generation, view = calc._published[0]
        self.assertEqual((calc_page.party_picker.currentData(), calc_page.model.players[0].hp), ("101", 13))
        advance(0, SQUARE, 1)
        public.fetch_log_state.assert_called_with("101")
        advance(102, CROSSES, 2)
        self.assertEqual((self.window.last_game_state["party_id"], calc_page.party_picker.currentData()), ("102", "101"))
        advance(0, WAITING, 3)
        advance(103, TWILIGHT, 4)
        self.window.on_calc_state(generation, view)
        self.window._publish_final(replace(a, state="finished"), None)
        calc._poll(5)
        self.assertEqual((calc_page.party_picker.currentData(), calc_page.model.players[0].hp), ("103", 16))
        self.assertIs(self.window.stack.currentWidget(), calc_page)

    def test_findfreeze_starts_over_on_crosses_and_then_on_twilight(self):
        self.window._switch_app_mode("findfreeze")
        display = self.window.find_freeze_page
        boss_turn = system("58:40", "Наступила ночь. Ход босса.")
        logs = {
            "101": LogPageParser.parse(page([boss_turn], street=TWILIGHT)),
            "102": LogPageParser.parse(page([], game_id=102, street=CROSSES, roles=None)),
            "103": LogPageParser.parse(page([boss_turn], game_id=103, street=TWILIGHT)),
        }
        self.client.fetch_log_state = Mock(side_effect=lambda party: log_state(logs[party]))
        transitions = (
            (101, TWILIGHT, "Boss’s turn"),
            (0, SQUARE, "Boss’s turn"),
            (102, CROSSES, "No boss in this party"),
            (0, WAITING, "No boss in this party"),
            (103, TWILIGHT, "Boss’s turn"),
        )
        for index, (party, street, expected) in enumerate(transitions):
            self.publish(party, street)
            self.monitor._publish(self.monitor._party_state(self.monitor._presence, index))
            self.assertEqual(display.boss_status.text(), expected)
            self.assertEqual(display._stale, not bool(party))
            self.assertIs(self.window.stack.currentWidget(), display)


class PartySoundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_creates_default_uses_replacement_and_recreates_a_removed_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "party-start.mp3"
            with patch("ui.party_sound.get_user_data_path", return_value=path), patch("ui.party_sound.QMediaPlayer") as player:
                sound = PartyStartSound(None)
                bundled = sound._default_file.read_bytes()
                self.assertEqual(path.read_bytes(), bundled)
                self.assertTrue(bundled.startswith(b"ID3"))
                path.write_bytes(b"my MP3")
                sound = PartyStartSound(None)
                sound.play()
                self.assertEqual(path.read_bytes(), b"my MP3")
                instance = player.return_value
                self.assertEqual(instance.setMedia.call_args.args[0].canonicalUrl().toLocalFile(), path.as_posix())
                self.assertEqual(bytes(instance.setMedia.call_args.args[1].data()), b"my MP3")
                instance.play.assert_called_once_with()
                instance.setVolume.assert_called_once_with(35)
                path.unlink()
                sound.play()
                self.assertEqual(path.read_bytes(), bundled)
                self.assertEqual(instance.play.call_count, 2)


class BossAvailabilityTests(unittest.TestCase):
    def test_standard_roles_and_constructor_override(self):
        for street, minimum in ((CROSSES, None), (WAITING, 12), (TWILIGHT, 12), (JUSTICE, 15), (SUN, 12)):
            for players in (7, 9, 11, 12, 14, 15, 21):
                with self.subTest(street=street, players=players):
                    names = tuple(f"Игрок {i}" for i in range(players))
                    log = LogPageParser.parse(page([], street=street, players=names, roles=None))
                    no_boss = minimum is None or players < minimum
                    self.assertEqual(build_freeze_timeline(log).current.status == "no_boss", no_boss)
        for roles, no_boss in ((None, False), ("мафия, комиссар", True), ("босс, мафия", False)):
            with self.subTest(roles=roles):
                log = LogPageParser.parse(page([], street=CROSSES, constructor=True, roles=roles))
                self.assertEqual(build_freeze_timeline(log).current.status == "no_boss", no_boss)
