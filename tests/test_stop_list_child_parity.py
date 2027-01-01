"""The boss's child is a city player with immunity to mafia night actions."""

import os
import unittest
from dataclasses import replace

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


def game(result="всб", role="Бандит"):
    return state(system("58:01", "Ход комиссара."),
                 system("58:02", "Наступила ночь. Ход мафии, маньяка."),
                 f"58:03 [Кассирша узнала] to[{TARGET}] {result}", players=NAMES, role=role)


class ChildTargetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_no_automatic_stop_entry_and_only_mafia_night_is_blocked(self):
        for role in ("Честный", "Врач", "Комиссар", "Бандит", "Босс", "Маньяк", "Хулиган", "Якудза"):
            for result in ("всб", "вдб", "внебрачный сын босса"):
                with self.subTest(role=role, result=result):
                    current = game(result, role)
                    guard = VoteSafety()
                    guard.observe(current)
                    guard.set_mode_enabled("sequence", True)
                    self.assertNotIn(TARGET, guard.display()[1])
                    self.assertFalse(guard.block_reason(current, TARGET, action="day", mode="sequence"))
                    mafia = role in ("Бандит", "Босс")
                    for action in ("night", "mafia", "boss"):
                        self.assertEqual(bool(guard.block_reason(current, TARGET, action=action, mode="sequence")), mafia)
                    self.assertFalse(guard.block_reason(current, TARGET, action="maniac", mode="sequence"))
                    guard.set_mode_enabled("sequence", False)
                    self.assertEqual(bool(guard.block_reason(current, TARGET, action="night", mode="sequence")), mafia)

    def test_visible_role_and_manual_stop_list(self):
        current = state(players=NAMES, role="Бандит")
        guard = VoteSafety()
        guard.observe(current)
        guard.set_mode_enabled("finish", True)
        form = {"visible_roles": {TARGET: "ВДБ"}}
        self.assertFalse(guard.block_reason(current, TARGET, form=form, action="day", mode="finish"))
        self.assertTrue(guard.block_reason(current, TARGET, form=form, action="mafia", mode="finish"))
        guard.edit("101", "add", TARGET)
        self.assertTrue(guard.block_reason(current, TARGET, form=form, action="day", mode="finish"))
        guard.edit("101", "remove", TARGET)
        self.assertTrue(guard.block_reason(current, TARGET, form=form, action="mafia", mode="finish"))

    def test_ui_has_no_special_line_and_filters_by_action(self):
        language = Language("ru")
        widget = StopList(language)
        page = VoteAssistPage({}, language)
        self.addCleanup(widget.close)
        self.addCleanup(page.close)
        current = game(role="Босс")
        timing = current["turn_timing"]
        current = dict(current, turn_timing=replace(timing, phase=replace(timing.phase, name="day")))
        guard = page.vote_safety = VoteSafety()
        guard.observe(current)
        widget.refresh(guard, "101")
        self.assertFalse(hasattr(widget, "child_note"))
        self.assertFalse(hasattr(page, "finish_role"))
        page.set_presence_state(current)
        self.assertGreaterEqual(page.finish_target_combo.findText(TARGET), 0)
        page.phase_combo.setCurrentIndex(page.phase_combo.findData("boss"))
        self.assertLess(page.targets_combo.findText(TARGET), 0)
        page.phase_combo.setCurrentIndex(page.phase_combo.findData("mafia"))
        self.assertLess(page.targets_combo.findText(TARGET), 0)
        page.phase_combo.setCurrentIndex(page.phase_combo.findData("day"))
        self.assertGreaterEqual(page.targets_combo.findText(TARGET), 0)
        timing = current["turn_timing"]
        night = dict(current, turn_timing=replace(timing, phase=replace(timing.phase, name="night")))
        page.set_presence_state(night)
        self.assertLess(page.finish_target_combo.findText(TARGET), 0)


if __name__ == "__main__":
    unittest.main()
