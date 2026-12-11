from dataclasses import replace
from itertools import product
from pathlib import Path
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from test_calc import game, hit, jail
from test_log_integration import game_state
from test_log_parser import PLAYERS, page, system

from core.calc import calculate_day_lives
from core.finish_off import TurnPhase, TurnTiming, LogReceipt, read_turn_phase
from core.freeze import build_freeze_timeline
from core.messages import Message
from core.parser import GamePageParser, LogPageParser
from core.turn_closures import timeout_candidates
from core.workers import FinishOffWorker
from ui.calc_page import CalcPage
from ui.find_freeze_page import FindFreezePage
from ui.language import Language
from ui.main_window import MainWindow


STREETS = ("Улица Крещения", "Улица Ожидания", "Сумеречный переулок", "Улица Правосудия", "Улица Восходящего Солнца")
OPEN_DAY = "Наступил день."
CLOSE = "Внимание! Сейчас будет следующий ход."
DURATIONS = ("1 минута", "2 минуты", "3 минуты", "4 минуты", "5 минут")


def clock(second):
    minute, seconds = divmod(second % 3600, 60)
    return f"{minute:02d}:{seconds:02d}"


def announcement(minutes):
    return system("58:01", f"Внимание! Длительность хода в данной партии — {DURATIONS[minutes - 1]}.")


def opens(start, reverse_heading):
    announce = system(clock(start), OPEN_DAY)
    return (announce, "Ход 1") if reverse_heading else ("Ход 1", announce)


class FinishOffValidationMatrix(unittest.TestCase):
    def test_vote_validation_in_200_distinct_game_contexts_per_outcome(self):
        contexts = product(STREETS, range(1, 6), (3500, 3598, 3600, 3721), (False, True))
        for street, minutes, start, reverse in contexts:
            rows = [announcement(minutes), *opens(start, reverse)]
            action = ("Анна нанёс удар по репутации жителя города Вера −1" if street == STREETS[2]
                      else "Анна хочет отправить в тюрьму Вера")
            acted = system(clock(start + 14), action)
            other_acted = system(clock(start + 14), action.replace("Анна", "Глеб"))
            closing = system(clock(start + minutes * 60 - 2), CLOSE)
            next_day = [closing, system(clock(start + minutes * 60 + 5), "Ход мафии."), "Ход 2",
                        system(clock(start + minutes * 60 + 10), OPEN_DAY)]

            def log(*tail):
                return LogPageParser.parse(page([*rows, *tail], street=street))

            active = log()
            vote_form = {"ok": True, "game_id": "101", "can_vote": True, "options": [{"name": "Борис", "value": "2"}],
                         "revision": 17, "ping_ms": 0}
            blocked_form = dict(vote_form, can_vote=False, options=[])
            old = replace(active, complete=False)
            cases = (
                ("open", active, vote_form, None),
                ("no form", active, blocked_form, FinishOffWorker.VOTE_UNAVAILABLE),
                ("someone else acted", log(other_acted), blocked_form, FinishOffWorker.VOTE_UNAVAILABLE),
                ("already acted", log(acted), blocked_form, FinishOffWorker.ALREADY_VOTED),
                ("already acted with stale form", log(acted), vote_form, FinishOffWorker.ALREADY_VOTED),
                ("target left", active, dict(vote_form, options=[]), FinishOffWorker.TARGET_UNAVAILABLE),
                ("closed", log(closing), vote_form, FinishOffWorker.DAY_ENDED),
                ("new day", log(*next_day), vote_form, FinishOffWorker.DAY_ENDED),
                ("different form", active, dict(vote_form, game_id="999"), FinishOffWorker.PARTY_CHANGED),
                ("wrong log", replace(active, game_id="999"), vote_form, FinishOffWorker.PARTY_CHANGED),
                ("partial log", old, vote_form, FinishOffWorker.UNVERIFIED),
                ("form request failed", active, {"ok": False, "error_kind": "read_timeout"}, "Could not check the voting form. {reason}"),
            )
            for name, snapshot, form, expected in cases:
                with self.subTest(street=street, minutes=minutes, clock=start, reverse=reverse, outcome=name):
                    day = TurnTiming("101", read_turn_phase(active), minutes * 60, 22 - minutes * 60)
                    client = Mock()
                    client.fetch_vote_state.return_value = form
                    client.fetch_log_state.return_value = {"ok": True, "log": snapshot, "receipt": LogReceipt(20, 34)}
                    client.fetch_display_name.return_value = {"ok": True, "nickname": "аННА"}
                    worker = FinishOffWorker(client)
                    messages = []
                    worker.vote_finished.connect(lambda _, message, error: messages.append((message, error)))
                    worker.update_game_state(dict(game_state(), turn_timing=day, nickname="аННА"))
                    vote = worker.start_voting(day, "борис", None)
                    with patch("core.workers.time.monotonic", return_value=19.8):
                        prepared = worker._prepare_vote(vote, day, -2000, 0.3)
                    if expected is None:
                        self.assertIs(prepared.vote, vote)
                        self.assertEqual((prepared.click_at, prepared.checked_at, prepared.log_at, prepared.option, prepared.revision),
                                         (20, 19.8, 20, vote_form["options"][0], 17))
                        self.assertEqual(messages, [])
                    else:
                        self.assertIsNone(prepared)
                        message, error = messages.pop()
                        self.assertTrue(error)
                        self.assertEqual(message.text if isinstance(message, Message) else message, expected)
                    client.send_vote.assert_not_called()

    def test_disabled_or_unrelated_vote_inputs_do_not_arm_a_vote(self):
        for enabled, suffix, vote_value in product((False, True), range(1, 21), range(1, 11)):
            with self.subTest(enabled=enabled, party=suffix, vote=vote_value):
                inputs = f'<table><tr><td class="game_ramkat"><span>Ник.</span></td></tr><tr><td class="game_ramkab"><input type="radio" name="vote" value="{vote_value}"></td></tr></table>'
                game_inputs = inputs if enabled else f'<fieldset disabled>{inputs}</fieldset>'
                html = f'<form name="form1"><input type="hidden" name="id_game" value="{suffix}">{game_inputs}</form><form>{inputs}</form>'
                form = GamePageParser.parse(html)
                self.assertEqual(form["can_vote"], enabled)
                self.assertEqual(form["options"], [{"name": "Ник.", "value": str(vote_value)}] if enabled else [])


class TurnJournalMatrix(unittest.TestCase):
    def test_timer_expiry_early_and_same_second_action_in_200_contexts_per_phase(self):
        night_stages = (
            ("night", "Наступила ночь. Ход мафии.", "Мафиози Анна покушается на Борис.", True),
            ("boss", "Наступила ночь. Ход босса.", "Босс Анна морозит Борис.", False),
            ("commissioner", "Ход комиссара.", "Комиссар Анна проверил жителя Борис.", False),
            ("lawyer", "Ход адвоката.", "Адвокат Анна выступает на стороне Борис.", False),
            ("yakuza", "Ход якудзы.", "Якудза Анна покушается на Борис.", True),
        )
        contexts = product(STREETS, range(1, 6), (3490, 3582, 3599, 3607), (False, True))
        for street, minutes, start, reverse in contexts:
            duration = minutes * 60
            day_rows = [announcement(minutes), *opens(start, reverse)]
            phases = (("day", None, None, True), *night_stages)
            for phase, opening, action, warned in phases:
                timer = duration if phase == "day" else (60 if phase == "boss" else 120)
                rows = day_rows if phase == "day" else [announcement(minutes), "Ход 1", system(clock(start), opening)]
                for case, elapsed in (("timeout", timer - 2), ("early", timer - 3), ("decisive action", timer - 1), ("interrupted", timer)):
                    with self.subTest(street=street, minutes=minutes, start=start, reverse=reverse, phase=phase, case=case):
                        close = clock(start + elapsed)
                        tail = []
                        if warned and case != "interrupted":
                            tail.append(system(close, CLOSE))
                        if case == "decisive action":
                            if phase == "day":
                                vote = ("нанёс удар по репутации жителя города Анна −1" if street == STREETS[2]
                                        else "хочет отправить в тюрьму Анна")
                                tail.extend(system(close, f"{name} {vote}") for name in PLAYERS[1:5])
                            else:
                                tail.append(system(close, action))
                        if case == "interrupted":
                            tail.append(system(close, "Партия остановлена."))
                        else:
                            next_phase = "Ход врача." if phase != "day" else "Ход мафии."
                            tail.append(system(clock(start + elapsed + (6 if warned else 0)), next_phase))
                        active = LogPageParser.parse(page([*rows, *tail], street=street))
                        if phase != "day":
                            self.assertEqual(list(timeout_candidates(active)), [])
                        final = replace(active, state="stopped" if case == "interrupted" else "finished")
                        if case == "timeout":
                            entry, = timeout_candidates(final)
                            boundary = close if warned else clock(start + elapsed)
                            self.assertEqual((entry.turn, entry.name, entry.occurrence, entry.opening.clock, entry.warning.clock, entry.duration),
                                             (1, phase, 1, clock(start), boundary, timer))
                        else:
                            self.assertEqual(list(timeout_candidates(final)), [])

    def test_all_voters_and_unconfirmed_warning_are_excluded(self):
        for minutes, start, street, duplicate in product(range(1, 6), (3500, 3510, 3600, 3680), STREETS, (False, True)):
            with self.subTest(minutes=minutes, start=start, street=street, duplicate=duplicate):
                rows = [announcement(minutes), *opens(start, False)]
                if duplicate:
                    rows.append("Ход 1")
                warning = system(clock(start + minutes * 60), CLOSE)
                self.assertEqual(list(timeout_candidates(LogPageParser.parse(page([*rows, warning], street=street)))), [])
                actions = [system(clock(start + 6 + i), (
                    f"{actor} нанёс удар по репутации жителя города {PLAYERS[i-1]} −1" if street == STREETS[2]
                    else f"{actor} хочет отправить в тюрьму {PLAYERS[i-1]}"
                )) for i, actor in enumerate(PLAYERS)]
                log = LogPageParser.parse(page([*rows, *actions, warning], finished=True, street=street))
                self.assertEqual(list(timeout_candidates(log)), [])


class AnalysisMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_freeze_night_caption_and_history_in_240_situations(self):
        widget = FindFreezePage("", Language())
        self.addCleanup(widget.deleteLater)
        for street, start, elapsed, duplicate in product(STREETS, (3540, 3582, 3598, 3620), (1, 27, 56, 57, 60, 61), (False, True)):
            with self.subTest(street=street, start=start, elapsed=elapsed, repeated=duplicate):
                rows = [*opens(start, False)]
                if duplicate:
                    rows.append("Ход 1")
                rows.extend([
                    system(clock(start + 21), CLOSE),
                    system(clock(start + 28), "Наступила ночь. Ход босса."),
                ])
                widget.set_timeline(build_freeze_timeline(LogPageParser.parse(page(rows, street=street))))
                self.assertEqual(widget.boss_status.text(), "Boss’s turn")
                self.assertNotIn("no longer active", widget.turn_notice.text())
                rows.append(system(clock(start + 28 + elapsed), "Ход мафии."))
                timeline = build_freeze_timeline(LogPageParser.parse(page(rows, street=street)), public_only=True)
                self.assertEqual([turn.key for turn in timeline.turns], [("day", 1)])
                expected = "acted" if elapsed < 57 else "uncertain" if elapsed <= 60 else "unknown"
                self.assertEqual(timeline.upcoming.view.status, expected)
                widget.set_timeline(timeline)
                self.assertEqual(widget.turn_picker.count(), 2)
                self.assertEqual(widget.turn_picker.currentIndex(), 1)
                self.assertEqual(widget.turn_notice.text(), "Turn 2 is upcoming")
                self.assertNotIn("no longer active", widget.turn_notice.text())

    def test_calc_decimal_marks_in_names_and_damage_boundaries_in_272_cases(self):
        for size, name, remainder, case in product(range(6, 23), ("Игрок.", "Иг.рок"), (0, 1, 2, 3), ("pending", "jailed")):
            with self.subTest(size=size, nickname=name, remainder=remainder, status=case):
                people = (name, "B.", *(f"№{i}" for i in range(size - 2)))
                hp = 20 if size <= 8 else 25 if size <= 11 else 30
                damage = hit(name, hp - remainder, actor="B.") + "."
                tail = ()
                if case == "jailed":
                    extra_hit = (hit(name, remainder, "00:20", actor="№0"),) if remainder else ()
                    tail = (*extra_hit, jail(name, "Врач"))
                log = game(damage, *tail, players=people)
                rows = calculate_day_lives(log, f" {name.upper()} ")
                self.assertEqual(rows[-1].name, name)
                self.assertTrue(all(player.hp == hp for player in rows[:-1]))
                if case == "jailed":
                    self.assertEqual((rows[-1].hp, rows[-1].role, rows[-1].status), (None, "doctor", "jailed"))
                else:
                    self.assertEqual((rows[-1].hp, rows[-1].status), (remainder, "alive" if remainder else "pending_jail"))

    def test_calc_does_not_submit_decimal_party_ids_in_200_cases(self):
        widget = CalcPage(Language("ru"))
        self.addCleanup(widget.deleteLater)
        selections = []
        widget.party_selected.connect(selections.append)
        for party in range(4718800, 4719000):
            with self.subTest(party=party):
                widget.party_input.setText(f"{party}.0")
                self.assertFalse(widget.party_submit.isEnabled())
                widget.party_controls._submit_party()
                self.assertEqual(len(selections), party - 4718800)
                widget.party_input.setText(str(party))
                widget.party_submit.click()
                self.assertEqual(selections[-1], str(party))


class FinishOffCaptionMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_old_warning_cannot_appear_on_a_new_day_or_party_in_240_transitions(self):
        with tempfile.TemporaryDirectory() as folder, patch("ui.main_window.get_user_data_path", side_effect=lambda name: Path(folder) / name), patch.object(MainWindow, "_ensure_user_json_defaults"):
            window = MainWindow()
            window._set_session_shell(True)
            window._switch_app_mode("finishoff")
            page = window.finish_off_page
            self.addCleanup(window.client.close)
            self.addCleanup(window.deleteLater)
            messages = (
                FinishOffWorker.ALREADY_VOTED, FinishOffWorker.DAY_ENDED, FinishOffWorker.UNVERIFIED,
                FinishOffWorker.TOO_LATE, FinishOffWorker.TARGET_UNAVAILABLE, FinishOffWorker.VOTE_UNAVAILABLE,
            )
            transitions = ("new day", "new party", "same night then new day", "late queued result")
            for index, (language, turn, message, transition) in enumerate(product(("en", "ru"), range(1, 6), messages, transitions)):
                with self.subTest(language=language, turn=turn, message=message, transition=transition):
                    window.language.select(language)
                    party = str(index + 1)
                    old = TurnTiming(party, TurnPhase(turn, "day"), 120, 10)
                    window.on_game_state(dict(game_state(party), turn_timing=old))
                    vote = window._finish_off_vote = SimpleNamespace(turn_key=old.key, is_day=True)
                    window.on_finish_off_plan_changed(vote, 25)
                    if transition != "late queued result":
                        window.on_finish_off_vote_finished(vote, message, True)
                        self.assertEqual(page.status_label.text(), window.language.text(message))
                    if transition == "same night then new day":
                        night = replace(old, phase=TurnPhase(turn, "night"), started_at=None)
                        window.on_game_state(dict(game_state(party), turn_timing=night))
                        self.assertEqual(page.status_label.text(), "")
                    next_party = "998" if transition == "new party" else party
                    following = replace(old, party_id=next_party, phase=TurnPhase(turn + 1, "day"))
                    window.on_game_state(dict(game_state(next_party), turn_timing=following))
                    window.on_finish_off_plan_changed(vote, 25)
                    window.on_finish_off_vote_finished(vote, message, True)
                    self.assertEqual(page.status_label.text(), "")
                    self.assertEqual(page.schedule_label.text(), "")
