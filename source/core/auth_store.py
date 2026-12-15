import json
import os

from .paths import file_lock, write_json


class AuthStore:
    def __init__(self, path):
        self.path = path

    def load(self):
        if not os.path.exists(self.path):
            return None
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (ValueError, OSError):
            return None
        if not isinstance(data, dict):
            return None

        login = str(data.get("login", "")).strip()
        password = str(data.get("password", ""))
        if not login or not password:
            return None
        return {"login": login, "password": password}

    def save(self, login, password):
        with file_lock(self.path):
            write_json(self.path, {"login": login, "password": password})

    def clear(self):
        with file_lock(self.path):
            # An empty file also prevents a later portable install from seeding an old login.
            write_json(self.path, {})
