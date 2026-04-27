import threading
import time
import random

from PyQt5.QtCore import QThread, pyqtSignal


class SigninWorker(QThread):
    result_ready = pyqtSignal(object)

    def __init__(self, client, login, password):
        super().__init__()
        self.client = client
        self.login = login
        self.password = password

    def run(self):
        result = self.client.signin(self.login, self.password)
        self.result_ready.emit(result)


class FastVoteWorker(QThread):
    status_changed = pyqtSignal(str)
    queue_state_changed = pyqtSignal(object)
    worker_error = pyqtSignal(str)
    active_changed = pyqtSignal(bool)
    vote_done = pyqtSignal(object)
    queue_completed = pyqtSignal(object)

    def __init__(self, client):
        super().__init__()
        self.client = client
        self._run_thread = True
        self._vote_active = False
        self._interval_ms = 20
        self._mode = "A"
        self._queue = []
        self._position = 0
        self._single_target = ""
        self._success_count = 0
        self._wait_vote_window_close = False
        self._lock = threading.Lock()
        self._last_status = ""
        self._last_queue_marker = None

    def stop_thread(self):
        with self._lock:
            self._run_thread = False

    def set_interval_ms(self, value):
        with self._lock:
            self._interval_ms = max(10, value)

    def start_voting(self, mode, targets):
        with self._lock:
            self._mode = mode
            self._position = 0
            self._success_count = 0
            self._wait_vote_window_close = False
            if mode in ("A", "B"):
                self._single_target = targets[0] if targets else ""
                self._queue = [self._single_target] if self._single_target else []
            else:
                self._single_target = ""
                self._queue = list(targets)
            self._vote_active = True
            self._last_queue_marker = None

        self.active_changed.emit(True)
        self._emit_status("Prefire started.")
        self._emit_queue_state()

    def stop_voting(self, status_text="Prefire stopped."):
        with self._lock:
            self._vote_active = False
            self._wait_vote_window_close = False
            self._queue = []
            self._single_target = ""
            self._position = 0
            self._success_count = 0
            self._last_queue_marker = None
        self.active_changed.emit(False)
        self._emit_status(status_text)
        self._emit_queue_state()

    def current_state(self):
        with self._lock:
            return {
                "thread_active": self._run_thread,
                "vote_active": self._vote_active,
                "interval_ms": self._interval_ms,
                "mode": self._mode,
                "queue": self._queue.copy(),
                "position": self._position,
                "single_target": self._single_target,
                "wait_close": self._wait_vote_window_close,
                "success_count": self._success_count,
            }

    def _set_wait_close(self, value):
        with self._lock:
            self._wait_vote_window_close = value

    def _advance_queue(self):
        with self._lock:
            self._position += 1
            return self._position < len(self._queue)

    def _increment_success(self):
        with self._lock:
            self._success_count += 1
            return self._success_count

    def _next_target(self, snapshot):
        if snapshot["mode"] == "C":
            if snapshot["position"] < len(snapshot["queue"]):
                return snapshot["queue"][snapshot["position"]]
            return ""
        return snapshot["single_target"]

    def _build_queue_state(self, snapshot):
        mode = snapshot["mode"]
        queue = snapshot["queue"]
        if mode == "C":
            completed_count = snapshot["position"]
            current_index = snapshot["position"] if snapshot["vote_active"] and snapshot["position"] < len(queue) else -1
            next_target = queue[snapshot["position"]] if snapshot["position"] < len(queue) else ""
        else:
            completed_count = 0
            current_index = 0 if snapshot["vote_active"] and queue else -1
            next_target = queue[0] if queue else ""
        return {
            "mode": mode,
            "queue": queue,
            "completed_count": completed_count,
            "current_index": current_index,
            "next_target": next_target,
            "success_count": snapshot["success_count"],
            "vote_active": snapshot["vote_active"],
        }

    def _emit_queue_state(self):
        snapshot = self.current_state()
        state = self._build_queue_state(snapshot)
        marker = (
            state["mode"],
            tuple(state["queue"]),
            state["completed_count"],
            state["current_index"],
            state["next_target"],
            state["success_count"],
            snapshot["vote_active"],
        )
        if marker != self._last_queue_marker:
            self._last_queue_marker = marker
            self.queue_state_changed.emit(state)

    def _emit_status(self, text):
        if text != self._last_status:
            self._last_status = text
            self.status_changed.emit(text)

    @staticmethod
    def _norm(text):
        return " ".join(text.split()).casefold()

    def _find_option(self, options, target):
        target_norm = self._norm(target)
        for option in options:
            if self._norm(option["name"]) == target_norm:
                return option
        return None

    @staticmethod
    def _sleep_cycle(start_time, interval_ms):
        elapsed = time.perf_counter() - start_time
        delay = interval_ms / 1000 - elapsed
        if delay > 0:
            time.sleep(delay)

    def run(self):
        while True:
            snapshot = self.current_state()
            if not snapshot["thread_active"]:
                break
            if not snapshot["vote_active"]:
                time.sleep(0.01)
                continue

            cycle_start = time.perf_counter()
            state = self.client.fetch_vote_state()
            if not state["ok"]:
                self.worker_error.emit(f"Prefire error: {state['error']}")
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            if not state["in_game"]:
                self._emit_status("Not in party")
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            next_target = self._next_target(snapshot)
            self._emit_queue_state()
            if not next_target:
                self._emit_status("No target selected.")
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            if snapshot["wait_close"] and not state["can_vote"]:
                self._set_wait_close(False)
                snapshot = self.current_state()

            if snapshot["wait_close"]:
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            if not state["can_vote"]:
                self._emit_status("Waiting for vote window.")
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            option = self._find_option(state["options"], next_target)
            if option is None:
                self._emit_status(f"Waiting for target '{next_target}'.")
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            result = self.client.send_vote(state["game_id"], option["value"])
            if not result["ok"]:
                self.worker_error.emit(f"Vote error: {result['error']}")
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            self._set_wait_close(True)
            if snapshot["mode"] == "C":
                has_more = self._advance_queue()
            elif snapshot["mode"] == "A":
                has_more = False
            else:
                has_more = True
            success_count = self._increment_success()

            self.vote_done.emit(
                {
                    "target": option["name"],
                    "count": success_count,
                    "mode": snapshot["mode"],
                    "has_more": has_more,
                }
            )
            self._emit_queue_state()

            if snapshot["mode"] in ("A", "C") and not has_more:
                self.stop_voting("")
                self.queue_completed.emit(
                    {
                        "mode": snapshot["mode"],
                        "target": option["name"],
                        "count": success_count,
                    }
                )

            self._sleep_cycle(cycle_start, snapshot["interval_ms"])


class AntiAfkWorker(QThread):
    status_changed = pyqtSignal(str)
    worker_error = pyqtSignal(str)
    active_changed = pyqtSignal(bool)
    message_sent = pyqtSignal(str)

    def __init__(self, client):
        super().__init__()
        self.client = client
        self._rng = random.SystemRandom()
        self._run_thread = True
        self._send_active = False
        self._send_immediately = False
        self._messages = []
        self._last_sent_message = None
        self._interval_seconds = 60
        self._lock = threading.Lock()
        self._wake_event = threading.Event()
        self._last_status = ""

    def stop_thread(self):
        with self._lock:
            self._run_thread = False
            self._send_active = False
            self._send_immediately = False
            self._last_sent_message = None
        self._wake_event.set()

    def start_sending(self, messages, interval_seconds):
        clean_messages = [str(message).strip() for message in messages if str(message).strip()]
        with self._lock:
            self._messages = clean_messages
            self._interval_seconds = min(300, max(30, int(interval_seconds)))
            self._send_active = bool(clean_messages)
            self._send_immediately = bool(clean_messages)
            self._last_sent_message = None
        self._wake_event.set()
        if clean_messages:
            self.active_changed.emit(True)
            self._emit_status("AntiAFK started.")

    def stop_sending(self, status_text="AntiAFK stopped."):
        with self._lock:
            self._send_active = False
            self._send_immediately = False
            self._messages = []
            self._last_sent_message = None
        self._wake_event.set()
        self.active_changed.emit(False)
        self._emit_status(status_text)

    def current_state(self):
        with self._lock:
            return {
                "thread_active": self._run_thread,
                "send_active": self._send_active,
                "send_immediately": self._send_immediately,
                "messages": self._messages.copy(),
                "interval_seconds": self._interval_seconds,
            }

    def _consume_send_immediately(self):
        with self._lock:
            if not self._send_immediately:
                return False
            self._send_immediately = False
            return True

    def _emit_status(self, text):
        if text != self._last_status:
            self._last_status = text
            self.status_changed.emit(text)

    def _choose_message(self, messages):
        if len(messages) <= 1:
            return messages[0]
        if self._last_sent_message in messages:
            candidates = [message for message in messages if message != self._last_sent_message]
        else:
            candidates = list(messages)
        return self._rng.choice(candidates or messages)

    def run(self):
        while True:
            snapshot = self.current_state()
            if not snapshot["thread_active"]:
                break

            if not snapshot["send_active"]:
                self._wake_event.wait(0.05)
                self._wake_event.clear()
                continue

            send_now = snapshot["send_immediately"] and self._consume_send_immediately()
            if not send_now:
                if self._wake_event.wait(snapshot["interval_seconds"]):
                    self._wake_event.clear()
                    continue
            else:
                self._wake_event.clear()

            snapshot = self.current_state()
            if not snapshot["thread_active"]:
                break
            if not snapshot["send_active"]:
                continue
            if not snapshot["messages"]:
                self.worker_error.emit("AntiAFK error: no messages selected")
                continue

            message = self._choose_message(snapshot["messages"])
            result = self.client.send_chat_message(message)
            if not result["ok"]:
                self.worker_error.emit(f"AntiAFK error: {result['error']}")
                continue

            self._last_sent_message = message
            self.message_sent.emit(message)


class AntiFreezeWorker(QThread):
    worker_error = pyqtSignal(str)
    active_changed = pyqtSignal(bool)
    message_sent = pyqtSignal(str)

    def __init__(self, client):
        super().__init__()
        self.client = client
        self._run_thread = True
        self._send_active = False
        self._send_immediately = False
        self._message = ""
        self._interval_ms = 300
        self._lock = threading.Lock()
        self._wake_event = threading.Event()

    def stop_thread(self):
        with self._lock:
            self._run_thread = False
            self._send_active = False
            self._send_immediately = False
            self._message = ""
        self._wake_event.set()

    def start_sending(self, message, interval_ms):
        clean_message = str(message or "").strip()
        try:
            parsed_interval = int(interval_ms)
        except (TypeError, ValueError):
            parsed_interval = 200

        with self._lock:
            self._message = clean_message
            self._interval_ms = min(1000, max(200, parsed_interval))
            self._send_active = bool(clean_message)
            self._send_immediately = bool(clean_message)

        self._wake_event.set()
        if clean_message:
            self.active_changed.emit(True)

    def stop_sending(self, status_text="AntiFreeze stopped"):
        _ = status_text
        with self._lock:
            self._send_active = False
            self._send_immediately = False
            self._message = ""
        self._wake_event.set()
        self.active_changed.emit(False)

    def current_state(self):
        with self._lock:
            return {
                "thread_active": self._run_thread,
                "send_active": self._send_active,
                "send_immediately": self._send_immediately,
                "message": self._message,
                "interval_ms": self._interval_ms,
            }

    def _consume_send_immediately(self):
        with self._lock:
            if not self._send_immediately:
                return False
            self._send_immediately = False
            return True

    def run(self):
        while True:
            snapshot = self.current_state()
            if not snapshot["thread_active"]:
                break

            if not snapshot["send_active"]:
                self._wake_event.wait(0.05)
                self._wake_event.clear()
                continue

            send_now = snapshot["send_immediately"] and self._consume_send_immediately()
            if not send_now:
                if self._wake_event.wait(snapshot["interval_ms"] / 1000):
                    self._wake_event.clear()
                    continue
            else:
                self._wake_event.clear()

            snapshot = self.current_state()
            if not snapshot["thread_active"]:
                break
            if not snapshot["send_active"]:
                continue

            message = snapshot["message"]
            if not message:
                self.worker_error.emit("AntiFreeze error: message is empty")
                continue

            result = self.client.send_chat_message(message)
            if not result["ok"]:
                self.worker_error.emit(f"AntiFreeze error: {result['error']}")
                continue

            self.message_sent.emit(message)


class LogMonitorWorker(QThread):
    SESSION_EXPIRED_TEXT = "Connection lost. Please sign in again."

    game_state = pyqtSignal(object)
    players_changed = pyqtSignal(object)
    game_over = pyqtSignal()
    monitor_error = pyqtSignal(str)
    session_expired = pyqtSignal(str)

    def __init__(self, client):
        super().__init__()
        self.client = client
        self._run_thread = True
        self._last_players = []
        self._over_emitted_for = set()
        self._players_cache = {}
        self._failure_streak = 0
        self._failure_limit = 10

    def stop_thread(self):
        self._run_thread = False

    def _handle_state_error(self, state, error_prefix):
        self._failure_streak += 1
        self.monitor_error.emit(f"{error_prefix}: {state['error']}")
        if self._failure_streak >= self._failure_limit:
            self.session_expired.emit(self.SESSION_EXPIRED_TEXT)
            self._run_thread = False
            return False
        return True

    def _reset_failure_streak(self):
        self._failure_streak = 0

    def _cached_players(self, party_id):
        return list(self._players_cache.get(party_id, []))

    def _save_players_cache(self, party_id, players):
        if players:
            self._players_cache[party_id] = list(players)

    def _clear_players_cache(self, party_id):
        self._players_cache.pop(party_id, None)

    def run(self):
        while self._run_thread:
            cycle_start = time.perf_counter()
            state = self.client.fetch_game_state()
            if not state["ok"]:
                if not self._handle_state_error(state, "Monitor error"):
                    break
                self._sleep_cycle(cycle_start)
                continue

            state = dict(state)
            players = []

            if state["in_party"] and state["party_id"]:
                party_id = state["party_id"]
                log_state = self.client.fetch_log_state(party_id)
                if not log_state["ok"]:
                    if not self._handle_state_error(log_state, "Log error"):
                        break
                    players = self._cached_players(party_id)
                else:
                    self._reset_failure_streak()
                    log_players = list(log_state.get("players", []))
                    if log_players:
                        self._save_players_cache(party_id, log_players)
                        players = log_players
                    else:
                        players = self._cached_players(party_id)

                    if log_state["is_over"]:
                        state.update(
                            {
                                "in_party": False,
                                "party_id": "",
                                "game_id": "",
                                "role": "",
                                "options": [],
                                "can_vote": False,
                                "players": [],
                            }
                        )
                        players = []
                        self._clear_players_cache(party_id)
                        if party_id not in self._over_emitted_for:
                            self._over_emitted_for.add(party_id)
                            self.game_over.emit()
            else:
                self._reset_failure_streak()
                players = []

            state["players"] = players
            if players != self._last_players:
                self._last_players = players
                self.players_changed.emit(players)

            self.game_state.emit(state)
            self._sleep_cycle(cycle_start)

    @staticmethod
    def _sleep_cycle(start_time):
        elapsed = time.perf_counter() - start_time
        delay = 0.2 - elapsed
        if delay > 0:
            time.sleep(delay)
