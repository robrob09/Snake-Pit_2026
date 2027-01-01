"""Replay the vote window in party 4722697 without contacting the game."""

import os
import time
import unittest
from dataclasses import replace
from threading import Event
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from test_calc import game, hit, jail
from test_log_parser import system
from test_vote_assist import A, B, C, D, E, ME, ROSTER, game_state
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from core.calc import calculate_day_lives
from core.critical_info import _result_cues
from core.critical_phrases import important_rows
from core.day_watch import DayWatchWorker
from core.finish_off import LogReceipt
from core.log_parser import LogPlayer, role_key
from core.parser import GamePageParser
from core.role_marks import ROLE_FACTIONS
from core.vote_reactions import DayReaction, REACTIVE
from core.vote_safety import VoteSafety
from core.workers import FastVoteWorker, FinishOffWorker, LogMonitorWorker
from ui.language import Language
from ui.vote_assist_page import VoteAssistPage


OWN, MATE, TARGET = "hakim", "A La Magnifique", "Джаяйяа"
PLAYERS = (TARGET, "хэппи", "Lovely", OWN, MATE, "буля", "Yakamoz")
WARNING = "Внимание! Сейчас будет следующий ход."
# Only public rows needed to reconstruct the field. No final portraits or hidden roles.
DAY_TWO = (
    hit("Yakamoz", 4, "16:47", "хэппи"), hit(OWN, 5, "16:56", "Yakamoz"),
    hit(TARGET, 5, "17:10", OWN), hit("хэппи", 4, "17:17", TARGET),
    hit(MATE, 5, "17:40", "буля"), hit("буля", 5, "17:49", MATE),
    hit("Yakamoz", 2, "18:13", "Lovely"), system("18:15", WARNING),
    system("18:35", "Наступила ночь. Ход мафии."), system("20:13", WARNING),
    system("20:20", "Честная Lovely убита."), "Ход № 2.", system("20:20", "Наступил день."),
    hit("хэппи", 4, "20:57", "буля"), hit(OWN, 6, "21:00", "хэппи"),
    hit(MATE, 5, "21:59", TARGET),
)
FOUR = (hit(OWN, 5, "22:17", "Yakamoz"), hit(TARGET, 5, "22:17", MATE))
DAY_THREE = (*DAY_TWO, *FOUR, system("22:18", WARNING),
    system("22:46", "Наступила ночь. Ход мафии."), system("24:25", WARNING),
    "Ход № 3.", system("24:32", "Наступил день."),
    hit(MATE, 5, "24:35", "хэппи"), hit(MATE, 5, "24:36", TARGET),
)
ZERO = hit(OWN, 5, "24:45", "буля")
LATER = (hit("хэппи", 4, "25:44", "Yakamoz"), hit("хэппи", 4, "25:58", MATE))
OWN_HIT = hit(TARGET, 5, "26:03", OWN)


def replay(*extra, hp=0, rows=DAY_THREE, role="Бандит", child_icon=False):
    log = game(*rows, *extra, players=PLAYERS, game_id="4722697")
    icon = '<img src="/images/roles_new/std/alive/128/vdb_w.png" alt="Внебрачная дочь босса">' if child_icon else ""
    form = GamePageParser.parse(f"""
        <form name="form1"><input type="hidden" name="id_game" value="4722697">
        <table><tr><td>Чей ход:</td><td>Ход честных. Ищем мафию.</td></tr>
        <tr><td><span class="text">Роль в игре:</span></td><td><span class="game2">{role}</span></td></tr>
        <tr><td class="game_ramkat"><span class="ich">{OWN}</span><span class="health">{hp}</span></td></tr>
        <tr><td class="game_ramkab"></td></tr>
        <tr><td class="game_ramkat"><span class="ch">{TARGET}</span>{icon}</td></tr>
        <tr><td class="game_ramkab"><input type="radio" name="vote" value="7"></td></tr></table></form>""")
    state = game_state(log, role)
    state.update(form, nickname=OWN, finish_off_targets=(TARGET,))
    return state


class TwilightVoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_equivalent_reparse_must_not_silently_disarm_at_four_hp(self):
        state = replay(*FOUR, hp=4, rows=DAY_TWO)
        client = Mock(finish_off_turn=None)
        monitor = LogMonitorWorker(client)
        rules = monitor.vote_safety = VoteSafety()
        worker = FinishOffWorker(client, rules)
        monitor.game_state.connect(worker.update_game_state, Qt.DirectConnection)
        monitor._publish(state)
        # A refreshed page can have different HTML but yield identical data.
        # The monitor does not notify its subscribers when the data is equal.
        duplicate = replace(state["log"])
        monitor._publish(dict(state, log=duplicate))
        self.assertIsNot(duplicate, worker._state["log"])
        self.assertFalse(rules.mode_enabled("finish"))
        self.assertEqual({p.name: p.hp for p in calculate_day_lives(duplicate)}[OWN], 4)
        vote = worker.start_voting(state["turn_timing"], TARGET, None)
        self.assertIsNotNone(vote)
        self.assertEqual(worker._blocked, "")
        self.assertFalse(rules.verify_scheduled(state, TARGET, duplicate, state))
        queue = FastVoteWorker(client, rules)
        watch = DayWatchWorker(client, rules)
        queue.update_game_state(state)
        watch.update_game_state(state)
        queue.start_voting("C", [TARGET], state["party_id"], actions=("day",))
        plan = queue.current_state()
        self.assertTrue(watch.arm("join", TARGET))
        watcher = watch._watchers["join"]
        for observer in (queue, watch):
            observer.update_game_state(dict(state, log=duplicate))
        self.assertTrue(queue._still_valid(plan, TARGET, state, 0))
        self.assertTrue(watch._valid("join", watcher, state, TARGET))
        # A genuinely newer warning must still invalidate the older snapshot.
        closed = replay(*FOUR, system("22:18", WARNING), hp=4, rows=DAY_TWO)
        rules.observe(closed)
        self.assertTrue(rules.block_reason(state, TARGET))
        worker.update_game_state(closed)
        self.assertEqual(worker._blocked, FinishOffWorker.DAY_ENDED)
        queue.update_game_state(closed)
        watch.update_game_state(closed)
        self.assertFalse(queue._still_valid(plan, TARGET, state, 0))
        self.assertFalse(watch._valid("join", watcher, state, TARGET))

    def test_hostile_roles_can_finish_child_or_listed_teammate_with_protection_off(self):
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        for role in ("Бандит", "Бандитка", "Мафия", "Босс", "Якудза", "Самурай", "Ниндзя",
                     "Хулиган", "Адвокат", "Маньяк"):
            for hp in (4, 0):
                with self.subTest(role=role, hp=hp):
                    state = (replay(*FOUR, hp=4, rows=DAY_TWO, role=role, child_icon=True) if hp
                             else replay(ZERO, role=role, child_icon=True))
                    self.assertEqual(state["visible_roles"][TARGET.casefold()], "child")
                    team = "samurai" if role in {"Якудза", "Самурай", "Ниндзя"} else "mafia"
                    # The teammate is still a live target on day two.
                    if hp:
                        state["visible_roles"][MATE.casefold()] = team
                        state["options"].append({"name": MATE, "value": "3"})
                        state["finish_off_targets"] = (TARGET, MATE)
                    timing = state["turn_timing"]
                    checked = timing.click_at(-2600, 0) - 0.1
                    rules = page.vote_safety = VoteSafety()
                    rules.observe(state)
                    self.assertFalse(rules.mode_enabled("finish"))
                    rules.set_marks("4722697", {TARGET.casefold(): "citizen"})
                    for option in state["options"]:
                        target = option["name"]
                        rules.edit("4722697", "add", target)
                        rules.set_mode_enabled(None, True)
                        rules.set_mode_enabled("finish", True)
                        self.assertTrue(rules.block_reason(state, target))
                        rules.set_mode_enabled(None, False)
                        rules.set_mode_enabled("finish", False)
                        rules.observe(state)
                        page.set_presence_state(state)
                        page.finish_target_combo.setCurrentIndex(page.finish_target_combo.findText(target))
                        self.assertTrue(page._can_finish())
                        client = Mock(finish_off_turn=None)
                        client.fetch_vote_state.return_value = dict(state, ok=True, request_at=checked, ping_ms=0)
                        client.fetch_log_state.return_value = dict(
                            ok=True, log=replace(state["log"]), receipt=LogReceipt(checked, 20))
                        worker = FinishOffWorker(client, rules)
                        worker.update_game_state(state)
                        vote = worker.start_voting(timing, target, -2600)
                        self.assertFalse(worker._blocked)
                        with patch.object(worker, "_wait_until", return_value=False):
                            prepared = worker._prepare_vote(vote, timing, -2600, 0)
                        self.assertIsNotNone(prepared)
                        self.assertEqual(prepared.option, option)
                        with patch("core.workers.time.monotonic", return_value=prepared.click_at):
                            self.assertTrue(worker._can_send(prepared))

    def test_child_check_in_the_live_prefix_blocks_only_mafia_night(self):
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        for result in ("вдб.. лав не убьет меня", "ВДБ", "ВСБ", "внебрачная дочь босса",
                       "внебрачный сын босса", "внебрачное дитя босса"):
            row = f"20:20 [Yakamoz] to[{TARGET}] {result}"
            rows = (*DAY_TWO[:-3], row, *DAY_TWO[-3:])
            if ".." not in result:
                self.assertEqual(ROLE_FACTIONS[role_key(result)], "citizen")
                self.assertEqual([cue.family for cue in _result_cues(result.casefold())], ["child"])
            for role in ("Бандит", "Якудза", "Врач"):
                with self.subTest(role=role, result=result):
                    state = replay(*FOUR, rows=rows, hp=4, role=role)
                    log = state["log"]
                    self.assertFalse(state["visible_roles"])
                    self.assertFalse(log.picture_players)
                    self.assertIn(next(e.index for e in log.events if e.actor == "Yakamoz" and e.kind == "chat"),
                                  important_rows(log))
                    rules = page.vote_safety = VoteSafety()
                    rules.observe(state)
                    rules.set_mode_enabled(None, True)
                    rules.set_mode_enabled("finish", True)
                    self.assertFalse(rules.block_reason(state, TARGET))
                    self.assertNotIn(TARGET, rules.display()[1])
                    self.assertEqual(bool(rules.block_reason(state, TARGET, action="night")), role == "Бандит")
                    rules.edit(log.game_id, "add", TARGET)
                    rules.set_marks(log.game_id, {TARGET.casefold(): ROLE_FACTIONS[role_key(role)]})
                    self.assertIn(TARGET.casefold(), rules.snapshot().mafia_night_immune)
                    self.assertIn(TARGET, rules.display()[1])
                    self.assertTrue(rules.block_reason(state, TARGET))
                    self.assertTrue(rules.verify_scheduled(state, TARGET, replace(log), state))
                    self.assertTrue(rules.block_reason(state, TARGET, form={"own_status": "frozen"}))
                    self.assertTrue(rules.block_reason(state, TARGET, form={"statuses": {TARGET.casefold(): "dead"}}))
                    rules.set_mode_enabled("finish", False)
                    page.set_presence_state(state)
                    page.finish_target_combo.setCurrentIndex(page.finish_target_combo.findText(TARGET))
                    self.assertTrue(page._can_finish())
                    self.assertFalse(hasattr(page, "finish_role"))

    def test_child_detection_does_not_override_manual_protection(self):
        for text in ("вдб?", "не вдб", "вдб или босс?", "я вдб", "при вдб",
                     "вдб, шутка", "вдб.. я соврал"):
            with self.subTest(text=text):
                rows = (*DAY_TWO[:-3], f"20:20 [Yakamoz] to[{TARGET}] {text}", *DAY_TWO[-3:])
                state = replay(*FOUR, rows=rows, hp=4)
                rules = VoteSafety()
                rules.observe(state)
                rules.set_mode_enabled(None, True)
                rules.edit("4722697", "add", TARGET)
                self.assertTrue(rules.block_reason(state, TARGET))
                self.assertTrue(rules.block_reason(state, TARGET, form={"visible_roles": {TARGET: "ВДБ"}}))
                fresh = replace(state["log"], picture_players=(LogPlayer(TARGET, role="child", status="alive"),))
                self.assertTrue(rules.verify_scheduled(state, TARGET, fresh, {}))
        rows = (*DAY_TWO[:-3], f"20:20 [Yakamoz] to[{TARGET}] вдб", *DAY_TWO[-3:])
        state = replay(*FOUR, rows=rows, hp=4)
        rules = VoteSafety()
        rules.observe(state)
        rules.set_mode_enabled(None, True)
        rules.edit("4722697", "add", TARGET)
        self.assertTrue(rules.block_reason(state, TARGET))
        self.assertTrue(rules.block_reason(state, TARGET, form={"visible_roles": {TARGET: "mafia"}}))
        corrected = replay(*FOUR, f"22:17 [Yakamoz] to[{TARGET}] проверка маф", rows=rows, hp=4)
        self.assertTrue(rules.verify_scheduled(state, TARGET, corrected["log"], {}))
        rules.observe(corrected)
        self.assertTrue(rules.block_reason(corrected, TARGET))

    def test_withdrawn_child_check_removes_only_night_immunity(self):
        rows = (*DAY_TWO[:-3], f"20:20 [Yakamoz] to[{TARGET}] вдб", *DAY_TWO[-3:])
        state = replay(*FOUR, rows=rows, hp=4, role="Бандит")
        rules = VoteSafety()
        rules.observe(state)
        rules.set_mode_enabled("finish", True)
        self.assertFalse(rules.block_reason(state, TARGET, mode="finish"))
        self.assertTrue(rules.block_reason(state, TARGET, action="night", mode="finish"))
        other = replay(*FOUR, "22:17 [хэппи] откат проверки", rows=rows, hp=4, role="Бандит")
        self.assertTrue(rules.verify_scheduled(state, TARGET, other["log"], {}, action="night", mode="finish"))
        correction = replay(*FOUR, "22:17 [Yakamoz] откат проверки", rows=rows, hp=4, role="Бандит")
        self.assertFalse(rules.verify_scheduled(state, TARGET, correction["log"], {}, action="night", mode="finish"))
        rules.observe(correction)
        self.assertFalse(rules.block_reason(correction, TARGET, mode="finish"))
        self.assertTrue(rules.block_reason(correction, TARGET, action="night", mode="finish",
                                           form={"visible_roles": {TARGET: "child"}}))
        rules.edit(state["party_id"], "add", TARGET)
        self.assertTrue(rules.block_reason(correction, TARGET, mode="finish"))

    def test_last_seconds_need_a_new_click_and_a_fresh_open_day(self):
        state = replay(*FOUR, hp=4, rows=DAY_TWO)
        closed = replay(*FOUR, system("22:18", WARNING), hp=4, rows=DAY_TWO)
        timing = state["turn_timing"] = replace(state["turn_timing"], started_at=100)
        state["vote_request_at"] = 217
        self.assertEqual(timing.key, ("4722697", 2, "day", 1))
        self.assertFalse(timing.last_day_window(217.999))
        self.assertTrue(timing.last_day_window(218.000))
        self.assertFalse(timing.last_day_window(220))
        rules = VoteSafety()
        rules.observe(state)
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        page.vote_safety = rules
        requests = []
        page.finish_requested.connect(requests.append)
        with patch("ui.vote_assist_page.time.monotonic", return_value=218.2):
            page.set_presence_state(state)
            page.finish_target_combo.setCurrentIndex(page.finish_target_combo.findText(TARGET))
            self.assertFalse(page.finish_button.isEnabled())
            self.assertFalse(page.finish_now_button.isHidden())
            self.assertEqual(requests, [])
            page.finish_now_button.click()
            page.set_finish_running(True)
            self.assertTrue(page.finish_now_button.isHidden())
        self.assertEqual(requests, [dict(target=TARGET, offset_ms=None, immediate=True)])
        for immediate, now, live, expected in (
            (False, 218.2, state, FinishOffWorker.TOO_LATE),
            (True, 218.2, state, None),
            (True, 218.9, closed, FinishOffWorker.DAY_ENDED),
            (True, 220, state, FinishOffWorker.TOO_LATE),
        ):
            with self.subTest(immediate=immediate, now=now):
                client = Mock(finish_off_turn=None)
                client.fetch_vote_state.return_value = dict(state, ok=True, request_at=now, ping_ms=20)
                client.fetch_log_state.return_value = dict(ok=True, log=live["log"], receipt=LogReceipt(now, 20))
                client.send_vote.side_effect = lambda party, value, valid, **kw: dict(ok=valid(), error="vote cancelled")
                worker = FinishOffWorker(client, rules)
                worker.update_game_state(state)
                results = []
                worker.vote_finished.connect(
                    lambda _, msg, error: (results.append(msg if error else None), worker.stop_thread()),
                    Qt.DirectConnection)
                worker.start_voting(timing, TARGET, None, immediate=immediate)
                with patch("core.workers.time.monotonic", return_value=now):
                    worker.run()
                self.assertEqual(results, [expected])
                if expected is None:
                    client.send_vote.assert_called_once()
                    self.assertEqual(client.send_vote.call_args.args[:2], ("4722697", "7"))
                else:
                    client.send_vote.assert_not_called()

    def test_immediate_reads_overlap_and_slow_form_requires_an_updated_log(self):
        state = replay(*FOUR, hp=4, rows=DAY_TWO)
        timing = state["turn_timing"] = replace(state["turn_timing"], started_at=time.monotonic() - 117)
        rules = VoteSafety()
        rules.observe(state)
        client = Mock(finish_off_turn=None)
        worker = FinishOffWorker(client, rules)
        worker.update_game_state(state)
        reading_form, reading_log = Event(), Event()

        def form(*, for_action, deadline):
            reading_form.set()
            self.assertTrue(reading_log.wait(deadline - time.monotonic()))
            return dict(state, ok=True, ping_ms=20)

        def latest_log(party_id, *, deadline):
            reading_log.set()
            self.assertTrue(reading_form.wait(deadline - time.monotonic()))
            first = client.fetch_log_state.call_count == 1
            stamp = time.monotonic() - (worker.MAX_LOG_AGE if first else 0)
            return dict(ok=True, log=state["log"], receipt=LogReceipt(stamp, 20))

        client.fetch_log_state.side_effect = latest_log
        client.fetch_vote_state.side_effect = form
        vote = worker.start_voting(timing, TARGET, None, immediate=True)
        prepared = worker._prepare_vote(vote, timing, 0, 0)
        self.assertIsNotNone(prepared)
        self.assertTrue(worker._can_send(prepared))
        self.assertEqual(client.fetch_log_state.call_count, 2)
        client.fetch_vote_state.assert_called_once()
        client.send_vote.assert_not_called()

    def test_scheduled_before_or_after_zero_checks_fresh_form_and_sends_once(self):
        for before in (True, False):
            with self.subTest(before=before):
                current = replay(ZERO)
                self.assertEqual(current["own_status"], "pending_jail")
                self.assertEqual({p.name: p.hp for p in calculate_day_lives(current["log"])},
                                 dict(zip(PLAYERS, (10, 12, None, 0, 0, 15, 14))))
                click = time.monotonic() + 0.4
                timing = replace(current["turn_timing"], started_at=click - 120 + 2.050)
                current.update(turn_timing=timing, vote_ping_ms=20)
                initial = dict(replay(hp=4), turn_timing=timing) if before else current
                rules = VoteSafety()
                client = Mock(finish_off_turn=None)
                client.fetch_vote_state.return_value = dict(current, ok=True, ping_ms=20, revision=1)
                client.fetch_log_state.side_effect = lambda *a, **k: dict(
                    ok=True, log=replay(ZERO, *LATER)["log"], receipt=LogReceipt(time.monotonic(), 20))
                client.send_vote.side_effect = lambda party, value, valid, **kw: dict(ok=valid(), error="vote cancelled")
                worker = FinishOffWorker(client, rules)
                results, finished = [], Event()
                worker.vote_finished.connect(lambda *args: (results.append(args), finished.set()), Qt.DirectConnection)
                rules.observe(initial)
                worker.update_game_state(initial)
                plan = worker.start_voting(timing, TARGET, -2040)
                rules.observe(current)
                worker.update_game_state(current)
                worker.start()
                try:
                    finished.wait()
                finally:
                    worker.stop_thread()
                    worker.wait()
                self.assertEqual(len(results), 1)
                self.assertEqual((results[0][0], results[0][2]), (plan, False), results)
                client.send_vote.assert_called_once()
                self.assertEqual(client.send_vote.call_args.args[:2], ("4722697", "7"))
                self.assertEqual(client.send_vote.call_args.kwargs["finish_off_turn"], timing.key)

    def test_real_hit_closure_and_jail_still_block(self):
        rules = VoteSafety()
        state = replay(ZERO, *LATER)
        rules.observe(state)
        self.assertFalse(rules.block_reason(state, TARGET))
        self.assertTrue(rules.block_reason(state, MATE))
        self.assertTrue(rules.block_reason(state, "Lovely"))
        for status in ("frozen", "dead", "jailed", "left", "timeout"):
            for form in ({"own_status": status}, {"statuses": {OWN: status}}):
                self.assertTrue(rules.block_reason(state, TARGET, form=form))
        jailed = replay(ZERO, *LATER, jail(OWN, "Бандит", "26:10"))
        self.assertTrue(rules.verify_scheduled(state, TARGET, jailed["log"], {}))
        for rows, expected in (((OWN_HIT,), FinishOffWorker.ALREADY_VOTED),
                               ((OWN_HIT, system("26:04", WARNING)), FinishOffWorker.DAY_ENDED)):
            live = replay(ZERO, *LATER, *rows)["log"]
            worker = FinishOffWorker(Mock(finish_off_turn=None), rules)
            worker.update_game_state(state)
            timing = state["turn_timing"]
            plan = worker.start_voting(timing, TARGET, -2040)
            worker.client.fetch_vote_state.return_value = dict(state, ok=True, ping_ms=20)
            worker.client.fetch_log_state.return_value = dict(ok=True, log=live, receipt=LogReceipt(time.monotonic(), 20))
            with patch.object(worker, "_wait_until", return_value=False), patch.object(worker, "_complete") as done:
                self.assertIsNone(worker._prepare_vote(plan, timing, -2040, 0))
                done.assert_called_once_with(plan, expected)
            worker.client.send_vote.assert_not_called()

    def test_day_two_warning_can_precede_the_restored_default(self):
        # Local journal for 4722697, day 2. The warning was 2070–2523 ms early.
        timing = replay(ZERO)["turn_timing"]
        end = timing.started_at + timing.duration_seconds
        self.assertGreater(timing.click_at(timing.default_offset_ms, 0), end - 2.070)
        self.assertGreater(timing.click_at(-2040, 20), end - 2.070)
        for phase in ("boss", "commissioner", "yakuza", "lawyer", "night"):
            night = replace(timing, phase=replace(timing.phase, name=phase))
            self.assertEqual(night.default_offset_ms, -2000)
            self.assertEqual(replace(night, estimated=True).default_offset_ms, -3000)

    def test_finish_card_retains_manual_choice_and_replaces_plan_with_outcome(self):
        state = replay(ZERO)
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        page.vote_safety = VoteSafety()
        page.vote_safety.observe(state)
        page.set_presence_state(state)
        page.finish_target_combo.setCurrentIndex(page.finish_target_combo.findText(TARGET))
        page.offset_spin.setValue(-1940)
        self.assertFalse(page.offset_warning.isHidden())
        scheduled = []
        page.finish_requested.connect(scheduled.append)
        page.finish_button.click()
        self.assertEqual(scheduled, [{"target": TARGET, "offset_ms": -1940}])
        page.set_finish_running(True)
        page.set_schedule(time.monotonic() + 60)
        self.assertFalse(page.schedule_label.isHidden())
        page.set_finish_running(False)
        page.set_finish_result(FinishOffWorker.VOTE_UNAVAILABLE, True)
        page.set_presence_state(state)
        self.assertTrue(page.schedule_label.isHidden())
        self.assertFalse(page.finish_feedback.isHidden())
        self.assertEqual(page.finish_feedback.text(), page.language.text(FinishOffWorker.VOTE_UNAVAILABLE))
        page.reset_offset_button.click()
        self.assertEqual(page.offset_spin.value(), -2000)
        self.assertTrue(page.offset_warning.isHidden())
        page.set_finish_running(True)
        self.assertTrue(page.finish_feedback.isHidden())

    def test_prefire_sequence_and_repeat_with_zero_from_log_or_form(self):
        for state in (replay(ZERO, hp=4), replay(), replay(ZERO)):
            rules = VoteSafety()
            rules.observe(state)
            for mode, actions, repeat in (("A", (), False), ("B", (), False),
                                          ("C", ("day",), False), ("C", ("day",), True)):
                with self.subTest(mode=mode, repeat=repeat, status=state["own_status"]):
                    worker = FastVoteWorker(Mock(finish_off_turn=None), rules)
                    worker.update_game_state(state)
                    worker.start_voting(mode, [TARGET], state["party_id"], actions=actions, repeat=repeat)
                    plan = worker.current_state()
                    self.assertTrue(worker._still_valid(plan, TARGET, state, 0))
                    self.assertFalse(worker._still_valid(plan, MATE, state, 0))
                    self.assertFalse(worker._still_valid(plan, TARGET, dict(state, own_status="frozen"), 0))

    def test_only_twilight_day_permits_the_last_hit(self):
        state = replay(ZERO)
        timing = state["turn_timing"]
        night = replace(timing, phase=replace(timing.phase, name="night"))
        for update in (dict(turn_timing=night), dict(log=replace(state["log"], street_code="ul1")),
                       dict(statuses={OWN: "dead"}), dict(own_status="frozen"), dict(stale=True)):
            rules = VoteSafety()
            changed = dict(state, **update)
            rules.observe(changed)
            self.assertTrue(rules.block_reason(changed, TARGET))
        rules = VoteSafety()
        rules.observe(state)
        rules.set_mode_enabled(None, True)
        rules.edit("4722697", "add", TARGET)
        self.assertEqual(rules.block_reason(state, TARGET), "Target is on the stop list.")

    def test_newer_form_with_a_different_vote_value_cancels_the_prepared_hit(self):
        state = replay(ZERO)
        rules = VoteSafety()
        rules.observe(state)
        client = Mock(finish_off_turn=None)
        timing = state["turn_timing"]
        checked = timing.click_at(-2040, 0) - 0.1
        form = dict(state, ok=True, request_at=checked, ping_ms=0)
        client.fetch_vote_state.return_value = form
        client.fetch_log_state.return_value = dict(ok=True, log=state["log"], receipt=LogReceipt(checked, 20))
        finish = FinishOffWorker(client, rules)
        finish.update_game_state(state)
        vote = finish.start_voting(timing, TARGET, -2040)
        with patch.object(finish, "_wait_until", return_value=False):
            prepared = finish._prepare_vote(vote, timing, -2040, 0)
        queue = FastVoteWorker(client, rules)
        queue.update_game_state(state)
        queue.start_voting("C", [TARGET], state["party_id"], actions=("day",))
        plan = queue.current_state()
        for when, valid in ((checked - 0.01, True), (checked + 0.01, False)):
            changed = dict(state, vote_request_at=when, options=[{"name": TARGET, "value": "8"}])
            finish.update_game_state(changed)
            queue.update_game_state(changed)
            with patch("core.workers.time.monotonic", return_value=prepared.click_at):
                self.assertEqual(finish._can_send(prepared), valid)
                self.assertEqual(queue._still_valid(plan, TARGET, form, 0), valid)
        self.assertEqual(finish._blocked, FinishOffWorker.FORM_CHANGED)

    def test_all_reactions_with_zero_voters_and_live_destinations(self):
        def attack(actor, target):
            return hit(target, 3, "01:57", actor)

        cases = {
            "reply": ("", [attack(A, ME)]),
            "join": (A, [attack(B, A)]),
            "follow": (B, [attack(B, A)]),
            "together": (A, [attack(actor, A) for actor in (B, C, D, E)]),
            "equalize": (D, [attack(B, D), attack(E, A), attack(C, D)]),
        }
        self.assertEqual(set(cases), set(REACTIVE))
        for mode, (player, rows) in cases.items():
            with self.subTest(mode=mode):
                initial = game_state(game(players=ROSTER))
                state = game_state(game(*rows, players=ROSTER))
                state.update(own_status="pending_jail",
                             statuses={ME.casefold(): "pending_jail", B.casefold(): "pending_jail"})
                rules = VoteSafety()
                rules.observe(state)
                rules.set_mode_enabled(mode, True)
                worker = DayWatchWorker(Mock(finish_off_turn=None), rules)
                worker.update_game_state(initial)
                self.assertTrue(worker.arm(mode, player))
                worker.update_game_state(state)
                watcher = worker._watchers[mode]
                decision = watcher.evaluate(state, rules.snapshot(mode))
                self.assertEqual(decision.target, A, decision)
                self.assertTrue(worker._valid(mode, watcher, state, A))
                for changed in (dict(state, finish_off_acted=True), dict(state, options=state["options"][1:])):
                    worker.update_game_state(changed)
                    self.assertFalse(worker._valid(mode, watcher, state, A))
                worker.update_game_state(state)
                rules.edit("101", "add", A)
                self.assertFalse(worker._valid(mode, watcher, state, A))
                self.assertFalse(DayReaction(initial, mode, player, 6).evaluate(state, rules.snapshot(mode)).target)

    def test_follow_zero_player_and_count_them_before_a_majority(self):
        rows = [hit(A, 3, actor=name) for name in (C, D, E)]
        state = game_state(game(*rows, players=ROSTER[:-1]))
        state.update(statuses={B.casefold(): "pending_jail"})
        rules = VoteSafety()
        rules.observe(state)
        page = VoteAssistPage({}, Language("ru"))
        self.addCleanup(page.close)
        page.vote_safety = rules
        page.set_presence_state(state)
        self.assertGreaterEqual(page.watch_cards["follow"].target.findText(B), 0)
        self.assertEqual(page.finish_target_combo.findText(B), -1)
        watch = DayReaction(game_state(game(players=ROSTER[:-1])), "together", A, 6)
        self.assertFalse(watch.evaluate(state, rules.snapshot()).target)  # 3 of 6, not 3 of 5

    def test_zero_health_does_not_mask_a_frozen_or_departed_player(self):
        for status in ("frozen", "jailed", "dead", "timeout", "left"):
            panel = f"""<table><tr><td class="game_ramkat"><span class="ich">{OWN}</span>
                <img src="/images/roles_new/std/{status}/128/maf_u.png">
                <span class="health">0</span></td></tr></table>"""
            parsed = GamePageParser.parse(panel)
            self.assertEqual((parsed["own_status"], parsed["statuses"][OWN]), (status, status))
