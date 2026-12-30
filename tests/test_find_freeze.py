import os
import unittest
from dataclasses import replace
from pathlib import Path

from test_log_parser import PLAYERS, names, page, system

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from core.freeze import FreezeTracker, FreezeView, analyze_freeze, build_freeze_timeline
from core.log_parser import LogPageParser
from ui.find_freeze_page import FindFreezePage, _summary


BOSS = system("58:40", "Наступила ночь. Ход босса.")
DAY_1 = ["Ход № 1.", system("58:10", "Наступил день.")]
DAY_2 = ["Ход № 2.", system("00:15", "Наступил день.")]


def transcript(rows, **kwargs):
    return LogPageParser.parse(page(rows, **kwargs))


def history(rows, **kwargs):
    return build_freeze_timeline(transcript(rows, **kwargs))


def twilight_game():
    # Public archive 4719067 with player messages reduced to presence markers.
    lines = (Path(__file__).parent / "fixtures/4719067.txt").read_text(encoding="utf-8").splitlines()
    return LogPageParser.parse(
        '<h3>Лог партии № 4719067<small>Сумеречный переулок<br>завершена 2026-11-27 18:34:25</small></h3>'
        '<div id="log_chat">' + "<br>".join(lines) + "</div>"
    )


def twilight_prefix(log, *, clock="", kind="", turn=None, public_only=True):
    event = next(e for e in log.events if e.clock == clock and (not kind or e.kind == kind) and (turn is None or e.turn == turn))
    prefix = replace(log, state="active", events=log.events[:event.index + 1], picture_players=())
    return build_freeze_timeline(prefix, public_only=public_only)


def vote_check_day(*, close="00:40", twilight=True, majority=False):
    rows = [BOSS, system("58:50", "Ход мафии."), system("58:57", "Честная Анна убита."), *DAY_2]
    targets = ("Вера",) * 4 if majority else ("Глеб", "Даша", "Егор", "Борис")
    for second, actor, target in zip(("25", "30", "35", "38"), ("Борис", "Глеб", "Даша", "Егор"), targets):
        action = f"нанёс удар по репутации жителя города {target} −2" if twilight else f"хочет отправить в тюрьму {target}"
        rows.append(system(f"00:{second}", f"{actor} {action}"))
    rows.append(system(close, "Внимание! Сейчас будет следующий ход."))
    end = "00:47" if close == "00:40" else "02:20"
    rows.append(system(end, "Ход комиссара."))
    return rows


class FreezeHistoryTests(unittest.TestCase):
    def test_boss_phase_and_late_freeze_keep_previous_day(self):
        before = history([*DAY_1, BOSS])
        self.assertEqual(before.night_status, "boss_turn")
        self.assertEqual(before.turns[-1].view.status, "waiting")
        self.assertIsNone(before.upcoming)
        late = [*DAY_1, BOSS, system("59:38", "Босс Борис морозит Вера."), system("59:39", "Ход мафии.")]
        night = history(late)
        self.assertEqual(night.night_status, "new_freeze")
        self.assertEqual(night.turns, before.turns)
        self.assertEqual(night.upcoming.first, 2)
        self.assertEqual(names(night.upcoming.view.assessment.confirmed), ("Вера",))
        started = history([*late, DAY_2[0]])
        self.assertIsNone(started.upcoming)
        self.assertEqual(started.turns[-1], night.upcoming)
        morning = history([*late, *DAY_2])
        self.assertEqual(morning.night_status, "")
        self.assertEqual(names(morning.turns[-1].view.assessment.confirmed), ("Вера",))

    def test_short_constructor_boss_phase_with_child_keeps_no_freeze_possible(self):
        rows = [BOSS, system("58:50", "Ход мафии."), *DAY_2]
        rows.extend(f"00:20 [{name}] тут" for name in PLAYERS if name != "Анна")
        view = history(rows, constructor=True).turns[-1].view
        self.assertEqual(view.status, "acted")
        self.assertTrue(view.assessment.absence_possible)
        self.assertEqual(names(view.assessment.possible), ("Анна",))
        self.assertEqual(view.assessment.confirmed, ())
        rows.append("00:21 [Анна] здесь")
        self.assertEqual(history(rows, constructor=True).turns[-1].view.status, "idle")

    def test_boss_timer_includes_57_seconds_as_borderline(self):
        for second, expected in [(36, "acted"), *((second, "uncertain") for second in range(37, 41)), (41, "unknown")]:
            with self.subTest(second=second):
                timeline = history([*DAY_1, BOSS, system(f"59:{second}", "Ход мафии.")])
                self.assertEqual(timeline.upcoming.view.status, expected)
        across_hour = history([*DAY_1, system("59:59", "Наступила ночь. Ход босса."), system("00:02", "Ход мафии.")])
        self.assertEqual(across_hour.upcoming.view.status, "acted")

    def test_whisper_excludes_the_sender_and_a_vote_can_prove_activity_with_an_unknown_target(self):
        rows = [
            *DAY_1, BOSS, system("58:48", "Ход мафии."),
            system("58:48", "Даша что-то шепнула Егору."),
            system("58:49", "Анна что-то шепнула Вера."),
            *DAY_2, system("00:20", "Глеб хочет отправить в тюрьму Ник вне состава"),
        ]
        assessment = history(rows).current.assessment
        self.assertNotIn("Анна", names(assessment.possible))
        self.assertNotIn("Глеб", names(assessment.possible))
        self.assertIn("Вера", names(assessment.possible))
        self.assertNotIn("Даша", names(assessment.possible))

    def test_a_recorded_freeze_outside_the_roster_does_not_accuse_other_players(self):
        rows = [*DAY_1, BOSS, system("58:48", "Босс Борис морозит Игрок вне состава."),
                system("58:48", "Ход мафии."), *DAY_2]
        view = history(rows, roles="босс, мафия").current
        self.assertEqual(view.status, "unmatched_target")
        self.assertTrue(view.assessment.has_freeze)
        self.assertEqual(view.assessment.possible, ())

    def test_same_second_move_inserted_after_the_announcement_keeps_its_boss_window(self):
        log = transcript([*DAY_1, BOSS, system("58:48", "Ход мафии."), system("58:48", "Босс Борис морозит Вера.")])
        tracker = FreezeTracker(log)
        for event in log.events:
            tracker.consume(event)
        self.assertEqual(tracker.window.opening.reason, "boss")
        self.assertEqual(names(tracker.assessment().confirmed), ("Вера",))

    def test_public_refusal_and_hidden_refusal_use_their_available_evidence(self):
        failure = "Босс не тронет своё дитя."
        suffix = [system("58:51", "Ход мафии."), *DAY_2]
        for ref, status in ((failure, "failed"), (f'<span class="move move-maf">{failure}</span>', "acted")):
            log = transcript([BOSS, system("58:50", ref), *suffix], constructor=True)
            self.assertEqual(build_freeze_timeline(log, public_only=True).turns[-1].view.status, status)
            self.assertEqual(build_freeze_timeline(log).turns[-1].view.status, "failed")

    def test_refusal_in_the_transition_second_overrides_fast_boss_evidence(self):
        rows = [BOSS, system("58:50", "Ход мафии."), system("58:50", "Босс не тронет своё дитя."), *DAY_2]
        view = history(rows).current
        self.assertEqual(view.status, "failed")
        self.assertTrue(view.assessment.no_freeze)

    def test_day_checks_distinguish_live_freeze_departure_and_majority(self):
        for twilight in (False, True):
            with self.subTest(twilight=twilight):
                street = "Сумеречный переулок" if twilight else "Улица Ожидания"
                for close, majority, exact, departed in (
                    ("00:40", False, ("Вера",), ()),
                    ("00:40", True, (), (("Анна", False),)),
                    ("02:13", False, (), (("Анна", True),)),
                ):
                    rows = vote_check_day(close=close, twilight=twilight, majority=majority)
                    assessment = analyze_freeze(transcript(rows, street=street, roles="босс, мафия"))
                    self.assertEqual(names(assessment.confirmed), exact)
                    self.assertEqual(tuple((p.name, p.confirmed) for p in assessment.eliminated), departed)

    def test_twilight_majority_can_reveal_a_freeze_with_multiple_non_voters(self):
        rows = [BOSS, system("59:39", "Ход мафии."), *DAY_2, "00:20 [Глеб] тут", "00:21 [Даша] тут"]
        street = "Сумеречный переулок"
        before_warning = analyze_freeze(transcript(rows, street=street))
        self.assertIn("Егор", names(before_warning.possible))
        self.assertFalse(before_warning.confirmed)
        for action_time, warning, confirmed in (("00:38", "00:40", ("Егор",)), ("02:11", "02:12", ())):
            with self.subTest(warning=warning):
                hits = [system(action_time, f"{name} нанёс удар по репутации жителя города Егор −8")
                        for name in ("Анна", "Борис", "Вера")]
                tail = [system(warning, "Внимание! Сейчас будет следующий ход."), system("02:19", "Ход комиссара.")]
                assessment = analyze_freeze(transcript([*rows, *hits, *tail], street=street))
                self.assertEqual(names(assessment.confirmed), confirmed)

    def test_reputation_jail_keeps_the_electorate_that_closed_the_day(self):
        rows = [BOSS, system("59:39", "Ход мафии."), *DAY_2, "00:20 [Глеб] тут", "00:21 [Даша] тут"]
        rows.extend(system("00:38", f"{name} нанёс удар по репутации жителя города Егор −8") for name in ("Анна", "Борис", "Вера"))
        rows.extend((
            system("00:40", "Внимание! Сейчас будет следующий ход."),
            system("00:46", "Честный Егор имеет очень низкую репутацию в городе. Он отправляется в тюрьму."),
            system("00:46", "Ход комиссара."),
        ))
        view = history(rows, street="Сумеречный переулок").current
        self.assertEqual([(p.name, p.confirmed) for p in view.assessment.eliminated], [("Егор", True)])

    def test_theoretical_self_tie_is_considered_when_testing_a_freeze(self):
        rows = [BOSS, system("59:39", "Ход мафии."), *DAY_2]
        rows.extend(system("00:38", f"{name} хочет отправить в тюрьму {target}") for name, target in (
            ("Борис", "Анна"), ("Вера", "Анна"), ("Анна", "Егор"), ("Глеб", "Егор"), ("Даша", "Анна"),
        ))
        for warning, confirmed, no_freeze in (("00:40", ("Егор",), False), ("02:14", (), True)):
            with self.subTest(warning=warning):
                tail = [system(warning, "Внимание! Сейчас будет следующий ход."), system("02:20", "Ход комиссара.")]
                assessment = analyze_freeze(transcript([*rows, *tail]))
                self.assertEqual(names(assessment.confirmed), confirmed)
                self.assertEqual(assessment.no_freeze, no_freeze)

    def test_real_game_previews_and_checks_musordrop_then_toshi4(self):
        log = twilight_game()
        first_boss = twilight_prefix(log, clock="25:45")
        self.assertEqual(first_boss.night_status, "boss_turn")
        self.assertIsNone(first_boss.upcoming)
        first_night = twilight_prefix(log, clock="25:54")
        self.assertEqual(first_night.upcoming.first, 2)
        self.assertEqual(first_night.upcoming.view.status, "acted")
        self.assertNotIn("Umaturman", names(first_night.upcoming.view.assessment.possible))
        self.assertEqual(twilight_prefix(log, kind="turn", turn=2).turns[-1].first, 2)
        before_close = twilight_prefix(log, clock="28:40", kind="day_hit").turns[-1].view
        self.assertEqual(names(before_close.assessment.confirmed), ("musordrop",))
        after_close = twilight_prefix(log, clock="28:49").turns[-1].view
        self.assertEqual(names(after_close.assessment.confirmed), ("musordrop",))
        next_night = twilight_prefix(log, clock="29:33")
        self.assertEqual(next_night.turns[-1].view, after_close)
        self.assertEqual(next_night.upcoming.first, 3)
        self.assertIn("Тоши4", names(next_night.upcoming.view.assessment.possible))
        self.assertNotIn("musordrop", names(next_night.upcoming.view.assessment.possible))
        archived = build_freeze_timeline(log)
        self.assertEqual(names(archived.turns[1].view.assessment.confirmed), ("musordrop",))
        self.assertEqual(names(archived.turns[2].view.assessment.confirmed), ("Тоши4",))

    def test_death_cutoff_ignores_same_second_and_future_chats(self):
        rows = [
            *DAY_1, BOSS, system("59:39", "Ход мафии."),
            "59:40 [Вера] не в морозе",
            "59:41 [Анна] здесь",
            system("59:41", "Босс Борис убит мафией."),
            "59:42 [Даша] я разморозилась",
        ]
        night = history(rows)
        self.assertEqual(night.night_status, "dead")
        self.assertEqual(night.turns[-1].view.status, "waiting")
        morning = history([*rows, *DAY_2, "00:16 [Егор] и я"])
        self.assertTrue(morning.turns[-1].view.at_boss_death)
        self.assertEqual(morning.turns[-1].view.status, "dead")
        self.assertEqual(names(morning.turns[-1].view.assessment.possible), ("Анна", "Глеб", "Даша", "Егор"))
        final = history([*rows, system("59:43", "Игра окончена. Вся мафия убита.")], finished=True)
        self.assertEqual(final.turns[-1].kind, "night_result")
        self.assertEqual(final.turns[-1].view, morning.turns[-1].view)

    def test_omon_retains_freeze_and_normal_jail_releases_it(self):
        before_jail = [BOSS, system("58:45", "Босс Борис морозит Вера."), system("58:46", "Ход мафии."), *DAY_2]
        jail = system("00:19", "Босс Борис отправлен в тюрьму.")
        next_day = ["Ход № 3.", system("01:15", "Наступил день.")]
        ordinary = history([*before_jail, jail, *next_day, "01:16 [Вера] тут"])
        self.assertEqual(ordinary.turns[0].view.status, "jailed")
        self.assertEqual(names(ordinary.turns[0].view.assessment.confirmed), ("Вера",))
        self.assertEqual(ordinary.turns[-1].view.assessment.confirmed, ())
        omon = history([
            *before_jail, system("00:19", "Договориться не смогли. Рассвирепевший ОМОНОВЕЦ решает, кто отправится в тюрьму..."),
            jail, system("00:19", "Наступила ночь. Ход мафии."), *next_day,
        ])
        self.assertEqual(omon.turns[-1].view.status, "jailed")
        self.assertEqual(names(omon.turns[-1].view.assessment.confirmed), ("Вера",))

    def test_explicit_thaw_does_not_reassign_freeze_to_another_player(self):
        rows = [
            BOSS, system("58:45", "Босс Борис морозит Вера."), system("58:46", "Ход мафии."), *DAY_2,
            system("00:19", "Босс Борис размораживает Вера."),
        ]
        view = history(rows, roles="босс").turns[-1].view
        self.assertEqual(view.status, "released")
        self.assertEqual(view.assessment.possible, ())
        self.assertEqual(view.assessment.confirmed, ())

    def test_missing_roles_are_scoped_to_eligible_players_and_phase(self):
        roles = "босс, врач, хулиган, адвокат, ниндзя, самурай, внебрачное дитя босса"
        before = [
            *DAY_1,
            system("58:31", "Врач Глеб отправлен в тюрьму."),
            system("58:32", "Хулиган(-ка) нашёл мафию и присоединился к ней."),
            system("58:33", "Адвокат разорвал все сделки."),
            BOSS,
        ]
        samurai = [*before, system("58:55", "Ход самурая.")]
        self.assertEqual(analyze_freeze(transcript(samurai, roles=roles)).role, "ninja")
        self.assertEqual(analyze_freeze(transcript([*samurai, system("59:20", "Ход мафии.")], roles=roles)).role, "ninja")
        both = [*before, system("58:55", "Ход ниндзя и самурая."), system("59:20", "Ход мафии.")]
        log = transcript(both, roles=roles)
        self.assertEqual(log.phases[-2].name, "yakuza")
        result = analyze_freeze(log)
        self.assertEqual(result.role, "")
        self.assertNotIn("Глеб", names(result.possible))
        ambiguous = analyze_freeze(transcript(samurai, roles=roles.replace("ниндзя,", "ниндзя (2),")))
        self.assertEqual(ambiguous.role, "")


class FindFreezePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widget = FindFreezePage(str(Path(__file__).resolve().parents[1] / "source/resources/icons/copy.svg"))
        self.addCleanup(self.widget.close)
        self.widget.resize(820, 460)
        self.widget.show()
        self.app.processEvents()

    def test_popup_extends_range_then_defers_autoadvance(self):
        widget = self.widget
        widget.set_timeline(history(DAY_1))
        picker = widget.turn_picker
        picker.showPopup()
        self.app.processEvents()
        second = [*DAY_1, "Ход № 2.", system("59:10", "Честные продолжают поиск.")]
        widget.set_timeline(history(second))
        self.assertTrue(picker.view().isVisible())
        self.assertEqual(picker.currentText(), "Turns 1–2")
        third = [*second, "Ход № 3.", system("00:10", "Наступил день.")]
        widget.set_timeline(history(third))
        self.assertEqual(picker.currentText(), "Turns 1–2")
        self.assertEqual(picker.itemText(1), "Turn 3")
        picker.hidePopup()
        self.app.processEvents()
        self.assertEqual(picker.currentText(), "Turn 3")

        picker.showPopup()
        self.app.processEvents()
        view = picker.view()
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.visualRect(picker.model().index(0, 0)).center())
        self.app.processEvents()
        self.assertFalse(widget.auto_advance.isChecked())
        self.assertEqual(picker.currentText(), "Turns 1–2")
        widget.set_timeline(history([*third, "Ход № 4.", system("01:10", "Наступил день.")]))
        self.assertEqual(picker.currentText(), "Turns 1–2")
        widget.auto_advance.setChecked(True)
        self.assertTrue(widget.auto_advance.isChecked())
        self.assertEqual(picker.currentText(), "Turn 4")
        widget.reset_selection_to_default()
        self.assertEqual(picker.currentText(), "Turn 4")

    def test_card_colors_copying_and_confirmed_role(self):
        widget = self.widget
        rows = [BOSS, system("59:39", "Ход мафии."), *DAY_2]
        widget.set_timeline(history([*rows, "00:20 [Анна] тут", system("00:25", "Честная Вера отправлена в тюрьму.")]))
        self.assertEqual(widget.boss_status.text(), "Boss may not have acted")
        self.assertTrue(widget._cards["Анна"].isHidden())
        self.assertTrue(widget._cards["Вера"].isHidden())
        self.assertEqual(widget._cards["Даша"].property("freezeState"), "possible")
        summary = widget.copy_line.text()
        self.assertIn("Boss may not have acted.", summary)
        self.assertNotIn("[Вера]", summary)
        self.assertTrue(widget.copy_line.isReadOnly())
        self.assertFalse(widget.copy_button.icon().isNull())
        QTest.mouseClick(widget.copy_button, Qt.LeftButton)
        self.assertEqual(self.app.clipboard().text(), summary)
        self.assertEqual(widget.address_line.text(), "to[Борис] to[Глеб] to[Даша] to[Егор]")
        QTest.mouseClick(widget.address_button, Qt.LeftButton)
        self.assertEqual(self.app.clipboard().text(), widget.address_line.text())
        self.assertEqual(widget.copy_line.text(), summary)

        known = [
            BOSS, system("58:45", "Босс Борис морозит Вера."), system("58:46", "Ход мафии."),
            *DAY_2,
        ]
        widget.set_timeline(history([*known, system("00:22", "Врач Вера убита мафией.")], roles="босс, врач"))
        self.assertEqual(widget.copy_line.text(), "Doctor was frozen: [Вера] (died while frozen)")
        self.assertEqual(widget._cards["Вера"].property("freezeState"), "confirmed")
        known.insert(0, system("58:12", "Врач Вера лечит Борис."))
        widget.set_timeline(history(known, roles="босс, врач"))
        self.assertEqual(widget.copy_line.text(), "Doctor is frozen: [Вера]")
        self.assertEqual(widget._cards["Вера"].property("freezeState"), "confirmed")

    def test_own_clear_role_icon_keeps_public_evidence_and_excludes_the_local_player(self):
        widget = self.widget
        rows = [*DAY_1, BOSS, system("58:45", "Ход мафии."), *DAY_2]
        rows.extend(f"00:20 [{name}] тут" for name in PLAYERS if name not in {"Вера", "Даша"})
        timeline = history(rows)
        self.assertEqual(names(timeline.current.assessment.possible), ("Вера", "Даша"))
        widget.set_timeline(timeline, own_name="вера", own_status="frozen")
        self.app.processEvents()
        self.assertEqual(widget._cards["Вера"].property("freezeState"), "possible")
        self.assertEqual(widget._cards["Даша"].property("freezeState"), "possible")
        self.assertIn("[Вера] (you are frozen)", widget.copy_line.text())
        self.assertIn("(you are frozen)", widget._cards["Вера"].text())
        self.assertNotIn("you are frozen", widget._cards["Даша"].text())

        widget.language.select("ru")
        self.assertIn("[Вера] (вы в морозе)", widget.copy_line.text())
        self.assertIn("(вы в морозе)", widget._cards["Вера"].text())
        widget.language.select("en")

        widget.set_timeline(timeline, own_name="Вера", own_status="alive")
        self.app.processEvents()
        self.assertEqual(widget._visible_cards, ("Даша", "Вера"))
        self.assertEqual(widget._cards["Даша"].property("freezeState"), "confirmed")
        self.assertEqual(widget._cards["Вера"].property("freezeState"), "quiet")
        self.assertIn("(No activity)", widget._cards["Вера"].text())
        self.assertNotIn("Possible freeze", widget.copy_line.text())
        self.assertNotIn("you are frozen", widget.copy_line.text())
        self.assertEqual(names(timeline.current.assessment.possible), ("Вера", "Даша"))

        widget.turn_picker.setCurrentIndex(0)
        self.assertNotIn("(No activity)", widget.copy_line.text())
        widget.set_timeline(timeline, stale=True, own_name="Вера", own_status="alive")
        widget.reset_selection_to_default()
        self.assertEqual(widget._cards["Вера"].property("freezeState"), "possible")

        widget.set_timeline(timeline, stale=True, own_name="Вера", own_status="frozen")
        self.assertNotIn("you are frozen", widget.copy_line.text())
        widget.set_timeline(timeline, own_name="Вера", own_status="frozen")
        widget.turn_picker.setCurrentIndex(0)
        self.assertNotIn("you are frozen", widget.copy_line.text())

    def test_personal_freeze_without_public_candidate_and_departure_snapshot(self):
        tr = self.widget.language.text
        summary, cards = _summary(FreezeView("acted"), ("Вера",), tr, own_name="вера", own_status="frozen")
        self.assertIn("[Вера] (you are frozen)", summary)
        self.assertEqual(cards["Вера"], ("confirmed", "you are frozen", True))
        summary, cards = _summary(FreezeView("dead", departure_snapshot=True), ("Вера",), tr,
                                  own_name="Вера", own_status="frozen")
        self.assertNotIn("you are frozen", summary)
        self.assertNotIn("Вера", cards)

    def test_last_quiet_candidate_is_not_proven_if_the_boss_might_not_have_frozen_anyone(self):
        rows = [*DAY_1, BOSS, system("59:39", "Ход мафии."), *DAY_2]
        rows.extend(f"00:20 [{name}] тут" for name in PLAYERS if name not in {"Вера", "Даша"})
        self.widget.set_timeline(history(rows), own_name="Вера", own_status="alive")
        self.assertEqual(self.widget._visible_cards, ("Даша", "Вера"))
        self.assertEqual(self.widget._cards["Даша"].property("freezeState"), "possible")
        self.assertEqual(self.widget._cards["Вера"].property("freezeState"), "quiet")

    def test_local_clear_status_can_prove_the_last_jailed_candidate(self):
        rows = [*DAY_1, BOSS, system("58:45", "Ход мафии."), *DAY_2]
        rows.extend(f"00:20 [{name}] тут" for name in PLAYERS if name not in {"Вера", "Даша"})
        rows.append(system("00:23", "Честная Даша отправлена в тюрьму."))
        timeline = history(rows)
        self.assertEqual(timeline.current.assessment.unique_target, "")
        self.widget.set_timeline(timeline, own_name="Вера", own_status="alive")
        self.assertEqual(self.widget._cards["Даша"].property("freezeState"), "confirmed")
        self.assertIn("[Даша] (was jailed while frozen)", self.widget.copy_line.text())

    def test_only_candidates_are_visible_when_opening_a_page_updated_in_the_background(self):
        widget = self.widget
        widget.hide()
        rows = [*DAY_1, BOSS, system("58:59", "Ход мафии."), *DAY_2]
        candidates = {"Вера", "Даша"}
        rows.extend(f"00:20 [{name}] тут" for name in PLAYERS if name not in candidates)
        widget.set_timeline(history(rows))
        widget.show()
        for width in (540, 350, 820):
            widget.resize(width, 420)
            self.app.processEvents()
            visible = {name for name, card in widget._cards.items() if card.isVisible()}
            self.assertEqual(visible, candidates)
            self.assertFalse(widget._cards["Вера"].geometry().intersects(widget._cards["Даша"].geometry()))

    def test_manual_turn_survives_merging_and_splitting_a_range(self):
        widget = self.widget
        rows = [*DAY_1, *DAY_2, "Ход № 3.", system("01:30", "Наступил день.")]
        widget.set_timeline(history(rows))
        widget.turn_picker.setFocus()
        QTest.keyClick(widget.turn_picker, Qt.Key_Up)
        self.assertEqual(widget.turn_picker.currentText(), "Turn 2")
        self.assertFalse(widget.auto_advance.isChecked())

        merged = [*rows]
        merged[3] = system("00:15", "Честные продолжают поиск.")
        widget.set_timeline(history(merged))
        self.assertEqual(widget.turn_picker.currentText(), "Turns 1–2")
        widget.set_timeline(history(rows))
        self.assertEqual(widget.turn_picker.currentText(), "Turn 2")

    def test_frozen_day_survives_revised_archive_and_long_roster_scrolls(self):
        widget = self.widget
        nickname = "Очень длинный ник игрока " * 5
        roster = (*PLAYERS, nickname.rstrip(), *(f"Игрок {n}" for n in range(50)))
        rows = [
            *DAY_1, BOSS, system("58:59", "Ход мафии."),
            *DAY_2, "Ход № 3.", system("01:30", "Наступил день."),
        ]
        widget.set_timeline(history(rows, players=roster))
        widget.auto_advance.setChecked(False)
        widget.turn_picker.setCurrentIndex(1)
        self.app.processEvents()
        self.assertGreater(widget.scroll.verticalScrollBar().maximum(), 0)
        rows.insert(3, system("58:58", f"Босс Борис морозит {roster[6]}."))
        widget.set_timeline(history(rows, players=roster, finished=True))
        self.app.processEvents()
        self.assertEqual(widget.turn_picker.currentText(), "Turn 2")
        self.assertEqual(widget.copy_line.text(), f"Turn 2. Confirmed freeze: [{roster[6]}]")
        card = widget._cards[roster[6]]
        self.assertIn(roster[6], card.toolTip())
        self.assertNotEqual(card.text(), roster[6])
        self.assertEqual(widget.grid.count(), 1)
        self.assertGreaterEqual(widget.copy_line.width(), 400)

    def test_auto_follow_opens_the_new_freeze_before_the_numbered_day(self):
        widget = self.widget
        widget.language.select("ru")
        log = twilight_game()
        widget.set_timeline(twilight_prefix(log, clock="25:45"))
        self.assertEqual(widget.turn_picker.count(), 1)
        self.assertEqual(widget.boss_status.text(), "Ход босса")
        self.assertEqual(widget.copy_line.text(), "Сводка обновится после хода босса.")
        night = twilight_prefix(log, clock="25:54", public_only=False)
        widget.set_timeline(night)
        picker = widget.turn_picker
        self.assertEqual(picker.currentText(), "Ход 2 (предстоящий)")
        self.assertEqual(picker.itemText(1), "Ход 2 (предстоящий)")
        self.assertEqual(widget.boss_status.text(), "Новый мороз подтверждён")
        self.assertEqual(widget.turn_notice.text(), "Предстоящий ход 2")
        widget.set_timeline(twilight_prefix(log, kind="turn", turn=2, public_only=False))
        self.assertEqual(picker.currentText(), "Ход 2")
        self.assertEqual(widget.copy_line.text(), "Точный мороз: [musordrop]")
        self.assertEqual(widget.address_line.text(), "to[musordrop]")
        widget.set_timeline(twilight_prefix(log, clock="29:09", public_only=False))
        self.assertEqual(picker.currentText(), "Ход 3 (предстоящий)")
        self.assertIn("[Тоши4]", widget.copy_line.text())
        self.assertNotIn("[musordrop]", widget.copy_line.text())
        picker.setFocus()
        QTest.keyClick(picker, Qt.Key_Up)
        self.assertFalse(widget.auto_advance.isChecked())
        self.assertEqual(widget.copy_line.text(), "Ход 2. Точный мороз: [musordrop]")
        widget.set_timeline(twilight_prefix(log, kind="turn", turn=3, public_only=False))
        self.assertEqual(picker.currentText(), "Ход 2")
        self.assertEqual(widget.turn_notice.text(), "Актуален ход 3")

    def test_gone_candidate_becomes_the_exact_freeze_after_day_times_out(self):
        widget = self.widget
        widget.language.select("ru")
        rows = vote_check_day(close="02:13")
        widget.set_timeline(history(rows[:-2], street="Сумеречный переулок", roles="босс, мафия"))
        self.assertIn("(мог погибнуть в морозе) [Анна]", widget.copy_line.text())
        self.assertFalse(widget._cards["Анна"].isHidden())
        widget.set_timeline(history(rows, street="Сумеречный переулок", roles="босс, мафия"))
        self.assertEqual(widget.copy_line.text(), "Честный житель был в морозе: [Анна] (гибель в морозе)")
        self.assertFalse(widget.address_line.text())
        self.assertFalse(widget.address_button.isEnabled())
        self.assertTrue(widget._cards["Вера"].isHidden())
        self.assertEqual(widget._cards["Анна"].property("freezeState"), "confirmed")

    def test_timeout_text_changes_with_confirmation_and_thaw(self):
        widget = self.widget
        widget.language.select("ru")
        transition = system("59:39", "Ход мафии.")
        timeout = system("00:21", "Честная Вера вышла из партии по таймауту.")
        freeze = system("59:37", "Босс Борис морозит Вера.")
        widget.set_timeline(history([BOSS, transition, *DAY_2, timeout]))
        self.assertNotIn("[Вера]", widget.copy_line.text())
        self.assertTrue(widget._cards["Вера"].isHidden())
        widget.set_timeline(history([BOSS, freeze, transition, *DAY_2, timeout]))
        self.assertEqual(widget.copy_line.text(), "Честный житель был в морозе: [Вера] (тайм-аут в морозе)")
        self.assertEqual(widget._cards["Вера"].property("freezeState"), "confirmed")
        thaw = system("00:19", "Босс Борис размораживает Вера.")
        widget.set_timeline(history([BOSS, freeze, transition, *DAY_2, thaw, timeout]))
        self.assertEqual(widget.copy_line.text(), "Мороз снят.")
        self.assertTrue(widget._cards["Вера"].isHidden())

    def test_footer_distinguishes_no_boss_timeout_and_unknown_result(self):
        widget = self.widget
        widget.language.select("ru")
        for rows, roles, caption in (
            (DAY_1, "мафия", "Партия без босса."),
            (DAY_1, "босс, мафия", "В логе ещё нет хода босса."),
            ([*DAY_1, BOSS, system("59:41", "Ход мафии.")], "босс, мафия", "Итог хода босса пока неясен"),
            ([*DAY_1, BOSS, system("59:40", "Босс Борис вышел из партии по таймауту.")],
             "босс, мафия", "Босс выбыл по тайм-ауту."),
        ):
            with self.subTest(caption=caption):
                widget.set_timeline(history(rows, roles=roles))
                self.assertIn(caption, f"{widget.boss_status.text()} {widget.copy_line.text()}")
                self.assertNotIn("Лог неполный", widget.copy_line.text())

    def test_old_log_marks_the_copyable_summary_as_last_known(self):
        widget = self.widget
        widget.language.select("ru")
        rows = [*DAY_1, BOSS, system("58:48", "Босс Борис морозит Вера."), system("58:48", "Ход мафии."), *DAY_2]
        timeline = history(rows)
        widget.set_timeline(timeline, stale=True)
        self.assertEqual(widget.copy_line.text(), "Последние данные. Точный мороз: [Вера]")
        widget.set_timeline(timeline)
        self.assertEqual(widget.copy_line.text(), "Точный мороз: [Вера]")

    def test_boss_death_preserves_candidates_at_the_time_of_death(self):
        widget = self.widget
        widget.language.select("ru")
        rows = [
            *DAY_1, BOSS, system("59:39", "Ход мафии."),
            "59:40 [Вера] .", system("59:42", "Босс Борис убит мафией."),
            "59:43 [Анна] .", *DAY_2,
        ]
        widget.set_timeline(history(rows))
        self.assertEqual(widget.boss_status.text(), "Босс убит. Босс мог не сходить")
        self.assertTrue(widget.copy_line.text().startswith("Босс убит."))
        self.assertIn("Босс мог не сходить", widget.copy_line.text())
        self.assertIn("[Анна]", widget.copy_line.text())
        self.assertFalse(widget._cards["Анна"].isHidden())
        self.assertTrue(widget._cards["Вера"].isHidden())

    def test_real_short_phase_confirms_the_only_candidate_before_day_closure(self):
        widget = self.widget
        widget.language.select("ru")
        log = twilight_game()
        widget.set_timeline(twilight_prefix(log, clock="28:40", kind="day_hit"))
        self.assertEqual(widget.boss_status.text(), "Босс сходил")
        self.assertEqual(widget.copy_line.text(), "Точный мороз: [musordrop]")
        self.assertEqual(widget.address_line.text(), "to[musordrop]")
        widget.set_timeline(twilight_prefix(log, clock="28:49"))
        self.assertEqual(widget.copy_line.text(), "Точный мороз: [musordrop]")
        self.assertEqual(widget.address_line.text(), "to[musordrop]")
        self.assertEqual(widget.grid.count(), 1)
        self.assertEqual(widget._cards["musordrop"].property("freezeState"), "confirmed")

    def test_overflow_scrolls_to_end_and_does_not_truncate_clipboard(self):
        widget = self.widget
        widget.resize(480, 460)
        widget.language.select("ru")
        players = tuple(f"Ник участника {i}" for i in range(8))
        rows = [BOSS, system("58:50", "Ход мафии."), *DAY_2]
        timeline = history(rows, players=players)
        widget.set_timeline(timeline)
        self.app.processEvents()
        line = widget.copy_line
        bar = line.horizontalScrollBar()
        self.assertGreater(bar.maximum(), 100)
        narrow_overflow = bar.maximum()
        self.assertEqual(bar.value(), 0)
        QTest.mouseMove(line.viewport(), QPoint(20, 8))
        QTest.qWait(line.PAUSE_MS + 220)
        self.assertGreater(bar.value(), 0)
        offset = bar.value()
        widget.set_timeline(replace(timeline))
        self.assertGreaterEqual(bar.value(), offset)
        # Keep the window narrow and accelerate the clock-driven animation for this assertion.
        line.PIXELS_PER_SECOND = 10000
        QTest.qWait(100)
        self.assertEqual(bar.value(), bar.maximum())
        QTest.mouseClick(widget.copy_button, Qt.LeftButton)
        self.assertEqual(self.app.clipboard().text(), line.text())
        QTest.mouseMove(widget.turn_picker, QPoint(20, 8))
        QTest.qWait(35)
        self.assertEqual(bar.value(), 0)
        widget.resize(1920, 460)
        self.app.processEvents()
        self.assertLess(bar.maximum(), narrow_overflow)
        widget.language.select("en")
        widget.set_timeline(history([BOSS, system("58:50", "Ход мафии."), *DAY_2]))
        self.assertEqual(bar.maximum(), 0)
