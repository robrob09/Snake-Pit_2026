from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from archive_parser_corpus import archive


class CorpusArchiveTests(unittest.TestCase):
    def test_existing_archive_is_replaced_only_after_verified_snapshot(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "parser-corpus"
            source.mkdir()
            with closing(sqlite3.connect(source / "manifest.sqlite3")) as db:
                db.execute("CREATE TABLE logs (id INTEGER)")
                db.execute("INSERT INTO logs VALUES (17)")
                db.commit()
            (source / "fetch.lock").touch()
            (source / "manifest.sqlite3-shm").write_bytes(b"transient")
            (source / "pending.part").write_bytes(b"transient")
            (source / "data.html.gz").write_bytes(b"saved data")
            destination = root / "parser-corpus.zip"
            destination.write_bytes(b"old archive")
            archive(source, destination)
            with zipfile.ZipFile(destination) as saved:
                names = set(saved.namelist())
                self.assertIn("parser-corpus/manifest.sqlite3", names)
                self.assertEqual(saved.read("parser-corpus/data.html.gz"), b"saved data")
                self.assertNotIn("parser-corpus/fetch.lock", names)
                self.assertNotIn("parser-corpus/fetch.lock-journal", names)
                self.assertNotIn("parser-corpus/manifest.sqlite3-shm", names)
                self.assertNotIn("parser-corpus/pending.part", names)
                snapshot = root / "snapshot.sqlite3"
                snapshot.write_bytes(saved.read("parser-corpus/manifest.sqlite3"))
            with closing(sqlite3.connect(snapshot)) as db:
                self.assertEqual(db.execute("SELECT id FROM logs").fetchall(), [(17,)])

    def test_snapshot_failure_leaves_the_existing_archive_intact(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "parser-corpus"
            source.mkdir()
            destination = root / "parser-corpus.zip"
            destination.write_bytes(b"old archive")
            with self.assertRaises(sqlite3.Error):
                archive(source, destination)
            self.assertEqual(destination.read_bytes(), b"old archive")


if __name__ == "__main__":
    unittest.main()
