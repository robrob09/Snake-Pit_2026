"""Public, causal stop-list inference from police-turn results."""

from dataclasses import replace
import unittest

from core.vote_safety import VoteSafety
from test_log_parser import system
from test_vote_assist import ROSTER, state


NAMES = (*ROSTER, "Lich", "Кассирша узнала", "Джаяйяа")
FIRST = (system("58:10", "Ход комиссара."), "58:20 [Lich] to[Кассирша узнала] мир")
NEXT = ("Ход № 2.", system("59:00", "Наступил день."),
        system("59:10", "Ход комиссара."),
        system("59:20", "Наступила ночь. Ход мафии, маньяка."))
SECOND = "59:24 [Lich] to[Джаяйяа] ччч"


def game(*rows, **kwargs):
    return state(*rows, players=NAMES, **kwargs)


class PoliceAuthorStopListTests(unittest.TestCase):
    def test_4722877_first_result_after_dawn_protects_author_and_target(self):
        night = (FIRST[0], system("58:40", "Наступила ночь. Ход мафии, маньяка."),
                 system("58:55", "Внимание! Сейчас будет следующий ход."),
                 "Ход № 2.", system("59:00", "Наступил день. Честные люди ищут мафию."))
        row = "59:03 [Lich] to[Джаяйяа]————————— чиж"
        before = game(*night, role="Честный житель")
        after = game(*night, row, role="Честный житель")
        guard = VoteSafety()
        guard.set_mode_enabled("sequence", True)
        guard.observe(before)
        self.assertNotIn("Lich", guard.display()[1])
        self.assertTrue(guard.verify_scheduled(before, "Lich", after["log"], {}, mode="sequence"))
        guard.observe(after)
        self.assertCountEqual(guard.display()[1], ("Lich", "Джаяйяа"))
        guard.edit("101", "remove", "Lich")
        guard.observe(game(*night, row, "59:05 [Борис] привет"))
        self.assertEqual(guard.display()[1], ("Джаяйяа",))

    def test_first_direct_result_needs_public_police_phase_and_unambiguous_text(self):
        for separator in (" ", " - ", "——", " – "):
            with self.subTest(separator=separator):
                guard = VoteSafety()
                guard.observe(game(FIRST[0], NEXT[-1], f"59:23 [Lich] to[Джаяйяа]{separator}чиж"))
                self.assertIn("Lich", guard.display()[1])
        for rows in (
            (SECOND,),
            (FIRST[0], NEXT[-1], "59:23 [Lich] to[Джаяйяа] — чиж?"),
            (FIRST[0], NEXT[-1], "59:23 [Lich] to[Джаяйяа] — не чиж"),
            (FIRST[0], NEXT[-1], "59:23 [Lich] to[Lich] чиж"),
            (FIRST[0], "Ход № 2.", "Ход № 3.", NEXT[-1], SECOND),
        ):
            with self.subTest(rows=rows):
                guard = VoteSafety()
                guard.observe(game(*rows))
                self.assertNotIn("Lich", guard.display()[1])

    def test_two_weaker_reports_still_protect_author_in_distinct_turns(self):
        guard = VoteSafety()
        guard.observe(game(*FIRST, *NEXT[:-1], "59:12 [Lich] to[Джаяйяа] ччч"))
        self.assertIn("Lich", guard.display()[1])

    def test_two_distinct_turns_add_author_and_keep_manual_overrides(self):
        guard = VoteSafety()
        first = game(*FIRST)
        final = game(*FIRST, *NEXT, SECOND)
        guard.set_mode_enabled("sequence", True)
        guard.observe(first)
        self.assertNotIn("Lich", guard.display()[1])
        self.assertTrue(guard.verify_scheduled(first, "Lich", final["log"], {}, mode="sequence"))
        guard.observe(final)
        self.assertIn("Lich", guard.display()[1])
        self.assertTrue(guard.block_reason(final, "Lich", mode="sequence"))
        self.assertFalse(guard.block_reason(final, "Lich", mode="finish"))
        guard.edit("101", "remove", "Lich")
        self.assertNotIn("Lich", guard.display()[1])
        guard.edit("101", "reset")
        guard.set_marks("101", {"lich": "mafia"})
        self.assertNotIn("Lich", guard.display()[1])
        guard.set_marks("101", {})
        guard.edit("101", "auto_checks", False)
        self.assertNotIn("Lich", guard.display()[1])
        guard.edit("101", "auto_checks", True)
        self.assertIn("Lich", guard.display()[1])

    def test_one_turn_same_target_unobserved_and_other_speakers_do_not_qualify(self):
        cases = (
            (*FIRST, "58:21 [Lich] to[Джаяйяа] ччч"),
            (*FIRST, *NEXT, "59:24 [Lich] to[Кассирша узнала] мир"),
            (*FIRST, "Ход № 2.", system("59:00", "Наступил день."), SECOND),
            (*FIRST, *NEXT, "59:24 [Борис] to[Джаяйяа] ччч"),
            (*FIRST, *NEXT, "59:24 [Lich] to[Джаяйяа] ччч?"),
        )
        for rows in cases:
            with self.subTest(rows=rows):
                guard = VoteSafety()
                guard.observe(game(*rows))
                self.assertNotIn("Lich", guard.display()[1])

    def test_hidden_rows_and_non_city_player_do_not_trigger_auto_checks(self):
        final = game(*FIRST, *NEXT, SECOND)
        log = final["log"]
        hidden = replace(log.events[-1], night_detail=True)
        guard = VoteSafety()
        guard.observe(dict(final, log=replace(log, events=(*log.events[:-1], hidden))))
        self.assertNotIn("Lich", guard.display()[1])
        guard.observe(game(*FIRST, *NEXT, SECOND, role="Бандит"))
        self.assertNotIn("Lich", guard.display()[1])

    def test_later_police_denial_removes_inference(self):
        guard = VoteSafety()
        guard.observe(game(*FIRST, *NEXT, SECOND))
        self.assertIn("Lich", guard.display()[1])
        guard.observe(game(*FIRST, *NEXT, SECOND, "59:30 [Lich] я не ком"))
        self.assertNotIn("Lich", guard.display()[1])


if __name__ == "__main__":
    unittest.main()
