import json
import os

from PyQt5.QtGui import QKeySequence
from PyQt5.QtCore import Qt


class SettingsStore:
    def __init__(self, path):
        self.path = path

    def load(self):
        if not os.path.exists(self.path):
            return {}
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, OSError):
            return {}
        return {}

    def save(self, data):
        parent_dir = os.path.dirname(self.path)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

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
        data = self.load()
        data["emergency_hotkey"] = QKeySequence(key).toString()
        self.save(data)

    def save_finish_off_offset(self, offset_ms):
        data = self.load()
        if offset_ms is None:
            data.pop("finish_off_offset_ms", None)
        else:
            data["finish_off_offset_ms"] = offset_ms
        self.save(data)
