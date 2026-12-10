from collections import deque
from dataclasses import dataclass
from math import ceil, floor

from .turn_timing import Appearance, between_polls


FILENAME = "turn_openings_live.csv"
FIELDS = (
    "party_id", "turn", "announcement_at_label", "buttons_minus_label_ms", "delta_min_ms", "delta_max_ms",
    "label_monotonic_ms", "buttons_monotonic_ms", "label_seen_monotonic_ms", "buttons_seen_monotonic_ms",
    "label_rtt_ms", "buttons_rtt_ms", "label_poll_gap_ms", "buttons_poll_gap_ms",
)
MAX_OPENING_SEPARATION = 10.0
UNAVAILABLE = {"frozen", "dead", "jailed", "timeout", "left"}


@dataclass(frozen=True)
class VoteOpening:
    appearance: Appearance
    alive_since: float | None
    eligible_after: float


class VoteOpenings:
    """Observe daytime forms without consulting the game log."""

    def __init__(self):
        self._openings = deque(maxlen=8)
        self.reset()

    def mark_gap(self):
        self._previous = None
        self._alive_since = None

    def reset(self):
        self.mark_gap()
        self._unavailable = False
        self._eligible_after = float("-inf")
        self._openings.clear()

    def observe(self, form, receipt, interval_ms):
        phase, enabled = form["vote_phase"], form["can_vote"]
        status = form.get("own_status")
        if status in UNAVAILABLE:
            self._unavailable = True
            self.mark_gap()
            return
        if self._unavailable:
            if status != "alive" and not enabled:
                return
            self._unavailable = False
            self._eligible_after = receipt.payload_at
            if phase in ("", "day"):
                # The form can announce the day before the transcript does.
                # A recovery during that window cannot establish a day's opening.
                self._eligible_after += MAX_OPENING_SEPARATION
        previous = self._previous
        self._previous = (phase, enabled, receipt)
        opening = between_polls(previous[2], receipt, interval_ms) if previous is not None else None
        if status != "alive":
            self._alive_since = None
        elif self._alive_since is None or opening is None:
            self._alive_since = receipt.payload_at
        if previous is None or phase != "day" or not enabled:
            return
        prior_phase, prior_enabled, _ = previous
        if prior_enabled and prior_phase in ("", "day"):
            return
        if opening is not None:
            self._openings.append(VoteOpening(opening, self._alive_since, self._eligible_after))

    def recent(self):
        return tuple(self._openings)


def match_buttons(label, openings, *, require_role):
    eligible = (item.appearance for item in openings
                if label.first_possible > item.eligible_after
                and (not require_role or item.alive_since is not None and item.alive_since <= label.first_possible))
    buttons = min(eligible, key=lambda opening: abs(opening.at - label.at), default=None)
    if buttons is not None and abs(buttons.at - label.at) <= MAX_OPENING_SEPARATION:
        return buttons
    return None


def opening_row(day, buttons):
    label = day.appearance
    return (
        day.party_id, str(day.number), day.announcement, round((buttons.at - label.at) * 1000),
        floor((buttons.first_possible - label.last_possible) * 1000),
        ceil((buttons.last_possible - label.first_possible) * 1000),
        round(label.at * 1000), round(buttons.at * 1000),
        round(label.first.payload_at * 1000), round(buttons.first.payload_at * 1000),
        round(label.first.rtt_ms, 1), round(buttons.first.rtt_ms, 1),
        round(label.poll_gap_ms, 1), round(buttons.poll_gap_ms, 1),
    )
