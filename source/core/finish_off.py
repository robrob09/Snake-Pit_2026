from dataclasses import dataclass

from .log_parser import LogSnapshot
from .turn_timing import LiveTurnTracker, LogReceipt, event_key


LIVE_OFFSET_MS = -2000
ESTIMATED_OFFSET_MS = -3000
MIN_OFFSET_MS = -5000
MAX_OFFSET_MS = 5000

_DAY_ENDS = {"close", "no_jail", "day_omon", "auto_omon", "automatic_jail", "acquittal"}


@dataclass(frozen=True)
class DayPhase:
    number: int = 0
    name: str = "waiting"
    opening_key: tuple[int, str] | None = None
    server_second: int | None = None


@dataclass(frozen=True)
class DayTiming:
    party_id: str
    phase: DayPhase
    duration_seconds: int
    started_at: float | None = None
    estimated: bool = False

    @property
    def observed_live(self):
        return self.started_at is not None and not self.estimated

    @property
    def default_offset_ms(self):
        return ESTIMATED_OFFSET_MS if self.estimated else LIVE_OFFSET_MS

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
    announcement = heading = None
    if not log.complete and not log.is_over:
        return DayPhase()

    for event in log.events:
        kind = event.kind
        if kind == "turn":
            if event.value > number:
                number = event.value
                phase = "day"
                announcement = None
                heading = event
        elif kind == "phase" and event.reason == "day":
            if phase != "day":
                number += 1
                phase = "day"
                announcement = heading = None
            if announcement is None and event.clock:
                announcement = event
        elif kind in ("phase", "auto_night"):
            phase = "before_day" if event.reason == "prepare" else "night"
        elif phase == "day" and is_day_end(event):
            phase = "closed"

    if log.is_over:
        return DayPhase(number, "over")
    if phase != "day":
        return DayPhase(number, phase)
    if announcement is not None:
        return DayPhase(number, phase, event_key(announcement), announcement.at)
    return DayPhase(number, phase, server_second=heading.at if heading is not None else None)


def _estimate_start(log, phase, receipt):
    wall_time = receipt.wall_time
    second = phase.server_second
    if wall_time is None or second is None:
        return None
    start = next((event for event in log.events if event.kind == "start" and event.clock), None)
    if log.started_at is not None and start is not None:
        hour = round((log.started_at.timestamp() - start.at) / 3600) * 3600
        event_time = hour + second
    else:
        event_time = wall_time // 3600 * 3600 + second % 3600
        if event_time > wall_time + 1:
            event_time -= 3600
    age = wall_time - event_time
    return receipt.sampled_at - max(0, age) if age >= -1 else None


class DayTracker:
    """Track the current day across all modes using successful log reads."""

    def __init__(self):
        self.turns = LiveTurnTracker()
        self._log = None
        self._phase = None
        self._timing = None

    def mark_gap(self):
        self.turns.mark_gap()

    def observe(self, log, receipt: LogReceipt, interval_ms):
        previous = self._timing
        if previous is not None and previous.party_id != log.game_id:
            previous = None
        accepted = self.turns.observe(log, receipt, interval_ms)
        if not accepted and (receipt.cached or not log.is_over):
            return previous or DayTiming(log.game_id, DayPhase(), log.duration_seconds)
        if self._log is not log:
            self._phase = read_day_phase(log)
            self._log = log
        phase = self._phase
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

        measured = self.turns.opening(log.game_id, phase.opening_key)
        if measured is not None:
            self._timing = DayTiming(log.game_id, phase, log.duration_seconds, measured.at)
        elif same_day and previous.estimated and previous.phase.server_second == phase.server_second:
            # Later polls may have a different HTTP Date or round-trip time.
            self._timing = DayTiming(log.game_id, phase, log.duration_seconds, previous.started_at, estimated=True)
        else:
            estimate = _estimate_start(log, phase, receipt)
            self._timing = DayTiming(log.game_id, phase, log.duration_seconds, estimate, estimated=estimate is not None)
        return self._timing
