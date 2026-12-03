import csv
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_log_integration import game_state
from test_log_parser import page, system

from core.log_parser import LogPageParser
from core.turn_closures import FILENAME, TurnClosureLog
from core.workers import CalcWorker, LogMonitorWorker


CLOSE_WARNING = "Внимание! Сейчас будет следующий ход."


def log_state(html):
    log = LogPageParser.parse(html)
    return {"ok": True, "is_over": log.is_over, "log": log, "players": list(log.players), "freeze": None}


class TurnClosureTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.path = Path(workspace.name) / "AppData" / FILENAME
        portable_root = patch("core.paths.get_portable_root", return_value=Path(workspace.name))
        portable_root.start()
        self.addCleanup(portable_root.stop)

    def read_rows(self):
        with self.path.open(encoding="utf-8", newline="") as file:
            return list(csv.reader(file))[1:]

    def test_monitor_logs_own_turns_once_and_completes_the_party_after_leaving(self):
        day_one = ["Ход № 1.", system("59:05", "День начался."), "Ход № 1."]
        day_two = [*day_one, system("01:03", CLOSE_WARNING), "Ход № 2.", system("01:10", "Наступил день.")]
        day_three = [*day_two, system("03:08", CLOSE_WARNING), "Ход № 3.", system("03:14", "День начался.")]
        final = log_state(page([*day_three, system("05:16", CLOSE_WARNING)], finished=True))
        client = Mock()
        client.fetch_log_state.side_effect = [
            log_state(page(day_one)), log_state(page(day_two)), log_state(page(day_two)),
            log_state(page(day_three)), final, log_state(page(day_two, game_id=202)),
        ]
        worker = LogMonitorWorker(client)

        worker._party_state(game_state(), 0)
        self.assertFalse(self.path.exists())
        worker._party_state(game_state(), 1)
        worker._party_state(game_state(), 2)
        self.assertEqual(self.read_rows(), [["101", "1", "day", "1", "59:05", "01:03", "120", "-2000", "warning"]])
        worker._party_state(game_state(""), 3)
        with patch("core.workers.time.monotonic", return_value=3):
            worker._refresh_final(3)
        self.assertEqual(len(self.read_rows()), 2)
        worker._refresh_final(11)
        TurnClosureLog().record(final["log"])
        worker._party_state(game_state("202"), 12)
        self.assertEqual(self.read_rows(), [
            ["101", "1", "day", "1", "59:05", "01:03", "120", "-2000", "warning"],
            ["101", "2", "day", "1", "01:10", "03:08", "120", "-2000", "warning"],
            ["101", "3", "day", "1", "03:14", "05:16", "120", "2000", "warning"],
            ["202", "1", "day", "1", "59:05", "01:03", "120", "-2000", "warning"],
        ])

    def test_public_party_opened_in_calc_does_not_create_a_log(self):
        client = Mock()
        client.fetch_current_parties.return_value = {"ok": True, "parties": ()}
        client.fetch_display_name.return_value = {"ok": True, "nickname": "Гость"}
        client.fetch_log_state.return_value = log_state(page([
            "Ход № 1.", system("59:00", "День начался."), system("00:58", CLOSE_WARNING),
        ], game_id=202, street="Сумеречный переулок"))
        worker = CalcWorker(client, client)
        worker.set_request(0, (1, "202"))
        worker._poll(0)
        client.fetch_log_state.assert_called_once_with("202")
        self.assertFalse(self.path.exists())

    def test_records_night_timeout_and_skips_early_and_uncertain_boundaries(self):
        log = LogPageParser.parse(page([
            system("58:01", "Внимание! Длительность хода в данной партии — 1 минута."),
            system("59:00", "День начался."), "Ход № 1.", system("59:57", CLOSE_WARNING),
            "Ход № 2.", system("00:04", "Сферы влияния проснуться не успели."),
            system("00:07", "Ход якудзы."), system("01:05", CLOSE_WARNING),
            "Ход № 3.", system("01:12", "Наступил день."), system("02:10", "Договориться не смогли."),
            "Ход № 4.",
        ], finished=True))
        TurnClosureLog().record(log)
        self.assertEqual(self.read_rows(), [
            ["101", "2", "yakuza", "1", "00:07", "01:05", "60", "-2000", "warning"],
        ])

    def test_retries_writing_after_a_file_error(self):
        recorder = TurnClosureLog()
        log = LogPageParser.parse(page([
            "Ход № 1.", system("59:00", "День начался."), system("00:58", CLOSE_WARNING),
            system("01:04", "Наступила ночь. Ход мафии."),
        ]))
        with patch("core.turn_closures.get_user_data_path", side_effect=PermissionError("file is locked")):
            with self.assertLogs("core.turn_closures", level="WARNING"):
                recorder.record(log)
        recorder.record(log)
        self.assertEqual(self.read_rows(), [["101", "1", "day", "1", "59:00", "00:58", "120", "-2000", "warning"]])

    def test_interrupted_replace_keeps_old_rows_and_can_retry(self):
        recorder = TurnClosureLog()
        rows = ["Ход 1", system("59:00", "День начался."), system("00:58", CLOSE_WARNING)]
        first = LogPageParser.parse(page(rows, finished=True))
        following = LogPageParser.parse(page(rows, game_id=202, finished=True))
        self.assertTrue(recorder.record(first))
        expected = self.path.read_bytes()
        with patch.object(Path, "replace", side_effect=PermissionError("file is locked")), self.assertLogs("core.turn_closures", level="WARNING"):
            self.assertFalse(recorder.record(following))
        self.assertEqual(self.path.read_bytes(), expected)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertTrue(recorder.record(following))
        self.assertEqual([row[0] for row in self.read_rows()], ["101", "202"])
