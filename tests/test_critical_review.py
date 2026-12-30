from contextlib import closing, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_critical_review as evaluation
import evaluate_critical_whole_games as whole_evaluation
import sample_critical_review as sampling
import sample_critical_whole_games as whole_games


class CriticalReviewTests(unittest.TestCase):
    def test_blind_timeline_excludes_private_and_night_rows(self):
        def row(index, kind, hidden=False):
            return SimpleNamespace(index=index, clock="00:01", at=1, kind=kind, actor="Аня",
                                   target="Боря", reason="", text="row", night_detail=hidden)
        log = SimpleNamespace(events=[row(0, "chat"), row(1, "check", True), row(2, "private_chat"),
                                      row(3, "whisper"), row(4, "phase")],
                              picture_players=[SimpleNamespace(name="Аня", role="commissioner")])
        timeline = whole_games.public_timeline(log)
        self.assertEqual([item["index"] for item in timeline], [0, 3, 4])
        self.assertNotIn("role", timeline[0])

    def test_whole_game_review_requires_matching_index_and_public_sources(self):
        sample = {"dataset_sha256": "dataset", "detector_sha256": "detector", "parser_sha256": "parser",
                  "sample_sha256": sha256(b"1\thtml-digest\t2026-01-01\n").hexdigest(),
                  "games": [{"game_id": 1, "day": "2026-01-01", "reviewed": True,
                  "events": [{"index": 2, "kind": "chat", "text": "я ком"}],
                  "annotations": [{"index": 2, "importance": "yes", "meaning": "claim"}]}]}
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE metadata(key TEXT,value TEXT)")
            db.executemany("INSERT INTO metadata VALUES (?,?)", [("dataset_sha256", "dataset"),
                           ("detector_sha256", "detector"), ("parser_sha256", "parser")])
            db.execute("CREATE TABLE games(id INTEGER, sha256 TEXT, day TEXT)")
            db.execute("INSERT INTO games VALUES (1,'html-digest','2026-01-01')")
            db.execute("CREATE TABLE signals(game_id INTEGER, source_index INTEGER, detected_index INTEGER, kind TEXT, level TEXT)")
            db.execute("INSERT INTO signals VALUES (1,2,2,'role_claim','high')")
            result = whole_evaluation.evaluate(sample, db)
            self.assertEqual(result["counts"]["yes_any_candidate"], 1)
            self.assertEqual(result["counts"]["yes_immediate_candidate"], 1)
            db.execute("UPDATE metadata SET value='changed' WHERE key='detector_sha256'")
            with self.assertRaises(ValueError):
                whole_evaluation.evaluate(sample, db)
            replay = whole_evaluation.evaluate(sample, db, replay_development=True)
            self.assertTrue(replay["replay_development"])
            self.assertEqual(replay["source_detector_sha256"], "detector")
            self.assertEqual(replay["metadata"]["detector_sha256"], "changed")
            db.execute("UPDATE metadata SET value='detector' WHERE key='detector_sha256'")
            db.execute("UPDATE metadata SET value='extended' WHERE key='dataset_sha256'")
            with self.assertRaises(ValueError):
                whole_evaluation.evaluate(sample, db)
            self.assertTrue(whole_evaluation.evaluate(sample, db, allow_corpus_extension=True)["allow_corpus_extension"])
            db.execute("UPDATE games SET sha256='different' WHERE id=1")
            with self.assertRaises(ValueError):
                whole_evaluation.evaluate(sample, db, allow_corpus_extension=True)
            db.execute("UPDATE games SET sha256='html-digest' WHERE id=1")
            db.execute("UPDATE metadata SET value='dataset' WHERE key='dataset_sha256'")
            db.execute("INSERT INTO signals VALUES (1,3,3,'role_claim','high')")
            with self.assertRaises(ValueError):
                whole_evaluation.evaluate(sample, db)

    def test_whole_game_review_distinguishes_delayed_detection_and_rejects_hidden_detection(self):
        sample = {"dataset_sha256": "dataset", "detector_sha256": "detector", "parser_sha256": "parser",
                  "sample_sha256": sha256(b"1\thtml-digest\t2026-01-01\n").hexdigest(),
                  "games": [{"game_id": 1, "day": "2026-01-01", "reviewed": True,
                  "events": [{"index": 2, "kind": "chat", "text": "маф", "at": 20},
                             {"index": 4, "kind": "chat", "text": "я ком", "at": 50}],
                  "annotations": [{"index": 2, "importance": "yes", "meaning": "possible check"}]}]}
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE metadata(key TEXT,value TEXT)")
            db.executemany("INSERT INTO metadata VALUES (?,?)", [("dataset_sha256", "dataset"),
                           ("detector_sha256", "detector"), ("parser_sha256", "parser")])
            db.execute("CREATE TABLE games(id INTEGER, sha256 TEXT, day TEXT)")
            db.execute("INSERT INTO games VALUES (1,'html-digest','2026-01-01')")
            db.execute("CREATE TABLE signals(game_id INTEGER, source_index INTEGER, detected_index INTEGER, kind TEXT, level TEXT)")
            db.execute("INSERT INTO signals VALUES (1,2,4,'retrospective_check_candidate','review')")
            result = whole_evaluation.evaluate(sample, db)
            self.assertEqual(result["counts"]["yes_any_candidate"], 1)
            self.assertEqual(result["counts"]["yes_delayed_only"], 1)
            self.assertEqual(result["counts"].get("yes_immediate_candidate", 0), 0)
            self.assertEqual(result["delayed_only_seconds"]["yes"]["median"], 30)
            db.execute("UPDATE signals SET detected_index=3")
            with self.assertRaises(ValueError):
                whole_evaluation.evaluate(sample, db)
            db.execute("UPDATE signals SET detected_index=1")
            with self.assertRaises(ValueError):
                whole_evaluation.evaluate(sample, db)

    def test_semantic_review_separates_row_kind_role_and_possible_target(self):
        sample = {"dataset_sha256": "dataset", "detector_sha256": "detector", "parser_sha256": "parser",
                  "sample_sha256": sha256(b"1\thtml-digest\t2026-01-01\n").hexdigest(),
                  "games": [{"game_id": 1, "day": "2026-01-01", "reviewed": True,
                  "events": [{"index": 2, "kind": "chat", "text": "я ком", "at": 20},
                             {"index": 3, "kind": "chat", "text": "Боря чиж", "at": 21},
                             {"index": 4, "kind": "phase", "text": "день", "at": 30}],
                  "annotations": [
                      {"index": 2, "importance": "yes", "meaning": "claim", "semantic_groups": [
                          {"meaning": "commissioner", "kinds": ["role_claim"], "role": "commissioner"}]},
                      {"index": 3, "importance": "yes", "meaning": "check", "semantic_groups": [
                          {"meaning": "possible check", "kinds": ["weak_check", "retrospective_check_candidate"],
                           "target": "Боря", "result_families": ["honest"], "result_negated": False}]}]}]}
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE metadata(key TEXT,value TEXT)")
            db.executemany("INSERT INTO metadata VALUES (?,?)", [("dataset_sha256", "dataset"),
                           ("detector_sha256", "detector"), ("parser_sha256", "parser")])
            db.execute("CREATE TABLE games(id INTEGER, sha256 TEXT, day TEXT)")
            db.execute("INSERT INTO games VALUES (1,'html-digest','2026-01-01')")
            db.execute("""CREATE TABLE signals(game_id INTEGER, source_index INTEGER, detected_index INTEGER,
                       kind TEXT, level TEXT, role TEXT, targets_json TEXT, target_basis TEXT, result_cues_json TEXT)""")
            db.executemany("INSERT INTO signals VALUES (?,?,?,?,?,?,?,?,?)", [
                (1, 2, 2, "role_claim", "high", "doctor", "[]", "", "[]"),
                (1, 3, 3, "weak_check", "review", "", '["Маша"]', "address_only", '[{"family":"honest","negated":false}]'),
                (1, 3, 4, "retrospective_check_candidate", "review", "commissioner", '["Боря"]', "address_only", '[{"family":"honest","negated":false}]')])
            result = whole_evaluation.evaluate(sample, db)
            self.assertEqual(result["counts"]["yes_any_candidate"], 2)
            semantic = result["semantic_groups"]["counts"]
            self.assertEqual(semantic["groups"], 2)
            self.assertEqual(semantic["matched_groups"], 1)
            self.assertEqual(semantic["target_matched_groups"], 1)
            self.assertEqual(semantic["target_delayed_only_groups"], 1)
            self.assertEqual(len(result["semantic_groups"]["missing"]), 1)
            db.execute("UPDATE signals SET role='commissioner' WHERE source_index=2")
            db.execute("UPDATE signals SET targets_json='[\"Боря\"]' WHERE kind='weak_check'")
            semantic = whole_evaluation.evaluate(sample, db)["semantic_groups"]["counts"]
            self.assertEqual(semantic["matched_groups"], 2)
            self.assertEqual(semantic["target_immediate_groups"], 1)
            db.execute("UPDATE signals SET result_cues_json='[{\"family\":\"mafia\",\"negated\":false}]' WHERE source_index=3")
            semantic = whole_evaluation.evaluate(sample, db)["semantic_groups"]["counts"]
            self.assertEqual(semantic["matched_groups"], 1)
            db.execute("DROP TABLE signals")
            db.execute("CREATE TABLE signals(game_id INTEGER, source_index INTEGER, detected_index INTEGER, kind TEXT, level TEXT)")
            with self.assertRaises(ValueError):
                whole_evaluation.evaluate(sample, db)

    def test_linked_context_never_exposes_hidden_or_future_rows(self):
        log = SimpleNamespace(events=[SimpleNamespace(index=0, clock="00:01", kind="chat", actor="Аня", text="ты врач?", night_detail=False),
                                      SimpleNamespace(index=1, clock="00:02", kind="check", actor="Аня", text="скрытая", night_detail=True),
                                      SimpleNamespace(index=2, clock="00:03", kind="chat", actor="Боря", text="нет", night_detail=False)])
        self.assertEqual(sampling.linked_public_event(log, 0, 2), [0, "00:01", "chat", "Аня", "ты врач?"])
        self.assertIsNone(sampling.linked_public_event(log, 2, 0))
        with self.assertRaises(ValueError):
            sampling.linked_public_event(log, 1, 2)

    def test_date_selection_is_inclusive_and_parameterized(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE games(id INTEGER, day TEXT)")
            db.executemany("INSERT INTO games VALUES (?,?)", [(1, "2025-12-31"), (2, "2026-01-01"), (3, "2026-12-15"), (4, "2026-12-16")])
            where, params = sampling.game_day_filter("2026-01-01", "2026-12-15")
            selected = db.execute("SELECT id FROM games g WHERE " + where, params).fetchall()
        self.assertEqual(selected, [(2,), (3,)])

    def test_entire_previously_reviewed_games_are_excluded(self):
        review = {"strata": {"one": {"sample": [{"game_id": 12}, {"game_id": 13}]},
                             "two": {"sample": [{"game_id": 12}, {"game_id": 14}]}}}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "development.json"
            path.write_text(json.dumps(review), encoding="utf-8")
            excluded = sampling.reviewed_game_ids([path])
        self.assertEqual(excluded, {12, 13, 14})
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE games(id INTEGER, day TEXT)")
            db.executemany("INSERT INTO games VALUES (?,?)", [(12, "2026-01-01"), (15, "2026-01-01")])
            db.execute("CREATE TEMP TABLE excluded_games(id INTEGER PRIMARY KEY)")
            db.executemany("INSERT INTO excluded_games VALUES (?)", ((gid,) for gid in excluded))
            rows = db.execute("SELECT g.id FROM games g WHERE NOT EXISTS (SELECT 1 FROM excluded_games e WHERE e.id=g.id)").fetchall()
        self.assertEqual(rows, [(15,)])

    def test_unlabelled_and_uncertain_items_are_not_counted_as_correct(self):
        review = {"metadata": {}, "sampling": "test", "strata": {"example": {"population_games": 10,
                  "sample": [{"game_id": 1, "targets": ["A"], "annotation": {"importance": "yes", "target_correct": True}},
                             {"game_id": 2, "targets": ["B"], "annotation": {"importance": "no", "target_correct": False}},
                             {"game_id": 3, "annotation": {"importance": "uncertain", "target_correct": None}},
                             {"game_id": 4, "annotation": {"importance": None, "target_correct": None}}]}}}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "review.json"
            path.write_text(json.dumps(review), encoding="utf-8")
            output = StringIO()
            with patch.object(sys, "argv", ["evaluate_critical_review.py", str(path)]), redirect_stdout(output):
                evaluation.main()
            result = json.loads(output.getvalue())["strata"]["example"]
        self.assertEqual(result["labels"], {"yes": 1, "no": 1, "uncertain": 1, "unlabelled": 1})
        self.assertEqual(result["yes_among_decisive"], 0.5)
        self.assertEqual(result["target_labels"], {"correct": 1, "incorrect": 1})
        self.assertLess(result["yes_wilson_95"][0], 0.5)
        self.assertGreater(result["yes_wilson_95"][1], 0.5)


if __name__ == "__main__":
    unittest.main()
