import unittest
from collections import Counter
from itertools import product

from test_find_freeze import DAY_1, transcript
from test_freeze_evidence import JUSTICE, RISING_SUN, TWILIGHT, WAITING, clock, event_at

from core.freeze import build_freeze_timeline
from ui.find_freeze_page import _summary
from ui.language import Language


BOSS_AT = 59 * 60 + 20
DURATIONS = (0, 1, 25, 56, 57, 59, 60, 61)
PUBLIC = Language("ru")
PLAYERS = ("Борис", "Вера", "Глеб", "Анна", "Даша", "Егор")
NIGHT_PHASES = (
    (TWILIGHT, "Ход мафии, врача и маньяка."),
    (WAITING, "Ход мафии."),
    (RISING_SUN, "Ход ниндзя и самурая."),
    (JUSTICE, "Ход адвоката."),
)


def as_result(view):
    assessment = view.assessment
    return (
        {p.name for p in assessment.confirmed},
        {p.name for p in assessment.possible},
        {p.name: p.confirmed for p in assessment.eliminated},
        assessment.absence_possible,
    )


def assert_display(test, view, roster, expected):
    test.assertEqual(as_result(view), expected)
    exact, possible, removed, _ = expected
    shown = exact | possible | removed.keys()
    text, cards = _summary(view, roster, PUBLIC.text)
    test.assertEqual(set(cards), shown)
    test.assertEqual({name for name in roster if f"[{name}]" in text}, shown)


class FreezeActivityBoundaryTests(unittest.TestCase):
    def test_recorded_target_can_speak_between_the_hidden_action_and_the_announcement(self):
        # Game 4460214, turn 4. The hidden action and chat share a timestamp.
        players = ("Лафиэль", "Maneskin", "Борис", "Вера", "Глеб", "Даша")
        rows = [
            "Ход № 4.", event_at(13 * 60 + 6, "Наступил день."),
            event_at(14 * 60 + 57, "Ход комиссара."),
            event_at(16 * 60 + 32, "Наступила ночь. Ход босса."),
            event_at(16 * 60 + 51, "Босс Лафиэль морозит Maneskin."),
            "16:51 [Maneskin] здесь",
            event_at(16 * 60 + 53, "Ход мафии, маньяка."),
        ]
        log = transcript(rows, players=players, game_id=4460214)
        public = build_freeze_timeline(log, public_only=True).upcoming.view
        self.assertIn("Maneskin", {player.name for player in public.assessment.possible})
        recorded = build_freeze_timeline(log).upcoming.view
        self.assertEqual(as_result(recorded), ({"Maneskin"}, set(), {}, False))

        # The same public message after the announcement has the opposite effect.
        later = transcript([*rows[:-2], rows[-1], "16:53 [Maneskin] здесь"], players=players)
        after = build_freeze_timeline(later, public_only=True).upcoming.view
        self.assertNotIn("Maneskin", {player.name for player in after.assessment.possible})

    def test_previous_target_can_whisper_at_the_next_boss_opening_and_be_frozen_again(self):
        # Game 4644544, nights 2 and 3. The first whisper follows the second opening.
        players = ("Yurach", "Меня", "Varis", "Шпилька", "equi_libre", "Борис")
        rows = [
            "Ход № 2.", event_at(9 * 60 + 27, "Наступил день."),
            event_at(11 * 60 + 41, "Наступила ночь. Ход босса."),
            event_at(12 * 60 + 14, "Босс Yurach морозит Меня."),
            event_at(12 * 60 + 15, "Ход мафии, врача и маньяка."),
            "Ход № 3.", event_at(13 * 60 + 45, "Наступил день."),
            event_at(15 * 60 + 51, "Наступила ночь. Ход босса."),
            event_at(15 * 60 + 51, "Меня что-то шепнула Varis."),
            event_at(16 * 60 + 10, "Босс Yurach морозит Меня."),
            event_at(16 * 60 + 11, "Ход мафии, врача и маньяка."),
        ]
        log = transcript(rows, street=TWILIGHT, players=players, game_id=4644544)
        public = build_freeze_timeline(log, public_only=True)
        for view in (public.current, public.upcoming.view):
            self.assertIn("Меня", {player.name for player in view.assessment.possible})
        recorded = build_freeze_timeline(log)
        for view in (recorded.current, recorded.upcoming.view):
            self.assertEqual(as_result(view), ({"Меня"}, set(), {}, False))

    def test_chat_and_whisper_before_after_and_at_the_ordered_transition(self):
        for (street, phase), elapsed, mode, relative in product(NIGHT_PHASES, DURATIONS, ("chat", "whisper"), (-1, 0, 1, 2)):
            with self.subTest(street=street, elapsed=elapsed, mode=mode, relative=relative):
                opening = event_at(BOSS_AT, "Наступила ночь. Ход босса.")
                crossing = BOSS_AT + elapsed
                at = crossing - 1 if relative == -1 else crossing + (relative == 2)
                activity = f"{clock(at)} [Вера] тут" if mode == "chat" else event_at(at, "Вера что-то шепнула Глеб.")
                announce = event_at(crossing, phase)
                messages = (activity, announce) if relative < 1 else (announce, activity)
                if at < BOSS_AT:
                    rows = [*DAY_1, activity, opening, announce]
                else:
                    rows = [*DAY_1, opening, *messages]
                log = transcript(rows, street=street, players=PLAYERS, roles="босс, мафия, внебрачное дитя босса")
                timeline = build_freeze_timeline(log, public_only=True)
                remaining = set(PLAYERS) - ({"Вера"} if relative > 0 else set())
                expected = set(), remaining, {}, elapsed >= 57
                assert_display(self, timeline.upcoming.view, log.players, expected)
                self.assertEqual(timeline.current.status, "waiting")

    def test_night_activity_survives_the_new_day_but_does_not_change_the_previous_window(self):
        for (street, phase), elapsed, side, same_second in product(NIGHT_PHASES, DURATIONS, ("before", "after"), (False, True)):
            with self.subTest(street=street, elapsed=elapsed, side=side, same_second=same_second):
                finish = BOSS_AT + elapsed
                day = finish + 30
                next_boss = day + 120
                chat_at = next_boss if same_second else next_boss + (-1 if side == "before" else 1)
                chat = f"{clock(chat_at)} [Вера] тут"
                opens = event_at(next_boss, "Наступила ночь. Ход босса.")
                boundary = (chat, opens) if side == "before" else (opens, chat)
                rows = [
                    *DAY_1, event_at(BOSS_AT, "Наступила ночь. Ход босса."), event_at(finish, phase),
                    "Ход № 2.", event_at(day, "Наступил день."),
                    event_at(next_boss - 6, "Ход комиссара."),
                    *boundary,
                    event_at(next_boss + 7, phase),
                ]
                log = transcript(rows, street=street, players=PLAYERS, roles="босс, мафия, внебрачное дитя босса")
                timeline = build_freeze_timeline(log, public_only=True)
                previous = set(PLAYERS) - ({"Вера"} if side == "before" else set())
                assert_display(self, timeline.current, log.players, (set(), previous, {}, elapsed >= 57))
                assert_display(self, timeline.upcoming.view, log.players, (set(), set(PLAYERS), {}, False))


def possible_at_closure(street, voters, ballots, options, ending):
    """Try each candidate and the no-freeze outcome against the public ballots."""
    for candidate in options:
        without_vote = set(voters) - ballots.keys() - {candidate}
        if ending == "timer" and not without_vote:
            continue
        if ending == "early" and without_vote:
            scores = Counter(ballots.values())
            winner = max(scores, key=scores.get)
            if street == TWILIGHT:
                if scores[winner] <= (len(ballots) + len(without_vote)) // 2:
                    continue
            else:
                # Check the final tally if every spare ballot goes to each rival.
                for rival in set(voters) - {winner}:
                    if scores[rival] + len(without_vote) >= scores[winner]:
                        break
                else:
                    yield candidate
                continue
        yield candidate


class FreezeClosureMatrixTests(unittest.TestCase):
    def test_sixth_hit_would_close_game_4720586_if_a_living_player_were_frozen(self):
        # Turn 2 began with 12 living players. The seventh hit was accepted five
        # seconds after the sixth on the same target. Other public chat is omitted.
        roster = ("kaizer", "HUGO", "Ирэн на белой Ауди", "_ИМПЕРАТОР_", "slavikoff777", "чичич",
                  "Ирландец", "poverty", "лютый", "Кофе с собой", "мамай", "flop", "весельчакджо")
        morning = [
            *DAY_1, event_at(205, "Наступила ночь. Ход босса."),
            event_at(264, "Ход мафии, врача, маньяка."), "05:13 [весельчакджо] .", "05:13 [poverty] .",
            event_at(318, "Врач весельчакджо убит."), "Ход № 2.", event_at(318, "Наступил день."),
        ]
        hits = [
            event_at(at, f"{name} нанёс удар по репутации жителя города _ИМПЕРАТОР_ −{damage}")
            for name, at, damage in (("мамай", 337, 7), ("flop", 364, 6), ("Кофе с собой", 368, 6),
                                     ("Ирландец", 377, 5), ("poverty", 386, 6), ("лютый", 387, 3))
        ]
        hits.insert(1, event_at(357, "_ИМПЕРАТОР_ нанёс удар по репутации жителя города мамай −3"))
        hits.insert(5, "06:18 [Ирэн на белой Ауди] .")
        warning = event_at(393, "Внимание! Сейчас будет следующий ход.")
        finish = [
            event_at(400, "Бандит _ИМПЕРАТОР_ имеет очень низкую репутацию в городе. Он отправляется в тюрьму."),
            event_at(400, "Ход комиссара."), event_at(443, "Наступила ночь. Ход босса."),
            event_at(454, "Ход мафии, маньяка."), "Ход № 3.", event_at(481, "Наступил день."),
        ]
        for gap in (None, 0, 1, 2, 3, 5):
            for silent_victim in (False, True):
                with self.subTest(gap=gap, silent_victim=silent_victim):
                    rows = list(morning)
                    if silent_victim:
                        rows.remove("05:13 [весельчакджо] .")
                        rows[-3] = event_at(318, "Честный весельчакджо убит.")
                    rows.extend(hits)
                    if gap is not None:
                        rows.append(event_at(387 + gap, "HUGO нанёс удар по репутации жителя города _ИМПЕРАТОР_ −6"))
                    for tail in ([], [warning, *finish]):
                        log = transcript([*rows, *tail], game_id=4720586, street=TWILIGHT, players=roster, roles=None)
                        view = build_freeze_timeline(log, public_only=True).turns[1].view
                        if gap == 5:
                            self.assertEqual(view.assessment.possible, ())
                            self.assertEqual(view.assessment.no_freeze, not silent_victim)
                            if not silent_victim:
                                self.assertEqual(view.status, "no_freeze_by_votes")
                                self.assertEqual(_summary(view, roster, PUBLIC.text), (
                                    "Мороза не было. При морозе ход закрылся бы раньше.", {},
                                ))
                        else:
                            expected = {"kaizer", "slavikoff777", "чичич"}
                            if gap is None:
                                expected.add("HUGO")
                            self.assertEqual({player.name for player in view.assessment.possible}, expected)
                            self.assertFalse(view.assessment.no_freeze)
                        self.assertEqual({p.name for p in view.assessment.eliminated},
                                         {"весельчакджо"} if silent_victim else set())

    def test_vote_after_an_early_warning_clears_its_author_without_proving_the_reason(self):
        victim = "Погибший"
        remaining = "Егор"
        roster = (*PLAYERS, victim)
        for street, boss_elapsed, victim_spoke, lead in product(
            (WAITING, TWILIGHT), (6, 59), (False, True), (-1, 0, 1, 3),
        ):
            with self.subTest(street=street, boss_elapsed=boss_elapsed, victim_spoke=victim_spoke, lead=lead):
                boss_closed = BOSS_AT + boss_elapsed
                day = boss_closed + 30
                warning_at = day + 45
                rows = [
                    *DAY_1, event_at(BOSS_AT, "Наступила ночь. Ход босса."),
                    event_at(boss_closed, "Ход мафии."),
                ]
                if victim_spoke:
                    rows.append(f"{clock(boss_closed + 1)} [{victim}] здесь")
                rows.extend((event_at(boss_closed + 10, f"Честный {victim} убит."),
                             "Ход № 2.", event_at(day, "Наступил день.")))
                votes = []
                for index, (actor, target) in enumerate(zip(PLAYERS[:-1], PLAYERS[1:])):
                    action = (f"{actor} нанёс удар по репутации жителя города {target} −3" if street == TWILIGHT
                              else f"{actor} хочет отправить в тюрьму {target}")
                    votes.append(event_at(day + 20 if index < 4 else warning_at + lead, action))
                warning = event_at(warning_at, "Внимание! Сейчас будет следующий ход.")
                votes.insert(-1 if lead >= 0 else len(votes), warning)
                pending = [*rows, *votes]
                settings = dict(street=street, players=roster, roles="босс, мафия, внебрачное дитя босса")
                result = build_freeze_timeline(transcript(pending, **settings), public_only=True).current
                absence = boss_elapsed == 59
                exact_without_tally = not absence and victim_spoke
                expected = (
                    ({remaining} if exact_without_tally else set()), (set() if exact_without_tally else {remaining}),
                    {} if victim_spoke else {victim: False}, absence,
                )
                assert_display(self, result, roster, expected)

                settled = transcript([*pending, event_at(warning_at + 7, "Ход комиссара.")], **settings)
                result = build_freeze_timeline(settled, public_only=True).current
                assert_display(self, result, roster, ({remaining}, set(), {}, False) if lead <= 0 else expected)

    def test_day_closure_with_live_candidates_and_a_possible_night_victim(self):
        checked = 0
        for street, size, silent, elapsed, victim, ending in product(
            (WAITING, TWILIGHT), range(5, 13), (1, 2, 3), (6, 59),
            ("absent", "silent victim", "spoke before death"), ("open", "early", "timer"),
        ):
            voters = tuple(f"Игрок {index}" for index in range(size))
            voting = voters[:-silent]
            victim_name = "Погибший"
            roster = (*voters, victim_name) if victim != "absent" else voters
            close_boss = BOSS_AT + elapsed
            day = close_boss + 30
            rows = [*DAY_1, event_at(BOSS_AT, "Наступила ночь. Ход босса."), event_at(close_boss, "Ход мафии.")]
            if victim != "absent":
                if victim == "spoke before death":
                    rows.append(f"{clock(close_boss)} [{victim_name}] здесь")
                rows.append(event_at(close_boss + 10, f"Честный {victim_name} убит."))
            rows.extend(("Ход № 2.", event_at(day, "Наступил день.")))
            possibilities = set(voters[-silent:])
            if victim == "silent victim":
                possibilities.add(victim_name)
            if elapsed >= 57:
                possibilities.add(None)
            for lead in range(1, len(voting) + 1):
                ballots = {name: voters[-1] if index < lead else voters[0] for index, name in enumerate(voting)}
                expected = set(possible_at_closure(street, voters, ballots, possibilities, ending))
                if not expected:
                    # The generated server outcome would contradict every hypothesis.
                    continue
                with self.subTest(street=street, size=size, silent=silent, lead=lead, elapsed=elapsed, victim=victim, ending=ending):
                    moves = []
                    for actor, target in ballots.items():
                        action = (f"{actor} нанёс удар по репутации жителя города {target} −3" if street == TWILIGHT
                                  else f"{actor} хочет отправить в тюрьму {target}")
                        moves.append(event_at(day + 14, action))
                    if ending != "open":
                        warning = day + (118 if ending == "timer" else 14)
                        notice = event_at(warning, "Внимание! Сейчас будет следующий ход.")
                        if ending == "early":
                            moves.insert(-1, notice)
                        else:
                            moves.append(notice)
                        moves.append(event_at(warning + 7, "Ход комиссара."))
                    log = transcript([*rows, *moves], street=street, players=roster, roles="босс, мафия, внебрачное дитя босса")
                    absence = None in expected
                    names = expected - {None}
                    certain = len(names) == 1 and not absence
                    living = names - {victim_name}
                    removed = {victim_name: certain} if victim_name in names else {}
                    assert_display(self, build_freeze_timeline(log, public_only=True).current, roster,
                                   (living if certain else set(), set() if certain else living, removed, absence))
                    checked += 1
        self.assertGreater(checked, 3000)
