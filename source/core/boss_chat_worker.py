"""Send boss-turn chat plans while the latest game state still permits them."""

import threading
import time
from collections import deque

from PyQt5.QtCore import QThread, pyqtSignal

from .boss_chat import BossChatOptions, BossChatSession
from .messages import Message, request_error


class AntiFreezeWorker(QThread):
    worker_error = pyqtSignal(object)
    active_changed = pyqtSignal(bool)
    message_sent = pyqtSignal(str)

    def __init__(self, client):
        super().__init__()
        self.client = client
        self._wake = threading.Condition()
        self._closed = False
        self._state = {}
        self._session = None
        self._generation = 0
        self._queue = deque()

    def update_game_state(self, state):
        with self._wake:
            self._state = state
            if self._session is not None:
                self._queue.extend(self._session.observe(state, time.monotonic()))
            self._wake.notify_all()

    def start_sending(self, message, interval_ms, party_id):
        # Older callers may still pass a single fixed message. The interval is
        # intentionally unused because the log now triggers every send.
        _ = interval_ms, party_id
        options = message if isinstance(message, BossChatOptions) else BossChatOptions((str(message or ""),), False, False)
        with self._wake:
            if self._closed:
                return
            self._generation += 1
            self._queue.clear()
            self._session = BossChatSession(options)
            self._session.observe(self._state, time.monotonic(), baseline=True)
            self._wake.notify_all()
        self.active_changed.emit(True)

    def set_party(self, party_id):
        # Membership and the log are consumed together by update_game_state.
        _ = party_id

    def stop_sending(self, status_text="AntiFreeze stopped", generation=None):
        _ = status_text
        with self._wake:
            if generation is not None and generation != self._generation:
                return False
            self._generation += 1
            self._session = None
            self._queue.clear()
            self._wake.notify_all()
        self.active_changed.emit(False)
        return True

    def stop_thread(self):
        with self._wake:
            self._closed = True
            self._generation += 1
            self._session = None
            self._queue.clear()
            self._wake.notify_all()

    def _allowed(self, generation, action):
        with self._wake:
            return (not self._closed and generation == self._generation and self._session is not None
                    and self._session.allowed(action, self._state))

    def _wait_retry(self, generation, action, delay):
        retry_at = time.monotonic() + delay
        while not self._closed and generation == self._generation and self._session is not None:
            if not self._state.get("stale") and not self._allowed(generation, action):
                return False
            remaining = retry_at - time.monotonic()
            if remaining <= 0 and not self._state.get("stale"):
                return True
            self._wake.wait(min(remaining, threading.TIMEOUT_MAX) if remaining > 0 else None)
        return False

    def run(self):
        while True:
            with self._wake:
                self._wake.wait_for(lambda: self._closed or self._session is not None and bool(self._queue)
                                    and not self._state.get("stale"))
                if self._closed:
                    return
                action = self._queue.popleft()
                generation = self._generation
                if not self._allowed(generation, action):
                    continue

            result = self.client.send_chat_message(action.text, action.turn[0], lambda: self._allowed(generation, action))
            with self._wake:
                if generation != self._generation or self._session is None:
                    continue
                if action.turn[0] != self._session.party:
                    continue
                if result["ok"]:
                    self.message_sent.emit(action.text)
                    continue
                if result.get("uncertain") or result.get("session_lost"):
                    reason = ("Message outcome unknown. Check the game chat before restarting."
                              if result.get("uncertain") else "Connection lost. Please sign in again.")
                    self.stop_sending(generation=generation)
                    self.worker_error.emit(reason)
                    continue
                if result.get("error") == "message cancelled":
                    # The POST was not made. A temporary stale read can recover
                    # during the same turn; a changed turn will discard it.
                    if self._state.get("stale"):
                        self._queue.appendleft(action)
                    continue
                if result.get("error_kind") == "backoff" or result.get("http_status") == 429:
                    delay = result.get("retry_after", 0)
                    if delay > 0:
                        if self._wait_retry(generation, action, delay):
                            self._queue.appendleft(action)
                        continue
                self.worker_error.emit(Message("Could not send a message. {reason}", reason=request_error(result)))
