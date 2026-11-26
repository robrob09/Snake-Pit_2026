from datetime import date
import gzip
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from log_corpus import Downloader, log_path, save_log
from test_log_integration import response


class CorpusTests(unittest.TestCase):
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
