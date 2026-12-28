from contextlib import closing, redirect_stdout
from hashlib import sha256
from io import StringIO
import gzip
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import archive_parser_corpus as full
import archive_parser_corpus_incremental as incremental


class IncrementalArchiveTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.corpus = self.root / "parser-corpus"
        self.corpus.mkdir()
        self.archive = self.root / "parser-corpus.zip"
        with closing(sqlite3.connect(self.corpus / "manifest.sqlite3")) as db:
            db.execute("CREATE TABLE logs(id INTEGER PRIMARY KEY, sha256 TEXT, day TEXT, status TEXT)")
            db.commit()
        self.add_game(101, b"first game")
        (self.corpus / "audit.json").write_text("old", encoding="utf-8")
        with redirect_stdout(StringIO()):
            full.archive(self.corpus, self.archive)
        self.base_hash = incremental.file_hash(self.archive)

    def add_game(self, gid, data):
        path = self.corpus / "html" / str(gid // 1000) / f"{gid}.html.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(data))
        with closing(sqlite3.connect(self.corpus / "manifest.sqlite3")) as db:
            db.execute("INSERT INTO logs VALUES (?,?,?,?)", (gid, sha256(data).hexdigest(), "2026-12-18", "saved"))
            db.commit()

    def test_append_preserves_old_game_and_replaces_manifest_and_changed_extra(self):
        self.add_game(102, b"new game")
        (self.corpus / "audit.json").write_text("new", encoding="utf-8")
        with redirect_stdout(StringIO()):
            incremental.archive_incremental(self.corpus, self.archive, self.base_hash)
        with zipfile.ZipFile(self.archive) as z:
            names = z.namelist()
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual(gzip.decompress(z.read("parser-corpus/html/0/101.html.gz")), b"first game")
            self.assertEqual(gzip.decompress(z.read("parser-corpus/html/0/102.html.gz")), b"new game")
            self.assertEqual(z.read("parser-corpus/audit.json"), b"new")
            self.assertIsNone(z.testzip())
            manifest = self.root / "embedded.sqlite3"
            manifest.write_bytes(z.read("parser-corpus/manifest.sqlite3"))
        with closing(sqlite3.connect(manifest.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM logs WHERE status='saved'").fetchone()[0], 2)

    def test_changed_base_hash_and_changed_old_game_preserve_archive(self):
        with self.assertRaisesRegex(ValueError, "does not match"):
            incremental.archive_incremental(self.corpus, self.archive, "0" * 64)
        self.assertEqual(incremental.file_hash(self.archive), self.base_hash)
        with closing(sqlite3.connect(self.corpus / "manifest.sqlite3")) as db:
            db.execute("UPDATE logs SET sha256='changed' WHERE id=101")
            db.commit()
        with self.assertRaisesRegex(ValueError, "changed or disappeared"):
            incremental.archive_incremental(self.corpus, self.archive, self.base_hash)
        self.assertEqual(incremental.file_hash(self.archive), self.base_hash)

    def test_corrupt_new_game_does_not_replace_archive(self):
        self.add_game(102, b"new game")
        (self.corpus / "html/0/102.html.gz").write_bytes(gzip.compress(b"wrong"))
        with self.assertRaisesRegex(ValueError, "does not match"):
            incremental.archive_incremental(self.corpus, self.archive, self.base_hash)
        self.assertEqual(incremental.file_hash(self.archive), self.base_hash)


if __name__ == "__main__":
    unittest.main()
