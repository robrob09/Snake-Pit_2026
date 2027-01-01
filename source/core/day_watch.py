"""Coordinate independent day reactions against the same live vote form."""

import threading

from PyQt5.QtCore import QThread, pyqtSignal

from .messages import Message, request_error
from .vote_reactions import REACTIVE, WAITING_FOR_DAY, DayReaction, can_arm_next_reply, day_form_ready, day_open
from .vote_safety import key


class DayWatchWorker(QThread):
    state_changed = pyqtSignal(str, bool, object)
    voted = pyqtSignal(object)
    error = pyqtSignal(object)
    day_form_requested = pyqtSignal(object)

    # Match at most one reaction per poll, in the shared priority order.
    PRIORITY = REACTIVE

    def __init__(self, client, safety):
        super().__init__()
        self.client, self.safety = client, safety
        self._condition = threading.Condition()
        self._state = {}
        self._watchers = {}
        self._revision = 0
        self._closed = False

    def update_game_state(self, state):
        with self._condition:
            self._state = state
            self._revision += 1
            self._condition.notify_all()

    def refresh_protection(self):
        with self._condition:
            self._revision += 1
            self._condition.notify_all()

    def arm(self, mode, target="", seconds=6):
        with self._condition:
            state = self._state
            timing = state.get("turn_timing")
            protection = self.safety.snapshot(mode)
            early = mode == "reply" and can_arm_next_reply(state, protection)
            ready = (day_open(state) and state.get("nickname") and not state.get("finish_off_acted")
                     and self.client.finish_off_turn != timing.key and not protection.actor_blocked(state))
            if (self._closed or mode not in self.PRIORITY or mode in self._watchers
                    or not (early or ready)
                    or mode != "reply" and not target):
                return False
            self._watchers[mode] = DayReaction(state, mode, target, seconds)
            self._revision += 1
            self._condition.notify_all()
        self.state_changed.emit(mode, True, WAITING_FOR_DAY if early else "Watching for new votes.")
        return True

    def disarm(self, mode=None, reason="Day reaction stopped."):
        with self._condition:
            modes = tuple(self._watchers) if mode is None else (mode,) if mode in self._watchers else ()
            for name in modes:
                del self._watchers[name]
            self._revision += 1
            self._condition.notify_all()
        for name in modes:
            self.state_changed.emit(name, False, reason)

    def stop_thread(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        self.disarm()

    def _valid(self, mode, watcher, state, target):
        with self._condition:
            latest = self._state
            return (not self._closed and self._watchers.get(mode) is watcher
                    and latest.get("log") == state.get("log")
                    and latest.get("turn_timing") == state.get("turn_timing")
                    and latest.get("vote_revision") == state.get("vote_revision")
                    and latest.get("options") == state.get("options")
                    and latest.get("nickname") == state.get("nickname") and not latest.get("finish_off_acted")
                    and day_open(latest) and day_form_ready(latest)
                    and self.client.finish_off_turn != watcher.turn
                    and not self.safety.block_reason(latest, target, form=latest, mode=mode))

    def run(self):
        seen = -1
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._closed or self._revision != seen)
                if self._closed:
                    return
                seen = self._revision
                state = self._state
                watchers = self._watchers.copy()
            for mode in self.PRIORITY:
                watcher = watchers.get(mode)
                if watcher is None:
                    continue
                previous, waiting = watcher.previous, watcher.waiting
                decision = watcher.evaluate(state, self.safety.snapshot(mode))
                if decision.finished:
                    self.disarm(mode, decision.reason)
                    continue
                if waiting and not watcher.waiting:
                    if not day_form_ready(state):
                        self.day_form_requested.emit(watcher.turn)
                    self.state_changed.emit(mode, True, "Watching for new votes.")
                if not decision.target:
                    if decision.reason:
                        self.state_changed.emit(mode, True, decision.reason)
                    continue
                target = decision.target
                option = next((item for item in state.get("options", ()) if key(item["name"]) == key(target)), None)
                if not option or not self._valid(mode, watcher, state, target):
                    watcher.previous = previous
                    continue
                timing = state["turn_timing"]
                result = self.client.send_vote(
                    state["party_id"], option["value"],
                    lambda: self._valid(mode, watcher, state, target),
                    form_revision=state.get("vote_revision"), finish_off_turn=timing.key,
                    reuse_poll_connection=True,
                    deadline=timing.started_at + timing.duration_seconds if timing.observed_live else None,
                )
                if result["ok"]:
                    self.voted.emit({"target": option["name"], "mode": mode, "has_more": False})
                    self.disarm(reason="A vote was sent. Day reactions stopped.")
                    break
                if result.get("uncertain"):
                    self.disarm(reason="Vote outcome unknown. Check the game before restarting.")
                    self.error.emit("Vote outcome unknown. Check the game before restarting.")
                    break
                if result.get("error") in {"vote cancelled", "vote form changed", "finish-off turn already used"}:
                    watcher.previous = previous
                    continue
                self.disarm(mode, Message("Could not vote. {reason}", reason=request_error(result)))
                break
