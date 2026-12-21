"""The factions offered as personal marks, from the public party setup."""

MARK_FACTIONS = ("citizen", "mafia", "maniac", "yakuza")
ROLE_FACTIONS = {
    **dict.fromkeys(("citizen", "commissioner", "sergeant", "sheriff", "guard", "child", "doctor"), "citizen"),
    **dict.fromkeys(("mafia", "boss", "hooligan", "lawyer"), "mafia"),
    **dict.fromkeys(("yakuza", "ninja", "samurai"), "yakuza"),
    "maniac": "maniac",
}


def possible_mark_factions(street, count, announced, constructor, reliable, observed=()):
    if announced:
        factions = {ROLE_FACTIONS[role] for role, quantity in announced.items() if quantity > 0 and role in ROLE_FACTIONS}
        if not reliable or sum(announced.values()) < count:
            factions.add("citizen")
        if any(role not in ROLE_FACTIONS for role in announced):
            factions.update(MARK_FACTIONS)
    elif constructor or street not in {"ul1", "ul2", "ul3", "ul4", "ul5"}:
        factions = set(MARK_FACTIONS)
    else:
        factions = {"citizen", "mafia"}
        if street == "ul5":
            factions.add("yakuza")
        elif street in {"ul2", "ul3"} and (not reliable or count >= (12 if street == "ul2" else 9)):
            factions.add("maniac")

    # Public announcements/revealed roles also cover nonstandard historical games.
    factions.update(ROLE_FACTIONS[role] for role in observed if role in ROLE_FACTIONS)
    return tuple(faction for faction in MARK_FACTIONS if faction in factions)


def log_mark_factions(log):
    observed = {role for event in log.events if log.is_over or not event.night_detail
                for role in (event.role, *event.roles)}
    observed.update(player.role for player in log.picture_players
                    if log.is_over or player.status in {"dead", "jailed", "timeout", "left"})
    reliable = log.complete and not any(reason == "roster_disagrees_with_pictures" for _, reason in log.diagnostics)
    return possible_mark_factions(log.street_code, len(log.players), dict(log.announced_roles),
                                  log.constructor, reliable, observed)
