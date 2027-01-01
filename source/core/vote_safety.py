"""Party-local protection shared by immediate, scheduled and log-triggered votes."""

from dataclasses import dataclass
from threading import RLock

from .calc import DEPARTURES, TWILIGHT, calculate_day_lives
from .critical_info import ends_with_retraction
from .critical_monitor import CriticalInfoMonitor
from .critical_phrases import PhraseDetector, addressed_result
from .log_parser import clean, role_key
from .role_marks import ROLE_FACTIONS


POLICE = {"commissioner", "sergeant", "sheriff"}
GOOD_ROLES = POLICE | {"doctor", "guard"}
DEPARTED = set(DEPARTURES.values())
UNAVAILABLE_TARGET = DEPARTED | {"pending_jail"}

def protection_mode(mode):
    return "sequence" if mode == "C" else mode


def action_for_state(state):
    timing = state.get("turn_timing")
    phase = timing.phase.name if timing else "day"
    if phase == "night":
        return own_role(state.get("role") or "") or "night"
    return phase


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


def _log_availability(log):
    departed = {key(e.target) for e in log.events if e.effective and e.kind in DEPARTURES}
    departed.update(key(p.name) for p in log.picture_players if p.status in DEPARTED)
    pending = {key(p.name) for p in log.picture_players if p.status == "pending_jail"}
    if log.street_code == TWILIGHT:
        pending.update(key(p.name) for p in calculate_day_lives(log) if p.status == "pending_jail")
    return departed, pending


def _twilight_day(state):
    log, timing = state.get("log"), state.get("turn_timing")
    return bool(log and log.street_code == TWILIGHT and timing and timing.phase.name == "day")


def _reported_police(log, history):
    """Protect a direct high-confidence report or repeated weaker reports."""
    if not log:
        return set()
    police = {"commissioner", "sergeant"}
    incompatible = set()
    direct = set()
    for item in history:
        signal = item.signal
        if signal.level != "high":
            continue
        actor = key(signal.actor)
        if (signal.kind in {"possible_check", "check_claim"} and len(signal.targets) == 1
                and (not signal.origin or key(signal.origin) == actor)
                and len(signal.result_cues) == 1 and not signal.result_cues[0].negated):
            direct.add((item.source_index, key(signal.targets[0]), signal.result_cues[0].family))
        elif signal.kind == "role_claim":
            if signal.role in police:
                incompatible.discard(actor)
            else:
                incompatible.add(actor)
        elif signal.kind in {"role_denial", "role_retraction"} and signal.role in police:
            incompatible.add(actor)

    roster = {key(name): name for name in log.players}
    reports = {}
    candidates = set()
    police_turn = None
    for event in log.events:
        if event.night_detail or event.kind == "private_chat":
            continue
        # A night result can first be published during the following day.
        if police_turn is not None and event.turn > police_turn + 1:
            police_turn = None
        if event.kind == "phase" and (
            event.reason == "commissioner"
            or event.roles and set(event.roles) <= police
        ):
            police_turn = event.turn or None
        elif event.kind == "chat" and police_turn is not None:
            result = addressed_result(event, roster, allow_dashes=True)
            if not result:
                continue
            name, cue, _ = result
            target = key(name)
            actor = key(event.actor)
            if actor == target or cue.family not in {"honest", "mafia", "boss", "maniac", "child"}:
                continue
            turns, targets = reports.setdefault(actor, (set(), set()))
            if (event.index, target, cue.family) in direct and target not in targets:
                candidates.add(actor)
            elif event.turn == police_turn:
                turns.add(police_turn)
                targets.add(target)
                if len(turns) > 1 and len(targets) > 1:
                    candidates.add(actor)
    return candidates - incompatible


def _chat_evidence(history, log=None):
    claims, checks = {}, {}
    last_target = {}
    for item in history:
        signal = item.signal
        actor = key(signal.actor)
        # Explicit withdrawals can have review level because the detector
        # could not resolve a target. Never revoke another speaker's result.
        if signal.kind in {"check_retraction", "check_retract", "check_denial"}:
            if "?" in signal.text or (signal.origin and key(signal.origin) != actor):
                continue
            targets = tuple(map(key, signal.targets)) or (last_target.get(actor),)
            for target in targets:
                if checks.get((actor, target)) == "child" or (signal.level == "high" and signal.targets):
                    checks.pop((actor, target), None)
            continue
        if signal.level != "high":
            continue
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
            target = key(signal.targets[0])
            last_target[actor] = target
            results = {cue.family for cue in signal.result_cues if not cue.negated}
            if len(results) != 1 or any(cue.negated for cue in signal.result_cues):
                if any(cue.negated and cue.family == checks.get((actor, target)) for cue in signal.result_cues):
                    checks.pop((actor, target), None)
                continue
            result = results.pop()
            if result == "child" and ends_with_retraction(signal.text):
                if checks.get((actor, target)) == "child":
                    checks.pop((actor, target))
                continue
            if result in GOOD_ROLES | {"honest", "mafia", "boss", "maniac", "lawyer", "hooligan", "child"}:
                checks[actor, target] = result
    disputed = {target for (_, target), result in checks.items()
                if result not in GOOD_ROLES | {"honest", "child"}}
    positive = {target: result for (_, target), result in checks.items() if target not in disputed}
    children = {name for (_, name), result in checks.items() if result == "child"}
    children.difference_update(name for (_, name), result in checks.items() if result != "child")
    police_candidates = dict.fromkeys(_reported_police(log, history), "police_candidate")
    return {target: result for target, result in (police_candidates | positive | claims).items()
            if target not in disputed}, children


@dataclass(frozen=True)
class Protection:
    blocked: frozenset = frozenset()
    unavailable: frozenset = frozenset()
    mafia: frozenset = frozenset()
    own: str = ""
    role: str = ""
    pending_jail: frozenset = frozenset()
    mafia_night_immune: frozenset = frozenset()

    @property
    def departed(self):
        return self.unavailable - self.pending_jail

    def actor_blocked(self, state, form=None):
        # A player awaiting jail in Twilight can still use their last day hit.
        # Actual departure or freeze always wins, even with an older open form.
        twilight_day = _twilight_day(state)
        if self.own in (self.departed if twilight_day else self.unavailable):
            return True
        for sample in (state, form):
            if not sample:
                continue
            for status in (sample.get("own_status"), sample.get("statuses", {}).get(self.own)):
                if status in DEPARTED or status == "frozen":
                    return True
                if not twilight_day and status == "pending_jail":
                    return True
            if not twilight_day and self.own in sample.get("zero_hp", ()):
                return True
        return False

    def reason(self, target, action="day"):
        name = key(target)
        if not name or name in self.unavailable:
            return "The selected target is unavailable. Click was not performed."
        # A generic night turn uses the player's role. The boss can also
        # perform the shared mafia action on a separate turn.
        night_action = self.role if action == "night" else action
        if (self.role in {"mafia", "boss"} and night_action in {"mafia", "boss"}
                and name in self.mafia_night_immune):
            return "The mafia cannot act on this target at night. Click was not performed."
        if name in self.blocked:
            return "Target is on the stop list."
        return ""


class VoteSafety:
    """Manual overrides survive recognition, toggling and undo within a party."""

    def __init__(self):
        self._lock = RLock()
        self.party = ""
        self.auto_team = self.auto_checks = True
        self._mode_protection = {}
        self._reset("")

    def mode_enabled(self, mode):
        with self._lock:
            return bool(self._mode_protection.get(mode, False))

    def set_mode_enabled(self, mode, enabled):
        with self._lock:
            self._mode_protection[mode] = bool(enabled)

    def _reset(self, party):
        self.party = party
        self._monitor = CriticalInfoMonitor(PhraseDetector)
        self._log = None
        self._history = {}
        self._reported_children = set()
        self._marks = {}
        self._team = set()
        self._manual = {}
        self._undo = []
        self._own = ""
        self._role = ""
        self._out = set()
        self._pending = set()
        self._form_out = set()
        self._form_pending = set()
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
            self._visible.update({key(name): own_role(role) for name, role in (state.get("visible_roles") or {}).items()})
            role = own_role(state.get("role") or "") or self._visible.get(self._own)
            if role and role != self._role:
                self._role = role
            statuses = state.get("statuses", {})
            self._form_out = {key(name) for name, status in statuses.items() if status in DEPARTED}
            self._form_pending = {key(name) for name, status in statuses.items() if status == "pending_jail"}
            self._form_pending.update(state.get("zero_hp", ()))
            self._envelopes.update(state.get("team_envelopes") or {})
            if log and log.complete and log.game_id == party and not log.is_over and log != self._log:
                update = self._monitor.update(log)
                if update.status != "stale":
                    self._history, self._reported_children = _chat_evidence(update.history, log)
                    self._out, self._pending = _log_availability(log)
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

    def _automatic(self, history, visible=None, log=None):
        names = self._team.copy() if self.auto_team else set()
        if self.auto_team and self._log and self._role in {"mafia", "boss", "ninja", "samurai", "yakuza"}:
            faction = ROLE_FACTIONS[self._role]
            names.update(name for name, mark in self._marks.items() if mark == faction)
        if self.auto_checks and ROLE_FACTIONS.get(self._role) == "citizen":
            checked = set(history)
            # Visible city roles have the same protection as public city checks.
            log = log or self._log
            known = {key(p.name): p.role for p in log.picture_players if p.role} if log else {}
            known.update(self._visible if visible is None else visible)
            checked.update(name for name, role in known.items() if ROLE_FACTIONS.get(role) == "citizen")
            checked.update(name for name, mark in self._marks.items() if mark == "citizen")
            # A personal hostile mark takes precedence over a public claim.
            checked.difference_update(name for name, mark in self._marks.items()
                                      if mark in {"mafia", "yakuza", "maniac"})
            names.update(checked)
        return names - {self._own}

    def _children(self, log, reported, visible):
        # A visible role takes precedence over a chat report. Team envelopes
        # and personal marks are never proof that the boss's child is mafia.
        roles = {key(p.name): p.role for p in log.picture_players if p.role} if log else {}
        roles.update(visible)
        known = {name for name, role in roles.items() if role == "child"}
        inferred = reported.difference(roles)
        return known | inferred, inferred

    def _blocked(self, history, visible=None, log=None, children=None):
        if children is None:
            children, _ = self._children(log or self._log, self._reported_children,
                                         self._visible if visible is None else visible)
        # The child is not an automatic stop-list entry. Night immunity is
        # checked separately for mafia actions, even with protection disabled.
        names = self._automatic(history, visible, log) - children
        for name, blocked in self._manual.items():
            if blocked:
                names.add(name)
            else:
                names.discard(name)
        return names

    def snapshot(self, mode=None, *, form=None, fresh_log=None):
        with self._lock:
            enabled = self.mode_enabled(mode)
            history, reported = self._history, self._reported_children
            log = fresh_log or self._log
            if fresh_log is not None and self._log:
                # Extra hits do not change chat evidence. Avoid replaying an
                # entire game just before the click for a damage-only update.
                new_rows = log.events[len(self._log.events):]
                if any(e.kind in {"chat", "whisper"} and not e.night_detail for e in new_rows):
                    history, reported = _chat_evidence(CriticalInfoMonitor(PhraseDetector).update(log).history, log)
            visible = self._visible
            if form and form.get("visible_roles"):
                visible = visible | {key(name): own_role(role) for name, role in form["visible_roles"].items()}
            children, _ = self._children(log, reported, visible)
            blocked = self._blocked(history, visible, log, children) if enabled else set()
            if enabled and self.auto_team and log and (form or fresh_log):
                allies = teammates(self._role, log.street_code)
                team = {name for name, role in visible.items() if role in allies}
                team.update(key(p.name) for p in log.picture_players if p.role in allies)
                blocked.update(team.difference(self._manual, children, {self._own}))
            citizen = ROLE_FACTIONS.get(self._role) == "citizen"
            mafia = {name for name, mark in self._marks.items() if mark == "mafia"} if citizen else set()
            departed = self._out | self._form_out
            pending = (self._pending | self._form_pending) - departed
            return Protection(frozenset(blocked), frozenset(departed | pending),
                              frozenset(mafia), self._own, self._role, frozenset(pending),
                              frozenset(children))

    def display(self):
        with self._lock:
            blocked = self._blocked(self._history)
            unavailable = self._out | self._form_out | self._pending | self._form_pending
            players = tuple(name for name in self._players if key(name) not in unavailable)
            return (players, tuple(name for name in players if key(name) in blocked),
                    self.auto_team, self.auto_checks, bool(self._undo))

    def edit(self, party, action, value=None):
        with self._lock:
            if not party or party != self.party:
                return
            if action == "mode_enabled":
                mode, enabled = value
                self.set_mode_enabled(mode, enabled)
            elif action == "reset":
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
                removed = self._blocked(self._history)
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

    def block_reason(self, state, target, *, form=None, action=None, fresh_log=None, mode=None):
        with self._lock:
            if not self.party or self.party != state.get("party_id") or state.get("stale"):
                return "Waiting for a fresh game log."
            log = state.get("log")
            # The monitor only publishes changes in value. A reparse of an
            # unchanged page can leave subscribers holding the equal old object.
            if log is None or log != self._log or log.is_over or not log.complete:
                return "Waiting for a fresh game log."
            name = key(target)
            action = action or action_for_state(state)
            protection = self.snapshot(mode, form=form, fresh_log=fresh_log)
            if reason := protection.reason(target, action):
                return reason
            if protection.actor_blocked(state, form):
                return "You are out of play."
            if name not in self._roster or not self._own or self._own not in self._roster:
                return "The selected target is unavailable. Click was not performed."
            for sample in (state, form):
                if not sample:
                    continue
                if sample.get("statuses", {}).get(name) in UNAVAILABLE_TARGET or name in sample.get("zero_hp", ()):
                    return "The selected target is unavailable. Click was not performed."
            return ""

    def verify_scheduled(self, state, target, log, form, *, action=None, mode=None):
        """The scheduled worker can see a newer page before the regular monitor."""
        with self._lock:
            if log == self._log:
                return self.block_reason(state, target, form=form, action=action, mode=mode)
            if (self._log is None or log.game_id != self.party or not log.complete or log.is_over
                    or log.events[:len(self._log.events)] != self._log.events):
                return "Waiting for a fresh game log."
            name = key(target)
            departed, pending = _log_availability(log)
            if self._own in departed or (self._own in pending and not _twilight_day(state)):
                return "You are out of play."
            if name in departed or name in pending:
                return "The selected target is unavailable. Click was not performed."
            return self.block_reason(state, target, form=form, action=action, fresh_log=log, mode=mode)
