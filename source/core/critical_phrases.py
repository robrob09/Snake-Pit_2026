"""Public API for highlighting log rows and recognising new check results.

The same files run in the desktop reader and the snapshot service. The alert
policy is intentionally broader than the evidence accepted for chat actions.
"""

from dataclasses import replace
import re

from .critical_decisions import (
    CriticalDecisionDetector, DecisionSignal, RESULT_LAST, RESULT_WORDS, normalize_honest_compounds,
)
from .critical_info import ADDRESS, ResultCue
from .critical_monitor import CriticalInfoMonitor


# Increment when changing which rows the UI highlights. Finished server
# snapshots are re-analysed lazily using their stored public transcript.
PHRASE_REVISION = 4


def name_key(name):
    return " ".join(name.casefold().split())


HONEST_VARIANT = re.compile(
    r"(?:м+и+р+(?:чик|чек|очек|ок)?|ч+и+ж+(?:ик|ок|ка)?)", re.I
)
RESULT_MODIFIERS = re.compile(
    r"(?:(?P<poss>мой|моя)\s+)?(?P<word>\w+)(?:\s+(?P<also>тоже|тож))?", re.I
)


def addressed_result(event, roster, *, allow_dashes=False):
    """Return a literal addressee and result cue for a short public statement.

    The extended forms are candidates, since affectionate wording can resemble
    a check. Whole-message matching excludes questions, quotes and commentary.
    """
    if event.kind != "chat" or not event.actor or event.night_detail:
        return None
    address = ADDRESS.match(event.text.lstrip())
    if not address:
        return None
    target = roster.get(name_key(address[1]))
    if not target:
        return None
    body = name_key(event.text.lstrip()[address.end():]).rstrip(".!…) ")
    if allow_dashes:
        body = body.lstrip(" -–—")
    normalized = normalize_honest_compounds(body)
    if normalized != body:
        if body in roster:
            return None
        body = normalized
        if body in RESULT_WORDS:
            return target, ResultCue(body, RESULT_WORDS[body], False, -1, -1), True
    if body in RESULT_WORDS:
        return target, ResultCue(body, RESULT_WORDS[body], False, -1, -1), False
    match = RESULT_MODIFIERS.fullmatch(body)
    if not match:
        return None
    word = match["word"]
    family = RESULT_WORDS.get(word)
    if not family and HONEST_VARIANT.fullmatch(word):
        family = "honest"
    if not family or match["poss"] and family != "honest":
        return None
    # «мой мир» often means affection. Require a diminutive or «тоже» here.
    if match["poss"] and not match["also"] and word in {"мир", "мирный", "мирная"}:
        return None
    return target, ResultCue(word, family, False, -1, -1), True


def _whisper_result(event, players):
    # Only the public system row is evidence. The game prints private[Nick
    # мафия] as a single apparent addressee "Nick мафия". A real nickname
    # containing that suffix takes precedence over splitting it.
    if event.kind != "whisper" or not event.actor or not event.target:
        return None
    target = name_key(event.target)
    if target in players:
        return None
    match = RESULT_LAST.search(target.rstrip(".,!… "))
    if not match:
        return None
    prefix = target[:match.start()].strip()
    if not prefix or target[match.start() - 1] != " ":
        return None
    name = players.get(prefix)
    if not name:
        return None
    word = match["value"]
    return DecisionSignal(
        "whisper_result", event.index, event.index, event.clock, event.actor, event.text,
        targets=(name,), level="high", origin=event.actor, target_basis="public_whisper_suffix",
        result_cues=(ResultCue(word, RESULT_WORDS[word], bool(match["neg"]), -1, -1),),
        reason="result visible after a roster nickname in the public whisper notice",
    )


class PhraseDetector(CriticalDecisionDetector):
    """Feed public LogEvents in order. Never infer the contents of private chat."""

    def __init__(self, players=()):
        super().__init__(players)
        self.roster = {name_key(name): name for name in self.players}

    def feed(self, event):
        if event.night_detail or event.kind == "private_chat":
            return ()
        result = _whisper_result(event, self.roster)
        if result is not None:
            # Do not let the generic whisper rule report this row a second time.
            return (result,)
        signals = super().feed(event)
        addressed = addressed_result(event, self.roster)
        if addressed and addressed[2] and self.phase != "prepare":
            target, cue, _ = addressed
            if not any(s.level in {"high", "review"} and s.kind in {"check_claim", "possible_check"} and target in s.targets
                       and any(c.family == cue.family for c in s.result_cues) for s in signals):
                signal = DecisionSignal(
                    "possible_check", event.index, event.index, event.clock, event.actor, event.text,
                    targets=(target,), level="review", origin=event.actor, target_basis="address_only",
                    result_cues=(cue,), reason="short addressed result with a modifier or spelling variant",
                )
                signals = (*signals, self._record(signal, event))
        return tuple(s for s in signals if s.level in {"high", "review"})


def important_rows(log, monitor=None):
    """Index by the original source row, including later context upgrades."""
    if monitor is None:
        monitor = CriticalInfoMonitor(PhraseDetector)
    result = monitor.update(log)
    if result.status in {"incomplete", "stale"}:
        # Never attach evidence from a longer/different transcript by position.
        result = CriticalInfoMonitor(PhraseDetector).update(replace(log, complete=True))
    return {item.source_index for item in result.history}
