import json

from PyQt5.QtGui import QKeySequence
from PyQt5.QtCore import Qt

from .paths import file_lock, write_json


class SettingsStore:
    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            return self._read()
        except OSError:
            return {}

    def _read(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except (ValueError, FileNotFoundError):
            return {}
        return {}

    def save(self, data):
        with file_lock(self.path):
            write_json(self.path, data)

    def _update(self, key, value):
        with file_lock(self.path):
            data = self._read()
            data[key] = value
            write_json(self.path, data)

    def load_emergency_key(self, default_key=Qt.Key_F12):
        data = self.load()
        key_text = str(data.get("emergency_hotkey", "")).strip()
        if not key_text:
            return default_key
        seq = QKeySequence(key_text)
        key_val = seq[0]
        if key_val == 0:
            return default_key
        return key_val

    def save_emergency_key(self, key):
        self._update("emergency_hotkey", QKeySequence(key).toString())

    def save_language(self, code):
        self._update("language", code)

    def boss_chat_messages(self):
        value = self.load().get("boss_chat_messages", [])
        return value if isinstance(value, list) else []

    def save_boss_chat_messages(self, messages):
        self._update("boss_chat_messages", messages)

    def player_marks(self, party_id):
        parties = self.load().get("live_log_marks", {})
        marks = parties.get(party_id, {}) if isinstance(parties, dict) else {}
        return marks if isinstance(marks, dict) else {}

    def save_player_mark(self, party_id, nickname, mark):
        with file_lock(self.path):
            data = self._read()
            parties = data.get("live_log_marks")
            if not isinstance(parties, dict):
                parties = {}
            marks = parties.get(party_id)
            if not isinstance(marks, dict):
                marks = {}
            if mark:
                marks[nickname] = mark
                parties[party_id] = marks
            else:
                marks.pop(nickname, None)
                if marks:
                    parties[party_id] = marks
                else:
                    parties.pop(party_id, None)
            data["live_log_marks"] = parties
            write_json(self.path, data)
