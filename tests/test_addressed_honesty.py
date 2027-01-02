"""Regression tests for short addressed honesty claims."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from core.anti_check import CheckOptions, CheckSession
from core.critical_phrases import PhraseDetector, addressed_result, important_rows
from test_calc import PLAYERS, game


NAMES = (*PLAYERS, "Lich", "нубланчик", "Gaston тьмы")


class AddressedHonestyTests(unittest.TestCase):
    def test_nub_modifiers_in_addressed_and_named_results(self):
        names = (*NAMES, "Freya", "весельчакджо")
        initial = game(players=names)
        forms = (
            "дночиж", "нубочиж", "нублочиж", "нублочижик", "нублочиш",
            "дно-чиж", "нубло чиж", "нубский чиж", "чиж нубский",
            "чижик нубская", "чижнубский", "НУБЛОЧИЖ", "чиж нубский тоже",
        )
        for form in forms:
            with self.subTest(form=form):
                log = game("25:25 [Freya] to[весельчакджо] " + form, players=names)
                event = log.events[-1]
                detector = PhraseDetector(names)
                signals = [signal for row in log.events for signal in detector.feed(row)
                           if signal.event_index == event.index and signal.level in {"high", "review"}]
                self.assertTrue(any(signal.targets == ("весельчакджо",) and
                                    any(cue.family == "honest" for cue in signal.result_cues)
                                    for signal in signals), signals)
                self.assertIn(event.index, important_rows(log))
                self.assertIsNotNone(addressed_result(event, detector.roster))
                session = CheckSession(initial.game_id, CheckOptions("MAF"))
                session.update(initial, "Иван")
                self.assertEqual(session.update(log, "Иван"), ("Freya",))
                self.assertEqual(session.update(log, "Иван"), ())
                excluded = CheckSession(initial.game_id, CheckOptions("MAF", excluded={"Freya"}))
                excluded.update(initial, "Иван")
                self.assertEqual(excluded.update(log, "Иван"), ())

                named = game("25:25 [Freya] Лера " + form, players=names)
                self.assertIn(named.events[-1].index, important_rows(named))

    def test_nub_words_do_not_match_as_arbitrary_substrings_or_private_results(self):
        names = (*NAMES, "Freya", "весельчакджо")
        initial = game(players=names)
        for body in ("нубло", "нубланчик", "чижовник", "нублочих", "нубло чих", "нублочит", "нубло чит",
                     "чиж нубский?", "я нублочиж", "если нублочиж", "«нублочиж»",
                     "не нублочиж", "нублочиж шучу"):
            with self.subTest(body=body):
                log = game("25:25 [Freya] to[весельчакджо] " + body, players=names)
                session = CheckSession(initial.game_id, CheckOptions("MAF"))
                session.update(initial, "Иван")
                self.assertEqual(session.update(log, "Иван"), ())
        for prefix in ("private[весельчакджо]", "to[Неизвестный]"):
            log = game("25:25 [Freya] " + prefix + " нублочиж", players=names)
            session = CheckSession(initial.game_id, CheckOptions("MAF"))
            session.update(initial, "Иван")
            self.assertEqual(session.update(log, "Иван"), ())

        log = game("25:25 [Freya] to[весельчакджо] нублочиж",
                   players=(*names, "нублочиж"))
        self.assertIsNone(addressed_result(log.events[-1], PhraseDetector(log.players).roster))

    def test_encoded_html_reaches_highlighting_and_anticheck(self):
        initial = game(players=NAMES)
        for line, target in (
            ("00:16 [<b>Lich</b>] &#x74;o[<b>нубланчик</b>] мой мирчик", "нубланчик"),
            ("01:13 [<b>Lich</b>] &#x74;o[<b>Gaston тьмы</b>] ммир тож", "Gaston тьмы"),
        ):
            with self.subTest(line=line):
                log = game(line, players=NAMES)
                event = log.events[-1]
                self.assertEqual(event.actor, "Lich")
                signals = PhraseDetector(NAMES).feed(event)
                self.assertTrue(any(s.targets == (target,) and
                                    any(c.family == "honest" for c in s.result_cues)
                                    for s in signals))
                self.assertIn(event.index, important_rows(log))
                for whispers in (False, True):
                    session = CheckSession(initial.game_id, CheckOptions("MAF", whispers=whispers))
                    self.assertEqual(session.update(initial, "Иван"), ())
                    self.assertEqual(session.update(log, "Иван"), ("Lich",))
                    self.assertEqual(session.update(log, "Иван"), ())
                session = CheckSession(initial.game_id, CheckOptions("MAF", excluded={"Lich"}))
                session.update(initial, "Иван")
                self.assertEqual(session.update(log, "Иван"), ())

    def test_related_forms_and_non_results(self):
        for body in ("мой мирок", "мирочек тоже", "ммммир", "чижик тож", "маф тоже", "мирчик)"):
            with self.subTest(body=body):
                initial = game(players=NAMES)
                session = CheckSession(initial.game_id, CheckOptions("MAF"))
                session.update(initial, "Иван")
                self.assertEqual(session.update(game("01:13 [Lich] to[нубланчик] " + body,
                                                     players=NAMES), "Иван"), ("Lich",))
        for body in ("мой мир", "мой мирчик?", "мир тож?", "не мой мирчик",
                     "ты мой мирчик", "мой мирчик прекрасен", "«мир тож»",
                     "мир тож шучу", "мой маф", "мир тож to[Борис] маф"):
            with self.subTest(body=body):
                initial = game(players=NAMES)
                session = CheckSession(initial.game_id, CheckOptions("MAF"))
                session.update(initial, "Иван")
                self.assertEqual(session.update(game("01:13 [Lich] to[нубланчик] " + body,
                                                     players=NAMES), "Иван"), ())

    def test_private_and_unknown_addresses_are_not_recipients(self):
        initial = game(players=NAMES)
        for message in ("private[нубланчик] мой мирчик", "to[Неизвестный] мой мирчик",
                        "to[нубланчик] мой мирчик?"):
            session = CheckSession(initial.game_id, CheckOptions("MAF"))
            session.update(initial, "Иван")
            self.assertEqual(session.update(game("01:13 [Lich] " + message, players=NAMES), "Иван"), ())

    def test_archive_examples(self):
        names = (*NAMES, "Ellium", "MrSilver", "Problema", "reyals", "Zanzarah")
        for message in ("to[Ellium] мирчик)", "to[MrSilver] мирок тоже",
                        "to[Problema] мирок тоже", "to[reyals] мир тоже"):
            initial = game(players=names)
            session = CheckSession(initial.game_id, CheckOptions("MAF"))
            session.update(initial, "Иван")
            self.assertEqual(session.update(game("01:13 [Lich] " + message, players=names), "Иван"),
                             ("Lich",))
        initial = game(players=names)
        session = CheckSession(initial.game_id, CheckOptions("MAF"))
        session.update(initial, "Иван")
        self.assertEqual(session.update(game("01:13 [Lich] to[Zanzarah] я ммир", players=names), "Иван"), ())


if __name__ == "__main__":
    unittest.main()
