"""Causal, local alert policy and structured additions to the Terra detector."""

from collections import defaultdict, deque
from dataclasses import dataclass, fields, replace
import re

from .critical_info import (
    ADDRESS, AMBIGUOUS_NAME_WORDS, INLINE_QUOTE, PLAIN_QUOTE, UNKNOWN_RESULT_STOP,
    CriticalInfoDetector, CriticalSignal, ResultCue, _normal, _plain, _transliterate,
)


@dataclass(frozen=True)
class DecisionSignal(CriticalSignal):
    # The inherited actor identifies the public speaker. Origin identifies
    # the source of the claimed information when public context establishes it.
    origin: str = ""


POLICE = {"commissioner", "sergeant"}
RESULT_KINDS = {"check_claim", "possible_check", "weak_check", "retrospective_check_candidate"}
DENIAL_KINDS = {"check_denial", "check_action_denial", "check_dispute", "check_retract", "check_retraction"}
ROLE_KINDS = {"role_claim", "role_denial", "possible_role", "possible_role_denial",
              "role_report", "role_dispute", "ambiguous_dispute", "role_retraction", "ambiguous_retraction"}
CONTEXT_KINDS = {"check_plan", "check_plan_denial", "check_request", "action_against_role", "quoted_information",
                 "role_icon_reference", "freeze_forecast", "freeze_candidates", "role_history", "role_history_denial"}
ROLE_WORDS = {
    "ком": "commissioner", "комисс": "commissioner", "комиссар": "commissioner",
    "комисар": "commissioner", "камесар": "commissioner", "камерас": "commissioner",
    "комерас": "commissioner", "комъ": "commissioner", "комчик": "commissioner",
    "kom": "commissioner", "комис.ком": "commissioner", "еом": "commissioner", "кмо": "commissioner",
    "серж": "sergeant", "сержант": "sergeant", "врач": "doctor", "док": "doctor",
    "доктор": "doctor", "врпч": "doctor", "врачик": "doctor", "шер": "sheriff",
    "шериф": "sheriff", "телохранитель": "guard", "хран": "guard",
    "ман": "maniac", "маньяк": "maniac", "всб": "child", "вдб": "child",
    "босс": "boss", "бос": "boss", "хул": "hooligan", "адвокат": "lawyer",
}
SELF_ROLE = re.compile(r"^(?:(?:стоп|ну|да|ладно|ребят)\s+){0,3}(?:я\s*|ya\s+)(?P<negative>не\s+)?(?P<word>[\w.]+)$", re.I)
ROLE_SUFFIX = re.compile(r"^(?P<word>[\w.]+)\s+я$")
ROLE_QUESTION = re.compile(r"^(?:ну\s+)?ты\s+(?P<word>[\w.]+)\s*\?$")
ANSWER = re.compile(r"^(?:ну\s+)?(?P<word>да|нет|неа|ага|угу)[\s.!)]*$")
CHECK_QUESTION = re.compile(r"^(?:а\s+)?(?:еще\s+)?(?:проверки|провы|прова)\s*\?$")
EMPTY_CHECK_ANSWER = re.compile(r"^(?:нет|неа|не было|убит[ыа])[\s.!)]*$")
SIMPLE_NAME = re.compile(r"^[\w -]{2,55}$")
CHECK_WORD = re.compile(r"(?<!\w)(?:пров(?:а|ы|у|ой|ою|очка|ерка|ерки|ерку|еркой)|прорва|чек)(?!\w)")
NO_CHECK = re.compile(
    r"\b(?:не\s+(?:было|будет|дал\w*|напис\w*|успел\w*)|нет)\s+(?:(?:же|никакой|ни одной|вообще|еще)\s+){0,3}"
    r"(?:пров(?:а|ы|у|ок|ерки|ерку|ерок)|проверка)\b|"
    r"\b(?:пров(?:а|ы|у|ок|ерки|ерку|ерок)|проверка|пров)\s+(?:(?:же|так и|вообще|еще)\s+){0,3}(?:не\s*(?:дал\w*|был\w*|напис\w*|успел\w*)|нет)\b"
)
REVISED_CHECK = re.compile(
    r"\b(?:прова|прову|провы|проверка|проверку|проверки|чек)\s+(?:(?:же|уже|потом)\s+){0,2}"
    r"(?:передел\w*|поменя\w*|отмен\w*|откат\w*)\b|"
    r"\b(?:отменяю|откатываю|снимаю)\s+(?:прову|провы|проверку|проверки|чек)\b"
)
NOT_A_CHECK = re.compile(r"\b(?:(?P<name>[\w-]+)\s+)?не\s+(?:прова|проверка)(?:\s+был[ао]?)?\b")
RETRACTION = re.compile(r"^(?:ну\s+|ладно\s+)?я\s+(?:откатил\w*|откатываю|отказываюсь)[\s.!)]*$")
DISPUTE = re.compile(r"^(?:(?P<name>[\w -]+?)\s+)?л+ж+е+[\s.!)]*$")
HEDGE = re.compile(r"\b(?:думаю|кажется|вроде|наверное|похоже|походу|по\s+ходу|по\s+идее|поидее|мб|может|если|почти|по\s+(?:чату|логу)|логом|реакци\w*|поведени\w*|мне|для меня|мафит\w*|говорят)\b")
TUTORIAL = re.compile(r"\b(?:информация для|что значит|означает|например|в прошлой партии|в прошлый раз|в других партиях)\b")
FILLER = re.compile(r"\b(?:кстати|тут|там|же|точно|просто|ну|вот|уже)\b")
SELF_FRAGMENT = re.compile(r"(?<!\w)(?:я\s+(?:не\s+)?(?:ком(?:иссар)?|серж(?:ант)?|врач|док|маньяк)\b)")
NAMED_ROLE = re.compile(r"^(?P<name>[\w -]{2,45}?)\s+(?P<neg>не\s+)?(?P<role>[\w.]+)$")
ROLE_INSTRUCTION = re.compile(r"\b(?:вскройся|вскройтесь|вскрывайся|будь|будьте)\b")

# Closed forms are narrower than the discovery vocabulary. Bare numbers and
# letters with multiple meanings are never decoded on their own.
RESULT_WORDS = {
    **dict.fromkeys(("ч", "чч", "ччч", "чччч", "чиж", "чижи", "чижы", "чижка", "чиш", "чид",
                     "чижик", "чижок", "честный", "честная", "честный житель", "честная жительница",
                     "мир", "мирная", "мирный", "мирный игрок", "мирок", "мирки", "mir", "chizh"), "honest"),
    **dict.fromkeys(("маф", "мафия", "мафка", "мафло", "маф2", "маф 2", "2 маф", "мафея", "мафлина",
                     "мав", "мвф", "мяф", "иаф", "тмаф", "имаф", "бандит", "бандитка", "бандос", "maf"), "mafia"),
    **dict.fromkeys(("босс", "бос", "боссиха", "босиха"), "boss"),
    **dict.fromkeys(("ман", "маньяк", "маняк", "моняк", "маня"), "maniac"),
    **dict.fromkeys(("всб", "вдб", "сын", "дочь", "дочка", "сын босса", "дочь босса", "дитя босса",
                     "внебрачный сын босса", "внебрачная дочь босса", "внебрачное дитя босса"), "child"),
}
HONEST_MODIFIER = r"(?:дно|нубо|нубло|нубск(?:ий|ая|ое|ие|ого|ому|им|ой|ом|ую|их|ими))"
HONEST_WORD = r"ч+и+(?:ж+|ш|д)(?:ик|ок|ка)?|чыж"
HONEST_COMPOUND = re.compile(
    r"(?<!\w)(?:" + HONEST_MODIFIER + r"[ \t]*[-–—]?[ \t]*(?:" + HONEST_WORD + r")|"
    r"(?:" + HONEST_WORD + r")[ \t]*[-–—]?[ \t]*" + HONEST_MODIFIER + r")(?!\w)", re.I
)


def normalize_honest_compounds(text):
    """Reduce known modifiers of «чиж» for result matching, keeping raw log text intact."""
    return HONEST_COMPOUND.sub("чиж", text)


RESULT_FORMS = "|".join(re.escape(word) for word in sorted(RESULT_WORDS, key=len, reverse=True))
RESULT_LAST = re.compile(r"(?<!\w)(?P<neg>не\s+)?(?P<value>" + RESULT_FORMS + r")$")
RESULT_FIRST = re.compile(r"^(?P<neg>не\s+)?(?P<value>" + RESULT_FORMS + r")(?!\w)")
NUMBERED_CHECK_REPORT = re.compile(
    r"^на\s+(?P<name>[\w -]{2,40}?)\s+(?:\d{1,2}|две|три|четыре)\s+"
    r"(?:провы|проверки|проверок|провок)(?:\s*[,;]\s*|\s+)что\s+"
    r"(?P<negative>не\s+)?(?P<value>" + RESULT_FORMS + r")[\s.!)]*$")
NO_TARGET_WORDS = UNKNOWN_RESULT_STOP | AMBIGUOUS_NAME_WORDS | {
    "ты", "он", "она", "оно", "они", "мы", "вы", "я", "меня", "тебя", "его", "ее", "нам", "вам",
    "дед", "брат", "друг", "ком", "серж", "врач", "ман", "босс", "игрок", "прова", "мир", "маф",
    "тут", "так", "сам", "сама", "все", "вся", "двое", "двух", "мои", "твои",
}


def _decision(signal, **changes):
    values = {field.name: getattr(signal, field.name) for field in fields(CriticalSignal)}
    values["origin"] = getattr(signal, "origin", "")
    values.update(changes)
    return DecisionSignal(**values)


def _recent(now, then, seconds):
    return now is not None and then is not None and 0 <= now-then <= seconds


def _clean_phrase(text):
    return " ".join(text.strip(" \t=—–-.,!?:;()[]").split())


class CriticalDecisionDetector:
    """Consume only observed rows; preserve raw evidence and alert revisions."""

    collapse_check_repeats = True

    def __init__(self, players=()):
        self.base = CriticalInfoDetector(players)
        self.players = tuple(players)
        self.phase = ""
        self.turn = 0
        self.last_index = -1
        self.boundary_at = None
        self.boundary_kind = ""
        self.boss_at = None
        self.seen_night = False
        self.active_roles = defaultdict(set)
        self.role_topics = deque(maxlen=32)
        self.questions = defaultdict(deque)
        self.pending_checks = {}
        self.last_checks = {}
        self.check_by_target = defaultdict(list)
        self.recent_corrections = deque(maxlen=16)
        self.latest_notices = {}
        self.last_role = {}
        self.last_role_index = {}
        self.alerted_sources = set()

    def _signal(self, event, kind, *, role="", targets=(), level="review", origin="", linked=None, basis="", cues=(), reason):
        return DecisionSignal(kind, event.index, event.index, event.clock, event.actor, event.text, role,
                              targets, level, linked, reason, basis, cues, origin)

    def _resolve(self, fragment):
        name = _normal(fragment).strip()
        if not name or name in NO_TARGET_WORDS or not SIMPLE_NAME.fullmatch(name):
            return (), ""
        exact = [player for player in self.players if _normal(player) == name]
        if exact:
            return (tuple(exact), "named_in_clause") if len(exact) == 1 else ((), "")
        if len(name) < 3 or " " in name:
            return (), ""
        key = _transliterate(name)
        suffixes = ("ого", "ему", "ому", "ами", "ов", "ев", "ой", "ей", "а", "у", "я", "ю", "ы", "и", "е")
        stems = {key}
        for suffix in suffixes:
            if name.endswith(suffix) and len(name)-len(suffix) >= 3:
                stems.add(_transliterate(name[:-len(suffix)]))
        matches = {player for player in self.players
                   if _normal(player) not in NO_TARGET_WORDS and any(
                       _transliterate(piece).startswith(stem) for piece in re.split(r"[\s_-]+", _normal(player)) for stem in stems)}
        if len(matches) == 1:
            return tuple(matches), "unique_nickname_fragment"
        return (), ""

    def _addresses(self, text):
        return tuple(dict.fromkeys(self.base.players[name.casefold()] for name in ADDRESS.findall(text)
                                   if name.casefold() in self.base.players))

    def _near_result(self, event):
        if not self.seen_night or self.phase == "prepare":
            return False
        if self.phase != "commissioner" and (self.phase != "day" or self.boundary_kind == "phase"):
            if _recent(event.at, self.boundary_at, 10):
                return True
        return self.phase in {"boss", "night"} and _recent(event.at, self.boss_at, 15)

    def _role_claims(self, event, plain, addresses):
        phrase = _clean_phrase(plain)
        actor = event.actor
        icon = bool(re.fullmatch(r"(?:\{doktor\}\s*я|я\s*\{doktor\})[\s.!)]*", _normal(event.text)))
        self_match = SELF_ROLE.fullmatch(phrase)
        suffix = ROLE_SUFFIX.fullmatch(phrase)
        joined_doctor = phrase == "яврач"
        word = self_match["word"] if self_match else suffix["word"] if suffix else phrase
        if word not in ROLE_WORDS:
            word = re.sub(r"(.)\1{2,}$", r"\1", word)
        role = "doctor" if icon or joined_doctor else ROLE_WORDS.get(word)
        self_form = (icon or joined_doctor or self_match is not None or suffix is not None)
        negative = bool(self_match and self_match["negative"])
        if not role and phrase.startswith("не ") and not addresses:
            role = ROLE_WORDS.get(phrase[3:])
            negative, self_form = bool(role), bool(role)
        bare = (role in POLICE | {"doctor", "sheriff", "guard"} and not addresses
                and word not in {"еом", "врпч", "кмо"})
        if (role and (self_form or bare) and "?" not in plain and
                (self_form or not any(_normal(name) == phrase for name in self.players))):
            level = "high" if self_form or self.phase in {"prepare", "day"} or self._near_result(event) else "review"
            return [self._signal(event, "role_denial" if negative else "role_claim", role=role,
                                 targets=(actor,), origin=actor, level=level, basis="speaker",
                                 reason="explicit or standalone public role statement")]
        return []

    def _role_report(self, event, clause):
        clause = re.sub(r"\s+если\s+(?:что|чо|че)$", "", clause)
        clause = re.sub(r"\s+(?:вон|кстати|тут|же)\s+", " ", clause)
        match = NAMED_ROLE.fullmatch(clause)
        if not match:
            return None
        role = ROLE_WORDS.get(match["role"])
        if role not in POLICE | {"doctor", "guard", "sheriff", "child", "maniac", "boss", "hooligan", "lawyer"}:
            return None
        targets, basis = self._resolve(match["name"])
        if not targets or event.actor in targets:
            return None
        prior = self.last_role.get(targets[0].casefold())
        reported = prior and prior[1] == role and not match["neg"]
        return self._signal(event, "role_dispute" if match["neg"] else "role_report", role=role,
                            targets=targets, basis=basis, origin=targets[0] if reported else event.actor,
                            linked=prior[0] if reported else None,
                            reason="direct named third-party role statement; truth and source role unverified")

    def _reply(self, event, plain, addresses):
        answer = ANSWER.fullmatch(plain)
        sender = event.actor.casefold()
        open_questions = self.questions[sender]
        recent = [item for item in open_questions if _recent(event.at, item[0], 30)
                  and (not addresses or item[2] in addresses)]
        if answer or EMPTY_CHECK_ANSWER.fullmatch(plain):
            if len(recent) == 1 and recent[0][3]:
                _, idx, _, role = recent[0]
                self.questions[sender].clear()
                if role == "check":
                    if EMPTY_CHECK_ANSWER.fullmatch(plain):
                        return self._signal(event, "check_denial", origin=event.actor, linked=idx,
                                            reason="answer about the absence of additional available checks")
                    return None
                if not answer:
                    return None
                negative = answer["word"] in {"нет", "неа"}
                return self._signal(event, "role_denial" if negative else "role_claim", role=role,
                                    targets=(event.actor,), origin=event.actor, level="high", linked=idx,
                                    basis="addressed_question",
                                    reason="short answer to one unambiguous recent public role question")
            return None
        if "?" not in plain:
            return None
        question = ROLE_QUESTION.fullmatch(plain.strip())
        role = ROLE_WORDS.get(question["word"]) if question else ""
        if CHECK_QUESTION.fullmatch(plain.strip()):
            role = "check"
        targets = addresses
        if role and not targets:
            candidates = {target for at, _, target, topic_role, _ in self.role_topics
                          if topic_role == role and target != event.actor and _recent(event.at, at, 30)}
            targets = tuple(candidates) if len(candidates) == 1 else ()
        if len(targets) == 1:
            target = targets[0].casefold()
            questions = self.questions[target]
            # A second question, even an ordinary one, prevents assigning a
            # bare answer to the wrong parallel conversation.
            while questions and not _recent(event.at, questions[0][0], 30):
                questions.popleft()
            questions.append((event.at, event.index, event.actor, role))
        return None

    def _short_check(self, event, clause, addresses, public_police, pending):
        clause = _clean_phrase(clause)
        if not clause or "?" in clause or TUTORIAL.search(clause):
            return None
        normalized = normalize_honest_compounds(clause)
        decorated_honest = normalized != clause
        if decorated_honest and clause in self.base.players:
            return None
        clause = normalized
        if decorated_honest:
            clause = re.sub(r"\s+(?:тоже|тож)$", "", clause)
        delivery = re.search(r"\s+(?:даю|дал\w*|пишу|написал\w*)\s+в\s+переход(?:е)?$", clause)
        rhetorical = re.search(r"\s+если\s+(?:вам|тебе|им|так)\s+(?:так\s+)?нужн[ао]\s+прова$", clause)
        explicit = bool(CHECK_WORD.search(clause) or rhetorical or delivery)
        if rhetorical or delivery:
            clause = clause[:(rhetorical or delivery).start()]
        if HEDGE.search(clause):
            return None
        # A first-person declaration and a separate check can coexist.
        clause = SELF_FRAGMENT.sub(" ", clause)
        if re.search(r"\b(?:кто|кого|где|проверь|провайте|проверю|проверим|проверить|будет)\b", clause):
            return None
        clause = _clean_phrase(CHECK_WORD.sub(" ", clause))
        clause = _clean_phrase(FILLER.sub(" ", clause))
        clause = re.sub(r"^(?:а|и)\s+", "", clause)
        near = self._near_result(event)
        # The second word may explicitly explain an earlier role image.
        if clause.startswith(("пистолет ", "пистик ")):
            clause = clause.split(" ", 1)[1]
        force_weak = bool(re.fullmatch(r"мафия\s+анл\w*", clause) and addresses and near)
        if force_weak:
            clause = "мафия"
        match = RESULT_LAST.search(clause) or RESULT_FIRST.match(clause)
        target_fragment = _clean_phrase(clause[:match.start()] + " " + clause[match.end():]) if match else clause
        if target_fragment == "ты":
            target_fragment = ""
        value = RESULT_WORDS[match["value"]] if match else ""
        negative = bool(match and match["neg"])
        targets, basis = self._resolve(target_fragment) if target_fragment else (addresses, "address_group" if len(addresses)>1 else "address_only")
        linked, special = None, False
        if not match and clause in {"осс", "бомс", "бб", "б"} and self.phase == "boss" and near:
            if pending or addresses:
                # The single letter and its variants remain inferred readings.
                value, special = "boss", True
                targets, basis = (addresses, "address_only") if addresses else ((), "")
                target_fragment = ""
        if pending and not targets and value and not target_fragment:
            previous_at, previous_index, previous_targets, previous_basis = pending
            if _recent(event.at, previous_at, 20):
                targets, basis, linked = previous_targets, previous_basis, previous_index
        if target_fragment and not targets and not explicit:
            return None
        if len(targets) > 1 and target_fragment or targets and event.actor in targets:
            return None
        if not value and not explicit:
            return None
        if self.phase == "prepare":
            return None
        if not explicit and not (public_police or near or linked is not None or
                                 decorated_honest and targets and value == "honest"):
            return None
        if not targets and not explicit:
            return None
        # An unresolved name/pronoun never inherits the addressed listener.
        if target_fragment and not targets:
            basis = "unresolved_name"
        if len(clause.split()) > 7 or not targets and not value:
            return None
        cue = (ResultCue(match["value"] if match else clause, value, negative, -1, -1),) if value else ()
        if special:
            level = "review"
        else:
            level = "high" if targets and value and (explicit or public_police or near) and not force_weak else "review"
            if basis == "unique_nickname_fragment" and not (explicit or public_police):
                level = "review"
        if not value and targets and explicit and public_police:
            level = "high"
        return self._signal(event, "check_claim" if explicit or linked is not None else "possible_check",
                            targets=targets, origin=event.actor, level=level, linked=linked, basis=basis, cues=cue,
                            reason=("short public result connected to a preceding named check" if linked is not None else
                                    "structured result or check statement with local subject; role and truth unverified"))

    def _check_correction(self, event, clause):
        # X was not a check identifies the disputed object. X did not
        # give a check identifies the checker. These are different roles.
        match = NOT_A_CHECK.search(clause)
        sender = event.actor.casefold()
        if match and not HEDGE.search(clause):
            fragment = match["name"] or ""
            targets, basis = self._resolve(fragment)
            if fragment in {"я", "меня"} or not targets and re.search(r"\b(?:на меня|меня)\b", _plain(event.text)):
                targets, basis = (event.actor,), "speaker"
            earlier = self.last_checks.get((sender, targets[0].casefold())) if len(targets) == 1 else None
            if earlier:
                return self._signal(event, "check_retract", targets=targets, origin=event.actor, linked=earlier.event_index,
                                    level="high", basis=basis, reason="withdrawal of own earlier check of this object")
            previous = [s for s in self.check_by_target.get(targets[0].casefold(), ()) if s.actor != event.actor] if len(targets) == 1 else []
            origins = {s.actor for s in previous}
            origin = next(iter(origins)) if len(origins)==1 else ""
            return self._signal(event, "check_denial", targets=targets, origin=origin,
                                linked=previous[-1].event_index if origin else None, basis=basis,
                                reason="publicly disputes whether this statement was a check")
        if re.fullmatch(r"лжескрытая(?:\s+была)?", clause):
            recent = [item for at, item in self.recent_corrections if _recent(event.at, at, 20) and item.targets]
            scopes = {(item.targets, item.origin) for item in recent}
            if len(scopes) == 1:
                targets, origin = next(iter(scopes))
                return self._signal(event, "check_denial", targets=targets, origin=origin,
                                    linked=recent[-1].event_index, basis="recent_public_dispute",
                                    reason="short confirmation of the single recent disputed hidden check")
            return self._signal(event, "check_denial", reason="reported false hidden check; source or target unresolved")
        revised = REVISED_CHECK.search(clause)
        absent = NO_CHECK.search(clause)
        if not (revised or absent):
            return None
        source_text = _clean_phrase(clause[:(revised or absent).start()])
        named_source, _ = self._resolve(source_text)
        origin = event.actor if re.search(r"\bя\b", clause) else named_source[0] if named_source else ""
        return self._signal(event, "check_retract" if revised else "check_denial", origin=origin,
                            reason="explicit cancellation/change or absence of a check; unspecified scope retained")

    def _corrections(self, event, plain, addresses):
        if "?" in plain or TUTORIAL.search(plain):
            return []
        found = []
        for raw in re.split(r"[,;.!]+", plain):
            clause = _clean_phrase(raw)
            if not clause:
                continue
            correction = self._check_correction(event, clause)
            if correction:
                found.append(correction)
            dispute = DISPUTE.fullmatch(clause)
            if dispute:
                targets, basis = self._resolve(dispute["name"] or "") if dispute["name"] else (addresses, "address_only")
                if len(targets) == 1:
                    prior = self.last_role.get(targets[0].casefold())
                    found.append(self._signal(event, "role_dispute" if prior else "ambiguous_dispute",
                                              role=prior[1] if prior else "", targets=targets, origin=event.actor,
                                              basis=basis, linked=prior[0] if prior else None,
                                              level="high" if prior else "review", reason="disputes another speaker's public version"))
        if RETRACTION.fullmatch(plain):
            roles = self.active_roles[event.actor.casefold()]
            topics = {(role, idx) for at, idx, target, role, _ in self.role_topics
                      if target == event.actor and _recent(event.at, at, 30)}
            named = {role for role, _ in topics}
            role = next(iter(roles)) if len(roles)==1 else next(iter(named)) if len(named)==1 else ""
            if role:
                linked = self.last_role_index.get((event.actor.casefold(), role))
                if linked is None:
                    linked = max((idx for r, idx in topics if r == role), default=None)
                found.append(self._signal(event, "role_retraction", role=role, targets=(event.actor,),
                                          origin=event.actor, linked=linked, level="high", basis="speaker",
                                          reason="explicit self retraction linked to the unique public role topic"))
        return found

    def _structured(self, event, plain, addresses, existing):
        sender = event.actor.casefold()
        pending = self.pending_checks.pop(sender, None)
        if INLINE_QUOTE.search(event.text) or PLAIN_QUOTE.search(event.text) or TUTORIAL.search(plain):
            return []
        found = self._role_claims(event, plain, addresses)
        found.extend(self._corrections(event, plain, addresses))
        reply = self._reply(event, plain, addresses)
        if reply:
            found.append(reply)
        if "?" in plain:
            return found
        report = NUMBERED_CHECK_REPORT.fullmatch(plain)
        if report:
            targets, basis = self._resolve(report["name"])
            if targets:
                family = RESULT_WORDS[report["value"]]
                found.append(self._signal(event, "check_report", targets=targets, basis=basis, level="review",
                                          cues=(ResultCue(report["value"], family, bool(report["negative"]), -1, -1),),
                                          reason="explicit report of multiple checks of the named player; original checker unresolved"))
        public_police = bool(self.active_roles[sender] & POLICE or any(
            s.kind == "role_claim" and s.role in POLICE for s in (*found, *existing)))
        groups = self.base._address_groups(event.text) or ((addresses, event.text),)
        for targets, fragment in groups:
            text = _plain(fragment)
            # Image plus explicit written result stays one evidence unit.
            text = re.sub(r"\b(пистолет|пистик)\s*[.!]\s*(?=бандит|маф)", r"\1 ", text)
            # A bare adjacent check marker is a continuation, not a second
            # check: «мир, прова» and «прова, чиж».
            text = re.sub(r",\s*(?=(?:прова|проверка)(?:\s*$|[.!;,]))", " ", text)
            text = re.sub(r"(?<=прова),\s*(?=(?:" + RESULT_FORMS + r")(?:\s*$|[.!;,]))", " ", text)
            # A comma can separate the subject of an explicit check from
            # its result. Require a complete result clause and a roster name
            # so plain vocatives and unrelated clauses remain separate.
            if "," in text and CHECK_WORD.search(text):
                prefix, suffix = text.rsplit(",", 1)
                result = _clean_phrase(suffix)
                subject = _clean_phrase(CHECK_WORD.sub(" ", prefix.rsplit(",", 1)[-1]))
                if subject in self.base.players and RESULT_LAST.fullmatch(result):
                    text = prefix + " " + suffix
            for clause in re.split(r"[,;.!]+", text):
                clause = _clean_phrase(clause)
                if not clause or re.search(r"\bне\s+(?:прова|проверка)\b", clause):
                    continue
                check = self._short_check(event, clause, targets, public_police, pending)
                if check:
                    found.append(check)
                elif not HEDGE.search(re.sub(r"\s+если\s+(?:что|чо|че)$", "", clause)) and self.phase != "prepare":
                    report = self._role_report(event, clause)
                    if report:
                        found.append(report)
        return found

    @staticmethod
    def _family(signal):
        kind = signal.kind
        if kind == "transition_whisper":
            known = tuple(name for name in signal.targets if name.casefold() in self.base.players)
            return _decision(signal, targets=known, reason=signal.reason if known else signal.reason + "; recipient unresolved")
        if kind in RESULT_KINDS or kind == "check_report":
            return "check"
        if kind in DENIAL_KINDS:
            return "check_correction"
        if kind in ROLE_KINDS:
            return "role" if kind in {"role_claim", "role_denial", "possible_role", "possible_role_denial"} else kind
        return kind

    def _covers(self, better, original):
        if better.event_index != original.event_index:
            return False
        left, right = self._family(better), self._family(original)
        if left == right == "role":
            return better.role == original.role and better.kind.endswith("denial") == original.kind.endswith("denial")
        if left == right == "check":
            old_values = {cue.family for cue in original.result_cues if cue.family != "ambiguous"}
            new_values = {cue.family for cue in better.result_cues if cue.family != "ambiguous"}
            return (not original.targets or original.targets == better.targets) and (not old_values or bool(new_values))
        if left == "check_correction":
            return right == "check_correction" or original.kind == "check_mention" and not original.result_cues
        if left == "check" and original.kind == "check_mention":
            return not original.targets or original.targets == better.targets
        if better.kind in {"role_report", "role_dispute", "role_retraction"}:
            if original.kind in {"role_claim", "role_denial"}:
                return False
            return original.role in {"", better.role} and (right in {"role", better.kind, "ambiguous_dispute", "ambiguous_retraction"}
                                                           and (not original.targets or original.targets == better.targets))
        return better.kind == original.kind and better.targets == original.targets and better.role == original.role

    def _policy(self, signal, event, plain, structured):
        if any(self._covers(better, signal) for better in structured):
            return _decision(signal, level="context")
        kind = signal.kind
        if kind in CONTEXT_KINDS or kind == "check_mention" and (not signal.targets and not signal.result_cues or "?" in plain):
            return _decision(signal, level="context")
        if kind == "retrospective_check_candidate" and signal.event_index in self.alerted_sources:
            return _decision(signal, level="context")
        if event.kind == "chat" and signal.event_index == event.index:
            if TUTORIAL.search(plain) or (kind in RESULT_KINDS and (HEDGE.search(plain) or "?" in plain and kind != "check_claim")):
                return _decision(signal, level="context")
            no_emote_only = bool(re.sub(r"\{[^{}]+\}", "", ADDRESS.sub("", event.text)).strip())
            if not no_emote_only and kind in ROLE_KINDS | RESULT_KINDS:
                return _decision(signal, level="context" if self.phase in {"prepare", "day"} or not self._near_result(event) else "review")
            if kind == "role_denial" and signal.role in {"mafia", "citizen", "honest"}:
                return _decision(signal, level="context")
            if kind in {"possible_role", "possible_role_denial", "ambiguous_dispute"} and (HEDGE.search(plain) or ROLE_INSTRUCTION.search(plain) or "?" in plain):
                return _decision(signal, level="context")
            if kind in {"role_claim", "role_denial"} and signal.role and "subject uncertain" not in signal.reason:
                if "?" not in plain and not HEDGE.search(plain) and not INLINE_QUOTE.search(event.text) and no_emote_only:
                    return _decision(signal, level="high", origin=event.actor)
            if kind in {"role_retraction", "check_retraction"} and signal.role:
                return _decision(signal, level="high", origin=event.actor)
            if kind == "check_claim" and signal.targets and len({c.family for c in signal.result_cues if c.family != "ambiguous"}) == 1:
                if not HEDGE.search(plain):
                    return _decision(signal, level="high", origin=event.actor)
            if kind in {"freeze_report", "freeze_dispute", "freeze_ended"} and signal.targets and not HEDGE.search(plain):
                if self.phase not in {"", "prepare"}:
                    return _decision(signal, level="high", origin=event.actor)
            if kind in {"healing_report", "healing_denial"} and "doctor" in self.active_roles[event.actor.casefold()] and signal.targets:
                return _decision(signal, level="high", origin=event.actor)
        return _decision(signal)

    def _record(self, signal, event):
        if signal.level == "context" or signal.event_index != event.index:
            return signal
        actor = signal.actor.casefold()
        targets = tuple(name.casefold() for name in signal.targets)
        kind = signal.kind
        if kind in {"role_claim", "role_denial", "role_retraction"} and not targets:
            targets = (actor,)
        if kind in {"role_claim", "role_denial", "role_retraction"} and signal.role:
            if kind == "role_claim":
                self.active_roles[actor].add(signal.role)
                self.last_role[actor] = (signal.event_index, signal.role)
                self.last_role_index[(actor, signal.role)] = signal.event_index
            else:
                self.active_roles[actor].discard(signal.role)
                if kind == "role_retraction":
                    self.latest_notices.pop((actor, "role", targets, signal.role), None)
            self.role_topics.append((event.at, event.index, event.actor, signal.role, signal.actor))
        elif kind in {"role_report", "role_dispute", "possible_role", "possible_role_denial"} and signal.role and len(signal.targets)==1:
            self.role_topics.append((event.at, event.index, signal.targets[0], signal.role, signal.actor))
        if kind in {"check_claim", "possible_check"} and len(targets) == 1 and signal.origin:
            key = (actor, targets[0])
            prior = self.last_checks.get(key)
            self.last_checks[key] = signal
            self.check_by_target[targets[0]].append(signal)
            if not signal.result_cues and kind == "check_claim":
                self.pending_checks[actor] = (event.at, event.index, signal.targets, signal.target_basis)
            elif prior and prior.result_cues and signal.result_cues and prior.result_cues[0].family != signal.result_cues[0].family:
                if signal.linked_index is None:
                    signal = replace(signal, linked_index=prior.event_index,
                                     reason=signal.reason + "; differs from the earlier public version")
        if kind in DENIAL_KINDS and targets:
            self.latest_notices.pop((actor, "check", targets, signal.role), None)
            self.recent_corrections.append((event.at, signal))
        # Group only resolved, semantically identical repeats. A later
        # contradictory value, explicit cancellation or upgrade survives.
        if kind not in {"transition_whisper", "retrospective_check_candidate"} and (targets or signal.role):
            group = (actor, self._family(signal), targets, signal.role)
            meaning = (kind.endswith("denial") or kind in DENIAL_KINDS or kind in {"role_dispute", "role_retraction"},
                       tuple((cue.family, cue.negated) for cue in signal.result_cues), signal.origin)
            previous = self.latest_notices.get(group)
            repeated = previous and previous[0] == self.turn and previous[1] == meaning
            if repeated and (self.collapse_check_repeats or group[1] != "check"):
                old = previous[2]
                if old.level == "high" or signal.level != "high":
                    return replace(signal, level="context", linked_index=old.event_index,
                                   reason=signal.reason + "; repetition of the same public statement")
            self.latest_notices[group] = (self.turn, meaning, signal)
        if signal.level in {"high", "review"}:
            self.alerted_sources.add(signal.event_index)
        return signal

    def feed(self, event):
        if event.index <= self.last_index:
            raise ValueError("Events must be fed once in chronological log order")
        self.last_index = event.index
        if event.night_detail or event.kind == "private_chat":
            return ()
        original = self.base.feed(event)
        if event.kind == "turn":
            self.turn = max(self.turn, event.value or 0)
        elif event.kind == "phase":
            self.phase = event.reason
            if self.phase not in {"prepare", "day"}:
                self.seen_night = True
            if self.phase == "boss":
                self.boss_at = event.at
            if self.phase == "day":
                self.boss_at = None
        elif event.kind == "auto_night":
            self.phase, self.seen_night = "auto_night", True
        if event.kind in {"close", "auto_night"} or event.kind == "phase" and self.phase != "prepare":
            self.boundary_at, self.boundary_kind = event.at, event.kind
        plain = _plain(event.text) if event.kind == "chat" else ""
        structured = self._structured(event, plain, self._addresses(event.text), original) if event.kind == "chat" and event.actor else []
        decisions = [*structured, *(self._policy(s, event, plain, structured) for s in original)]
        return tuple(self._record(signal, event) for signal in decisions)
