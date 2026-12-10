from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import re

from selectolax.lexbor import LexborHTMLParser


DEFAULT_TURN_SECONDS = 120
SERVER_ZONE = timezone(timedelta(hours=3))
STREETS = {
    "улица крещения": "ul1",
    "улица ожидания": "ul2",
    "сумеречный переулок": "ul3",
    "улица правосудия": "ul4",
    "улица восходящего солнца": "ul5",
}
ROLE_NAMES = {
    "честн": "citizen",
    "внебрачн": "child",
    "бандит": "mafia",
    "мафи": "mafia",
    "босс": "boss",
    "комиссар": "commissioner",
    "сержант": "sergeant",
    "врач": "doctor",
    "маньяк": "maniac",
    "маньяч": "maniac",
    "хулиган": "hooligan",
    "адвокат": "lawyer",
    "шериф": "sheriff",
    "телохранител": "guard",
    "ниндз": "ninja",
    "самура": "samurai",
    "якудз": "yakuza",
}
ROLE_TITLE = r"внебрачн\w* (?:сын|дочь|дитя) босса|честн\w*(?:\(-\w+\))?|бандит\w*(?:\(-ка\))?|мафиози|босс|комиссар\w*|сержант\w*|врач|манья(?:к(?:\(-чка\))?|чка)|адвокат\w*|хулиган\w*(?:\(-ка\))?|шериф|телохранитель|ниндзя|самурай|якудза"
ROLE_AND_PLAYER = re.compile(rf"^(?P<role>{ROLE_TITLE}) (?P<name>.+)$", re.IGNORECASE)
TIMESTAMP = re.compile(r"^(?P<minute>[0-5]\d):(?P<second>[0-5]\d)\s+(?P<body>.*)$", re.S)
SPEAKER = re.compile(r"^\[([^\]]+)\]\s*(.*)$", re.S)
TURN_MARKER = re.compile(r"^Ход(?:\s*№\s*|\s+)(\d+)[.!]?$", re.IGNORECASE)
GAME_HEADER = re.compile(r"Лог партии\s*№\s*(\d+)", re.IGNORECASE)
GAME_DATE = re.compile(r"\b(начата|завершена|остановлена)\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", re.IGNORECASE)
DURATION = re.compile(r"^Внимание!\s*Длительность хода в данной партии\s*[—–:-]\s*([1-5])\s+минут(?:а|ы)?\.?$", re.IGNORECASE)
ROLES_INTRO = "присутствующие роли в партии:"
START_INTRO = "игра началась! в игре участвуют:"
BOT = "омоновец"


def clean(text):
    return " ".join(text.split())


def role_key(label):
    label = label.casefold()
    return next((role for stem, role in ROLE_NAMES.items() if label.startswith(stem)), "")


@dataclass(frozen=True)
class LogPlayer:
    name: str
    role: str = ""
    status: str = ""


@dataclass(frozen=True)
class LogEvent:
    index: int
    kind: str
    text: str
    at: int | None
    clock: str = ""
    turn: int = 0
    phase: str = ""
    actor: str = ""
    target: str = ""
    role: str = ""
    reason: str = ""
    value: int | None = None
    roles: tuple[str, ...] = ()
    role_counts: tuple[tuple[str, int], ...] = ()
    unresolved: tuple[str, ...] = ()
    effective: bool = True
    night_detail: bool = False


@dataclass(frozen=True)
class LogPhase:
    turn: int
    name: str
    roles: tuple[str, ...]
    open_index: int
    opened_at: int | None
    observed: bool
    close_index: int | None = None
    closed_at: int | None = None
    applied_index: int | None = None
    applied_at: int | None = None


@dataclass(frozen=True)
class LogSnapshot:
    game_id: str
    street: str
    street_code: str
    constructor: bool
    vip: bool
    started_at: datetime | None
    ended_at: datetime | None
    state: str
    players: tuple[str, ...]
    picture_players: tuple[LogPlayer, ...]
    announced_roles: tuple[tuple[str, int], ...]
    duration_seconds: int
    duration_explicit: bool
    complete: bool
    events: tuple[LogEvent, ...]
    phases: tuple[LogPhase, ...]
    outcome: str
    diagnostics: tuple[tuple[int, str], ...]
    day_label: int = 0

    @property
    def is_over(self):
        return self.state in ("finished", "stopped")


def _tree(page_html):
    return LexborHTMLParser(page_html)


def _children(node):
    child = node.child
    while child is not None:
        yield child
        child = child.next


def _class(node, name):
    return name in node.attrs.get("class", "").split()


def _node_text(node):
    if node.tag == "-text":
        return node.text(deep=False)
    parts = []
    pending = [node]
    while pending:
        current = pending.pop()
        tag = current.tag
        if tag == "-text":
            parts.append(current.text(deep=False))
        elif tag == "img":
            parts.append(current.attrs.get("alt", ""))
        elif tag not in ("script", "style", "-comment"):
            pending.extend(reversed(list(_children(current))))
    return "".join(parts)


def _rows(root):
    nodes = []
    for node in _children(root):
        if node.tag in ("br", "hr"):
            if nodes:
                yield nodes
                nodes = []
        else:
            nodes.append(node)
    if nodes:
        yield nodes


def _pictures(tree):
    seen = set()
    for cell in tree.css("td.align-middle.plus-size"):
        name = clean(cell.text())
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        image = cell.parent.css_first("img.avatar")
        if image is None:
            yield LogPlayer(name)
            continue
        label = clean(image.attrs.get("alt", ""))
        path = image.attrs.get("src", "").split("/")
        status = next((item for item in ("alive", "dead", "jailed", "timeout", "left") if item in path), "")
        yield LogPlayer(name, role_key(label), status)


def _heading(tree):
    for node in tree.css("h3"):
        if game := GAME_HEADER.search(clean(node.text(separator=" "))):
            small = node.css_first("small")
            if small is None:
                return game[1], set(), ""
            labels = {clean(item.text()).casefold() for item in small.css(".label")}
            return game[1], labels, clean(small.text(separator=" "))
    raise ValueError("log heading missing")


def _summary(tree):
    section = tree.css_first("#log_short")
    if section is not None:
        return section
    for heading in tree.css("h4"):
        if clean(heading.text()).casefold() != "краткий лог игры":
            continue
        node = heading.parent.next
        while node is not None:
            if node.tag == "div" and _class(node, "panel-body"):
                return node
            node = node.next
        break
    return None


def _marked_chat(nodes):
    return any(not node.tag.startswith("-") and _class(node, "chat_text") for node in nodes)


def _has_turn_label(nodes, number):
    for node in nodes:
        if node.tag.startswith("-") or _class(node, "chat_text") or node.css_first(".chat_text") is not None:
            continue
        label = node if _class(node, "label-success") else node.css_first(".label-success")
        if label is not None and (match := TURN_MARKER.fullmatch(clean(_node_text(label)))):
            if int(match[1]) == number:
                return True
    return False


def _names(nodes):
    return [clean(tag.text()) for node in nodes if node.tag not in ("-text", "-comment") for tag in ([node] if node.tag == "b" else node.css("b"))]



def _announced(text):
    roles = {}
    for part in re.split(r",\s*(?![^()]*\))", text.split(":", 1)[1]):
        part = clean(part)
        if not part:
            continue
        quantity = re.search(r"\s*\((\d+)\)$", part)
        label = part[:quantity.start()].rstrip() if quantity else part
        key = role_key(label) or label.casefold()
        roles[key] = roles.get(key, 0) + (int(quantity[1]) if quantity else 1)
    return tuple(roles.items())


def _phase_roles(text):
    words = re.split(r"[,;/]|\s+и\s+", text.strip(". "), flags=re.IGNORECASE)
    return tuple(dict.fromkeys(role_key(clean(word)) or clean(word).casefold() for word in words if clean(word)))


def night_phase(roles):
    if roles and set(roles) <= {"yakuza", "ninja", "samurai"}:
        return "yakuza"
    if len(roles) == 1 and roles[0] in ("boss", "commissioner", "lawyer"):
        return roles[0]
    return "night"


ACTIONS = tuple((kind, re.compile(pattern, re.IGNORECASE)) for kind, pattern in (
    ("vote", r"^(?P<actor>.+?) хочет отправить в тюрьму (?P<target>.+)$"),
    ("day_hit", r"^(?P<actor>.+?) нан[её]с(?:ла|\(-ла\))? удар по репутации жителя города (?P<target>.+?)\s+(?P<value>[−–+\-]?\d+)\.?$"),
    ("freeze", r"^Босс (?P<actor>.+?) (?:морозит|заморозил(?:а)?) (?P<target>.+?)\.?$"),
    ("night_hit", rf"^(?P<role>{ROLE_TITLE}) (?P<actor>.+?) (?:наносит|нан[её]с(?:ла)?) удар по жизни (?P<target>.+?)\s+(?P<value>[−–+\-]?\d+)\.?$"),
    ("attack", rf"^(?P<role>{ROLE_TITLE}) (?P<actor>.+?) (?:покушается на|стреляет в|нападает на|убивает) (?P<target>.+?)\.?$"),
    ("check", r"^(?P<role>Комиссар\w*|Сержант\w*) (?P<actor>.+?) проверил(?:а|\(-а\))? (?:жителя |жительницу )?(?P<target>.+?)\.?$"),
    ("heal", r"^(?P<role>Врач) (?P<actor>.+?) (?:лечит|пытается вылечить) (?P<target>.+?)(?: от удара (?P<reason>.+?)\s+(?P<value>[−–+\-]?\d+))?\.?$"),
    ("guard", r"^(?P<role>Телохранитель) (?P<actor>.+?) защищает (?P<target>.+?)\.?$"),
    ("lawyer", r"^(?P<role>Адвокат) (?P<actor>.+?) выступает на стороне (?P<target>.+?)\.?$"),
    ("hooligan", r"^(?P<role>Хулиган\w*(?:\(-ка\))?) (?P<actor>.+?) ищет мафию в (?P<target>.+?)\.?$"),
    ("acquittal", r"^Игрок (?P<target>.+?) (?:был(?:а)? )?оправдан(?:а|\(-а\))? адвокатом\b.*$"),
    ("automatic_jail", r"^(?:Рассвирепевший )?ОМОНОВЕЦ (?:сам |сразу )?отправил(?: в тюрьму (?P<target>.+?)| (?P<who>.+?) в тюрьму)\.?$"),
    ("jail", r"^(?P<who>.+?) имеет очень низкую репутацию в городе\. Он(?:а|\(-а\))? отправляется в тюрьму\.?$"),
    ("jail", r"^(?P<who>.+?) отправлен(?:а|\(-а\))? в тюрьму\b(?P<reason>.*?)\.?$"),
    ("death", r"^(?P<who>.+?) (?:убит(?:а|\(-а\))?|погиб(?:ла|\(-ла\))?)(?:\s+(?P<reason>.+?))?\.?$"),
    ("timeout", r"^(?P<who>.+?) (?:вылетел(?:а|\(-а\))?|выбыл(?:а|\(-а\))?|(?:вышел(?:\(-ла\))?|вышла) из партии|покинул(?:а|\(-а\))? (?:игру|партию)) (?:из-за |по )?тайм[- ]?аут[ау]?\b.*$"),
    ("exit", r"^(?P<who>.+?) воспользовал(?:ся|ась|\(-ась\)) правом выйти из партии\.?$"),
    ("thaw", r"^(?P<who>.+?) (?:разморожен(?:а|\(-а\))?|разморозил(?:ся|ась)|вышел(?:а)? из мороза)\.?$"),
    ("whisper", r"^(?P<actor>.+?) что-то шепнул(?:а|\(-а\))? (?P<target>.+?)\s*\.?$"),
))

FREEZE_FAILURE = re.compile(r"^Босс(?: (?P<actor>.+?))? (?:не может|не смог|\w+ не смог) заморозить (?P<target>.+?)\.?$", re.IGNORECASE)
RELEASE = re.compile(r"^Босс (?P<actor>.+?) (?:размораживает|отпускает) (?P<target>.+?)\.?$", re.IGNORECASE)


def _action(text, player_names):
    best_match = None
    known_names = -1
    for kind, pattern in ACTIONS:
        match = pattern.fullmatch(text)
        if not match:
            continue
        parts = {key: value for key, value in match.groupdict().items() if value}
        who = parts.pop("who", "")
        if who:
            role = ROLE_AND_PLAYER.fullmatch(who) if kind != "exit" else None
            parts.update(target=role["name"] if role else who)
            if role:
                parts["role"] = role["role"]
        if "role" in parts:
            parts["role"] = role_key(parts["role"])
        if kind == "freeze":
            parts["role"] = "boss"
        if kind == "jail" and "низкую репутацию" in text:
            parts["reason"] = "reputation"
        if "value" in parts:
            parts["value"] = int(parts["value"].replace("−", "-").replace("–", "-"))
        action = {"kind": kind, **parts}
        names = [parts[field] for field in ("actor", "target") if parts.get(field)]
        found = sum(name.casefold() in player_names for name in names)
        if found == len(names):
            return action
        # A nickname may contain the wording of a different action. Preserve
        # unresolved names when even the best matching action needs them.
        if found > known_names:
            best_match, known_names = action, found
    return best_match


def _outcome(text):
    if "вничью" in text or "ничья" in text:
        return "draw"
    if "остановлена" in text or "прервана" in text:
        return "stopped"
    if re.search(r"якудз\w* (?:побед|доминиру)", text):
        return "yakuza"
    if "маньяк победил" in text or "победил маньяк" in text or "маньяк всех перерезал" in text:
        return "maniac"
    if "мафия победила" in text or "победила мафия" in text:
        return "mafia"
    if "вся мафия" in text or "победили честные" in text or "честные победили" in text:
        return "law"
    return ""


def _system(text, player_names):
    lower = text.casefold()
    if lower.startswith(START_INTRO):
        return {"kind": "start"}
    if lower.startswith(ROLES_INTRO):
        return {"kind": "roles"}
    if duration := DURATION.fullmatch(text):
        return {"kind": "duration", "value": int(duration[1]) * 60}
    if lower.startswith("дадим мафии время договориться"):
        return {"kind": "phase", "reason": "prepare"}
    if lower.startswith(("наступил день", "день начался", "честные продолжают поиск")) or re.match(
        r"внимание\s*[,!:—-]\s*день начался\b", lower,
    ):
        return {"kind": "phase", "reason": "day"}
    if lower.startswith(("итоги ночи", "результаты ночи")):
        return {"kind": "night_result"}
    if lower.startswith(("наступила ночь", "ход ")):
        match = re.search(r"\bход\s+(.+)", lower)
        roles = _phase_roles(match[1]) if match else ()
        return {"kind": "phase", "reason": night_phase(roles), "roles": roles}
    if lower.startswith("внимание! сейчас будет следующий ход"):
        return {"kind": "close"}
    if lower.startswith("сферы влияния") and "проснуться не успели" in lower:
        return {"kind": "auto_night"}
    if lower.startswith("омоновец устал от разборок враждующих кланов"):
        return {"kind": "night_omon"}
    if lower.startswith("омоновец раскрыл нечестного адвоката"):
        return {"kind": "auto_omon", "role": "lawyer"}
    if lower.startswith("омоновец заметил нарушителя порядка"):
        return {"kind": "auto_omon", "role": "hooligan"}
    if lower.startswith("договориться не смогли"):
        return {"kind": "day_omon" if "омоновец" in lower else "no_jail"}
    if lower.startswith(("автоомон", "наступил автоматический омон")):
        return {"kind": "auto_omon"}
    if lower.startswith(("игра окончена", "игра закончена", "партия остановлена", "партия прервана")):
        return {"kind": "end", "reason": _outcome(lower)}
    if re.search(r" остановил(?:а|\(-а\))? партию(?: номер\s+\d+)?[.!]?$", lower):
        return {"kind": "end", "reason": "stopped"}
    if lower.startswith(("босс не тронет своё дитя", "босс не тронет свое дитя")):
        return {"kind": "freeze_failed", "reason": "child"}
    if failure := FREEZE_FAILURE.fullmatch(text):
        return {"kind": "freeze_failed", "actor": failure["actor"] or "", "target": failure["target"]}
    if release := RELEASE.fullmatch(text):
        return {"kind": "thaw", "actor": release["actor"], "target": release["target"]}
    if "покушалась на самурая" in lower and "убить" in lower:
        return {"kind": "immunity", "role": "samurai", "reason": "mafia"}
    if lower.startswith(("мафия покушалась на внебрач", "мафия не может убить своего", "мафия не может поднять руку на дитя босса")):
        return {"kind": "immunity", "role": "child", "reason": "mafia"}
    if event := _action(text, player_names):
        return event
    if "хулиган" in lower and "присоединил" in lower:
        return {"kind": "role_change_failed" if "не присоединил" in lower else "role_change", "role": "hooligan", "reason": "mafia"}
    if "адвокат" in lower and (
        any(verb in lower for verb in ("присоединил", "переш", "перей", "взял оружие"))
        or "разорва" in lower and "сделк" in lower
    ):
        return {"kind": "role_change", "role": "lawyer", "reason": "mafia"}
    if lower.startswith("сержант") and ("комиссар" in lower or "повышен" in lower):
        return {"kind": "role_change", "role": "sergeant", "reason": "commissioner"}
    if "спас игрока от смертельных ран" in lower:
        return {"kind": "saved", "role": "doctor"}
    if "телохранитель его спас" in lower and "врач спас жизнь телохранителя" in lower:
        return {"kind": "saved", "role": "guard", "roles": ("guard", "doctor")}
    if lower.startswith("комиссар закончил сво"):
        return {"kind": "phase_done", "role": "commissioner"}
    if any(phrase in lower for phrase in ("никого не убил", "не смогли договориться", "никто не стал", "некого убивать")):
        return {"kind": "no_kill", "reason": clean(lower.split(" ", 1)[0])}
    if lower == "." or lower.startswith(("создатель партии", "комментарий к заявке", "минуточку, распределяем роли", "данная партия", "банк партии", "выигрыш игрока", "выигрыш составил", "приват включен", "приват выключен", "команда честных получает", "команда мафии получает", "маньяк получает", "никто не получает бонусов")):
        return {"kind": "notice"}
    return {"kind": "unknown_system"}


class _Phases:
    def __init__(self):
        self.turn = 0
        self.pending = None
        self.active = None
        self.done = []
        self.omon_seen = False
        self.automatic_jail = {}

    def _finish(self, event):
        if self.active:
            if self.active.applied_index is None:
                self.active = replace(self.active, applied_index=event.index, applied_at=event.at if event.clock else None)
            self.done.append(self.active)
            self.active = None

    def _open(self, event, phase, observed=True):
        self._finish(event)
        opening = event if observed or self.pending is None else self.pending
        self.active = LogPhase(self.turn, phase, event.roles, opening.index, opening.at, observed)
        self.pending = None

    def consume(self, event):
        kind = event.kind
        if kind == "turn":
            if event.value <= self.turn:
                return replace(event, turn=self.turn, phase=self.active.name if self.active else "", effective=False)
            self.turn = event.value
            if self.active and self.active.name == "day" and self.active.open_index + 1 == event.index:
                self.active = replace(self.active, turn=self.turn)
            else:
                self._finish(event)
                self.pending = event
            self.omon_seen = False
            self.automatic_jail.clear()
        elif kind == "phase":
            previous = self.active.name if self.active else ""
            if event.reason == "day" or previous in ("", "day", "prepare"):
                self.omon_seen = False
            self._open(event, event.reason)
            self.automatic_jail.clear()
        elif kind == "auto_night":
            self.omon_seen = False
            self._open(event, "auto_night")
        elif self.pending and kind in ("vote", "day_hit", "no_jail", "day_omon", "auto_omon", "jail", "automatic_jail"):
            self._open(event, "day", observed=False)
        if kind == "auto_omon":
            self.automatic_jail[event.role] = event.at
        elif kind == "jail" and event.role in self.automatic_jail and self.automatic_jail[event.role] == event.at:
            self.automatic_jail.pop(event.role)
            event = replace(event, kind="automatic_jail", reason="omon")
        if kind == "close" and self.active and self.active.close_index is None:
            self.active = replace(self.active, close_index=event.index, closed_at=event.at)
        if kind in ("jail", "automatic_jail", "death", "no_jail", "acquittal") and self.active and self.active.applied_index is None:
            self.active = replace(self.active, applied_index=event.index, applied_at=event.at)
        phase = self.active.name if self.active else ""
        if kind == "night_omon":
            event = replace(event, effective=not self.omon_seen)
            self.omon_seen = True
        if kind == "end":
            self._finish(event)
        return replace(event, turn=self.turn, phase=phase)

    def snapshot(self):
        return tuple(self.done + ([self.active] if self.active else []))


class LogPageParser:
    @staticmethod
    def parse(page_html, *, compare_summary=False):
        tree = _tree(page_html)
        game_id, labels, subtitle = _heading(tree)
        street_code = next((code for name, code in STREETS.items() if subtitle.casefold().startswith(name)), "")
        street = next((subtitle[:len(name)] for name, code in STREETS.items() if code == street_code), "")
        date_match = GAME_DATE.search(subtitle)
        stamp = None
        state = "unknown"
        if date_match is not None:
            state = {"начата": "active", "завершена": "finished", "остановлена": "stopped"}[date_match[1].casefold()]
            try:
                stamp = datetime.fromisoformat(date_match[2]).replace(tzinfo=SERVER_ZONE)
            except ValueError:
                pass
        started_at = stamp if state == "active" else None
        ended_at = stamp if state in ("finished", "stopped") else None
        picture_players = tuple(_pictures(tree))
        chat = tree.css_first("#log_chat")
        summary = _summary(tree) if chat is None or compare_summary else None
        root = chat if chat is not None else summary
        if root is None:
            raise ValueError("log chat and summary missing")

        players = tuple(player.name for player in picture_players)
        start_seen = False
        player_names = {name.casefold(): name for name in players}
        phases = _Phases()
        diagnostics = []
        roles = ()
        clock = latest_at = None
        duration = DEFAULT_TURN_SECONDS
        duration_explicit = False
        outcome = ""
        events = []
        eliminated = set()
        day_label = 0
        for nodes in _rows(root):
            text = clean("".join(_node_text(node) for node in nodes))
            if not text:
                continue
            index = len(events)
            if (turn := TURN_MARKER.fullmatch(text)) and not _marked_chat(nodes):
                number = int(turn[1])
                if number > day_label and _has_turn_label(nodes, number):
                    day_label = number
                events.append(phases.consume(LogEvent(index, "turn", text, latest_at, value=number)))
                continue
            at = None
            match = TIMESTAMP.fullmatch(text)
            if match:
                minute, second = int(match["minute"]), int(match["second"])
                clock = f"{minute:02}:{second:02}"
                at = minute * 60 + second
                if latest_at is not None:
                    # The clock omits the hour. Anchor to the newest timestamp
                    # so a late row cannot cause the hour to advance twice.
                    at += latest_at // 3600 * 3600
                    if at < latest_at - 1800:
                        at += 3600
                    elif at > latest_at + 1800 and latest_at >= 3600:
                        at -= 3600
                    if at < latest_at:
                        diagnostics.append((index, "timestamp_out_of_order"))
                if latest_at is None or at > latest_at:
                    latest_at = at
                text = match["body"]
            speaker = SPEAKER.fullmatch(text)
            if speaker and (speaker[1].casefold() != BOT or _marked_chat(nodes)):
                message = speaker[2]
                kind = "private_chat" if re.match(r"^(?:private|phone|whisper)\s*\[", message, re.I) else "chat"
                event = LogEvent(index, kind, message, at, clock if match else "", actor=player_names.get(speaker[1].casefold(), speaker[1]))
                events.append(phases.consume(event))
                continue
            if speaker:
                text = speaker[2]
            if turn := TURN_MARKER.fullmatch(text):
                if not _marked_chat(nodes):
                    number = int(turn[1])
                    if number > day_label and _has_turn_label(nodes, number):
                        day_label = number
                    events.append(phases.consume(LogEvent(index, "turn", text, at, clock if match else "", value=number)))
                    continue
            if not speaker and chat is not None:
                diagnostics.append((index, "unstructured_chat_row"))
                events.append(phases.consume(LogEvent(index, "unknown_row", text, at, clock if match else "")))
                continue
            data = _system(text, player_names)
            kind = data["kind"]
            if kind == "start" and not start_seen:
                names = _names(nodes)
                if not names:
                    names = [clean(name) for name in text.split(":", 1)[1].split(",")]
                player_names = {name.casefold(): name for name in names if name}
                players = tuple(player_names.values())
                start_seen = bool(players)
            if kind == "roles":
                roles = _announced(text)
                data["role_counts"] = roles
            elif kind == "duration":
                duration = data["value"]
                duration_explicit = True
            elif kind == "end":
                outcome = data["reason"]
                state = "stopped" if outcome == "stopped" else "finished"

            unresolved = []
            for field in ("actor", "target"):
                name = data.get(field)
                if not name:
                    continue
                name = data[field] = clean(name)
                known = player_names.get(name.casefold())
                if not known and kind == "freeze_failed" and re.search(r"(сво[её]|своего|внебрачн|дитя|реб[её]нка)", name, re.I):
                    data["reason"], data["target"] = "child", ""
                    continue
                if known:
                    data[field] = known
                else:
                    unresolved.append(name)
            if unresolved:
                diagnostics.append((index, "unresolved_player"))
            if kind == "unknown_system":
                diagnostics.append((index, "unknown_system"))
            if kind in ("death", "jail", "automatic_jail", "timeout") and data.get("target") and not unresolved:
                target = data["target"]
                data["effective"] = target not in eliminated
                eliminated.add(target)
            night_detail = kind in {"check", "freeze", "attack", "night_hit", "heal", "guard", "hooligan", "lawyer"}
            if kind == "freeze_failed":
                # The bot can also announce the refusal without a hidden move span.
                night_detail = any(
                    _class(node, "move") or node.css_first(".move") is not None
                    for node in nodes if not node.tag.startswith("-")
                )
            data.pop("kind")
            event = LogEvent(index, kind, text, at, clock if match else "", unresolved=tuple(unresolved), night_detail=night_detail, **data)
            events.append(phases.consume(event))

        if start_seen and picture_players and {name.casefold() for name in players} != {player.name.casefold() for player in picture_players}:
            diagnostics.append((-1, "roster_disagrees_with_pictures"))
        if summary is not None and chat is not None:
            kinds = {"vote", "day_hit", "freeze", "death", "jail", "automatic_jail", "auto_night", "night_omon", "end"}
            short_events = []
            for nodes in _rows(summary):
                text = clean("".join(_node_text(node) for node in nodes))
                if text and _system(text, player_names)["kind"] in kinds:
                    short_events.append(text)
            chat_events = [event.text for event in events if event.kind in kinds]
            if short_events != chat_events:
                issue = "summary_order_differs" if Counter(short_events) == Counter(chat_events) else "summary_events_differ"
                diagnostics.append((-1, issue))
        return LogSnapshot(
            game_id=game_id,
            street=street,
            street_code=street_code,
            constructor="конструктор" in labels,
            vip="vip" in labels,
            started_at=started_at,
            ended_at=ended_at,
            state=state,
            players=players,
            picture_players=picture_players,
            announced_roles=roles,
            duration_seconds=duration,
            duration_explicit=duration_explicit,
            complete=chat is not None and start_seen,
            events=tuple(events),
            phases=phases.snapshot(),
            outcome=outcome,
            diagnostics=tuple(diagnostics),
            day_label=day_label,
        )
