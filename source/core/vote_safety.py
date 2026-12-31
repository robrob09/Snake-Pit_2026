"""Party-local protection shared by immediate, scheduled and log-triggered votes."""

from dataclasses import dataclass
from threading import RLock

from .calc import DEPARTURES, TWILIGHT, calculate_day_lives
from .critical_monitor import CriticalInfoMonitor
from .critical_phrases import PhraseDetector
from .log_parser import clean, role_key
from .role_marks import ROLE_FACTIONS


POLICE = {"commissioner", "sergeant", "sheriff"}
GOOD_ROLES = POLICE | {"doctor", "guard"}
DEPARTED = set(DEPARTURES.values()) | {"pending_jail"}

# These actions gather information or protect their recipient. The server still
# decides whether a particular target is legal. A sheriff's night action, unlike
# a commissioner's check, can remove a player from the game.
NON_HOSTILE_ACTIONS = {"commissioner", "sergeant", "doctor", "guard", "lawyer", "hooligan"}


def action_for_state(state):
    timing = state.get("turn_timing")
    phase = timing.phase.name if timing else "day"
    if phase == "night":
        return own_role(state.get("role") or "") or "night"
    return phase


def stop_list_applies(role, action):
    """Whether this action needs protection for a listed recipient."""
    if action == "night":
        action = role
    if action in NON_HOSTILE_ACTIONS:
        return False
    # Investigators need freedom to test claims and to vote strategically.
    if action == "day" and role in {"commissioner", "sergeant"}:
        return False
    return True


def key(name):
    return clean(name or "").casefold()


def own_role(label):
    return label if label in ROLE_FACTIONS else role_key((label or "").strip())


def teammates(role, street):
    if role in {"boss", "mafia"}:
        return {"boss", "mafia"}
    if role in {"yakuza", "ninja", "samurai"}:
        return {"yakuza", "ninja", "samurai"}
    if role in POLICE:
        return POLICE if street == "ul4" else {"commissioner", "sergeant"}
    return set()


def phase_choices(role):
    choices = ["day"]
    if role == "boss":
        choices.extend(("boss", "mafia"))
    elif role in {"commissioner", "sergeant"}:
        choices.append("commissioner")
    elif role in {"yakuza", "ninja", "samurai"}:
        choices.append("yakuza")
    elif role in {"mafia", "maniac", "doctor", "guard", "sheriff", "hooligan", "lawyer"}:
        choices.append(role)
    return choices


def matches_action(state, action):
    if not action:
        return True
    timing = state.get("turn_timing")
    if timing is None or not timing.phase.is_open:
        return False
    if action == "day":
        return timing.phase.name == "day"
    role = own_role(state.get("role") or "")
    if action not in phase_choices(role):
        return False
    phase = timing.phase
    if phase.name == action:
        return True
    if phase.name != "night":
        return False
    opening = state["log"].events[phase.open_index]
    return not opening.roles or action in opening.roles


def unavailable_players(log):
    unavailable = {key(e.target) for e in log.events if e.effective and e.kind in DEPARTURES}
    unavailable.update(key(p.name) for p in log.picture_players if p.status in DEPARTED)
    if log.street_code == TWILIGHT:
        unavailable.update(key(p.name) for p in calculate_day_lives(log) if p.status != "alive")
    return unavailable


def _chat_evidence(history):
    claims, checks = {}, {}
    for item in history:
        signal = item.signal
        if signal.level != "high":
            continue
        actor = key(signal.actor)
        if signal.kind == "role_claim":
            if signal.role in GOOD_ROLES:
                claims[actor] = signal.role
            else:
                claims.pop(actor, None)
        elif signal.kind in {"role_denial", "role_retraction"} and claims.get(actor) == signal.role:
            claims.pop(actor)
        elif signal.kind in {"check_claim", "possible_check", "whisper_result"} and len(signal.targets) == 1:
            if "?" in signal.text or (signal.origin and key(signal.origin) != actor):
                continue
            results = {cue.family for cue in signal.result_cues if not cue.negated}
            if len(results) != 1 or any(cue.negated for cue in signal.result_cues):
                continue
            target = key(signal.targets[0])
            result = results.pop()
            if result in GOOD_ROLES | {"honest", "mafia", "boss", "maniac", "lawyer", "hooligan", "child"}:
                checks[actor, target] = result
        elif signal.kind in {"check_retraction", "check_retract", "check_denial"}:
            for target in signal.targets:
                checks.pop((actor, key(target)), None)
    disputed = {target for (_, target), result in checks.items()
                if result not in GOOD_ROLES | {"honest"}}
    positive = {target: result for (_, target), result in checks.items() if target not in disputed}
    return {target: result for target, result in (positive | claims).items() if target not in disputed}


@dataclass(frozen=True)
class Protection:
    blocked: frozenset = frozenset()
    unavailable: frozenset = frozenset()
    mafia: frozenset = frozenset()
    own: str = ""
    role: str = ""

    def reason(self, target, action="day"):
        name = key(target)
        if not name or name in self.unavailable:
            return "The selected target is unavailable. Click was not performed."
        if name in self.blocked and stop_list_applies(self.role, action):
            return "Target is on the stop list."
        return ""


class VoteSafety:
    """Manual overrides survive recognition, toggling and undo within a party."""

    def __init__(self):
        self._lock = RLock()
        self.party = ""
        self.auto_team = self.auto_checks = True
        self._reset("")

    @property
    def enabled(self):
        with self._lock:
            if self._enabled_override is not None:
                return self._enabled_override
            # Protect by default until the player's faction is known.
            return ROLE_FACTIONS.get(self._role, "citizen") == "citizen"

    @enabled.setter
    def enabled(self, value):
        with self._lock:
            self._enabled_override = bool(value)

    def _reset(self, party):
        self.party = party
        self._enabled_override = None
        self._monitor = CriticalInfoMonitor(PhraseDetector)
        self._log = None
        self._history = {}
        self._marks = {}
        self._team = set()
        self._manual = {}
        self._undo = []
        self._own = ""
        self._role = ""
        self._out = set()
        self._form_out = set()
        self._roster = set()
        self._players = ()
        self._visible = {}
        self._envelopes = {}

    def observe(self, state):
        """Called on the monitor's direct connection, before waking the sender."""
        party = state.get("party_id") or ""
        log = state.get("log")
        with self._lock:
            if party != self.party:
                self._reset(party)
            if not party:
                return
            self._own = key(state.get("nickname") or state.get("own_name")) or self._own
            self._visible.update(state.get("visible_roles") or {})
            role = own_role(state.get("role") or "") or self._visible.get(self._own)
            if role and role != self._role:
                self._role = role
                self._enabled_override = None
            self._form_out = {key(name) for name, status in state.get("statuses", {}).items() if status in DEPARTED}
            self._envelopes.update(state.get("team_envelopes") or {})
            if log and log.complete and log.game_id == party and not log.is_over and log is not self._log:
                update = self._monitor.update(log)
                if update.status != "stale":
                    self._history = _chat_evidence(update.history)
                    self._out = unavailable_players(log)
                    self._players = log.players
                    self._roster = {key(name) for name in log.players}
                    self._log = log
            if self._log:
                allies = teammates(self._role, self._log.street_code)
                self._team = {key(name) for name, role in self._visible.items() if role in allies}
                self._team.update(key(p.name) for p in self._log.picture_players if p.role in allies)
                faction = ROLE_FACTIONS.get(self._role)
                colour = {"mafia": "r", "yakuza": "y", "citizen": "b"}.get(faction) if allies else None
                if colour:
                    self._team.update(name for name, code in self._envelopes.items()
                                      if code == colour and name not in self._visible)

    def set_marks(self, party, marks):
        with self._lock:
            if party == self.party:
                self._marks = dict(marks)

    def _automatic(self):
        names = self._team.copy() if self.auto_team else set()
        if self.auto_team and self._log and self._role in {"mafia", "boss", "ninja", "samurai", "yakuza"}:
            faction = ROLE_FACTIONS[self._role]
            names.update(name for name, mark in self._marks.items() if mark == faction)
        if self.auto_checks and ROLE_FACTIONS.get(self._role) == "citizen":
            checked = set(self._history)
            checked.update(name for name, mark in self._marks.items() if mark == "citizen")
            # A personal hostile mark takes precedence over a public claim.
            checked.difference_update(name for name, mark in self._marks.items()
                                      if mark in {"mafia", "yakuza", "maniac"})
            names.update(checked)
        return names - {self._own}

    def _blocked(self):
        names = self._automatic()
        for name, blocked in self._manual.items():
            if blocked:
                names.add(name)
            else:
                names.discard(name)
        return names

    def snapshot(self):
        with self._lock:
            blocked = self._blocked()
            citizen = ROLE_FACTIONS.get(self._role) == "citizen"
            mafia = {name for name, mark in self._marks.items() if mark == "mafia"} if citizen else set()
            return Protection(frozenset(blocked if self.enabled else ()), frozenset(self._out | self._form_out),
                              frozenset(mafia), self._own, self._role)

    def display(self):
        with self._lock:
            blocked = self._blocked()
            unavailable = self._out | self._form_out
            players = tuple(name for name in self._players if key(name) not in unavailable)
            return (players, tuple(name for name in players if key(name) in blocked),
                    self.auto_team, self.auto_checks, bool(self._undo))

    def edit(self, party, action, value=None):
        with self._lock:
            if not party or party != self.party:
                return
            if action == "enabled":
                self.enabled = bool(value)
            elif action == "reset":
                self._enabled_override = None
                self.auto_team = self.auto_checks = True
                self._manual.clear()
                self._undo.clear()
            elif action in ("auto_checks", "auto_team"):
                setattr(self, action, value)
            elif action == "undo":
                if self._undo:
                    for name, previous in self._undo.pop().items():
                        if previous is None:
                            self._manual.pop(name, None)
                        else:
                            self._manual[name] = previous
            elif action == "clear":
                removed = self._blocked()
                if removed:
                    self._undo.append({name: self._manual.get(name) for name in removed})
                    self._manual.update(dict.fromkeys(removed, False))
            elif action in ("add", "remove"):
                name = key(value)
                self._manual[name] = action == "add"
                # A subsequent click takes priority over an earlier clear.
                for cleared in self._undo:
                    cleared.pop(name, None)
                self._undo = [cleared for cleared in self._undo if cleared]

    def block_reason(self, state, target, *, form=None, action=None):
        with self._lock:
            if not self.party or self.party != state.get("party_id") or state.get("stale"):
                return "Waiting for a fresh game log."
            log = state.get("log")
            if log is None or log is not self._log or log.is_over or not log.complete:
                return "Waiting for a fresh game log."
            name = key(target)
            action = action or action_for_state(state)
            if reason := self.snapshot().reason(target, action):
                return reason
            if self._own in self._out or self._own in self._form_out:
                return "You are out of play."
            if name not in self._roster or not self._own or self._own not in self._roster:
                return "The selected target is unavailable. Click was not performed."
            for sample in (state, form):
                if not sample:
                    continue
                if sample.get("own_status") in DEPARTED | {"frozen"}:
                    return "You are out of play."
                if sample.get("statuses", {}).get(name) in DEPARTED:
                    return "The selected target is unavailable. Click was not performed."
                if self.enabled and stop_list_applies(self._role, action) and self.auto_team and name not in self._manual and sample.get("visible_roles", {}).get(name) in teammates(
                    self._role, log.street_code
                ):
                    return "Target is on the stop list."
            return ""

    def verify_scheduled(self, state, target, log, form, *, action=None):
        """The scheduled worker can see a newer page before the regular monitor."""
        with self._lock:
            action = action or action_for_state(state)
            if reason := self.block_reason(state, target, form=form, action=action):
                return reason
            if log is self._log:
                return ""
            if not log.complete or log.is_over or log.events[:len(self._log.events)] != self._log.events:
                return "Waiting for a fresh game log."
            name = key(target)
            if name in unavailable_players(log):
                return "The selected target is unavailable. Click was not performed."
            if not self.enabled or not stop_list_applies(self._role, action):
                return ""
            if name in self._manual:
                return ""
            if self.auto_team:
                allies = teammates(self._role, log.street_code)
                if any(p.role in allies and key(p.name) == name for p in log.picture_players):
                    return "Target is on the stop list."
            if (self.auto_checks and ROLE_FACTIONS.get(self._role) == "citizen"
                    and self._marks.get(name) not in {"mafia", "yakuza", "maniac"}):
                evidence = _chat_evidence(CriticalInfoMonitor(PhraseDetector).update(log).history)
                if name in evidence:
                    return "Target is on the stop list."
            return ""
