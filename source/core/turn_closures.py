from collections import Counter
import csv
from dataclasses import dataclass
import logging
from math import ceil, floor
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from .calc import DEPARTURES
from .log_parser import LogEvent
from .paths import get_user_data_path
from .turn_timing import LiveTurnTracker, event_key


FILENAME = "turn_timeouts_live.csv"
_FIELDS = (
    "party_id", "turn", "phase", "occurrence", "timer_s", "elapsed_ms",
    "offset_ms", "offset_min_ms", "offset_max_ms", "start_seen_monotonic_ms", "warning_seen_monotonic_ms",
    "start_rtt_ms", "warning_rtt_ms", "start_poll_gap_ms", "warning_poll_gap_ms",
)
_NIGHT_ACTIONS = {"attack", "check", "freeze", "freeze_failed", "guard", "heal", "hooligan", "lawyer", "night_hit"}
_FILE_LOCK = Lock()
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class TimeoutCandidate:
    turn: int
    name: str
    occurrence: int
    duration: int
    opening: LogEvent
    warning: LogEvent


def timeout_candidates(log, *, check_log_seconds=True):
    """Use the transcript to classify the reason for closure."""
    if not log.complete:
        return
    events = log.events
    alive = set(log.players)
    occurrences = Counter()
    disordered = {index for index, reason in log.diagnostics if reason == "timestamp_out_of_order"}
    cursor = 0
    for phase, next_phase in zip(log.phases, (*log.phases[1:], None)):
        opening = events[phase.open_index]
        for event in events[cursor:opening.index]:
            if event.kind in DEPARTURES and not event.unresolved:
                alive.discard(event.target)
        cursor = opening.index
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
        if phase.close_index is None:
            continue
        closing = events[phase.close_index]
        if not closing.clock or closing.index in disordered:
            continue
        # A decisive action may appear after the warning in the same second.
        if not log.is_over and next_phase is None and not any(
            event.clock and event.at > closing.at for event in events[closing.index + 1:]
        ):
            continue
        duration = 60 if phase.name == "boss" else log.duration_seconds
        if check_log_seconds and closing.at - opening.at < duration - 2:
            continue
        end = next_phase.open_index if next_phase is not None else len(events)
        actions = {"vote", "day_hit"} if daytime else _NIGHT_ACTIONS
        acted = set()
        eligible = alive.copy() if daytime else None
        for event in events[opening.index + 1:end]:
            if not event.clock or event.at < opening.at or event.at > closing.at:
                continue
            if event.kind in actions or event.kind in {"timeout", "exit"}:
                # The final action or departure can coincide with the timer to the
                # precision of the log. Such a closure has no usable timing.
                if event.at >= closing.at - 1:
                    break
            if event.kind in actions and not event.unresolved:
                acted.add(event.actor)
            elif daytime and event.kind in DEPARTURES and not event.unresolved:
                eligible.discard(event.target)
            if event.kind == "end" and event.reason == "stopped":
                break
        else:
            if not daytime or eligible - acted:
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
        if warning.last_possible - start.first_possible < duration - 2:
            continue
        elapsed_ms = round((warning.at - start.at) * 1000)
        yield (
            log.game_id, str(candidate.turn), candidate.name, str(candidate.occurrence), duration,
            elapsed_ms, duration * 1000 - elapsed_ms,
            floor((duration - (warning.last_possible - start.first_possible)) * 1000),
            ceil((duration - (warning.first_possible - start.last_possible)) * 1000),
            round(start.first.payload_at * 1000), round(warning.first.payload_at * 1000),
            round(start.first.rtt_ms, 1), round(warning.first.rtt_ms, 1),
            round(start.poll_gap_ms, 1), round(warning.poll_gap_ms, 1),
        )


class TurnClosureLog:
    def __init__(self, turns=None):
        self._turns = turns if turns is not None else LiveTurnTracker()
        self._last_log = None
        self._written = set()

    def record(self, log):
        if not log.complete or log is self._last_log:
            return True
        rows = {row[:4]: row for row in timeout_rows(log, self._turns) if row[:4] not in self._written}
        if rows:
            try:
                self._append(rows)
            except OSError as exc:
                _LOGGER.warning("Could not write turn timer data: %s", exc)
                return False
            self._written.update(rows)
        self._last_log = log
        return True

    @staticmethod
    def _append(rows):
        path = get_user_data_path(FILENAME)
        with _FILE_LOCK:
            try:
                with path.open(encoding="utf-8", newline="") as file:
                    reader = csv.reader(file)
                    header = next(reader, None)
                    previous = list(reader)
            except FileNotFoundError:
                header, previous = None, []
            if header is not None and tuple(header) != _FIELDS:
                raise OSError(f"Unexpected header in {FILENAME}")
            existing = {tuple(row[:4]) for row in previous}
            added = [row for key, row in rows.items() if key not in existing]
            if not added:
                return
            temp = None
            try:
                with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", newline="", delete=False) as file:
                    temp = Path(file.name)
                    writer = csv.writer(file, lineterminator="\n")
                    writer.writerow(_FIELDS)
                    writer.writerows(previous)
                    writer.writerows(added)
                temp.replace(path)
            finally:
                if temp is not None:
                    temp.unlink(missing_ok=True)
