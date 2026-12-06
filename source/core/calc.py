from dataclasses import dataclass
from datetime import datetime

from .log_parser import STREETS, clean


TWILIGHT = "ul3"
CATALOGUE_INTERVAL = 1
DEPARTURES = {
    "jail": "jailed",
    "automatic_jail": "jailed",
    "death": "dead",
    "timeout": "timeout",
    "exit": "left",
}


@dataclass(frozen=True)
class CalcParty:
    game_id: str
    started_at: datetime
    names: frozenset[str]
    vip: bool = False


@dataclass(frozen=True)
class CalcPlayer:
    name: str
    hp: int | None
    status: str = "alive"
    role: str = ""


@dataclass(frozen=True)
class CalcView:
    parties: tuple[CalcParty, ...]
    game_id: str
    players: tuple[CalcPlayer, ...]
    status: str
    catalogue_stale: bool = False
    unmatched_damage: bool = False


def current_twilight_parties(payload):
    if payload == {"r": "none"}:
        return ()
    if not isinstance(payload, dict) or payload.get("r") != "ok" or not isinstance(payload.get("games"), list):
        raise ValueError("unexpected current games response")
    parties = {}
    for game in payload["games"]:
        if not isinstance(game, dict) or not isinstance(game.get("ul"), str):
            raise ValueError("invalid entry in current games")
        if game["ul"] != TWILIGHT:
            continue
        game_id, start, users = game.get("id"), game.get("start"), game.get("users")
        if type(game_id) is not int or game_id <= 0 or not isinstance(start, str) or not isinstance(users, list):
            raise ValueError("invalid Twilight party")
        names = set()
        for user in users:
            if not isinstance(user, dict) or len(user) != 1:
                raise ValueError("invalid entry in Twilight roster")
            name = next(iter(user.values()))
            if not isinstance(name, str) or not clean(name):
                raise ValueError("invalid nickname in Twilight roster")
            names.add(clean(name).casefold())
        started_at = datetime.strptime(start, "%Y-%m-%d %H:%M:%S")
        parties[game_id] = CalcParty(str(game_id), started_at, frozenset(names), game.get("vip") is True)
    return tuple(sorted(parties.values(), key=lambda party: (party.started_at, int(party.game_id)), reverse=True))


def select_calc_party(parties, own_party, nickname, manual_id=""):
    if manual_id or own_party:
        return manual_id or own_party
    nick = clean(nickname).casefold()
    matched = next((party for party in parties if nick in party.names), None)
    if matched is not None:
        return matched.game_id
    return parties[0].game_id if parties else ""


def starting_day_hp(log):
    size = len(log.players)
    if not log.complete or log.constructor or not 6 <= size <= 22:
        return None
    if size <= 8:
        return 20
    return 25 if size <= 11 else 30


def calculate_day_lives(log, nickname=""):
    if log.street_code != TWILIGHT:
        return ()
    hp = dict.fromkeys(log.players, starting_day_hp(log))
    departed = {}
    for event in log.events:
        target = event.target
        if target not in hp:
            continue
        if event.kind in DEPARTURES:
            status, role = departed.get(target, (DEPARTURES[event.kind], ""))
            departed[target] = status, role or event.role
        elif target not in departed and event.kind == "day_hit" and event.value is not None and hp[target] is not None:
            hp[target] = max(0, hp[target] - abs(event.value))

    pictures = {player.name.casefold(): player for player in log.picture_players}
    own_name = clean(nickname).casefold()
    players = []
    own_row = None
    for name, remaining in hp.items():
        picture = pictures.get(name.casefold())
        status, role = departed.get(name, ("alive", ""))
        if picture is not None:
            if status == "alive" and picture.status in DEPARTURES.values():
                status = picture.status
            if status != "alive" or log.is_over:
                role = role or picture.role
        if status != "alive":
            remaining = None
        elif remaining == 0 and not log.is_over:
            status = "pending_jail"
        row = CalcPlayer(name, remaining, status, role)
        if name.casefold() == own_name:
            own_row = row
        else:
            players.append(row)
    if own_row is not None:
        players.append(own_row)
    return tuple(players)


class CalcMonitor:
    def __init__(self, client):
        self.client = client
        self._request = None
        self._own_party = None
        self._last_own_twilight = ""
        self._catalogue = ()
        self._catalogue_at = 0
        self._catalogue_stale = False
        self._ended = {}
        self._nickname = ""
        self._identity_at = 0
        self._selected = ""
        self._log = None
        self._log_at = 0
        self._log_issue = ""
        self._stale = False
        self._last_final = None
        self._rendered_log = None
        self._rendered_nickname = None
        self._players = ()
        self._unmatched_damage = False

    @property
    def selected(self):
        return self._selected

    def _refresh_catalogue(self, now):
        result = self.client.fetch_current_parties()
        self._catalogue_at = now + max(CATALOGUE_INTERVAL, result.get("retry_after", 0))
        self._catalogue_stale = not result["ok"]
        if result["ok"]:
            self._catalogue = result["parties"]

    def _refresh_identity(self, now, own_party):
        result = self.client.fetch_display_name()
        if result["ok"]:
            self._nickname = result["nickname"]
        interval = 30 if own_party and result["ok"] else CATALOGUE_INTERVAL
        self._identity_at = now + max(interval, result.get("retry_after", 0))

    def _accept_log(self, log):
        if self._log and self._log.is_over and (not log.is_over or self._log.complete and not log.complete):
            return
        if log.street_code and log.street_code != TWILIGHT and self._log is None:
            self._log_issue = "wrong_street"
            return
        if log.street_code != TWILIGHT or (self._log and self._log.complete and not log.complete):
            self._stale = True
            return
        if log.is_over:
            self._last_final = log
            if self._log is None or not self._log.is_over:
                self._ended[log.game_id] = None
                if len(self._ended) > 128:
                    del self._ended[next(iter(self._ended))]
                self._catalogue_at = 0
        self._log = log
        self._log_issue = ""
        self._stale = False

    def _refresh_log(self, now, *, manual):
        had_result = self._log is not None and self._log.is_over and self._log.complete
        result = self.client.fetch_log_state(self._selected)
        if result["ok"] and result["log"].game_id == self._selected:
            self._accept_log(result["log"])
        elif self._log is None and result.get("http_status") in (404, 410):
            self._log_issue = "not_found"
        elif not had_result:
            self._stale = True
        if self._log_issue:
            self._log_at = float("inf") if manual else now + CATALOGUE_INTERVAL
        elif self._stale:
            self._log_at = now + max(0.5, result.get("retry_after", 0))
        elif self._log.is_over and self._log.complete:
            self._log_at = float("inf") if had_result else now + 1
        elif self._log.is_over:
            self._log_at = now + 1
        else:
            self._log_at = 0

    def poll(self, request, presence, finished_log, now, *, still_open=lambda: True):
        _, manual_id = request
        own_id = presence.get("party_id", "")
        own_log = presence.get("log")
        if request != self._request and self._log_issue:
            self._log_issue = ""
            self._log_at = 0
        if request != self._request or own_id != self._own_party:
            self._request, self._own_party = request, own_id
            self._catalogue_at = self._identity_at = 0
        if finished_log is not None and finished_log.game_id == self._selected and finished_log is not self._log:
            self._accept_log(finished_log)
            if finished_log.complete:
                self._log_at = float("inf")
        if now >= self._catalogue_at:
            self._refresh_catalogue(now)
        if not still_open():
            return None
        if now >= self._identity_at:
            self._refresh_identity(now, own_id)
        if not still_open():
            return None
        parties = tuple(party for party in self._catalogue if party.game_id not in self._ended)
        listed = any(party.game_id == own_id for party in parties)
        if own_log is not None and own_log.game_id == own_id:
            own_twilight = own_id if own_log.street_code == TWILIGHT and not own_log.is_over else ""
        else:
            location = clean(presence.get("location", "")).split(" (")[-1].removesuffix(")").casefold()
            own_twilight = own_id if listed or STREETS.get(location) == TWILIGHT else ""
        if own_twilight in self._ended:
            own_twilight = ""
        if own_twilight:
            self._last_own_twilight = own_twilight
        # After leaving, keep the old Twilight view as long as it remains available to watch.
        watched = self._last_own_twilight if any(party.game_id == self._last_own_twilight for party in parties) else ""
        selected = select_calc_party(parties, own_twilight or watched, self._nickname, manual_id)
        if selected != self._selected:
            self._selected = selected
            self._log = self._last_final if self._last_final and self._last_final.game_id == selected else None
            self._log_at = 0
            self._log_issue = ""
            self._stale = False
        if finished_log is not None and selected and finished_log.game_id == selected and finished_log is not self._log:
            self._accept_log(finished_log)
            if finished_log.complete:
                self._log_at = float("inf")
        if selected and selected == own_id:
            if own_log is not None and own_log.game_id == selected:
                self._accept_log(own_log)
            if self._log is None or not self._log.is_over or not self._log.complete:
                self._stale |= presence.get("stale", False)
        elif selected and now >= self._log_at:
            self._refresh_log(now, manual=bool(manual_id))

        if self._rendered_log is not self._log or self._rendered_nickname != self._nickname:
            self._players = calculate_day_lives(self._log, self._nickname) if self._log else ()
            self._unmatched_damage = self._log is not None and any(
                event.kind == "day_hit" and event.target in event.unresolved for event in self._log.events
            )
            self._rendered_log, self._rendered_nickname = self._log, self._nickname
        if self._log_issue:
            status = self._log_issue
        elif self._stale:
            status = "stale" if self._log else "unavailable"
        elif self._log and not self._log.complete:
            status = f"{self._log.state}_incomplete" if self._log.is_over else "incomplete"
        elif self._log and self._log.is_over:
            status = self._log.state
        elif self._log:
            status = "ready" if starting_day_hp(self._log) is not None else "unsupported"
        else:
            status = "loading" if selected else "empty"
        return CalcView(parties, selected, self._players, status, self._catalogue_stale, self._unmatched_damage)
