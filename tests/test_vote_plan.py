import os
import sys
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from PyQt5.QtWidgets import QApplication
from core.day_watch import DayWatchWorker
from core.vote_safety import VoteSafety
from core.workers import FastVoteWorker
from ui.language import Language
from ui.vote_assist_page import VoteAssistPage
from test_vote_assist import A, B, C, ME, state, vote


class VotePlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_sequence_and_finish_and_day_modes_are_independent(self):
        current = state(role="Босс")
        current["finish_off_targets"] = tuple(option["name"] for option in current["options"])
        safety = VoteSafety()
        safety.observe(current)
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        page.vote_safety = safety
        page.set_presence_state(current)
        page.targets_combo.setCurrentIndex(page.targets_combo.findText(A))
        page._add()
        page.phase_combo.setCurrentIndex(page.phase_combo.findData("boss"))
        page.targets_combo.setCurrentIndex(page.targets_combo.findText(B))
        page._add()
        self.assertEqual(page.queue_actions, ["day", "boss"])
        self.assertEqual(page.queue_targets, [A, B])
        page.set_sequence_running(True)
        page.finish_target_combo.setCurrentIndex(page.finish_target_combo.findText(C))
        self.assertTrue(page._can_finish())
        page.set_finish_running(True)
        page.set_watch_state("reply", True, "Watching for new votes.")
        page.set_watch_state("follow", True, "Watching for new votes.")
        page.set_sequence_running(False)
        self.assertTrue(page._finish_running)
        self.assertTrue(page.watch_cards["reply"].active)
        self.assertTrue(page.watch_cards["follow"].active)

    def test_only_one_vote_is_sent_when_reply_join_and_follow_match_the_same_poll(self):
        for reply, expected in ((True, C), (False, B)):
            with self.subTest(reply=reply):
                self._check_day_priority(reply, expected)

    def _check_day_priority(self, reply, expected):
        initial = state()
        safety = VoteSafety()
        safety.observe(initial)
        client = Mock()
        client.finish_off_turn = None
        sent = Event()
        posts = []

        def send(party, value, can_send, **kwargs):
            if can_send():
                posts.append(value)
                client.finish_off_turn = kwargs["finish_off_turn"]
                sent.set()
                return {"ok": True}
            return {"ok": False, "error": "vote cancelled"}

        client.send_vote.side_effect = send
        worker = DayWatchWorker(client, safety)
        worker.update_game_state(initial)
        self.assertTrue(worker.arm("follow", B))
        self.assertTrue(worker.arm("join", B))
        if reply:
            self.assertTrue(worker.arm("reply"))
        worker.start()
        try:
            updated = state(vote(A, B), vote(B, A), vote(C, ME, "59:56"))
            safety.observe(updated)
            worker.update_game_state(updated)
            self.assertTrue(sent.wait(5))
            self.assertEqual(posts, [next(o["value"] for o in updated["options"] if o["name"] == expected)])
        finally:
            worker.stop_thread()
            worker.wait()

    def test_strict_sequence_waits_for_first_phase_and_repeats(self):
        worker = FastVoteWorker(Mock())
        worker.update_game_state(state(role="Босс"))
        self.assertTrue(worker.start_voting("C", [A, B], "101", actions=("boss", "day"),
                                           strict_order=True, repeat=True))
        self.assertEqual(worker._next_index(worker.current_state()), -1)
        generation = worker.current_state()["generation"]
        worker._record_vote(generation, 0)
        worker._record_vote(generation, 1)
        self.assertEqual(worker.current_state()["completed"], frozenset())
        self.assertEqual(worker.current_state()["position"], 0)
