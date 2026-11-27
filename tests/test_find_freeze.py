import os
import unittest
from pathlib import Path

from test_log_parser import PLAYERS, names, page, system

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from core.freeze import analyze_freeze, build_freeze_timeline
from core.log_parser import LogPageParser
from ui.find_freeze_page import FindFreezePage


BOSS = system("58:40", "Наступила ночь. Ход босса.")
DAY_1 = ["Ход № 1.", system("58:10", "Наступил день.")]
DAY_2 = ["Ход № 2.", system("00:15", "Наступил день.")]


def transcript(rows, **kwargs):
    return LogPageParser.parse(page(rows, **kwargs))


def history(rows, **kwargs):
    return build_freeze_timeline(transcript(rows, **kwargs))


class FreezeHistoryTests(unittest.TestCase):
    def test_boss_phase_and_late_freeze_keep_previous_day(self):
        before = history([*DAY_1, BOSS])
        self.assertEqual(before.night_status, "boss_turn")
        self.assertEqual(before.turns[-1].view.status, "idle")
        late = [*DAY_1, BOSS, system("59:38", "Босс Борис морозит Вера."), system("59:39", "Ход мафии.")]
        night = history(late)
        self.assertEqual(night.night_status, "new_freeze")
        self.assertEqual(night.turns, before.turns)
        morning = history([*late, *DAY_2])
        self.assertEqual(morning.night_status, "")
        self.assertEqual(names(morning.turns[-1].view.assessment.confirmed), ("Вера",))

    def test_short_boss_phase_with_child_keeps_no_freeze_possible(self):
        rows = [BOSS, system("58:50", "Ход мафии."), *DAY_2]
        rows.extend(f"00:20 [{name}] тут" for name in PLAYERS if name != "Анна")
        view = history(rows).turns[-1].view
        self.assertEqual(view.status, "acted")
        self.assertTrue(view.assessment.absence_possible)
        self.assertEqual(names(view.assessment.possible), ("Анна",))
        self.assertEqual(view.assessment.confirmed, ())
        rows.append("00:21 [Анна] здесь")
        self.assertEqual(history(rows).turns[-1].view.status, "idle")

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
        self.assertEqual(night.turns[-1].view.status, "idle")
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
        self.assertEqual(picker.currentText(), "Turn 4")

    def test_card_colors_copying_and_confirmed_role(self):
        widget = self.widget
        rows = [BOSS, system("59:39", "Ход мафии."), *DAY_2]
        widget.set_timeline(history([*rows, "00:20 [Анна] тут", system("00:25", "Честная Вера отправлена в тюрьму.")]))
        self.assertEqual(widget.boss_status.text(), "Boss may not have acted")
        self.assertEqual(widget._cards["Анна"].property("freezeState"), "white")
        self.assertEqual(widget._cards["Вера"].property("freezeState"), "eliminated")
        self.assertEqual(widget._cards["Даша"].property("freezeState"), "possible")
        summary = widget.copy_line.text()
        self.assertIn("nobody (the boss may not have acted)", summary)
        self.assertIn("[Вера] (jailed before confirming activity)", summary)
        self.assertTrue(widget.copy_line.isReadOnly())
        self.assertFalse(widget.copy_button.icon().isNull())
        QTest.mouseClick(widget.copy_button, Qt.LeftButton)
        self.assertEqual(self.app.clipboard().text(), summary)

        known = [
            BOSS, system("58:45", "Босс Борис морозит Вера."), system("58:46", "Ход мафии."),
            *DAY_2, system("00:22", "Врач Вера убита мафией."),
        ]
        widget.set_timeline(history(known, roles="босс, врач"))
        self.assertEqual(widget.copy_line.text(), "Doctor is frozen: [Вера]")
        self.assertEqual(widget._cards["Вера"].property("freezeState"), "confirmed")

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
        rows.insert(3, system("58:58", f"Босс Борис морозит {roster[6]}."))
        widget.set_timeline(history(rows, players=roster, finished=True))
        self.app.processEvents()
        self.assertEqual(widget.turn_picker.currentText(), "Turn 2")
        self.assertEqual(widget.copy_line.text(), f"Confirmed freeze: [{roster[6]}]")
        card = widget._cards[roster[6]]
        self.assertIn(roster[6], card.toolTip())
        self.assertNotEqual(card.text(), roster[6])
        self.assertGreater(widget.scroll.verticalScrollBar().maximum(), 0)
        self.assertGreaterEqual(widget.copy_line.width(), 400)
