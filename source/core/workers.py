import threading
import time
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from math import isfinite

from PyQt5.QtCore import QThread, pyqtSignal

from .anti_check import CheckSession, addressed_message
from .boss_chat_worker import AntiFreezeWorker
from .critical_phrases import name_key
from .calc import CalcMonitor, DEPARTURES
from .messages import Message, request_error
from .finish_off import TurnTiming, TurnTracker, form_matches_turn, phase_duration, read_turn_phase, turn_actors
from .freeze_monitor import FreezeMonitor, FreezeRequest
from .live_log import LiveLogMonitor, LiveLogRequest
from .parties import CATALOGUE_INTERVAL
from .refresh import DEFAULT_REFRESH_MS, REFRESH_STEP_MS
from .turn_closures import TurnClosureLog
from .vote_reactions import DayReaction, REACTIVE, day_form_ready, day_open
from .vote_safety import key, matches_action, protection_mode


def _report_chat_failure(result, generation, stop_sending, worker_error):
    if result.get("uncertain"):
        reason = "Message outcome unknown. Check the game chat before restarting."
        if stop_sending(reason, generation):
            worker_error.emit(reason)
    elif result.get("session_lost"):
        stop_sending("Connection lost. Please sign in again.", generation)
    elif result.get("error") == "game location changed before sending":
        reason = "The game location changed. Messages stopped."
        if stop_sending(reason, generation):
            worker_error.emit(reason)
    elif result.get("error_kind") != "backoff":
        worker_error.emit(Message("Could not send a message. {reason}", reason=request_error(result)))


def find_vote_option(options, target):
    target = " ".join(target.split()).casefold()
    return next((option for option in options if " ".join(option["name"].split()).casefold() == target), None)


def _superseded_option(latest, checked_at, option):
    # Form refreshes can change the radio value without changing the party
    # revision. Only a newer read can supersede the action worker's own form.
    requested = latest.get("vote_request_at")
    if requested is None or checked_at is None or requested <= checked_at:
        return False
    timing = latest.get("turn_timing")
    return (not timing or not form_matches_turn(timing, latest.get("vote_phase"), requested)
            or not latest.get("can_vote") or not option
            or find_vote_option(latest.get("options", ()), option["name"]) != option)


def _wait_for_poll(wake, delay):
    # Windows can round an event wait up by a clock tick. Use sleep for the
    # final part of a timed wait without spinning between polls.
    delay = min(delay, threading.TIMEOUT_MAX)
    deadline = time.monotonic() + delay
    if delay > 0.020 and wake.wait(delay - 0.020):
        return
    remaining = deadline - time.monotonic()
    if remaining > 0 and not wake.is_set():
        time.sleep(remaining)


class SigninWorker(QThread):
    result_ready = pyqtSignal(object)

    def __init__(self, client, login, password):
        super().__init__()
        self.client = client
        self.login = login
        self.password = password

    def run(self):
        result = self.client.signin(self.login, self.password)
        self.password = ""
        self.result_ready.emit(result)


class CloseClientWorker(QThread):
    def __init__(self, client):
        super().__init__()
        self.client = client

    def run(self):
        self.client.close()


class FastVoteWorker(QThread):
    status_changed = pyqtSignal(str)
    queue_state_changed = pyqtSignal(object)
    worker_error = pyqtSignal(object)
    active_changed = pyqtSignal(bool)
    vote_done = pyqtSignal(object)
    queue_completed = pyqtSignal(object)

    def __init__(self, client, safety=None):
        super().__init__()
        self.client = client
        self.safety = safety
        self._game = {}
        self._reaction = None
        self._actions = ()
        self._strict_order = False
        self._repeat_sequence = False
        self._completed = set()
        self._run_thread = True
        self._vote_active = False
        self._interval_ms = DEFAULT_REFRESH_MS
        self._mode = "A"
        self._party_id = ""
        self._generation = 0
        self._queue = []
        self._position = 0
        self._single_target = ""
        self._success_count = 0
        self._wait_vote_window_close = False
        self._lock = threading.Lock()
        self._wake_event = threading.Event()
        self._last_status = ""
        self._last_queue_marker = None

    def stop_thread(self):
        with self._lock:
            self._run_thread = False
        self._wake_event.set()

    def set_interval_ms(self, value):
        with self._lock:
            self._interval_ms = max(REFRESH_STEP_MS, value)
        self._wake_event.set()

    def update_game_state(self, state):
        with self._lock:
            previous = self._game
            self._game = state
            wake = self._vote_active and (
                (self._reaction is not None and (
                    previous.get("log") is not state.get("log")
                    or previous.get("nickname") != state.get("nickname")
                    or day_form_ready(state) and not day_form_ready(previous)
                ))
                or previous.get("turn_timing") != state.get("turn_timing")
                or previous.get("finish_off_acted") != state.get("finish_off_acted")
                or previous.get("stale") != state.get("stale")
                or previous.get("party_id") != state.get("party_id")
            )
        if wake:
            self._wake_event.set()

    def start_voting(self, mode, targets, party_id, *, actions=(), seconds=6, strict_order=False, repeat=False):
        with self._lock:
            if mode in REACTIVE:
                if not day_open(self._game) or self._game["party_id"] != party_id or not self.safety:
                    return False
                if self._game.get("finish_off_acted") or self.client.finish_off_turn == self._game["turn_timing"].key:
                    return False
                if (mode != "reply" and len(targets) != 1) or not self._game.get("nickname"):
                    return False
                self._reaction = DayReaction(self._game, mode, targets[0] if targets else "", seconds)
            else:
                self._reaction = None
            if actions and (mode != "C" or len(actions) != len(targets)):
                return False
            self._actions = tuple(actions)
            self._strict_order = strict_order
            self._repeat_sequence = repeat
            self._completed.clear()
            self._mode = mode
            self._party_id = party_id
            self._generation += 1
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

        self._wake_event.set()
        self.active_changed.emit(True)
        self._emit_status("Watching for new votes." if mode in REACTIVE else "Prefire started.")
        self._emit_queue_state()
        return True

    def stop_voting(self, status_text="Prefire stopped.", generation=None):
        with self._lock:
            if generation is not None and self._generation != generation:
                return False
            self._vote_active = False
            self._generation += 1
            self._wait_vote_window_close = False
            self._queue = []
            self._single_target = ""
            self._position = 0
            self._success_count = 0
            self._last_queue_marker = None
        self._wake_event.set()
        self.active_changed.emit(False)
        self._emit_status(status_text)
        self._emit_queue_state()
        return True

    def current_state(self):
        with self._lock:
            return {
                "thread_active": self._run_thread,
                "vote_active": self._vote_active,
                "interval_ms": self._interval_ms,
                "party_id": self._party_id,
                "generation": self._generation,
                "game": self._game,
                "reaction": self._reaction,
                "actions": self._actions,
                "strict_order": self._strict_order,
                "repeat": self._repeat_sequence,
                "completed": frozenset(self._completed),
                "mode": self._mode,
                "queue": self._queue.copy(),
                "position": self._position,
                "single_target": self._single_target,
                "wait_close": self._wait_vote_window_close,
                "success_count": self._success_count,
            }

    def _clear_wait_close(self, generation):
        with self._lock:
            if self._generation == generation:
                self._wait_vote_window_close = False

    def _record_vote(self, generation, index):
        with self._lock:
            if not self._run_thread or not self._vote_active or self._generation != generation:
                return None
            self._wait_vote_window_close = True
            if self._mode == "C":
                self._completed.add(index)
                self._position = next((i for i in range(len(self._queue)) if i not in self._completed), len(self._queue))
                if self._repeat_sequence and self._position == len(self._queue):
                    self._completed.clear()
                    self._position = 0
            has_more = self._mode == "B" or (self._mode == "C" and self._position < len(self._queue))
            self._success_count += 1
            return self._success_count, has_more

    def _next_index(self, snapshot):
        for i in range(len(snapshot["queue"])):
            if i in snapshot["completed"]:
                continue
            if not snapshot["actions"] or matches_action(snapshot["game"], snapshot["actions"][i]):
                return i
            if snapshot.get("strict_order"):
                return -1
        return -1

    def _build_queue_state(self, snapshot):
        mode = snapshot["mode"]
        queue = snapshot["queue"]
        if mode == "C":
            completed_count = len(snapshot["completed"])
            current_index = self._next_index(snapshot) if snapshot["vote_active"] else -1
            next_target = queue[current_index] if current_index >= 0 else ""
        else:
            completed_count = 0
            current_index = 0 if snapshot["vote_active"] and queue else -1
            next_target = queue[0] if queue else ""
        return {
            "mode": mode,
            "queue": queue,
            "completed_count": completed_count,
            "completed": snapshot["completed"],
            "actions": snapshot["actions"],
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
            state["completed"],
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

    def _sleep_cycle(self, start_time, interval_ms, retry_after=0):
        elapsed = time.monotonic() - start_time
        delay = max(retry_after, interval_ms / 1000 - elapsed)
        if delay > 0:
            _wait_for_poll(self._wake_event, delay)

    def _can_send(self, generation):
        with self._lock:
            return self._run_thread and self._vote_active and self._generation == generation

    def _vote_block(self, snapshot, target, form, index=None):
        if not self.safety:
            return ""
        state = snapshot["game"]
        action = snapshot["actions"][index] if snapshot["actions"] and index is not None and index >= 0 else None
        if reason := self.safety.block_reason(state, target, form=form, action=action,
                                              mode=protection_mode(snapshot["mode"])):
            return reason
        timing = state.get("turn_timing")
        if not timing or not form_matches_turn(timing, form.get("vote_phase"), form.get("request_at")):
            return "Waiting for vote window."
        if snapshot["actions"]:
            current = dict(state, role=form.get("role") or state.get("role"))
            if index is None or index < 0 or not matches_action(current, snapshot["actions"][index]):
                return "Waiting for the selected action."
        if state.get("finish_off_acted") or self.client.finish_off_turn == timing.key:
            return "You have already acted this turn."
        if key(state.get("nickname")) in timing.actors:
            return "You have already acted this turn."
        if timing.phase.name == "day" and key(target) == key(state.get("nickname")):
            return "The selected target is unavailable. Click was not performed."
        return ""

    def _still_valid(self, snapshot, target, form, index=None):
        if not self._can_send(snapshot["generation"]):
            return False
        if not self.safety:
            return True
        with self._lock:
            latest = self._game
        if (latest.get("log") != snapshot["game"].get("log")
                or latest.get("turn_timing") != snapshot["game"].get("turn_timing")):
            return False
        if snapshot["reaction"] and (
            not latest.get("can_vote") or latest.get("vote_revision") != form.get("vote_revision")
            or latest.get("options") != form.get("options")
        ):
            return False
        if _superseded_option(latest, form.get("request_at"), find_vote_option(form.get("options", ()), target)):
            return False
        return not self._vote_block(dict(snapshot, game=latest), target, form, index)

    def _react(self, snapshot):
        game = snapshot["game"]
        generation = snapshot["generation"]
        decision = snapshot["reaction"].evaluate(game, self.safety.snapshot(snapshot["mode"]))
        if decision.finished:
            self.stop_voting(decision.reason, generation)
            return
        if not decision.target:
            if decision.reason:
                self._emit_status(decision.reason)
            self._wake_event.wait()
            return
        # The monitor already has the authenticated form. Do not fetch a
        # second page, poll again or round-trip through the GUI on a trigger.
        form = dict(game, request_at=game.get("vote_request_at"))
        timing = game["turn_timing"]
        end = timing.started_at + timing.duration_seconds if timing.observed_live else None
        reason = self._vote_block(snapshot, decision.target, form)
        option = find_vote_option(form.get("options", ()), decision.target)
        if reason or not option or not form.get("can_vote") or form.get("request_at") is None:
            self._emit_status(reason or "Voting is unavailable. Click was not performed.")
            return
        result = self.client.send_vote(
            snapshot["party_id"], option["value"],
            lambda: self._still_valid(snapshot, decision.target, form), form_revision=game.get("vote_revision"),
            finish_off_turn=snapshot["reaction"].turn, reuse_poll_connection=True, deadline=end,
        )
        if not self._can_send(generation):
            return
        if result["ok"]:
            self._vote_succeeded(snapshot, option, 0)
        elif result.get("uncertain"):
            self.stop_voting("Vote outcome unknown. Verify it in the game before restarting.", generation)
        else:
            if self.stop_voting("", generation):
                self.worker_error.emit(Message("Could not vote. {reason}", reason=request_error(result)))

    def _vote_succeeded(self, snapshot, option, index):
        generation = snapshot["generation"]
        recorded = self._record_vote(generation, index)
        if recorded is None:
            return
        count, has_more = recorded
        payload = {"target": option["name"], "count": count, "mode": snapshot["mode"], "has_more": has_more}
        self.vote_done.emit(payload)
        self._emit_queue_state()
        if not has_more and self.stop_voting("", generation):
            self.queue_completed.emit(payload)

    def run(self):
        failures = 0
        while True:
            self._wake_event.clear()
            snapshot = self.current_state()
            if not snapshot["thread_active"]:
                break
            if not snapshot["vote_active"]:
                self._wake_event.wait()
                failures = 0
                continue

            generation = snapshot["generation"]
            if snapshot["reaction"]:
                self._react(snapshot)
                continue
            cycle_start = time.monotonic()
            state = self.client.fetch_vote_state(reader="prefire", party_id=snapshot["party_id"], max_age_ms=snapshot["interval_ms"])
            if not self._can_send(generation):
                continue
            if not state["ok"]:
                if state.get("session_lost"):
                    self.stop_voting("Session expired. Prefire stopped.", generation)
                    continue
                if state.get("error_kind") == "stale_form":
                    self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                    continue
                if state.get("error_kind") != "backoff":
                    self.worker_error.emit(Message("Prefire error. {reason}", reason=request_error(state)))
                failures += 1
                self._sleep_cycle(cycle_start, max(snapshot["interval_ms"], min(5000, 250 * 2 ** min(failures, 5))), state.get("retry_after", 0))
                continue
            failures = 0
            cycle_start = min(cycle_start, state.get("poll_started_at", cycle_start))

            if state["game_id"] and state["game_id"] != snapshot["party_id"]:
                self.stop_voting("Party changed. Prefire stopped.", generation)
                continue
            if not state["in_game"]:
                self._clear_wait_close(generation)
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            index = self._next_index(snapshot)
            next_target = snapshot["queue"][index] if index >= 0 else ""
            self._emit_queue_state()
            if not next_target:
                self._emit_status("Waiting for the selected action." if snapshot["actions"] else "No target selected.")
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            if snapshot["wait_close"] and (not state["can_vote"] or self.safety and
                    snapshot["game"].get("turn_timing") and self.client.finish_off_turn != snapshot["game"]["turn_timing"].key):
                self._clear_wait_close(generation)

            if snapshot["wait_close"]:
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            if not state["can_vote"]:
                self._emit_status("Waiting for vote window.")
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            option = find_vote_option(state["options"], next_target)
            if option is None:
                self._emit_status("Waiting for vote window.")
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue

            if reason := self._vote_block(snapshot, next_target, state, index):
                self._emit_status(reason)
                self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                continue
            timing = snapshot["game"].get("turn_timing")
            result = self.client.send_vote(
                state["game_id"], option["value"], lambda: self._still_valid(snapshot, next_target, state, index),
                form_revision=state.get("revision"), reuse_poll_connection=True,
                finish_off_turn=timing.key if timing else None,
            )
            if not self._can_send(generation):
                continue
            if not result["ok"]:
                if result.get("uncertain"):
                    reason = "Vote outcome unknown. Verify it in the game before restarting."
                    if self.stop_voting(reason, generation):
                        self.worker_error.emit(reason)
                elif result.get("session_lost"):
                    self.stop_voting("Session expired. Prefire stopped.", generation)
                elif result["error"] == "party changed before vote":
                    self.stop_voting("Party changed. Prefire stopped.", generation)
                elif result["error"] in {"vote form changed", "vote cancelled", "finish-off turn already used"}:
                    self._sleep_cycle(cycle_start, snapshot["interval_ms"])
                else:
                    if result.get("error_kind") != "backoff":
                        self.worker_error.emit(Message("Could not vote. {reason}", reason=request_error(result)))
                    self._sleep_cycle(cycle_start, max(snapshot["interval_ms"], 500), result.get("retry_after", 0))
                continue

            self._vote_succeeded(snapshot, option, index)

            self._sleep_cycle(cycle_start, snapshot["interval_ms"])


@dataclass(frozen=True, eq=False)
class _FinishOffVote:
    turn_key: tuple
    target: str
    offset_ms: int | None
    immediate: bool = False

    @property
    def party_id(self):
        return self.turn_key[0]

    @property
    def is_day(self):
        return self.turn_key[2] == "day"


@dataclass(frozen=True)
class _PreparedVote:
    vote: _FinishOffVote
    timing: TurnTiming
    click_at: float
    checked_at: float
    log_at: float
    option: dict
    revision: int | None

    @property
    def deadline(self):
        deadline = self.click_at + FinishOffWorker.MAX_LATENESS
        return min(deadline, self.timing.click_at(0, 0)) if self.vote.immediate else deadline


class FinishOffWorker(QThread):
    plan_changed = pyqtSignal(object, float)
    vote_finished = pyqtSignal(object, object, bool)

    DAY_ENDED = "The day has ended. Click was not performed."
    TURN_ENDED = "The turn has ended. Click was not performed."
    UNVERIFIED = "The turn could not be verified. Click was not performed."
    TOO_LATE = "The scheduled time has passed. Click was not performed."
    PARTY_CHANGED = "The party changed. Click was not performed."
    ALREADY_VOTED = "You have already acted this turn."
    VOTE_UNAVAILABLE = "Voting is unavailable. Click was not performed."
    TARGET_UNAVAILABLE = "The selected target is unavailable. Click was not performed."
    FORM_CHANGED = "The voting form changed. Click was not performed."
    MAX_LATENESS = 0.05
    MAX_CHECK_AGE = 1.25
    MAX_LOG_AGE = 0.45
    PRECISE_WAIT_SECONDS = 0.024
    FINAL_SPIN_SECONDS = 0.001

    def __init__(self, client, safety=None):
        super().__init__()
        self.client = client
        self.safety = safety
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stopped = False
        self._state = {}
        self._vote = None
        self._blocked = ""

    def stop_thread(self):
        with self._lock:
            self._stopped = True
            self._vote = None
        self._wake.set()

    def update_game_state(self, state):
        with self._lock:
            previous, self._state = self._state, state
            blocked_before = self._blocked
            if self._vote is not None and not self._blocked:
                self._blocked = self._block_reason(state, self._vote)
            changed = self._blocked != blocked_before or any(
                previous.get(key) != state.get(key) for key in ("party_id", "turn_timing", "stale")
            )
        if changed:
            self._wake.set()

    def start_voting(self, timing, target, offset_ms, *, immediate=False):
        with self._lock:
            if self._stopped or self._vote is not None:
                return None
            vote = _FinishOffVote(timing.key, target, offset_ms, immediate)
            self._vote = vote
            self._blocked = self._block_reason(self._state, vote)
        self._wake.set()
        return vote

    def refresh_protection(self):
        with self._lock:
            if self._vote is not None and not self._blocked:
                self._blocked = self._block_reason(self._state, self._vote)
        self._wake.set()

    def stop_voting(self):
        with self._lock:
            self._vote = None
        self._wake.set()

    def _block_reason(self, state, vote):
        timing = state.get("turn_timing")
        ended = self.DAY_ENDED if vote.is_day else self.TURN_ENDED
        if state.get("party_id") != vote.party_id:
            if timing and timing.party_id == vote.party_id and timing.phase.name == "over":
                return ended
            return self.PARTY_CHANGED
        if (
            state.get("stale") or timing is None or timing.party_id != vote.party_id
            or timing.phase.name in {"waiting", "before_day"}
        ):
            return self.UNVERIFIED
        if timing.key != vote.turn_key or not timing.phase.is_open:
            return ended
        if self.safety and (reason := self.safety.block_reason(state, vote.target, action=vote.turn_key[2], mode="finish")):
            return reason
        if state.get("finish_off_acted") or self.client.finish_off_turn == vote.turn_key:
            return self.ALREADY_VOTED
        if timing.started_at is None:
            return self.UNVERIFIED
        request_at = state.get("vote_request_at")
        if request_at is not None and form_matches_turn(timing, state.get("vote_phase"), request_at):
            if not state.get("can_vote"):
                return self.VOTE_UNAVAILABLE
            if find_vote_option(state.get("options", ()), vote.target) is None:
                return self.TARGET_UNAVAILABLE
        return ""

    def _complete(self, vote, message, is_error=True):
        with self._lock:
            if self._vote is not vote:
                return
            self._vote = None
        self.vote_finished.emit(vote, message, is_error)

    def _can_send(self, prepared):
        with self._lock:
            vote = prepared.vote
            if self._vote is not vote or self._blocked or self._state.get("turn_timing") != prepared.timing:
                return False
            if _superseded_option(self._state, prepared.checked_at, prepared.option):
                self._blocked = self.FORM_CHANGED
                return False
            if self.safety:
                self._blocked = self.safety.block_reason(self._state, vote.target, action=vote.turn_key[2], mode="finish")
                if self._blocked:
                    return False
            now = time.monotonic()
            return (
                prepared.click_at <= now <= prepared.deadline
                and now - prepared.checked_at <= self.MAX_CHECK_AGE
                and now - prepared.log_at <= self.MAX_LOG_AGE
            )

    def _wait_until(self, deadline):
        while not self._wake.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            if remaining > self.PRECISE_WAIT_SECONDS:
                # Windows event waits can round up to a clock tick. Reserve
                # the last part for sleep's high-resolution waitable timer.
                self._wake.wait(remaining - self.PRECISE_WAIT_SECONDS)
            elif remaining > self.FINAL_SPIN_SECONDS:
                time.sleep(remaining - self.FINAL_SPIN_SECONDS)
        return True

    def run(self):
        shown_plan = prepared = unverified = None
        while True:
            self._wake.clear()
            with self._lock:
                if self._stopped:
                    return
                vote, state, blocked = self._vote, self._state, self._blocked
            if vote is None:
                shown_plan = prepared = unverified = None
                self._wake.wait()
                continue
            if blocked:
                self._complete(vote, blocked)
                continue

            timing = state["turn_timing"]
            offset_ms = timing.default_offset_ms if vote.offset_ms is None else vote.offset_ms
            ready = prepared is not None and prepared.vote is vote and prepared.timing == timing
            # Only a separate, explicit last-second click can take this path.
            # A late scheduled action must never turn into an immediate one.
            if vote.immediate and not ready:
                if not timing.last_day_window(time.monotonic()):
                    self._complete(vote, self.TOO_LATE)
                    continue
                prepared = self._prepare_vote(vote, timing, 0, 0)
                if prepared is None:
                    with self._lock:
                        reason = self._blocked
                    self._complete(vote, reason or self.UNVERIFIED)
                continue
            vote_rtt = self._rtt_ms(state.get("vote_ping_ms"))
            if vote_rtt is None:
                vote_rtt = self._rtt_ms(state.get("ping_ms"))
            click_at = prepared.click_at if ready else timing.click_at(offset_ms, vote_rtt or 0)
            plan = vote, click_at
            if not vote.immediate and shown_plan != plan:
                self.plan_changed.emit(*plan)
                shown_plan = plan

            now = time.monotonic()
            if now > click_at + self.MAX_LATENESS:
                self._complete(vote, self.UNVERIFIED if unverified == (vote, timing) else self.TOO_LATE)
                continue
            if not ready:
                if now >= click_at:
                    self._complete(vote, self.UNVERIFIED if unverified == (vote, timing) else self.TOO_LATE)
                    continue
                # Start the uncached form and log reads early enough to send at
                # the scheduled time without adding their two round trips.
                log_rtt = (self._rtt_ms(state.get("log_ping_ms")) or 0) / 1000
                lead = min(1.0, max(0.18, 0.07 + 2 * ((vote_rtt or 0) / 1000 + log_rtt)))
                if now < click_at - lead:
                    if click_at - lead - now > 0.5:
                        self._wake.wait(0.5)
                    else:
                        self._wait_until(click_at - lead)
                    continue
                log_lead = min(0.5, 0.035 + 1.5 * log_rtt)
                prepared = self._prepare_vote(vote, timing, offset_ms, log_lead)
                if prepared is None:
                    # The next poll can confirm late opening evidence and update
                    # the plan. Never send using the superseded timing.
                    unverified = vote, timing
                    self._wake.wait(max(0, click_at + self.MAX_LATENESS - time.monotonic()))
                continue
            if now < click_at:
                self._wait_until(click_at)
                continue

            result = self.client.send_vote(
                vote.party_id, prepared.option["value"],
                lambda: self._can_send(prepared),
                form_revision=prepared.revision,
                deadline=prepared.deadline,
                finish_off_turn=vote.turn_key,
            )
            if result["ok"]:
                text = "Click performed. Voted for {target}." if vote.is_day else "Night action sent to {target}."
                self._complete(vote, Message(text, target=prepared.option["name"]), is_error=False)
            elif result.get("uncertain"):
                self._complete(vote, "Click outcome is unknown. Check the vote in the game.")
            elif result["error"] == "vote cancelled":
                with self._lock:
                    blocked = self._blocked
                    new_timing = self._state.get("turn_timing")
                if not blocked and new_timing != timing:
                    prepared = None
                    continue
                self._complete(vote, blocked or (
                    self.TOO_LATE if time.monotonic() > click_at + self.MAX_LATENESS else self.UNVERIFIED
                ))
            elif result["error"] == "party changed before vote":
                self._complete(vote, self.PARTY_CHANGED)
            elif result["error"] == "vote form changed":
                self._complete(vote, self.FORM_CHANGED)
            elif result["error"] == "finish-off turn already used":
                self._complete(vote, self.ALREADY_VOTED)
            else:
                self._complete(vote, Message("Could not vote. {reason}", reason=request_error(result)))

    def _prepare_vote(self, vote, timing, offset_ms, log_lead):
        checked_at = time.monotonic()
        # Until the fresh RTT is known, zero latency gives the latest possible send.
        deadline = timing.click_at(0, 0) if vote.immediate else timing.click_at(offset_ms, 0) + self.MAX_LATENESS
        if vote.immediate:
            # The public log and authenticated form have independent sessions
            # and locks. Neither read requires the result of the other.
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="finish-log") as reader:
                pending = reader.submit(self.client.fetch_log_state, vote.party_id, deadline=deadline)
                form = self.client.fetch_vote_state(for_action=True, deadline=deadline)
                live = pending.result()
        else:
            form = self.client.fetch_vote_state(for_action=True, deadline=deadline)
        with self._lock:
            if self._vote is not vote or self._blocked or self._state.get("turn_timing") != timing:
                return None
        if form.get("error_kind") == "deadline" or time.monotonic() > deadline:
            return self._reject_vote(vote, self.TOO_LATE)
        if not form["ok"]:
            reason = Message("Could not check the voting form. {reason}", reason=request_error(form))
            return self._reject_vote(vote, reason)
        if form["game_id"] and form["game_id"] != vote.party_id:
            return self._reject_vote(vote, self.PARTY_CHANGED)
        rtt = self._rtt_ms(form.get("ping_ms"))
        if rtt is None:
            return self._reject_vote(vote, self.UNVERIFIED)
        checked_at = form.get("request_at", checked_at)
        click_at = timing.click_at(offset_ms, rtt)
        if not vote.immediate:
            deadline = click_at + self.MAX_LATENESS
        if not vote.immediate and self._wait_until(click_at - log_lead):
            with self._lock:
                if self._vote is not vote or self._blocked or self._state.get("turn_timing") != timing:
                    return None
        if time.monotonic() > deadline:
            return self._reject_vote(vote, self.TOO_LATE)
        if not vote.immediate or (
            live["ok"] and not live["receipt"].cached
            and time.monotonic() - live["receipt"].sampled_at > self.MAX_LOG_AGE
            and time.monotonic() - checked_at <= self.MAX_CHECK_AGE
        ):
            # A slow form may outlive the concurrent log sample. Refresh the
            # read only, never the action, while that form is still current.
            live = self.client.fetch_log_state(vote.party_id, deadline=deadline)
        with self._lock:
            if self._vote is not vote or (not self._blocked and self._state.get("turn_timing") != timing):
                return None
            blocked = self._blocked
            nickname = self._state.get("nickname", "")
        if blocked:
            return self._reject_vote(vote, blocked)
        if live.get("error_kind") == "deadline" or time.monotonic() > deadline:
            return self._reject_vote(vote, self.TOO_LATE)
        if not live["ok"] or live["receipt"].cached:
            reason = self.UNVERIFIED
        else:
            log = live["log"]
            phase = read_turn_phase(log)
            current = TurnTiming(log.game_id, phase, phase_duration(log, phase.name))
            if log.game_id != vote.party_id:
                reason = self.PARTY_CHANGED
            elif self.safety and (block := self.safety.verify_scheduled(
                self._state, vote.target, log, form, action=vote.turn_key[2], mode="finish"
            )):
                reason = block
            elif phase.name in {"waiting", "before_day"} or phase.number < timing.phase.number and phase.name != "over":
                reason = self.UNVERIFIED
            elif current.key != vote.turn_key:
                reason = self.DAY_ENDED if vote.is_day else self.TURN_ENDED
            else:
                actors = turn_actors(log, phase)
                if actors and not nickname and not form["can_vote"]:
                    identity = self.client.fetch_display_name(deadline=deadline)
                    if identity["ok"]:
                        nickname = identity["nickname"]
                if nickname.casefold() in actors:
                    reason = self.ALREADY_VOTED
                elif not form_matches_turn(timing, form.get("vote_phase"), checked_at):
                    reason = self.FORM_CHANGED
                elif form["game_id"] != vote.party_id or not form["can_vote"]:
                    reason = self.VOTE_UNAVAILABLE
                elif (option := find_vote_option(form["options"], vote.target)) is None:
                    reason = self.TARGET_UNAVAILABLE
                elif phase == timing.phase and current.duration_seconds == timing.duration_seconds:
                    if vote.immediate:
                        click_at = time.monotonic()
                        if click_at >= deadline:
                            return self._reject_vote(vote, self.TOO_LATE)
                    return _PreparedVote(vote, timing, click_at, checked_at, live["receipt"].sampled_at, option, form.get("revision"))
                else:
                    return None
        return self._reject_vote(vote, reason)

    def _reject_vote(self, vote, reason):
        with self._lock:
            reason = self._blocked or reason
        self._complete(vote, reason)
        self._wake.set()

    @staticmethod
    def _rtt_ms(value):
        valid = isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and value >= 0
        return value if valid else None


class AntiAfkWorker(QThread):
    status_changed = pyqtSignal(str)
    worker_error = pyqtSignal(object)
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
        self._party_id = ""
        self._generation = 0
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

    def start_sending(self, messages, interval_seconds, party_id):
        clean_messages = [str(message).strip() for message in messages if str(message).strip()]
        with self._lock:
            self._party_id = party_id
            self._generation += 1
            self._messages = clean_messages
            self._interval_seconds = min(300, max(30, int(interval_seconds)))
            self._send_active = bool(clean_messages)
            self._send_immediately = bool(clean_messages)
            self._last_sent_message = None
        self._wake_event.set()
        if clean_messages:
            self.active_changed.emit(True)
            self._emit_status("AntiAFK started.")

    def stop_sending(self, status_text="AntiAFK stopped.", generation=None):
        with self._lock:
            if generation is not None and generation != self._generation:
                return False
            self._send_active = False
            self._generation += 1
            self._send_immediately = False
            self._messages = []
            self._last_sent_message = None
        self._wake_event.set()
        self.active_changed.emit(False)
        self._emit_status(status_text)
        return True

    def current_state(self):
        with self._lock:
            return {
                "thread_active": self._run_thread,
                "send_active": self._send_active,
                "send_immediately": self._send_immediately,
                "messages": self._messages.copy(),
                "interval_seconds": self._interval_seconds,
                "party_id": self._party_id,
                "generation": self._generation,
            }

    def _consume_send_immediately(self, generation):
        with self._lock:
            if self._generation != generation or not self._send_immediately:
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

    def _can_send(self, generation):
        with self._lock:
            return self._run_thread and self._send_active and self._generation == generation

    def run(self):
        retry_after = 0
        while True:
            self._wake_event.clear()
            snapshot = self.current_state()
            if not snapshot["thread_active"]:
                break

            if not snapshot["send_active"]:
                self._wake_event.wait()
                retry_after = 0
                continue

            generation = snapshot["generation"]
            send_now = snapshot["send_immediately"] and self._consume_send_immediately(generation)
            if not send_now:
                if self._wake_event.wait(min(threading.TIMEOUT_MAX, max(snapshot["interval_seconds"], retry_after))):
                    continue

            if not self._can_send(generation):
                continue
            if not snapshot["messages"]:
                self.worker_error.emit("Select at least one message.")
                continue

            message = self._choose_message(snapshot["messages"])
            result = self.client.send_chat_message(message, snapshot["party_id"], lambda: self._can_send(generation))
            if not self._can_send(generation):
                continue
            retry_after = result.get("retry_after", 0)
            if not result["ok"]:
                _report_chat_failure(result, generation, self.stop_sending, self.worker_error)
                continue

            with self._lock:
                if self._generation == generation:
                    self._last_sent_message = message
            self.message_sent.emit(message)


class AntiCheckWorker(QThread):
    """Consume the existing log stream off the GUI and polling threads."""

    status_changed = pyqtSignal(object, bool)
    active_changed = pyqtSignal(bool)

    def __init__(self, client):
        super().__init__()
        self.client = client
        self._wake = threading.Condition()
        self._closed = False
        self._session = None
        self._state = {}
        self._baseline = None

    def update_game_state(self, state):
        with self._wake:
            self._state = state
            if self._session is None:
                return
            if state.get("party_id") != self._session.party_id or not state.get("in_party"):
                self._session = self._baseline = None
                self.active_changed.emit(False)
            self._wake.notify_all()

    def arm(self, options):
        with self._wake:
            state = self._state
            if self._closed or self._session or not state.get("in_party") or not state.get("party_id"):
                return False
            self._session = CheckSession(state["party_id"], options)
            self._baseline = state
            self._wake.notify_all()
        self.active_changed.emit(True)
        return True

    def stop_sending(self):
        with self._wake:
            self._session = self._baseline = None
            self._wake.notify_all()
        self.active_changed.emit(False)

    def set_excluded(self, names):
        with self._wake:
            if self._session:
                self._session.set_excluded(names)
                self._wake.notify_all()

    def stop_thread(self):
        with self._wake:
            self._closed = True
        self.stop_sending()

    def _current(self, session):
        with self._wake:
            return not self._closed and self._session is session

    def _can_send(self, session, actor):
        with self._wake:
            state = self._state
            log = state.get("log")
            return (session is not None and self._current(session) and not state.get("stale") and state.get("in_party")
                    and state.get("party_id") == session.party_id and state.get("nickname")
                    and log and log.complete and not log.is_over and log.game_id == session.party_id
                    and state.get("statuses", {}).get(name_key(actor)) not in DEPARTURES.values()
                    and session.still_eligible(log, actor)
                    and name_key(state["nickname"]) != name_key(actor))

    def _respond(self, session, actor):
        try:
            message = addressed_message(actor, session.options.phrase)
        except ValueError as error:
            self.status_changed.emit(str(error), True)
            return
        while self._can_send(session, actor):
            result = self.client.send_chat_message(message, session.party_id, lambda: self._can_send(session, actor))
            if not self._current(session):
                return
            if result["ok"]:
                self.status_changed.emit(Message("Sent: {message}", message=message), False)
                return
            if result.get("uncertain") or result.get("session_lost"):
                self.stop_sending()
                self.status_changed.emit("Message outcome unknown. Check the game chat before restarting."
                                         if result.get("uncertain") else "Connection lost. Please sign in again.", True)
                return
            if not self._can_send(session, actor):
                return
            if result.get("error_kind") != "backoff" and result.get("http_status") != 429:
                self.status_changed.emit(Message("Could not send a message. {reason}", reason=request_error(result)), True)
                return
            delay = result.get("retry_after", 0)
            if not delay:
                self.status_changed.emit(request_error(result), True)
                return
            with self._wake:
                self._wake.wait_for(lambda: not self._can_send(session, actor), delay)

    def run(self):
        last_state = None
        last_session = None
        while True:
            with self._wake:
                self._wake.wait_for(lambda: self._closed or self._session is not None and (
                    self._state is not last_state or self._session is not last_session))
                if self._closed:
                    return
                session = last_session = self._session
                state = last_state = self._state
                baseline, self._baseline = self._baseline, None
            try:
                if baseline:
                    session.update(baseline.get("log"), baseline.get("nickname"), baseline=True)
                log = state.get("log")
                if state.get("stale") or not log or not log.complete or not state.get("nickname"):
                    self.status_changed.emit("Waiting for a fresh game log.", False)
                    continue
                initial = session.previous is None
                authors = session.update(log, state["nickname"])
                if initial or baseline:
                    self.status_changed.emit("Watching for checks", False)
                for author in authors:
                    self._respond(session, author)
            except Exception as exc:
                if self._current(session):
                    self.stop_sending()
                    self.status_changed.emit(Message("Check recognition stopped: {reason}", reason=str(exc)), True)


class CalcWorker(QThread):
    view_changed = pyqtSignal(int, int, object)

    def __init__(self, client, public_client, interval_ms=DEFAULT_REFRESH_MS):
        super().__init__()
        self.client = client
        self._public_client = public_client
        self._interval_ms = interval_ms
        self._stopped = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._requests = {}
        self._presence = {}
        self._recent_own_id = ""
        self._finals = {}
        self._monitors = {}
        self._published = {}
        self._reads = {}
        self._shared_reads = {}
        self._poll_at = 0

    def stop_thread(self):
        self._stopped.set()
        self._wake.set()

    def set_interval_ms(self, value):
        self._interval_ms = max(REFRESH_STEP_MS, value)
        self._wake.set()

    def set_request(self, window_id, request):
        with self._lock:
            if request is None:
                self._requests.pop(window_id, None)
            else:
                self._requests[window_id] = request
        self._wake.set()

    def update_game_state(self, state, *, recent_own_id=""):
        with self._lock:
            changed_party = state.get("party_id") != self._presence.get("party_id")
            self._presence = state
            self._recent_own_id = state.get("party_id") or recent_own_id or self._recent_own_id
        if changed_party:
            self._wake.set()

    def remember_final(self, log, timeline=None):
        with self._lock:
            self._finals[log.game_id] = log, timeline
            if len(self._finals) > 8:
                del self._finals[next(iter(self._finals))]
        self._wake.set()

    def _read_once(self, key, fetch, *args):
        if key not in self._reads:
            self._reads[key] = fetch(*args)
        return self._reads[key]

    def _read_metadata(self, key, fetch, *args):
        taken, interval, result = self._shared_reads.get(key, (0, 0, None))
        if not 0 <= self._poll_at - taken < interval:
            result = fetch(*args)
            interval = max(CATALOGUE_INTERVAL, result.get("retry_after", 0))
            self._shared_reads[key] = self._poll_at, interval, result
        return result

    def fetch_current_parties(self):
        return self._read_metadata("catalogue", self._public_client.fetch_current_parties)

    def fetch_display_name(self):
        if self._public_client is self.client:
            return self._read_metadata("identity", self.client.fetch_display_name)
        return self._read_metadata("identity", self._public_client.fetch_display_name_for, self.client)

    def fetch_log_state(self, game_id):
        return self._read_once(game_id, self._public_client.fetch_log_state, game_id)

    def _poll(self, now):
        with self._lock:
            requests, presence, finals = self._requests.copy(), self._presence, self._finals.copy()
            recent_own_id = self._recent_own_id
        self._reads.clear()
        self._poll_at = now
        for window_id in self._monitors.keys() - requests.keys():
            del self._monitors[window_id]
            self._published.pop(window_id, None)
        for window_id, request in requests.items():
            def still_open():
                with self._lock:
                    return self._requests.get(window_id) is request and not self._stopped.is_set()

            if not still_open():
                continue
            monitor_type = {
                FreezeRequest: FreezeMonitor, LiveLogRequest: LiveLogMonitor,
            }.get(type(request), CalcMonitor)
            monitor = self._monitors.get(window_id)
            if not isinstance(monitor, monitor_type):
                monitor = self._monitors[window_id] = monitor_type(self)
            if isinstance(request, (FreezeRequest, LiveLogRequest)):
                view = monitor.poll(request, presence, recent_own_id, finals, now, still_open=still_open)
                result = request.generation, view
            else:
                final, _ = finals.get(request[1] or monitor.selected, (None, None))
                view = monitor.poll(request, presence, final, now, still_open=still_open)
                result = request[0], view
            if view is not None and still_open() and self._published.get(window_id) != result:
                self._published[window_id] = result
                self.view_changed.emit(window_id, *result)
        return bool(requests)

    def run(self):
        try:
            while True:
                self._wake.clear()
                if self._stopped.is_set():
                    return
                now = time.monotonic()
                active = self._poll(now)
                delay = max(0, self._interval_ms / 1000 - (time.monotonic() - now)) if active else None
                self._wake.wait(delay)
        finally:
            if self._public_client is not self.client:
                self._public_client.close()


class LogMonitorWorker(QThread):
    FORM_REFRESH_SECONDS = 1.0
    SESSION_EXPIRED_TEXT = "Connection lost. Please sign in again."
    CONNECTION_FAILURES = {"connect_timeout", "disconnected", "dns", "proxy", "refused", "tls", "transport"}

    game_state = pyqtSignal(object)
    players_changed = pyqtSignal(object)
    log_finalized = pyqtSignal(object, object)
    monitor_error = pyqtSignal(object)
    session_expired = pyqtSignal(str)

    def __init__(self, client, interval_ms=DEFAULT_REFRESH_MS):
        super().__init__()
        self.client = client
        self.vote_safety = None
        self._stopped = threading.Event()
        self._wake = threading.Event()
        self._presence_wake = threading.Event()
        self._vote_wake = threading.Event()
        self._presence_lock = threading.Lock()
        self._requested_day = None
        self._raw_presence = None
        self._form = {}
        self._presence = None
        self._interval_ms = interval_ms
        self._last_players = []
        self._last_state = None
        self._party = ""
        self._log = None
        self._turn_tracker = TurnTracker()
        self._turn_timing = None
        self._turn_closures = TurnClosureLog(self._turn_tracker.turns)
        self._identity = "", ""
        self._log_failures = 0
        self._log_stale = False
        self._last_log_at = None
        self._retry_log_at = 0
        self._party_finished = False
        self._finished_log = None
        self._pending_finals = {}

    def stop_thread(self):
        self._stopped.set()
        self._wake.set()
        self._presence_wake.set()
        self._vote_wake.set()

    def set_interval_ms(self, value):
        self._interval_ms = max(REFRESH_STEP_MS, value)
        self._wake.set()
        self._presence_wake.set()
        self._vote_wake.set()

    @staticmethod
    def _backoff(failures):
        return min(5.0, 0.25 * 2 ** min(failures, 5))

    def _publish(self, state):
        if self.vote_safety is not None:
            self.vote_safety.observe(state)
        players = state.get("players", [])
        if players != self._last_players:
            self._last_players = players
            self.players_changed.emit(players)
        if state != self._last_state:
            self._last_state = state
            self.game_state.emit(state)

    def _remember_final(self, log_state):
        log = log_state["log"]
        if log != self._finished_log:
            self._finished_log = log
            self.log_finalized.emit(log, log_state.get("freeze_timeline"))

    def _take_final(self, now):
        party = next((party for party, (_, after) in self._pending_finals.items() if now >= after), None)
        if party is not None:
            tries, _ = self._pending_finals.pop(party)
            return party, tries
        return None

    def _finish_final(self, party, tries, log_state, now, journal=None):
        if self._stopped.is_set() or (party == self._party and not self._party_finished):
            return
        if log_state["ok"] and not getattr(log_state.get("receipt"), "cached", False):
            log = log_state["log"]
            saved = self._turn_closures.record(log, journal)
            if not log_state["is_over"]:
                self._pending_finals[party] = 0, now + 8
                return
            if party == self._party:
                self._log = log_state
            self._remember_final(log_state)
            if saved and log.complete:
                self._turn_tracker.turns.discard(party)
                return
        if tries < 5:
            delay = max(min(8, 2 ** tries), log_state.get("retry_after", 0))
            increment = log_state.get("error_kind") != "backoff"
            self._pending_finals[party] = tries + increment, now + delay
        else:
            self._turn_tracker.turns.discard(party)

    def _next_log_at(self):
        if self._last_log_at is None:
            return 0
        due = self._last_log_at + self._interval_ms / 1000
        return max(due, self._retry_log_at) if self._log_failures else due

    def _party_state(self, state, now, *, use_latest_presence=False):
        party = state["party_id"]
        if party != self._party:
            if self._party and not self._party_finished:
                self._pending_finals.setdefault(self._party, (0, now))
            self._party_finished = False
            self._party = party
            self._pending_finals.pop(party, None)
            self._log = None
            self._turn_timing = None
            self._turn_tracker.mark_gap()
            self._log_failures = 0
            self._log_stale = False
            self._last_log_at = None
        due = self._next_log_at()
        if party and not self._party_finished and now >= due:
            interval = self._interval_ms / 1000
            self._last_log_at = due if now - due < interval / 2 else now
            started = time.monotonic()
            log_state = self.client.fetch_log_state(party)
            receipt = log_state.get("receipt")
            if log_state["ok"]:
                self._log_failures = 0
                self._log_stale = bool(receipt is not None and receipt.cached or not log_state["log"].complete)
                if receipt is not None and receipt.cached:
                    self._turn_tracker.mark_gap()
                else:
                    self._log = log_state
                if receipt is not None and not receipt.cached:
                    self._turn_timing = self._turn_tracker.observe(log_state["log"], receipt, self._interval_ms)
            else:
                self._turn_tracker.mark_gap()
                self._log_stale = True
                self._log_failures += 1
                self._retry_log_at = now + (time.monotonic() - started) + max(self._backoff(self._log_failures), log_state.get("retry_after", 0))
                if log_state.get("error_kind") != "backoff":
                    self.monitor_error.emit(Message("Could not read the log. {reason}", reason=request_error(log_state)))

        latest = self._presence if use_latest_presence else None
        if latest is not None and latest["presence_revision"] == state["presence_revision"]:
            state = latest
        state = dict(state)
        if self._log:
            state.update(players=self._log["players"], log=self._log["log"], freeze=self._log["freeze"])
            if self._turn_timing is not None:
                state["turn_timing"] = self._turn_timing
                state["log_ping_ms"] = self._log["receipt"].rtt_ms
            if timeline := self._log.get("freeze_timeline"):
                state["freeze_timeline"] = timeline
        elif party:
            state["players"] = [option["name"] for option in state.get("options", ())]
        if self._log_stale:
            state["stale"] = True
        if self._log and self._log["is_over"] and not self._party_finished:
            self._party_finished = True
            self._vote_wake.set()
            self._remember_final(self._log)
            self._pending_finals[party] = 0, now + 1
        if self._party_finished:
            state.update(in_party=False, party_id="", game_id="", role="", own_status=None, options=[], can_vote=False, players=[])
        nickname = self._identity[1] if self._identity[0] == state["party_id"] else ""
        if not nickname and state.get("own_name") and state["party_id"]:
            nickname = state["own_name"]
            self._identity = state["party_id"], nickname
            self.client.remember_display_name(state["party_id"], nickname)
        state["nickname"] = nickname
        if not self._party_finished and self._turn_timing and self._turn_timing.phase.is_open:
            timing = self._turn_timing
            acted = nickname.casefold() in timing.actors or self.client.finish_off_turn == timing.key
            state["finish_off_acted"] = acted
            if (timing.started_at is not None and not acted and not state.get("stale") and state.get("can_vote")
                    and form_matches_turn(timing, state.get("vote_phase"), state.get("vote_request_at"))):
                state["finish_off_targets"] = tuple(option["name"] for option in state["options"])
        return state

    def _record_current(self, state, journal=None):
        log = state.get("log") if not state.get("stale") else None
        self._turn_closures.record(log, journal)

    def _publish_presence(self, state):
        # Publish membership changes even when a log request is still in flight.
        previous = self._presence
        changed = previous is None or any(previous[key] != state[key] for key in ("in_game", "party_id"))
        revision = (previous["presence_revision"] if previous else 0) + changed
        self._presence = dict(state, presence_revision=revision)
        if changed:
            self._publish(dict(self._presence, players=[]))
        self._wake.set()

    def _update_presence_error(self, state):
        error_kind = state.get("error_kind")
        if state.get("session_lost") or error_kind in self.CONNECTION_FAILURES:
            self.session_expired.emit(self.SESSION_EXPIRED_TEXT)
            self.stop_thread()
        elif error_kind != "backoff":
            self.monitor_error.emit(Message("Could not update game status. {reason}", reason=request_error(state)))

    def _poll_delay(self, last_poll, retry_at, failures, minimum=0):
        if last_poll is None:
            return 0
        period = max(minimum, self._interval_ms / 1000, self._backoff(failures) if failures else 0)
        return max(last_poll + period, retry_at) - time.monotonic()

    def _poll_presence(self):
        failures = 0
        last_poll = None
        retry_at = 0
        while True:
            self._presence_wake.clear()
            if self._stopped.is_set():
                break
            delay = self._poll_delay(last_poll, retry_at, failures)
            if delay > 0:
                _wait_for_poll(self._presence_wake, delay)
                continue
            last_poll = time.monotonic()
            presence = self.client.fetch_presence_state()
            if self._stopped.is_set():
                break
            if not presence["ok"]:
                failures += 1
                with self._presence_lock:
                    self._raw_presence = None
                    self._form = {}
                    if self._presence:
                        self._publish_presence(dict(self._presence, stale=True, ping_ms=None, vote_ping_ms=None))
                self._update_presence_error(presence)
            else:
                failures = 0
                with self._presence_lock:
                    previous = self._raw_presence
                    self._raw_presence = presence
                    if previous is None or previous["party_id"] != presence["party_id"]:
                        self._form = {}
                        self._vote_wake.set()
                    self._publish_presence(self.client.game_state_from_presence(presence, self._form))
            retry_at = time.monotonic() + presence.get("retry_after", 0)

    def request_day_form(self, turn):
        # A pre-armed reply should not have to wait for the next periodic
        # refresh of a night form. Use the existing single form reader.
        with self._presence_lock:
            if self._turn_timing and self._turn_timing.key == turn:
                self._requested_day = turn
                self._vote_wake.set()

    def _poll_vote_form(self):
        failures = 0
        last_revision = last_poll = None
        retry_at = 0
        while True:
            self._vote_wake.clear()
            if self._stopped.is_set():
                break
            with self._presence_lock:
                presence = self._raw_presence
                party = presence["party_id"] if presence else ""
                revision = self._presence["presence_revision"] if party else None
                timing = self._turn_timing
                urgent = bool(self._requested_day and timing and self._requested_day == timing.key
                              and party == timing.party_id and not failures and retry_at <= time.monotonic()
                              and not day_form_ready(dict(self._presence, turn_timing=timing)))
                self._requested_day = None
            if not party or (self._party_finished and party == self._party):
                self._vote_wake.wait()
                continue

            # A settings change reschedules the next read from the last
            # request. Only a new party needs a form immediately.
            if revision != last_revision:
                failures = 0
                last_revision, last_poll = revision, None
            delay = self._poll_delay(last_poll, retry_at, failures, self.FORM_REFRESH_SECONDS)
            if delay > 0 and not urgent:
                self._vote_wake.wait(min(delay, threading.TIMEOUT_MAX))
                continue
            cycle_start = time.monotonic()
            sample = self.client.fetch_vote_state(
                reader="monitor", party_id=party, max_age_ms=0 if urgent else int(self.FORM_REFRESH_SECONDS * 1000),
                reuse=True,
            )
            if self._stopped.is_set():
                break
            if sample.get("session_lost"):
                self._update_presence_error(sample)
                break
            quiet = sample.get("error_kind") == "stale_form"
            failures = 0 if sample["ok"] or quiet else failures + 1
            state_error = None
            with self._presence_lock:
                if self._raw_presence is None or self._presence["presence_revision"] != revision:
                    continue
                if sample["ok"]:
                    state = self.client.game_state_from_presence(self._raw_presence, sample)
                    if state["ok"]:
                        self._form = sample
                        self._publish_presence(state)
                    else:
                        state_error = state
                        self._form = {}
                        self._publish_presence(dict(self._presence, stale=True, ping_ms=None, vote_ping_ms=None))
                elif not quiet and self._form:
                    self._form = dict(self._form, own_status=None, ping_ms=None, request_at=None, options=[], can_vote=False)
                    self._publish_presence(self.client.game_state_from_presence(self._raw_presence, self._form))
            if state_error is not None:
                self._update_presence_error(state_error)
            last_poll = sample.get("poll_started_at", cycle_start)
            retry_at = time.monotonic() + sample.get("retry_after", 0)

    def run(self):
        presence_thread = threading.Thread(target=self._poll_presence, name="game-presence")
        vote_thread = threading.Thread(target=self._poll_vote_form, name="game-vote-form")
        presence_thread.start()
        vote_thread.start()
        archive_client = None
        try:
            with (
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="game-archive") as archive_pool,
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="game-journal") as journal,
            ):
                pending = None
                identity_job = None
                identity_party, next_identity = "", 0
                while True:
                    self._wake.clear()
                    if self._stopped.is_set():
                        break
                    state = self._presence
                    if state is not None:
                        current = self._party_state(state, time.monotonic(), use_latest_presence=True)
                        if self._stopped.is_set():
                            break
                        with self._presence_lock:
                            if state["presence_revision"] == self._presence["presence_revision"]:
                                self._publish(current)
                        self._record_current(current, journal)

                    now = time.monotonic()
                    if pending is not None and pending[2].done():
                        party, tries, download = pending
                        self._finish_final(party, tries, download.result(), now, journal)
                        pending = None
                    if pending is None and (job := self._take_final(now)) is not None:
                        if archive_client is None:
                            archive_client = self.client.calc_reader()
                        party, tries = job
                        download = archive_pool.submit(archive_client.fetch_log_state, party)
                        pending = party, tries, download
                        download.add_done_callback(lambda _future: self._wake.set())
                    if identity_job is not None and identity_job.done():
                        result = identity_job.result()
                        if result["ok"] and identity_party == self._party:
                            self._identity = identity_party, result["nickname"]
                            self.client.remember_display_name(identity_party, result["nickname"])
                            self._wake.set()
                        next_identity = now + max(15, result.get("retry_after", 0))
                        identity_job = None
                    timing = self._turn_timing
                    if (identity_job is None and self._party and not self._party_finished
                            and (timing is not None or state is not None and state.get("own_status"))
                            and self._identity[0] != self._party and (identity_party != self._party or now >= next_identity)):
                        if archive_client is None:
                            archive_client = self.client.calc_reader()
                        identity_party = self._party
                        identity_job = archive_pool.submit(archive_client.fetch_display_name_for, self.client)
                        identity_job.add_done_callback(lambda _future: self._wake.set())

                    next_log = self._next_log_at() if self._party and not self._party_finished else float("inf")
                    next_archive = min(
                        (after for _, after in self._pending_finals.values()), default=float("inf"),
                    ) if pending is None else float("inf")
                    delay = max(0, min(next_log, next_archive) - time.monotonic())
                    if delay == float("inf"):
                        self._wake.wait()
                    else:
                        _wait_for_poll(self._wake, delay)
        finally:
            self.stop_thread()
            presence_thread.join()
            vote_thread.join()
            self._record_current({})
            if archive_client is not None:
                archive_client.close()
