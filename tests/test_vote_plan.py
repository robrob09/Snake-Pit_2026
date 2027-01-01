import os
import sys
import time
from dataclasses import replace
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication
from core.day_watch import DayWatchWorker
from core.finish_off import TurnPhase
from core.log_parser import LogPageParser
from core.vote_reactions import DayReaction, WAITING_FOR_DAY
from core.vote_safety import VoteSafety
from core.workers import FastVoteWorker, LogMonitorWorker
from ui.language import Language
from ui.vote_assist_page import VoteAssistPage
from test_log_parser import page as log_page, system
from test_vote_assist import A, B, C, ME, state, game_state, vote


class VotePlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_prearmed_reply_takes_the_first_vote_in_the_opening_poll_once(self):
        night = state(vote(B, ME), system("59:56", "Ход мафии."), role="Бандит")
        night.update(finish_off_acted=True, vote_phase="night")
        worker = DayWatchWorker(Mock(finish_off_turn=night["turn_timing"].key), VoteSafety())
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        page.vote_safety = worker.safety
        worker.safety.observe(night)
        worker.update_game_state(night)
        worker.state_changed.connect(page.set_watch_state)
        page.watch_requested.connect(lambda mode, _: worker.arm(mode))
        page.set_presence_state(night)
        card = page.watch_cards["reply"]
        self.assertTrue(card.toggle.isEnabled())
        self.assertFalse(worker.arm("follow", B))
        card.toggle.click()
        self.assertEqual(card.status.text(), page.language.text(WAITING_FOR_DAY))
        self.assertFalse(worker.arm("reply"))
        self.assertFalse(worker._watchers["reply"].evaluate(night, worker.safety.snapshot()).finished)
        day = state(vote(B, ME), system("59:56", "Ход мафии."), "Ход № 2.", system("01:56", "Наступил день."),
                    vote(A, ME, "01:56"), vote(C, ME, "01:56"), role="Бандит")
        waiting, sent = Event(), Event()
        requests, posts = [], []
        worker.day_form_requested.connect(lambda turn: (requests.append(turn), waiting.set()), Qt.DirectConnection)

        def send(party, value, can_send, **kwargs):
            if not can_send():
                return {"ok": False, "error": "vote cancelled"}
            posts.append((party, value, kwargs["finish_off_turn"]))
            sent.set()
            return {"ok": True}

        worker.client.send_vote.side_effect = send
        worker.start()
        try:
            worker.safety.observe(day)
            worker.update_game_state(dict(day, vote_phase="night"))
            waiting.wait()
            self.assertEqual(requests, [("101", 2, "day", 1)])
            worker.client.send_vote.assert_not_called()
            worker.update_game_state(day)
            sent.wait()
            worker.update_game_state(day)
        finally:
            worker.stop_thread()
            worker.wait()
        self.assertEqual(posts, [("101", day["options"][0]["value"], day["turn_timing"].key)])

    def test_prearmed_reply_is_for_exactly_one_day_of_one_party(self):
        setup = game_state(LogPageParser.parse(log_page([])))
        self.assertEqual(setup["turn_timing"].phase.name, "before_day")
        first = state(vote(A, ME))
        rules = VoteSafety()
        rules.observe(setup)
        rules.set_mode_enabled("reply", True)
        worker = DayWatchWorker(Mock(finish_off_turn=None), rules)
        worker.update_game_state(setup)
        self.assertTrue(worker.arm("reply"))
        worker.disarm("reply")
        self.assertNotIn("reply", worker._watchers)
        rules.observe(first)
        def decide(current):
            return DayReaction(setup, "reply", "", 6).evaluate(current, rules.snapshot("reply"))
        self.assertEqual(decide(first).target, A)
        self.assertFalse(decide(dict(first, stale=True)).target)
        for bad in (dict(first, party_id="102"), dict(first, own_status="frozen"),
                    dict(first, finish_off_acted=True), dict(first, own_status="jailed"),
                    dict(first, turn_timing=replace(first["turn_timing"], phase=TurnPhase(2, "day"))),
                    dict(first, turn_timing=replace(first["turn_timing"], phase=TurnPhase(1, "closed")))):
            self.assertTrue(decide(bad).finished)
        rules.edit("101", "add", A)
        self.assertFalse(decide(first).target)
        for phase in ("closed", "boss", "commissioner", "night", "night_closed", "lawyer", "yakuza", "auto_night"):
            initial = dict(first, turn_timing=replace(first["turn_timing"], phase=TurnPhase(1, phase)))
            worker.update_game_state(initial)
            self.assertTrue(worker.arm("reply"))
            self.assertEqual(worker._watchers["reply"].turn, ("101", 2, "day", 1))
            worker.disarm("reply")

    def test_prearmed_reply_requests_one_uncached_day_form_via_the_monitor(self):
        client = Mock()
        monitor = LogMonitorWorker(client)
        current = state(vote(A, ME))
        monitor._raw_presence = current
        monitor._presence = dict(current, presence_revision=1, vote_phase="night")
        monitor._turn_timing = current["turn_timing"]
        monitor.request_day_form(("101", 2, "day", 1))
        self.assertIsNone(monitor._requested_day)
        monitor.request_day_form(monitor._turn_timing.key)
        def fetch(**kwargs):
            monitor.stop_thread()
            return {"ok": True, "poll_started_at": time.monotonic()}
        client.fetch_vote_state.side_effect = fetch
        monitor._poll_vote_form()
        client.fetch_vote_state.assert_called_once_with(reader="monitor", party_id="101", max_age_ms=0, reuse=True)
        self.assertIsNone(monitor._requested_day)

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
