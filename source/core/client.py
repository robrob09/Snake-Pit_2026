import json
import re
import threading
import time
from contextlib import contextmanager
from datetime import timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from math import isfinite
from urllib.parse import unquote_plus, urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter

from .calc import current_twilight_parties
from .parties import TWILIGHT, current_parties
from .freeze import build_freeze_timeline
from .http_policy import RequestBackoff, retry_after_seconds, transport_error
from .parser import GamePageParser, LogPageParser
from .refresh import DEFAULT_REFRESH_MS
from .turn_timing import LogReceipt


_LOGIN_FIELD = re.compile(rb"""\bname\s*=\s*["']?login\b""", re.I)
_PASSWORD_FIELD = re.compile(rb"""\bname\s*=\s*["']?pass\b""", re.I)


@contextmanager
def _request_slot(lock, deadline):
    """Skip a queued request if its send window has closed."""
    if deadline is None:
        with lock:
            yield True
        return
    remaining = deadline - time.monotonic()
    if remaining <= 0 or not lock.acquire(timeout=remaining):
        yield False
        return
    try:
        yield time.monotonic() <= deadline
    finally:
        lock.release()


class MafiaClient:
    def __init__(self, *, log_cache_size=2):
        self.site_url = "https://www.mafiaonline.ru"
        self.login_page = "https://www.mafiaonline.ru/"
        self.auth_url = "https://www.mafiaonline.ru/auth.php"
        self.game_url = "https://www.mafiaonline.ru/games/main.php"
        self.vote_url = "https://www.mafiaonline.ru/games/mf.php"
        self.chat_page_url = "https://www.mafiaonline.ru/games/chat/chat.php"
        self.chat_url = "https://www.mafiaonline.ru/games/chat/text_xml.php"
        self.ajax_url = "https://www.mafiaonline.ru/games/_ajax.php"
        self.api_url = "https://www.mafiaonline.ru/api/api.php"
        self.timeout = (3, 5)
        self.lock = threading.Lock()
        self._presence_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self.log_lock = threading.Lock()
        self._log_parse_lock = threading.Lock()
        self._vote_lock = threading.Lock()
        self._backoff = RequestBackoff()
        self.session = self._new_session()
        self.presence_session = self._new_session()
        self.vote_session = self._new_session()
        # Separate connection pools share the account cookies just as parallel
        # requests in a browser do. Each Session still has a single owner at a time.
        self.presence_session.cookies = self.vote_session.cookies = self.session.cookies
        self.log_session = self._new_session()
        self._log_cache = {}
        self._log_cache_size = log_cache_size
        self._log_sequence = 0
        self._presence_party_id = None
        self._display_name = "", ""
        self._session_lost = False
        self._posting_vote = False
        self._vote_revision = 0
        self._vote_sample = None
        self._parsed_vote = None
        self.finish_off_turn = None

    def _new_session(self):
        session = requests.Session()
        session.max_redirects = 5
        session.mount("https://", HTTPAdapter(pool_connections=1, pool_maxsize=1, max_retries=0, pool_block=True))
        session.headers.update(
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
        return session

    @staticmethod
    def _extract_players(payload):
        players = []
        seen = set()
        raw_users = payload.get("u", [])
        if not isinstance(raw_users, list):
            return players

        for item in raw_users:
            if not isinstance(item, dict):
                continue
            name = str(item.get("n") or "").strip()
            if name and name not in seen:
                seen.add(name)
                players.append(name)
        return players

    @staticmethod
    def _is_auth_page(html):
        if isinstance(html, str):
            html = html.encode("utf-8")
        return bool(_LOGIN_FIELD.search(html) and _PASSWORD_FIELD.search(html))

    @staticmethod
    def _error(error, session_lost=False, uncertain=False, **details):
        return {"ok": False, "error": error, "session_lost": session_lost, "uncertain": uncertain, **details}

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

    def _request(self, session, method, endpoint, url, *, authenticated=True, action=False, **kwargs):
        if authenticated and self._session_lost:
            return None, self._expired()
        started_at = time.monotonic()
        if remaining := self._backoff.remaining(endpoint):
            return None, self._error("HTTP request paused after a failure", error_kind="backoff", retry_after=remaining)
        followed = False
        try:
            if method == "post":
                response = session.post(url, timeout=self.timeout, allow_redirects=False, **kwargs)
                if response.status_code in (301, 302, 303) and response.headers.get("Location"):
                    target = urljoin(url, response.headers["Location"])
                    if urlsplit(target)[:2] == urlsplit(url)[:2]:
                        followed = True
                        response = session.get(target, timeout=self.timeout)
            else:
                response = session.get(url, timeout=self.timeout, **kwargs)
        except (requests.RequestException, ValueError) as exc:
            kind, message = transport_error(exc)
            return None, self._error(message, uncertain=action, error_kind=kind, retry_after=self._backoff.fail(endpoint))
        status = response.status_code
        if authenticated and (status == 401 or (status in (200, 403) and self._is_auth_page(response.content))):
            with self._state_lock:
                self._session_lost = True
                self._change_presence_party(None)
            return None, self._expired(uncertain=action and followed)
        if not 200 <= status < 300:
            uncertain = action and (followed or status >= 500 or status == 408 or 300 <= status < 400)
            retry_after = retry_after_seconds(response.headers.get("Retry-After"))
            delay = self._backoff.fail(endpoint, status=status, retry_after=retry_after) if retry_after or status in (408, 429) or status >= 500 else 0
            return None, self._error(f"http {status}", uncertain=uncertain, error_kind="http", http_status=status, retry_after=delay)
        self._backoff.success(endpoint, started_at)
        return response, None

    def _expired(self, *, uncertain=False):
        return self._error("session expired", session_lost=True, uncertain=uncertain, error_kind="auth")

    def _timed_get(self, session, endpoint, url, **kwargs):
        headers_at = None

        def capture_headers(_response, **_kwargs):
            nonlocal headers_at
            headers_at = time.monotonic()

        requested_at = time.monotonic()
        response, error = self._request(session, "get", endpoint, url, hooks={"response": capture_headers}, **kwargs)
        if error:
            return None, None, error
        received_at = time.monotonic()
        if headers_at is None or response.history:
            # Use the transport's final exchange when it followed a redirect.
            rtt = response.elapsed.total_seconds()
            headers_at = received_at if headers_at is None else headers_at
        else:
            rtt = headers_at - requested_at
        if not isfinite(rtt) or rtt < 0:
            return None, None, self._error("invalid HTTP response timing", error_kind="transport")
        age = response.headers.get("Age", "").strip()
        sampled_at = headers_at - rtt / 2
        wall_time = None
        if endpoint == "log":
            # The wall clock is used only when FinishOff has to recover a
            # missed opening from a whole-second log timestamp.
            wall_time = time.time() - (time.monotonic() - sampled_at)
            if date := response.headers.get("Date"):
                try:
                    stamp = parsedate_to_datetime(date)
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=timezone.utc)
                    wall_time = stamp.timestamp() + 0.5
                except (ValueError, TypeError, OverflowError, OSError):
                    pass
        receipt = LogReceipt(
            sampled_at, rtt * 1000, received_at, cached=age.isascii() and age.isdecimal(), wall_time=wall_time,
        )
        return response, receipt, None

    def close(self):
        with self.lock:
            self.session.close()
        with self._presence_lock:
            self.presence_session.close()
        with self._vote_lock:
            self.vote_session.close()
        with self.log_lock:
            self.log_session.close()

    def calc_reader(self):
        client = MafiaClient(log_cache_size=12)
        client.site_url, client.api_url, client.timeout = self.site_url, self.api_url, self.timeout
        client.chat_page_url = self.chat_page_url
        client.session.trust_env = self.session.trust_env
        client.session.headers.update(self.session.headers)
        client.log_session.trust_env = self.log_session.trust_env
        client.log_session.headers.update(self.log_session.headers)
        client._backoff = self._backoff
        return client

    def fetch_display_name_for(self, account):
        # Copy the authenticated cookies before the read so a slow chat page
        # cannot hold the session lock used by votes and messages.
        with account.lock:
            self.session.cookies = account.session.cookies.copy()
        with self._state_lock:
            self._session_lost = False
        return self.fetch_display_name()

    def signin(self, login, password):
        with self.lock:
            with self._state_lock:
                self._session_lost = False
                self._display_name = "", ""
                self._change_presence_party(None)
            _, error = self._request(self.session, "get", "landing", self.login_page, authenticated=False)
            if error:
                return error
            _, error = self._request(self.session, "post", "signin", self.auth_url, data={"login": login, "pass": password, "dest": "game"})
            if error:
                return error
        presence = self.fetch_presence_state()
        if not presence["ok"] or presence["in_game"]:
            return presence
        with self.lock:
            _, error = self._request(self.session, "get", "game", self.game_url)
        return error or self.fetch_presence_state()

    def fetch_display_name(self, *, deadline=None):
        with _request_slot(self.lock, deadline) as acquired:
            if not acquired:
                return self._error("vote deadline passed", error_kind="deadline")
            response, error = self._request(
                self.session, "get", "display_name", self.chat_page_url,
                headers={"Cache-Control": "no-cache", "Pragma": "no-cache"},
            )
        if error:
            return error
        nickname = GamePageParser.parse_display_name(response.content)
        if not nickname:
            return self._error("displayed nickname missing from the chat page")
        return {"ok": True, "nickname": nickname}

    def fetch_current_parties(self):
        with self.log_lock:
            response, error = self._request(
                self.log_session, "get", "current_parties", self.api_url, authenticated=False,
                params={"action": "log", "param": "current"},
                headers={"Cache-Control": "no-cache", "Pragma": "no-cache"},
            )
        if error:
            return error
        try:
            payload = response.json()
        except ValueError as exc:
            return self._error(str(exc))
        try:
            all_parties = current_parties(payload)
        except ValueError:
            # A malformed roster on another street should not take Calc down.
            try:
                parties = current_twilight_parties(payload)
            except ValueError as exc:
                return self._error(str(exc))
            return {"ok": True, "parties": parties, "all_parties": None}
        return {"ok": True, "parties": tuple(p for p in all_parties if p.street_code == TWILIGHT),
                "all_parties": all_parties}

    def fetch_vote_state(self, *, reader=None, party_id=None, max_age_ms=DEFAULT_REFRESH_MS,
                         reuse=False, for_action=False, deadline=None):
        # A FinishOff verification warms the connection that will send the POST.
        lock, session = (self.lock, self.session) if for_action else (self._vote_lock, self.vote_session)
        with _request_slot(lock, deadline) as acquired:
            if not acquired:
                return self._error("vote deadline passed", error_kind="deadline")
            with self._state_lock:
                if self._session_lost:
                    return self._expired()
                revision = self._vote_revision
                identity_party, nickname = self._display_name
                display_name = nickname if self._presence_party_id == identity_party else ""
                cached = self._vote_sample
                parsed = self._parsed_vote
                if not for_action and reader and cached and not self._posting_vote:
                    taken, version, state, readers = cached
                    same_party = not party_id or not state["game_id"] or state["game_id"] == party_id
                    fresh = time.monotonic() - taken < max_age_ms / 1000
                    if same_party and version == revision and fresh and (reuse or reader not in readers):
                        readers.add(reader)
                        return state
            poll_started_at = time.monotonic()
            response, receipt, error = self._timed_get(
                session, "vote", self.vote_url,
                headers={"Referer": self.vote_url, "Cache-Control": "no-cache", "Pragma": "no-cache"},
            )
            if not error and receipt.cached:
                error = self._error("voting form returned from cache")
            if not error:
                page = response.encoding, response.content, display_name
                if parsed is None or parsed[0] != page:
                    parsed = page, GamePageParser.parse(response.text, display_name=display_name)
                state = dict(parsed[1], ok=True, session_lost=False, ping_ms=receipt.rtt_ms,
                             request_at=receipt.request_at, poll_started_at=poll_started_at, revision=revision)
            with self._state_lock:
                if self._session_lost:
                    error = self._expired()
                elif not error and (revision != self._vote_revision or self._posting_vote):
                    error = self._error("vote form changed", error_kind="stale_form")
                if for_action:
                    return error if error else state
                if error:
                    self._vote_sample = None
                    return error
                self._parsed_vote = parsed
                self._vote_sample = poll_started_at, revision, state, {reader}
                return state

    def remember_display_name(self, party_id, nickname):
        with self._state_lock:
            identity = party_id, nickname
            if self._presence_party_id == party_id and self._display_name != identity:
                self._display_name = identity
                self._vote_sample = None

    def fetch_presence_state(self):
        with self._presence_lock:
            response, receipt, error = self._timed_get(
                self.presence_session, "presence", self.ajax_url,
                params={"action": "game|listusers"},
                headers={
                    "Referer": self.vote_url,
                    "X-Requested-With": "XMLHttpRequest",
                    "Cache-Control": "no-cache",
                    "Pragma": "no-cache",
                },
            )
            if error:
                self._set_presence_party(None)
                return error
            if receipt.cached:
                self._set_presence_party(None)
                return self._error("presence returned from cache")
            try:
                payload = response.json()
            except ValueError:
                self._set_presence_party(None)
                return self._error("listusers response is not JSON")
            if not isinstance(payload, dict) or (payload and not {"n", "ul", "u"}.intersection(payload)):
                self._set_presence_party(None)
                return self._error("listusers JSON has unexpected shape")
            raw_party = payload.get("n")
            if raw_party is not None and not re.fullmatch(r"[0-9]*", str(raw_party).strip()):
                self._set_presence_party(None)
                return self._error("invalid party ID in listusers")
            location = payload.get("ul")
            if payload and raw_party is None and not (isinstance(location, str) and location.strip()):
                self._set_presence_party(None)
                return self._error("listusers response has no location or party ID")
            presence = GamePageParser.parse_presence_payload(payload)
            with self._state_lock:
                if self._session_lost:
                    return self._expired()
                self._change_presence_party(presence["party_id"])

        return {
            "ok": True,
            "in_game": bool(payload),
            "in_party": presence["in_party"],
            "party_id": presence["party_id"],
            "location": presence["location"],
            "players": self._extract_players(payload),
            # The game's userlist maps G.b, G.r and G.y to blue, red and
            # yellow private-message envelopes respectively.
            "team_envelopes": GamePageParser.team_envelopes(payload) if presence["in_party"] else {},
            "ping_ms": receipt.rtt_ms,
            "session_lost": False,
        }

    def _set_presence_party(self, party_id):
        with self._state_lock:
            self._change_presence_party(party_id)

    def _change_presence_party(self, party_id):
        if self._presence_party_id != party_id:
            self._presence_party_id = party_id
            self._vote_revision += 1

    def fetch_game_state(self, *, max_age_ms=DEFAULT_REFRESH_MS):
        presence_state = self.fetch_presence_state()
        if not presence_state["ok"]:
            return presence_state

        party_id = presence_state["party_id"] if presence_state["in_game"] and presence_state["in_party"] else ""
        vote_state = {}
        if party_id:
            vote_state = self.fetch_vote_state(
                reader="monitor", party_id=party_id, max_age_ms=max_age_ms,
            )
            if not vote_state["ok"]:
                return vote_state
        return self.game_state_from_presence(presence_state, vote_state)

    def game_state_from_presence(self, presence_state, vote_state):
        in_game = presence_state["in_game"]
        in_party = in_game and presence_state["in_party"]
        party_id = presence_state["party_id"] if in_party else ""
        if vote_state.get("game_id") and vote_state["game_id"] != party_id:
            with self._state_lock:
                if self._presence_party_id == party_id:
                    self._change_presence_party(None)
            return self._error("party changed during refresh")
        return {
            "ok": True,
            "in_game": in_game,
            "in_party": in_party,
            "party_id": party_id,
            "presence_party_id": party_id if in_game else None,
            "location": presence_state["location"],
            "players": presence_state.get("players", []) if in_party else [],
            "game_id": party_id,
            "role": vote_state.get("role", ""),
            "own_status": vote_state.get("own_status") if party_id else None,
            "visible_roles": vote_state.get("visible_roles", {}),
            "own_name": vote_state.get("own_name", ""),
            "team_envelopes": presence_state.get("team_envelopes", {}),
            "statuses": vote_state.get("statuses", {}),
            "zero_hp": vote_state.get("zero_hp", frozenset()),
            "vote_revision": vote_state.get("revision"),
            "options": vote_state.get("options", []),
            "can_vote": vote_state.get("can_vote", False),
            "vote_phase": vote_state.get("vote_phase", ""),
            "vote_request_at": vote_state.get("request_at"),
            "ping_ms": presence_state["ping_ms"],
            "vote_ping_ms": vote_state.get("ping_ms"),
            "session_lost": False,
        }

    def send_vote(self, game_id, vote_value, can_send=None, *, form_revision=None, deadline=None,
                  finish_off_turn=None, reuse_poll_connection=False):
        with _request_slot(self.lock, deadline) as acquired:
            if not acquired or (can_send is not None and not can_send()):
                return self._error("vote cancelled")
            with self._state_lock:
                if self._session_lost:
                    return self._expired()
                if self._presence_party_id != game_id:
                    return self._error("party changed before vote")
                if finish_off_turn is not None and self.finish_off_turn == finish_off_turn:
                    return self._error("finish-off turn already used")
                if form_revision is not None and form_revision != self._vote_revision:
                    return self._error("vote form changed")
                if deadline is not None and time.monotonic() > deadline:
                    return self._error("vote cancelled")
                self._posting_vote = True
                self._vote_revision += 1
            poll_connection = reuse_poll_connection and self._vote_lock.acquire(blocking=False)
            try:
                reply, error = self._request(
                    self.vote_session if poll_connection else self.session, "post", "send_vote", self.vote_url, action=True,
                    data={"id_game": game_id, "vote": vote_value},
                    headers={"Referer": self.vote_url, "Origin": self.site_url},
                )
                result = error or self._action_result(reply)
            finally:
                with self._state_lock:
                    self._posting_vote = False
                    self._vote_revision += 1
                if poll_connection:
                    self._vote_lock.release()
            if finish_off_turn is not None and (result["ok"] or result.get("uncertain")):
                self.finish_off_turn = finish_off_turn
            return result

    def send_chat_message(self, text, expected_party=None, can_send=None):
        message = str(text or "")[:255]
        if not message.strip():
            return self._error("message is empty")

        with self.lock:
            if can_send is not None and not can_send():
                return self._error("message cancelled")
            with self._state_lock:
                if expected_party is not None and self._presence_party_id != expected_party:
                    return self._error("game location changed before sending")
            reply, error = self._request(
                self.session, "post", "chat", self.chat_url, action=True,
                data={"t[0]": "m", "m[0]": message, "length": "1"},
                headers={
                    "Referer": self.chat_page_url,
                    "Origin": self.site_url,
                    "X-Requested-With": "XMLHttpRequest",
                    "Cache-Control": "no-cache",
                    "Pragma": "no-cache",
                },
            )
        return error or self._action_result(reply)

    def _action_result(self, response):
        response_error = self._extract_response_error(response.text)
        if response_error:
            return self._error(f"response_error: {response_error}")

        return {"ok": True, "session_lost": False}

    @staticmethod
    def _older_active_log(log, previous):
        if log.is_over or not (previous.complete and log.complete and previous.events and log.events):
            return False
        if log.events[-1].turn < previous.events[-1].turn:
            return True
        if len(log.events) < len(previous.events) and log.events == previous.events[:len(log.events)]:
            return True
        # Delayed rows can make an older snapshot longer than a newer one.
        latest = max((event.at for event in log.events if event.clock), default=-1)
        previous_latest = max((event.at for event in previous.events if event.clock), default=-1)
        if latest != previous_latest:
            return latest < previous_latest

        activity = {"chat", "private_chat", "whisper", "vote", "day_hit", "timeout", "exit", "death", "jail", "automatic_jail"}
        if log.events[-1].turn == previous.events[-1].turn:
            activity.update(("phase", "close"))

        def latest_activity(snapshot):
            return {
                (event.kind, event.actor, event.text, event.turn, event.phase) for event in snapshot.events
                if event.at == latest and event.kind in activity
            }

        if latest_activity(previous).issubset(latest_activity(log)):
            return False
        # A late heading or announcement can reassign existing rows to a
        # different turn or phase. Accept insertions only if every original
        # row is still present in order, ignoring the derived fields.
        if len(log.events) <= len(previous.events):
            return True

        def rows(snapshot):
            for event in snapshot.events:
                yield event.clock, event.kind, event.actor, event.text

        current = rows(log)
        return any(row not in current for row in rows(previous))

    def fetch_log_state(self, game_id, *, deadline=None):
        game_id = str(game_id)
        if not re.fullmatch(r"[1-9][0-9]*", game_id):
            return self._error("invalid party ID")
        with _request_slot(self.log_lock, deadline) as acquired:
            if not acquired:
                return self._error("vote deadline passed", error_kind="deadline")
            response, receipt, error = self._timed_get(
                self.log_session, "log", f"{self.site_url}/log/{game_id}", authenticated=False,
                headers={"Cache-Control": "no-cache", "Pragma": "no-cache"},
            )
            if error:
                return error
            self._log_sequence += 1
            sequence = self._log_sequence
        content = response.content
        digest = sha256(content).digest()
        with self._log_parse_lock:
            cached = self._log_cache.get(game_id)
            if cached and cached[3] > sequence:
                _, log, timeline, _, receipt = cached
            elif cached and cached[0] == digest:
                _, log, timeline, _, _ = cached
            else:
                try:
                    log = LogPageParser.parse(content)
                except ValueError as exc:
                    return self._error(str(exc))
                if log.game_id != game_id:
                    return self._error("log party ID does not match the request")
                if cached and cached[3] < sequence:
                    previous = cached[1]
                    if previous.complete and not log.complete:
                        return self._error("log no longer contains the full transcript")
                    if previous.is_over and not log.is_over:
                        return self._error("log reverted to an active party")
                    if self._older_active_log(log, previous):
                        return self._error("server returned an older log", error_kind="older_log")
                timeline = build_freeze_timeline(log, public_only=not log.is_over)
            if not receipt.cached and (cached is None or cached[3] < sequence):
                self._log_cache[game_id] = digest, log, timeline, sequence, receipt
                if len(self._log_cache) > self._log_cache_size:
                    oldest = min(self._log_cache, key=lambda key: self._log_cache[key][3])
                    del self._log_cache[oldest]
        return {
            "ok": True, "players": list(log.players), "is_over": log.is_over, "log": log,
            "freeze": timeline.assessment, "freeze_timeline": timeline, "receipt": receipt, "session_lost": False,
        }
