"""One-shot day reactions. Decisions consume only the live prefix of the current day."""

from collections import Counter
from dataclasses import dataclass

from .calc import TWILIGHT
from .finish_off import form_matches_turn
from .freeze import VoteDay
from .vote_safety import key


REACTIVE = ("reply", "together", "join", "follow", "equalize")
WAITING_FOR_DAY = "Auto reply is armed for the next day."


@dataclass(frozen=True)
class Reaction:
    target: str = ""
    reason: str = ""
    finished: bool = False


def day_open(state):
    timing = state.get("turn_timing")
    log = state.get("log")
    return bool(timing and timing.phase.name == "day" and log and log.complete and not log.is_over
                and state.get("party_id") == timing.party_id == log.game_id and not state.get("stale"))


def can_arm_next_reply(state, protection):
    timing, log = state.get("turn_timing"), state.get("log")
    return bool(timing and log and log.complete and not log.is_over and not state.get("stale")
                and state.get("party_id") == timing.party_id == log.game_id
                and timing.phase.name not in {"day", "waiting", "over"}
                and (not protection or not protection.actor_blocked(state)))


def day_form_ready(state):
    timing = state.get("turn_timing")
    requested = state.get("vote_request_at")
    return bool(timing and state.get("can_vote") and state.get("options") and requested is not None
                and form_matches_turn(timing, state.get("vote_phase"), requested))


def _moves(state):
    log = state["log"]
    phase = state["turn_timing"].phase
    return tuple(e for e in log.events[phase.open_index:] if e.effective and e.kind in {"vote", "day_hit"})


def _new_moves(previous, moves):
    if len(moves) <= len(previous):
        return ()
    if moves[:len(previous)] == previous:
        return moves[len(previous):]
    # A late chat row can shift every event index. Only act after the last
    # previously seen vote, provided all earlier votes are still in order.
    cursor = iter(enumerate(moves))
    for known in previous:
        for index, event in cursor:
            if (event.kind, event.clock, event.actor, event.target, event.text) == (
                    known.kind, known.clock, known.actor, known.target, known.text):
                break
        else:
            return ()
    return moves[index + 1:]


def _electorate(state, protection, actors):
    log = state["log"]
    frozen = {key(n) for n, status in state.get("statuses", {}).items() if status == "frozen"}
    assessment = state.get("freeze")
    if assessment:
        frozen.update(key(p.name) for p in assessment.confirmed)
    voters = {key(name) for name in log.players}
    if not frozen <= voters:
        return None
    active = voters - protection.departed - frozen
    # A missing night role or an observed freeze can prove one unavailable
    # voter even when the recipient is still uncertain.
    count = len(active)
    if assessment and not frozen and assessment.has_freeze and not assessment.eliminated and assessment.possible:
        count -= 1
    if not actors <= active or protection.own not in active:
        return None
    return count - len(actors)


def _equalize(tally, protected, actor, options, protection):
    # A unique leader can be saved only if the next highest score is one behind.
    lead = tally[protected]
    others = {name: count for name, count in tally.items() if name != protected}
    if lead < 1 or max(others.values(), default=0) != lead - 1:
        return Reaction()
    eligible = [name for name in options if name not in (protected, protection.own) and tally[name] + 1 == lead
                and (tally[name] or name == actor or name in protection.mafia)]
    if not eligible:
        return Reaction(reason="No legal vote can tie the score.")
    # Prefer the user's marks. A voter can only be answered if that vote
    # actually produces a tie. Never switch to a different score.
    eligible.sort(key=lambda name: (name not in protection.mafia, name != actor))
    for name in eligible:
        if not protection.reason(name):
            return Reaction(options[name])
    return Reaction(reason=protection.reason(eligible[0]))


class DayReaction:
    def __init__(self, state, mode, player, seconds):
        self.mode = mode
        self.player = key(player)
        self.seconds = seconds
        timing = state["turn_timing"]
        self.waiting = mode == "reply" and timing.phase.name != "day"
        # A vote can arrive in the first poll that announces the day.
        self.turn = (timing.party_id, timing.phase.number + 1, "day", 1) if self.waiting else timing.key
        self.previous = () if self.waiting else _moves(state)

    def evaluate(self, state, protection):
        timing = state.get("turn_timing")
        if self.waiting:
            log = state.get("log")
            if (state.get("party_id") != self.turn[0] or log and log.is_over
                    or protection.own in protection.departed):
                return Reaction(reason="Day reaction stopped.", finished=True)
            if not timing or state.get("stale") or not log or not log.complete:
                return Reaction(reason="Waiting for a fresh game log.")
            if timing.phase.number < self.turn[1]:
                return Reaction()
            self.waiting = False
        if not timing or timing.key != self.turn or timing.phase.name != "day" or state.get("finish_off_acted"):
            return Reaction(reason="Day reaction stopped.", finished=True)
        if protection.actor_blocked(state):
            return Reaction(reason="You are out of play.", finished=True)
        if not day_open(state):
            return Reaction(reason="Waiting for a fresh game log.")
        if protection.own and protection.own in timing.actors:
            return Reaction(reason="You have already acted this turn.", finished=True)
        if self.mode == "join" and (reason := protection.reason(self.player)):
            return Reaction(reason=reason, finished=True)
        log = state["log"]
        moves = _moves(state)
        new_moves = _new_moves(self.previous, moves)
        if not new_moves:
            return Reaction()
        if not protection.own:
            return Reaction(reason="Waiting for player identity.")
        # The log and form are polled independently. Keep the new rows pending
        # until this day's form is available, then re-evaluate the whole poll.
        if not day_form_ready(state):
            return Reaction(reason="Waiting for vote window.")
        self.previous = moves

        twilight = log.street_code == TWILIGHT
        kind = "day_hit" if twilight else "vote"
        options = {key(item["name"]): item["name"] for item in state.get("options", ())}
        actors = {key(e.actor) for e in moves}
        if protection.own in actors:
            return Reaction(reason="You have already acted this turn.", finished=True)
        if len(actors) != len(moves) or any(
            e.unresolved or e.kind != kind or not e.actor or not e.target or e.actor == e.target for e in moves
        ):
            return Reaction(reason="The vote count is ambiguous.")
        latest = moves[-1]
        if len(options) != len(state.get("options", ())):
            return Reaction(reason="The vote count is ambiguous.")
        tally = Counter(key(e.target) for e in moves)

        # Read all rows in a single poll before deciding, including disclosures
        # and a possible second vote that cancels an earlier lead.
        if self.mode == "together":
            remaining = _electorate(state, protection, actors)
            if remaining is None or remaining < 1:
                return Reaction(reason="The vote count is ambiguous.")
            if self.player in protection.unavailable:
                return Reaction(reason="The selected target is unavailable. Click was not performed.", finished=True)
            before = tally.copy()
            before[key(latest.target)] -= 1
            if (key(latest.target) != self.player
                    or VoteDay.could_close(before, remaining + 1, twilight=twilight)
                    or not VoteDay.could_close(tally, remaining, twilight=twilight)):
                return Reaction()
            target = latest.target
        elif self.mode == "equalize":
            if self.player in protection.unavailable or self.player in protection.mafia:
                return Reaction(reason="This player no longer needs protection.", finished=True)
            opening = timing.phase.server_second
            if opening is None:
                return Reaction(reason="The vote count is ambiguous.")
            for move in reversed(new_moves):
                if key(move.target) != self.player or move.at is None:
                    continue
                left = opening + timing.duration_seconds - move.at
                if 0 < left <= self.seconds:
                    prior = Counter(key(e.target) for e in moves if e.index < move.index)
                    if prior[self.player] != max(prior.values(), default=0):
                        continue
                    return _equalize(tally, key(move.target), key(move.actor), options, protection)
            return Reaction()
        elif self.mode == "reply":
            # A poll can include several votes against us. Reply to the first
            # permitted attacker in log order, at most once.
            attackers = [e.actor for e in new_moves if key(e.target) == protection.own]
            known_mafia = {name for name in protection.mafia.intersection(options) if not protection.reason(name)}
            skipped = ""
            for target in attackers:
                name = key(target)
                if reason := protection.reason(name):
                    skipped = reason
                elif name not in options:
                    skipped = "The selected target is unavailable. Click was not performed."
                elif known_mafia and name not in known_mafia:
                    skipped = "A marked mafia player is available. Automatic reply skipped."
                else:
                    return Reaction(target)
            return Reaction(reason=skipped)
        elif self.mode == "join":
            target = next((e.target for e in new_moves if key(e.target) == self.player), "")
        else:
            target = next((e.target for e in new_moves if key(e.actor) == self.player), "")

        if not target:
            return Reaction()

        if reason := protection.reason(target):
            return Reaction(reason=reason)
        if key(target) == protection.own or key(target) not in options:
            return Reaction(reason="The selected target is unavailable. Click was not performed.")
        return Reaction(target)
