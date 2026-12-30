"""The offline roster-based research index covers public day and night rows."""

from contextlib import closing
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import index_critical_role_utterances as offline
import summarize_critical_role_utterances as summary


def event(index, kind, at, actor="", text="", target="", reason="", hidden=False):
    return SimpleNamespace(index=index, kind=kind, at=at, actor=actor, text=text, target=target,
                           reason=reason, clock=f"{at // 60:02}:{at % 60:02}", night_detail=hidden)


class OfflinePoliceUtteranceTests(unittest.TestCase):
    def test_extracts_late_public_messages_and_does_not_read_private_content(self):
        log = SimpleNamespace(picture_players=[SimpleNamespace(name="Аня", role="commissioner"),
                                                SimpleNamespace(name="Боря", role="sergeant"),
                                                SimpleNamespace(name="Вася", role="mafia")],
                              events=[event(0, "phase", 0, reason="prepare"),
                                      event(1, "chat", 1, actor="Аня", text="я ком"),
                                      event(2, "phase", 10, reason="day"),
                                      event(3, "private_chat", 11, actor="Аня", text="секрет"),
                                      event(4, "chat", 15, actor="Аня", text="to[Боря] чч"),
                                      event(5, "chat", 16, actor="Вася", text="я ком"),
                                      event(6, "whisper", 95, actor="Аня", target="Боря", text="системный шепот"),
                                      event(7, "chat", 96, actor="Аня", text="скрытая", hidden=True),
                                      event(8, "close", 100),
                                      event(9, "phase", 101, reason="night"),
                                      event(10, "chat", 165, actor="Аня", text="крыса чиж"),
                                      event(11, "chat", 180, actor="Боря", text="маф"),
                                      event(12, "phase", 200, reason="day"),
                                      event(13, "chat", 250, actor="Аня", text="откат")])
        player_count, rows, vocabulary = offline.extract_public_police(log, 123)
        self.assertEqual(player_count, 2)
        self.assertEqual([row[1] for row in rows], [1, 4, 6, 10, 11, 13])
        by_index = {row[1]: row for row in rows}
        self.assertEqual((by_index[10][4], by_index[10][5], by_index[10][8]), ("commissioner", "night", 64))
        self.assertEqual((by_index[13][5], by_index[13][8]), ("day", 50))
        self.assertEqual(by_index[6][9], 5)
        self.assertEqual(by_index[6][12], "")
        self.assertNotIn(("day", "секрет"), vocabulary)
        self.assertNotIn(("day", "скрытая"), vocabulary)
        self.assertEqual(vocabulary[("night", "чиж")], 1)

    def test_future_boundary_is_annotated_only_in_this_offline_index(self):
        log = SimpleNamespace(picture_players=[SimpleNamespace(name="Аня", role="commissioner")],
                              events=[event(0, "phase", 0, reason="day"),
                                      event(1, "chat", 8, actor="Аня", text="маф"),
                                      event(2, "phase", 9, reason="night", hidden=True),
                                      event(3, "phase", 15, reason="night")])
        _, rows, _ = offline.extract_public_police(log, 1)
        self.assertEqual(rows[0][9], 7)
        self.assertEqual(rows[0][5], "day")

    def test_summary_separates_immediate_and_retroactive_check_candidates(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("ATTACH DATABASE ':memory:' AS candidates")
            db.execute("CREATE TABLE utterances(game_id,source_index,kind,final_role_proxy,phase,since_boundary,check_word,result_word)")
            db.execute("CREATE TABLE candidates.signals(game_id,source_index,detected_index,kind)")
            db.executemany("INSERT INTO utterances VALUES (?,?,?,?,?,?,?,?)", [
                (1, 2, "chat", "commissioner", "night", 70, 0, 1),
                (1, 3, "chat", "commissioner", "night", 80, 0, 1),
                (1, 4, "chat", "commissioner", "night", 81, 1, 0)])
            db.executemany("INSERT INTO candidates.signals VALUES (?,?,?,?)", [
                (1, 2, 5, "retrospective_check_candidate"),
                (1, 3, 3, "possible_check"),
                (1, 3, 7, "check_conflict"),
                (1, 4, 4, "check_request")])
            row = summary.phase_rows(db)[0]
        self.assertEqual(row["public_chat_rows"], 3)
        self.assertEqual(row["immediate_check_candidate_rows"], 1)
        self.assertEqual(row["later_check_candidate_rows"], 2)
        self.assertEqual(row["immediate_check_plan_request_or_denial_rows"], 1)

    def test_feature_fingerprint_ignores_unrelated_rules_but_detects_lexicon_changes(self):
        assignments = sorted(offline.FEATURE_SOURCE_NAMES - {"_normal", "_plain"})
        source = "\n".join(f"{name} = 1" for name in assignments) + "\ndef _normal(x):\n return x\ndef _plain(x):\n return x\n"
        before = offline.feature_fingerprint_text(source)
        self.assertEqual(before, offline.feature_fingerprint_text(source + "\nunrelated_rule = 2\n"))
        self.assertNotEqual(before, offline.feature_fingerprint_text(source.replace("RESULT = 1", "RESULT = 2")))


if __name__ == "__main__":
    unittest.main()
