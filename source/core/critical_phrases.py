"""Public API for highlighting log rows and recognising new check results.

The same files run in the desktop reader and the snapshot service. The alert
policy is intentionally broader than the evidence accepted for chat actions.
"""

from dataclasses import replace

from .critical_decisions import (
    CriticalDecisionDetector, DecisionSignal, RESULT_LAST, RESULT_WORDS,
)
from .critical_info import ResultCue
from .critical_monitor import CriticalInfoMonitor


# Increment when changing which rows the UI highlights. Finished server
# snapshots are re-analysed lazily using their stored public transcript.
PHRASE_REVISION = 1


def name_key(name):
    return " ".join(name.casefold().split())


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
