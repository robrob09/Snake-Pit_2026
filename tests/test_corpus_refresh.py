from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from log_corpus import SCHEMA, _fetch


class StubDownloader:
    def batch(self, pool, items, operation):
        self.days = list(items)
        for day in self.days:
            yield day, [], None


class CorpusRefreshTests(unittest.TestCase):
    def test_existing_days_are_rechecked_only_on_request(self):
        for refresh, expected in ((False, [date(2022, 1, 2)]), (True, [date(2022, 1, 2), date(2022, 1, 1)])):
            with self.subTest(refresh=refresh), closing(sqlite3.connect(":memory:")) as db:
                db.executescript(SCHEMA)
                db.execute("INSERT INTO days VALUES ('2022-01-01', 'saved', '')")
                downloader = StubDownloader()
                args = SimpleNamespace(limit=None, index_only=True, refresh_index=refresh,
                                       first=date(2022, 1, 1), last=date(2022, 1, 2))
                _fetch(db, downloader, None, args)
                self.assertEqual(downloader.days, expected)


if __name__ == "__main__":
    unittest.main()
