from PyQt5.QtCore import QObject, pyqtSignal

from .log_parser import clean


MARK_LABELS = {
    "citizen": "Certain citizen",
    "mafia": "Certain mafia",
    "maniac": "Certain maniac",
    "yakuza": "Certain yakuza",
}
MARKS = set(MARK_LABELS)
MARK_SHORT = {"citizen": ("Civ", "Мир"), "mafia": ("Maf", "Маф"), "maniac": ("Man", "Ман"), "yakuza": ("Yak", "Як")}
ROLE_FACTIONS = {
    **dict.fromkeys(("citizen", "commissioner", "sergeant", "sheriff", "guard", "child", "doctor"), "citizen"),
    **dict.fromkeys(("mafia", "boss", "hooligan", "lawyer"), "mafia"),
    **dict.fromkeys(("yakuza", "ninja", "samurai"), "yakuza"),
    "maniac": "maniac",
}


class PlayerMarks(QObject):
    """Personal, party-specific notes; never sent to the game server."""

    changed = pyqtSignal(str)

    def __init__(self, store=None):
        super().__init__()
        self.store = store
        self._parties = {}

    def for_party(self, party_id):
        if party_id not in self._parties:
            saved = self.store.player_marks(party_id) if self.store and party_id else {}
            self._parties[party_id] = {key: value for key, value in saved.items() if isinstance(value, str) and value in MARKS}
        return self._parties[party_id]

    def set(self, party_id, nickname, mark):
        if not party_id:
            return
        key = clean(nickname).casefold()
        mark = mark if isinstance(mark, str) and mark in MARKS else ""
        marks = self.for_party(party_id)
        if mark:
            marks[key] = mark
        else:
            marks.pop(key, None)
        if self.store:
            try:
                self.store.save_player_mark(party_id, key, mark)
            except OSError:
                pass  # The note remains available in this session.
        self.changed.emit(party_id)
