from dataclasses import replace
from datetime import datetime, timedelta
from email.utils import formatdate
from itertools import product
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import requests

from test_log_integration import game_state, response
from test_log_parser import page, system

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from core.client import MafiaClient
from core.finish_off import DayTiming, DayTracker, LogReceipt, read_day_phase
from core.log_parser import LogPageParser, SERVER_ZONE
from core.workers import FinishOffWorker
from ui.finish_off_page import FinishOffPage
from ui.language import Language
from ui.main_window import MainWindow


WALL_START = datetime(2026, 7, 14, 13, 58, tzinfo=SERVER_ZONE).timestamp()
DAY_1 = ["Ход № 1.", system("00:00", "День начался.")]
CLOSE = system("01:00", "Внимание! Сейчас будет следующий ход.")
NIGHT = system("01:07", "Наступила ночь. Ход мафии.")
DAY_2 = ["Ход № 2.", system("02:00", "Наступил день.")]
VOTE_FORM = """
<form name="form1"><input type="hidden" name="id_game" value="101">
<table>
  <tr><td class="game_ramkat"><span>Анна</span></td></tr>
  <tr><td class="game_ramkab"><input type="radio" name="vote" value="7"></td></tr>
</table>
</form>
"""


def snapshot(rows):
    return LogPageParser.parse(page(rows))


def with_timing(timing, **fields):
    return dict(game_state(timing.party_id), day_timing=timing, ping_ms=42, log_ping_ms=20, **fields)


class DayTrackerTests(unittest.TestCase):
    def setUp(self):
        self.tracker = DayTracker()

    def observe(self, rows, wall_elapsed, received, rtt_ms=40):
        receipt = LogReceipt(received - rtt_ms / 2000, rtt_ms, received_at=received, wall_time=WALL_START + wall_elapsed)
        return self.tracker.observe(snapshot(rows), receipt, 200)

    def test_uses_first_announcement_and_ignores_later_night_results(self):
        self.assertEqual(self.observe([], 119.9, 10).phase.name, "before_day")
        marker = self.observe(DAY_1[:1], 120, 10.1)
        announced = self.observe(DAY_1, 120.2, 10.3)
        result_rows = [*DAY_1, system("00:00", "Итоги ночи. Мафия никого не убила.")]
        results = self.observe(result_rows, 120.4, 10.5)
        chat = self.observe([*result_rows, "00:00 [Анна] Всем привет"], 120.6, 10.7)
        self.assertFalse(marker.observed_live)
        self.assertTrue(marker.estimated)
        self.assertTrue(announced.observed_live)
        self.assertAlmostEqual(announced.started_at, 10.180)
        self.assertEqual(announced, results)
        self.assertEqual(chat, results)
        self.assertAlmostEqual(results.click_at(-1043, 40) - 10.5, 118.617)

    def test_numbered_heading_can_supply_an_approximate_time_without_the_announcement(self):
        rows = [*DAY_1, CLOSE, NIGHT, system("02:00", "Честный Борис убит мафией.")]
        night = self.observe(rows, 240, 70)
        self.assertEqual(night.phase.name, "night")
        day = self.observe([*rows, "Ход № 2."], 240.2, 70.2)
        self.assertEqual(day.phase.number, 2)
        self.assertIsNone(day.phase.opening_key)
        self.assertFalse(day.observed_live)
        self.assertTrue(day.estimated)
        self.assertAlmostEqual(day.started_at, 69.98, places=5)

    def test_announcement_can_precede_the_numbered_turn(self):
        self.observe([], 119.9, 10)
        first = self.observe(DAY_1[1:], 120, 10.1)
        second = self.observe([DAY_1[1], system("00:00", "Ход № 1.")], 120.2, 10.3)
        self.assertEqual(first.phase.number, second.phase.number)
        self.assertTrue(second.observed_live)
        self.assertAlmostEqual(second.started_at, 10.030)

    def test_joining_midday_estimates_start_across_hour_rollover(self):
        duration = system("58:01", "Внимание! Длительность хода в данной партии — 3 минуты.")
        day = self.observe([duration, *DAY_1], 221, 15)
        self.assertFalse(day.observed_live)
        self.assertEqual(day.duration_seconds, 180)
        self.assertTrue(day.estimated)
        self.assertEqual(day.default_offset_ms, -3000)
        self.assertAlmostEqual(day.click_at(day.default_offset_ms, 40) - 15, 75.960)
        self.assertAlmostEqual(day.click_at(1537, 40) - 15, 80.497)
        self.observe([duration, *DAY_1, CLOSE, NIGHT], 239.9, 34)
        next_day = self.observe([duration, *DAY_1, CLOSE, NIGHT, *DAY_2], 240.1, 34.2)
        self.assertTrue(next_day.observed_live)
        self.assertEqual(next_day.default_offset_ms, -2000)
        self.assertAlmostEqual(next_day.click_at(-2000, 40), 212.06)

    def test_joining_after_midnight_with_a_delayed_log_row(self):
        html = page([
            *DAY_1,
            "59:59 [Борис] Строка из предыдущего часа",
            system("00:01", "Итоги ночи. Мафия никого не убила."),
        ]).replace("2026-07-14 13:58:00", "2026-07-14 23:58:00")
        day = LogPageParser.parse(html)
        midnight = datetime(2026, 7, 15, tzinfo=SERVER_ZONE).timestamp()
        timing = self.tracker.observe(day, LogReceipt(100, 40, wall_time=midnight + 20), 200)
        self.assertFalse(timing.observed_live)
        self.assertTrue(timing.estimated)
        self.assertAlmostEqual(timing.click_at(-3000, 40), 196.98)

    def test_gap_and_old_snapshot_cannot_generate_a_new_live_start(self):
        self.observe([], 119.9, 10)
        self.tracker.mark_gap()
        day = self.observe(DAY_1, 124, 14)
        self.assertFalse(day.observed_live)
        self.assertAlmostEqual(day.started_at, 9.98)
        closed = self.observe([*DAY_1, CLOSE], 180, 70)
        self.assertEqual(closed.phase.name, "closed")
        self.assertEqual(self.observe(DAY_1, 180.2, 70.2), closed)

    def test_opening_message_repeated_after_an_older_snapshot_keeps_its_original_time(self):
        self.observe([], 119.9, 10)
        first = self.observe(DAY_1, 120, 10.1)
        self.observe(DAY_1[:1], 120.2, 10.3)
        restored = self.observe(DAY_1, 120.4, 10.5)
        self.assertEqual(first, restored)

    def test_partial_final_ends_the_day_but_a_cached_final_cannot_end_it(self):
        self.observe([], 119.9, 10)
        day = self.observe(DAY_1, 120, 10.1)
        final = LogPageParser.parse(page([*DAY_1, CLOSE], finished=True))
        incomplete = replace(final, complete=False)
        self.assertEqual(self.tracker.observe(final, LogReceipt(10.3, 70, cached=True), 200), day)
        ended = self.tracker.observe(incomplete, LogReceipt(10.4, 70), 200)
        self.assertEqual(ended.phase.name, "over")
        self.assertIsNone(ended.started_at)

    def test_auto_night_closure_and_chat_spoof(self):
        spoofed = snapshot(["59:59 <span class='chat_text'>[ОМОНОВЕЦ] День начался.</span>"])
        self.assertEqual(read_day_phase(spoofed).name, "before_day")
        closed = snapshot([*DAY_1, CLOSE])
        self.assertEqual(read_day_phase(closed).name, "closed")
        auto_night = snapshot([*DAY_1, CLOSE, "Ход № 2.", system("01:07", "Сферы влияния проснуться не успели.")])
        self.assertEqual(read_day_phase(auto_night).name, "night")

    def test_incomplete_cached_out_of_order_or_missed_opening_in_240_schedules(self):
        waiting, heading, opened = (snapshot(rows) for rows in ([], DAY_1[:1], DAY_1))
        night = snapshot([*DAY_1, CLOSE, NIGHT])
        next_day = snapshot([*DAY_1, CLOSE, NIGHT, *DAY_2])
        for case, interval, jitter, rtt in product(
            ("midday", "heading", "gap", "cached", "partial", "older"),
            (40, 100, 200, 320), (0.014, 0.057, 0.112, 0.241, 0.390), (0, 94.8),
        ):
            with self.subTest(case=case, interval=interval, jitter=jitter, rtt=rtt):
                tracker = DayTracker()
                if case != "midday":
                    tracker.observe(waiting, LogReceipt(20, rtt), interval)
                if case == "gap":
                    tracker.mark_gap()
                opening = heading if case == "heading" else opened
                stamp = 20 + (-jitter if case == "older" else jitter)
                if case == "partial":
                    opening = replace(opening, complete=False)
                timing = tracker.observe(opening, LogReceipt(stamp, rtt, cached=case == "cached"), interval)
                self.assertIsNone(timing.started_at)
                tracker.observe(night, LogReceipt(140.034, rtt), interval)
                following = tracker.observe(next_day, LogReceipt(140.191, rtt), interval)
                self.assertAlmostEqual(following.started_at, 140.1125)
                self.assertEqual(following.phase.number, 2)

    def test_missed_opening_uses_one_second_more_lead_in_240_clock_contexts(self):
        opened = snapshot(DAY_1)
        for duration, elapsed, rtt in product(
            (60, 120, 180, 240), (1.25, 3.125, 6.5, 10.75, 20.25, 30.875), (0, 2, 7, 13, 30, 43, 62, 89, 160, 286),
        ):
            with self.subTest(duration=duration, age=elapsed, rtt=rtt):
                tracker = DayTracker()
                log = replace(opened, duration_seconds=duration)
                timing = tracker.observe(log, LogReceipt(100, rtt, wall_time=WALL_START + 120 + elapsed), 200)
                self.assertTrue(timing.estimated)
                self.assertFalse(timing.observed_live)
                self.assertEqual(timing.started_at, 100 - elapsed)
                self.assertAlmostEqual(timing.click_at(-2000, rtt) - timing.click_at(timing.default_offset_ms, rtt), 1)
                unstable_date = LogReceipt(101, rtt + 200, wall_time=WALL_START + 120 + elapsed + 3)
                self.assertEqual(tracker.observe(log, unstable_date, 200), timing)
                self.assertFalse(tracker.turns.has_warnings(log.game_id))


class FinishOffPingTests(unittest.TestCase):
    def prepare(self, rtt, duration, offset, *, expected):
        log = snapshot(DAY_1)
        log = replace(log, duration_seconds=duration)
        day = DayTiming("101", read_day_phase(log), duration, 20.013)
        client = Mock()
        client.fetch_vote_state.return_value = {
            "ok": True, "game_id": "101", "can_vote": True, "options": [{"name": "Анна", "value": "7"}],
            "ping_ms": rtt, "request_at": 23.026, "revision": 19,
        }
        client.fetch_log_state.return_value = {"ok": True, "log": log, "receipt": LogReceipt(23.625, 271.4)}
        worker = FinishOffWorker(client)
        messages = []
        worker.vote_finished.connect(lambda _, message, error: messages.append((message, error)))
        worker.update_game_state(with_timing(day, vote_ping_ms=400))
        vote = worker.start_voting(day, "Анна", offset)
        with patch.object(worker, "_wait_until", return_value=False):
            prepared = worker._prepare_vote(vote, day, offset, 0.17)
        if expected is None:
            self.assertIsNone(prepared)
            self.assertEqual(messages, [(FinishOffWorker.UNVERIFIED, True)])
            client.fetch_log_state.assert_not_called()
        else:
            self.assertAlmostEqual(prepared.click_at, expected)
            self.assertEqual((prepared.checked_at, prepared.log_at, prepared.revision), (23.026, 23.625, 19))
            self.assertFalse(messages)
        client.send_vote.assert_not_called()

    def test_fresh_rtt_is_used_including_zero_in_240_deadline_calculations(self):
        for rtt, duration, offset in product((0, 0.22, 7.61, 18.4, 38.8, 73.2, 118.38, 207.36, 378.2, 700.15),
                                             (60, 120, 180, 240), (-4999, -2423, -1001, 0, 1237, 4859)):
            with self.subTest(rtt=rtt, duration=duration, offset=offset):
                self.prepare(rtt, duration, offset, expected=20.013 + duration + offset / 1000 - rtt / 2000)

    def test_invalid_fresh_rtt_cannot_use_preview_rtt_in_240_contexts(self):
        for rtt, duration, offset in product((None, -1, float("nan"), float("inf"), True, "104"),
                                             (60, 120, 180, 240), range(-4999, 5000, 1100)):
            with self.subTest(rtt=rtt, duration=duration, offset=offset):
                self.prepare(rtt, duration, offset, expected=None)


class FinishOffWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.client = MafiaClient()
        self.addCleanup(self.client.close)
        self.client.session = Mock()
        self.client.log_session = Mock()
        self.client.session.get.return_value = response(200, '{"n":101,"u":[]}')
        self.client.fetch_presence_state()
        self.client.session.get.reset_mock()
        self.client.session.get.return_value = response(200, VOTE_FORM)
        self.client.log_session.get.return_value = response(200, page(DAY_1))
        self.client.session.post.return_value = response(200, "")

        self.worker = FinishOffWorker(self.client)
        self.addCleanup(self.stop_worker)
        self.finished = threading.Event()
        self.results = []
        self.plans = []
        self.worker.plan_changed.connect(lambda _, when: self.plans.append(when), Qt.DirectConnection)
        self.worker.vote_finished.connect(self.record_result, Qt.DirectConnection)

    def stop_worker(self):
        self.worker.stop_thread()
        self.assertTrue(self.worker.wait(2000))

    def record_result(self, _, message, is_error):
        self.results.append((message, is_error))
        self.finished.set()

    def arm(self, offset_ms=-1043, remaining=0.35, *, start_thread=True, rows=DAY_1, estimated=False):
        click_at = time.monotonic() + remaining
        log = snapshot(rows)
        day = DayTiming("101", read_day_phase(log), log.duration_seconds, estimated=estimated)
        active_offset = day.default_offset_ms if offset_ms is None else offset_ms
        started_at = click_at - log.duration_seconds - (active_offset - 21) / 1000
        if len(rows) > 1:
            day = replace(day, started_at=started_at)
        self.worker.update_game_state(with_timing(day))
        self.assertIsNotNone(self.worker.start_voting(day, "анна", offset_ms))
        if start_thread:
            self.worker.start()
        return day, click_at

    def test_posts_once_at_the_compensated_time_after_a_fresh_form_and_log(self):
        posted_at = []

        def post(*args, **kwargs):
            posted_at.append(time.monotonic())
            return response(200, "")

        self.client.session.post.side_effect = post
        _, click_at = self.arm()
        self.assertTrue(self.finished.wait(2))
        self.assertEqual(len(self.results), 1)
        message, is_error = self.results[0]
        self.assertFalse(is_error)
        self.assertEqual(Language().text(message), "Click performed. Voted for Анна.")
        self.assertAlmostEqual(self.plans[0], click_at)
        self.assertGreaterEqual(posted_at[0], click_at)
        self.assertLess(posted_at[0] - click_at, 0.065)
        self.client.session.get.assert_called_once()
        self.client.log_session.get.assert_called_once()
        self.client.session.post.assert_called_once()
        self.assertEqual(self.client.session.post.call_args.kwargs["data"], {"id_game": "101", "vote": "7"})

    def test_positive_offset_can_send_while_the_day_is_still_open(self):
        self.arm(offset_ms=1337)
        self.assertTrue(self.finished.wait(2))
        self.assertFalse(self.results[0][1])
        self.client.session.post.assert_called_once()

    def test_approximate_day_can_send_with_the_automatic_margin_and_fresh_checks(self):
        form = response(200, VOTE_FORM)
        form.elapsed = timedelta(milliseconds=42)
        self.client.session.get.return_value = form
        day, click_at = self.arm(offset_ms=None, estimated=True)
        self.assertTrue(self.finished.wait(2))
        self.assertFalse(self.results[0][1])
        self.assertAlmostEqual(self.plans[-1], click_at)
        self.assertAlmostEqual(day.click_at(-2000, 42), click_at + 1)
        self.client.session.get.assert_called_once()
        self.client.log_session.get.assert_called_once()
        self.client.session.post.assert_called_once()

    def test_refines_send_time_with_the_fresh_vote_form_ping(self):
        form = response(200, VOTE_FORM)
        form.elapsed = timedelta(milliseconds=136)
        self.client.session.get.return_value = form
        posted_at = []

        def post(*args, **kwargs):
            posted_at.append(time.monotonic())
            return response(200, "")

        self.client.session.post.side_effect = post
        _, initial_click = self.arm()
        self.assertTrue(self.finished.wait(2))
        self.assertFalse(self.results[0][1])
        expected = initial_click - (136 - 42) / 2000
        self.assertAlmostEqual(self.plans[-1], expected)
        self.assertGreaterEqual(posted_at[0], expected)
        self.assertLess(posted_at[0] - expected, 0.05)

    def test_unexpected_close_is_rechecked_even_when_monitor_has_not_reported_it(self):
        self.client.log_session.get.return_value = response(200, page([*DAY_1, CLOSE]))
        self.arm(offset_ms=1500)
        self.assertTrue(self.finished.wait(2))
        self.assertEqual(self.results, [(FinishOffWorker.DAY_ENDED, True)])
        self.client.session.post.assert_not_called()

    def test_losing_the_game_state_stops_the_existing_vote_even_after_recovery(self):
        day, _ = self.arm(remaining=0.6, start_thread=False)
        self.worker.update_game_state(with_timing(day, stale=True))
        self.worker.update_game_state(with_timing(day))
        self.worker.start()
        self.assertTrue(self.finished.wait(2))
        self.assertEqual(self.results, [(FinishOffWorker.UNVERIFIED, True)])
        self.client.session.post.assert_not_called()

    def test_fresh_day_two_with_the_same_vote_form_cannot_receive_day_one_vote(self):
        self.client.log_session.get.return_value = response(200, page([*DAY_1, CLOSE, NIGHT, *DAY_2]))
        self.arm(offset_ms=1500)
        self.assertTrue(self.finished.wait(2))
        self.assertEqual(self.results, [(FinishOffWorker.DAY_ENDED, True)])
        self.client.session.post.assert_not_called()

    def test_guard_cancels_when_day_changes_while_send_is_waiting_for_the_session(self):
        blocked = threading.Event()
        real_send = self.client.send_vote

        def send(*args, **kwargs):
            blocked.set()
            return real_send(*args, **kwargs)

        with patch.object(self.client, "send_vote", side_effect=send):
            self.arm()
            # Hold the session only after the worker has already read the form.
            self.wait_for_form()
            with self.client.lock:
                self.assertTrue(blocked.wait(2))
                next_day = snapshot([*DAY_1, CLOSE, NIGHT, *DAY_2])
                self.worker.update_game_state(with_timing(DayTiming("101", read_day_phase(next_day), 120, time.monotonic())))
            self.assertTrue(self.finished.wait(2))
        self.assertEqual(self.results, [(FinishOffWorker.DAY_ENDED, True)])
        self.client.session.post.assert_not_called()

    def wait_for_form(self):
        limit = time.monotonic() + 1
        while not self.client.session.get.called and time.monotonic() < limit:
            time.sleep(0.002)
        self.assertTrue(self.client.session.get.called)

    def test_delayed_validation_never_catches_up_by_posting_late(self):
        self.client.log_session.get.side_effect = lambda *args, **kwargs: (
            time.sleep(0.16) or response(200, page(DAY_1))
        )
        self.arm()
        self.assertTrue(self.finished.wait(2))
        self.assertEqual(self.results, [(FinishOffWorker.TOO_LATE, True)])
        self.client.session.post.assert_not_called()

    def test_an_uncertain_post_is_never_retried(self):
        self.client.session.post.side_effect = requests.ReadTimeout()
        self.arm()
        self.assertTrue(self.finished.wait(2))
        self.assertIn("outcome is unknown", self.results[0][0])
        self.client.session.post.assert_called_once()

    def test_heading_does_not_arm_a_vote_that_can_fire_when_the_announcement_arrives(self):
        day, _ = self.arm(start_thread=False, rows=DAY_1[:1])
        updated = replace(day, phase=read_day_phase(snapshot(DAY_1)), started_at=time.monotonic())
        self.worker.update_game_state(with_timing(updated))
        self.worker.start()
        self.assertTrue(self.finished.wait(2))
        self.assertEqual(self.results, [(FinishOffWorker.UNVERIFIED, True)])
        self.assertFalse(self.plans)
        self.client.session.get.assert_not_called()
        self.client.session.post.assert_not_called()


class FinishOffUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def wait_for(self, predicate):
        limit = time.monotonic() + 2
        while not predicate() and time.monotonic() < limit:
            QTest.qWait(5)
        self.assertTrue(predicate())

    def test_offsets_follow_automatic_defaults_until_the_user_edits_and_resets(self):
        widget = FinishOffPage({})
        requests = []
        widget.start_requested.connect(requests.append)
        phase = read_day_phase(snapshot(DAY_1))
        missed = DayTiming("101", phase, 120, 10, estimated=True)
        live = replace(missed, estimated=False)
        widget.set_presence_state(with_timing(missed))
        offset = widget.offset_spin
        self.assertEqual((offset.minimum(), offset.maximum(), offset.singleStep()), (-5000, 5000, 20))
        self.assertEqual(offset.value(), -3000)
        self.assertFalse(widget.timing_warning.isHidden())
        widget.set_schedule(13)
        self.assertRegex(widget.schedule_label.text(), r"^Approximate send time \d\d:\d\d:\d\d$")
        widget.language.select("ru")
        self.assertIn("приблизительно", widget.timing_warning.text())
        self.assertRegex(widget.schedule_label.text(), r"^Примерное время отправки \d\d:\d\d:\d\d$")
        widget.language.select("en")
        widget.set_presence_state(with_timing(live))
        self.assertEqual(offset.value(), -2000)
        self.assertTrue(widget.timing_warning.isHidden())

        # Editing the displayed default manually still opts out of defaults.
        offset.lineEdit().selectAll()
        QTest.keyClicks(offset.lineEdit(), "-2000")
        QTest.keyClick(offset.lineEdit(), Qt.Key_Return)
        widget.set_presence_state(with_timing(missed))
        self.assertEqual(offset.value(), -2000)
        wheel = QWheelEvent(
            offset.rect().center(), offset.mapToGlobal(offset.rect().center()),
            QPoint(), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False,
        )
        QApplication.sendEvent(offset, wheel)
        widget.set_presence_state(with_timing(live))
        self.assertEqual(offset.value(), -1980)
        widget.set_available_players(["Анна"])
        widget.targets_combo.setCurrentIndex(0)
        widget.start_button.click()
        self.assertEqual(requests[-1], {"target": "Анна", "offset_ms": -1980})
        widget.reset_offset_button.click()
        self.assertEqual(offset.value(), -2000)
        widget.set_presence_state(with_timing(replace(missed, started_at=None, estimated=False)))
        self.assertFalse(widget.start_button.isEnabled())
        widget.start_button.click()
        self.assertEqual(len(requests), 1)
        widget.set_presence_state(with_timing(missed))
        self.assertEqual(offset.value(), -3000)
        widget.start_button.click()
        self.assertEqual(requests[-1], {"target": "Анна", "offset_ms": None})

    @patch("core.workers.TurnClosureLog")
    def test_monitor_tracks_day_while_another_mode_is_open_and_cancels_from_the_ui(self, _closure_log):
        with tempfile.TemporaryDirectory() as workspace:
            with patch("ui.main_window.get_user_data_path", side_effect=lambda name: Path(workspace) / name):
                window = MainWindow()
            client = window.client
            client.session = Mock()
            client.log_session = Mock()
            current = [], 119.9

            def authenticated(url, **kwargs):
                content = '{"n":101,"u":[]}' if url == client.ajax_url else VOTE_FORM
                reply = response(200, content)
                reply.elapsed = timedelta(milliseconds=42)
                return reply

            def public_log(*args, **kwargs):
                rows, time_elapsed = current
                reply = response(200, page(rows))
                reply.headers["Date"] = formatdate(WALL_START + time_elapsed, usegmt=True)
                return reply

            client.session.get.side_effect = authenticated
            client.log_session.get.side_effect = public_log
            window.show()
            window._set_session_shell(True)
            window.on_interval_changed(40)
            try:
                window.start_workers()
                window.finish_off_action.trigger()
                finish = window.finish_off_page
                self.wait_for(lambda: finish.day_timing is not None)
                self.assertIn("first game day", finish.phase_label.text())
                self.assertTrue(finish.targets_block.isHidden())

                window.anti_afk_action.trigger()
                current = DAY_1[:1], 120.0
                self.wait_for(lambda: finish.day_timing.phase.name == "day")
                self.assertTrue(finish.day_timing.estimated)
                current = DAY_1, 120.2
                self.wait_for(lambda: finish.day_timing.observed_live)
                window.finish_off_action.trigger()
                self.assertIs(window.stack.currentWidget(), finish)
                self.assertFalse(finish.targets_block.isHidden())
                self.assertEqual(finish.offset_spin.value(), -2000)
                for mode in ("prefire", "finishoff", "antiafk", "antifreeze", "findfreeze"):
                    self.assertEqual(window._page_for_app_mode(mode).in_game_label.text(), "In game · Ping 42 ms")
                finish.targets_combo.setCurrentIndex(finish.targets_combo.findText("Анна"))
                finish.start_button.click()
                self.wait_for(lambda: bool(finish.schedule_label.text()))
                self.assertRegex(finish.schedule_label.text(), r"^Click will be performed at \d\d:\d\d:\d\d\.\d{3}$")
                current = [*DAY_1, CLOSE, NIGHT], 187
                self.wait_for(lambda: finish.status_label.text() == FinishOffWorker.DAY_ENDED and finish.phase_label.text() == "It is night.")
                self.assertTrue(finish.targets_block.isHidden())
                self.assertTrue(finish.schedule_label.isHidden())
                client.session.post.assert_not_called()
            finally:
                window.close()
                self.wait_for(lambda: not window.isVisible())


if __name__ == "__main__":
    unittest.main()
