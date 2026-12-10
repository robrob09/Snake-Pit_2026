from dataclasses import dataclass


NIGHT_END_MARKERS = {"night_result", "night_omon", "phase_done"}


@dataclass(frozen=True)
class LogReceipt:
    # Estimated time at which the server took the snapshot. All monotonic
    # values use the same clock as the vote scheduler.
    sampled_at: float
    rtt_ms: float
    received_at: float | None = None
    cached: bool = False
    wall_time: float | None = None

    @property
    def request_at(self):
        return self.sampled_at - self.rtt_ms / 2000

    @property
    def payload_at(self):
        headers_at = self.sampled_at + self.rtt_ms / 2000
        return max(headers_at, self.received_at) if self.received_at is not None else headers_at


@dataclass(frozen=True)
class Appearance:
    """The last poll without a signal and the first poll that returned it."""

    before: LogReceipt
    first: LogReceipt

    @property
    def at(self):
        return (self.before.sampled_at + self.first.sampled_at) / 2

    @property
    def first_possible(self):
        return self.before.request_at

    @property
    def last_possible(self):
        return self.first.payload_at

    @property
    def poll_gap_ms(self):
        return (self.first.sampled_at - self.before.sampled_at) * 1000


def between_polls(before, first, interval_ms):
    gap = first.sampled_at - before.sampled_at
    max_gap = max(0.5, 2 * interval_ms / 1000 + (before.rtt_ms + first.rtt_ms) / 2000 + 0.25)
    if 0 < gap <= max_gap:
        return Appearance(before, first)
    return None


def event_key(event):
    # The full log can insert private actions and renumber event indices.
    return event.at, event.text


def _opening(log, phase):
    event = log.events[phase.open_index]
    if phase.observed and event.kind == "phase" and phase.name != "prepare" and event.clock:
        return event_key(event)
    return None


def turn_boundary(log, phase, next_phase):
    if phase.close_index is not None:
        return log.events[phase.close_index]
    if phase.name in {"day", "prepare", "auto_night"}:
        return None
    end = next_phase.open_index if next_phase is not None else len(log.events)
    for event in log.events[phase.open_index + 1:end]:
        if event.kind in NIGHT_END_MARKERS and event.clock:
            return event
    if next_phase is not None and next_phase.observed:
        event = log.events[end]
        if event.kind == "phase" and event.clock:
            return event
    return None


def _boundaries(log):
    for phase, next_phase in zip(log.phases, (*log.phases[1:], None)):
        if (key := _opening(log, phase)) is not None:
            close = turn_boundary(log, phase, next_phase)
            yield key, event_key(close) if close is not None and close.clock else None


class LiveTurnTracker:
    def __init__(self):
        self._log = None
        self._receipt = None
        self._boundaries = {}
        self._openings = {}
        self._warnings = {}
        self._highest_day_label = 0
        self.day_label = None

    def mark_gap(self):
        self._receipt = None

    def opening(self, party_id, key):
        return self._openings.get(party_id, {}).get(key)

    def warning(self, party_id, opening, warning):
        return self._warnings.get(party_id, {}).get((opening, warning))

    def has_warnings(self, party_id):
        return bool(self._warnings.get(party_id))

    def discard(self, party_id):
        self._openings.pop(party_id, None)
        self._warnings.pop(party_id, None)

    def observe(self, log, receipt, interval_ms):
        if not log.complete or receipt.cached:
            self.mark_gap()
            return False
        previous = self._log
        same_party = previous is not None and previous.game_id == log.game_id
        prior = self._receipt if same_party else None
        if prior is not None and receipt.sampled_at <= prior.sampled_at:
            return False
        window = between_polls(prior, receipt, interval_ms) if prior is not None else None
        if log is previous:
            self._receipt = receipt
            return True

        boundaries = dict(_boundaries(log))
        prior_last = next(reversed(self._boundaries), None) if same_party else None
        if prior_last is not None and (
            prior_last not in boundaries or self._boundaries[prior_last] and not boundaries[prior_last]
        ):
            # A temporarily older page cannot establish an absent boundary.
            self.mark_gap()
            return False

        openings = self._openings.setdefault(log.game_id, {})
        warnings = self._warnings.setdefault(log.game_id, {})
        if not same_party:
            self._highest_day_label = 0
            self.day_label = None
        if log.day_label > self._highest_day_label:
            self._highest_day_label = log.day_label
            self.day_label = None
            if window is not None and log.day_label == previous.day_label + 1 and not log.is_over:
                self.day_label = log.day_label, window
        if window is not None:
            active_before = _opening(previous, previous.phases[-1]) if previous.phases else None
            if active_before is not None and openings.get(active_before) is not None:
                warning = boundaries[active_before]
                if warning is not None and warning != self._boundaries[active_before]:
                    warnings.setdefault((active_before, warning), window)
            active = _opening(log, log.phases[-1]) if log.phases else None
            if not log.is_over and active is not None and active not in openings and boundaries[active] is None:
                openings[active] = window
        for key in boundaries:
            openings.setdefault(key, None)
        self._log, self._receipt, self._boundaries = log, receipt, boundaries
        return True
