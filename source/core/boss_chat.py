"""Chat plans triggered by an observed boss turn and visible police checks."""

from dataclasses import dataclass
import re

from .critical_phrases import name_key
from .finish_off import read_turn_phase
from .log_parser import role_key


MAX_MESSAGES_PER_TURN = 2
CHAT_LIMIT = 255
POLICE = frozenset({"commissioner", "sergeant"})
# The boss's child is a city role and may receive a partner whisper.
CITY_ROLES = frozenset({"citizen", "doctor", "commissioner", "sergeant", "sheriff", "guard", "child"})
ROLE_TEXT = {
    "citizen": "честный", "doctor": "врач", "commissioner": "комиссар", "sergeant": "сержант",
    "sheriff": "шериф", "guard": "телохранитель", "mafia": "мафия", "boss": "босс",
    "child": "внебрачное дитя босса", "maniac": "маньяк", "hooligan": "хулиган",
    "lawyer": "адвокат", "ninja": "ниндзя", "samurai": "самурай", "yakuza": "якудза",
}
AVAILABLE = frozenset({"alive", "frozen"})


def canonical_role(value):
    value = str(value or "").strip().casefold()
    if value in {"всб", "вдб"}:
        return "child"
    return value if value in ROLE_TEXT else role_key(value)


@dataclass(frozen=True)
class BossChatOptions:
    messages: tuple[str, ...] = ()
    send_check: bool = True
    whisper_partner: bool = True

    def __post_init__(self):
        object.__setattr__(self, "messages", tuple(str(m).strip() for m in self.messages if str(m).strip()))


@dataclass(frozen=True)
class ChatAction:
    turn: tuple
    text: str
    # Automatic messages must be checked against the latest visible role before POST.
    checked_name: str = ""
    checked_role: str = ""
    partner: bool = False
    sender_role: str = ""


def _safe_name(name):
    return bool(name and not any(c in name for c in "[]\r\n"))


def _private(name, text):
    if not _safe_name(name) or not text or any(c in text for c in "[]\r\n"):
        return ""
    return f"private[{name}] {text}"


def render_message(template, checked, role, roster):
    """Expand a user template. Explicit private recipients must belong to this party."""
    role_text = ROLE_TEXT.get(role, "")
    if any(token in template for token in ("{nick}", "{role}")) and not (checked and role_text):
        return ""
    text = template.replace("{nick}", checked).replace("{role}", role_text)
    if text.casefold().startswith("private "):
        body = text[8:].strip()
        if body.casefold() == "роль":
            body = role_text
        text = _private(checked, body) if checked else ""
    elif text.casefold().startswith("private["):
        # Also accept private[Name text] in the editor and normalize it.
        match = re.fullmatch(r"private\[([^\[\]\r\n]+)\]\s*(.*)", text, re.I)
        if not match:
            return ""
        inside, after = match.groups()
        names = sorted((n for n in roster if _safe_name(n)), key=len, reverse=True)
        target = next((n for n in names if name_key(inside) == name_key(n)
                       or name_key(inside).startswith(name_key(n) + " ")), "")
        if not target:
            return ""
        body = inside[len(target):].strip()
        if body and after:
            return ""
        text = _private(target, body or after)
    if not text or len(text) > CHAT_LIMIT or "\n" in text or "\r" in text:
        return ""
    return text


def _citizen_may_be_ninja(log):
    # A ninja can appear as a citizen to police.
    # Custom parties may contain any role when their setup is not announced.
    if any(event.role == "ninja" or "ninja" in event.roles for event in log.events):
        return True
    announced = dict(log.announced_roles)
    if announced:
        return (announced.get("ninja", 0) > 0 or announced.get("yakuza", 0) > 0
                or any(role not in ROLE_TEXT for role in announced))
    return bool(log.constructor or log.street_code not in {"ul1", "ul2", "ul3", "ul4"})


def safe_partner_recipient(role, log):
    # A citizen result may conceal a ninja in any setup containing one.
    # An identified boss's child remains eligible.
    return role in CITY_ROLES and not (role == "citizen" and _citizen_may_be_ninja(log))


class BossChatSession:
    """Observe snapshots. Each real boss opening has one shared two-message budget."""

    def __init__(self, options):
        self.options = options
        self.party = ""
        self._phase = None
        self._log = None
        self._phase_cache = None
        self._known = set()
        self._field_initialized = False
        self._field_owner_role = ""
        self._pending = {}
        self._visited = set()
        self._turn = None
        self._opened_at = None
        self._used = 0
        self._planned_texts = set()
        self._fixed_planned = set()
        self._check_planned = False

    def _new_party(self, party):
        self.party = party
        self._phase = self._log = self._phase_cache = self._turn = self._opened_at = None
        self._known.clear()
        self._pending.clear()
        self._visited.clear()
        self._field_initialized = self._check_planned = False
        self._field_owner_role = ""
        self._fixed_planned.clear()
        self._planned_texts.clear()
        self._used = 0

    def _read_phase(self, log):
        if log is not self._log:
            self._log, self._phase_cache = log, read_turn_phase(log)
        return self._phase_cache

    @staticmethod
    def _police_phase(log, phase):
        if phase.name == "commissioner":
            return True
        if phase.name != "night" or not 0 <= phase.open_index < len(log.events):
            return False
        roles = log.events[phase.open_index].roles
        return bool(roles) and set(roles) <= POLICE

    @staticmethod
    def _field_ready(state, party):
        roles = state.get("visible_roles")
        own = name_key(state.get("nickname") or state.get("own_name") or "")
        own_role = canonical_role(state.get("role"))
        return (state.get("game_id") == party and state.get("vote_request_at") is not None
                and isinstance(roles, dict) and isinstance(state.get("statuses"), dict)
                and bool(own and own_role) and canonical_role(roles.get(own)) == own_role)

    def observe(self, state, now, *, baseline=False):
        party = state.get("party_id") or ""
        if party != self.party:
            self._new_party(party)
            baseline = True
        log = state.get("log")
        if (not party or not state.get("in_party") or state.get("stale") or not log
                or not log.complete or log.is_over or log.game_id != party):
            return ()
        phase = self._read_phase(log)
        phase_key = (party, phase.number, phase.name, phase.occurrence, phase.opening_key)
        if self._turn is not None and phase_key != self._turn:
            self._pending.clear()
        police_phase = self._police_phase(log, phase)
        if police_phase and phase_key != self._phase:
            self._pending.clear()
        own_role = canonical_role(state.get("role"))
        field_ready = self._field_ready(state, party) and bool(own_role)
        if field_ready:
            if self._field_owner_role and self._field_owner_role != own_role:
                # Promotion can reveal a police partner without a new check.
                self._field_initialized = False
                self._pending.clear()
            self._field_owner_role = own_role
            roles = state["visible_roles"]
            statuses = state["statuses"]
            roster = {name_key(n) for n in log.players}
            own = name_key(state.get("nickname") or state.get("own_name") or "")
            for name, value in roles.items():
                key, role = name_key(name), canonical_role(value)
                if key not in roster or not role:
                    continue
                if (self._field_initialized and key not in self._known and key != own
                        and (police_phase or phase.name == "boss") and statuses.get(key) in AVAILABLE):
                    self._pending[key] = role
                self._known.add(key)
            if police_phase and own_role in POLICE:
                # Starting during the police turn can happen after the check
                # already appeared on the field. An explicit current-turn log
                # action identifies it without guessing from older results.
                for event in log.events[phase.open_index + 1:]:
                    if (event.kind != "check" or event.turn != phase.number
                            or event.role not in POLICE):
                        continue
                    actor, target = name_key(event.actor), name_key(event.target)
                    role = canonical_role(roles.get(target))
                    if (canonical_role(roles.get(actor)) == event.role and role
                            and target != own and statuses.get(target) in AVAILABLE):
                        self._pending[target] = role
            self._field_initialized = True

        if phase.name != "boss" or not phase.opening_key:
            self._turn = None
            self._phase = phase_key
            return ()
        if phase_key != self._turn:
            self._turn = phase_key
            self._opened_at = now
            self._used = 0
            self._planned_texts.clear()
            self._fixed_planned.clear()
            self._check_planned = False
            if baseline or phase_key in self._visited:
                self._fixed_planned.update(range(len(self.options.messages)))
                self._check_planned = True
            self._visited.add(phase_key)
        self._phase = phase_key
        if not own_role or state.get("own_status") not in (None, "", "alive"):
            return ()
        police = own_role in POLICE
        # Wait for the first form requested after the boss opening to avoid
        # interpreting an older field as the result of this turn.
        if police and self.options.send_check and not self._check_planned:
            if not field_ready or state["vote_request_at"] < self._opened_at:
                return ()
        else:
            self._check_planned = True

        actions = []

        def add(text, name="", role="", partner=False):
            if (text and len(text) <= CHAT_LIMIT and text not in self._planned_texts
                    and self._used < MAX_MESSAGES_PER_TURN):
                actions.append(ChatAction(phase_key, text, name, role, partner, own_role if name else ""))
                self._planned_texts.add(text)
                self._used += 1

        checked = role = ""
        if police and self.options.send_check and not self._check_planned:
            current_roles = {name_key(n): canonical_role(r) for n, r in state["visible_roles"].items()}
            current_status = state["statuses"]
            candidates = [(n, r) for n, r in self._pending.items()
                          if current_roles.get(n) == r and current_status.get(n) in AVAILABLE]
            if candidates:
                self._check_planned = True
            if len(candidates) == 1:
                key, role = candidates[0]
                checked = next((n for n in log.players if name_key(n) == key), "")
                if _safe_name(checked):
                    add(f"to[{checked}] {ROLE_TEXT[role]}", checked, role)
                    if self.options.whisper_partner and safe_partner_recipient(role, log):
                        partner = "сержант" if own_role == "commissioner" else "комиссар"
                        add(_private(checked, partner), checked, role, True)
                else:
                    checked = role = ""
            if self._check_planned:
                self._pending.clear()

        for index, template in enumerate(self.options.messages):
            if self._used >= MAX_MESSAGES_PER_TURN:
                break
            if index in self._fixed_planned:
                continue
            uses_check = ("{nick}" in template or "{role}" in template
                          or template.casefold().startswith("private "))
            if uses_check and not checked:
                continue
            self._fixed_planned.add(index)
            text = render_message(template, checked, role, log.players)
            # Private templates addressed to the check obey the same safety
            # rule as the generated partner whisper.
            private_to_check = checked and text.startswith(f"private[{checked}] ")
            if private_to_check and not safe_partner_recipient(role, log):
                continue
            add(text, checked if uses_check or private_to_check else "", role, bool(private_to_check))
        return tuple(actions)

    def allowed(self, action, state):
        log = state.get("log")
        if (self._turn != action.turn or state.get("stale") or not state.get("in_party")
                or state.get("party_id") != self.party or not log or not log.complete or log.is_over
                or log.game_id != self.party or state.get("own_status") not in (None, "", "alive")):
            return False
        phase = self._read_phase(log)
        if (self.party, phase.number, phase.name, phase.occurrence, phase.opening_key) != action.turn:
            return False
        if action.checked_name:
            key = name_key(action.checked_name)
            if (not self._field_ready(state, self.party)
                    or state["vote_request_at"] < self._opened_at
                    or canonical_role(state.get("role")) != action.sender_role
                    or canonical_role(state["visible_roles"].get(key)) != action.checked_role
                    or state["statuses"].get(key) not in AVAILABLE):
                return False
            if action.partner and not (canonical_role(state.get("role")) in POLICE
                                       and safe_partner_recipient(action.checked_role, log)):
                return False
        return True
