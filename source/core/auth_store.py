import json
import os


class AuthStore:
    def __init__(self, path):
        self.path = path

    def load(self):
        if not os.path.exists(self.path):
            return None
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return None

        login = str(data.get("login", "")).strip()
        password = str(data.get("password", ""))
        if not login or not password:
            return None
        return {"login": login, "password": password}

    def save(self, login, password):
        parent_dir = os.path.dirname(self.path)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"login": login, "password": password}, f, ensure_ascii=False, indent=2)

    def clear(self):
        if os.path.exists(self.path):
            os.remove(self.path)
