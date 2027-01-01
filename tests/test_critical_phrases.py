"""End-to-end decisions from real parser rows down to the last send guard."""

from dataclasses import replace
from threading import Event, Thread
import unittest
from unittest.mock import Mock

from core.anti_check import AFTER_SECONDS, BEFORE_SECONDS, CHAT_LIMIT, CheckOptions, CheckSession, addressed_message
from core.critical_phrases import PhraseDetector, important_rows
from core.critical_monitor import CriticalInfoMonitor
from core.live_log import build_live_log
from core.log_parser import LogEvent
from core.workers import AntiCheckWorker
from test_calc import game, PLAYERS
from test_log_parser import system


NIGHT = system("01:00", "Ход комиссара.")
DAY = system("02:00", "Наступил день.")
CHECK = "02:01 [Даша] Лера мафия"
WHISPER = system("02:01", "Даша что-то шепнула Лера .")
VISIBLE = system("02:01", "Даша что-то шепнула Лера мафия .")


def setup_session(*rows, **options):
    log = game(NIGHT, *rows)
    session = CheckSession(log.game_id, CheckOptions("MAF", **options))
    assert session.update(log, "Иван") == ()
    return session


def replay(*rows, **options):
    session = setup_session(**options)
    return session.update(game(NIGHT, *rows), "Иван")


class PhraseTests(unittest.TestCase):
    def test_child_result_has_one_family_and_one_recipient(self):
        for result in ("ВДБ", "ВСБ", "внебрачная дочь босса", "внебрачный сын босса",
                       "внебрачное дитя босса", "дочь босса", "вдб.. лав не убьет меня"):
            for prefix in ("", "не "):
                with self.subTest(result=result, prefix=prefix):
                    log = game(NIGHT, DAY, f"02:01 [Даша] to[Лера] {prefix}{result}")
                    history = CriticalInfoMonitor(PhraseDetector).update(log).history
                    checks = [row.signal for row in history if row.signal.level == "high" and row.signal.result_cues]
                    self.assertEqual(len(checks), 1)
                    self.assertEqual(checks[0].targets, ("Лера",))
                    self.assertEqual([(cue.family, cue.negated) for cue in checks[0].result_cues],
                                     [("child", bool(prefix))])
                    self.assertTrue(build_live_log(log).messages[-1].important)
        for result in ("ВДБ?", "внебрачная дочь босса?", "кто внебрачный сын босса?"):
            log = game(NIGHT, DAY, f"02:01 [Даша] to[Лера] {result}")
            self.assertFalse(any(row.signal.level == "high" and row.signal.result_cues
                                 for row in CriticalInfoMonitor(PhraseDetector).update(log).history))

    def test_existing_signals_reach_the_desktop_feed(self):
        for phrase in ("я ком", "я комиссар", "я сержант", "я врач", "я в морозе",
                       "я проверил Лера мафия", "Лера чиж", "прова Лера босс",
                       "Лера чч", "to[Лера] мафия", "я ком, Лера чиж", "проверка Лера честная"):
            with self.subTest(phrase=phrase):
                log = game(NIGHT, DAY, "02:01 [Даша] " + phrase)
                self.assertTrue(build_live_log(log).messages[-1].important)

    def test_context_is_not_an_alert(self):
        for phrase in ("добрый день", "привет", "кто ком?", "проверь Леру", "проверю Лера",
                       "private[Лера мафия]", "ты ком?", "Лера мафия?", "что значит ком?", "ночь началась"):
            with self.subTest(phrase=phrase):
                self.assertFalse(build_live_log(game(NIGHT, DAY, "02:03 [Даша] " + phrase)).messages[-1].important)

    def test_special_whisper_uses_real_system_author_and_exact_nickname(self):
        names = (*PLAYERS, "Белый Кот")
        for suffix in ("мафия", "чиж", "маф", "честная", "босс", "МАФИЯ", "не маф"):
            with self.subTest(suffix=suffix):
                log = game(system("10:01", f"Даша что-то шепнула Белый Кот {suffix} ."), players=names)
                row = log.events[-1]
                signal, = PhraseDetector(log.players).feed(row)
                self.assertEqual((signal.kind, signal.actor, signal.targets), ("whisper_result", "Даша", ("Белый Кот",)))
                self.assertTrue(build_live_log(log).messages[-1].important)
        for word in ("привет", "мафия онлайн", "маф?", "проверь"):
            log = game(system("10:01", f"Даша что-то шепнула Лера {word} ."))
            self.assertNotIn(log.events[-1].index, important_rows(log))
        log = game(VISIBLE, players=(*PLAYERS, "Лера мафия"))
        self.assertNotIn(log.events[-1].index, important_rows(log))

    def test_initial_history_and_incremental_highlights_match_with_hidden_rows(self):
        log = game(NIGHT, "01:40 [Даша] привет", "01:42 [Лера] я ком",
                   system("01:45", "Даша что-то шепнула Лера ."),
                   system("01:47", "Внимание! Сейчас будет следующий ход."), DAY, CHECK)
        monitor = CriticalInfoMonitor(PhraseDetector)
        for end in range(len(log.events) + 1):
            partial = replace(log, events=log.events[:end])
            self.assertEqual(important_rows(partial, monitor), important_rows(partial))
        whisper = next(row for row in log.events if row.kind == "whisper")
        self.assertIn(whisper.index, important_rows(log))
        self.assertNotIn(whisper.index, important_rows(replace(log, events=log.events[:whisper.index+1]), monitor))
        self.assertNotIn(whisper.index, important_rows(replace(log, events=log.events[:whisper.index+1], complete=False)))
        hidden = replace(log.events[-1], night_detail=True)
        self.assertNotIn(hidden.index, important_rows(replace(log, events=(*log.events[:-1], hidden))))

    def test_canonical_api_is_public_only_even_in_archives(self):
        detector = PhraseDetector(PLAYERS)
        for i, kind in enumerate(("private_chat", "chat")):
            event = LogEvent(i, kind, "я комиссар", 10, actor="Даша", night_detail=i == 1)
            self.assertEqual(detector.feed(event), ())
        self.assertFalse(detector.active_roles)


class CheckSessionTests(unittest.TestCase):
    def test_explicit_boss_feminine_result_from_game_4722481(self):
        names = (*PLAYERS, "Ростовский", "японская мать")
        for before in (False, True):
            for whispers in (False, True):
                with self.subTest(before=before, whispers=whispers):
                    initial = game(NIGHT, system("22:27", "Внимание! Сейчас будет следующий ход."), players=names)
                    session = CheckSession(initial.game_id, CheckOptions("MAF", before, whispers))
                    self.assertEqual(session.update(initial, "Иван"), ())
                    updated = game(NIGHT, system("22:27", "Внимание! Сейчас будет следующий ход."),
                                   "22:32 [Ростовский] to[японская мать] БОССИХА", players=names)
                    self.assertEqual(session.update(updated, "Иван"), ("Ростовский",))
                    self.assertTrue(session.still_eligible(updated, "Ростовский"))
                    self.assertEqual(session.update(updated, "Иван"), ())
        self.assertEqual(replay("22:32 [Даша] to[Лера] БОССИХА?"), ())

    def test_direct_and_addressed_results_target_only_the_author(self):
        for phrase in ("Лера маф", "Лера чиж", "я ком Лера маф", "Лера мафия!",
                       "проверка Лера честная", "to[Лера] мафия", "Лера чч", "Лера чиж, я ком",
                       "мафия Лера", "Лера — чиж", "прова Лера босс", "Лера мир"):
            with self.subTest(phrase=phrase):
                self.assertEqual(replay(DAY, "02:01 [Даша] " + phrase), ("Даша",))

    def test_noise_and_denials_cannot_trigger_a_post(self):
        for phrase in ("я ком", "я не ком", "привет", "я врач", "я в морозе", "Лера мафия онлайн",
                       "проверь Леру", "есть прова?", "да", "нет", "мне кажется Лера маф",
                       "Лера маф?", "Лера маф по мне", "Лера маф по чату", "не проверял",
                       "проверка Лера", "проверю Лера", "мафия", "Лера шепнула", "Лера честная?",
                       "private[Лера мафия]", "phone[Лера] мафия", "Даша что-то шепнула Лера мафия .",
                       "например Лера мафия", "Олег мафия", "если Лера мафия", "Лера мафия по голосу"):
            with self.subTest(phrase=phrase):
                self.assertEqual(replay(DAY, "02:01 [Даша] " + phrase), ())

    def test_whisper_toggle_and_always_visible_result(self):
        for before in (False, True):
            for whispers in (False, True):
                with self.subTest(before=before, whispers=whispers):
                    opts = {"before": before, "whispers": whispers}
                    self.assertEqual(replay(DAY, WHISPER, **opts), ("Даша",) if whispers else ())
                    self.assertEqual(replay(DAY, VISIBLE, **opts), ("Даша",))
                    self.assertEqual(replay(VISIBLE, **opts), ("Даша",))
                    self.assertEqual(replay(WHISPER, **opts), ())
                    self.assertEqual(replay(DAY, WHISPER, VISIBLE, CHECK, **opts), ("Даша",))
                    self.assertEqual(replay(DAY, system("02:01", "Иван что-то шепнул Лера мафия ."), **opts), ())

    def test_exclusion_is_a_hard_actor_rule_even_for_visible_results(self):
        for line in (WHISPER, VISIBLE, CHECK, "02:01 [Даша] проверка Лера чиж"):
            for name in ("Даша", " даша ", "ДАША"):
                with self.subTest(line=line, excluded=name):
                    self.assertEqual(replay(DAY, line, excluded={name}, before=True), ())
            self.assertEqual(replay(DAY, line, excluded={"Лера", "Даш"}), ("Даша",))
        self.assertEqual(replay(DAY, "02:01 [Незнакомец] Лера маф"), ())
        self.assertEqual(replay(DAY, "02:01 [Иван] Лера маф"), ())
        self.assertEqual(replay(DAY, "02:01 [Даша] проверка Лера", "02:02 [Даша] маф", excluded={"Даша"}), ())

    def test_transition_edges_and_preceding_same_clock_are_causal(self):
        for delta in range(-10, 12):
            with self.subTest(seconds=delta):
                stamp = f"{(120 + delta)//60:02}:{(120 + delta)%60:02}"
                text = f"{stamp} [Даша] Лера мафия"
                whisper = system(stamp, "Даша что-то шепнула Лера .")
                for line in (text, whisper):
                    rows = (line, DAY) if delta < 0 else (DAY, line)
                    for enabled in (False, True):
                        expect = (-BEFORE_SECONDS if enabled else 0) <= delta <= AFTER_SECONDS
                        self.assertEqual(replay(*rows, before=enabled), ("Даша",) if expect else ())
        self.assertEqual(replay(CHECK, system("02:01", "Наступил день.")), ())
        self.assertEqual(replay(CHECK, system("02:01", "Наступил день."), before=True), ("Даша",))

    def test_prior_result_is_only_released_after_real_phase_arrives(self):
        phrase = "01:57 [Даша] Лера маф"
        fake = "01:59 [Лера] Наступил день."
        session = setup_session(before=True)
        self.assertEqual(session.update(game(NIGHT, phrase, fake), "Иван"), ())
        self.assertEqual(session.update(game(NIGHT, phrase, fake, DAY), "Иван"), ("Даша",))
        self.assertEqual(replay(phrase, DAY, excluded={"Даша"}, before=True), ())
        self.assertEqual(replay(phrase, DAY), ())
        self.assertEqual(replay(phrase, "01:58 [Даша] Лера маф", DAY, before=True), ("Даша",))

    def test_correction_keeps_previous_replies_and_never_reacts_to_late_messages(self):
        session = setup_session()
        self.assertEqual(session.update(game(NIGHT, DAY, CHECK), "Иван"), ("Даша",))
        prior = "01:40 [Лера] привет"
        self.assertEqual(session.update(game(NIGHT, prior, DAY, CHECK), "Иван"), ())
        self.assertEqual(session.update(game(NIGHT, prior, DAY, CHECK, WHISPER), "Иван"), ())
        late = "02:08 [Борис] тест"
        self.assertFalse(replay(DAY, CHECK, late))
        self.assertEqual(replay(DAY, VISIBLE, late, whispers=False), ("Даша",))

    def test_same_result_before_arming_or_outside_the_window_is_not_a_previous_reply(self):
        for phrase in ("Лера маф", "Лера чиж", "прова Лера мафия", "to[Лера] маф", "проверка Лера, маф"):
            historical = "01:25 [Даша] " + phrase
            fresh = "02:01 [Даша] " + phrase
            for marker in (DAY, system("02:00", "Внимание! Сейчас будет следующий ход.")):
                with self.subTest(phrase=phrase, marker=marker):
                    session = setup_session(historical)
                    log = game(NIGHT, historical, marker, fresh)
                    self.assertEqual(session.update(log, "Иван"), ("Даша",))
                    twice = game(NIGHT, historical, marker, fresh, "02:03 [Даша] " + phrase)
                    self.assertEqual(session.update(twice, "Иван"), ())
                    self.assertEqual(replay(historical, marker, fresh, before=True), ("Даша",))

    def test_silent_initial_history_repeated_snapshot_and_backfill(self):
        session = setup_session(DAY, CHECK)
        for rows in [(DAY,), (DAY, CHECK), ("01:59 [Борис] Лера маф", DAY, CHECK)]:
            self.assertEqual(session.update(game(NIGHT, *rows), "Иван"), ())
        current = game(NIGHT, DAY, CHECK, "02:02 [Фёдор] Лера маф")
        self.assertEqual(session.update(current, "Иван"), ("Фёдор",))
        self.assertEqual(session.update(current, "Иван"), ())
        self.assertEqual(session.update(replace(current, events=tuple(current.events)), "Иван"), ())
        self.assertEqual(session.update(game(NIGHT, DAY, CHECK, "02:02 [Фёдор] Лера маф", "02:03 [Фёдор] Лера чиж"), "Иван"), ())

    def test_multiple_speakers_and_new_transitions(self):
        session = setup_session()
        one = game(NIGHT, DAY, CHECK, "02:02 [Оля] Борис чиж")
        self.assertEqual(session.update(one, "Иван"), ("Даша", "Оля"))
        self.assertEqual(session.update(game(NIGHT, DAY, CHECK, "02:02 [Оля] Борис чиж",
                                             system("04:00", "Ход босса."), "04:01 [Даша] Борис чиж"),
                                        "Иван"), ("Даша",))

    def test_left_player_and_late_night_detail_are_not_speakers(self):
        session = setup_session()
        log = game(NIGHT, DAY, CHECK)
        gone = LogEvent(40, "jail", "Система", 122, target="Даша")
        self.assertFalse(session.update(replace(log, events=(*log.events, gone)), "Иван"))
        self.assertFalse(setup_session().update(replace(log, events=(*log.events[:-1],replace(log.events[-1], night_detail=True))), "Иван"))

    def test_incomplete_archived_changed_party_or_missing_identity_never_send(self):
        for field in ({"complete": False}, {"game_id": "102"}, {"state": "finished"}, {"state": "stopped"}):
            self.assertEqual(setup_session().update(replace(game(NIGHT, DAY, CHECK), **field), "Иван"), ())
        self.assertEqual(setup_session().update(game(NIGHT, DAY, CHECK), ""), ())

    def test_address_length_guards_and_literal_nicknames(self):
        self.assertEqual(addressed_message("Белый Кот", "MAF"), "to[Белый Кот] MAF")
        for actor in ("", "evil] to[victim", "bad[", "flop\n"):
            with self.assertRaises(ValueError):
                addressed_message(actor, "MAF")
        space = CHAT_LIMIT - len("to[Борис] ")
        self.assertEqual(len(addressed_message("Борис", "a" * space)), CHAT_LIMIT)
        with self.assertRaises(ValueError):
            addressed_message("Борис", "a" * (space + 1))


    def test_commas_with_explicit_check_marker_require_real_subject_and_result(self):
        for result in ("чиж", "маф", "мафия", "мирная", "босс", "не маф"):
            for phrase in (f"прова Лера, {result}", f"проверка Лера, {result}!", f"Лера, проверка, {result}"):
                with self.subTest(phrase=phrase):
                    self.assertEqual(replay(DAY, "02:01 [Даша] " + phrase), ("Даша",))
                    self.assertTrue(build_live_log(game(NIGHT, DAY, "02:01 [Даша] " + phrase)).messages[-1].important)
        for text in ("проверка Лера, мафия?", "проверка Олег, маф", "проверка Лера, мафия онлайн",
                     "Лера мафия! Это цитата", "Лера маф, шучу", "Лера маф! Шутка", "Лера маф, откат",
                     "не проверка, Лера мафия", "я не проверял, Лера мафия", "это прикол, Лера мафия"):
            with self.subTest(text=text):
                self.assertFalse(replay(DAY, "02:01 [Даша] " + text))

    def test_isolated_whisper_suffix_and_unknown_public_addressee(self):
        for phrase in ("Лера мафия", "Лера чиж", "Лера босс", "Лера мир", "Лера ман"):
            with self.subTest(phrase=phrase):
                whisper = system("03:07", f"Даша что-то шепнула {phrase} .")
                self.assertEqual(replay(whisper, whispers=False, before=False), ("Даша",))
                self.assertEqual(replay(whisper, whispers=True, excluded={"ДАША"}), ())
        to_unknown = system("02:01", "Даша что-то шепнула Незнакомец .")
        self.assertEqual(replay(DAY, to_unknown, whispers=True), ("Даша",))
        self.assertEqual(replay(DAY, to_unknown, whispers=False), ())
        self.assertFalse(replay(DAY, system("02:01", "Чужой что-то шепнул Лера мафия .")))
        self.assertFalse(replay(DAY, "02:01 [Лера] Даша что-то шепнула Лера мафия ."))

    def test_windows_for_checks_and_whispers_across_each_transition_type(self):
        for reason in ("day", "boss", "night", "commissioner", "yakuza"):
            for kind in ("phase", "close", "auto_night"):
                for before in (False, True):
                    for row in (CHECK, WHISPER):
                        with self.subTest(kind=kind, reason=reason, before=before, row=row):
                            log = game(NIGHT, DAY, row)
                            marker = replace(log.events[-2], kind=kind, reason=reason, at=122 if before else 120)
                            check = replace(log.events[-1], index=marker.index if before else log.events[-1].index)
                            if before:
                                marker = replace(marker, index=check.index + 1)
                            pair = (check, marker) if before else (marker, check)
                            snapshot = replace(log, events=(*log.events[:-2], *pair))
                            session = setup_session(before=before)
                            self.assertEqual(session.update(snapshot, "Иван"), ("Даша",))
                            self.assertEqual(session.update(snapshot, "Иван"), ())

    def test_correction_in_last_second_is_baseline_but_real_append_is_fresh(self):
        tail = "02:01 [Лера] всем привет"
        session = setup_session(DAY, tail)
        self.assertEqual(session.update(game(NIGHT, DAY, CHECK, tail), "Иван"), ())
        self.assertEqual(session.update(game(NIGHT, DAY, CHECK, tail, "02:01 [Борис] Лера маф"), "Иван"), ("Борис",))
        self.assertEqual(session.update(game(NIGHT, DAY, VISIBLE), "Иван"), ())
        self.assertEqual(session.update(game(NIGHT, DAY, CHECK, tail), "Иван"), ())

    def test_baseline_never_releases_early_messages_on_the_first_transition(self):
        early = "01:59 [Даша] Лера мафия"
        session = setup_session(early, before=True)
        self.assertEqual(session.update(game(NIGHT, early, DAY), "Иван"), ())

    def test_old_batch_does_not_reply_to_a_completed_transition(self):
        self.assertFalse(replay(DAY, CHECK, system("04:00", "Ход босса.")))
        self.assertEqual(replay(DAY, CHECK, system("04:00", "Ход босса."), "04:01 [Лера] Даша маф"), ("Лера",))

    def test_public_actions_do_not_derive_from_questions_tutorials_or_private_rows(self):
        for word in ("чиж", "маф", "мафия", "мирная", "босс"):
            for text in (f"Лера {word}?", f"to[Лера] ты {word}?", f"private[Лера {word}]",
                         f"по мне Лера {word}", f"если Лера {word}", f"мне кажется Лера {word}",
                         f"Лера {word} по чату", f"почему Лера {word}?", f"phone[Лера] {word}"):
                with self.subTest(text=text):
                    self.assertFalse(replay(DAY, f"02:01 [Даша] {text}", before=True))

    def test_different_real_names_with_same_result_suffix(self):
        players = (*PLAYERS, "Лера мафия")
        log = game(NIGHT, players=players)
        session = CheckSession(log.game_id, CheckOptions("MAF", whispers=False))
        session.update(log, "Иван")
        self.assertFalse(session.update(game(NIGHT, VISIBLE, players=players), "Иван"))

    def test_excluded_player_does_not_establish_a_check_or_role_context(self):
        session = setup_session(excluded={" ДАША "})
        log = game(NIGHT, DAY, "02:01 [Даша] я ком", "02:02 [Даша] проверка Лера маф", VISIBLE)
        self.assertEqual(session.update(log, "Иван"), ())
        self.assertFalse(session.detector.active_roles)

    def test_manual_exclusions_can_change_without_adding_automatic_entries(self):
        session = setup_session()
        session.set_excluded({" ДАША "})
        log = game(NIGHT, DAY, CHECK)
        self.assertEqual(session.update(log, "Иван"), ())
        self.assertEqual(session.options.excluded, frozenset({"даша"}))
        session.set_excluded(())
        self.assertTrue(session.eligible("Даша"))
        self.assertFalse(session.eligible("Иван"))
        session.departed.add("даша")
        self.assertFalse(session.eligible("Даша"))
        self.assertFalse(session.options.excluded)

    def test_normalised_self_and_excluded_nicknames_do_not_match_other_people(self):
        players = (*PLAYERS, "Белый Кот", "Белый Кот 2")
        log = game(NIGHT, DAY, players=players)
        session = CheckSession(log.game_id, CheckOptions("MAF", excluded={"  БЕЛЫЙ   КОТ "}))
        session.update(log, "ИВАН")
        log = game(NIGHT, DAY, "02:01 [Белый Кот] Лера мафия", "02:02 [Белый Кот 2] Лера мафия",
                   "02:02 [Иван] Лера мафия", players=players)
        self.assertEqual(session.update(log, " иВаН "), ("Белый Кот 2",))


class CheckWorkerTests(unittest.TestCase):
    def test_live_exclusions_are_checked_again_before_sending(self):
        _, worker, session, _ = self.ready_worker()
        self.assertTrue(worker._can_send(session, "Даша"))
        worker.set_excluded({"Даша"})
        self.assertFalse(worker._can_send(session, "Даша"))
        worker.set_excluded(())
        self.assertTrue(worker._can_send(session, "Даша"))

    def ready_worker(self):
        client = Mock()
        worker = AntiCheckWorker(client)
        state = dict(in_party=True, party_id="101", nickname="Иван", log=game(NIGHT, DAY))
        worker.update_game_state(state)
        self.assertTrue(worker.arm(CheckOptions("MAF")))
        session = worker._session
        session.update(state["log"], "Иван")
        state = dict(state, log=game(NIGHT, DAY, CHECK))
        worker.update_game_state(state)
        self.assertEqual(session.update(state["log"], "Иван"), ("Даша",))
        return client, worker, session, state

    def test_last_send_guard_revalidates_current_snapshot_on_the_same_party(self):
        for update in ({"in_party": False}, {"party_id": "102"}, {"stale": True}, {"nickname": " даша "},
                       {"nickname": ""}, {"log": None}, {"log": game(NIGHT, DAY)}, {"log": game(NIGHT, DAY, WHISPER)},
                       {"log": game(NIGHT, DAY, CHECK, system("04:00", "Ход босса."))}):
            with self.subTest(update=update):
                client, worker, session, state = self.ready_worker()
                self.assertTrue(worker._can_send(session, "Даша"))
                worker.update_game_state(dict(state, **update))
                self.assertFalse(worker._can_send(session, "Даша"))
                worker._respond(session, "Даша")
                client.send_chat_message.assert_not_called()
        _, worker, session, state = self.ready_worker()
        log = state["log"]
        gone = LogEvent(40, "jail", "Система", 122, target="Даша")
        worker.update_game_state(dict(state, log=replace(log, events=(*log.events, gone))))
        self.assertFalse(worker._can_send(session, "Даша"))
        worker.update_game_state(dict(state, log=game(NIGHT, DAY, CHECK, "02:02 [Лера] привет")))
        self.assertTrue(worker._can_send(session, "Даша"))

    def test_queued_send_expires_on_the_log_clock_and_revalidates_the_actor(self):
        for second in range(AFTER_SECONDS + 2):
            client, worker, session, state = self.ready_worker()
            row = f"02:{second:02} [Лера] привет"
            worker.update_game_state(dict(state, log=game(NIGHT, DAY, CHECK, row)))
            self.assertEqual(worker._can_send(session, "Даша"), second <= AFTER_SECONDS)
            worker.stop_sending()
            self.assertFalse(worker._can_send(session, "Даша"))

    def test_backoff_is_retryable_until_confirmed_and_cancellable(self):
        client, worker, session, state = self.ready_worker()
        client.send_chat_message.side_effect = [
            {"ok": False, "error_kind": "backoff", "retry_after": 0.001},
            {"ok": False, "http_status": 429, "retry_after": 0.001}, {"ok": True},
        ]
        worker._respond(session, "Даша")
        self.assertEqual(client.send_chat_message.call_count, 3)
        waiting = Event()

        def wait_for_backoff(*args):
            waiting.set()
            return {"ok": False, "http_status": 429, "retry_after": 60}

        client.send_chat_message.side_effect = wait_for_backoff
        sender = Thread(target=worker._respond, args=(session, "Даша"))
        sender.start()
        try:
            self.assertTrue(waiting.wait(2))
            worker.update_game_state(dict(state, party_id="102"))
        finally:
            worker.stop_sending()
            sender.join()
        self.assertEqual(client.send_chat_message.call_count, 4)

    def test_previous_activation_cannot_use_another_sessions_permissions(self):
        client, worker, session, state = self.ready_worker()
        worker.stop_sending()
        self.assertTrue(worker.arm(CheckOptions("NEW", excluded={"даша"})))
        self.assertFalse(worker._can_send(session, "Даша"))
        self.assertFalse(worker._session.update(state["log"], "Иван"))
        self.assertFalse(worker._can_send(worker._session, "Даша"))
        worker._respond(session, "Даша")
        client.send_chat_message.assert_not_called()

    def test_worker_reacts_once_without_another_request_and_stops_before_a_late_send(self):
        client = Mock()
        sent = Event()
        started = Event()
        release = Event()
        posted = []

        def send(text, party, can_send):
            if posted:
                started.set()
                release.wait()
            if can_send():
                posted.append((text, party))
            sent.set()
            return {"ok": True}

        client.send_chat_message.side_effect = send
        worker = AntiCheckWorker(client)
        state = dict(in_party=True, party_id="101", nickname="Иван", log=game(NIGHT, DAY))
        worker.update_game_state(state)
        worker.start()
        try:
            self.assertTrue(worker.arm(CheckOptions("MAF")))
            worker.update_game_state(dict(state, log=game(NIGHT, DAY, CHECK)))
            self.assertTrue(sent.wait(2))
            self.assertEqual(posted, [("to[Даша] MAF", "101")])
            worker.update_game_state(dict(state, log=game(NIGHT, DAY, CHECK, "02:02 [Оля] Борис маф")))
            self.assertTrue(started.wait(2))
            worker.stop_sending()
            self.assertFalse(worker._can_send(worker._session, "Оля"))
            self.assertEqual(posted, [("to[Даша] MAF", "101")])
            client.fetch_log_state.assert_not_called()
        finally:
            release.set()
            worker.stop_thread()
            worker.wait()

    def test_uncertain_reply_stops_and_never_repeats(self):
        client = Mock()
        worker = AntiCheckWorker(client)
        state = dict(in_party=True, party_id="101", nickname="Иван", log=game(NIGHT, DAY))
        worker.update_game_state(state)
        self.assertTrue(worker.arm(CheckOptions("MAF")))
        session = worker._session
        session.update(state["log"], "Иван")
        client.send_chat_message.return_value = {"ok": False, "uncertain": True}
        worker._respond(session, "Даша")
        worker._respond(session, "Даша")
        self.assertIsNone(worker._session)
        client.send_chat_message.assert_called_once()
