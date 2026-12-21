import csv
from dataclasses import replace
from itertools import product
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_log_integration import finish_archive_refresh, game_state
from test_log_parser import PLAYERS, page, system

from core.finish_off import TurnTracker
from core.log_parser import LogPageParser, LogPlayer
from core.turn_closures import FILENAME, TurnClosureLog, timeout_candidates, timeout_rows
from core.turn_timing import LiveTurnTracker, LogReceipt
from core.workers import CalcWorker, LogMonitorWorker


CLOSE_WARNING = "Внимание! Сейчас будет следующий ход."


def game_log(rows, *, finished=False, game_id=101, street="Улица Ожидания"):
    return LogPageParser.parse(page(rows, finished=finished, game_id=game_id, street=street))


def receipt(sample, *, rtt=40, body=0, cached=False):
    return LogReceipt(sample, rtt, sample + rtt / 2000 + body, cached)


def log_state(log, sample, **options):
    return {"ok": True, "is_over": log.is_over, "log": log, "players": list(log.players), "freeze": None,
            "receipt": receipt(sample, **options)}


DAY = ["Ход 1", system("59:00", "День начался.")]
WARNING = system("00:58", CLOSE_WARNING)
NIGHT = system("01:04", "Наступила ночь. Ход мафии.")


def capture_day(turns, game_id=101):
    for rows, sample in (([], 100.031), (DAY, 100.211), (DAY, 218.264), ([*DAY, WARNING], 218.460)):
        turns.observe(game_log(rows, game_id=game_id), receipt(sample), 200)
    return game_log([*DAY, WARNING, NIGHT], game_id=game_id)


class TurnClosureTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.path = Path(workspace.name) / FILENAME
        data_dir = patch("core.paths.get_app_data_dir", return_value=self.path.parent)
        data_dir.start()
        self.addCleanup(data_dir.stop)

    def read_rows(self):
        with self.path.open(encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file))

    def test_monitor_uses_the_first_warning_even_when_later_poll_confirms_it(self):
        client = Mock()
        client.fetch_log_state.side_effect = [
            log_state(game_log(rows), sample)
            for rows, sample in (([], 100.031), (DAY, 100.211), (DAY, 218.264), ([*DAY, WARNING], 218.460),
                                 ([*DAY, WARNING], 218.65), ([*DAY, WARNING, NIGHT], 225.29))
        ]
        worker = LogMonitorWorker(client)
        for i in range(6):
            state = worker._party_state(game_state(), i)
            worker._record_current(state)
            if i == 1:
                self.assertAlmostEqual(state["turn_timing"].started_at, 100.121)
            if i < 5:
                self.assertFalse(self.path.exists())
        worker._record_current(state)
        row, = self.read_rows()
        self.assertEqual((row["elapsed_ms"], row["offset_ms"]), ("118241", "1759"))
        self.assertEqual((row["start_seen_monotonic_ms"], row["warning_seen_monotonic_ms"]), ("100231", "218480"))
        self.assertLess(int(row["offset_min_ms"]), 1759)
        self.assertGreater(int(row["offset_max_ms"]), 1759)

    def test_chat_after_warning_does_not_commit_a_day_before_late_votes_arrive(self):
        turns = LiveTurnTracker()
        capture_day(turns)
        earlier = [system("59:15", f"{name} хочет отправить в тюрьму {target}") for name, target in (
            ("Борис", "Анна"), ("Вера", "Анна"), ("Анна", "Егор"), ("Глеб", "Егор"),
        )]
        after_warning = [*DAY, *earlier, WARNING, "00:59 [Егор] переход"]
        late_votes = [
            system("00:59", "Даша хочет отправить в тюрьму Анна"),
            system("01:00", "Егор хочет отправить в тюрьму Анна"),
        ]
        journal = TurnClosureLog(turns)
        for rows in (after_warning, [*after_warning, *late_votes, NIGHT]):
            self.assertTrue(journal.record(game_log(rows)))
            self.assertFalse(self.path.exists())

    def test_second_clock_cutoff_does_not_drop_compatible_live_measurements(self):
        for clock, elapsed, expected in (("00:58", 117.6, True), ("00:58", 116.5, False),
                                         ("00:57", 117.4, False), ("00:59", 117.4, False)):
            with self.subTest(clock=clock, elapsed=elapsed):
                warning = system(clock, CLOSE_WARNING)
                turns = LiveTurnTracker()
                for rows, sample in (([], 99.8), (DAY, 100), (DAY, 99.8 + elapsed),
                                     ([*DAY, warning], 100 + elapsed)):
                    turns.observe(game_log(rows), receipt(sample, rtt=30), 200)
                measured = list(timeout_rows(game_log([*DAY, warning, NIGHT]), turns))
                self.assertEqual(bool(measured), expected)
                if expected:
                    self.assertEqual(measured[0][5:7], (round(elapsed * 1000), 120000 - round(elapsed * 1000)))

    def test_late_nondecisive_votes_still_allow_a_timer_row_once_the_day_settles(self):
        for street, action in (
            ("Улица Ожидания", "Борис хочет отправить в тюрьму Анна"),
            ("Сумеречный переулок", "Борис нанёс удар по репутации жителя города Анна −3"),
        ):
            for clock in ("00:58", "00:59", "01:01"):
                with self.subTest(street=street, clock=clock):
                    pending = [*DAY, WARNING, system(clock, action)]
                    self.assertFalse(list(timeout_candidates(game_log(pending, street=street))))
                    confirmed = game_log([*pending, NIGHT], street=street)
                    self.assertEqual([(entry.turn, entry.warning.clock) for entry in timeout_candidates(confirmed)], [(1, "00:58")])

    def test_monitor_records_twilight_when_late_hits_cannot_close_the_day(self):
        client = Mock()
        before_close = [*DAY, system("00:55", "Анна нанёс удар по репутации жителя города Борис −4")]
        warned = [*before_close, system("00:58", CLOSE_WARNING),
                  system("00:58", "Вера нанёс удар по репутации жителя города Даша −1"),
                  system("00:58", "Борис нанёс удар по репутации жителя города Глеб −4")]
        client.fetch_log_state.side_effect = [
            log_state(game_log(rows, street="Сумеречный переулок"), sample)
            for rows, sample in (([], 100), (DAY, 100.2), (before_close, 219), (warned, 219.2),
                                 ([*warned, NIGHT], 225.2))
        ]
        worker = LogMonitorWorker(client)
        for now in range(5):
            worker._record_current(worker._party_state(game_state(), now))
        row, = self.read_rows()
        self.assertEqual((row["turn"], row["phase"], row["elapsed_ms"], row["offset_ms"]), ("1", "day", "119000", "1000"))

    def test_ordinary_vote_counts_a_theoretical_tie_even_when_it_requires_a_self_vote(self):
        votes = [system("59:15", f"{name} хочет отправить в тюрьму {target}") for name, target in (
            ("Борис", "Анна"), ("Вера", "Анна"), ("Анна", "Егор"), ("Глеб", "Егор"),
        )]
        final_vote = system("00:58", "Даша хочет отправить в тюрьму Анна")
        tied = game_log([*DAY, *votes, WARNING, final_vote, NIGHT])
        impossible = game_log([*DAY, *votes[:3], votes[3].replace("Егор", "Даша"), WARNING, final_vote, NIGHT])
        self.assertEqual([entry.turn for entry in timeout_candidates(tied)], [1])
        self.assertEqual(list(timeout_candidates(impossible)), [])

    def test_departure_is_counted_even_if_the_warning_precedes_it_in_the_log(self):
        departure = system("00:58", "Егор воспользовался правом выйти из партии.")
        votes = [system("59:15", f"{name} хочет отправить в тюрьму {target}") for name, target in (
            ("Анна", "Борис"), ("Борис", "Вера"), ("Вера", "Глеб"), ("Глеб", "Даша"), ("Даша", "Анна"),
        )]
        unresolved_vote = game_log([*DAY, *votes[:3], WARNING, departure, NIGHT])
        all_acted = game_log([*DAY, *votes, WARNING, departure, NIGHT])
        self.assertEqual([entry.turn for entry in timeout_candidates(unresolved_vote)], [1])
        self.assertEqual(list(timeout_candidates(all_acted)), [])

    def test_twilight_majority_accounts_for_a_possible_frozen_voter(self):
        start = [*DAY, WARNING, system("01:04", "Ход босса."), system("01:22", "Ход мафии."),
                 "Ход 2", system("02:40", "Наступил день.")]
        hits = [system("04:39", f"{name} нанёс удар по репутации жителя города Егор −2")
                for name in ("Анна", "Борис", "Вера")]
        finish = [system("04:40", CLOSE_WARNING), system("04:46", "Ход комиссара.")]
        unknown = game_log([*start, *hits, *finish], street="Сумеречный переулок")
        seen = game_log([*start, "03:00 [Глеб] тут", "03:01 [Даша] тут", "03:02 [Егор] тут", *hits, *finish],
                        street="Сумеречный переулок")
        self.assertEqual([entry.turn for entry in timeout_candidates(unknown) if entry.name == "day"], [1])
        self.assertEqual([entry.turn for entry in timeout_candidates(seen) if entry.name == "day"], [1, 2])

    def test_night_timing_is_captured_live_and_written_after_leaving_with_final_log(self):
        client = Mock()
        night = [*DAY, WARNING, NIGHT]
        night_warning = system("03:03", CLOSE_WARNING)
        final = game_log([*night, night_warning], finished=True)
        client.fetch_log_state.side_effect = [
            log_state(game_log([*DAY, WARNING]), 224.877), log_state(game_log(night), 225.053),
            log_state(game_log(night), 343.833), log_state(game_log([*night, night_warning]), 344.011),
            log_state(final, 380),
        ]
        worker = LogMonitorWorker(client)
        for now in range(4):
            worker._record_current(worker._party_state(game_state(), now))
        self.assertFalse(self.path.exists())
        worker._record_current(worker._party_state(game_state(""), 4))
        finish_archive_refresh(worker, 4)
        row, = self.read_rows()
        self.assertEqual((row["phase"], row["elapsed_ms"], row["offset_ms"]), ("night", "118957", "1043"))

    def test_boss_and_commissioner_timeouts_reach_the_existing_csv_without_a_warning(self):
        client = Mock()
        before = [system("58:01", "Внимание! Длительность хода в данной партии — 3 минуты."), *DAY, WARNING]
        boss = [*before, system("01:04", "Ход босса.")]
        commissioner = [*boss, system("02:03", "Ход комиссара.")]
        mafia = [*commissioner, system("04:02", "Ход мафии.")]
        client.fetch_log_state.side_effect = [
            log_state(game_log(rows), sample)
            for rows, sample in ((before, 99.8), (boss, 100), (boss, 159.5), (commissioner, 159.7),
                                 (commissioner, 278.6), (mafia, 278.8))
        ] + [log_state(game_log(mafia, finished=True), 360)]
        worker = LogMonitorWorker(client)
        for now in range(6):
            worker._record_current(worker._party_state(game_state(), now))
        self.assertFalse(self.path.exists())
        worker._record_current(worker._party_state(game_state(""), 6))
        finish_archive_refresh(worker, 6)
        rows = self.read_rows()
        self.assertEqual([(row["phase"], row["timer_s"], row["offset_ms"]) for row in rows],
                         [("boss", "60", "300"), ("commissioner", "120", "900")])
        for row in rows:
            self.assertLess(int(row["offset_min_ms"]), int(row["offset_ms"]))
            self.assertGreater(int(row["offset_max_ms"]), int(row["offset_ms"]))

    def test_public_party_opened_in_calc_does_not_create_a_log(self):
        client = Mock()
        client.fetch_current_parties.return_value = {"ok": True, "parties": ()}
        client.fetch_display_name.return_value = {"ok": True, "nickname": "Гость"}
        client.fetch_log_state.return_value = log_state(game_log(
            [*DAY, WARNING], game_id=202, street="Сумеречный переулок",
        ), 100)
        worker = CalcWorker(client, client)
        worker.set_request(0, (1, "202"))
        worker._poll(0)
        client.fetch_log_state.assert_called_once_with("202")
        self.assertFalse(self.path.exists())

    def test_no_millisecond_rows_from_archive_or_a_transition_after_a_poll_gap(self):
        self.assertTrue(TurnClosureLog().record(game_log([*DAY, WARNING, NIGHT], finished=True)))
        self.assertFalse(self.path.exists())
        turns = LiveTurnTracker()
        boss = "Ход босса."
        opening = [*DAY, WARNING, system("01:04", boss)]
        before_close = [*opening]
        closing = [*opening, system("02:02", "Ход мафии.")]
        for rows, sample in (([*DAY, WARNING], 99.8), (opening, 100), (before_close, 157.1), (closing, 158.1)):
            turns.observe(game_log(rows), receipt(sample), 200)
        TurnClosureLog(turns).record(game_log(closing, finished=True))
        self.assertFalse(self.path.exists())

    def test_pending_night_row_is_discarded_when_final_log_reveals_a_decisive_move(self):
        turns = LiveTurnTracker()
        before = [*DAY, WARNING]
        night = [*before, NIGHT]
        night_warning = system("03:03", CLOSE_WARNING)
        for rows, sample in ((before, 100), (night, 100.2), (night, 119 + 100), ([*night, night_warning], 119.2 + 100)):
            turns.observe(game_log(rows), receipt(sample), 200)
        final = game_log([*night, system("03:03", "Бандит Борис покушается на Анна."), night_warning], finished=True)
        self.assertEqual(list(timeout_rows(final, turns)), [])
        self.assertEqual(len(list(timeout_rows(game_log([*night, night_warning], finished=True), turns))), 1)

    def test_mafia_timeout_can_include_late_optional_actions_or_one_of_two_mafia_votes(self):
        night = [*DAY, WARNING, system("01:04", "Ход мафии, врача, маньяка, шерифа, телохранителя.")]
        warning = system("03:03", CLOSE_WARNING)
        turns = LiveTurnTracker()
        for rows, sample in (([*DAY, WARNING], 99.8), (night, 100), (night, 118.75 + 100), ([*night, warning], 118.95 + 100)):
            turns.observe(game_log(rows), receipt(sample), 200)
        portraits = tuple(LogPlayer(name, role) for name, role in zip(
            PLAYERS, ("doctor", "mafia", "mafia", "maniac", "sheriff", "guard"),
        ))
        optional = [system("03:03", text) for text in (
            "Врач Анна лечит Вера.", "Маньяк Глеб нападает на Вера.", "Шериф Даша стреляет в Борис.",
            "Егор воспользовался правом выйти из партии.",
        )]
        first = system("03:03", "Бандит Борис покушается на Анна.")
        cases = (
            (optional, True), ([*optional, first], True),
            ([first, system("03:03", "Бандит Вера покушается на Анна.")], False),
            ([first, system("03:03", "Бандитка Вера вышла из партии по таймауту.")], False),
        )
        for hidden, expected in cases:
            with self.subTest(hidden=hidden):
                final = replace(game_log([*night, warning, *hidden], finished=True), picture_players=portraits)
                self.assertEqual(bool(list(timeout_rows(final, turns))), expected)

    def test_retries_writing_after_a_file_error(self):
        turns = LiveTurnTracker()
        recorder = TurnClosureLog(turns)
        log = capture_day(turns)
        with patch("core.turn_closures.get_user_data_path", side_effect=PermissionError("file is locked")):
            with self.assertLogs("core.turn_closures", level="WARNING"):
                self.assertFalse(recorder.record(log))
        self.assertTrue(recorder.record(log))
        self.assertEqual(len(self.read_rows()), 1)

    def test_interrupted_replace_keeps_old_rows_and_can_retry(self):
        turns = LiveTurnTracker()
        recorder = TurnClosureLog(turns)
        self.assertTrue(recorder.record(capture_day(turns)))
        following = capture_day(turns, game_id=202)
        expected = self.path.read_bytes()
        with patch.object(Path, "replace", side_effect=PermissionError("file is locked")), self.assertLogs("core.turn_closures", level="WARNING"):
            self.assertFalse(recorder.record(following))
        self.assertEqual(self.path.read_bytes(), expected)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertTrue(recorder.record(following))
        self.assertEqual([row["party_id"] for row in self.read_rows()], ["101", "202"])


class LiveTimerMatrix(unittest.TestCase):
    def test_fixed_night_timers_use_live_receipts_across_day_lengths_and_round_trips(self):
        phases = (
            ("boss", "Ход босса.", 60, False), ("commissioner", "Ход комиссара.", 120, False),
            ("yakuza", "Ход ниндзя и самурая.", 120, False), ("lawyer", "Ход адвоката.", 120, False),
            ("night", "Ход мафии, врача, маньяка.", 120, True),
        )
        durations = ("1 минута", "2 минуты", "3 минуты", "4 минуты", "5 минут")
        for (name, announcement, timer, with_warning), day_length, rtt, gap in product(
                phases, durations, (0, 28.5, 283), (0.057, 0.215)):
            with self.subTest(phase=name, day_length=day_length, rtt=rtt, gap=gap):
                configured = system("58:05", f"Внимание! Длительность хода в данной партии — {day_length}.")
                before = [configured, *DAY, WARNING]
                opened = [*before, system("01:04", announcement)]
                boundary = CLOSE_WARNING if with_warning else "Ход врача."
                closed = [*opened, system("02:03" if timer == 60 else "03:03", boundary)]
                turns = LiveTurnTracker()
                elapsed = timer - 1.075
                for rows, sample in ((before, 100 - gap), (opened, 100), (opened, 100 + elapsed - gap), (closed, 100 + elapsed)):
                    turns.observe(game_log(rows), receipt(sample, rtt=rtt, body=0.023), 200)
                row, = timeout_rows(game_log(closed, finished=True), turns)
                self.assertEqual((row[2], row[4], row[5], row[6]), (name, timer, round(elapsed * 1000), 1075))
                self.assertLess(row[7], row[6])
                self.assertGreater(row[8], row[6])

    def test_finish_off_can_recover_a_missed_start_without_creating_a_journal_measurement(self):
        opened = game_log(DAY)
        timing = TurnTracker()
        wall_at = opened.started_at.timestamp() + 70
        recovered = timing.observe(opened, LogReceipt(100.013, 40, wall_time=wall_at), 200)
        self.assertTrue(recovered.estimated)
        timing.observe(opened, receipt(208.673), 200)
        timing.observe(game_log([*DAY, WARNING]), receipt(208.861), 200)
        self.assertEqual(list(timeout_rows(game_log([*DAY, WARNING, NIGHT]), timing.turns)), [])

    def test_live_elapsed_overrides_printed_seconds_in_480_day_closures(self):
        opened, waiting = game_log(DAY), game_log([])
        for text_second, close_elapsed, gap, rtt in product(
            ("00:52", "00:55", "00:57", "00:59", "01:01"),
            (117.114, 118.423, 119.277, 120.063), (0.047, 0.109, 0.188, 0.273), (0, 12.5, 151.7, 281.2, 369.1, 428.7),
        ):
            with self.subTest(text_second=text_second, elapsed=close_elapsed, gap=gap, rtt=rtt):
                warning = system(text_second, CLOSE_WARNING)
                turns = LiveTurnTracker()
                turns.observe(waiting, receipt(100 - gap, rtt=rtt), 200)
                turns.observe(opened, receipt(100, rtt=rtt), 200)
                turns.observe(opened, receipt(100 + close_elapsed - gap, rtt=rtt), 200)
                turns.observe(game_log([*DAY, warning]), receipt(100 + close_elapsed, rtt=rtt), 200)
                rows = list(timeout_rows(game_log([*DAY, warning, NIGHT]), turns))
                if close_elapsed < 118:
                    self.assertFalse(rows)
                else:
                    row, = rows
                    self.assertEqual((row[5], row[6]), (round(close_elapsed * 1000), round((120 - close_elapsed) * 1000)))

    def test_final_response_can_be_the_first_live_observation_of_the_night_warning(self):
        before = game_log([*DAY, WARNING])
        night = game_log([*DAY, WARNING, NIGHT])
        warning = system("03:03", CLOSE_WARNING)
        final = game_log([*DAY, WARNING, NIGHT, warning], finished=True)
        turns = LiveTurnTracker()
        for log, sample in ((before, 100.063), (night, 100.201), (night, 218.941), (final, 219.125)):
            turns.observe(log, receipt(sample), 200)
        row, = timeout_rows(final, turns)
        self.assertEqual((row[2], row[5], row[6]), ("night", 118901, 1099))

    def test_day_deadline_and_warning_share_the_same_clock_across_300_network_schedules(self):
        waiting, opened = game_log([]), game_log(DAY)
        warning = game_log([*DAY, WARNING])
        confirmed = game_log([*DAY, WARNING, NIGHT])
        offsets = set()
        for open_gap, close_gap, open_rtt, warning_rtt in product(
            (34, 79, 156, 207, 435), (83, 149, 250, 403, 501), (17, 68, 173), (22, 111, 240, 460),
        ):
            with self.subTest(open_gap=open_gap, close_gap=close_gap, open_rtt=open_rtt, warning_rtt=warning_rtt):
                day = TurnTracker()
                start_at, warning_at = 80000.017, 80118.3372
                day.observe(waiting, receipt(start_at - open_gap / 1000), 200)
                timing = day.observe(opened, receipt(start_at, rtt=open_rtt, body=0.024), 200)
                day.observe(opened, receipt(warning_at - close_gap / 1000), 200)
                day.observe(warning, receipt(warning_at, rtt=warning_rtt, body=0.011), 200)
                row, = timeout_rows(confirmed, day.turns)
                expected_start = start_at - open_gap / 2000
                expected_warning = warning_at - close_gap / 2000
                expected_offset = (expected_start + 120 - expected_warning) * 1000
                self.assertEqual(row[6], round(expected_offset))
                self.assertAlmostEqual(timing.started_at, expected_start)
                self.assertAlmostEqual(timing.click_at(-2000, warning_rtt), expected_start + 118 - warning_rtt / 2000)
                self.assertLessEqual(row[7], row[6])
                self.assertGreaterEqual(row[8], row[6])
                self.assertGreaterEqual(row[8] - row[7], open_gap + close_gap)
                self.assertEqual(row[11:15], (open_rtt, warning_rtt, open_gap, close_gap))
                offsets.add(row[6])
        self.assertGreater(len(offsets), 10)

    def test_cached_delayed_or_unseen_boundaries_do_not_manufacture_rows(self):
        for missing in ("start", "close", "cache", "gap", "long_gap", "regressed", "live_interval_says_early"):
            with self.subTest(missing=missing):
                turns = LiveTurnTracker()
                if missing != "start":
                    turns.observe(game_log([]), receipt(100), 200)
                opened = game_log(DAY)
                turns.observe(opened, receipt(100.2), 200)
                wall = 206 if missing == "live_interval_says_early" else 218
                turns.observe(opened, receipt(wall - 3 if missing == "long_gap" else wall), 200)
                if missing == "gap":
                    turns.mark_gap()
                if missing == "regressed":
                    turns.observe(game_log([]), receipt(wall + 0.1), 200)
                if missing != "close":
                    turns.observe(game_log([*DAY, WARNING]), receipt(wall + 0.2, cached=missing == "cache"), 200)
                self.assertEqual(list(timeout_rows(game_log([*DAY, WARNING, NIGHT]), turns)), [])

    def test_warning_after_the_deadline_produces_a_negative_offset(self):
        turns = LiveTurnTracker()
        warning = [*DAY, system("01:00", CLOSE_WARNING)]
        for rows, sample in (([], 99.901), (DAY, 100.103), (DAY, 120.041 + 100), (warning, 120.295 + 100)):
            turns.observe(game_log(rows), receipt(sample), 200)
        row, = timeout_rows(game_log([*warning, NIGHT]), turns)
        self.assertEqual((row[5], row[6]), (120166, -166))
