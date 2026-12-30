import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import requests

from test_log_parser import page, system

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import QThread, QTimer
from PyQt5.QtWidgets import QApplication

from core.client import MafiaClient
from core.finish_off import LogReceipt, TurnTracker
from core.freeze import build_freeze_timeline
from core.parser import LogPageParser
from core.workers import AntiAfkWorker, AntiFreezeWorker, FastVoteWorker, LogMonitorWorker
from ui.main_window import MainWindow


def finish_archive_refresh(worker, now):
    party, tries = worker._take_final(now)
    worker._finish_final(party, tries, worker.client.fetch_log_state(party), now)


def response(status, text):
    reply = requests.Response()
    reply.status_code = status
    reply.encoding = "utf-8"
    reply._content = text.encode("utf-8")
    reply._content_consumed = True
    return reply


def game_state(party_id="101"):
    return {"ok": True, "in_game": True, "in_party": bool(party_id), "party_id": party_id, "location": "Улица Ожидания", "players": [], "role": "", "options": [], "can_vote": False}


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.client = MafiaClient()
        self.addCleanup(self.client.close)
        self.client.session = Mock()
        self.client.presence_session = Mock()
        self.client.log_session = Mock()

    def test_cached_log_replays_inserted_past_events_after_finish(self):
        before = [
            system("58:40", "Наступила ночь. Ход босса."),
            system("58:45", "Ход комиссара."),
            system("58:54", "Ход мафии."),
            "Ход № 2.",
            system("59:00", "Наступил день."),
        ]
        after = before.copy()
        after.insert(1, system("58:44", '<span class="move move-maf">Босс Борис морозит Анна.</span>'))
        after.insert(3, system("58:53", '<span class="move move-kom">Комиссар Глеб проверил жителя Даша.</span>'))
        after.append(system("59:12", "Игра окончена. Мафия победила."))
        live = response(200, page(before))
        final = response(200, page(after, finished=True))
        self.client.log_session.get.side_effect = [live, live, final, final]
        with patch.object(LogPageParser, "parse", wraps=LogPageParser.parse) as parse:
            first = self.client.fetch_log_state("101")
            second = self.client.fetch_log_state("101")
            third = self.client.fetch_log_state("101")
            fourth = self.client.fetch_log_state("101")
        self.assertIs(first["log"], second["log"])
        self.assertIs(first["freeze_timeline"], second["freeze_timeline"])
        self.assertIs(third["log"], fourth["log"])
        self.assertIs(third["freeze_timeline"], fourth["freeze_timeline"])
        self.assertEqual(parse.call_count, 2)
        self.assertFalse(first["freeze"].confirmed)
        self.assertTrue(third["is_over"])
        self.assertEqual(third["freeze"].confirmed[0].name, "Анна")
        self.assertEqual(third["freeze_timeline"].turns[-1].view.assessment.confirmed[0].name, "Анна")
        self.assertEqual([e.kind for e in third["log"].events[3:7]], ["freeze", "phase", "check", "phase"])
        self.client.session.get.assert_not_called()

    def test_fetch_log_rejects_wrong_id_and_public_http_errors(self):
        self.client.log_session.get.side_effect = [response(403, "Cloud error"), response(200, page([], game_id=201))]
        self.assertFalse(self.client.fetch_log_state("101")["session_lost"])
        self.assertIn("ID", self.client.fetch_log_state("101")["error"])

    def test_current_log_can_share_the_cache_with_pending_finished_log(self):
        current = response(200, page([], game_id=202))
        final = response(200, page([], game_id=101, finished=True))
        self.client.log_session.get.side_effect = [current, final, current, final]
        with patch.object(LogPageParser, "parse", wraps=LogPageParser.parse) as parse:
            snapshots = [self.client.fetch_log_state(party)["log"] for party in ("202", "101", "202", "101")]
        self.assertIs(snapshots[0], snapshots[2])
        self.assertIs(snapshots[1], snapshots[3])
        self.assertEqual(parse.call_count, 2)

    def test_partial_html_and_stale_active_html_do_not_replace_complete_logs(self):
        live = response(200, page([]))
        final = response(200, page([system("59:12", "Игра окончена. Мафия победила.")], finished=True))
        start = response(200, live.text.replace('id="log_chat"', 'id="log_short"'))
        partial = response(200, final.text.replace('id="log_chat"', 'id="log_short"'))
        self.client.log_session.get.side_effect = [start, live, partial, live, final, live, final]

        self.assertFalse(self.client.fetch_log_state("101")["log"].complete)
        current = self.client.fetch_log_state("101")["log"]
        self.assertFalse(self.client.fetch_log_state("101")["ok"])
        self.assertIs(self.client.fetch_log_state("101")["log"], current)
        completed = self.client.fetch_log_state("101")["log"]
        self.assertFalse(self.client.fetch_log_state("101")["ok"])
        self.assertIs(self.client.fetch_log_state("101")["log"], completed)

    def test_older_active_log_cannot_restore_an_excluded_freeze_candidate(self):
        rows = ["Ход 1", system("58:05", "Наступил день."), system("58:40", "Ход босса."),
                system("58:48", "Ход мафии."), "Ход 2", system("59:00", "Наступил день.")]
        latest = [*rows, system("59:05", "Анна что-то шепнула Вера."), "59:05 [Борис] здесь"]
        older = [*rows, latest[-2]]
        self.client.log_session.get.side_effect = [response(200, page(history)) for history in (latest, older, latest)]

        first = self.client.fetch_log_state("101")
        self.assertNotIn("Борис", {player.name for player in first["freeze"].possible})
        self.assertEqual(self.client.fetch_log_state("101")["error_kind"], "older_log")
        current = self.client.fetch_log_state("101")
        self.assertIs(current["freeze_timeline"], first["freeze_timeline"])

    def test_day_announcement_and_heading_can_arrive_between_existing_chat_rows(self):
        heading = "Ход № 1."
        announcement = system("59:00", "День начался.")
        chat = "59:00 [Анна] здесь"
        for party, first_row in (("101", heading), ("202", announcement)):
            with self.subTest(first_row=first_row):
                tracker = TurnTracker()
                history = ([], [first_row, chat], [heading, announcement, chat])
                self.client.log_session.get.side_effect = [
                    response(200, page(rows, game_id=party)) for rows in history
                ]
                timings, samples = [], []
                for _ in history:
                    result = self.client.fetch_log_state(party)
                    self.assertTrue(result["ok"], result.get("error"))
                    samples.append(result["receipt"].sampled_at)
                    timings.append(tracker.observe(result["log"], result["receipt"], 200))
                self.assertEqual(timings[1].observed_live, first_row == announcement)
                self.assertTrue(timings[2].observed_live)
                opening_poll = 1 if first_row == announcement else 2
                self.assertEqual(timings[2].started_at, (samples[opening_poll - 1] + samples[opening_poll]) / 2)

    def test_same_second_chat_cannot_replace_a_day_announcement_or_warning(self):
        day = ["Ход № 1.", system("59:00", "Наступил день.")]
        closed = [*day, system("59:50", "Внимание! Сейчас будет следующий ход.")]
        for party, rows, clock in (("101", day, "59:00"), ("202", closed, "59:50")):
            with self.subTest(clock=clock):
                missing = [*rows[:-1], f"{clock} [Анна] здесь", f"{clock} [Борис] тут"]
                self.client.log_session.get.side_effect = [
                    response(200, page(history, game_id=party)) for history in (rows, missing, rows)
                ]
                current = self.client.fetch_log_state(party)
                self.assertEqual(self.client.fetch_log_state(party).get("error_kind"), "older_log")
                self.assertIs(self.client.fetch_log_state(party)["log"], current["log"])

    def test_older_clock_is_stale_even_when_its_page_has_more_rows(self):
        rows = ["Ход № 1.", system("58:05", "Наступил день."), system("58:40", "Ход босса."),
                system("58:48", "Ход мафии.")]
        current = [*rows, "59:05 [Борис] здесь"]
        older = [*rows, "59:03 [Анна] здесь", "59:04 [Даша] здесь"]
        advanced = [*current, "59:06 [Вера] тут"]
        self.client.log_session.get.side_effect = [response(200, page(history)) for history in (current, older, advanced)]

        first = self.client.fetch_log_state("101")
        self.assertNotIn("Борис", {player.name for player in first["freeze"].possible})
        self.assertEqual(self.client.fetch_log_state("101").get("error_kind"), "older_log")
        latest = self.client.fetch_log_state("101")
        self.assertEqual([player.name for player in latest["freeze"].possible], ["Анна", "Глеб", "Даша", "Егор"])

    def test_returning_a_different_page_at_the_same_clock_does_not_restore_a_candidate(self):
        rows = ["Ход № 1.", system("58:05", "Наступил день."), system("58:40", "Ход босса."),
                system("58:48", "Ход мафии.")]
        current = [*rows, "58:48 [Борис] здесь"]
        older = [*rows[:-1], "58:48 [Борис] здесь", rows[-1], "58:48 [Даша] здесь"]
        expanded = [*current, "58:48 [Даша] здесь"]
        self.client.log_session.get.side_effect = [response(200, page(history)) for history in (current, older, expanded)]

        first = self.client.fetch_log_state("101")
        self.assertNotIn("Борис", {player.name for player in first["freeze"].possible})
        self.assertEqual(self.client.fetch_log_state("101").get("error_kind"), "older_log")
        latest = self.client.fetch_log_state("101")
        self.assertEqual([player.name for player in latest["freeze"].possible], ["Анна", "Вера", "Глеб", "Егор"])

    def test_presence_checks_auth_and_rejects_bad_shape(self):
        self.client.presence_session.get.side_effect = [response(503, "down"), response(200, '{"error":"server"}'), response(200, "<input name='login'><input name='pass'>")]
        with patch("core.http_policy.time.monotonic", return_value=100.0) as clock:
            self.assertFalse(self.client.fetch_presence_state()["session_lost"])
            self.assertEqual(self.client.fetch_presence_state()["error_kind"], "backoff")
            self.assertEqual(self.client.presence_session.get.call_count, 1)
            clock.return_value += 0.5
            self.assertFalse(self.client.fetch_presence_state()["ok"])
            self.assertTrue(self.client.fetch_presence_state()["session_lost"])

    def test_action_guard_prevents_cross_party_and_cancelled_post(self):
        self.client.presence_session.get.return_value = response(200, '{"n":101,"ul":"test","u":[]}')
        self.assertTrue(self.client.fetch_presence_state()["ok"])
        self.assertFalse(self.client.send_vote("201", "7")["ok"])
        self.assertFalse(self.client.send_chat_message("x", "101", lambda: False)["ok"])
        self.client.session.post.assert_not_called()
        self.client.session.post.side_effect = requests.ReadTimeout()
        self.assertTrue(self.client.send_vote("101", "7")["uncertain"])
        self.assertEqual(self.client.session.post.call_count, 1)

    def test_expired_deadline_cancels_even_when_the_connection_is_idle(self):
        self.client.presence_session.get.return_value = response(200, '{"n":101,"u":[]}')
        self.client.fetch_presence_state()
        with patch("core.client.time.monotonic", return_value=10.0) as clock:
            def slow_guard():
                clock.return_value = 11.0
                return True

            self.assertEqual(self.client.send_vote("101", "7", deadline=9)["error"], "vote cancelled")
            self.assertEqual(self.client.send_vote("101", "7", slow_guard, deadline=10.5)["error"], "vote cancelled")
        self.client.session.post.assert_not_called()

    def test_signin_rejects_unavailable_server(self):
        self.client.session.get.return_value = response(200, "login")
        self.client.presence_session.get.return_value = response(503, "unavailable")
        self.client.session.post.return_value = response(200, "")
        self.assertFalse(self.client.signin("test", "fake")["ok"])


class WorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def make_window(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        paths = patch("core.paths.get_app_data_dir", return_value=Path(workspace.name))
        paths.start()
        self.addCleanup(paths.stop)
        return MainWindow()

    def process_until(self, condition, timeout=1):
        limit = time.monotonic() + timeout
        while not condition() and time.monotonic() < limit:
            self.app.processEvents()
            time.sleep(0.001)
        self.assertTrue(condition())

    def test_inactive_chat_workers_wait_for_an_event_and_send_on_start(self):
        for worker_type, args in ((AntiAfkWorker, (["hello"], 60, "101")), (AntiFreezeWorker, ("hello", 1000, "101"))):
            with self.subTest(worker=worker_type.__name__):
                client = Mock()
                sent = threading.Event()
                client.send_chat_message.side_effect = lambda *args: (sent.set() or {"ok": True})
                worker = worker_type(client)
                original = worker._wake_event.wait
                waiting = threading.Event()

                def wait(timeout=None):
                    waiting.set()
                    return original(timeout)

                with patch.object(worker._wake_event, "wait", side_effect=wait) as observed:
                    worker.start()
                    try:
                        self.assertTrue(waiting.wait(1))
                        observed.assert_called_once_with()
                        worker.start_sending(*args)
                        self.assertTrue(sent.wait(1))
                        client.send_chat_message.assert_called_once()
                    finally:
                        worker.stop_thread()
                        self.assertTrue(worker.wait(1000))

    def test_prefire_does_not_resend_an_uncertain_vote(self):
        client = Mock()
        client.fetch_vote_state.return_value = {"ok": True, "in_game": True, "game_id": "101", "can_vote": True, "options": [{"name": "Анна", "value": "2"}]}
        client.send_vote.return_value = {"ok": False, "uncertain": True, "error": "timeout"}
        worker = FastVoteWorker(client)
        worker.start_voting("B", ["Анна"], "101")
        worker.start()
        try:
            limit = time.monotonic() + 1
            while worker.current_state()["vote_active"] and time.monotonic() < limit:
                self.app.processEvents()
                time.sleep(0.002)
            self.assertFalse(worker.current_state()["vote_active"])
            self.assertEqual(client.send_vote.call_count, 1)
        finally:
            worker.stop_thread()
            self.assertTrue(worker.wait(1000))

    def test_monitor_retains_same_party_state_when_log_fetch_fails(self):
        client = Mock()
        snap = LogPageParser.parse(page([]))
        log = {"ok": True, "is_over": False, "log": snap, "freeze": None, "players": list(snap.players)}
        client.fetch_log_state.side_effect = [log, {"ok": False, "error": "down"}, {"ok": False, "error": "down"}]
        worker = LogMonitorWorker(client)
        first = worker._party_state(game_state(), 0)
        self.assertIs(first["log"], snap)
        stale = worker._party_state(game_state(), 1)
        self.assertTrue(stale["stale"])
        self.assertIs(stale["log"], snap)
        other = worker._party_state(game_state("202"), 2)
        self.assertNotIn("log", other)
        self.assertEqual(other["players"], [])

    def test_monitor_fetches_finished_log_after_presence_moves_on(self):
        client = Mock()
        snap = LogPageParser.parse(page([]))
        archive = LogPageParser.parse(page([system("59:15", "Игра окончена. Мафия победила.")], finished=True))
        client.fetch_log_state.side_effect = [
            {"ok": True, "is_over": False, "log": snap, "freeze": None, "players": list(snap.players)},
            {"ok": True, "is_over": True, "log": archive, "freeze": None, "players": list(snap.players)},
        ]
        worker = LogMonitorWorker(client)
        completed = []
        worker.log_finalized.connect(completed.append)
        worker._party_state(game_state(), 0)
        lobby = worker._party_state(game_state(""), 1)
        finish_archive_refresh(worker, 1)
        self.assertEqual(completed, [archive])
        self.assertNotIn("log", lobby)

    def test_log_retry_respects_both_refresh_interval_and_server_pause(self):
        client = Mock()
        client.fetch_log_state.side_effect = [
            {"ok": False, "error_kind": "backoff", "retry_after": pause} for pause in (1, 3, 0)
        ]
        worker = LogMonitorWorker(client, 5000)
        with patch("core.workers.time.monotonic", return_value=10):
            worker._party_state(game_state(), 10)
            worker._party_state(game_state(), 12)
            self.assertEqual(client.fetch_log_state.call_count, 1)
            worker._party_state(game_state(), 15)
            worker.set_interval_ms(100)
            worker._party_state(game_state(), 17)
            self.assertEqual(client.fetch_log_state.call_count, 2)
            worker._party_state(game_state(), 18)
            self.assertEqual(client.fetch_log_state.call_count, 3)

    def test_cached_final_does_not_discard_live_timings_or_end_archive_refresh(self):
        worker = LogMonitorWorker(Mock())
        worker._turn_closures = Mock()
        completed = []
        worker.log_finalized.connect(completed.append)
        archive = LogPageParser.parse(page([], finished=True))
        final = {"ok": True, "is_over": True, "log": archive}
        worker._finish_final("101", 0, dict(final, receipt=LogReceipt(1, 20, cached=True)), 1)
        self.assertFalse(completed)
        worker._turn_closures.record.assert_not_called()
        self.assertIsNone(worker._take_final(1.5))
        party, tries = worker._take_final(2)
        worker._finish_final(party, tries, dict(final, receipt=LogReceipt(2, 20)), 2)
        self.assertEqual(completed, [archive])
        worker._turn_closures.record.assert_called_once_with(archive, None)

    def test_corrected_final_remains_current_while_presence_still_reports_finished_party(self):
        client = Mock()
        rows = [system("59:15", "Игра окончена. Мафия победила.")]
        previews = [
            LogPageParser.parse(page(rows, finished=True)),
            LogPageParser.parse(page(["59:14 [Анна] здесь", *rows], finished=True)),
        ]
        client.fetch_log_state.side_effect = [
            {"ok": True, "is_over": True, "log": log, "freeze": None, "players": list(log.players)} for log in previews
        ]
        worker = LogMonitorWorker(client)
        self.assertIs(worker._party_state(game_state(), 0)["log"], previews[0])
        finish_archive_refresh(worker, 1)
        state = worker._party_state(game_state(), 2)
        self.assertIs(state["log"], previews[1])
        self.assertFalse(state["in_party"])
        self.assertEqual(state["party_id"], "")

    def test_window_keeps_a_busy_worker_until_finished(self):
        class BusyWorker(QThread):
            def __init__(self, client):
                super().__init__()
                self.client = client
                self.release = threading.Event()

            def run(self):
                self.release.wait(2)

            def stop_thread(self):
                pass

        window = self.make_window()
        self.assertEqual(window.session_page.interval_spin.value(), 200)
        self.assertEqual(window.anti_afk_page.interval_spin.singleStep(), 20)
        worker = BusyWorker(window.client)
        window._start_worker("fast_worker", worker, ())
        window.show()
        try:
            self.assertFalse(window.close())
            self.assertIn(worker, window._retired_workers)
        finally:
            worker.release.set()
            worker.wait(1000)
            self.process_until(lambda: not window.isVisible())
        self.assertFalse(window._retired_workers)
        self.assertFalse(window._closing_clients)

    def test_window_remains_responsive_while_session_cleanup_is_blocked(self):
        window = self.make_window()
        window.show()
        started = threading.Event()
        release = threading.Event()
        ticks = []
        original = window.client.close

        def slow_close():
            started.set()
            release.wait(2)
            original()

        with patch.object(window.client, "close", side_effect=slow_close) as close:
            try:
                self.assertFalse(window.close())
                self.assertTrue(started.wait(1))
                QTimer.singleShot(0, lambda: ticks.append(True))
                self.process_until(lambda: bool(ticks))
                self.assertTrue(window.isVisible())
            finally:
                release.set()
                self.process_until(lambda: not window.isVisible())
            close.assert_called_once()

    def test_window_opens_find_freeze_and_drops_old_candidates_on_party_change(self):
        window = self.make_window()
        snapshot = LogPageParser.parse(page([
            system("58:50", "Наступила ночь. Ход босса."),
            system("58:52", "Босс Борис морозит Анна."),
            system("58:54", "Ход мафии."),
            "Ход № 2.",
            system("59:30", "Наступил день."),
        ]))
        try:
            window._set_session_shell(True)
            window.on_game_state(dict(game_state(), freeze_timeline=build_freeze_timeline(snapshot), stale=True))
            window.find_freeze_action.trigger()
            mode = window.find_freeze_page
            self.assertIs(window.stack.currentWidget(), mode)
            self.assertFalse(mode.stale_label.isHidden())
            tr = window.language.text
            self.assertEqual(mode.copy_line.text(), f"{tr('Last known state')}. {tr('Confirmed freeze')}: [Анна]")
            window.on_game_state(game_state("202"))
            self.assertEqual(mode.boss_status.text(), window.language.text("Waiting for game log"))
            self.assertFalse(mode.copy_button.isEnabled())
        finally:
            window.close()
            self.process_until(lambda: window._final_client_close_started and not window._closing_clients)
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
