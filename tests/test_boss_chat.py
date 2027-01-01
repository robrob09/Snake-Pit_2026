from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QScrollArea

from core.boss_chat import (
    BossChatOptions, BossChatSession, ROLE_TEXT, canonical_role, render_message, safe_partner_recipient,
)
from core.boss_chat_worker import AntiFreezeWorker
from core.settings_store import SettingsStore
from core.log_parser import LogPageParser
from core.parser import GamePageParser
from test_log_parser import page, system, PLAYERS
from ui.anti_freeze_page import AntiFreezePage, MessageDelegate
from ui.language import Language


DAY = ("Ход № 1.", system("00:01", "Наступил день."))
POLICE = (*DAY, system("00:02", "Ход комиссара."))
BOSS = (*POLICE, system("00:03", "Наступила ночь. Ход босса."))
NEXT = (*BOSS, "Ход № 2.", system("01:00", "Наступил день."))
NEXT_BOSS = (*NEXT, system("01:01", "Ход босса."))
ME, TARGET, OTHER, *_ = PLAYERS


def snapshot(rows=DAY, *, own="Комиссар", roles=None, statuses=None, at=1, **extra):
    log = LogPageParser.parse(page(rows))
    return dict(in_game=True, in_party=True, party_id=log.game_id, game_id=log.game_id,
                log=log, role=own, nickname=ME, own_status="alive",
                visible_roles=roles if roles is not None else {ME.casefold(): canonical_role(own)},
                statuses=statuses if statuses is not None else {ME.casefold(): "alive"},
                vote_request_at=at, **extra)


def checked_snapshot(role, *, own="Комиссар", at=11, rows=BOSS):
    return snapshot(rows, own=own, at=at,
                    roles={ME.casefold(): canonical_role(own), TARGET.casefold(): role},
                    statuses={ME.casefold(): "alive", TARGET.casefold(): "alive"})


def open_check(options, role, *, own="Комиссар"):
    session = BossChatSession(options)
    session.observe(snapshot(own=own), 1, baseline=True)
    # The check becomes visible during the commissioner turn.
    session.observe(checked_snapshot(role, own=own, at=5, rows=POLICE), 5)
    early = session.observe(checked_snapshot(role, own=own, at=9), 10)
    state = checked_snapshot(role, own=own, at=11)
    return session, state, (*early, *session.observe(state, 11))


class BossChatTests(unittest.TestCase):
    def test_fixed_messages_only_on_a_new_observed_boss_turn(self):
        session = BossChatSession(BossChatOptions(("first", "second", "third"), False, False))
        self.assertEqual(session.observe(snapshot(own="Честный"), 1, baseline=True), ())
        self.assertEqual(session.observe(snapshot(POLICE, own="Честный"), 5), ())
        state = snapshot(BOSS, own="Честный")
        actions = session.observe(state, 10)
        self.assertEqual([a.text for a in actions], ["first", "second"])
        self.assertTrue(all(session.allowed(a, state) for a in actions))
        self.assertEqual(session.observe(state, 11), ())
        self.assertEqual(session.observe(snapshot(NEXT, own="Честный"), 12), ())
        self.assertFalse(session.allowed(actions[0], snapshot(NEXT, own="Честный")))
        next_actions = session.observe(snapshot(NEXT_BOSS, own="Честный"), 20)
        self.assertEqual([a.text for a in next_actions], ["first", "second"])
        self.assertFalse(session.allowed(actions[0], snapshot(NEXT_BOSS, own="Честный")))

    def test_duplicate_templates_do_not_repeat_in_the_same_turn(self):
        session = BossChatSession(BossChatOptions(("first", "first", "second"), False, False))
        session.observe(snapshot(own="ВСБ"), 1, baseline=True)
        actions = session.observe(snapshot(BOSS, own="ВСБ"), 10)
        self.assertEqual([a.text for a in actions], ["first", "second"])
        self.assertEqual(canonical_role("ВДБ"), "child")

    def test_starting_mid_turn_and_repeated_or_corrected_logs_do_not_resend(self):
        session = BossChatSession(BossChatOptions(("hello",), False, False))
        state = snapshot(BOSS, own="Честный")
        self.assertEqual(session.observe(state, 1, baseline=True), ())
        self.assertEqual(session.observe(dict(state), 2), ())
        session.observe(snapshot(NEXT, own="Честный"), 3)
        self.assertEqual(session.observe(state, 4), ())
        self.assertEqual(len(session.observe(snapshot(NEXT_BOSS, own="Честный"), 5)), 1)

    def test_allowed_city_roles_and_partner_text_for_both_police_roles(self):
        for role in ("citizen", "doctor", "commissioner", "sergeant", "sheriff", "guard", "child"):
            for own, partner in (("Комиссар", "сержант"), ("Сержант", "комиссар")):
                with self.subTest(role=role, own=own):
                    session, state, actions = open_check(BossChatOptions(("extra",)), role, own=own)
                    self.assertEqual([a.text for a in actions],
                                     [f"to[{TARGET}] {ROLE_TEXT[role]}", f"private[{TARGET}] {partner}"])
                    self.assertTrue(all(session.allowed(a, state) for a in actions))
                    self.assertEqual(session.observe(state, 12), ())

    def test_sergeant_checks_in_standalone_or_joint_police_phase(self):
        for announcement in ("Ход сержанта.", "Ход комиссара и сержанта."):
            with self.subTest(announcement=announcement):
                police = (*DAY, system("00:02", announcement))
                boss = (*police, system("00:03", "Наступила ночь. Ход босса."))
                session = BossChatSession(BossChatOptions())
                session.observe(snapshot(own="Сержант"), 1, baseline=True)
                session.observe(checked_snapshot("guard", own="Сержант", at=5, rows=police), 5)
                state = checked_snapshot("guard", own="Сержант", at=11, rows=boss)
                actions = session.observe(state, 10)
                self.assertEqual([a.text for a in actions],
                                 [f"to[{TARGET}] телохранитель", f"private[{TARGET}] комиссар"])

    def test_start_after_check_uses_explicit_current_turn_log_evidence(self):
        checked = (*POLICE, system("00:02", f"Комиссар {ME} проверил жителя {TARGET}."))
        boss = (*checked, system("00:03", "Наступила ночь. Ход босса."))
        session = BossChatSession(BossChatOptions())
        session.observe(checked_snapshot("doctor", at=5, rows=checked), 5, baseline=True)
        actions = session.observe(checked_snapshot("doctor", at=11, rows=boss), 10)
        self.assertEqual([a.text for a in actions], [f"to[{TARGET}] врач", f"private[{TARGET}] сержант"])

    def test_no_partner_whisper_to_any_non_city_or_excluded_role(self):
        for role in ("mafia", "boss", "maniac", "hooligan", "lawyer", "samurai", "ninja", "yakuza"):
            with self.subTest(role=role):
                session, state, actions = open_check(BossChatOptions(("extra",)), role)
                self.assertEqual([a.text for a in actions], [f"to[{TARGET}] {ROLE_TEXT[role]}", "extra"])
                self.assertFalse(any(a.partner for a in actions))
                self.assertTrue(all(session.allowed(a, state) for a in actions))

    def test_boss_child_is_a_city_role_and_can_receive_a_whisper(self):
        for label in ("ВСБ", "ВДБ", "Внебрачный сын босса", "Внебрачное дитя босса"):
            with self.subTest(label=label):
                role = canonical_role(label)
                self.assertEqual(role, "child")
                session, state, actions = open_check(BossChatOptions(), role)
                self.assertEqual(actions[1].text, f"private[{TARGET}] сержант")
                self.assertTrue(session.allowed(actions[1], state))

    def test_partner_option_and_check_option_are_independent(self):
        _, _, actions = open_check(BossChatOptions(("extra",), True, False), "doctor")
        self.assertEqual([a.text for a in actions], [f"to[{TARGET}] врач", "extra"])
        _, _, actions = open_check(BossChatOptions(("extra", "another"), False, True), "doctor")
        self.assertEqual([a.text for a in actions], ["extra", "another"])

    def test_revalidate_role_status_party_and_phase_before_each_post(self):
        session, state, actions = open_check(BossChatOptions(), "doctor")
        whisper = actions[1]
        for role in ("mafia", "boss", "maniac", "child", "lawyer", "hooligan", "samurai", "ninja", ""):
            with self.subTest(role=role):
                changed = dict(state, visible_roles={TARGET.casefold(): role})
                self.assertFalse(session.allowed(whisper, changed))
        for changed in (
            dict(state, statuses={TARGET.casefold(): "dead"}),
            dict(state, vote_request_at=None), dict(state, vote_request_at=9),
            dict(state, stale=True), dict(state, role="Сержант"),
            dict(state, own_status="frozen"), dict(state, party_id="102"),
            snapshot(NEXT, own="Комиссар"),
        ):
            self.assertFalse(session.allowed(whisper, changed))

    def test_ambiguous_and_revealed_dead_players_are_not_checks(self):
        session = BossChatSession(BossChatOptions(("fixed",)))
        session.observe(snapshot(), 1, baseline=True)
        roles = {ME.casefold(): "commissioner", TARGET.casefold(): "doctor", OTHER.casefold(): "mafia"}
        statuses = dict.fromkeys(roles, "alive")
        state = snapshot(BOSS, roles=roles, statuses=statuses, at=9)
        actions = session.observe(state, 10)
        self.assertEqual(actions, ())  # form predates the observed opening
        actions = session.observe(dict(state, vote_request_at=12), 12)
        self.assertEqual([a.text for a in actions], ["fixed"])
        self.assertFalse(any(a.partner for a in actions))

        session = BossChatSession(BossChatOptions())
        session.observe(snapshot(), 1, baseline=True)
        dead = checked_snapshot("doctor")
        dead["statuses"][TARGET.casefold()] = "jailed"
        self.assertEqual(session.observe(dead, 10), ())
        self.assertEqual(session.observe(dict(dead, vote_request_at=12), 12), ())

    def test_late_field_update_and_known_partner_do_not_duplicate(self):
        session = BossChatSession(BossChatOptions())
        session.observe(snapshot(), 1, baseline=True)
        session.observe(snapshot(BOSS, at=9), 10)
        actions = session.observe(checked_snapshot("doctor", at=11), 11)
        self.assertEqual(len(actions), 2)
        self.assertEqual(session.observe(checked_snapshot("doctor", at=12), 12), ())
        session.observe(snapshot(NEXT), 13)
        state = checked_snapshot("doctor", at=21, rows=NEXT_BOSS)
        session.observe(state, 20)
        self.assertEqual(session.observe(dict(state, vote_request_at=22), 22), ())

    def test_unavailable_check_cannot_carry_to_a_later_boss_turn(self):
        session = BossChatSession(BossChatOptions())
        session.observe(snapshot(), 1, baseline=True)
        session.observe(checked_snapshot("doctor", at=5, rows=POLICE), 5)
        unavailable = checked_snapshot("doctor", at=11)
        unavailable["statuses"][TARGET.casefold()] = "jailed"
        self.assertEqual(session.observe(unavailable, 10), ())
        session.observe(snapshot(NEXT), 12)
        state = checked_snapshot("doctor", at=21, rows=NEXT_BOSS)
        self.assertEqual(session.observe(state, 20), ())

    def test_no_false_check_on_promotion_or_initial_field(self):
        session = BossChatSession(BossChatOptions())
        session.observe(snapshot(own="Сержант"), 1, baseline=True)
        promoted = checked_snapshot("commissioner", own="Комиссар", at=11)
        session.observe(promoted, 10)
        self.assertEqual(session.observe(dict(promoted, vote_request_at=12), 12), ())
        session = BossChatSession(BossChatOptions())
        self.assertEqual(session.observe(checked_snapshot("doctor"), 10), ())

    def test_hidden_ninja_cannot_receive_partner_whisper(self):
        log = LogPageParser.parse(page(DAY, street="Улица Восходящего Солнца", roles=None))
        self.assertFalse(safe_partner_recipient("citizen", log))
        self.assertTrue(safe_partner_recipient("doctor", log))
        custom = replace(log, constructor=True, announced_roles=())
        self.assertFalse(safe_partner_recipient("citizen", custom))
        standard = replace(log, street_code="ul2")
        self.assertTrue(safe_partner_recipient("citizen", standard))

    def test_ninja_presence_is_checked_for_each_setup(self):
        log = LogPageParser.parse(page(DAY, roles=None))
        for street in ("ul2", "ul4", "ul5"):
            for constructor in (False, True):
                with self.subTest(street=street, constructor=constructor):
                    base = replace(log, street_code=street, constructor=constructor)
                    no_ninja = replace(base, announced_roles=(("citizen", 5), ("child", 1)))
                    ninja = replace(base, announced_roles=((*no_ninja.announced_roles, ("ninja", 1))))
                    self.assertTrue(safe_partner_recipient("citizen", no_ninja))
                    self.assertFalse(safe_partner_recipient("citizen", ninja))
                    self.assertTrue(safe_partner_recipient("child", ninja))
                    self.assertTrue(safe_partner_recipient("sheriff", ninja))
                    self.assertFalse(safe_partner_recipient("maniac", ninja))
        self.assertFalse(safe_partner_recipient("citizen", replace(log, constructor=True, announced_roles=())))
        generic = replace(log, announced_roles=(("yakuza", 1),))
        self.assertFalse(safe_partner_recipient("citizen", generic))
        for roles, permitted in (("комиссар, честные жители (4), ниндзя", False),
                                 ("комиссар, честные жители (5), внебрачное дитя босса", True)):
            parsed = LogPageParser.parse(page(DAY, street="Улица Ожидания", constructor=True, roles=roles))
            self.assertEqual(safe_partner_recipient("citizen", parsed), permitted)

    def test_role_icons_across_sets_gender_and_passports(self):
        stems = {"chizh": "citizen", "kom": "commissioner", "serzh": "sergeant", "maf": "mafia",
                 "boss": "boss", "vsb": "child", "doc": "doctor", "man": "maniac", "hool": "hooligan",
                 "lawyer": "lawyer", "sher": "sheriff", "guard": "guard", "samurai": "samurai", "ninja": "ninja"}
        for stem, role in stems.items():
            for skin in ("std", "cats", "dogs"):
                for suffix in ("m", "w", "u"):
                    with self.subTest(stem=stem, skin=skin, suffix=suffix):
                        url = f"https://st.mafiaonline.ru/images/roles_new/{skin}/frozen/128/{stem}_{suffix}.png"
                        html = (f'<form name="form1"><input name="id_game" type="hidden" value="101">'
                                f'<table><tr><td class="game_ramkal"><img src="./saved.png" srcset="{url} 2x">'
                                f'</td><td class="game_ramkat"><span class="ch">{TARGET}</span></td></tr></table></form>')
                        parsed = GamePageParser.parse(html)
                        self.assertEqual(parsed["visible_roles"][TARGET.casefold()], role)
                        self.assertEqual(parsed["statuses"][TARGET.casefold()], "frozen")

    def test_hidden_icon_cannot_be_promoted_by_its_label(self):
        html = (f'<form name="form1"><input name="id_game" type="hidden" value="101"><table><tr>'
                f'<td><img alt="Честный" src="https://st.mafiaonline.ru/images/roles_new/cats/alive/64/unknown_u.png"></td>'
                f'<td class="game_ramkat"><span class="ch">{TARGET}</span></td></tr></table></form>')
        self.assertNotIn(TARGET.casefold(), GamePageParser.parse(html)["visible_roles"])

    def test_icon_roles_drive_partner_whisper_in_a_ninja_party(self):
        def field(stem, skin, suffix):
            def row(name, icon, own=False):
                css = "ich" if own else "ch"
                url = f"https://st.mafiaonline.ru/images/roles_new/{skin}/alive/128/{icon}.png"
                return (f'<tr><td><img src="./saved.png" srcset="{url} 2x"></td>'
                        f'<td class="game_ramkat"><span class="{css}">{name}</span></td></tr>')
            html = (f'<form name="form1"><input name="id_game" type="hidden" value="101"><table>'
                    f'{row(ME, "kom_" + suffix, True)}{row(TARGET, stem + "_" + suffix)}</table></form>')
            return GamePageParser.parse(html)

        for skin, suffix in (("std", "m"), ("cats", "w"), ("dogs", "u")):
            for stem, whisper in (("chizh", False), ("vsb", True), ("maf", False), ("man", False)):
                with self.subTest(skin=skin, suffix=suffix, stem=stem):
                    session = BossChatSession(BossChatOptions())
                    session.observe(snapshot(), 1, baseline=True)
                    parsed = field(stem, skin, suffix)
                    checked = snapshot(POLICE, roles=parsed["visible_roles"], statuses=parsed["statuses"], at=5)
                    checked["log"] = replace(checked["log"], announced_roles=(("ninja", 1),))
                    session.observe(checked, 5)
                    boss = dict(checked, log=replace(snapshot(BOSS)["log"], announced_roles=(("ninja", 1),)),
                                vote_request_at=11)
                    actions = session.observe(boss, 10)
                    self.assertEqual(len(actions), 2 if whisper else 1)
                    self.assertEqual(any(a.partner for a in actions), whisper)

    def test_templates_and_private_address_validation(self):
        self.assertEqual(render_message("private {role}", TARGET, "doctor", PLAYERS), f"private[{TARGET}] врач")
        self.assertEqual(render_message("private роль", TARGET, "doctor", PLAYERS), f"private[{TARGET}] врач")
        self.assertEqual(render_message(f"private[{OTHER}] привет", TARGET, "doctor", PLAYERS),
                         f"private[{OTHER}] привет")
        self.assertEqual(render_message(f"private[{OTHER} привет]", TARGET, "doctor", PLAYERS),
                         f"private[{OTHER}] привет")
        self.assertEqual(render_message("private[неизвестный] hi", TARGET, "doctor", PLAYERS), "")
        self.assertEqual(render_message("{nick} {role}", "", "", PLAYERS), "")
        self.assertEqual(render_message("x" * 256, "", "", PLAYERS), "")
        _, _, actions = open_check(BossChatOptions(("private {role}", "extra"), True, False), "mafia")
        self.assertEqual([a.text for a in actions], [f"to[{TARGET}] мафия", "extra"])

    def test_game_field_parser_supplies_real_visible_roles_and_statuses(self):
        def row(name, label, file, status="alive"):
            return (f'<tr><td class="game_ramkal"><img alt="{label}" '
                    f'src="https://st.mafiaonline.ru/images/roles_new/std/{status}/64/{file}.png"></td>'
                    f'<td class="game_ramkat"><span class="ch">{name}</span></td></tr>')
        html = (f'<form name="form1"><input name="id_game" type="hidden" value="101"><table>'
                f'{row(ME, "Комиссар", "kom")}{row(TARGET, "Врач", "doc")}'
                f'{row(OTHER, "Роль неизвестна", "unknown")}</table></form>')
        form = GamePageParser.parse(html)
        self.assertEqual(form["visible_roles"][TARGET.casefold()], "doctor")
        self.assertEqual(form["statuses"][TARGET.casefold()], "alive")
        self.assertNotIn(OTHER.casefold(), form["visible_roles"])


class BossChatWorkerTests(unittest.TestCase):
    def test_explicit_backoff_retries_after_delay_only_in_the_same_turn(self):
        client = Mock()
        first = threading.Event()
        second = threading.Event()
        attempts = []

        def send(text, party, allowed):
            self.assertTrue(allowed())
            attempts.append(time.monotonic())
            if len(attempts) == 1:
                first.set()
                return {"ok": False, "error_kind": "backoff", "retry_after": 0.05}
            second.set()
            return {"ok": True}

        client.send_chat_message.side_effect = send
        worker = AntiFreezeWorker(client)
        worker.update_game_state(snapshot(own="Честный"))
        worker.start_sending(BossChatOptions(("hello",), False, False), None, "101")
        worker.start()
        try:
            state = snapshot(BOSS, own="Честный")
            worker.update_game_state(state)
            self.assertTrue(first.wait(2))
            worker.update_game_state(dict(state, stale=True))
            self.assertFalse(second.wait(0.08))
            worker.update_game_state(state)
            self.assertTrue(second.wait(2))
            self.assertGreaterEqual(attempts[1] - attempts[0], 0.05)
        finally:
            worker.stop_thread()
            self.assertTrue(worker.wait(2000))

    def test_worker_waits_for_log_and_does_not_repeat(self):
        client = Mock()
        sent = threading.Event()
        posted = []

        def send(text, party, allowed):
            self.assertTrue(allowed())
            posted.append((text, party))
            sent.set()
            return {"ok": True}

        client.send_chat_message.side_effect = send
        worker = AntiFreezeWorker(client)
        worker.update_game_state(snapshot(own="Честный"))
        worker.start_sending(BossChatOptions(("hello",), False, False), None, "101")
        worker.start()
        try:
            self.assertFalse(sent.wait(0.05))
            worker.update_game_state(snapshot(BOSS, own="Честный"))
            self.assertTrue(sent.wait(2))
            worker.update_game_state(snapshot(BOSS, own="Честный"))
            time.sleep(0.05)
            self.assertEqual(posted, [("hello", "101")])
        finally:
            worker.stop_thread()
            self.assertTrue(worker.wait(2000))

    def test_uncertain_result_stops_without_retrying_second_message(self):
        client = Mock()
        attempted = threading.Event()
        client.send_chat_message.side_effect = lambda *a: (attempted.set() or {"ok": False, "uncertain": True})
        worker = AntiFreezeWorker(client)
        worker.update_game_state(snapshot(own="Честный"))
        worker.start_sending(BossChatOptions(("one", "two"), False, False), None, "101")
        worker.start()
        try:
            worker.update_game_state(snapshot(BOSS, own="Честный"))
            self.assertTrue(attempted.wait(2))
            time.sleep(0.05)
            client.send_chat_message.assert_called_once()
            self.assertIsNone(worker._session)
        finally:
            worker.stop_thread()
            self.assertTrue(worker.wait(2000))


class BossChatPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_options_and_saved_messages(self):
        store = Mock()
        store.boss_chat_messages.return_value = [{"text": "first", "checked": False}]
        widget = AntiFreezePage(Language("ru"), store)
        self.addCleanup(widget.close)
        widget.set_presence_state(snapshot())
        self.assertTrue(widget.send_check.isChecked())
        self.assertTrue(widget.whisper_partner.isChecked())
        self.assertTrue(widget.start_button.isEnabled())
        widget.message_input.setText("second")
        widget.add_message_button.click()
        widget.message_list.item(1).setCheckState(Qt.Checked)
        self.assertEqual(widget._messages(), ("second",))
        payloads = []
        widget.start_requested.connect(payloads.append)
        widget.start_button.click()
        self.assertEqual(payloads[0]["messages"], ("second",))
        self.assertTrue(payloads[0]["send_check"])
        widget.set_running(True)
        self.assertFalse(widget.send_check.isEnabled())
        self.assertFalse(widget.message_list.isEnabled())
        store.save_boss_chat_messages.assert_called()

    def test_disabling_check_clears_and_disables_whisper(self):
        widget = AntiFreezePage(Language("ru"))
        self.addCleanup(widget.close)
        widget.set_presence_state(snapshot())
        self.assertTrue(widget.send_check.isChecked())
        self.assertTrue(widget.whisper_partner.isChecked())

        widget.send_check.click()
        self.assertFalse(widget.send_check.isChecked())
        self.assertFalse(widget.whisper_partner.isChecked())
        self.assertFalse(widget.whisper_partner.isEnabled())
        widget.message_input.setText("Сообщение")
        payloads = []
        widget.start_requested.connect(payloads.append)
        widget.start_button.click()
        self.assertFalse(payloads[-1]["send_check"])
        self.assertFalse(payloads[-1]["whisper_partner"])

        widget.send_check.click()
        self.assertTrue(widget.whisper_partner.isEnabled())
        self.assertFalse(widget.whisper_partner.isChecked())
        widget.whisper_partner.click()
        self.assertTrue(widget.whisper_partner.isChecked())
        widget.reset_selection_to_default()
        self.assertTrue(widget.send_check.isChecked())
        self.assertTrue(widget.whisper_partner.isChecked())

    def test_message_controls_persist_toggle_remove_and_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(Path(directory) / "settings.json")
            widget = AntiFreezePage(Language("ru"), store)
            self.addCleanup(widget.close)
            widget.resize(600, 650)
            widget.show()
            self.app.processEvents()
            for message in ("Первое", "Второе"):
                widget.message_input.setText(message)
                widget.add_message_button.click()
            self.app.processEvents()
            roster = widget.message_list
            first = roster.item(0)
            rect = roster.visualItemRect(first)
            self.assertLessEqual(roster.height(), 2 * max(34, roster.fontMetrics().height() + 14))
            QTest.mouseClick(roster.viewport(), Qt.LeftButton, pos=MessageDelegate.check_rect(rect).center())
            self.assertEqual(first.checkState(), Qt.Unchecked)
            self.assertFalse(store.boss_chat_messages()[0]["checked"])
            roster.setCurrentRow(0)
            roster.setFocus()
            QTest.keyClick(roster, Qt.Key_Space)
            self.assertEqual(first.checkState(), Qt.Checked)
            widget.remove_message_button.click()
            self.assertEqual(store.boss_chat_messages(), [{"text": "Второе", "checked": True}])
            widget.message_input.setText("Черновик")
            widget.reset_button.click()
            self.assertEqual(store.boss_chat_messages(), [])
            self.assertEqual(widget.message_input.text(), "")
            self.assertTrue(widget.empty_messages_label.isVisible())
            self.assertFalse(widget.remove_message_button.isEnabled())
            widget.close()
            reloaded = AntiFreezePage(Language("ru"), store)
            self.addCleanup(reloaded.close)
            self.assertEqual(reloaded.message_list.count(), 0)

    def test_anticheck_is_always_visible_and_police_options_follow_role(self):
        widget = AntiFreezePage(Language("ru"))
        self.addCleanup(widget.close)
        widget.resize(600, 420)
        widget.show()
        for role, police in (("", False), ("Честный", False), ("Комиссар", True),
                             ("Сержант", True), ("ВСБ", False)):
            with self.subTest(role=role):
                widget.set_presence_state(dict(in_game=True, in_party=True, party_id="101", role=role))
                self.app.processEvents()
                self.assertTrue(widget.reply_input.isVisibleTo(widget))
                self.assertEqual(widget.police_block.isVisibleTo(widget), police)
                self.assertEqual(widget.send_check.isEnabled(), police)
                payloads = []
                widget.start_requested.connect(payloads.append)
                widget.message_input.setText("Сообщение")
                widget.start_button.click()
                widget.start_requested.disconnect(payloads.append)
                self.assertEqual(payloads[0]["send_check"], police)
                self.assertEqual(payloads[0]["whisper_partner"], police)
        footer = widget.actions_block
        self.assertLess(footer.width(), widget.findChild(QScrollArea).viewport().width())

    def test_scrolling_keeps_cards_and_footer_stable(self):
        widget = AntiFreezePage(Language("ru"))
        self.addCleanup(widget.close)
        widget.set_presence_state(dict(in_game=True, in_party=True, party_id="101", role="Комиссар"))
        for i in range(9):
            widget._append_message(f"Сообщение {i}")
        widget.resize(420, 360)
        widget.show()
        self.app.processEvents()
        scroll = widget.findChild(QScrollArea)
        bar = scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        body = scroll.widget()
        baseline = (scroll.viewport().size(), body.width(), widget.message_block.geometry(),
                    widget.legacy_checks_panel.geometry(), widget.actions_block.geometry())
        for position in (bar.maximum() // 2, bar.maximum(), 0, bar.maximum()):
            bar.setValue(position)
            self.app.processEvents()
            self.assertEqual((scroll.viewport().size(), body.width(), widget.message_block.geometry(),
                              widget.legacy_checks_panel.geometry(), widget.actions_block.geometry()), baseline)
        self.assertLessEqual(widget.actions_block.mapTo(scroll.viewport(), QPoint()).y()
                             + widget.actions_block.height(), scroll.viewport().height())
        inner = widget.message_list
        inner.verticalScrollBar().setValue(inner.verticalScrollBar().minimum())
        wheel = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, 120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        inner.wheelEvent(wheel)
        self.assertFalse(wheel.isAccepted())
