import os
import sys

from PyQt5.QtCore import QBuffer, QIODevice, QUrl, Qt
from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer

from core.paths import get_resource_path, get_user_data_path


class PartyStartSound:
    def __init__(self, parent):
        self._parent = parent
        self._default_file = get_resource_path("resources/party-start.mp3")
        self._player = None
        self._audio = QBuffer(parent)
        self._sound_file()

    def _sound_file(self):
        try:
            path = get_user_data_path("party-start.mp3")
            if not path.exists():
                sound = self._default_file.read_bytes()
                try:
                    with path.open("xb") as file:
                        file.write(sound)
                except FileExistsError:
                    pass
            return path
        except OSError:
            return self._default_file

    def play(self):
        path = self._sound_file()
        try:
            audio = path.read_bytes()
        except OSError:
            return
        if self._player is None:
            if sys.platform == "win32":
                os.environ.setdefault("QT_MULTIMEDIA_PREFERRED_PLUGINS", "windowsmediafoundation")
            self._player = QMediaPlayer(self._parent, QMediaPlayer.StreamPlayback)
            self._player.setVolume(35)
            self._player.mediaStatusChanged.connect(self._release_finished_media, Qt.QueuedConnection)
        self.stop()
        # Keep the MP3 replaceable while Windows is playing it.
        self._audio.setData(audio)
        self._audio.open(QIODevice.ReadOnly)
        self._player.setMedia(QMediaContent(QUrl.fromLocalFile(str(path))), self._audio)
        self._player.play()

    def _release_finished_media(self, status):
        if status in (QMediaPlayer.EndOfMedia, QMediaPlayer.InvalidMedia) and self._player.mediaStatus() == status:
            self.stop()

    def stop(self):
        if self._player is not None:
            self._player.stop()
            self._player.setMedia(QMediaContent())
            self._audio.close()
            self._audio.setData(b"")
