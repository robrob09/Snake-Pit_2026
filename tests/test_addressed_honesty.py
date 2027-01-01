"""Regression tests for short addressed honesty claims."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from core.anti_check import CheckOptions, CheckSession
from core.critical_phrases import PhraseDetector, important_rows
from test_calc import PLAYERS, game


NAMES = (*PLAYERS, "Lich", "нубланчик", "Gaston тьмы")


class AddressedHonestyTests(unittest.TestCase):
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
