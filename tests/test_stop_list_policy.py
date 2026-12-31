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
from test_vote_assist import A, B, ME, state


def at_phase(game, phase):
    timing = game["turn_timing"]
    return dict(game, turn_timing=replace(timing, phase=replace(timing.phase, name=phase)))


class StopListPolicyTests(unittest.TestCase):
    def test_role_and_action_matrix_for_manual_entries(self):
        # A listed target is protected from a citizen's harmful actions.
        # Checks, protection, and independent or hostile roles remain usable.
        cases = (
            ("Честный", True, True), ("Врач", True, False),
            ("Телохранитель", True, False), ("Шериф", True, True),
            ("Комиссар", False, False), ("Сержант", False, False),
            ("Бандит", False, False), ("Босс", False, False),
            ("Хулиган", False, False), ("Адвокат", False, False),
            ("Якудза", False, False), ("Ниндзя", False, False),
            ("Самурай", False, False), ("Маньяк", False, False),
            ("", True, True),
        )
        for role, day_blocked, night_blocked in cases:
            with self.subTest(role=role):
                game = state(role=role)
                rules = VoteSafety()
                rules.observe(game)
                rules.edit("101", "add", A)
                self.assertEqual(bool(rules.block_reason(game, A)), day_blocked)
                night = at_phase(game, "night")
                self.assertEqual(bool(rules.block_reason(night, A)), night_blocked)
                self.assertEqual(bool(rules.snapshot().reason(A, "night")), night_blocked)
                # Availability is independent of the stop-list exception.
                self.assertTrue(rules.block_reason(game, A, form={"statuses": {A.casefold(): "jailed"}}))
                self.assertTrue(rules.block_reason(game, A, form={"own_status": "frozen"}))

    def test_role_defaults_toggle_and_reset_for_each_faction(self):
        for role in ("Мафия", "Бандит", "Босс", "Хулиган", "Адвокат", "Якудза", "Ниндзя", "Самурай", "Маньяк"):
            with self.subTest(role=role):
                game = state(role=role)
                rules = VoteSafety()
                rules.observe(game)
                rules.edit("101", "add", A)
                self.assertFalse(rules.enabled)
                self.assertIn(A, rules.display()[1])
                self.assertFalse(rules.snapshot().reason(A))
                rules.edit("101", "enabled", True)
                rules.observe(dict(game, role=""))
                rules.observe(game)
                self.assertTrue(rules.enabled)
                self.assertTrue(rules.snapshot().reason(A))
                self.assertTrue(rules.block_reason(game, A))
                self.assertTrue(rules.verify_scheduled(game, A, game["log"], {}))
                rules.edit("101", "reset")
                self.assertFalse(rules.enabled)
                self.assertNotIn(A, rules.display()[1])

    def test_role_discovery_and_party_changes_restore_the_correct_default(self):
        rules = VoteSafety()
        game = state(role="")
        rules.observe(game)
        self.assertTrue(rules.enabled)
        rules.observe(dict(game, visible_roles={ME.casefold(): "mafia"}))
        self.assertFalse(rules.enabled)
        rules.observe(state(role="Честный", game_id="102"))
        self.assertTrue(rules.enabled)
        rules.edit("102", "enabled", False)
        rules.observe(state(role="Честный", game_id="102"))
        self.assertFalse(rules.enabled)
        rules.observe(state(role="Честный", game_id="103"))
        self.assertTrue(rules.enabled)

    def test_automatic_entries_and_scheduled_checks_use_the_same_policy(self):
        for role, blocked in (("Честный", True), ("Врач", True), ("Комиссар", False),
                              ("Мафия", False), ("Якудза", False), ("Маньяк", False)):
            with self.subTest(role=role):
                initial = state(role=role)
                fresh = state("58:01 [Борис] я врач", role=role)
                rules = VoteSafety()
                rules.observe(initial)
                self.assertEqual(bool(rules.verify_scheduled(initial, A, fresh["log"], {})), blocked)
                rules.observe(fresh)
                if role in {"Честный", "Врач", "Комиссар"}:
                    self.assertIn(A, rules.display()[1])
                self.assertEqual(bool(rules.block_reason(fresh, A)), blocked)
                if role == "Врач":
                    self.assertFalse(rules.block_reason(at_phase(fresh, "night"), A))
                    self.assertFalse(rules.verify_scheduled(fresh, A, fresh["log"], {}, action="night"))

    def test_hostile_mark_resolves_public_claim_but_manual_protection_wins_for_citizens(self):
        game = state("58:01 [Борис] я врач")
        rules = VoteSafety()
        rules.observe(game)
        self.assertTrue(rules.block_reason(game, A))
        rules.set_marks("101", {A.casefold(): "mafia"})
        self.assertFalse(rules.block_reason(game, A))
        rules.edit("101", "add", A)
        self.assertTrue(rules.block_reason(game, A))
        rules.edit("101", "remove", A)
        self.assertFalse(rules.block_reason(game, A))

    def test_contradictory_check_does_not_protect_a_claimant(self):
        game = state("58:01 [Борис] я врач", "58:02 [Вера] проверка Борис маф")
        rules = VoteSafety()
        rules.observe(game)
        self.assertFalse(rules.block_reason(game, A))

    def test_night_action_is_resolved_and_unavailable_targets_remain_blocked(self):
        game = at_phase(state(role="Врач"), "night")
        self.assertEqual(action_for_state(game), "doctor")
        rules = VoteSafety()
        rules.observe(game)
        rules.edit("101", "add", A)
        self.assertFalse(rules.block_reason(game, A))
        rules.enabled = False
        self.assertTrue(rules.block_reason(game, A, form={"statuses": {A.casefold(): "dead"}}))

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_sequence_picker_uses_selected_action_and_finish_uses_current_phase(self):
        game = state(role="Врач")
        rules = VoteSafety()
        rules.observe(game)
        rules.edit("101", "add", A)
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        page.vote_safety = rules
        page.set_presence_state(game)
        self.assertEqual(page.targets_combo.findText(A), -1)
        self.assertEqual(page.finish_target_combo.findText(A), -1)
        page.phase_combo.setCurrentIndex(page.phase_combo.findData("doctor"))
        page.targets_combo.setCurrentIndex(page.targets_combo.findText(A))
        page._add()
        self.assertEqual(page.queue_targets, [A])
        self.assertEqual(page.queue_actions, ["doctor"])
        self.assertTrue(page.start_button.isEnabled())
        page.set_presence_state(at_phase(game, "night"))
        self.assertGreaterEqual(page.finish_target_combo.findText(A), 0)
        rules.edit("101", "add", B)
        page._protection_changed()
        self.assertTrue(page.start_button.isEnabled())
