from collections import Counter
import csv
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from .calc import DEPARTURES
from .paths import get_user_data_path


FILENAME = "turn_timeouts.csv"
_FIELDS = ("party_id", "turn", "phase", "occurrence", "opened_mm_ss", "closed_mm_ss", "timer_s", "offset_ms", "evidence")
_NIGHT_ACTIONS = {"attack", "check", "freeze", "freeze_failed", "guard", "heal", "hooligan", "lawyer", "night_hit"}
_FILE_LOCK = Lock()
_LOGGER = logging.getLogger(__name__)


def _closure_event(log, phase, opening, following, duration):
    if phase.close_index is not None:
        closing = log.events[phase.close_index]
        if not closing.clock:
            return None, ""
        # A vote can arrive after the warning with the same server second.
        # Wait until we see the next phase or another second before committing.
        if not log.is_over and following is None and not any(
            event.clock and event.at > closing.at for event in log.events[closing.index + 1:]
        ):
            return None, ""
        return closing, "warning"
    if (
        phase.name in {"boss", "commissioner", "lawyer", "yakuza"}
        and following is not None and following.kind == "phase" and following.clock
        and duration - 2 <= following.at - opening.at <= duration + 2
    ):
        return following, "transition"
    return None, ""


def timeout_rows(log):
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
        duration = 60 if phase.name == "boss" else log.duration_seconds
        following = events[next_phase.open_index] if next_phase else None
        closing, evidence = _closure_event(log, phase, opening, following, duration)
        if closing is None or not closing.clock or closing.index in disordered:
            continue
        elapsed = closing.at - opening.at
        if elapsed < duration - 2:
            continue
        end = following.index if following is not None else len(events)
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
                yield (
                    log.game_id, str(phase.turn), phase.name, str(occurrences[key]), opening.clock,
                    closing.clock, duration, (elapsed - duration) * 1000, evidence,
                )


class TurnClosureLog:
    def __init__(self):
        self._last_log = None
        self._written = set()

    def record(self, log):
        if not log.complete or log is self._last_log:
            return True
        rows = {row[:4]: row for row in timeout_rows(log) if row[:4] not in self._written}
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
