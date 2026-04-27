import json
import re
import threading
from urllib.parse import unquote_plus

import requests

from .parser import GamePageParser, LogPageParser


class MafiaClient:
    def __init__(self):
        self.site_url = "https://www.mafiaonline.ru"
        self.login_page = "https://www.mafiaonline.ru/"
        self.auth_url = "https://www.mafiaonline.ru/auth.php"
        self.game_url = "https://www.mafiaonline.ru/games/main.php"
        self.vote_url = "https://www.mafiaonline.ru/games/mf.php"
        self.chat_page_url = "https://www.mafiaonline.ru/games/chat/chat.php"
        self.chat_url = "https://www.mafiaonline.ru/games/chat/text_xml.php"
        self.ajax_url = "https://www.mafiaonline.ru/games/_ajax.php"
        self.api_url = "https://www.mafiaonline.ru/api/api.php"
        self.timeout = 5
        self.lock = threading.Lock()
        self.session = None
        self._new_session()

    def _new_session(self):
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                "Referer": self.login_page,
                "Origin": self.site_url,
            }
        )

    @staticmethod
    def _extract_players(payload):
        players = []
        raw_users = payload.get("u", [])
        if not isinstance(raw_users, list):
            return players

        for item in raw_users:
            if not isinstance(item, dict):
                continue
            name = str(item.get("n", "")).strip()
            if name and name not in players:
                players.append(name)
        return players

    @staticmethod
    def _extract_log_players(payload):
        players = []
        if not isinstance(payload, dict):
            return players

        if str(payload.get("r", "")).strip().lower() != "ok":
            return players

        loginfo = payload.get("loginfo", {})
        if not isinstance(loginfo, dict):
            return players

        raw_players = loginfo.get("players", [])
        if not isinstance(raw_players, list):
            return players

        for item in raw_players:
            if not isinstance(item, dict):
                continue
            name = str(item.get("nick", "")).strip()
            if name and name not in players:
                players.append(name)
        return players

    @staticmethod
    def _is_auth_page(html_text):
        page = html_text.lower()
        return 'name="login"' in page and 'name="pass"' in page

    @staticmethod
    def _is_auth_status(status_code):
        return status_code in (401, 403)

    @staticmethod
    def _error(error, session_lost=False):
        return {"ok": False, "error": error, "session_lost": session_lost}

    @staticmethod
    def _extract_response_error(response_text):
        raw_text = str(response_text or "")
        if not raw_text:
            return ""

        try:
            payload = json.loads(raw_text)
        except ValueError:
            payload = None

        if isinstance(payload, dict):
            value = payload.get("response_error")
            return str(value).strip() if value is not None else ""

        xml_match = re.search(
            r"<response_error>(.*?)</response_error>",
            raw_text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if xml_match:
            return xml_match.group(1).strip()

        qs_match = re.search(r"(?:^|[?&])response_error=([^&]*)", raw_text, flags=re.IGNORECASE)
        if qs_match:
            return unquote_plus(qs_match.group(1)).strip()

        return ""
    def _response_error(self, response):
        if self._is_auth_status(response.status_code):
            return self._error(f"http {response.status_code}", session_lost=True)
        if not response.ok:
            return self._error(f"http {response.status_code}")
        if self._is_auth_page(response.text):
            return self._error("session expired", session_lost=True)
        return None

    def logout(self):
        with self.lock:
            self._new_session()

    def signin(self, login, password):
        with self.lock:
            try:
                self.session.get(self.login_page, timeout=self.timeout)
                self.session.post(
                    self.auth_url,
                    data={"login": login, "pass": password, "dest": "game"},
                    timeout=self.timeout,
                )
                response = self.session.get(self.game_url, timeout=self.timeout)
            except requests.RequestException as e:
                return {"ok": False, "error": str(e)}

        page = response.text.lower()
        ok = 'name="login"' not in page and 'name="pass"' not in page
        if not ok:
            return {"ok": False, "error": f"auth failed (status {response.status_code})"}
        return {"ok": True}

    def fetch_vote_state(self):
        with self.lock:
            try:
                response = self.session.get(
                    self.vote_url,
                    headers={
                        "Referer": self.vote_url,
                        "Cache-Control": "no-cache",
                        "Pragma": "no-cache",
                    },
                    timeout=self.timeout,
                )
            except requests.RequestException as e:
                return self._error(str(e))

        error = self._response_error(response)
        if error is not None:
            return error

        state = GamePageParser.parse(response.text)
        state["ok"] = True
        state["session_lost"] = False
        return state

    def fetch_presence_state(self):
        with self.lock:
            try:
                response = self.session.get(
                    self.ajax_url,
                    params={"action": "game|listusers"},
                    headers={
                        "Referer": self.vote_url,
                        "X-Requested-With": "XMLHttpRequest",
                        "Cache-Control": "no-cache",
                        "Pragma": "no-cache",
                    },
                    timeout=self.timeout,
                )
            except requests.RequestException as e:
                return self._error(str(e))

        error = self._response_error(response)
        if error is not None:
            return error

        try:
            payload = response.json()
        except ValueError:
            return self._error("listusers response is not JSON")

        if not isinstance(payload, dict):
            return self._error("listusers JSON has unexpected shape")

        players = self._extract_players(payload)

        if "n" not in payload and "ul" not in payload and "u" not in payload:
            return {
                "ok": True,
                "in_game": False,
                "in_party": False,
                "party_id": "",
                "location": "",
                "players": [],
                "session_lost": False,
            }

        presence = GamePageParser.parse_presence_payload(payload)
        return {
            "ok": True,
            "in_game": True,
            "in_party": presence["in_party"],
            "party_id": presence["party_id"],
            "location": presence["location"],
            "players": players,
            "session_lost": False,
        }

    def fetch_game_state(self):
        vote_state = self.fetch_vote_state()
        if not vote_state["ok"]:
            return vote_state

        presence_state = self.fetch_presence_state()
        if not presence_state["ok"]:
            return presence_state

        in_game = presence_state["in_game"]
        in_party = in_game and presence_state["in_party"]
        party_id = presence_state["party_id"] if in_party else ""
        game_id = vote_state["game_id"] if in_party else ""
        if in_party and not game_id:
            game_id = party_id

        return {
            "ok": True,
            "in_game": in_game,
            "in_party": in_party,
            "party_id": party_id,
            "location": presence_state["location"],
            "players": presence_state.get("players", []) if in_party else [],
            "game_id": game_id,
            "role": vote_state["role"] if in_party else "",
            "options": vote_state["options"] if in_party else [],
            "can_vote": vote_state["can_vote"] if in_party else False,
            "session_lost": False,
        }

    def fetch_log_players_state(self, game_id):
        with self.lock:
            try:
                response = self.session.get(
                    self.api_url,
                    params={"action": "log", "param": "info", "id": game_id},
                    headers={
                        "Referer": self.vote_url,
                        "X-Requested-With": "XMLHttpRequest",
                        "Cache-Control": "no-cache",
                        "Pragma": "no-cache",
                    },
                    timeout=self.timeout,
                )
            except requests.RequestException as e:
                return self._error(str(e))

        error = self._response_error(response)
        if error is not None:
            return error

        try:
            payload = response.json()
        except ValueError:
            return self._error("log info response is not JSON")

        players = self._extract_log_players(payload)
        if players:
            return {"ok": True, "players": players, "session_lost": False}

        if isinstance(payload, dict):
            result_code = str(payload.get("r", "")).strip()
            if result_code:
                return self._error(f"log info API returned r={result_code}")

        return self._error("log info API has no players")

    def send_vote(self, game_id, vote_value):
        with self.lock:
            try:
                response = self.session.post(
                    self.vote_url,
                    data={"id_game": game_id, "vote": vote_value},
                    headers={"Referer": self.vote_url, "Origin": self.site_url},
                    timeout=self.timeout,
                )
            except requests.RequestException as e:
                return self._error(str(e))

        error = self._response_error(response)
        if error is not None:
            return error
        return {"ok": True, "session_lost": False}

    def send_chat_message(self, text):
        message = str(text or "")[:255]
        if not message.strip():
            return self._error("message is empty")

        with self.lock:
            try:
                response = self.session.post(
                    self.chat_url,
                    data={"t[0]": "m", "m[0]": message, "length": "1"},
                    headers={
                        "Referer": self.chat_page_url,
                        "Origin": self.site_url,
                        "X-Requested-With": "XMLHttpRequest",
                        "Cache-Control": "no-cache",
                        "Pragma": "no-cache",
                    },
                    timeout=self.timeout,
                )
            except requests.RequestException as e:
                return self._error(str(e))

        error = self._response_error(response)
        if error is not None:
            return error

        response_error = self._extract_response_error(response.text)
        if response_error:
            return self._error(f"response_error: {response_error}")

        return {"ok": True, "session_lost": False}

    def fetch_log_state(self, game_id):
        api_state = self.fetch_log_players_state(game_id)
        api_players = api_state.get("players", []) if api_state.get("ok", False) else []

        with self.lock:
            try:
                response = self.session.get(f"{self.site_url}/log/{game_id}", timeout=self.timeout)
            except requests.RequestException as e:
                return self._error(str(e))

        error = self._response_error(response)
        if error is not None:
            return error

        html = response.text
        players_map = LogPageParser.extract_players_list(html)
        html_players = list(players_map.keys())
        players = api_players if api_players else html_players
        return {
            "ok": True,
            "players": players,
            "is_over": LogPageParser.extract_is_over(html),
            "session_lost": False,
        }





