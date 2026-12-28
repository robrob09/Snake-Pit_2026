from dataclasses import replace
from types import SimpleNamespace
import unittest

from core.critical_monitor import CriticalInfoMonitor
from core.log_parser import LogEvent


def item(index, kind, text="", actor="", target="", at=100, reason="", night_detail=False):
    return LogEvent(index, kind, text, at, actor=actor, target=target, reason=reason, night_detail=night_detail)


def snapshot(events, game_id="101", complete=True):
    return SimpleNamespace(game_id=game_id, complete=complete, players=("Аня", "Боря"), events=tuple(events))


class CriticalMonitorTests(unittest.TestCase):
    def test_initial_history_is_not_a_new_notification(self):
        monitor = CriticalInfoMonitor()
        rows = [item(0, "phase", reason="day"), item(1, "chat", "я ком", "Аня", at=101)]
        initial = monitor.update(snapshot(rows))
        self.assertEqual(initial.status, "initial")
        self.assertTrue(any(x.signal.kind == "role_claim" for x in initial.history))
        self.assertFalse(initial.notifications)
        self.assertFalse(monitor.update(snapshot(rows)).notifications)

    def test_hidden_insertions_do_not_duplicate_history_and_indices_are_remapped(self):
        monitor = CriticalInfoMonitor()
        phase = item(0, "phase", reason="night")
        claim = item(1, "chat", "я ком", "Аня", at=101)
        monitor.update(snapshot([phase, claim]))
        hidden = item(1, "check", actor="Аня", target="Боря", at=100, night_detail=True)
        shifted = replace(claim, index=2)
        unchanged = monitor.update(snapshot([phase, hidden, shifted]))
        self.assertEqual(unchanged.status, "unchanged")
        self.assertEqual(unchanged.history[0].source_index, 2)
        self.assertFalse(unchanged.notifications)
        result = item(3, "chat", "to[Боря] маф", "Аня", at=102)
        new = monitor.update(snapshot([phase, hidden, shifted, result]))
        self.assertEqual(new.status, "incremental")
        self.assertEqual([(x.signal.kind, x.source_index) for x in new.notifications], [("possible_check", 3)])

    def test_public_insertion_replays_without_repeating_an_old_claim(self):
        monitor = CriticalInfoMonitor()
        phase = item(0, "phase", reason="day")
        claim = item(1, "chat", "я ком", "Аня", at=102)
        monitor.update(snapshot([phase, claim]))
        inserted = item(1, "chat", "я врач", "Боря", at=101)
        revised = monitor.update(snapshot([phase, inserted, replace(claim, index=2)]))
        self.assertEqual(revised.status, "replayed")
        self.assertEqual([(x.signal.actor, x.signal.role) for x in revised.notifications], [("Боря", "doctor")])
        self.assertEqual(len(revised.history), 2)

    def test_corrected_hour_replays_state_without_realerting_same_line(self):
        monitor = CriticalInfoMonitor()
        rows = [item(0, "phase", reason="night", at=3599), item(1, "chat", "я ком", "Аня", at=3600)]
        monitor.update(snapshot(rows))
        shifted = [replace(row, at=row.at + 3600) for row in rows]
        result = monitor.update(snapshot(shifted))
        self.assertEqual(result.status, "replayed")
        self.assertFalse(result.notifications)
        self.assertEqual(len(result.history), 1)

    def test_shorter_snapshot_is_stale_and_next_extension_is_still_incremental(self):
        monitor = CriticalInfoMonitor()
        rows = [item(0, "phase", reason="day"), item(1, "chat", "я ком", "Аня", at=101)]
        monitor.update(snapshot(rows))
        self.assertEqual(monitor.update(snapshot(rows[:1])).status, "stale")
        rows.append(item(2, "chat", "я врач", "Боря", at=102))
        result = monitor.update(snapshot(rows))
        self.assertEqual(result.status, "incremental")
        self.assertEqual([(x.signal.actor, x.signal.role) for x in result.notifications], [("Боря", "doctor")])

    def test_question_and_delayed_whisper_survive_across_snapshots(self):
        monitor = CriticalInfoMonitor()
        rows = [item(0, "phase", reason="commissioner", at=3590)]
        monitor.update(snapshot(rows))
        rows.append(item(1, "chat", "to[Боря] ты врач?", "Аня", at=3595))
        monitor.update(snapshot(rows))
        rows.append(item(2, "chat", "нет", "Боря", at=3601))
        result = monitor.update(snapshot(rows))
        self.assertEqual([(x.signal.kind, x.signal.role) for x in result.notifications], [("role_denial", "doctor")])
        rows.append(item(3, "whisper", actor="Аня", target="Боря", at=3620))
        self.assertFalse(monitor.update(snapshot(rows)).notifications)
        rows.append(item(4, "phase", reason="boss", at=3624))
        result = monitor.update(snapshot(rows))
        self.assertEqual([(x.signal.kind, x.source_index, x.detected_index) for x in result.notifications],
                         [("transition_whisper", 3, 4)])

    def test_incomplete_snapshots_and_new_games_are_not_alerted_as_new_history(self):
        monitor = CriticalInfoMonitor()
        self.assertEqual(monitor.update(snapshot([], complete=False)).status, "incomplete")
        monitor.update(snapshot([item(0, "chat", "я ком", "Аня")]))
        result = monitor.update(snapshot([item(0, "chat", "я врач", "Боря")], game_id="102"))
        self.assertEqual(result.status, "initial")
        self.assertFalse(result.notifications)
        self.assertEqual(result.history[0].signal.role, "doctor")

    def test_old_night_result_is_not_alerted_until_public_claim_and_never_duplicated(self):
        monitor = CriticalInfoMonitor()
        phase = item(0, "phase", reason="night", at=100)
        old = item(1, "chat", "маф", "Аня", at=150)
        initial = monitor.update(snapshot([phase, old]))
        self.assertFalse(any(x.signal.kind == "retrospective_check_candidate" for x in initial.history))
        claim = item(2, "chat", "я ком", "Аня", at=160)
        result = monitor.update(snapshot([phase, old, claim]))
        retro = [x for x in result.notifications if x.signal.kind == "retrospective_check_candidate"]
        self.assertEqual([(x.source_index, x.detected_index) for x in retro], [(1, 2)])
        hidden = item(1, "check", actor="Аня", target="Боря", at=140, night_detail=True)
        refreshed = monitor.update(snapshot([phase, hidden, replace(old, index=2), replace(claim, index=3)]))
        self.assertFalse(refreshed.notifications)
        retro = [x for x in refreshed.history if x.signal.kind == "retrospective_check_candidate"]
        self.assertEqual([(x.source_index, x.detected_index) for x in retro], [(2, 3)])


if __name__ == "__main__":
    unittest.main()
