import csv
import json
import multiprocessing
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from core import paths
from core.auth_store import AuthStore
from core.settings_store import SettingsStore
from core.turn_closures import FILENAME, TimingCsv, _FIELDS, export_logs
from ui.anti_afk_messages_editor import AntiAfkMessagesEditorDialog
from ui.main_window import MainWindow
from ui.party_sound import PartyStartSound


def row(party):
    return (str(party), "1", "day", "1", 120, 119000, 1000, 900, 1100, 1, 119001, 4, 5, 200, 201)


def write_batch(folder, start, ready):
    with patch("core.paths.get_app_data_dir", return_value=folder):
        ready.wait(timeout=20)
        store = SettingsStore(folder / "settings.json")
        if start % 2:
            store.save_language("ru")
        else:
            store.save_emergency_key(Qt.Key_F9)
        journal = TimingCsv(FILENAME, _FIELDS, 4)
        for i in range(12):
            if not journal.record([row(1), row(start * 100 + i)]):
                raise RuntimeError("Could not save batch")


class UserDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.legacy = self.root / "old" / "AppData"
        self.legacy.mkdir(parents=True)
        for mock in (patch("core.paths.QStandardPaths.writableLocation", return_value=str(self.root)),
                     patch("core.paths._legacy_dir", return_value=self.legacy)):
            mock.start()
            self.addCleanup(mock.stop)
        self.data = paths.get_app_data_dir()
        self.csv = self.data / FILENAME

    def test_user_paths_and_resources_use_standard_locations(self):
        self.assertEqual(self.data, self.root / "SnakePit")
        for filename in ("", "..", "sub/file", "../file", str(self.csv)):
            with self.assertRaises(ValueError):
                paths.get_user_data_path(filename)
        self.assertTrue(paths.get_resource_path("resources/icons/icon.svg").is_file())

    def test_migration_is_selective_and_does_not_restore_cleared_auth(self):
        old = {
            "auth.json": b'{"login":"local","password":"sample"}',
            "settings.json": b'{"language":"ru"}',
            "anti_afk_messages.json": b'["custom"]',
            "party-start.mp3": b"custom mp3",
            FILENAME: b"old rows\r\n",
            "other.csv": b"unrelated",
        }
        for name, content in old.items():
            (self.legacy / name).write_bytes(content)
        self.csv.write_bytes(b"current rows\n")
        paths.migrate_legacy_data()
        self.assertEqual(self.csv.read_bytes(), b"current rows\n")
        self.assertFalse((self.data / "other.csv").exists())
        for name in ("settings.json", "auth.json", "anti_afk_messages.json", "party-start.mp3"):
            self.assertEqual((self.data / name).read_bytes(), old[name])
            if os.name == "posix":
                self.assertEqual((self.data / name).stat().st_mode & 0o077, 0)
        auth = AuthStore(self.data / "auth.json")
        auth.clear()
        self.csv.unlink()
        paths.migrate_legacy_data()
        self.assertIsNone(auth.load())
        self.assertFalse(self.csv.exists())
        for name, content in old.items():
            self.assertEqual((self.legacy / name).read_bytes(), content)

    def test_failed_migration_can_retry_without_partial_files(self):
        (self.legacy / FILENAME).write_bytes(b"original\r\n")
        (self.legacy / "settings.json").write_bytes(b"{}")
        settings = self.data / "settings.json"
        settings.write_bytes(b'{"language":"en"}')
        with patch("core.paths.shutil.copyfileobj", side_effect=OSError), self.assertRaises(OSError):
            paths.migrate_legacy_data()
        self.assertEqual(list(self.data.iterdir()), [settings])
        paths.migrate_legacy_data()
        self.assertEqual(self.csv.read_bytes(), b"original\r\n")
        self.assertEqual(settings.read_bytes(), b'{"language":"en"}')

    def test_external_file_created_during_migration_wins(self):
        (self.legacy / FILENAME).write_bytes(b"old")

        def copy_with_race(source, target):
            target.write(source.read())
            self.csv.write_bytes(b"new")

        with patch("core.paths.shutil.copyfileobj", side_effect=copy_with_race):
            paths.migrate_legacy_data()
        self.assertEqual(self.csv.read_bytes(), b"new")

    def test_stale_message_editor_cannot_replace_newer_edits(self):
        path = self.data / "anti_afk_messages.json"
        path.write_text('["old"]')
        first, second = [AntiAfkMessagesEditorDialog(str(path), []) for _ in range(2)]
        for editor in first, second:
            self.addCleanup(editor.deleteLater)
        first.editor.setPlainText('["updated"]')
        self.assertTrue(first._save_current_content())
        second.editor.setPlainText('["stale"]')
        self.assertFalse(second._save_current_content())
        self.assertEqual(json.loads(path.read_text()), ["updated"])

    @unittest.skipUnless(os.name == "posix", "Symlinks require privileges on Windows")
    def test_migration_and_export_reject_symlinks(self):
        private = self.root / "private"
        private.write_bytes(b"private")
        (self.legacy / FILENAME).symlink_to(private)
        paths.migrate_legacy_data()
        self.assertFalse(self.csv.exists())
        self.csv.symlink_to(private)
        with self.assertRaises(OSError):
            export_logs(self.root / "output.csv")
        self.assertFalse((self.root / "output.csv").exists())

    def test_snapshot_is_exact_and_failed_export_preserves_both_files(self):
        destination = self.root / "copy.csv"
        data = (",".join(_FIELDS) + "\r\n" + ",".join(map(str, row(101))) + "\r\n").encode()
        self.csv.write_bytes(data)
        (self.data / "auth.json").write_bytes(b"private")
        export_logs(destination)
        self.assertEqual(destination.read_bytes(), data)
        for bad in (self.csv, self.data / "auth.json", self.root / "missing" / "logs.csv"):
            with self.assertRaises(OSError):
                export_logs(bad)
        destination.write_bytes(b"previous")
        with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(OSError):
            export_logs(destination)
        self.assertEqual(destination.read_bytes(), b"previous")
        self.assertEqual(self.csv.read_bytes(), data)
        self.assertEqual((self.data / "auth.json").read_bytes(), b"private")
        self.csv.write_bytes(b"wrong file")
        with self.assertRaises(OSError):
            export_logs(destination)
        self.assertEqual(destination.read_bytes(), b"previous")

    def test_windows_lock_retries_transient_access_denial_within_deadline(self):
        with patch("core.paths.os") as system, patch("core.paths.QLockFile") as lock_type:
            system.name = "nt"
            lock = lock_type.return_value
            lock.error.return_value = lock_type.PermissionError
            lock.tryLock.side_effect = [False, True, False]
            with paths.file_lock(self.csv):
                self.assertEqual(lock.tryLock.call_count, 2)
            lock.unlock.assert_called_once()
            with self.assertRaises(OSError), paths.file_lock(self.csv, timeout_ms=0):
                self.fail("Entered the critical section without a lock")

    def test_concurrent_processes_merge_settings_and_rows_while_exporting(self):
        self.assertTrue(TimingCsv(FILENAME, _FIELDS, 4).record([row(1)]))
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(4)
        writers = [ctx.Process(target=write_batch, args=(self.data, i, barrier)) for i in range(1, 4)]
        for writer in writers:
            writer.start()
            self.addCleanup(writer.join, 10)
        barrier.wait(timeout=20)
        destination = self.root / "output.csv"
        for _ in range(15):
            export_logs(destination)
            with destination.open(newline="") as file:
                header, *rows = csv.reader(file)
            self.assertEqual(tuple(header), _FIELDS)
            self.assertTrue(rows)
            self.assertTrue(all(len(item) == len(header) for item in rows))
        for writer in writers:
            writer.join(timeout=20)
            self.assertEqual(writer.exitcode, 0)
        with self.csv.open(newline="") as file:
            parties = [int(item["party_id"]) for item in csv.DictReader(file)]
        self.assertCountEqual(parties, [1] + [i * 100 + j for i in range(1, 4) for j in range(12)])
        self.assertEqual(json.loads((self.data / "settings.json").read_text()),
                         {"language": "ru", "emergency_hotkey": "F9"})

    def test_help_actions_in_both_windows_cancel_error_and_success(self):
        window = MainWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.client.close)
        with patch("ui.main_window.QMessageBox") as messages, patch("ui.main_window.QFileDialog") as dialog:
            window.export_logs_action.trigger()
            messages.information.assert_called_once()
            dialog.assert_not_called()
            window._set_session_shell(True)
            child = window._open_mode_window()
            self.addCleanup(child.close)
            self.assertIsNone(child.log_worker)
            self.assertEqual(child.export_logs_action.text(), "Export logs")
            window.language.select("ru")
            self.assertEqual(child.open_data_folder_action.text(), "Открыть папку данных")
            with patch("ui.main_window.QDesktopServices.openUrl", return_value=True) as launch:
                child.open_data_folder_action.trigger()
                self.assertEqual(Path(launch.call_args.args[0].toLocalFile()), self.data)
            self.assertTrue(TimingCsv(FILENAME, _FIELDS, 4).record([row(101)]))
            destination = self.root / "logs.csv"
            dialog.return_value.selectedFiles.return_value = [str(destination)]
            dialog.return_value.exec_.return_value = 0
            child.export_logs_action.trigger()
            self.assertFalse(destination.exists())
            dialog.return_value.exec_.return_value = 1
            child.export_logs_action.trigger()
            self.assertEqual(destination.read_bytes(), self.csv.read_bytes())
            dialog.return_value.selectedFiles.return_value = [str(self.csv)]
            window.export_logs_action.trigger()
            messages.warning.assert_called_once()
        self.app.processEvents()

    def test_missing_multimedia_module_or_service_does_not_break_alerts(self):
        with patch("ui.party_sound.QMediaPlayer", None):
            sound = PartyStartSound(self.app)
            sound.play()
            sound.stop()
        with patch("ui.party_sound.QMediaPlayer") as player:
            player.return_value.isAvailable.return_value = False
            sound.play()
            player.return_value.play.assert_not_called()
