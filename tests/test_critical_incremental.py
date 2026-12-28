from contextlib import closing, redirect_stdout
from hashlib import sha256
from io import StringIO
import gzip
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import analyze_critical_corpus as analysis
import update_critical_corpus as incremental
from test_log_parser import page, system


class CriticalIncrementalTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.corpus = self.root / "corpus"
        self.corpus.mkdir()
        self.db = self.root / "signals.sqlite3"
        self.report = self.root / "report.json"
        self.rows = []
        with closing(sqlite3.connect(self.corpus / "manifest.sqlite3")) as manifest:
            manifest.execute("CREATE TABLE logs(id INTEGER PRIMARY KEY, sha256 TEXT, day TEXT, status TEXT)")
            manifest.commit()
        self.patch = patch.object(analysis, "CORPUS", self.corpus)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def add_game(self, gid, rows):
        data = page(rows, game_id=gid, finished=True).encode("utf-8")
        path = self.corpus / "html" / str(gid // 1000) / f"{gid}.html.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(data))
        record = (gid, sha256(data).hexdigest(), "2026-12-18")
        self.rows.append(record)
        with closing(sqlite3.connect(self.corpus / "manifest.sqlite3")) as manifest:
            manifest.execute("INSERT INTO logs VALUES (?,?,?,?)", (*record, "saved"))
            manifest.commit()
        return record

    def make_base(self):
        part = analysis.analyze_batch((self.rows[:], True))
        counts, after, before, after_by, before_by, samples, games, signals, errors = part
        self.assertFalse(errors)
        detector_hash = sha256((incremental.ROOT / "source/core/critical_info.py").read_bytes()).hexdigest()
        parser_hash = sha256((incremental.ROOT / "source/core/log_parser.py").read_bytes()).hexdigest()
        metadata = {"dataset_sha256": incremental.dataset_digest(self.rows), "selected": str(len(self.rows)),
                    "detector_sha256": detector_hash, "parser_sha256": parser_hash, "generated_at_utc": "test"}
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript(analysis.DB_SCHEMA)
            db.executemany("INSERT INTO metadata VALUES (?,?)", metadata.items())
            db.executemany("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?)", games)
            db.executemany("INSERT INTO signals(game_id,source_index,detected_index,source_at,detected_at,clock,actor,text,kind,role,targets_json,level,linked_index,reason,target_basis,result_cues_json,context_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", signals)
            db.commit()
        serial_boundary = lambda values: [{"boundary": k[0], "seconds_le": k[1], **v} for k, v in sorted(values.items())]
        report = {**metadata, "selected": len(self.rows), "errors": [], "counts": counts,
                  "whispers_after_previous_boundary_seconds_le": after,
                  "whispers_before_next_boundary_seconds_le": before,
                  "whispers_after_by_boundary": serial_boundary(after_by),
                  "whispers_before_by_boundary": serial_boundary(before_by), "samples": samples}
        self.report.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")

    def test_append_matches_a_full_replay_and_second_run_is_a_noop(self):
        self.add_game(101, [system("59:00", "Наступила ночь. Ход босса."),
                            "59:02 [Анна] я ком", system("59:05", "Анна что-то шепнула Борис."),
                            system("59:10", "Ход мафии.")])
        self.make_base()
        self.add_game(102, [system("59:00", "Наступила ночь. Ход босса."),
                            "59:02 [Борис] я врач", "59:03 [Анна] to[Борис] чиж"])
        expected = analysis.analyze_batch((self.rows[:], True))
        with redirect_stdout(StringIO()):
            self.assertEqual(incremental.update(self.corpus, self.db, self.report, 1), 0)
        result = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertEqual(result["counts"], expected[0])
        self.assertEqual(result["whispers_after_previous_boundary_seconds_le"], json.loads(json.dumps(expected[1])))
        self.assertEqual(result["whispers_before_next_boundary_seconds_le"], json.loads(json.dumps(expected[2])))
        self.assertEqual(result["selected"], 2)
        self.assertEqual(result["dataset_sha256"], incremental.dataset_digest(self.rows))
        with closing(sqlite3.connect(self.db)) as db:
            actual = db.execute("SELECT game_id,source_index,detected_index,source_at,detected_at,clock,actor,text,kind,role,targets_json,level,linked_index,reason,target_basis,result_cues_json,context_json FROM signals ORDER BY game_id,source_index,kind").fetchall()
        self.assertEqual(actual, sorted(expected[7], key=lambda row: (row[0], row[1], row[8])))
        before = (self.db.stat().st_mtime_ns, self.report.read_bytes())
        with redirect_stdout(StringIO()):
            self.assertEqual(incremental.update(self.corpus, self.db, self.report, 1), 0)
        self.assertEqual(before, (self.db.stat().st_mtime_ns, self.report.read_bytes()))

    def test_changed_existing_game_is_refused_without_replacing_outputs(self):
        self.add_game(101, ["59:02 [Анна] я ком"])
        self.make_base()
        before = (sha256(self.db.read_bytes()).hexdigest(), self.report.read_bytes())
        with closing(sqlite3.connect(self.corpus / "manifest.sqlite3")) as manifest:
            manifest.execute("UPDATE logs SET sha256='changed' WHERE id=101")
            manifest.commit()
        with self.assertRaisesRegex(ValueError, "changed or disappeared"):
            incremental.update(self.corpus, self.db, self.report, 1)
        self.assertEqual(before, (sha256(self.db.read_bytes()).hexdigest(), self.report.read_bytes()))

    def test_bad_new_log_does_not_replace_the_verified_base(self):
        self.add_game(101, ["59:02 [Анна] я ком"])
        self.make_base()
        self.add_game(102, ["59:03 [Борис] я врач"])
        path = self.corpus / "html" / "0" / "102.html.gz"
        path.write_bytes(gzip.compress(b"different content"))
        before = (sha256(self.db.read_bytes()).hexdigest(), self.report.read_bytes())
        with self.assertRaisesRegex(ValueError, "failed analysis"):
            incremental.update(self.corpus, self.db, self.report, 1)
        self.assertEqual(before, (sha256(self.db.read_bytes()).hexdigest(), self.report.read_bytes()))

    def test_parallel_cli_reads_the_selected_corpus(self):
        self.add_game(101, ["59:02 [Анна] я ком"])
        self.make_base()
        self.add_game(102, ["59:03 [Борис] я врач"])
        completed = subprocess.run([sys.executable, str(incremental.ROOT / "scripts/update_critical_corpus.py"),
                                    "--corpus", str(self.corpus), "--db", str(self.db), "--report", str(self.report),
                                    "--jobs", "2"], capture_output=True, text=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(self.report.read_text(encoding="utf-8"))["selected"], 2)


if __name__ == "__main__":
    unittest.main()
