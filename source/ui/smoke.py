"""Offline check of the actual Linux executable, including its bundled Qt plugins."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from PyQt5.QtCore import QTimer

from core.paths import APP_NAME, get_app_data_dir
from .main_window import MainWindow
from .party_sound import QMediaPlayer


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
        for mode, view in (("finishoff", window), ("calc", window._open_mode_window()),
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
        print(f"SnakePit smoke ({app.platformName()}): sign-in, FinishOff, Calc, FindFreeze, Live log OK. "
              f"Audio: {'played' if played else 'unavailable'}")
        return result
