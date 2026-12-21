from collections import Counter
from dataclasses import dataclass, field, replace

from .calc import TWILIGHT
from .finish_off import is_day_end
from .log_parser import DEFAULT_TURN_SECONDS, STREETS, LogEvent


YAKUZA_ROLES = {"ninja", "samurai"}
NIGHT_ROLES = {"doctor", "maniac", "hooligan", "lawyer", "sheriff", "guard"}
MAIN_NIGHT_ROLES = NIGHT_ROLES | {"mafia"}
PRESENCE_ACTIONS = {"chat", "whisper", "vote", "day_hit", "attack", "night_hit", "check", "heal", "guard", "lawyer", "hooligan"}
IMMUNE_ROLES = {"mafia", "boss", "child"}
JAIL_EVENTS = {"jail", "automatic_jail"}
REMOVALS = JAIL_EVENTS | {"death", "timeout", "exit"}
BOSS_TIMEOUT_START = 57
BOSS_TIMEOUT_END = 60
DAY_TIMEOUT_MARGIN = 2
DAY_CLOSURE_GRACE = 5
DAY_ACTION_MARGIN = 3


@dataclass(frozen=True)
class FrozenPlayer:
    name: str
    reason: str
    last_chat: str = ""
    confirmed: bool = False


@dataclass(frozen=True)
class FreezeAssessment:
    confirmed: tuple[FrozenPlayer, ...]
    possible: tuple[FrozenPlayer, ...]
    eliminated: tuple[FrozenPlayer, ...]
    absence_possible: bool
    role: str = ""
    no_freeze: bool = False

    @property
    def has_freeze(self):
        return bool(self.confirmed or any(player.confirmed for player in self.eliminated) or self.role or not self.absence_possible)

    @property
    def unique_target(self):
        certain = (*self.confirmed, *(player for player in self.eliminated if player.confirmed))
        if len(certain) == 1 and not (self.absence_possible or self.possible) and all(
            player.confirmed for player in self.eliminated
        ):
            return certain[0].name
        return ""


EMPTY_ASSESSMENT = FreezeAssessment((), (), (), True)


@dataclass(frozen=True)
class FreezeView:
    status: str
    assessment: FreezeAssessment = EMPTY_ASSESSMENT
    at_boss_death: bool = False
    released_on_departure: bool = False
    departure_snapshot: bool = False
    before_departure: str = ""


@dataclass(frozen=True)
class FreezeTurn:
    first: int
    last: int
    kind: str
    view: FreezeView

    @property
    def key(self):
        return self.kind, self.first


@dataclass(frozen=True)
class FreezeTimeline:
    game_id: str
    players: tuple[str, ...]
    turns: tuple[FreezeTurn, ...]
    current: FreezeView
    night_status: str
    assessment: FreezeAssessment
    is_over: bool
    upcoming: FreezeTurn | None = None


@dataclass
class _VoteDay:
    opening: LogEvent
    players: set[str]
    close_at: int | None = None
    close_seen: bool = False
    electorate_changed: bool = False
    ambiguous: bool = False
    actions: dict[str, LogEvent] = field(default_factory=dict)
    tally: Counter[str] = field(default_factory=Counter)
    closes_with_freeze_at: int | None = None
    closes_without_freeze: bool = False
    stayed_open: bool = False

    def record_action(self, event, *, twilight):
        previous = self.actions.get(event.actor)
        if previous is not None:
            self.ambiguous |= (previous.target, previous.at) != (event.target, event.at)
            return
        self.actions[event.actor] = event
        self.tally[event.target] += 1
        if self.closes_without_freeze or self.ambiguous or self.electorate_changed:
            return
        if self.close_seen and (self.close_at is None or event.at > self.close_at):
            return
        if self.closes_with_freeze_at is not None:
            # The server can accept extra votes while applying an early closure.
            # A later accepted vote is stronger evidence than a late notice.
            self.stayed_open |= event.at - self.closes_with_freeze_at > DAY_ACTION_MARGIN
        remaining = len(self.players) - len(self.actions)
        self.closes_without_freeze = self.could_close(self.tally, remaining, twilight=twilight)
        if not self.closes_without_freeze and self.closes_with_freeze_at is None and remaining:
            if self.could_close(self.tally, remaining - 1, twilight=twilight):
                self.closes_with_freeze_at = event.at

    def closing_hypotheses(self, window, *, twilight):
        remaining = self.players - self.actions.keys()
        if (
            remaining and not self.could_close(self.tally, len(remaining), twilight=twilight)
            and self.could_close(self.tally, len(remaining) - 1, twilight=twilight)
        ):
            return remaining & window.eligible
        return set()

    @staticmethod
    def could_close(counts, remaining, *, twilight):
        if not remaining:
            return True
        leaders = counts.most_common(2)
        if not leaders:
            return False
        votes = leaders[0][1]
        if twilight:
            return 2 * votes > sum(counts.values()) + remaining
        runner_up = leaders[1][1] if len(leaders) > 1 else 0
        # The server counts remaining votes even if a tie would require a self-vote.
        return votes > runner_up + remaining


@dataclass
class _FreezeWindow:
    opening: LogEvent
    eligible: set[str]
    roles: dict[str, str]
    boss_count: int | None
    no_child_target: bool
    ended: bool = False
    transition: LogEvent | None = None
    evidence_after: int | None = None
    elapsed: int | None = None
    interrupted: bool = False
    unreliable: bool = False
    failed: bool = False
    unresolved_target: bool = False
    released: bool = False
    targets: dict[str, str] = field(default_factory=dict)
    presence: dict[str, int] = field(default_factory=dict)
    eliminated: dict[str, LogEvent] = field(default_factory=dict)
    missing_roles: set[str] = field(default_factory=set)
    listed_roles: dict[str, int] = field(default_factory=dict)
    doctor_may_be_inactive: bool = False
    vote_targets: set[str] | None = None
    vote_excluded: set[str] = field(default_factory=set)
    role_changes: set[str] = field(default_factory=set)
    yakuza_seen: bool = False
    main_seen: bool = False

    @property
    def early(self):
        return self.elapsed is not None and 0 <= self.elapsed < BOSS_TIMEOUT_START

    def accepts_boss_action(self, event):
        transition_at = self.transition.at if self.transition is not None else self.evidence_after
        return not self.ended or (
            event.clock and event.at == transition_at and event.turn == self.opening.turn
        )

    def contains_activity(self, event):
        after = self.evidence_after
        if after is None or event.at is None or event.at < after:
            return False
        if event.at > after:
            return True
        transition = self.transition
        # The full chat shows the public announcement before messages sent in
        # the new phase, even when both were stamped in the same second.
        if (
            transition and transition.kind == "phase" and transition.at == event.at
            and not self.interrupted and event.index > transition.index
        ):
            return True
        return event.turn > self.opening.turn and event.kind in {"vote", "day_hit"}

    def candidates(self, before=None):
        possible = self.eligible.copy()
        for name in self.roles.keys() & possible:
            announcement = self.listed_roles.get(self.roles[name])
            departure = self.eliminated.get(name)
            if announcement is not None and (departure is None or announcement < departure.index):
                possible.discard(name)
        for name in self.presence.keys() & possible:
            at = self.presence[name]
            departure = self.eliminated.get(name)
            if (before is None or at < before) and (departure is None or departure.at is not None and at < departure.at):
                possible.discard(name)
        return possible


def _standard_roles(log):
    if log.constructor or log.announced_roles or log.street_code not in {"ul2", "ul3"} or not 12 <= len(log.players) <= 21:
        return None
    # The standard Waiting and Twilight tables agree for these party sizes.
    counts = dict.fromkeys(("boss", "commissioner", "sergeant", "doctor", "maniac", "child"), 1)
    counts["mafia"] = 3 if len(log.players) == 21 else 2
    return counts


def _standard_without_boss(log):
    # Role distribution by street and party size: https://www.mafiaonline.ru/pages/roles
    if log.constructor or log.announced_roles:
        return False
    if log.street_code == "ul1":
        return True
    minimum = {"ul2": 12, "ul3": 12, "ul4": 15, "ul5": 12}.get(log.street_code)
    return bool(
        minimum and log.complete and 0 < len(log.players) < minimum
        and not any(reason == "roster_disagrees_with_pictures" for _, reason in log.diagnostics)
    )


def can_have_boss(log):
    if any("boss" in event.roles or event.role == "boss" or event.kind == "freeze" for event in log.events):
        return True
    if log.announced_roles:
        return "boss" in dict(log.announced_roles)
    if log.constructor or log.street_code not in STREETS.values():
        return None
    if _standard_without_boss(log):
        return False
    if log.complete and not any(reason == "roster_disagrees_with_pictures" for _, reason in log.diagnostics):
        return True
    return None


class FreezeTracker:
    def __init__(self, log, *, immune_since=None):
        self.order = log.players
        self.alive = set(log.players)
        self.reliable = log.complete
        self.roster_reliable = not any(reason == "roster_disagrees_with_pictures" for _, reason in log.diagnostics)
        self.standard_boss = not log.constructor and log.street_code in {"ul1", "ul2", "ul3", "ul4", "ul5"}
        self.no_standard_boss = _standard_without_boss(log)
        self.plurality = log.street_code in {"ul1", "ul2", "ul4", "ul5"}
        self.twilight = log.street_code == TWILIGHT
        self.twilight_doctor_expected = True
        self.disordered = {index for index, reason in log.diagnostics if reason == "timestamp_out_of_order"}
        self.role_counts = _standard_roles(log)
        self.counts_reliable = self.role_counts is not None
        self.roles = {}
        self.immune_since = immune_since or {}
        self.last_chat = {}
        self.duration = DEFAULT_TURN_SECONDS
        self.day = None
        self.had_day = False
        self.entered_night = False
        self.auto_night = False
        self.day_omon_at = None
        self.window = None
        self.departed = ""
        self.boundary = None
        self.departure = None

    @property
    def boss_count(self):
        if self.role_counts is not None:
            return self.role_counts.get("boss", 0)
        if self.no_standard_boss:
            return 0
        if self.standard_boss:
            return 0 if self.departed else 1
        return None

    def _remember_role(self, name, role):
        if not name or not role or name not in self.alive:
            return
        self.roles[name] = role
        if self.window is not None and role not in self.window.role_changes:
            self.window.roles.setdefault(name, role)
            if self.window.roles[name] in IMMUNE_ROLES:
                self.window.eligible.discard(name)

    def _change_role(self, old, new):
        known = [name for name in self.alive if self.roles.get(name) == old]
        if self.role_counts is not None:
            count = self.role_counts.get(old, 0)
            if count:
                self.role_counts[old] = count - 1
                self.role_counts[new] = self.role_counts.get(new, 0) + 1
            if count != 1:
                self.counts_reliable = False
            if count == 1 and len(known) == 1:
                self.roles[known[0]] = new
            elif known:
                for name in known:
                    self.roles.pop(name)
        if self.window is not None:
            self.window.role_changes.update((old, new))

    def _open_boss(self, event):
        self.boundary = self.view()
        self.no_standard_boss = False
        roles = {name: self.roles[name] for name in self.alive & self.roles.keys()}
        allowed = self.alive - {name for name, role in roles.items() if role in IMMUNE_ROLES}
        allowed.difference_update(name for name, since in self.immune_since.items() if since < event.index)
        no_child_target = self.counts_reliable and self.role_counts.get("child", 0) == 0
        self.window = _FreezeWindow(
            event, allowed, roles, self.boss_count, no_child_target, unreliable=event.index in self.disordered,
        )
        self.departed = ""

    def _close_boss(self, event, *, interrupted=False):
        window = self.window
        window.ended = True
        window.transition = event
        window.interrupted |= interrupted
        if not window.targets:
            window.evidence_after = event.at if event.clock else None
        if window.opening.clock and event.clock and not (window.interrupted or window.unreliable):
            window.elapsed = event.at - window.opening.at

    def _record_freeze(self, event):
        window = self.window
        if window is None or not window.accepts_boss_action(event):
            self._open_boss(event)
            self.window.ended = True
        window = self.window
        self._remember_role(event.actor, "boss")
        if event.target in event.unresolved or event.target not in self.alive:
            window.unresolved_target = True
            return
        window.targets[event.actor] = event.target
        if window.evidence_after is None:
            window.evidence_after = event.at

    def day_may_close_early(self):
        """Whether the votes or an unresolved electorate could explain the warning."""
        day = self.day
        if not (
            day and day.close_at is not None and not day.ambiguous and self.roster_reliable
            and (self.plurality or self.twilight)
        ):
            return True
        remaining = day.players - day.actions.keys()
        unavailable = 0
        window = self.window
        if window is not None and not window.released:
            if not window.boss_count:
                return True
            recorded = set(window.targets.values())
            if recorded & day.actions.keys():
                return True
            unresolved = window.boss_count - len(window.targets)
            if window.failed and window.boss_count == 1 and not window.unresolved_target:
                unresolved = 0
            candidates = remaining
            if not (window.unreliable or window.unresolved_target):
                candidates = remaining & window.candidates(before=day.close_at)
            unavailable = len(remaining & recorded) + min(max(0, unresolved), len(candidates - recorded))
        return day.could_close(day.tally, len(remaining) - unavailable, twilight=self.twilight)

    def _day_for_vote_inference(self):
        day, window = self.day, self.window
        if (
            day and not (day.ambiguous or day.electorate_changed) and day.opening.clock
            and window and window.ended and window.boss_count == 1
            and not (window.released or window.interrupted or window.unreliable)
            and self.reliable and self.roster_reliable and (self.plurality or self.twilight)
        ):
            return day

    def _vote_exclusions(self, window):
        day = self._day_for_vote_inference()
        if day and day.stayed_open:
            return window.vote_excluded | (day.players - day.actions.keys())
        return window.vote_excluded

    def _finish_day(self, event):
        day = self._day_for_vote_inference()
        self.day = None
        if day is None:
            return
        window = self.window
        if day.stayed_open:
            window.vote_excluded.update(day.players - day.actions.keys())
        opened_at = day.opening.at
        if not day.actions or day.close_at is None:
            return
        if not event.clock or event.at <= day.close_at or event.index in self.disordered:
            return
        if event.kind in {"day_omon", "auto_omon", "automatic_jail", "auto_night", "end", "acquittal"}:
            return
        timeout_at = opened_at + self.duration - DAY_TIMEOUT_MARGIN
        # The public clock can show a full timeout a second before this boundary.
        if opened_at <= day.close_at < timeout_at - 1:
            if window.doctor_may_be_inactive:
                # Twilight can keep a previously omitted doctor out of the electorate.
                return
            last_action = max(action.at for action in day.actions.values())
            # A vote recorded in a later second can clear its author but
            # cannot establish why the earlier warning was issued.
            if not 0 <= day.close_at - last_action <= DAY_ACTION_MARGIN:
                return
            targets = day.closing_hypotheses(window, twilight=self.twilight)
            if targets:
                window.vote_targets = targets if window.vote_targets is None else window.vote_targets & targets
        elif timeout_at <= day.close_at <= opened_at + self.duration + DAY_TIMEOUT_MARGIN:
            cutoff = timeout_at - DAY_CLOSURE_GRACE
            earlier = {name for name, action in day.actions.items() if action.at <= cutoff}
            # A full timeout contradicts a freeze only when every other player
            # had already acted. A projected majority can still run to time.
            missing = day.players - earlier
            if earlier and len(missing) == 1:
                window.vote_excluded.update(missing & window.eligible)

    def _observe_votes(self, event):
        day = self.day
        if day is None:
            return
        if event.index in self.disordered:
            day.ambiguous = True
        if event.kind == "close" and not day.close_seen:
            day.close_seen = True
            day.close_at = event.at
        elif event.kind in {"vote", "day_hit"}:
            expected = "day_hit" if self.twilight else "vote"
            if (
                event.kind != expected or event.unresolved or event.actor == event.target or not event.clock
                or event.actor not in day.players or event.target not in day.players
            ):
                day.ambiguous = True
            else:
                day.record_action(event, twilight=self.twilight)
        elif event.kind in REMOVALS and event.effective and (event.unresolved or event.target in day.players):
            if day.close_at is not None and event.clock and event.at > day.close_at:
                return
            if (
                event.kind in {"exit", "timeout"} and event.clock and not event.unresolved
                and event.target not in day.actions and all(vote.target != event.target for vote in day.actions.values())
            ):
                day.players.remove(event.target)
                day.electorate_changed = True
            else:
                day.ambiguous = True
        elif event.kind in {"thaw", "unknown_system", "unknown_row"}:
            day.ambiguous = True

    def _infer_roles(self, event):
        window = self.window
        announced = set(event.roles)
        main = event.reason == "night" and bool(announced) and announced <= MAIN_NIGHT_ROLES
        same_night = window is not None and event.turn == window.opening.turn and event.index > window.opening.index
        doctor_expected = self.twilight_doctor_expected
        if self.twilight and main and not (same_night and window.main_seen):
            # A living Twilight doctor can stay off subsequent announcements
            # after an earlier night that omitted the doctor.
            self.twilight_doctor_expected = "doctor" in announced
        if not (
            window and window.ended and window.boss_count == 1 and self.reliable and self.counts_reliable
            and not (window.interrupted or window.unreliable or window.released or self.auto_night or self.departed)
        ):
            return
        if self.had_day and not self.entered_night:
            if event.reason == "commissioner":
                self._record_role_announcement(window, event, {"commissioner"}, announced)
            elif event.reason in {"boss", "yakuza", "night"}:
                self._record_role_announcement(window, event, {"commissioner"}, set())
        if not same_night or window.main_seen:
            return
        if event.reason == "yakuza":
            window.yakuza_seen = True
            if not announced <= YAKUZA_ROLES:
                return
            expected = YAKUZA_ROLES
        elif main:
            window.main_seen = True
            window.doctor_may_be_inactive = (
                self.twilight and not doctor_expected and "doctor" not in announced and self.role_counts.get("doctor") == 1
            )
            expected = NIGHT_ROLES if doctor_expected else NIGHT_ROLES - {"doctor"}
            if not window.yakuza_seen and sum(self.role_counts.get(role, 0) for role in YAKUZA_ROLES) == 1:
                expected = expected | YAKUZA_ROLES
        else:
            return
        self._record_role_announcement(window, event, expected | (announced & NIGHT_ROLES), announced)

    def _record_role_announcement(self, window, event, expected, announced):
        for role in expected - window.role_changes:
            if self.role_counts.get(role) != 1:
                continue
            if role in announced:
                window.listed_roles[role] = event.index
            else:
                window.missing_roles.add(role)

    def _remove(self, event):
        if event.unresolved or not event.effective or event.target not in self.alive:
            if event.unresolved and event.effective:
                self.roster_reliable = False
                self.counts_reliable = False
                if self.window is not None:
                    self.window.unreliable = True
            return
        target = event.target
        role = event.role or self.roles.get(target, "")
        self._remember_role(target, role)
        last_boss = role == "boss" and self.boss_count == 1
        if last_boss and event.kind in JAIL_EVENTS:
            self._finish_day(event)
        self.alive.remove(target)
        if self.role_counts is not None and role in self.role_counts:
            self.role_counts[role] = max(0, self.role_counts[role] - 1)
        elif not role:
            self.counts_reliable = False
        if self.window is not None:
            self.window.eliminated[target] = event
            if not self.window.ended and not self.window.targets:
                self.window.interrupted = True
        if not last_boss:
            if role == "boss" and self.window is not None:
                self.window.targets.pop(target, None)
            return
        departed = {"death": "dead", "timeout": "timeout", "exit": "left"}.get(event.kind, "jailed")
        if event.kind == "jail" and event.reason != "reputation" and event.at is not None and event.at == self.day_omon_at:
            self.departed = departed
            return
        at_night_death = event.kind == "death" and self.entered_night
        assessment = self.assessment(before=event.at)
        before_departure = self._action_status(assessment) if self.window is not None else ""
        self.departed = departed
        released = bool(assessment.confirmed or (assessment.has_freeze and not assessment.eliminated))
        self.departure = FreezeView(
            departed, assessment, at_night_death, released, departure_snapshot=True, before_departure=before_departure,
        )
        self.window = None

    def consume(self, event):
        kind = event.kind
        self.boundary = self.departure = None
        if kind == "turn" and not event.effective:
            return
        if self.window is not None and event.index in self.disordered:
            self.window.unreliable = True
        if kind == "turn":
            day_already_open = self.day is not None and event.phase == "day" and event.index == self.day.opening.index + 1
            if not day_already_open:
                self._finish_day(event)
            if self.window is not None and not self.window.ended:
                self._close_boss(event, interrupted=True)
            self.had_day = day_already_open
            self.entered_night = self.auto_night = False
            self.day_omon_at = None
        elif kind == "roles":
            self.role_counts = dict(event.role_counts)
            self.counts_reliable = True
        elif kind == "duration":
            self.duration = event.value

        if kind == "phase" and event.reason == "day":
            self._finish_day(event)
            if self.window is not None and not self.window.ended:
                self._close_boss(event, interrupted=True)
            self.had_day = True
            self.day = _VoteDay(event, self.alive.copy())
        elif kind == "phase" and event.reason != "prepare" or kind == "auto_night":
            self._finish_day(event)
            opening = kind == "phase" and "boss" in event.roles
            if self.window is not None and not self.window.ended and not opening:
                self._close_boss(event, interrupted=kind == "auto_night")
            if kind == "auto_night":
                self.auto_night = True
            else:
                self._infer_roles(event)
            self.entered_night = True
            if opening:
                self._open_boss(event)
        elif kind == "freeze":
            self.entered_night = True
            self._record_freeze(event)
        elif kind == "freeze_failed" and self.window is not None and self.window.accepts_boss_action(event):
            self.window.failed = True
            if not event.unresolved:
                self._remember_role(event.actor, "boss")
        elif kind == "thaw" and not event.unresolved and self.window is not None:
            window = self.window
            if window.ended and window.boss_count == 1 and event.target in window.eligible:
                window.released = True
            window.eligible.discard(event.target)
            window.targets = {boss: name for boss, name in window.targets.items() if name != event.target}
            window.missing_roles.clear()
            window.vote_targets = None
            window.vote_excluded.clear()
        elif kind == "end" or (kind != "close" and is_day_end(event)):
            self._finish_day(event)
            if kind == "day_omon":
                self.day_omon_at = event.at
            if kind == "end" and self.window is not None and not self.window.ended:
                self._close_boss(event, interrupted=True)
        elif event.phase == "day":
            self.had_day = True

        window = self.window
        if kind in {"check", "heal", "guard", "lawyer", "hooligan", "night_hit", "attack"} and not event.unresolved:
            # Mafia and yakuza attacks identify a faction, which can contain several distinct roles.
            if event.role not in {"mafia", "yakuza"}:
                self._remember_role(event.actor, event.role)
            if self.twilight and kind == "heal" and event.actor in self.alive:
                self.twilight_doctor_expected = True
        if kind == "chat" and event.actor in self.alive and event.clock:
            self.last_chat[event.actor] = event.clock
        if (
            window and kind in PRESENCE_ACTIONS and event.actor in self.alive
            and event.index not in self.disordered and window.contains_activity(event)
        ):
            # A resolved sender can act even if the log names an unknown recipient.
            window.presence.setdefault(event.actor, event.at)
        self._observe_votes(event)
        if kind in REMOVALS:
            self._remove(event)
        elif kind == "role_change":
            self._change_role(event.role, event.reason)
        elif kind in {"unknown_system", "unknown_row"}:
            if self.window is not None:
                self.window.unreliable = True
            self.counts_reliable = False

    def _hypotheses(self, window, before):
        confirmed = dict.fromkeys(window.targets.values(), "recorded boss action")
        if not window.ended and not (confirmed or window.unresolved_target):
            return confirmed, set(), "", True, False
        if len(window.targets) >= (window.boss_count or float("inf")):
            role = window.roles.get(next(iter(confirmed)), "") if len(confirmed) == 1 else ""
            if len(confirmed) == 1 and not role and len(window.missing_roles) == 1 and not window.unreliable:
                role = next(iter(window.missing_roles))
            return confirmed, set(), role, False, False
        if window.ended and window.boss_count == 1 and window.failed and not window.unresolved_target:
            return confirmed, set(), "", True, True

        candidates = window.candidates(before) - confirmed.keys()
        trustworthy = self.reliable and window.ended and not (
            window.unreliable or window.interrupted or window.opening.at is None or window.evidence_after is None
        )
        proof = None
        role = ""
        conflict = len(window.missing_roles) > 1
        if trustworthy and not conflict and not confirmed and window.boss_count == 1:
            remaining = candidates - self._vote_exclusions(window)
            if window.missing_roles:
                role = next(iter(window.missing_roles))
                known = {name for name, value in window.roles.items() if value == role} & window.eligible
                proof = known or window.eligible - window.roles.keys()
            if window.vote_targets is not None:
                proof = window.vote_targets if proof is None else proof & window.vote_targets
            reason = "missing role phase" if role else "early vote closure"
            # Standard games announce an unsuccessful attempt on the boss's child publicly.
            if proof is None and candidates and window.early and (self.standard_boss or window.no_child_target):
                proof = candidates
                reason = "early boss closure"
            if proof is not None:
                feasible = proof & remaining
                if feasible:
                    if window.unresolved_target:
                        return confirmed, set(), role, False, False
                    if len(feasible) == 1:
                        name = next(iter(feasible))
                        confirmed[name] = reason
                        return confirmed, set(), role or window.roles.get(name, ""), False, False
                    return confirmed, feasible, role, False, False
                conflict = True
            else:
                candidates = remaining
        if window.unresolved_target and window.boss_count == 1:
            return confirmed, set(), "", False, False
        no_freeze = trustworthy and not (confirmed or candidates or conflict or window.unresolved_target or self.departed)
        return confirmed, candidates, "", not confirmed, no_freeze

    def assessment(self, *, before=None):
        window = self.window
        if window is None or window.released:
            return EMPTY_ASSESSMENT
        confirmed, candidates, role, absence, no_freeze = self._hypotheses(window, before)
        dead = window.eliminated
        exact = tuple(
            FrozenPlayer(name, confirmed[name], self.last_chat.get(name, ""), True)
            for name in self.order if name in confirmed and name not in dead
        )
        possible = tuple(
            FrozenPlayer(name, "no public action in freeze window", self.last_chat.get(name, ""))
            for name in self.order if name in candidates and name not in dead
        )
        # A silent departure remains a hypothesis, even if the UI no longer shows the player as active.
        eliminated = tuple(
            FrozenPlayer(name, dead[name].kind, self.last_chat.get(name, ""), name in confirmed)
            for name in self.order if name in dead and (name in confirmed or name in candidates)
        )
        return FreezeAssessment(exact, possible, eliminated, absence, role, no_freeze)

    def _action_status(self, assessment):
        window = self.window
        if window and window.released:
            status = "released"
        elif window and not window.ended:
            status = "boss_turn"
        elif window and window.failed and assessment.no_freeze:
            status = "failed"
        elif window and window.unresolved_target and not (assessment.confirmed or any(p.confirmed for p in assessment.eliminated)):
            status = "unmatched_target"
        elif assessment.has_freeze:
            status = "acted"
        elif window is None and (self.no_standard_boss or self.counts_reliable and self.boss_count == 0):
            status = "no_boss"
        elif not self.reliable:
            status = "incomplete"
        elif window is None:
            status = "waiting"
        elif window and not assessment.no_freeze:
            if not (window.unreliable or window.interrupted or window.unresolved_target):
                if window.early:
                    return "acted"
                if window.elapsed is not None and BOSS_TIMEOUT_START <= window.elapsed <= BOSS_TIMEOUT_END:
                    return "uncertain"
            status = "unknown"
        elif self._vote_exclusions(window) & window.candidates():
            status = "no_freeze_by_votes"
        else:
            status = "idle"
        return status

    def view(self):
        assessment = self.assessment()
        if self.departed:
            before_departure = self._action_status(assessment) if self.window is not None else ""
            return FreezeView(self.departed, assessment, before_departure=before_departure)
        return FreezeView(self._action_status(assessment), assessment)


class _FreezeHistory:
    def __init__(self):
        self.turns = []
        self.number = 0
        self.kind = ""
        self.continued = False
        self.sealed = None
        self.day_departure = None
        self.night_departure = None
        self.night_boss = False
        self.night_release = False

    def _current(self, tracker):
        return self.sealed or self.day_departure or tracker.view()

    def _entry(self, current):
        if self.continued and self.turns and self.turns[-1].kind == "day" and self.turns[-1].last + 1 == self.number:
            return replace(self.turns[-1], last=self.number, view=current), True
        return FreezeTurn(self.number, self.number, self.kind or "day", current), False

    def consume(self, event, tracker):
        if event.kind == "turn" and not event.effective:
            return
        if event.kind == "turn":
            if self.number:
                entry, merged = self._entry(self._current(tracker))
                if merged:
                    self.turns[-1] = entry
                else:
                    self.turns.append(entry)
            self.number = event.value
            self.kind = ""
            self.continued = False
            self.sealed = None
            self.day_departure, self.night_departure = self.night_departure, None
            self.night_boss = self.night_release = False
        tracker.consume(event)
        if not self.kind and self.number:
            if event.kind == "auto_night":
                self.kind = "auto_night"
            elif event.phase == "day":
                self.kind = "day"
            elif tracker.boundary is not None:
                self.kind = "day"
        if self.kind == "day" and event.kind == "phase" and event.reason == "day":
            self.continued |= event.text.casefold().startswith("честные продолжают поиск")
        if tracker.boundary is not None and self.sealed is None:
            self.sealed = self.day_departure or tracker.boundary
        if tracker.departure is not None:
            if self.night_boss or tracker.auto_night:
                self.night_release = True
                self.night_departure = tracker.departure
                if tracker.auto_night and self.sealed is None:
                    self.sealed = tracker.departure
            else:
                self.day_departure = tracker.departure
        if event.kind == "freeze" or event.kind == "phase" and "boss" in event.roles:
            self.night_boss = True

    def timeline(self, log, tracker):
        live = tracker.view()
        current = self._current(tracker) if self.number else live
        turns = tuple(self.turns)
        if self.number:
            entry, merged = self._entry(current)
            turns = (*(turns[:-1] if merged else turns), entry)
        night_status = ""
        upcoming = None
        if self.night_boss or self.night_release:
            next_view = self.night_departure or live
            night_status = "new_freeze" if next_view.status == "acted" and next_view.assessment.has_freeze else next_view.status
            if night_status != "boss_turn" and self.number:
                if log.is_over:
                    turns = (*turns, FreezeTurn(self.number, self.number, "night_result", next_view))
                else:
                    upcoming = FreezeTurn(self.number + 1, self.number + 1, "day", next_view)
        return FreezeTimeline(
            log.game_id, log.players, turns, current, night_status if not log.is_over else "", live.assessment, log.is_over, upcoming,
        )


def _revealed_immunity(events):
    """Use later role revelations to eliminate impossible targets from earlier windows."""
    promotions = {}
    immune_since = {}
    for event in events:
        if event.kind == "role_change":
            promotions[event.reason] = event.index
        elif event.kind in REMOVALS and event.effective and not event.unresolved and event.role in IMMUNE_ROLES:
            # A newly recruited mafioso may have been eligible before recruitment.
            since = promotions.get(event.role, -1)
            immune_since.setdefault(event.target, since)
    return immune_since


def analyze_freeze(log, end=None, *, public_only=False):
    events = tuple(event for event in log.events[:end] if not public_only or not event.night_detail)
    tracker = FreezeTracker(log, immune_since=_revealed_immunity(events))
    for event in events:
        tracker.consume(event)
    return tracker.assessment()


def build_freeze_timeline(log, *, public_only=False):
    events = tuple(event for event in log.events if not public_only or not event.night_detail)
    tracker = FreezeTracker(log, immune_since=_revealed_immunity(events))
    history = _FreezeHistory()
    for event in events:
        history.consume(event, tracker)
    return history.timeline(log, tracker)
