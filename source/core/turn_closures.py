from collections import Counter
import csv
from dataclasses import dataclass
import logging
from math import ceil, floor
from pathlib import Path
from threading import Lock
import time

from .finish_off import is_day_end, phase_duration
from .freeze import FreezeTracker
from .log_parser import LogEvent
from .paths import TIMEOUT_CSV, atomic_output, file_lock, get_user_data_path
from .turn_timing import LiveTurnTracker, event_key, turn_boundary


FILENAME = TIMEOUT_CSV
_FIELDS = (
    "party_id", "turn", "phase", "occurrence", "timer_s", "elapsed_ms",
    "offset_ms", "offset_min_ms", "offset_max_ms", "start_seen_monotonic_ms", "warning_seen_monotonic_ms",
    "start_rtt_ms", "warning_rtt_ms", "start_poll_gap_ms", "warning_poll_gap_ms",
)
_SHOTS = {"attack", "night_hit"}
_MAFIA = {"mafia", "boss"}
_YAKUZA = {"yakuza", "ninja", "samurai"}
_DEPARTURES = {"death", "jail", "automatic_jail", "timeout", "exit"}
_FILE_LOCK = Lock()
_LOGGER = logging.getLogger(__name__)


def export_logs(destination):
    """Copy one complete journal generation, never a directory or a user-selected source."""
    path = get_user_data_path(FILENAME)
    destination = Path(destination)
    if destination.suffix.lower() != ".csv" or destination.is_symlink():
        raise OSError("Choose a CSV file")
    # On Windows even a reader can prevent an atomic replace. Release the
    # journal before transferring the snapshot to a potentially slow drive.
    with file_lock(path, timeout_ms=1000):
        if path.is_symlink() or not path.is_file():
            raise OSError("No regular journal file")
        if destination.exists() and destination.samefile(path):
            raise OSError("Cannot replace the live journal")
        snapshot = path.read_bytes()
    header = ",".join(_FIELDS).encode("ascii")
    if not snapshot.startswith((header + b"\n", header + b"\r\n")):
        raise OSError("Unexpected CSV header")
    with atomic_output(destination) as file:
        file.write(snapshot)


@dataclass(frozen=True)
class TimeoutCandidate:
    turn: int
    name: str
    occurrence: int
    duration: int
    opening: LogEvent
    warning: LogEvent


def _warning_end(events, warning, end):
    # A night action can appear after the warning at the same second.
    for event in events[warning.index + 1:end]:
        if (event.kind == "turn" and event.effective) or (event.clock and event.at > warning.at):
            return event.index
    return end


def _day_tally_end(log, warning, end):
    # A vote can be printed after the warning, even in a later second.
    # Stop at the first outcome or phase change before classifying the warning.
    events = log.events
    for event in events[warning.index + 1:end]:
        if event.kind != "close" and (
            event.kind in {"jail", "end", "auto_night"} or is_day_end(event)
            or event.kind == "turn" and event.effective
        ):
            return event.index
    return end if end < len(events) or log.is_over else None


def _waiting_shooters(log, phase, roles, roster, acted, end):
    if not set(log.players).issubset(roster):
        return None
    # Archive portraits can identify players whose actions were still required.
    # An unnamed faction change makes the earlier roster ambiguous.
    if any(event.kind == "role_change" and event.reason == "mafia" for event in log.events):
        return None
    if phase.name == "yakuza" and phase.roles and "yakuza" not in phase.roles:
        roles = set(phase.roles) | {"yakuza"}
    remaining = {name for name, role in roster.items() if role in roles} - acted
    frozen = set()
    for event in log.events[:end]:
        if event.kind in _DEPARTURES:
            remaining.discard(event.target)
        elif event.kind == "phase" and event.reason == "boss":
            frozen.clear()
        elif event.kind == "freeze":
            if event.unresolved:
                return None
            frozen.add(event.target)
        elif event.kind == "thaw":
            frozen.discard(event.target)
    return bool(remaining - frozen)


def _night_can_close_early(log, phase, closing, end):
    if closing.kind == "night_omon":
        return True
    events = [event for event in log.events[phase.open_index + 1:end]
              if event.clock and phase.opened_at <= event.at <= closing.at]
    if any(event.kind == "end" and event.reason == "stopped" for event in events):
        return True
    if phase.name == "boss":
        roles, moves = {"boss"}, {"freeze", "freeze_failed", "thaw"}
    elif phase.name == "commissioner" or "commissioner" in phase.roles and "mafia" not in phase.roles:
        roles, moves = {"commissioner", "sergeant"}, {"check"}
    elif phase.name == "lawyer":
        roles, moves = {"lawyer"}, {"lawyer"}
    else:
        roles, moves = (_YAKUZA if phase.name == "yakuza" else _MAFIA), _SHOTS
    roster = {player.name: player.role for player in log.picture_players if player.role}
    actions = [event for event in events if event.kind in moves and (not event.role or event.role in roles)]
    late_departure = any(
        event.kind in {"timeout", "exit"} and event.at >= closing.at - 1
        and (event.role or roster.get(event.target) or None) in roles | {None}
        for event in events
    )
    if moves != _SHOTS:
        # A check or a freeze attempt can itself end a dedicated turn.
        return bool(actions) or late_departure
    if not actions and not late_departure:
        return False
    waiting = _waiting_shooters(
        log, phase, roles, roster, {event.actor for event in actions}, _warning_end(log.events, closing, end),
    )
    if waiting is not None:
        return not waiting
    lead = 1 if closing.kind == "close" else 2
    return late_departure or any(event.at >= closing.at - lead for event in actions)


def timeout_candidates(log, *, check_log_seconds=True):
    """Use the transcript to classify the reason for closure."""
    if not log.complete:
        return
    events = log.events
    occurrences = Counter()
    disordered = {index for index, reason in log.diagnostics if reason == "timestamp_out_of_order"}
    voting = None
    cursor = 0
    for phase, next_phase in zip(log.phases, (*log.phases[1:], None)):
        opening = events[phase.open_index]
        key = phase.turn, phase.name
        occurrences[key] += 1
        if not phase.observed or not phase.turn or not opening.clock or opening.index in disordered:
            continue
        if phase.name in {"prepare", "auto_night"}:
            continue
        daytime = phase.name == "day"
        # Night actions can be absent while the game is live and filled in after it ends.
        if not daytime and not log.is_over:
            continue
        closing = turn_boundary(log, phase, next_phase)
        if closing is None:
            continue
        if not closing.clock or closing.index in disordered:
            continue
        duration = phase_duration(log, phase.name)
        if check_log_seconds and closing.at - opening.at < duration - 2:
            continue
        end = next_phase.open_index if next_phase is not None else len(events)
        if daytime:
            tally_end = _day_tally_end(log, closing, end)
            if tally_end is None or any(opening.index < index < tally_end for index in disordered):
                continue
            if voting is None:
                voting = FreezeTracker(log)
            for event in events[cursor:tally_end]:
                voting.consume(event)
            cursor = tally_end
            if voting.day_may_close_early():
                continue
        elif _night_can_close_early(log, phase, closing, end):
            continue
        yield TimeoutCandidate(phase.turn, phase.name, occurrences[key], duration, opening, closing)


def timeout_rows(log, turns):
    if not turns.has_warnings(log.game_id):
        return
    for candidate in timeout_candidates(log, check_log_seconds=False):
        key = event_key(candidate.opening)
        start = turns.opening(log.game_id, key)
        warning = turns.warning(log.game_id, key, event_key(candidate.warning))
        if start is None or warning is None:
            continue
        duration = candidate.duration
        latest_elapsed = warning.last_possible - start.first_possible
        printed_elapsed = candidate.warning.at - candidate.opening.at
        # Whole-second log clocks may show 118 s for a compatible 117.x s
        # observation. Keep the actual measurement if the actions support expiry.
        if latest_elapsed < duration - 2 and not (
            duration - 2 <= printed_elapsed < latest_elapsed + 1
        ):
            continue
        elapsed_ms = round((warning.at - start.at) * 1000)
        yield (
            log.game_id, str(candidate.turn), candidate.name, str(candidate.occurrence), duration,
            elapsed_ms, duration * 1000 - elapsed_ms,
            floor((duration - latest_elapsed) * 1000),
            ceil((duration - (warning.first_possible - start.last_possible)) * 1000),
            round(start.first.payload_at * 1000), round(warning.first.payload_at * 1000),
            round(start.first.rtt_ms, 1), round(warning.first.rtt_ms, 1),
            round(start.poll_gap_ms, 1), round(warning.poll_gap_ms, 1),
        )


class TurnClosureLog:
    def __init__(self, turns=None):
        self._turns = turns if turns is not None else LiveTurnTracker()
        self._last_log = None
        self._csv = TimingCsv(FILENAME, _FIELDS, 4)

    def record(self, log, executor=None):
        rows = ()
        if log is not None and log.complete and log is not self._last_log:
            rows = timeout_rows(log, self._turns)
            self._last_log = log
        return self._csv.record(rows, executor)


class TimingCsv:
    def __init__(self, filename, fields, key_length):
        self.filename = filename
        self.fields = fields
        self.key_length = key_length
        self._written = set()
        self._waiting = {}
        self._job = None
        self._retry_at = 0

    def record(self, rows=(), executor=None):
        if self._job is not None and self._job[0].done():
            future, batch = self._job
            self._job = None
            if future.result():
                self._commit(batch)
            else:
                self._retry_at = time.monotonic() + 1
        for row in rows:
            key = row[:self.key_length]
            if key not in self._written:
                self._waiting.setdefault(key, row)
        if not self._waiting:
            return True
        if executor is not None:
            if self._job is None and time.monotonic() >= self._retry_at:
                batch = self._waiting.copy()
                self._job = executor.submit(self._save, batch), batch
            return True
        if not self._save(self._waiting):
            return False
        self._commit(tuple(self._waiting))
        return True

    def _commit(self, batch):
        self._written.update(batch)
        for key in batch:
            del self._waiting[key]

    def _save(self, rows):
        try:
            self._append(rows)
        except (OSError, UnicodeError, csv.Error) as exc:
            _LOGGER.warning("Could not write %s (%s)", self.filename, type(exc).__name__)
            return False
        return True

    def _append(self, rows):
        path = get_user_data_path(self.filename)
        with _FILE_LOCK, file_lock(path):
            if path.is_symlink():
                raise OSError("Invalid journal path")
            try:
                with path.open(encoding="utf-8", newline="") as file:
                    reader = csv.reader(file)
                    header = next(reader, None)
                    previous = list(reader)
            except FileNotFoundError:
                header, previous = None, []
            if header is not None and tuple(header) != self.fields:
                raise OSError("Unexpected CSV header")
            existing = {tuple(row[:self.key_length]) for row in previous}
            added = [row for key, row in rows.items() if key not in existing]
            if not added:
                return
            with atomic_output(path, mode="w", encoding="utf-8", newline="") as file:
                writer = csv.writer(file, lineterminator="\n")
                writer.writerow(self.fields)
                writer.writerows(previous)
                writer.writerows(added)
