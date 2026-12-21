from dataclasses import dataclass
from datetime import datetime

from .log_parser import STREETS, clean


TWILIGHT = "ul3"
CATALOGUE_INTERVAL = 1


@dataclass(frozen=True)
class CurrentParty:
    game_id: str
    started_at: datetime
    names: frozenset[str]
    vip: bool = False
    street_code: str = TWILIGHT


def _read_party(game):
    game_id, start, users = game.get("id"), game.get("start"), game.get("users")
    if isinstance(game_id, str) and game_id.isascii() and game_id.isdecimal() and len(game_id) <= 19:
        game_id = int(game_id)
    if type(game_id) is not int or not 0 < game_id < 10**19 or not isinstance(start, str) or not isinstance(users, list):
        raise ValueError("invalid current party")
    names = set()
    for user in users:
        if not isinstance(user, dict) or len(user) != 1:
            raise ValueError("invalid entry in the party roster")
        name = next(iter(user.values()))
        if not isinstance(name, str) or not clean(name):
            raise ValueError("invalid nickname in the party roster")
        names.add(clean(name).casefold())
    return CurrentParty(
        str(game_id), datetime.strptime(start, "%Y-%m-%d %H:%M:%S"),
        frozenset(names), game.get("vip") is True, game["ul"],
    )


def current_parties(payload, *, streets=STREETS.values()):
    if payload == {"r": "none"}:
        return ()
    if not isinstance(payload, dict) or payload.get("r") != "ok" or not isinstance(payload.get("games"), list):
        raise ValueError("unexpected current games response")
    parties = {}
    invalid = False
    for game in payload["games"]:
        if not isinstance(game, dict) or not isinstance(game.get("ul"), str):
            invalid = True
            continue
        if game["ul"] not in streets:
            continue
        try:
            party = _read_party(game)
            parties[party.game_id] = party
        except ValueError:
            invalid = True
    if invalid and not parties:
        raise ValueError("no valid entries in current games")
    return tuple(sorted(parties.values(), key=lambda party: (party.started_at, int(party.game_id)), reverse=True))
