"""Causal chat reactions. Only a new public speaker can become a recipient."""

import re
from collections import deque
from dataclasses import dataclass, replace

from .calc import DEPARTURES
from .critical_phrases import PhraseDetector, name_key
from .critical_decisions import RESULT_WORDS
from .critical_info import CHECK_ACTION_DENIAL, CHECK_DISPUTE, CHECK_RETRACTION


# The public transcript clock has whole-second resolution. Wait for a real
# system row to confirm a preceding message. Never predict a transition.
BEFORE_SECONDS = 3
AFTER_SECONDS = 6
CHAT_LIMIT = 255  # MafiaClient.send_chat_message truncates beyond this.


@dataclass(frozen=True)
class CheckOptions:
    phrase: str
    before: bool = False
    whispers: bool = True
    excluded: frozenset[str] = frozenset()

    def __post_init__(self):
        object.__setattr__(self, "excluded", frozenset(name_key(name) for name in self.excluded))
        object.__setattr__(self, "phrase", self.phrase.strip())


def addressed_message(actor, phrase):
    if not actor or any(c in actor for c in "[]\r\n") or not phrase.strip():
        raise ValueError("Invalid address or empty message.")
    message = f"to[{actor}] {phrase}"
    if len(message) > CHAT_LIMIT:
        raise ValueError("The address and message together exceed 255 characters.")
    return message


def _within(later, earlier, seconds):
    return later is not None and earlier is not None and 0 <= later - earlier <= seconds


def _identity(event):
    return event.kind, event.clock, event.actor, event.text, event.target


def _new_rows(old, events):
    # A corrected transcript may contain previously unseen messages, even
    # at the same second as the last row. Resume only after a known anchor.
    tail = next((e for e in reversed(old.events) if e.effective and not e.night_detail), None)
    if tail is None:
        return len(events)
    marker = _identity(tail)
    for i in reversed(range(len(events))):
        if _identity(events[i]) == marker:
            return i + 1
    return len(events)


DISCLAIMER = re.compile(r"\b(?:шучу|шутк[аи]|цитат[аыу]|цитирую|это прикол|пошутил[аи]?|откат)\b", re.I)
ADDRESSED_RESULT = re.compile(r"^\s*to\[([^\[\]\r\n]+)\]\s*([^\r\n]+?)\s*$", re.I)


def _addressed_result(event, roster):
    """An explicit result addressed to one roster player, including feminine forms."""
    if event.kind != "chat" or not (match := ADDRESSED_RESULT.fullmatch(event.text)):
        return False
    target, result = match.groups()
    # A complete nickname takes precedence over interpreting it as a result.
    result = name_key(result).rstrip(".!… ")
    return name_key(target) in roster and result in RESULT_WORDS


def _looks_like_result(signals, event):
    if "?" in event.text or any(pattern.search(event.text) for pattern in (
        CHECK_ACTION_DENIAL, CHECK_DISPUTE, CHECK_RETRACTION, DISCLAIMER
    )):
        return False
    return any(_is_check(signal, event) for signal in signals)


def _is_check(signal, event):
    return (
        signal.kind in {"check_claim", "possible_check"}
        and signal.event_index == signal.detected_index == event.index
        and signal.level == "high" and signal.targets
        and (not signal.origin or name_key(signal.origin) == name_key(event.actor))
        and any(cue.family in {"honest", "mafia", "boss", "maniac", "child"} for cue in signal.result_cues)
    )


class TransitionChecks(PhraseDetector):
    """Recognise short results in the opt-in lookback before a known boundary."""

    # Only an accepted action consumes this author's transition. A baseline
    # row or an earlier out-of-window statement cannot silence a new result.
    collapse_check_repeats = False

    def _near_result(self, event):
        return self.phase != "prepare"


class CheckSession:
    """One activation in one game. First observation establishes a silent baseline."""

    def __init__(self, party_id, options):
        self.party_id = party_id
        self.options = options
        self.previous = None
        self.boundary = None
        self.seen = set()
        self.pending = deque()
        self.replied = set()
        self.explicit_authors = set()
        self._own = ""

    def set_excluded(self, names):
        self.options = replace(self.options, excluded=frozenset(names))

    def _reset(self, log):
        self.detector = TransitionChecks(log.players)
        self.departed = set()
        self.boundary = None
        self.pending.clear()
        self.replied.clear()
        self.explicit_authors.clear()

    def eligible(self, actor):
        key = name_key(actor)
        return (key in self.detector.roster and key != self._own
                and key not in self.options.excluded and key not in self.departed)

    def still_eligible(self, log, actor):
        """Revalidate while waiting for the shared HTTP connection or a 429."""
        old = self.previous
        if not old or not self.eligible(actor) or old.players != log.players:
            return False
        if any(name_key(player.name) == name_key(actor) and player.status in DEPARTURES.values()
               for player in log.picture_players):
            return False
        if name_key(actor) not in self.explicit_authors:
            latest = next((e.at for e in reversed(log.events) if e.at is not None and not e.night_detail), None)
            if not _within(latest, self.boundary, AFTER_SECONDS):
                return False
        if log is old:
            return True
        if log.events[:len(old.events)] != old.events:
            return False
        for row in log.events[len(old.events):]:
            if row.night_detail or not row.effective:
                continue
            if row.kind in DEPARTURES and name_key(row.target) == name_key(actor):
                return False
            if row.kind in {"close", "end"}:
                return False
            if row.kind in {"phase", "auto_night"} and not _within(row.at, self.boundary, AFTER_SECONDS):
                return False
        return True

    def _accept(self, event):
        key = name_key(event.actor)
        # One reply per public author per transition, including repeated
        # reports in the warning and opening parts of the same handover.
        if key in self.replied or not self.eligible(event.actor):
            return None
        self.replied.add(key)
        return self.detector.roster[key]

    def _feed(self, event, fresh):
        if event.kind in DEPARTURES and event.effective and not event.night_detail:
            self.departed.add(name_key(event.target))
        if event.kind in {"chat", "whisper"} and not self.eligible(event.actor):
            return
        if event.kind == "private_chat" or event.night_detail:
            return

        signals = self.detector.feed(event)
        if event.kind == "phase" and event.reason == "prepare":
            self.pending.clear()
            self.boundary = None
            self.replied.clear()
            self.explicit_authors.clear()
            return
        if event.kind in {"phase", "close", "auto_night"} and event.effective:
            if event.kind == "close" and self.detector.phase == "prepare":
                return
            if event.kind == "close" or not _within(event.at, self.boundary, AFTER_SECONDS):
                self.replied.clear()
                self.explicit_authors.clear()
            self.boundary = event.at
            if fresh:
                for prior in self.pending:
                    if _within(event.at, prior.at, BEFORE_SECONDS):
                        if actor := self._accept(prior):
                            yield actor
            self.pending.clear()
            return
        if not fresh or event.kind not in {"chat", "whisper"}:
            return
        explicit = (_addressed_result(event, self.detector.roster)
                    or any(s.kind == "whisper_result" for s in signals))
        if event.kind == "whisper":
            if not explicit and not self.options.whispers:
                return
        elif not explicit and not _looks_like_result(signals, event):
            return
        if explicit or _within(event.at, self.boundary, AFTER_SECONDS):
            if actor := self._accept(event):
                if explicit:
                    self.explicit_authors.add(name_key(actor))
                yield actor
        elif self.options.before and event.at is not None:
            while self.pending and not _within(event.at, self.pending[0].at, BEFORE_SECONDS):
                self.pending.popleft()
            self.pending.append(event)

    def update(self, log, nickname, *, baseline=False):
        if not log or not log.complete or log.is_over or log.game_id != self.party_id or not nickname:
            return ()
        self._own = name_key(nickname)
        if self.previous is log:
            return ()
        old = self.previous
        events = log.events
        if old and len(events) < len(old.events) and old.events[:len(events)] == events:
            return ()
        append = old and old.players == log.players and events[:len(old.events)] == old.events
        start = len(old.events) if append else 0
        prior_boundary = self.boundary
        prior_replies = self.replied.copy() if old and not append else set()
        prior_explicit = self.explicit_authors.copy() if old and not append else set()
        if not append:
            self._reset(log)
        self.departed.update(name_key(player.name) for player in log.picture_players
                             if player.status in DEPARTURES.values())
        fresh_at = start
        if not old or baseline:
            fresh_at = len(events)
        elif not append:
            fresh_at = _new_rows(old, events)

        replies = []
        for i, event in enumerate(events[start:], start):
            if i == fresh_at and prior_replies and self.boundary == prior_boundary:
                self.replied.update(prior_replies)
            identity = _identity(event)
            fresh = i >= fresh_at and identity not in self.seen
            self.seen.add(identity)
            if event.effective and (event.kind in {"close", "end"} or (
                event.kind in {"phase", "auto_night"} and not _within(event.at, self.boundary, AFTER_SECONDS)
            )):
                replies.clear()
            replies.extend(self._feed(event, fresh))
        if prior_replies and self.boundary == prior_boundary:
            self.replied.update(prior_replies)
            self.explicit_authors.update(prior_explicit)
        self.previous = log
        return tuple(actor for actor in dict.fromkeys(replies) if self.still_eligible(log, actor))
