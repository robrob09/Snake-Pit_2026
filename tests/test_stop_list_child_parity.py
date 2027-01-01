"""The boss's child follows the same protection rules as a citizen."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from core.vote_safety import VoteSafety
from ui.language import Language
from ui.vote_assist_page import VoteAssistPage
from ui.vote_controls import StopList
from test_log_parser import system
from test_vote_assist import ROSTER, state


NAMES = (*ROSTER, "Кассирша узнала", "дед мороз")
TARGET = "дед мороз"


def game(result="всб", role="Честный"):
    return state(system("58:01", "Ход комиссара."),
                 system("58:02", "Наступила ночь. Ход мафии, маньяка."),
                 f"58:03 [Кассирша узнала] to[{TARGET}] {result}", players=NAMES, role=role)


class ChildParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_chat_check_matches_citizen_for_each_side(self):
        for role in ("Честный", "Врач", "Бандит", "Босс", "Якудза", "Маньяк"):
            for result in ("всб", "вдб", "внебрачный сын босса", "мир"):
                with self.subTest(role=role, result=result):
                    current = game(result, role)
                    guard = VoteSafety()
                    guard.observe(current)
                    guard.set_mode_enabled("sequence", True)
                    city = role in ("Честный", "Врач")
                    self.assertIn(TARGET, guard.display()[0])
                    self.assertEqual(TARGET in guard.display()[1], city)
                    self.assertEqual(bool(guard.block_reason(current, TARGET, mode="sequence")), city)
                    self.assertFalse(guard.block_reason(current, TARGET, mode="finish"))
                    guard.edit("101", "add", TARGET)
                    self.assertTrue(guard.block_reason(current, TARGET, mode="sequence"))
                    guard.edit("101", "remove", TARGET)
                    self.assertFalse(guard.block_reason(current, TARGET, mode="sequence"))

    def test_visible_child_and_personal_marks_follow_city_rules(self):
        current = state(players=NAMES)
        guard = VoteSafety()
        guard.observe(current)
        guard.set_mode_enabled("sequence", True)
        form = {"visible_roles": {TARGET: "ВДБ"}}
        self.assertTrue(guard.block_reason(current, TARGET, form=form, mode="sequence"))
        guard.set_marks("101", {TARGET: "mafia"})
        self.assertFalse(guard.block_reason(current, TARGET, form=form, mode="sequence"))
        self.assertIn(TARGET, guard.snapshot("sequence", form=form).mafia)

    def test_protected_target_is_removed_from_city_action_choices(self):
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        for role, protected in (("Честный", True), ("Бандит", False)):
            current = game(role=role)
            guard = page.vote_safety = VoteSafety()
            guard.observe(current)
            guard.set_mode_enabled("sequence", True)
            guard.set_mode_enabled("finish", True)
            page.set_presence_state(current)
            self.assertEqual(page.targets_combo.findText(TARGET) < 0, protected)
            self.assertEqual(page.finish_target_combo.findText(TARGET) < 0, protected)

    def test_stop_list_shows_chat_report_and_protects_it(self):
        language = Language("ru")
        widget = StopList(language)
        self.addCleanup(widget.close)
        guard = VoteSafety()
        guard.observe(game())
        widget.refresh(guard, "101")
        self.assertIn(TARGET, guard.display()[1])
        self.assertFalse(widget.child_note.isHidden())
        self.assertIn(TARGET, widget.child_note.text())
        self.assertIn("Проверка в чате", widget.child_note.text())
        language.select("en")
        self.assertIn("Chat check", widget.child_note.text())
        guard.observe(state(players=NAMES, game_id="102"))
        widget.refresh(guard, "102")
        self.assertTrue(widget.child_note.isHidden())


if __name__ == "__main__":
    unittest.main()
