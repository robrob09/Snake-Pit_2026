import os
import sys
import unittest
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from PyQt5.QtWidgets import QApplication
from core.vote_safety import VoteSafety, action_for_state
from ui.language import Language
from ui.vote_assist_page import VoteAssistPage
from test_vote_assist import A, B, state


MODES = ("sequence", "finish", "reply", "together", "join", "follow", "equalize")


def at_phase(game, phase):
    timing = game["turn_timing"]
    return dict(game, turn_timing=replace(timing, phase=replace(timing.phase, name=phase)))


class StopListPolicyTests(unittest.TestCase):
    def test_all_roles_start_with_every_mode_unprotected(self):
        for role in ("", "Честный", "Врач", "Комиссар", "Сержант", "Шериф", "Бандит", "Босс",
                     "Хулиган", "Адвокат", "Якудза", "Ниндзя", "Самурай", "Маньяк"):
            with self.subTest(role=role):
                game = state(role=role)
                rules = VoteSafety()
                rules.observe(game)
                rules.edit("101", "add", A)
                self.assertIn(A, rules.display()[1])
                for mode in MODES:
                    self.assertFalse(rules.mode_enabled(mode))
                    self.assertFalse(rules.block_reason(game, A, mode=mode))
                rules.edit("101", "mode_enabled", ("finish", True))
                self.assertTrue(rules.block_reason(game, A, mode="finish"))
                self.assertTrue(rules.verify_scheduled(game, A, game["log"], {}, mode="finish"))
                for mode in MODES:
                    if mode != "finish":
                        self.assertFalse(rules.block_reason(game, A, mode=mode))
                rules.observe(dict(game, role=""))
                rules.observe(game)
                self.assertTrue(rules.mode_enabled("finish"))
                rules.edit("101", "reset")
                self.assertTrue(rules.mode_enabled("finish"))
                self.assertNotIn(A, rules.display()[1])

    def test_enabled_protection_covers_actions_and_availability_is_always_checked(self):
        for role in ("Честный", "Врач", "Телохранитель", "Шериф", "Комиссар", "Сержант", "Бандит", "Маньяк"):
            with self.subTest(role=role):
                game = state(role=role)
                rules = VoteSafety()
                rules.observe(game)
                rules.edit("101", "add", A)
                rules.set_mode_enabled("sequence", True)
                self.assertTrue(rules.block_reason(game, A, mode="sequence"))
                self.assertTrue(rules.snapshot("sequence").reason(A, "night"))
                self.assertTrue(rules.block_reason(game, A, form={"statuses": {A.casefold(): "jailed"}}))
                self.assertTrue(rules.block_reason(game, A, form={"own_status": "frozen"}))
        doctor = at_phase(state(role="Врач"), "night")
        self.assertEqual(action_for_state(doctor), "doctor")

    def test_fresh_chat_and_manual_overrides_only_block_enabled_mode(self):
        initial = state()
        fresh = state("58:01 [Борис] я врач")
        rules = VoteSafety()
        rules.observe(initial)
        rules.set_mode_enabled("join", True)
        self.assertTrue(rules.verify_scheduled(initial, A, fresh["log"], {}, mode="join"))
        self.assertFalse(rules.verify_scheduled(initial, A, fresh["log"], {}, mode="finish"))
        rules.observe(fresh)
        self.assertTrue(rules.block_reason(fresh, A, mode="join"))
        rules.set_marks("101", {A.casefold(): "mafia"})
        self.assertFalse(rules.block_reason(fresh, A, mode="join"))
        rules.edit("101", "add", A)
        self.assertTrue(rules.block_reason(fresh, A, mode="join"))
        rules.edit("101", "remove", A)
        self.assertFalse(rules.block_reason(fresh, A, mode="join"))

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_mode_controls_are_independent_and_filter_their_own_targets(self):
        game = state(role="Честный")
        rules = VoteSafety()
        rules.observe(game)
        rules.edit("101", "add", A)
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        page.vote_safety = rules
        page.set_presence_state(game)
        self.assertGreaterEqual(page.targets_combo.findText(A), 0)
        page.sequence_protection.click()
        self.assertEqual(page.targets_combo.findText(A), -1)
        self.assertGreaterEqual(page.finish_target_combo.findText(A), 0)
        page.watch_cards["join"].protection.click()
        self.assertEqual(page.watch_cards["join"].target.findText(A), -1)
        self.assertGreaterEqual(page.watch_cards["together"].target.findText(A), 0)
        page.finish_protection.click()
        self.assertEqual(page.finish_target_combo.findText(A), -1)
        page.sequence_protection.click()
        self.assertGreaterEqual(page.targets_combo.findText(A), 0)
        self.assertTrue(rules.mode_enabled("finish"))
        self.assertGreaterEqual(page.watch_cards["follow"].target.findText(B), 0)
