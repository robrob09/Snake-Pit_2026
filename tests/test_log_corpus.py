from datetime import date
import gzip
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from log_corpus import Downloader, log_path, save_log
from check_log_corpus import _freeze_replay
from core.freeze import _FreezeWindow
from test_freeze_evidence import screenshot_game
from test_log_integration import response


class CorpusTests(unittest.TestCase):
    def test_public_replay_detects_the_old_jardani_regression(self):
        log = screenshot_game(4720278)
        _, checks, _, errors, _ = _freeze_replay(log, check_turns=True)
        self.assertGreater(checks["activity/same_second/chat"], 0)
        self.assertFalse(errors, errors)

        def strictly_later(window, event):
            return window.evidence_after is not None and event.at > window.evidence_after

        with patch.object(_FreezeWindow, "contains_activity", strictly_later):
            prior_errors = _freeze_replay(log, check_turns=True)[3]
        self.assertTrue(any("active player 'Jardani'" in error for error in prior_errors), prior_errors)

    def test_download_keeps_exact_bytes_and_resumes_from_saved_html(self):
        downloader = Mock()
        html = '<title>Лог партии № 1</title><h3><small>завершена 2022-07-01 18:30:00</small></h3><div id="log_chat"></div>'.encode()
        downloader.get.return_value = html
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bounds = date(2022, 1, 1), date(2022, 12, 31)
            expected = "2022-07-01", sha256(html).hexdigest(), len(html)
            self.assertEqual(save_log(downloader, root, 1, *bounds), expected)
            self.assertEqual(gzip.decompress(log_path(root, 1).read_bytes()), html)
            self.assertEqual(save_log(downloader, root, 1, *bounds), expected)
            downloader.get.assert_called_once_with("/log/1")
            self.assertFalse(log_path(root, 1).with_suffix(".part").exists())

    def test_archive_download_reduces_rate_on_retry_after(self):
        downloader = Downloader(4.0)
        downloader._pace = Mock()
        downloader.stopping.wait = Mock(return_value=False)
        downloader.local.session = Mock()
        limited = response(429, "")
        limited.headers["Retry-After"] = "30"
        downloader.local.session.get.side_effect = [limited, response(200, "valid")]
        self.assertEqual(downloader.get("/log/1"), b"valid")
        self.assertEqual(downloader.rate, 2.0)
        self.assertGreater(downloader.paused_until, 0)


if __name__ == "__main__":
    unittest.main()
