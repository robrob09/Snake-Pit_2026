"""Experimental incremental adapter for public critical-information signals.

Initial history is returned separately from new notifications. Private rows
and hidden night details are never fed to the detector, even in final logs.
"""

from collections import Counter
from dataclasses import dataclass, replace

from .critical_info import CriticalInfoDetector, CriticalSignal


@dataclass(frozen=True)
class ObservedCriticalSignal:
    signal: CriticalSignal
    source_index: int
    detected_index: int


@dataclass(frozen=True)
class CriticalMonitorUpdate:
    game_id: str
    status: str
    history: tuple[ObservedCriticalSignal, ...] = ()
    notifications: tuple[ObservedCriticalSignal, ...] = ()

    @property
    def warnings(self):
        return tuple(item for item in self.notifications if item.signal.level == "high")

    @property
    def candidates(self):
        return tuple(item for item in self.notifications if item.signal.level == "review")


def _event_key(event):
    return (event.kind, event.clock, event.actor, event.target, event.text,
            event.reason, event.role, event.value, event.roles)


def _public_events(log):
    return tuple(event for event in log.events if not event.night_detail and event.kind != "private_chat")


def _keys(events):
    occurrences = Counter()
    result = []
    for event in events:
        key = _event_key(event)
        occurrences[key] += 1
        result.append((key, occurrences[key]))
    return tuple(result)


def _signature(signal, keys):
    linked = keys[signal.linked_index] if signal.linked_index is not None else None
    return (keys[signal.event_index], signal.kind, signal.actor, signal.role, signal.targets,
            signal.level, linked, signal.reason, signal.target_basis, signal.result_cues,
            getattr(signal, "origin", ""))


def _observed(signal, events):
    return ObservedCriticalSignal(signal, events[signal.event_index].index, events[signal.detected_index].index)


class CriticalInfoMonitor:
    """Reconcile successive snapshots without alerting on historical rows twice."""

    def __init__(self, detector_factory=CriticalInfoDetector):
        self._detector_factory = detector_factory
        self._game_id = ""
        self._keys = ()
        self._times = ()
        self._players = ()
        self._detector = None
        self._history = ()
        self._seen = set()

    def update(self, log):
        game_id = str(log.game_id)
        if not log.complete:
            return CriticalMonitorUpdate(game_id, "incomplete", self._history if game_id == self._game_id else ())
        events = _public_events(log)
        keys = _keys(events)
        times = tuple(event.at for event in events)
        players = tuple(log.players)
        initial = self._detector is None or game_id != self._game_id
        if not initial and len(keys) < len(self._keys) and keys == self._keys[:len(keys)]:
            return CriticalMonitorUpdate(game_id, "stale", self._history)
        if not initial and keys == self._keys and times == self._times and players == self._players:
            self._history = tuple(_observed(item.signal, events) for item in self._history)
            return CriticalMonitorUpdate(game_id, "unchanged", self._history)

        append_only = (not initial and players == self._players and keys[:len(self._keys)] == self._keys
                       and times[:len(self._times)] == self._times)
        if initial:
            self._seen = set()
        if not append_only:
            self._detector = self._detector_factory(players)
            start = 0
            accumulated = []
        else:
            start = len(self._keys)
            accumulated = [item.signal for item in self._history]

        new_signals = []
        for position in range(start, len(events)):
            for signal in self._detector.feed(replace(events[position], index=position)):
                accumulated.append(signal)
                identity = _signature(signal, keys)
                if identity not in self._seen:
                    self._seen.add(identity)
                    if not initial:
                        new_signals.append(signal)

        self._game_id, self._keys, self._times, self._players = game_id, keys, times, players
        self._history = tuple(_observed(signal, events) for signal in accumulated)
        notifications = tuple(_observed(signal, events) for signal in new_signals)
        return CriticalMonitorUpdate(game_id, "initial" if initial else "incremental" if append_only else "replayed",
                                     self._history, notifications)


class CriticalDecisionMonitor(CriticalInfoMonitor):
    """Local warning stream with weak candidates and preserved evidence."""

    def __init__(self):
        from .critical_decisions import CriticalDecisionDetector
        super().__init__(detector_factory=CriticalDecisionDetector)

    def update(self, log):
        result = super().update(log)
        return replace(result, notifications=tuple(item for item in result.notifications
                                                    if item.signal.level in {"high", "review"}))
