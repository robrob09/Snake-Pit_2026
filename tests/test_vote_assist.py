import os
import time
import unittest
from dataclasses import replace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from test_log_parser import page, system, PLAYERS
from test_calc import game, hit, jail
from test_http_client import day_form, role_image
from core.finish_off import TurnTiming, read_turn_phase
from core.freeze import FreezeAssessment, FrozenPlayer
from core.log_parser import LogPageParser, LogPlayer
from core.parser import GamePageParser
from core.vote_safety import VoteSafety, Protection, phase_choices
from core.vote_reactions import DayReaction
from core.workers import FastVoteWorker, FinishOffWorker
from PyQt5.QtWidgets import QApplication
from ui.finish_off_page import FinishOffPage
from ui.language import Language


ME, A, B, C, D, E = PLAYERS
ROSTER = (*PLAYERS, "Яна")


def vote(who, target, stamp="59:55"):
    return system(stamp, f"{who} хочет отправить в тюрьму {target}")


def state(*rows, role="Честный", players=ROSTER, game_id="101"):
    log = LogPageParser.parse(page(["Ход № 1.", system("58:00", "Наступил день."), *rows],
                                   players=players, game_id=game_id))
    return game_state(log, role)


def game_state(log, role="Честный"):
    timing = TurnTiming(log.game_id, read_turn_phase(log), log.duration_seconds, time.monotonic() - 115)
    return dict(in_game=True, in_party=True, party_id=log.game_id, log=log, role=role,
                players=log.players, nickname=log.players[0], can_vote=True, vote_phase="day", vote_revision=1,
                vote_request_at=time.monotonic(), turn_timing=timing,
                options=[{"name": name, "value": str(i)} for i, name in enumerate(log.players) if i])


def enable_test_modes(rules):
    for mode in (None, "sequence", "finish", "reply", "together", "join", "follow", "equalize"):
        rules.set_mode_enabled(mode, True)
    return rules


class VotingSafetyTests(unittest.TestCase):
    def setUp(self):
        self.rules = enable_test_modes(VoteSafety())

    def test_saved_game_frame_uses_authored_role_icons_and_second_row_for_controls(self):
        # Anonymized shape of the supplied 4722401 game frame. The role image
        # sits in a sibling cell and the player himself uses class ich.
        def panel(name, label, file, own=False):
            css = "ich" if own else "ch"
            return f"""
                <tr><td class="game_ramkal" rowspan="2">
                <img alt="{label}" title="{label}" class="round-bordered" src="./{file}"
                     srcset="https://st.mafiaonline.ru/images/roles_new/std/alive/128/{file} 2x"></td>
                <td class="game_ramkat"><span class="{css}">{name}</span>
                <br><span class="stat">и-57 з-47<br>с-62 н-69</span><br><span class="health">|||| 30</span></td>
                <td class="game_ramkart"></td></tr>
                <tr><td class="game_ramkab"></td><td class="game_ramkarb"></td></tr>"""

        soup = f"""<form name="form1"><input type="hidden" name="id_game" value="101">
         <table><tr><td><span class="text">Роль в игре:</span></td><td><span class="game2">Комиссар</span></td></tr></table>
         <table><tbody>{panel(ME, "Комиссар", "kom_u.png", True)}
         {panel(A, "Сержант", "serzh_m.png")}
         {panel(B, "Роль неизвестна", "unknown_u.png")}</tbody></table></form>"""
        parsed = GamePageParser.parse(soup)
        self.assertEqual(parsed["own_name"], ME)
        self.assertEqual(parsed["own_status"], "alive")
        self.assertEqual(parsed["visible_roles"], {ME.casefold(): "commissioner", A.casefold(): "sergeant"})
        self.assertFalse(parsed["can_vote"])
        self.rules.observe(dict(state(), **parsed))
        self.assertEqual(self.rules.display()[1], (A,))

    def test_private_envelopes_use_same_faction_and_only_the_current_party(self):
        members = [{"n": A, "G": {"r": 1}}, {"n": B, "G": {"y": 1}}, {"n": C, "G": {"b": True}},
                   {"n": D, "G": {"b": 1, "r": 1}}, {"n": E, "G": "101"}, None]
        evidence = GamePageParser.team_envelopes({"n": 101, "u": members})
        for role, expected in (("Бандит", (A,)), ("Самурай", (B,)), ("Комиссар", (C,)),
                               ("Врач", ()), ("Маньяк", ())):
            with self.subTest(role=role):
                guard = VoteSafety()
                guard.observe(dict(state(role=role), team_envelopes=evidence))
                self.assertEqual(guard.display()[1], expected)
                guard.observe(state(game_id="102", role=role))
                self.assertEqual(guard.display()[1], ())

    def test_own_jail_and_frozen_status_block_the_vote_even_with_a_visible_option(self):
        game = state()
        self.rules.observe(game)
        for status in ("frozen", "jailed", "dead", "left", "timeout"):
            self.assertTrue(self.rules.block_reason(game, A, form={"own_status": status}))
        self.assertFalse(self.rules.block_reason(game, A, form={"own_status": "alive"}))

    def test_chat_replay_overrides_undo_and_party_scope(self):
        game = state("58:01 [Борис] я врач", "58:02 [Даша] я ком",
                     "58:03 [Даша] проверка Вера чиж", "58:04 [Даша] проверка Глеб маф")
        guard = self.rules
        guard.observe(game)
        party = game["party_id"]
        self.assertEqual(guard.display()[1], (A, B, D))
        guard.edit(party, "remove", A)
        guard.edit(party, "auto_checks", False)
        guard.edit(party, "add", E)
        self.assertEqual(guard.display()[1], (E,))
        guard.edit(party, "auto_checks", True)
        self.assertEqual(guard.display()[1], (B, D, E))
        guard.edit(party, "clear")
        self.assertFalse(guard.snapshot().blocked)
        guard.edit(party, "undo")
        self.assertEqual(guard.display()[1], (B, D, E))
        guard.observe(state(game_id="102"))
        self.assertEqual(guard.display()[1], ())
        self.assertFalse(guard.display()[-1])

    def test_disabled_then_enabled_replays_old_results_and_keeps_recent_edits(self):
        guard = self.rules
        guard.observe(state())
        guard.edit("101", "auto_checks", False)
        guard.observe(state("58:01 [Борис] я комиссар", "58:02 [Борис] проверка Вера чиж"))
        self.assertFalse(guard.snapshot().blocked)
        guard.edit("101", "add", "Глеб")
        guard.edit("101", "auto_checks", True)
        self.assertEqual(guard.display()[1], (A, B, C))
        guard.observe(state("58:01 [Борис] я комиссар", "58:02 [Борис] проверка Вера чиж",
                            "58:03 [Борис] проверка Вера мафия"))
        self.assertNotIn(B, guard.display()[1])

    def test_form_only_uses_teammates_visible_to_own_role(self):
        form = day_form(True, "alive").decode().replace("Честный", "Бандит")
        icon = role_image("alive").replace("civilian_m", "maf_u")
        form = form.replace("<span>Анна</span>", f"<span>Борис</span>{icon}")
        game = state("58:01 [Вера] я врач")
        game.update(GamePageParser.parse(form))
        self.rules.observe(game)
        self.assertEqual(self.rules.display()[1], (A,))
        self.assertTrue(self.rules.block_reason(game, A))
        self.assertFalse(self.rules.block_reason(game, A, mode="unprotected"))
        self.rules.edit("101", "auto_team", False)
        self.assertFalse(self.rules.snapshot().blocked)
        self.rules.edit("101", "auto_team", True)
        self.assertEqual(self.rules.display()[1], (A,))

    def test_known_teammates_and_no_automatic_hostile_result(self):
        for role, partner in (("Босс", "mafia"), ("Якудза", "samurai"), ("Сержант", "commissioner"),
                              ("Комиссар", "sergeant")):
            with self.subTest(role=role):
                guard = VoteSafety()
                guard.observe(dict(state(role=role), visible_roles={A.casefold(): partner}))
                self.assertIn(A, guard.display()[1])

    def test_twilight_zero_hp_blocks_even_before_the_jail_row(self):
        for rows in ((hit("Борис", 20),), (jail("Борис"),)):
            log = game(*rows, players=PLAYERS)
            game_data = game_state(log)
            self.rules.observe(game_data)
            self.assertTrue(self.rules.block_reason(game_data, A))
            self.assertFalse(self.rules.block_reason(game_data, B))

    def test_clearing_then_editing_preserves_new_names_on_undo(self):
        self.rules.observe(state("58:40 [Борис] я врач"))
        self.rules.edit("101", "add", C)
        self.rules.edit("101", "clear")
        self.rules.edit("101", "add", B)
        self.rules.edit("101", "undo")
        self.assertEqual(self.rules.display()[1], (A, B, C))
        self.rules.edit("101", "auto_checks", False)
        self.assertEqual(self.rules.display()[1], (B, C))

    def test_undo_skips_a_clear_superseded_by_manual_edits(self):
        self.rules.observe(state())
        self.rules.edit("101", "add", A)
        self.rules.edit("101", "clear")
        self.rules.edit("101", "add", B)
        self.rules.edit("101", "clear")
        self.rules.edit("101", "add", B)
        self.rules.edit("101", "undo")
        self.assertEqual(self.rules.display()[1], (A, B))
        self.assertFalse(self.rules.display()[-1])

    def test_scheduled_mafia_vote_can_target_newly_revealed_teammate(self):
        self.rules.set_mode_enabled(None, False)
        initial = state(role="Босс")
        self.rules.observe(initial)
        log = replace(initial["log"], picture_players=(LogPlayer(A, role="mafia", status="alive"),))
        self.assertFalse(self.rules.verify_scheduled(initial, A, log, {}))
        self.rules.edit("101", "remove", A)
        self.assertFalse(self.rules.verify_scheduled(initial, A, log, {}))

    def test_scheduled_vote_observes_last_second_role_claim_and_stop_list(self):
        initial = state()
        self.rules.observe(initial)
        worker = FinishOffWorker(Mock(finish_off_turn=None), self.rules)
        worker.update_game_state(initial)
        vote_key = worker.start_voting(initial["turn_timing"], A, None)
        self.assertIsNotNone(vote_key)
        self.rules.edit("101", "add", A)
        self.assertTrue(worker._block_reason(initial, vote_key))
        self.rules.edit("101", "remove", A)
        fresh = state("59:55 [Вера] я комиссар")
        self.assertTrue(self.rules.verify_scheduled(initial, B, fresh["log"], {}))


class DayReactionTests(unittest.TestCase):
    def setUp(self):
        self.initial = state()
        self.rules = enable_test_modes(VoteSafety())
        self.rules.observe(self.initial)

    def test_selected_player_only_and_no_role_saving_fallback(self):
        opening = ("58:25 [Борис] я врач", "58:27 [Вера] я ком", vote(C, A), vote(E, D), vote(D, A))
        snapshot = state(*opening)
        self.assertFalse(self.evaluate(snapshot, player=B).target)
        self.assertEqual(self.evaluate(snapshot, player=A).target, D)
        self.rules.edit("101", "add", D)
        self.assertFalse(self.evaluate(snapshot, player=A).target)

    def test_do_not_wait_for_a_tie_on_a_protected_runner_up_or_marked_leader(self):
        snapshot = state(vote(A, D), vote(B, C), vote(E, D))
        self.rules.set_marks("101", {D.casefold(): "mafia"})
        self.assertFalse(self.evaluate(snapshot).target)

    def test_final_window_is_in_seconds_and_only_new_votes_count(self):
        rows = [vote(A, D, "59:40"), vote(B, C, "59:41"), vote(E, D, "59:53")]
        before, final = state(*rows[:-1]), state(*rows)
        self.assertFalse(self.evaluate(final, seconds=6, baseline=before).target)
        self.assertEqual(self.evaluate(final, seconds=7, baseline=before).target, C)
        self.assertFalse(self.evaluate(final, baseline=final).target)
        self.assertFalse(self.evaluate(state(*rows, vote("Яна", D, "59:54"))).target)

    def test_role_changes_score_and_jail_closures_stop_armed_day(self):
        watch = DayReaction(self.initial, "follow", A, 6)
        timing = self.initial["turn_timing"]
        second = replace(timing, phase=replace(timing.phase, number=2))
        night = replace(timing, phase=replace(timing.phase, name="boss"))
        for updated in (dict(self.initial, turn_timing=second), dict(self.initial, turn_timing=night),
                        dict(self.initial, own_status="jailed"), dict(self.initial, finish_off_acted=True)):
            self.assertTrue(watch.evaluate(updated, self.rules.snapshot()).finished)

    def test_crucial_vote_in_a_split_and_when_one_player_is_gone(self):
        # 3:1 with three pending can tie. The fourth vote gives 4:1 with two pending.
        rows = [vote(A, D), vote(B, D), vote(C, D), vote(E, A)]
        self.assertFalse(self.evaluate(state(*rows), mode="together").target)
        self.assertEqual(self.evaluate(state(*rows, vote("Яна", D)), mode="together").target, D)
        self.assertFalse(self.evaluate(state(*rows, vote("Яна", C)), mode="together").target)

    def test_reply_skips_an_uncertain_attack_when_a_marked_mafia_player_is_available(self):
        self.rules.set_marks("101", {B.casefold(): "mafia"})
        self.assertFalse(self.evaluate(state(vote(A, ME)), mode="reply").target)
        self.assertEqual(self.evaluate(state(vote(B, ME)), mode="reply").target, B)

    def test_anti_finish_tie_is_checked_again_after_a_late_vote_in_the_same_poll(self):
        snapshot = state(vote(A, D), vote(B, C), vote(E, D), vote("Яна", C))
        self.assertFalse(self.evaluate(snapshot).target)

    def test_delayed_rows_before_known_votes_do_not_swallow_or_replay_a_later_trigger(self):
        baseline = state(vote(A, B, "58:51"))
        for earlier in ("58:51 [Вера] привет", vote(E, ME, "58:50")):
            with self.subTest(earlier=earlier):
                watch = DayReaction(baseline, "reply", "", 6)
                corrected = state(earlier, vote(A, B, "58:51"))
                self.rules.observe(corrected)
                self.assertFalse(watch.evaluate(corrected, self.rules.snapshot()).target)
                latest = state(earlier, vote(A, B, "58:51"), vote(C, ME, "58:53"))
                self.rules.observe(latest)
                self.assertEqual(watch.evaluate(latest, self.rules.snapshot()).target, C)
                self.assertFalse(watch.evaluate(latest, self.rules.snapshot()).target)

    def test_log_ahead_of_the_form_keeps_the_trigger_until_the_form_arrives(self):
        client = Mock(finish_off_turn=None)
        worker = FastVoteWorker(client, self.rules)
        worker.update_game_state(self.initial)
        self.assertTrue(worker.start_voting("follow", [A], "101"))
        ready = state(vote(A, B))
        delayed = dict(ready, can_vote=False, options=[], vote_request_at=None)
        self.rules.observe(delayed)
        worker.update_game_state(delayed)
        worker._react(worker.current_state())
        client.send_vote.assert_not_called()
        worker._wake_event.clear()
        self.rules.observe(ready)
        worker.update_game_state(ready)
        self.assertTrue(worker._wake_event.is_set())
        client.send_vote.return_value = {"ok": True}
        worker._react(worker.current_state())
        client.send_vote.assert_called_once()
        self.assertEqual(client.send_vote.call_args.args[1], "2")
        self.assertFalse(worker.current_state()["vote_active"])

    def test_one_shot_cannot_send_again_after_a_transition_or_an_uncertain_post(self):
        client = Mock(finish_off_turn=None)
        worker = FastVoteWorker(client, self.rules)
        worker.update_game_state(self.initial)
        self.assertTrue(worker.start_voting("follow", [A], "101"))
        first = state(vote(A, B))
        self.rules.observe(first)
        worker.update_game_state(first)
        client.send_vote.return_value = {"ok": False, "uncertain": True}
        worker._react(worker.current_state())
        self.assertFalse(worker.current_state()["vote_active"])
        self.assertEqual(client.send_vote.call_count, 1)

    def test_stop_or_changed_turn_blocks_a_queued_send(self):
        for cancel in ("stop", "turn", "form", "stale", "frozen"):
            with self.subTest(cancel=cancel):
                client = Mock(finish_off_turn=None)
                guard = VoteSafety()
                worker = FastVoteWorker(client, guard)
                guard.observe(self.initial)
                worker.update_game_state(self.initial)
                self.assertTrue(worker.start_voting("reply", [], "101"))
                event = state(vote(A, ME))
                guard.observe(event)
                worker.update_game_state(event)

                def send(party, value, can_send, **kwargs):
                    self.assertTrue(can_send())
                    turn = event["turn_timing"]
                    if cancel == "stop":
                        worker.stop_voting()
                    else:
                        changes = {"turn": {"turn_timing": replace(turn, phase=replace(turn.phase, name="night"))},
                                   "form": {"vote_revision": 2}, "stale": {"stale": True}, "frozen": {"own_status": "frozen"}}
                        worker.update_game_state(dict(event, **changes[cancel]))
                    self.assertFalse(can_send())
                    return {"ok": False, "error": "vote cancelled"}

                client.send_vote.side_effect = send
                worker._react(worker.current_state())
                self.assertEqual(client.send_vote.call_count, 1)

    def evaluate(self, state, *, mode="equalize", player=D, seconds=6, baseline=None):
        self.rules.observe(state)
        return DayReaction(baseline or self.initial, mode, player, seconds).evaluate(state, self.rules.snapshot())

    def test_tie_with_marked_mafia_only_when_needed_in_last_six_seconds(self):
        self.rules.set_marks("101", {C.casefold(): "mafia"})
        opening = [vote(A, D), vote(B, C), vote(C, E)]
        for stamp, expected in (("59:53", ""), ("59:54", C), ("59:59", C), ("00:00", "")):
            with self.subTest(stamp=stamp):
                votes = [vote(A, D, "59:00"), vote(B, C, "59:01"), vote(C, E, "59:02"), vote(E, D, stamp)]
                self.assertEqual(self.evaluate(state(*votes)).target, expected)
        self.assertFalse(self.evaluate(state(*opening)).target)
        self.assertFalse(self.evaluate(state(*opening, vote(E, D)), seconds=4).target)
        self.assertEqual(self.evaluate(state(*opening, vote(E, D)), seconds=5).target, C)
        self.assertFalse(self.evaluate(state(*opening, vote(E, D), vote("Яна", E))).target)

    def test_no_tie_if_behind_by_two_or_equalizer_is_protected(self):
        self.assertFalse(self.evaluate(state(vote(A, D), vote(B, D))).target)
        self.rules.edit("101", "add", C)
        result = self.evaluate(state(vote(A, D), vote(B, C), vote(C, D)))
        self.assertFalse(result.target)
        self.assertTrue(result.reason)
        self.assertFalse(self.evaluate(state(vote(A, D), vote(B, C))).target)
        self.assertFalse(self.evaluate(state(vote(A, B), vote(B, C), vote(C, B))).target)

    def test_reply_and_follow_ignore_history_and_respect_new_disclosures_in_same_poll(self):
        baseline = state(vote(A, ME))
        watch = DayReaction(baseline, "reply", "", 6)
        self.assertFalse(watch.evaluate(baseline, self.rules.snapshot()).target)
        game = state(vote(A, ME), vote(B, ME))
        self.assertEqual(watch.evaluate(game, self.rules.snapshot()).target, B)
        self.assertFalse(watch.evaluate(game, self.rules.snapshot()).target)
        self.assertEqual(self.evaluate(state(vote(A, B)), mode="follow", player=A).target, B)
        self.assertFalse(self.evaluate(state(vote(A, B), "59:55 [Вера] я врач"), mode="follow", player=A).target)
        self.assertFalse(self.evaluate(state(vote(A, ME), "59:55 [Борис] я ком"), mode="reply").target)

    def test_clinching_fourth_vote_not_third_or_duplicate_or_closed_day(self):
        first = state(vote(A, D), vote(B, D), vote(C, D))
        fourth = state(vote(A, D), vote(B, D), vote(C, D), vote(E, D))
        watch = DayReaction(self.initial, "together", D, 6)
        self.assertFalse(watch.evaluate(first, self.rules.snapshot()).target)
        self.assertEqual(watch.evaluate(fourth, self.rules.snapshot()).target, D)
        self.assertFalse(watch.evaluate(fourth, self.rules.snapshot()).target)
        closed = state(system("59:59", "Внимание! Сейчас будет следующий ход."))
        self.assertTrue(watch.evaluate(closed, self.rules.snapshot()).finished)

    def test_reply_considers_other_new_attackers_when_first_is_blocked(self):
        self.rules.edit("101", "add", A)
        self.assertEqual(self.evaluate(state(vote(A, ME), vote(B, ME)), mode="reply").target, B)
        self.assertFalse(self.evaluate(state(vote(A, ME), vote(C, D)), mode="reply").target)

    def test_join_uses_only_new_votes_for_its_target_anywhere_in_the_poll(self):
        old = vote(A, B, "58:05")
        watch = DayReaction(state(old), "join", B, 6)
        unrelated = vote(B, C, "58:10")
        self.assertFalse(watch.evaluate(state(old, unrelated), self.rules.snapshot()).target)
        current = state(old, unrelated, vote(D, B), vote(E, C))
        self.rules.observe(current)
        self.assertFalse(watch.evaluate(dict(current, can_vote=False), self.rules.snapshot()).target)
        self.assertEqual(watch.evaluate(current, self.rules.snapshot()).target, B)
        self.assertFalse(watch.evaluate(current, self.rules.snapshot()).target)

    def test_join_checks_the_destination_and_stops_on_a_new_disclosure(self):
        self.rules.edit("101", "add", A)
        self.assertEqual(self.evaluate(state(vote(A, B)), mode="join", player=B).target, B)
        disclosed = state(vote(A, B), "59:55 [Вера] я врач")
        decision = self.evaluate(disclosed, mode="join", player=B)
        self.assertTrue(decision.finished)
        self.assertFalse(decision.target)
        self.assertFalse(self.evaluate(state(vote(ME, B)), mode="join", player=B).target)
        self.assertFalse(self.evaluate(state(vote(A, ME)), mode="join", player=ME).target)

    def test_stop_list_and_form_jail_apply_to_each_day_mode(self):
        for mode, player, rows in (
                ("follow", B, (vote(B, A),)), ("reply", "", (vote(A, ME),)),
                ("join", A, (vote(B, A),)),
                ("together", A, (vote(B, A), vote(C, A), vote(D, A), vote(E, A))),
                ("equalize", D, (vote(B, D), vote(E, A), vote(C, D)))):
            with self.subTest(mode=mode):
                current = state(*rows)
                self.assertEqual(self.evaluate(current, mode=mode, player=player).target, A)
                self.rules.edit("101", "add", A)
                self.assertFalse(self.evaluate(current, mode=mode, player=player).target)
                self.rules.edit("101", "remove", A)
                for status in ("pending_jail", "jailed", "dead"):
                    changed = dict(current, statuses={A.casefold(): status})
                    self.assertFalse(self.evaluate(changed, mode=mode, player=player).target)

    def test_equalizer_uses_other_legal_candidate_at_same_score(self):
        self.rules.edit("101", "add", A)
        current = state(vote(B, A), vote(C, E), vote(D, C), vote(E, D), vote(A, D))
        self.assertEqual(self.evaluate(current).target, C)

    def test_equalizer_prefers_only_legal_mafia_marks(self):
        current = state(vote(B, A), vote(C, E), vote(D, C), vote(E, D), vote(A, D))
        self.rules.set_marks("101", {E.casefold(): "mafia"})
        self.assertEqual(self.evaluate(current).target, E)
        self.rules.edit("101", "add", E)
        self.assertEqual(self.evaluate(current).target, A)
        self.rules.edit("101", "remove", E)
        current["statuses"] = {E.casefold(): "jailed"}
        self.assertEqual(self.evaluate(current).target, A)

    def test_confirmed_freeze_changes_early_closure(self):
        third = state(vote(A, D), vote(B, D), vote(C, D), players=PLAYERS)
        self.assertFalse(self.evaluate(third, mode="together").target)
        third["freeze"] = FreezeAssessment((FrozenPlayer(E, "freeze", confirmed=True),), (), (), False)
        self.assertEqual(self.evaluate(third, mode="together").target, D)

    def test_log_trigger_does_not_poll_form_and_rechecks_after_lock(self):
        client = Mock(finish_off_turn=None)
        worker = FastVoteWorker(client, self.rules)
        worker.update_game_state(self.initial)
        worker.start_voting("follow", [A], "101")
        next_state = state(vote(A, B))
        self.rules.observe(next_state)
        worker.update_game_state(next_state)
        sent = []

        def send(party, value, can_send, **kwargs):
            self.assertTrue(can_send())
            self.rules.edit("101", "add", B)
            self.assertFalse(can_send())
            sent.append(value)
            return {"ok": True}

        client.send_vote.side_effect = send
        worker._react(worker.current_state())
        self.assertEqual(sent, ["2"])
        self.assertFalse(worker.current_state()["vote_active"])
        client.fetch_vote_state.assert_not_called()
        client.fetch_log_state.assert_not_called()


class VotePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_stop_list_changes_while_choosing_an_action(self):
        page = FinishOffPage({}, Language("ru"))
        self.addCleanup(page.close)
        game = state()
        guard = page.vote_safety = VoteSafety()
        guard.observe(game)
        page.set_presence_state(game)
        page.mode_protection.click()
        page.targets_combo.setCurrentIndex(page.targets_combo.findText(A))
        page.stop_list._change("add", A)
        self.assertFalse(page.start_button.isEnabled())
        self.assertEqual(page.targets_combo.findText(A), -1)
        self.assertIn("стоп", page.start_button.toolTip().casefold())
        page.mode_protection.click()
        self.assertGreaterEqual(page.targets_combo.findText(A), 0)
        page.targets_combo.setCurrentIndex(page.targets_combo.findText(A))
        self.assertTrue(page.start_button.isEnabled())
        page.mode_protection.click()
        self.assertEqual(page.targets_combo.findText(A), -1)
        page.stop_list._change("clear")
        page.targets_combo.setCurrentIndex(page.targets_combo.findText(A))
        self.assertTrue(page.start_button.isEnabled())
        page.stop_list._change("undo")
        self.assertFalse(page.start_button.isEnabled())
        for mode, ready in (("together", False), ("join", False), ("equalize", True), ("follow", True)):
            page.target_mode_combo.setCurrentIndex(page.target_mode_combo.findData(mode))
            if not guard.mode_enabled(mode):
                page.mode_protection.click()
            page.targets_combo.setCurrentIndex(page.targets_combo.findText(A))
            self.assertEqual(page.start_button.isEnabled(), ready)

    def test_role_specific_queue_and_arming(self):
        page = FinishOffPage({}, Language("ru"))
        self.addCleanup(page.close)
        for role, expected in (("Босс", ["day", "boss", "mafia"]), ("Мафия", ["day", "mafia"]),
                               ("Маньяк", ["day", "maniac"]), ("Врач", ["day", "doctor"]),
                               ("Комиссар", ["day", "commissioner"]), ("Якудза", ["day", "yakuza"])):
            with self.subTest(role=role):
                page.set_presence_state(state(role=role))
                self.assertEqual([page.phase_combo.itemData(i) for i in range(1, page.phase_combo.count())], expected)
        page.set_presence_state(state(role="Босс"))
        selected = []
        page.start_requested.connect(selected.append)
        page.target_mode_combo.setCurrentIndex(page.target_mode_combo.findData("C"))
        for action in ("boss", "mafia", "day"):
            page.phase_combo.setCurrentIndex(page.phase_combo.findData(action))
            page.targets_combo.setCurrentIndex(1)
            page.add_button.click()
        page.start_button.click()
        self.assertEqual(selected[-1]["actions"], ["boss", "mafia", "day"])
        page.target_mode_combo.setCurrentIndex(page.target_mode_combo.findData("reply"))
        page.start_button.click()
        self.assertEqual(selected[-1]["mode"], "reply")
        self.assertFalse(selected[-1]["targets"])
        page.target_mode_combo.setCurrentIndex(page.target_mode_combo.findData("equalize"))
        self.assertEqual(page.seconds_spin.value(), 6)

    def test_phase_queues_do_not_consume_a_night_target_by_day(self):
        worker = FastVoteWorker(Mock())
        worker.update_game_state(state(role="Босс"))
        worker.start_voting("C", [D, C, E], "101", actions=("boss", "day", "mafia"))
        current = worker.current_state()
        self.assertEqual(worker._next_index(current), 1)
        worker._record_vote(current["generation"], 1)
        self.assertEqual(worker._next_index(worker.current_state()), -1)
        self.assertEqual(worker.current_state()["position"], 0)

    def test_boss_queue_distinguishes_freeze_from_the_common_night(self):
        worker = FastVoteWorker(Mock())
        opening = state(role="Босс")
        timing = opening["turn_timing"]
        worker.update_game_state(opening)
        worker.start_voting("C", [D, C, B], "101", actions=("mafia", "boss", "day"))
        for phase, expected in (("boss", 1), ("night", 0), ("day", 2)):
            turn = replace(timing, phase=replace(timing.phase, name=phase))
            worker.update_game_state(dict(opening, turn_timing=turn))
            snapshot = worker.current_state()
            self.assertEqual(worker._next_index(snapshot), expected)
            worker._record_vote(snapshot["generation"], expected)
        self.assertEqual(worker._next_index(worker.current_state()), -1)
