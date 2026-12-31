"""Offline check of the actual Linux executable, including its bundled Qt plugins."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import traceback
from unittest.mock import patch

from PyQt5.QtCore import QTimer

from core.paths import APP_NAME, get_app_data_dir
from .main_window import MainWindow
from .party_sound import QMediaPlayer


def run_windows_layout_smoke_test(app, report_path):
    """Exercise the packaged Windows UI with isolated data and no network."""
    try:
        from core.live_log import LiveLog, LiveLogView, LogMessage, LogRosterPlayer
        from .language import Language
        from .live_log_page import LiveLogPage

        with TemporaryDirectory() as folder, patch("core.paths.QStandardPaths.writableLocation", return_value=folder):
            window = MainWindow()
            window.show()
            app.processEvents()
            if not window.auth_page.isVisible() or window.windowIcon().pixmap(32).isNull():
                raise RuntimeError("Sign-in window or icon unavailable")
            page = LiveLogPage(Language("ru"))
            players = tuple(LogRosterPlayer(f"Игрок {i}", "alive", 20, "", "") for i in range(22))
            log = LiveLog("", "", "active", (LogMessage("00:20", "chat", "Привет", "Игрок 1"),), players, False, False)
            page.present(LiveLogView((), "101", log, "ready"))
            page.show()
            for width, height in ((420, 400), (520, 600), (960, 720), (1280, 900)):
                page.resize(width, height)
                for _ in range(5):
                    app.processEvents()
                if page.roster_scroll.widget().width() > page.roster_scroll.viewport().width() + 1:
                    raise RuntimeError(f"Roster exceeds viewport at {width}x{height}")
                total = sum(page.splitter.sizes())
                # All 22 cards can fit at quarter height with compact fonts.
                # Force overflow at the smallest open height, as in test_live_log.
                page.splitter.setSizes([1, total])
                app.processEvents()
                if page.roster_scroll.verticalScrollBar().maximum() <= 0 or page.transcript.height() < 44:
                    raise RuntimeError(f"Invalid split at {width}x{height}")
            page.close()
            window.close()
        result = "OK: sign-in, icon, live log, resizing and scrolling"
        code = 0
    except Exception:
        result = traceback.format_exc()
        code = 1
    Path(report_path).write_text(result, encoding="utf-8")
    return code


def run_smoke_test(app):
    with TemporaryDirectory() as folder:
        os.environ["XDG_DATA_HOME"] = folder
        if get_app_data_dir() != Path(folder) / APP_NAME:
            raise RuntimeError("Smoke test needs isolated storage")
        window = MainWindow()
        window.show()
        app.processEvents()
        if not window.auth_page.isVisible() or window.windowIcon().pixmap(32).isNull():
            raise RuntimeError("Sign-in window or icon unavailable")

        # Exercise only the UI. Never sign in, start workers or submit an action.
        window._set_session_shell(True)
        for mode, view in (("prefire", window), ("antifreeze", window._open_mode_window()),
                           ("calc", window._open_mode_window()),
                           ("findfreeze", window._open_mode_window()), ("livelog", window._open_mode_window())):
            view.mode_actions[mode].trigger()
            app.processEvents()
            if not view._page_for_app_mode(mode).isVisible() or view._workers_enabled:
                raise RuntimeError(f"Could not open {mode} offline")
            view.setEnabled(False)

        sound = window._party_start_sound
        if not sound._default_file.is_file():
            raise RuntimeError("Missing MP3")
        sound.play()
        statuses = []
        if sound._player is not None:
            sound._player.mediaStatusChanged.connect(statuses.append)
        QTimer.singleShot(2000, window.close)
        result = app.exec_()
        played = QMediaPlayer is not None and QMediaPlayer.EndOfMedia in statuses
        print(f"SnakePit smoke ({app.platformName()}): sign-in, Vote Assist, Chat Assist, Calc, FindFreeze, Live log OK. "
              f"Audio: {'played' if played else 'unavailable'}")
        return result
