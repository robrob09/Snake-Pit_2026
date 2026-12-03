from dataclasses import dataclass

from .log_parser import LogSnapshot


LIVE_OFFSET_MS = -2000
ESTIMATED_OFFSET_MS = -3000
MIN_OFFSET_MS = -5000
MAX_OFFSET_MS = 5000

_EXPLICIT_NIGHT_RESULTS = {"night_result", "no_kill", "saved", "immunity", "night_omon"}
_NIGHT_RESULTS = _EXPLICIT_NIGHT_RESULTS | {"death", "role_change", "role_change_failed"}
_DAY_ENDS = {"close", "no_jail", "day_omon", "auto_omon", "automatic_jail", "acquittal"}


@dataclass(frozen=True)
class LogReceipt:
    sampled_at: float
    wall_time: float
    rtt_ms: float


@dataclass(frozen=True)
class DayPhase:
    number: int = 0
    name: str = "waiting"
    evidence: frozenset[tuple[str, str, str]] = frozenset()
    server_second: int | None = None
    timed: bool = False


@dataclass(frozen=True)
class DayTiming:
    party_id: str
    phase: DayPhase
    duration_seconds: int
    started_at: float | None = None
    observed_live: bool = False

    @property
    def default_offset_ms(self):
        return ESTIMATED_OFFSET_MS if self.phase.name == "day" and not self.observed_live else LIVE_OFFSET_MS

    def click_at(self, offset_ms, vote_rtt_ms):
        return self.started_at + self.duration_seconds + (offset_ms - vote_rtt_ms / 2) / 1000


def is_day_end(event):
    return event.kind in _DAY_ENDS or (event.kind == "jail" and event.reason != "reputation")


def day_voters(log, number):
    opening = next((phase for phase in reversed(log.phases) if phase.name == "day"), None)
    if opening is None or opening.turn != number:
        return set()
    return {
        event.actor.casefold() for event in log.events[opening.open_index:]
        if event.kind in ("vote", "day_hit") and event.phase == "day" and not event.unresolved
    }


def read_day_phase(log: LogSnapshot) -> DayPhase:
    number = 0
    phase = "before_day"
    opening = []
    night_results = []
    opening_from_night = False
    if not log.complete and not log.is_over:
        return DayPhase()

    for event in log.events:
        kind = event.kind
        if kind == "turn":
            if event.value > number:
                number = event.value
                opening_from_night = phase == "night"
                phase = "day"
                opening, night_results = night_results, []
                opening.append(event)
            elif event.value == number and phase == "day":
                # The announcement can appear in an earlier snapshot than the heading.
                opening.append(event)
        elif kind == "phase" and event.reason == "day":
            if phase != "day":
                number += 1
                opening_from_night = phase == "night"
                phase = "day"
                opening, night_results = night_results, []
            opening.append(event)
        elif kind in ("phase", "auto_night"):
            phase = "before_day" if event.reason == "prepare" else "night"
            night_results = []
        elif kind in _NIGHT_RESULTS:
            if phase == "night":
                night_results.append(event)
            elif phase == "day" and (kind in _EXPLICIT_NIGHT_RESULTS or opening_from_night):
                opening.append(event)
        elif phase == "day":
            if is_day_end(event):
                phase = "closed"
            elif kind in ("vote", "day_hit"):
                opening_from_night = False

    if log.is_over:
        return DayPhase(number, "over")
    if phase != "day":
        return DayPhase(number, phase)
    evidence = frozenset((event.kind, event.clock, event.text) for event in opening)
    timed_second = max((event.at for event in opening if event.clock), default=None)
    if timed_second is not None:
        return DayPhase(number, phase, evidence, timed_second, timed=True)
    # An untimed heading inherits the preceding log timestamp. It gives a
    # conservative estimate for a day that was already in progress.
    heading_second = max((event.at for event in opening if event.at is not None), default=None)
    return DayPhase(number, phase, evidence, heading_second)


def _estimate_start(log, phase, receipt):
    second = phase.server_second
    if second is None:
        return None
    start_event = next((event for event in log.events if event.kind == "start" and event.clock), None)
    if log.started_at is not None and start_event is not None:
        hour = round((log.started_at.timestamp() - start_event.at) / 3600) * 3600
        event_time = hour + second
    else:
        event_time = receipt.wall_time // 3600 * 3600 + second % 3600
        if event_time > receipt.wall_time + 1:
            event_time -= 3600
    age = receipt.wall_time - event_time
    if age < -1:
        return None
    return receipt.sampled_at - max(0, age)


class DayTracker:
    """Track the current day across all modes using successful log reads."""

    def __init__(self):
        self._log = None
        self._phase = None
        self._timing = None
        self._last_sample = None
        self._seen_opening = frozenset()

    def mark_gap(self):
        self._last_sample = None

    def observe(self, log, receipt: LogReceipt, interval_ms):
        if self._log is not log:
            self._phase = read_day_phase(log)
            self._log = log
        phase = self._phase
        previous = self._timing
        if previous is None or previous.party_id != log.game_id:
            previous = None
            self.mark_gap()
        continuous = (
            previous is not None and previous.phase.name != "waiting" and self._last_sample is not None
            and 0 <= receipt.sampled_at - self._last_sample <= max(1.0, 2 * interval_ms / 1000 + 0.25)
        )
        self._last_sample = receipt.sampled_at
        timing = DayTiming(log.game_id, phase, log.duration_seconds)
        if previous and previous.phase.name == "over":
            return previous
        if phase.name == "over":
            self._timing = timing
            return timing
        if previous and phase.number < previous.phase.number:
            self.mark_gap()
            return DayTiming(log.game_id, DayPhase(), log.duration_seconds)
        same_day = previous is not None and previous.phase.number == phase.number
        if same_day and phase.name == "day" and previous.phase.name in ("night", "closed"):
            # An earlier snapshot cannot reopen a day whose closure we observed.
            return previous
        if phase.name != "day":
            self._timing = timing
            return timing

        if same_day and previous.phase.name == "day":
            started_at, observed = previous.started_at, previous.observed_live
            new_evidence = phase.evidence - self._seen_opening
            self._seen_opening |= phase.evidence
            if observed and new_evidence:
                if continuous:
                    started_at = max(started_at, receipt.sampled_at)
                else:
                    started_at = _estimate_start(log, phase, receipt)
                    observed = False
            elif not observed and (started_at is None or phase.server_second != previous.phase.server_second):
                started_at = _estimate_start(log, phase, receipt)
        else:
            self._seen_opening = phase.evidence
            estimate = _estimate_start(log, phase, receipt)
            max_age = max(1.5, interval_ms / 1000 + 1)
            historical = phase.timed and (estimate is None or receipt.sampled_at - estimate > max_age)
            observed = continuous and not historical
            started_at = receipt.sampled_at if observed else estimate

        self._timing = DayTiming(log.game_id, phase, log.duration_seconds, started_at, observed)
        return self._timing
