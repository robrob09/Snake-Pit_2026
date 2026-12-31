import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QPushButton

from core.vote_safety import VoteSafety
from ui.anti_freeze_page import AntiFreezePage
from ui.language import Language
from ui.vote_assist_page import VoteAssistPage
from ui.vote_controls import PlayerDialog
from test_vote_assist import A, B, ME, state


class StopListUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_reaction_targets_populate_and_keep_selection(self):
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        game = state()
        page.vote_safety = VoteSafety()
        page.vote_safety.observe(game)
        page.set_presence_state(game)
        for mode in ("together", "follow", "join", "equalize"):
            card = page.watch_cards[mode]
            self.assertGreater(card.target.count(), 0)
            card.target.setCurrentIndex(card.target.findText(A))
            page.set_presence_state(game)
            self.assertEqual(card.target.currentText(), A)
            self.assertTrue(card.toggle.isEnabled())
            requests = []
            card.requested.connect(lambda mode, payload: requests.append(payload))
            card.toggle.click()
            self.assertEqual(requests[-1]["target"], A)

    def test_join_picker_and_protection_toggle_follow_the_current_role(self):
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        safety = page.vote_safety = VoteSafety()
        card = page.watch_cards["join"]
        self.assertEqual(card.title.text(), "Ход в игрока")
        for role, enabled in (("Честный", True), ("Маньяк", False), ("Адвокат", False)):
            with self.subTest(role=role):
                current = state(role=role)
                safety.observe(current)
                safety.edit("101", "add", A)
                page.set_presence_state(current)
                self.assertEqual(page.stop_list.enabled.isChecked(), enabled)
                self.assertEqual(card.target.findText(A) < 0, enabled)
                self.assertEqual(card.target.findText(ME), -1)
                self.assertGreaterEqual(page.watch_cards["follow"].target.findText(A), 0)
                page.stop_list.enabled.click()
                self.assertEqual(card.target.findText(A) >= 0, enabled)

    def test_chat_stop_list_filters_departures_and_resets_defaults(self):
        game = state()
        safety = VoteSafety()
        safety.observe(dict(game, statuses={B.casefold(): "jailed"}))
        page = AntiFreezePage(Language("ru"))
        self.addCleanup(page.close)
        page.vote_safety = safety
        page.set_presence_state(game)
        stop = page.stop_list
        self.assertEqual(stop.edit_button.text(), "Изменить")
        self.assertNotIn(B, safety.display()[0])
        stop._change("add", A)
        self.assertIn(A, safety.display()[1])
        stop._change("auto_team", False)
        stop._change("auto_checks", False)
        stop._change("enabled", False)

        def inspect_dialog(dialog):
            names = tuple(dialog.list.item(i).data(Qt.UserRole) for i in range(dialog.list.count()))
            self.assertNotIn(B, names)
            reset = next(b for b in dialog.findChildren(QPushButton)
                         if b.text() == "Сбросить к настройкам по умолчанию")
            reset.click()
            return 0

        with patch.object(PlayerDialog, "exec_", inspect_dialog):
            stop._edit()
        self.assertTrue(safety.enabled and safety.auto_team and safety.auto_checks)
        self.assertNotIn(A, safety.display()[1])
        self.assertFalse(safety.display()[4])
