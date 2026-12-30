from dataclasses import dataclass

from .critical_monitor import CriticalInfoMonitor
from .critical_phrases import PhraseDetector, important_rows
from .calc import DEPARTURES, calculate_day_lives
from .freeze import EMPTY_ASSESSMENT, build_freeze_timeline, can_have_boss
from .log_parser import clean
from .parties import CATALOGUE_INTERVAL, TWILIGHT, CurrentParty
from .role_marks import MARK_FACTIONS, log_mark_factions


ACTIVE_STATUSES = {"alive", "pending_jail"}


@dataclass(frozen=True)
class LogMessage:
    clock: str
    kind: str
    text: str
    actor: str = ""
    target: str = ""
    value: int | None = None
    important: bool = False


@dataclass(frozen=True)
class LogRosterPlayer:
    name: str
    status: str
    hp: int | None
    role: str
    freeze: str


@dataclass(frozen=True)
class LiveLog:
    street: str
    street_code: str
    state: str
    messages: tuple[LogMessage, ...]
    players: tuple[LogRosterPlayer, ...]
    show_freeze_option: bool
    unmatched_damage: bool
    unique_freeze: str = ""
    mark_options: tuple[str, ...] = MARK_FACTIONS

    @property
    def is_over(self):
        return self.state in {"finished", "stopped"}

    @property
    def roster_key(self):
        return self.players, self.street_code, self.is_over, self.show_freeze_option, self.unmatched_damage, self.unique_freeze, self.mark_options


@dataclass(frozen=True)
class LiveLogRequest:
    generation: int
    manual_id: str = ""


@dataclass(frozen=True)
class LiveLogView:
    parties: tuple[CurrentParty, ...]
    game_id: str = ""
    log: LiveLog | None = None
    status: str = "empty"
    catalogue_stale: bool = False


def build_live_log(log, timeline=None, *, monitor=None):
    important = important_rows(log, monitor)
    messages = tuple(
        LogMessage(event.clock, event.kind, event.text, event.actor, event.target, event.value, event.index in important)
        for event in log.events if log.is_over or not event.night_detail
    )
    pictures = {player.name.casefold(): player for player in log.picture_players}
    roster = {name.casefold(): name for name in log.players}
    for key, player in pictures.items():
        roster.setdefault(key, player.name)
    departures = {}
    for event in log.events:
        if event.effective and event.target and event.kind in DEPARTURES:
            departures.setdefault(event.target.casefold(), event)

    lives = {player.name.casefold(): player for player in calculate_day_lives(log)}
    boss = can_have_boss(log)
    if boss is not False and timeline is None:
        timeline = build_freeze_timeline(log, public_only=not log.is_over)
    assessment = timeline.assessment if boss is not False else EMPTY_ASSESSMENT
    confirmed = {p.name.casefold() for p in assessment.confirmed}
    possible = {p.name.casefold() for p in assessment.possible}
    confirmed_departures = {p.name.casefold() for p in assessment.eliminated if p.confirmed}
    possible_deaths = {p.name.casefold() for p in assessment.eliminated if not p.confirmed and p.reason == "death"}

    players = []
    for key, name in roster.items():
        picture = pictures.get(key)
        life = lives.get(key)
        departure = departures.get(key)
        status = (picture.status if picture else "") or "alive"
        role = picture.role if picture and (log.is_over or status not in ACTIVE_STATUSES) else ""
        if departure:
            status = DEPARTURES[departure.kind]
            role = departure.role or role
        elif status == "alive" and life:
            status = life.status
        hp = life.hp if life and status in ACTIVE_STATUSES else None
        if life and life.role and (log.is_over or status not in ACTIVE_STATUSES):
            role = life.role
        active = not log.is_over and status in ACTIVE_STATUSES
        if key in confirmed_departures or active and key in confirmed:
            freeze = "confirmed"
        elif not log.is_over and (key in possible_deaths or active and key in possible):
            freeze = "possible"
        else:
            freeze = "unknown" if active and boss is not False else "clear"
        players.append(LogRosterPlayer(name, status, hp, role, freeze))

    show_freeze = boss is True or any(player.freeze in {"confirmed", "possible"} for player in players)
    return LiveLog(
        log.street, log.street_code, log.state, messages, tuple(players), show_freeze,
        log.street_code == TWILIGHT and any(
            event.kind == "day_hit" and event.target in event.unresolved for event in log.events
        ),
        assessment.unique_target,
        log_mark_factions(log),
    )


def _archived(log):
    return log is not None and log.is_over and log.complete and log.ended_at is not None


class LiveLogMonitor:
    def __init__(self, client):
        self.client = client
        self._catalogue = ()
        self._catalogue_at = 0
        self._catalogue_stale = False
        self._nickname = ""
        self._identity_at = 0
        self._ended = set()
        self._request = None
        self._selected = ""
        self._clear_log()

    def _clear_log(self):
        self._phrases = CriticalInfoMonitor(PhraseDetector)
        self._source = self._log = None
        self._log_at = 0
        self._advance_at = float("inf")
        self._failures = 0
        self._status = "loading"

    def _accept_log(self, log, timeline, now):
        if self._source and (self._source.is_over and not log.is_over or self._source.complete and not log.complete):
            self._status = "stale"
            return
        if self._source is not log:
            self._source = log
            self._log = build_live_log(log, timeline, monitor=self._phrases)
        self._failures = 0
        if _archived(log):
            self._advance_at = now + 3
        if log.is_over and not _archived(log):
            self._status = "finalizing"
        else:
            self._status = "ready" if log.complete else "loading"

    def _refresh_log(self, now):
        result = self.client.fetch_log_state(self._selected)
        delay = 1
        if result["ok"] and result["log"].game_id == self._selected and not getattr(result.get("receipt"), "cached", False):
            self._accept_log(result["log"], result.get("freeze_timeline"), now)
        elif result.get("http_status") in (404, 410) and self._source is None:
            self._status = "not_found"
            delay = 6
        else:
            self._failures = min(self._failures + 1, 4)
            self._status = "stale" if self._source is not None else "unavailable"
            delay = min(12, 2 ** self._failures)
        self._log_at = now + max(delay, result.get("retry_after", 0))

    def _auto_select(self, parties, own_id, recent_own_id, resume_auto, now):
        # Presence can announce a new game before the public catalogue lists it.
        listed = {party.game_id for party in parties}
        if own_id and own_id not in listed and own_id not in self._ended:
            return own_id

        # The catalogue is ordered by start time, then game ID, newest first.
        # An older game can still be active on the authenticated street.
        nickname = clean(self._nickname).casefold()
        for party in parties:
            if party.game_id in (own_id, recent_own_id) or nickname in party.names:
                return party.game_id

        selected = "" if resume_auto else self._selected
        may_advance = self._status == "not_found" or self._failures >= 3 or now >= self._advance_at
        if parties and (not selected or selected not in listed and not self._catalogue_stale and may_advance):
            return parties[0].game_id
        return selected

    def poll(self, request, presence, recent_own_id, finals, now, *, still_open):
        resume_auto = self._request is not None and self._request.manual_id and not request.manual_id
        if request is not self._request:
            self._request = request
            self._log_at = 0
            self._catalogue_at = 0

        if now >= self._catalogue_at:
            result = self.client.fetch_current_parties()
            parties = result.get("all_parties", result.get("parties"))
            self._catalogue_stale = not result["ok"] or parties is None
            if not self._catalogue_stale:
                self._catalogue = parties
            self._catalogue_at = now + max(CATALOGUE_INTERVAL, result.get("retry_after", 0))
        if not still_open():
            return None

        if nickname := presence.get("nickname"):
            self._nickname = nickname
        elif not request.manual_id and self._catalogue and now >= self._identity_at:
            identity = self.client.fetch_display_name()
            if identity["ok"]:
                self._nickname = identity["nickname"]
            self._identity_at = now + max(CATALOGUE_INTERVAL, identity.get("retry_after", 0))
            if not still_open():
                return None

        own_id = presence.get("party_id") or ""
        self._ended.intersection_update({p.game_id for p in self._catalogue} | {own_id})
        if self._log and self._log.is_over:
            self._ended.add(self._selected)
        self._ended.update(game_id for game_id, (log, _) in finals.items() if _archived(log))
        parties = tuple(
            party for party in self._catalogue
            if party.game_id not in self._ended
        )
        selected = request.manual_id or self._auto_select(parties, own_id, recent_own_id, resume_auto, now)
        if selected != self._selected:
            self._selected = selected
            self._clear_log()

        if not selected:
            return LiveLogView(parties, catalogue_stale=self._catalogue_stale)
        if not _archived(self._source):
            final, timeline = finals.get(selected, (None, None))
            if _archived(final):
                self._accept_log(final, timeline, now)
            elif now >= self._log_at:
                self._refresh_log(now)
        return LiveLogView(parties, selected, self._log, self._status, self._catalogue_stale)
