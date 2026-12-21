from dataclasses import dataclass, replace
from itertools import product
from pathlib import Path
import unittest
from unittest.mock import Mock

from test_find_freeze import DAY_1, DAY_2, BOSS, transcript, twilight_prefix
from test_log_integration import response
from test_log_parser import PLAYERS, names, system

from PyQt5.QtWidgets import QApplication

from core.client import MafiaClient
from core.freeze import analyze_freeze, build_freeze_timeline
from core.log_parser import LogPageParser
from ui.find_freeze_page import FindFreezePage, _summary
from ui.language import Language


FIXTURES = Path(__file__).parent / "fixtures"
TWILIGHT = "Сумеречный переулок"
JUSTICE = "Улица Правосудия"
WAITING = "Улица Ожидания"
RISING_SUN = "Улица Восходящего солнца"
DOCTOR = "Ирен на черной приоре"


def screenshot_page(game_id, end=None, *, omit=()):
    # Public archive excerpts with player messages reduced to presence markers.
    rows = (FIXTURES / f"{game_id}.txt").read_text(encoding="utf-8").splitlines()
    visible = [row for index, row in enumerate(rows[:end]) if index not in omit]
    return (
        f'<h3>Лог партии № {game_id}<small>{TWILIGHT}</small></h3>'
        '<div id="log_chat">' + "<br>".join(visible) + "</div>"
    )


def screenshot_game(game_id=4719700, end=None):
    return LogPageParser.parse(screenshot_page(game_id, end))


class FreezeEvidenceTests(unittest.TestCase):
    def test_every_public_prefix_of_the_screenshot_logs_through_the_client(self):
        client = MafiaClient()
        client.log_session = Mock()
        self.addCleanup(client.close)
        checked = 0
        for game_id in (4719700, 4719816, 4719951, 4719956, 4719967, 4720060, 4720190, 4720278):
            archive = screenshot_game(game_id)
            hidden = {event.index for event in archive.events if event.night_detail}
            for event in archive.events:
                if event.night_detail:
                    continue
                end = event.index + 1
                with self.subTest(game_id=game_id, turn=event.turn, row=event.index):
                    page = screenshot_page(game_id, end, omit=hidden)
                    client.log_session.get.return_value = response(200, page)
                    state = client.fetch_log_state(str(game_id))
                    self.assertTrue(state["ok"], state)
                    prefix = replace(archive, events=archive.events[:end])
                    expected = build_freeze_timeline(prefix, public_only=True)
                    self.assertEqual(state["freeze_timeline"], expected)
                    checked += 1
        self.assertGreater(checked, 700)

    def test_jardani_disappears_from_the_live_preview_in_the_transition_second(self):
        log = screenshot_game(4720278)
        message = next(e for e in log.events if e.clock == "41:44" and e.actor == "Jardani")
        screenshot = next(e for e in log.events if e.clock == "41:55" and e.actor == "Gagarin65")
        hidden = {event.index for event in log.events if event.night_detail}
        client = MafiaClient()
        client.log_session = Mock()
        self.addCleanup(client.close)
        client.log_session.get.side_effect = [
            response(200, screenshot_page(4720278, end, omit=hidden))
            for end in (message.index, message.index + 1, screenshot.index + 1, message.index)
        ]
        self.app = QApplication.instance() or QApplication([])
        widget = FindFreezePage("", Language("ru"))
        self.addCleanup(widget.close)
        widget.show()
        for expected in (set(log.players), set(log.players) - {"Jardani"}, {
            "Kanitellka", "Шерман", "Ирэн на белой Ауди", "Ever", "Офиус", "flop", "SeRceeDka",
        }):
            result = client.fetch_log_state("4720278")
            self.assertTrue(result["ok"], result)
            timeline = result["freeze_timeline"]
            widget.set_timeline(timeline)
            self.assertEqual(widget.turn_picker.currentText(), "Ход 3 (предстоящий)")
            self.assertEqual(set(names(timeline.upcoming.view.assessment.possible)), expected)
            self.assertEqual({name for name, card in widget._cards.items() if not card.isHidden()}, expected)
            widget.copy_button.click()
            self.assertEqual(self.app.clipboard().text(), widget.copy_line.text())
            self.assertEqual("[Jardani]" in widget.copy_line.text(), "Jardani" in expected)
        self.assertEqual(client.fetch_log_state("4720278")["error_kind"], "older_log")
        self.assertEqual(names(build_freeze_timeline(log).turns[2].view.assessment.confirmed), ("Kanitellka",))

    def test_commissioner_chat_updates_the_day_and_the_next_day_has_its_own_candidates(self):
        log = screenshot_game(4719951)
        self.assertIn("Улика в баре", names(twilight_prefix(log, clock="20:56", kind="phase").current.assessment.possible))
        self.assertNotIn("Улика в баре", names(twilight_prefix(log, clock="21:06").current.assessment.possible))
        end_of_day = twilight_prefix(log, clock="21:51").current
        self.assertEqual(names(end_of_day.assessment.confirmed), ("BlueeyesKitten",))

        before_hit = twilight_prefix(log, clock="23:54", kind="phase")
        self.assertIn("тугосеря", names(before_hit.current.assessment.possible))
        after_hit = twilight_prefix(log, clock="24:10", kind="day_hit")
        self.assertNotIn("тугосеря", names(after_hit.current.assessment.possible))
        self.assertIn("тугосеря", names(after_hit.turns[-2].view.assessment.possible))
        self.assertEqual(names(build_freeze_timeline(log).turns[2].view.assessment.eliminated), ("flop",))

    def test_boss_jail_leaves_a_snapshot_of_the_day_and_clears_the_next_day(self):
        log = screenshot_game(4719956)
        timeline = build_freeze_timeline(log, public_only=True)
        tr = Language("ru").text
        text, cards = _summary(timeline.turns[1].view, log.players, tr)
        self.assertEqual(text, "Босс посажен. Возможные морозы: (мог погибнуть в морозе) [kaizer], [Гадюка]. Точный мороз не установлен.")
        self.assertEqual(set(cards), {"kaizer", "Гадюка"})
        self.assertEqual(_summary(timeline.current, log.players, tr), ("Босс посажен.", {}))
        truth = build_freeze_timeline(log).turns[1].view.assessment
        self.assertEqual([(p.name, p.confirmed) for p in truth.eliminated], [("kaizer", True)])

    def test_4721309_preserves_the_possible_boss_timeout_after_jail_and_next_turn(self):
        rows = (FIXTURES / "4721309.txt").read_text(encoding="utf-8").splitlines()
        log = LogPageParser.parse(
            f'<h3>Лог партии № 4721309<small>{WAITING}</small></h3>'
            '<div id="log_chat">' + "<br>".join(rows) + "</div>"
        )
        jail = next(event for event in log.events if event.kind == "jail" and event.role == "boss")
        before = build_freeze_timeline(replace(log, events=log.events[:jail.index]), public_only=True)
        self.assertEqual(before.current.status, "uncertain")
        self.app = QApplication.instance() or QApplication([])
        widget = FindFreezePage("", Language("ru"))
        self.addCleanup(widget.close)
        widget.set_timeline(before)
        self.assertIn("Босс мог не сходить", widget.boss_status.text())
        widget.auto_advance.setChecked(False)
        for end in (jail.index + 1, len(log.events)):
            timeline = build_freeze_timeline(replace(log, events=log.events[:end]), public_only=True)
            view = next(turn.view for turn in timeline.turns if turn.first == 2)
            self.assertEqual((view.status, view.before_departure), ("jailed", "uncertain"))
            self.assertTrue(view.assessment.absence_possible)
            self.assertEqual(names(view.assessment.possible), ("Varis", "БАДУ ЛАЙ"))
            self.assertEqual(names(view.assessment.eliminated), ("Лорик",))
            widget.set_timeline(timeline)
            self.assertIn("Босс посажен", widget.boss_status.text())
            self.assertIn("Босс мог не сходить", widget.boss_status.text())
            self.assertIn("Босс мог не сходить", widget.copy_line.text())
        self.assertEqual(timeline.current.status, "jailed")
        self.assertEqual(timeline.current.before_departure, "")
        self.assertEqual(timeline.current.assessment.possible, ())

    def test_departure_preserves_a_known_no_freeze_without_accusing_anyone(self):
        rows = [*DAY_1, BOSS, system("59:39", "Ход мафии."), *DAY_2]
        rows.extend(f"00:20 [{name}] ." for name in PLAYERS if name != "Борис")
        rows.append(system("00:22", "Босс Борис отправлен в тюрьму."))
        view = build_freeze_timeline(transcript(rows)).current
        self.assertEqual((view.status, view.before_departure), ("jailed", "idle"))
        self.assertTrue(view.assessment.no_freeze)
        self.assertFalse(view.assessment.possible)

    def test_fast_boss_confirms_ever_before_the_next_boss_turn(self):
        log = screenshot_game(4719967)
        turn = twilight_prefix(log, clock="40:50").current
        self.assertEqual(names(turn.assessment.confirmed), ("Ever",))
        self.assertEqual(_summary(turn, log.players, RUSSIAN.text)[0], "Точный мороз: [Ever]")

    def test_a_silent_survivor_and_a_night_victim_are_both_candidates(self):
        for game, before, kind, after, survivor, victim in (
            (4720060, "38:41", "chat", "39:18", "Офиус", "Ирэн на белой Ауди"),
            (4720190, "00:03", "day_hit", "00:36", "oleg_nvrsk", "BlueeyesKitten"),
        ):
            with self.subTest(game=game):
                log = screenshot_game(game)
                view = twilight_prefix(log, clock=before, kind=kind).current
                self.assertEqual(names(view.assessment.possible), (survivor,))
                text, cards = _summary(view, log.players, RUSSIAN.text)
                self.assertEqual(set(cards), {survivor, victim})
                self.assertIn(f"(мог погибнуть в морозе) [{victim}]", text)
                self.assertEqual(view.assessment.confirmed, ())
                view = twilight_prefix(log, clock=after).current
                self.assertEqual([(p.name, p.confirmed) for p in view.assessment.eliminated], [(victim, True)])
                self.assertFalse(view.assessment.possible)

    def test_announced_unique_role_excludes_a_night_victim_when_the_role_is_revealed(self):
        for street, roles, phases, title in (
            (JUSTICE, "телохранитель", ("Ход мафии, телохранителя.",), "Телохранитель"),
            (RISING_SUN, "ниндзя, самурай", ("Ход ниндзя и самурая.", "Ход мафии."), "Ниндзя"),
        ):
            with self.subTest(role=title):
                rows = [*DAY_1, BOSS]
                rows.extend(system(f"58:{48 + i}", text) for i, text in enumerate(phases))
                rows.extend((system("59:48", f"{title} Вера убита."), *DAY_2))
                log = transcript(rows, street=street, roles=f"босс, мафия, {roles}")
                self.assertNotIn("Вера", names(analyze_freeze(log, public_only=True).eliminated))

    def test_announced_role_can_still_have_a_frozen_player_with_two_holders(self):
        rows = [*DAY_1, BOSS, system("58:48", "Ход мафии, телохранителя."),
                system("59:48", "Телохранитель Вера убита."), *DAY_2]
        log = transcript(rows, street=JUSTICE, roles="босс, мафия, телохранитель (2)", constructor=True)
        self.assertIn("Вера", names(analyze_freeze(log, public_only=True).eliminated))

    def test_screenshot_doctor_is_identified_before_death_and_on_the_selected_day(self):
        log = screenshot_game()
        night = twilight_prefix(log, clock="52:55").upcoming.view
        self.assertEqual(night.assessment.role, "doctor")
        timeline = twilight_prefix(log, clock="57:48", kind="phase")
        self.assertEqual(timeline.night_status, "boss_turn")
        self.assertEqual(timeline.turns[-1].first, 2)
        view = timeline.turns[-1].view
        self.assertEqual(view.assessment.role, "doctor")
        self.assertEqual(view.assessment.unique_target, DOCTOR)
        self.assertEqual([(p.name, p.confirmed) for p in view.assessment.eliminated], [(DOCTOR, True)])
        text, cards = _summary(view, log.players, Language("ru").text)
        self.assertEqual(text, f"Врач был в морозе: [{DOCTOR}] (гибель в морозе)")
        self.assertEqual(set(cards), {DOCTOR})
        self.assertEqual(cards[DOCTOR][0], "confirmed")

    def test_screenshot_silent_furios_disappears_at_jail_even_before_he_leaves_the_party(self):
        log = screenshot_game()
        tr = Language("ru").text

        def display(clock, kind):
            view = twilight_prefix(log, clock=clock, kind=kind).turns[-1].view
            return _summary(view, log.players, tr)

        _, before = display("59:57", "close")
        self.assertIn("Furios", before)
        for clock, kind in (("00:03", "jail"), ("00:14", "exit")):
            with self.subTest(clock=clock):
                text, cards = display(clock, kind)
                self.assertNotIn("Furios", cards)
                self.assertNotIn("[Furios]", text)
                self.assertIn("Gagarin65", cards)

    def test_announcing_only_the_maniac_can_identify_the_doctor(self):
        log = transcript([*DAY_1, BOSS, system("58:48", "Ход маньяка.")], roles="босс, врач, маньяк")
        self.assertEqual(analyze_freeze(log).role, "doctor")

    def test_later_revelation_removes_immune_candidate_from_sealed_turn(self):
        rows = [
            *DAY_1, BOSS, system("58:48", "Ход мафии."), *DAY_2,
            "00:16 [Анна] тут", "00:17 [Глеб] тут", "00:18 [Даша] тут", "00:19 [Егор] тут",
            system("00:40", "Ход босса."), system("00:45", "Ход мафии."),
            "Ход № 3.", system("01:01", "Наступил день."),
        ]
        settings = {"street": WAITING, "roles": "босс, мафия"}
        def historical(tail):
            return build_freeze_timeline(transcript([*rows, *tail], **settings), public_only=True).turns[1].view.assessment

        self.assertEqual(set(names(historical([]).possible)), {"Борис", "Вера"})
        jail = system("01:05", "Бандит Борис отправлен в тюрьму.")
        self.assertEqual(historical([jail]).unique_target, "Вера")
        promoted = system("01:04", "Хулиган(-ка) нашёл мафию и присоединился к ней.")
        self.assertIn("Борис", names(historical([promoted, jail]).possible))

    def test_screenshot_selection_updates_player_cards_and_clipboard(self):
        self.app = QApplication.instance() or QApplication([])
        widget = FindFreezePage("", Language("ru"))
        self.addCleanup(widget.close)
        widget.show()
        log = screenshot_game()
        before = twilight_prefix(log, clock="59:57", kind="close")
        after = twilight_prefix(log, clock="00:03", kind="jail")
        widget.set_timeline(before)
        self.assertEqual(widget.turn_picker.currentText(), "Ход 3")
        self.assertTrue(widget._cards["Furios"].isVisible())
        widget.set_timeline(after)
        self.assertTrue(widget._cards["Furios"].isHidden())
        widget.turn_picker.setCurrentIndex(1)
        self.assertEqual(widget.turn_picker.currentText(), "Ход 2")
        self.assertTrue(widget._cards[DOCTOR].isVisible())
        self.assertEqual(widget._cards[DOCTOR].property("freezeState"), "confirmed")
        widget.copy_button.click()
        self.assertEqual(self.app.clipboard().text(), f"Ход 2. Врач был в морозе: [{DOCTOR}] (гибель в морозе)")

    def test_persistent_omission_in_twilight_does_not_confirm_a_new_doctor_freeze(self):
        rows = [*DAY_1, BOSS, system("58:48", "Ход мафии, маньяка."), *DAY_2]
        options = dict(street=TWILIGHT, roles="босс, мафия, врач, маньяк")
        self.assertEqual(analyze_freeze(transcript(rows, **options)).role, "doctor")
        rows.extend([
            system("00:30", "Маньяк Егор убит."),
            system("02:55", "Ход босса."),
            system("03:04", "Ход мафии."),
        ])
        self.assertEqual(analyze_freeze(transcript(rows, **options)).role, "")

    def test_a_jailed_candidate_cannot_prove_that_another_player_was_frozen(self):
        rows = [
            *DAY_1, BOSS, system("58:51", "Ход мафии."), *DAY_2,
            "00:20 [Анна] тут", "00:21 [Глеб] тут", "00:22 [Егор] тут",
            system("00:24", "Бандит Борис отправлен в тюрьму."),
            system("00:25", "Честная Даша отправлена в тюрьму."),
        ]
        assessment = analyze_freeze(transcript(rows, street=JUSTICE, roles="босс, мафия (2)"))
        self.assertEqual(names(assessment.possible), ("Вера",))
        self.assertEqual([(p.name, p.confirmed) for p in assessment.eliminated], [("Даша", False)])
        self.assertEqual(names(assessment.confirmed), ())
        self.assertFalse(assessment.no_freeze)

    def test_role_can_be_confirmed_even_if_its_move_is_announced(self):
        rows = [
            system("58:08", "Врач Вера лечит Борис."), *DAY_1, BOSS,
            system("58:46", "Босс Борис морозит Вера."),
            system("58:48", "Ход мафии, врача и маньяка."),
        ]
        log = transcript(rows, street=TWILIGHT, roles="босс, врач, маньяк")
        self.assertEqual(analyze_freeze(log, public_only=True).role, "")
        self.assertEqual(analyze_freeze(log).role, "doctor")
        self.assertEqual(names(analyze_freeze(log).confirmed), ("Вера",))

    def test_a_known_role_that_acts_after_the_announcement_is_not_a_freeze(self):
        rows = [
            system("58:08", "Врач Вера лечит Борис."), *DAY_1, BOSS,
            system("58:48", "Ход мафии."),
            "58:49 [Вера] тут",
        ]
        assessment = analyze_freeze(transcript(rows, roles="босс, врач, внебрачное дитя босса"))
        self.assertEqual(assessment.role, "")
        self.assertNotIn("Вера", names(assessment.possible))

    def test_doctor_is_expected_again_after_a_new_announcement(self):
        rows = [
            *DAY_1, BOSS, system("58:55", "Ход мафии."), *DAY_2,
            system("00:40", "Ход босса."), system("00:52", "Ход мафии и врача."),
            "Ход № 3.", system("01:21", "Наступил день."),
            system("01:48", "Ход босса."), system("01:50", "Ход мафии."),
        ]
        log = transcript(rows, street=TWILIGHT, roles="босс, мафия, врач")
        timeline = build_freeze_timeline(log, public_only=True)
        self.assertEqual(timeline.turns[-1].view.assessment.role, "")
        self.assertEqual(timeline.upcoming.view.assessment.role, "doctor")

    def test_missing_multiple_roles_or_two_holders_does_not_identify_a_role(self):
        for roles in ("босс, врач, маньяк", "босс, врач (2)"):
            with self.subTest(roles=roles):
                log = transcript(
                    [*DAY_1, BOSS, system("58:48", "Ход мафии.")], roles=f"{roles}, внебрачное дитя босса", constructor=True,
                )
                assessment = analyze_freeze(log)
                self.assertEqual(assessment.role, "")
                self.assertTrue(assessment.absence_possible)

    def test_ordinary_boss_jail_preserves_the_candidates_at_release(self):
        rows = [
            *DAY_1, BOSS, system("59:39", "Ход мафии."), *DAY_2,
            "00:20 [Глеб] тут", system("00:22", "Босс Борис отправлен в тюрьму."),
            "00:23 [Анна] только появилась",
        ]
        log = transcript(rows)
        before = twilight_prefix(log, clock="00:20").current
        self.assertIn("Вера", names(before.assessment.possible))
        after = build_freeze_timeline(log).current
        self.assertEqual(after.status, "jailed")
        self.assertFalse(after.released_on_departure)
        text, cards = _summary(after, log.players, Language("ru").text)
        self.assertTrue(text.startswith("Босс посажен."))
        self.assertIn("Точный мороз не установлен.", text)
        self.assertEqual(set(cards), {"Анна", "Вера", "Даша", "Егор"})

    def test_ordinary_boss_jail_preserves_a_proven_role_as_history(self):
        rows = [
            *DAY_1, BOSS, system("58:48", "Ход мафии."), *DAY_2,
            system("00:22", "Босс Борис отправлен в тюрьму."),
        ]
        log = transcript(rows, roles="босс, мафия, врач")
        timeline = build_freeze_timeline(log)
        self.assertFalse(timeline.assessment.has_freeze)
        self.assertTrue(timeline.current.released_on_departure)
        text, cards = _summary(timeline.current, log.players, Language("ru").text)
        self.assertTrue(text.startswith("Босс посажен. Мороз снят. Врач был в морозе:"))
        self.assertEqual(set(cards), set(PLAYERS) - {"Борис"})

    def test_hooligan_who_joined_mafia_does_not_hide_the_guard_freeze(self):
        rows = [
            *DAY_1, system("58:36", "Хулиган(-ка) нашёл мафию и присоединился к ней."),
            BOSS, system("58:48", "Ход мафии и адвоката."),
        ]
        log = transcript(rows, street=JUSTICE, roles="босс, мафия, хулиган, телохранитель, адвокат")
        self.assertEqual(analyze_freeze(log, public_only=True).role, "guard")

    def test_two_bosses_do_not_turn_a_missing_announcement_into_a_single_freeze(self):
        rows = [*DAY_1, BOSS, system("58:48", "Ход мафии.")]
        log = transcript(rows, street=JUSTICE, roles="босс (2), мафия, врач", constructor=True)
        assessment = analyze_freeze(log, public_only=True)
        self.assertEqual(assessment.role, "")
        self.assertTrue(assessment.absence_possible)

    def test_short_log_does_not_confirm_a_missing_role(self):
        html = (
            '<h3>Лог партии № 101<small>Улица Ожидания</small></h3>'
            '<div id="log_short">' + "<br>".join([
                system("58:00", "Присутствующие роли в партии: босс, врач"),
                system("58:00", "Игра началась! В игре участвуют: Борис, Вера, Анна"),
                BOSS, system("58:48", "Ход мафии."),
            ]) + "</div>"
        )
        log = LogPageParser.parse(html)
        self.assertFalse(log.complete)
        self.assertEqual(analyze_freeze(log).role, "")


@dataclass(frozen=True)
class NightLayout:
    key: str
    street: str
    role: str
    title: str
    move: str
    announcement: str
    roles: str | None = None
    size: int = 12
    yakuza: bool = False


LAYOUTS = (
    NightLayout("twilight_doctor", TWILIGHT, "doctor", "Врач", "врача", "Ход мафии, маньяка"),
    NightLayout("twilight_maniac", TWILIGHT, "maniac", "Маньяк", "маньяка", "Ход мафии и врача", size=21),
    NightLayout("twilight_maniac_only", TWILIGHT, "doctor", "Врач", "врача", "Ход маньяка", size=13),
    NightLayout("waiting_doctor", WAITING, "doctor", "Врач", "врача", "Наступила ночь. Ход маньяка и мафии"),
    NightLayout("waiting_maniac", WAITING, "maniac", "Маньяк", "маньяка", "Ход врача и мафии", size=21),
    NightLayout("waiting_doctor_only", WAITING, "maniac", "Маньяк", "маньяка", "Ход врача", size=13),
    NightLayout("justice_hooligan", JUSTICE, "hooligan", "Хулиган", "хулигана", "Ход мафии, адвоката, шерифа, телохранителя",
                "босс, мафия (2), хулиган, адвокат, шериф, телохранитель", 17),
    NightLayout("justice_guard", JUSTICE, "guard", "Телохранитель", "телохранителя", "Ход мафии, хулигана и адвоката",
                "босс, мафия (2), хулиган, адвокат, телохранитель", 15),
    NightLayout("justice_sheriff", JUSTICE, "sheriff", "Шериф", "шерифа", "Ход мафии, хулигана и телохранителя",
                "босс, мафия (2), хулиган, шериф, телохранитель", 17),
    NightLayout("justice_lawyer", JUSTICE, "lawyer", "Адвокат", "адвоката", "Ход мафии, хулигана; шерифа",
                "босс, мафия (2), хулиган, адвокат, шериф", 17),
    NightLayout("justice_guard_only", JUSTICE, "hooligan", "Хулиган", "хулигана", "Ход телохранителя",
                "босс, хулиган, телохранитель", 15),
    NightLayout("rising_sun", RISING_SUN, "sheriff", "Шериф", "шерифа", "Ход мафии и телохранителя",
                "босс, мафия (2), ниндзя, самурай, шериф, телохранитель", 17, yakuza=True),
)

BOSS_SECONDS = (0, 1, 25, 56, 57, 59, 60, 61)
NIGHT_CASES = (
    "omitted", "listed", "died_before", "jailed_before", "died_after", "jailed_after", "thawed", "refused",
)
JAIL_BY_REPUTATION = "{title} Вера имеет очень низкую репутацию в городе. Он(-а) отправляется в тюрьму."
DEPARTURES = (
    ("jail", "jail", "Честный Вера отправлен в тюрьму."),
    ("reputation", "jail", JAIL_BY_REPUTATION.format(title="Честный")),
    ("automatic_jail", "automatic_jail", "ОМОНОВЕЦ сам отправил в тюрьму Вера."),
    ("death", "death", "Честный Вера убит."),
    ("timeout", "timeout", "Честный Вера вышел из партии по таймауту."),
    ("exit", "exit", "Вера воспользовалась правом выйти из партии."),
)
DEPARTURE_CASES = ("silent", "chat_before", "chat_same_second", "confirmed", "already_gone")
ROSTER = ("Анна", "Борис", "Вера", "Глеб", "Даша", "Егор", *(f"Игрок {n}" for n in range(7, 22)))
BOSS_AT = 59 * 60 + 20


def clock(at):
    minute, second = divmod(at % 3600, 60)
    return f"{minute:02}:{second:02}"


def event_at(at, text):
    return system(clock(at), text)


def check_night(test, layout, case, elapsed):
    night_at = BOSS_AT + elapsed
    killed = f"{layout.title} Вера убита мафией."
    jailed = (JAIL_BY_REPUTATION.format(title=layout.title) if layout.street == TWILIGHT
              else f"{layout.title} Вера отправлена в тюрьму.")
    rows = list(DAY_1)
    if case == "died_before":
        rows.append(event_at(BOSS_AT - 1, killed))
    if case == "jailed_before":
        rows.append(event_at(BOSS_AT - 1, jailed))
    rows.append(event_at(BOSS_AT, "Наступила ночь. Ход босса."))
    if case == "refused":
        rows.append(event_at(night_at, "Босс не тронет своё дитя."))
    if layout.yakuza:
        rows.append(event_at(night_at, "Ход ниндзя и самурая."))
    added_move = f", {layout.move}" if case == "listed" else ""
    rows.append(event_at(night_at, layout.announcement + added_move + "."))
    if case == "died_after":
        rows.append(event_at(night_at + 1, killed))
    rows.extend(("Ход № 2.", event_at(night_at + 2, "Наступил день.")))
    if case == "jailed_after":
        rows.append(event_at(night_at + 3, jailed))
    if case == "thawed":
        rows.append(event_at(night_at + 3, "Босс Борис размораживает Вера."))

    roles = f"{layout.roles}, внебрачное дитя босса" if layout.roles else None
    log = transcript(rows, street=layout.street, roles=roles, players=ROSTER[:layout.size])
    view = build_freeze_timeline(log, public_only=True).turns[-1].view
    assessment = view.assessment
    frozen_role = case in {"omitted", "died_after", "jailed_after"}
    text, cards = _summary(view, log.players, RUSSIAN.text)
    test.assertEqual(assessment.role, layout.role if frozen_role else "")
    fast = elapsed < 57 and case in {"listed", "died_before", "jailed_before"}
    test.assertEqual(assessment.has_freeze, frozen_role or fast)
    test.assertEqual(assessment.no_freeze, case == "refused")
    if frozen_role and case not in {"died_after", "jailed_after"}:
        test.assertTrue(text.startswith(f"{layout.title} в морозе"), text)
    if case in {"died_after", "jailed_after"}:
        test.assertTrue(text.startswith(f"{layout.title} был в морозе"), text)
        test.assertEqual([(p.name, p.confirmed) for p in assessment.eliminated], [("Вера", True)])
        test.assertEqual(set(cards), {"Вера"})
        test.assertEqual(cards["Вера"][0], "confirmed")
    if case in {"died_before", "jailed_before", "refused", "thawed"}:
        test.assertNotIn("Вера", cards)
    if case == "thawed":
        test.assertEqual(view.status, "released")
    if case == "refused":
        test.assertEqual(view.status, "failed")
    if case in {"listed", "died_before", "jailed_before"}:
        expected_status = "unknown" if elapsed > 60 else "uncertain" if elapsed >= 57 else "acted"
        test.assertEqual(view.status, expected_status)


def check_departure(test, departure, case, elapsed):
    key, kind, message = departure
    night_at = BOSS_AT + elapsed
    departure_at = night_at + 6
    rows = list(DAY_1)
    if case == "already_gone":
        rows.append(event_at(BOSS_AT - 1, message))
    rows.append(event_at(BOSS_AT, "Наступила ночь. Ход босса."))
    if case == "confirmed":
        rows.append(event_at(night_at, "Босс Борис морозит Вера."))
    rows.extend((event_at(night_at, "Ход мафии."), "Ход № 2.", event_at(night_at + 2, "Наступил день.")))
    if case == "chat_before":
        rows.append(f"{clock(departure_at - 1)} [Вера] тут")
    if case == "chat_same_second":
        rows.append(f"{clock(departure_at)} [Вера] тут")
    if case != "already_gone":
        rows.append(event_at(departure_at, message))

    street = TWILIGHT if key == "reputation" else WAITING
    log = transcript(rows, street=street, roles="босс, мафия (2), внебрачное дитя босса")
    test.assertTrue(any(event.kind == kind and event.target == "Вера" for event in log.events))
    public = build_freeze_timeline(log, public_only=True).current
    public_notes = case in {"silent", "chat_same_second", "confirmed"}
    test.assertNotIn("Вера", names(public.assessment.possible))
    test.assertEqual(names(public.assessment.eliminated), ("Вера",) if public_notes else ())
    test.assertEqual(names(public.assessment.confirmed), ())
    text, cards = _summary(public, log.players, RUSSIAN.text)
    possible_death = public_notes and kind == "death"
    test.assertEqual("(мог погибнуть в морозе) [Вера]" in text, possible_death)
    test.assertEqual("Вера" in cards, possible_death)
    test.assertIn("Даша", cards)
    if case == "confirmed":
        full = build_freeze_timeline(log).current
        test.assertEqual([(p.name, p.reason, p.confirmed) for p in full.assessment.eliminated], [("Вера", kind, True)])
        _, archived_cards = _summary(full, log.players, RUSSIAN.text)
        test.assertEqual(set(archived_cards), {"Вера"})
        test.assertEqual(archived_cards["Вера"][0], "confirmed")


RUSSIAN = Language("ru")


def matrix_case(check, case_id, *parameters):
    def run():
        check(unittest.TestCase(), *parameters)

    run.__name__ = f"{check.__name__}[{case_id}]"
    return unittest.FunctionTestCase(run)


def load_tests(loader, tests, pattern):
    for layout, case, seconds in product(LAYOUTS, NIGHT_CASES, BOSS_SECONDS):
        tests.addTest(matrix_case(check_night, f"{layout.key}-{case}-{seconds}s", layout, case, seconds))
    for departure, case, seconds in product(DEPARTURES, DEPARTURE_CASES, BOSS_SECONDS):
        tests.addTest(matrix_case(check_departure, f"{departure[0]}-{case}-{seconds}s", departure, case, seconds))
    return tests
