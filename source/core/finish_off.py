from collections import Counter
from dataclasses import dataclass, field

from .log_parser import LogSnapshot
from .turn_timing import NIGHT_END_MARKERS, Appearance, LiveTurnTracker, LogReceipt, event_key


LIVE_OFFSET_MS = -2000
ESTIMATED_OFFSET_MS = -3000
MIN_OFFSET_MS = -5000
MAX_OFFSET_MS = 5000

_DAY_ENDS = {"close", "no_jail", "day_omon", "auto_omon", "automatic_jail", "acquittal"}
_NIGHT_ENDS = NIGHT_END_MARKERS | {"close"}
_PHASE_MOVES = {
    "day": {"vote", "day_hit"},
    "boss": {"freeze", "freeze_failed"},
    "commissioner": {"check"},
    "yakuza": {"attack", "night_hit"},
    "lawyer": {"lawyer"},
    "night": {"attack", "guard", "heal", "hooligan", "lawyer", "night_hit"},
}
_OPEN_PHASES = _PHASE_MOVES.keys()


@dataclass(frozen=True)
class TurnPhase:
    number: int = 0
    name: str = "waiting"
    opening_key: tuple[int, str] | None = None
    server_second: int | None = None
    occurrence: int = 1
    open_index: int = field(default=0, compare=False)

    @property
    def is_open(self):
        return self.name in _OPEN_PHASES


@dataclass(frozen=True)
class TurnTiming:
    party_id: str
    phase: TurnPhase
    duration_seconds: int
    started_at: float | None = None
    estimated: bool = False
    actors: frozenset[str] = field(default_factory=frozenset, compare=False)

    @property
    def key(self):
        return self.party_id, self.phase.number, self.phase.name, self.phase.occurrence

    @property
    def observed_live(self):
        return self.started_at is not None and not self.estimated

    @property
    def default_offset_ms(self):
        return ESTIMATED_OFFSET_MS if self.estimated else LIVE_OFFSET_MS

    def click_at(self, offset_ms, vote_rtt_ms):
        return self.started_at + self.duration_seconds + (offset_ms - vote_rtt_ms / 2) / 1000


@dataclass(frozen=True)
class DayLabelOpening:
    party_id: str
    number: int
    appearance: Appearance
    announcement: str


def is_day_end(event):
    return event.kind in _DAY_ENDS or (event.kind == "jail" and event.reason != "reputation")


def phase_duration(log, name):
    if name == "day":
        return log.duration_seconds
    return 60 if name == "boss" else 120


def turn_actors(log, phase):
    moves = _PHASE_MOVES.get(phase.name, ())
    return frozenset(
        event.actor.casefold() for event in log.events[phase.open_index:]
        if event.kind in moves and event.actor
    )


def form_matches_turn(timing, phase, request_at):
    return (
        timing.phase.is_open and (not phase or phase == timing.phase.name)
        and (request_at is None or timing.started_at is None or request_at >= timing.started_at)
    )


def read_turn_phase(log: LogSnapshot) -> TurnPhase:
    number = 0
    phase = "before_day"
    announcement = heading = None
    if not log.complete and not log.is_over:
        return TurnPhase()

    occurrences = Counter()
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
        elif kind == "phase":
            if announcement and announcement.clock and event_key(announcement) == event_key(event):
                continue
            phase = "before_day" if event.reason == "prepare" else event.reason
            occurrences[number, phase] += 1
            announcement = event
        elif kind == "auto_night":
            phase = "auto_night"
        elif phase == "day" and is_day_end(event):
            phase = "closed"
        elif phase in _OPEN_PHASES and phase != "day" and kind in _NIGHT_ENDS:
            phase = "night_closed"

    if log.is_over:
        return TurnPhase(number, "over")
    if phase not in _OPEN_PHASES:
        return TurnPhase(number, phase)
    opening = announcement if announcement is not None else heading
    if opening is None:
        return TurnPhase(number, phase)
    key = event_key(opening) if announcement is not None and opening.clock else None
    return TurnPhase(number, phase, key, opening.at, occurrences[number, phase] or 1, opening.index)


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


class TurnTracker:
    """Track the open turn across all modes using successful log reads."""

    def __init__(self):
        self.turns = LiveTurnTracker()
        self._log = None
        self._phase = None
        self._actors = frozenset()
        self._timing = None
        self.day_label_opening = None

    def mark_gap(self):
        self.turns.mark_gap()

    def observe(self, log, receipt: LogReceipt, interval_ms):
        previous = self._timing
        if previous is not None and previous.party_id != log.game_id:
            previous = None
        accepted = self.turns.observe(log, receipt, interval_ms)
        if not accepted and (receipt.cached or not log.is_over):
            return previous or TurnTiming(log.game_id, TurnPhase(), log.duration_seconds)
        if self._log is not log:
            self._phase = read_turn_phase(log)
            self._actors = turn_actors(log, self._phase) if self._phase.is_open else frozenset()
            self._log = log
        phase = self._phase
        if accepted and self.turns.day_label is not None:
            number, appearance = self.turns.day_label
            label = self.day_label_opening
            if number == phase.number and (label is None or label.appearance is not appearance):
                if previous and previous.phase.name == "day" and previous.phase.number == number and previous.phase.opening_key:
                    announcement = "before_label"
                else:
                    announced = any(
                        item.turn == number and item.name == "day" and item.observed and log.events[item.open_index].clock
                        for item in log.phases
                    )
                    announcement = "same_poll" if announced else "absent_at_label"
                self.day_label_opening = DayLabelOpening(log.game_id, number, appearance, announcement)
        duration = phase_duration(log, phase.name)
        timing = TurnTiming(log.game_id, phase, duration)
        if previous and previous.phase.name == "over":
            return previous
        if phase.name == "over":
            self._timing = timing
            return timing
        if previous and phase.number < previous.phase.number:
            self.mark_gap()
            return TurnTiming(log.game_id, TurnPhase(), log.duration_seconds)
        same_day = previous is not None and previous.phase.number == phase.number
        if same_day and phase.name == "day" and previous.phase.name not in ("day", "waiting", "before_day"):
            # An earlier snapshot cannot reopen a day whose closure we observed.
            return previous
        if not phase.is_open:
            self._timing = timing
            return timing

        same_turn = previous is not None and previous.key == timing.key
        actors = self._actors | previous.actors if same_turn else self._actors
        measured = self.turns.opening(log.game_id, phase.opening_key)
        if measured is not None:
            self._timing = TurnTiming(log.game_id, phase, duration, measured.at, actors=actors)
        elif (phase.name == "day" and phase.opening_key is None and (label := self.day_label_opening)
              and (label.party_id, label.number) == (log.game_id, phase.number)):
            self._timing = TurnTiming(log.game_id, phase, duration, label.appearance.at, estimated=True, actors=actors)
        elif same_turn and previous.estimated and previous.phase.server_second == phase.server_second:
            # Later polls may have a different HTTP Date or round-trip time.
            self._timing = TurnTiming(log.game_id, phase, duration, previous.started_at, estimated=True, actors=actors)
        else:
            estimate = _estimate_start(log, phase, receipt)
            self._timing = TurnTiming(log.game_id, phase, duration, estimate, estimated=estimate is not None, actors=actors)
        return self._timing
