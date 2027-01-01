from dataclasses import replace
from datetime import datetime
import gzip
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from test_calc import listed
from test_find_freeze import BOSS, DAY_1, DAY_2, PLAYERS, system, transcript
from test_log_integration import finish_archive_refresh, game_state
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from core.calc import CalcParty, calculate_day_lives
from core.finish_off import LogReceipt
from core.freeze import build_freeze_timeline
from core.log_parser import LogPageParser
from core.parties import current_parties
from core.workers import CalcWorker, LogMonitorWorker
from ui.main_window import MainWindow


CORPUS = Path(__file__).resolve().parents[1] / "AppData" / "parser-corpus"


def displayed_players(log):
    players = calculate_day_lives(log)
    active = ("alive", "pending_jail")
    return (tuple(player for player in players if player.status in active)
            + tuple(player for player in players if player.status not in active))


class ArchivedTransitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        closure_log = patch("core.workers.TurnClosureLog")
        closure_log.start()
        self.addCleanup(closure_log.stop)
        with patch.object(MainWindow, "_ensure_user_json_defaults"), patch.object(MainWindow, "_load_auth"):
            self.window = MainWindow()
        self.addCleanup(self.window.client.close)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.language.select("en")
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window._set_session_shell(True)
        self.window.show()
        self.client = Mock()
        self.worker = LogMonitorWorker(self.client)
        self.worker.game_state.connect(self.window._publish_game_state)
        self.worker.log_finalized.connect(self.window._publish_final)
        self.calc = self.window.calc_worker = CalcWorker(self.client, self.client)
        self.calc.view_changed.connect(self.window._publish_calc_state)
        self.logs = {}
        self.client.fetch_log_state.side_effect = self.read_log

    def load(self, relative):
        path = CORPUS / relative
        if not path.is_file():
            self.skipTest(f"Local corpus file {path.name} is unavailable")
        return LogPageParser.parse(gzip.decompress(path.read_bytes()))

    def archive(self, game_id):
        return self.load(Path("html") / str(game_id // 1000) / f"{game_id}.html.gz")

    def prefix(self, archive, turn):
        opening = next(event for event in archive.events if event.kind == "phase" and event.reason == "day" and event.turn == turn)
        events = tuple(event for event in archive.events[:opening.index + 1] if not event.night_detail)
        indices = {event.index: index for index, event in enumerate(events)}
        phases = tuple(
            replace(phase, open_index=indices[phase.open_index], close_index=indices.get(phase.close_index),
                    applied_index=indices.get(phase.applied_index))
            for phase in archive.phases if phase.open_index in indices
        )
        events = tuple(replace(event, index=indices[event.index]) for event in events)
        diagnostics = tuple((indices[index], issue) for index, issue in archive.diagnostics if index in indices)
        started = archive.started_at
        if started is None:
            beginning = next(event.at for event in archive.events if event.kind == "start")
            hour = round((archive.ended_at.timestamp() - archive.events[-1].at) / 3600) * 3600
            started = datetime.fromtimestamp(hour + beginning, archive.ended_at.tzinfo)
        return replace(archive, state="active", started_at=started, ended_at=None, events=events,
                       picture_players=(), phases=phases, diagnostics=diagnostics)

    def read_log(self, game_id):
        log = self.logs.get(game_id)
        if log is None:
            return {"ok": False, "error_kind": "backoff"}
        timeline = build_freeze_timeline(log)
        state = {
            "ok": True, "log": log, "is_over": log.is_over, "freeze": timeline.assessment,
            "freeze_timeline": timeline, "players": list(log.players),
        }
        if log.started_at is not None:
            beginning = next(event.at for event in log.events if event.kind == "start")
            sampled_at = round((log.started_at.timestamp() - beginning) / 3600) * 3600 + log.events[-1].at
            state["receipt"] = LogReceipt(sampled_at, 20)
        return state

    def poll(self, game_id, now, snapshot=None, **presence):
        if snapshot is not None:
            self.logs[game_id] = snapshot
        self.worker._publish(self.worker._party_state(dict(game_state(game_id), **presence), now))
        self.app.processEvents()

    def pick_turn(self, row):
        self.pick_item(self.window.find_freeze_page.turn_picker, row)

    def pick_item(self, picker, row):
        picker.showPopup()
        self.app.processEvents()
        view = picker.view()
        index = picker.model().index(row, 0)
        self.assertTrue(index.isValid())
        view.scrollTo(index)
        self.app.processEvents()
        pos = view.visualRect(index).intersected(view.viewport().rect()).center()
        self.assertEqual(view.indexAt(pos), index)
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=pos)
        self.app.processEvents()

    def test_find_freeze_replays_turns_popup_return_and_out_of_order_party_archives(self):
        a, b = self.archive(4451859), self.archive(4704291)
        active = self.load("live/4718922-live.html.gz")
        final = self.load("live/4718922-finished.html.gz")
        self.window.find_freeze_action.trigger()
        page = self.window.find_freeze_page
        picker = page.turn_picker
        self.assertEqual((page.party_picker.currentText(), picker.currentText()), ("", ""))

        self.poll(a.game_id, 0, self.prefix(a, 4))
        self.assertEqual(picker.currentText(), "Turn 4")
        self.pick_turn(1)
        self.assertEqual(picker.currentText(), "Turns 2–3")
        self.assertFalse(page.auto_advance.isChecked())
        card = page._cards[a.players[0]]
        self.poll(a.game_id, 1, self.prefix(a, 5))
        self.assertEqual(picker.currentText(), "Turns 2–3")
        self.assertIs(page._cards[a.players[0]], card)
        self.pick_turn(picker.count() - 1)
        pinned_turn = picker.currentText()
        self.assertFalse(page.auto_advance.isChecked())
        self.poll(a.game_id, 2, self.prefix(a, 6))
        self.assertEqual(picker.currentText(), pinned_turn)
        self.assertEqual(page.turn_notice.text(), "Current turn: 6")
        self.window.fast_vote_action.trigger()
        self.window.find_freeze_action.trigger()
        self.assertTrue(page.auto_advance.isChecked())
        self.assertEqual(picker.currentText(), "Turn 6")
        self.assertIn("[Seychelles]", page.copy_line.text())

        self.pick_turn(1)
        picker.showPopup()
        self.poll(b.game_id, 3)
        self.assertTrue(picker.popup_open)
        self.assertEqual(page.party_id, a.game_id)
        self.window.fast_vote_action.trigger()
        self.window.find_freeze_action.trigger()
        self.assertFalse(picker.popup_open)
        self.assertEqual(page.boss_status.text(), "Waiting for game log")
        self.assertEqual((page.party_id, picker.currentText(), page.copy_line.text()), (b.game_id, "", ""))
        self.assertTrue(page.auto_advance.isChecked())
        self.poll(b.game_id, 4, self.prefix(b, 14))
        self.assertEqual(picker.currentText(), "Turn 14")
        self.pick_turn(next(row for row in range(picker.count()) if picker.itemData(row) == ("auto_night", 13)))
        self.assertEqual(picker.currentText(), "Turn 13 (automatic night)")
        self.assertIn("[Off Private]", page.copy_line.text())

        self.poll(active.game_id, 5, active)
        self.assertEqual(page.party_id, b.game_id)
        self.window.fast_vote_action.trigger()
        self.window.find_freeze_action.trigger()
        self.poll("", 6)
        self.assertEqual((page.party_id, picker.currentText()), (active.game_id, "Turn 3"))
        self.assertFalse(page.stale_label.isHidden())
        self.logs.update({a.game_id: a, b.game_id: b, final.game_id: final})
        for now, finished in enumerate((a, b, final), 7):
            finish_archive_refresh(self.worker, now)
            self.assertIs(self.worker._finished_log, finished)
            self.assertEqual((page.party_id, picker.currentText()), (final.game_id, "Turn 3"))
        self.assertTrue(page.timeline.is_over)
        self.assertTrue(page.stale_label.isHidden())

    def test_find_freeze_follows_own_party_then_roster_then_latest_eligible_start(self):
        games = [
            listed(105, "Вера", start="2026-11-26 16:03:00", street="ul4"),
            listed(118, "Глеб", start="2026-11-26 16:02:00", street="ul5"),
            listed(101, "Даша", start="2026-11-26 16:05:00", street="ul2"),
            listed(106, "Паспорт", start="2026-11-26 16:01:00", street="ul3"),
            listed(102, "Паспорт", start="2026-11-26 16:04:00", street="ul1"),
        ]
        parties = current_parties({"r": "ok", "games": games})
        self.client.fetch_current_parties.return_value = {"ok": True, "all_parties": parties}
        self.client.fetch_display_name.return_value = {"ok": True, "nickname": " пАсПоРт "}
        for game_id, street, roles, size in (
            (105, "Улица Правосудия", None, 15),
            (118, "Улица Восходящего солнца", None, 12),
            (101, "Улица Ожидания", None, 11),
            (106, "Сумеречный переулок", None, 12),
            (102, "Улица Крещения", "босс, мафия", 7),
        ):
            players = tuple(f"Игрок {i}" for i in range(size))
            self.logs[str(game_id)] = transcript(DAY_1, game_id=game_id, street=street, roles=roles,
                                                 players=players, constructor=game_id == 102)

        self.window.find_freeze_action.trigger()
        page = self.window.find_freeze_page
        for tick in range(5):
            self.calc._poll(tick / 5)
        self.assertEqual(page.party_id, "102")
        self.assertEqual([page.party_picker.itemData(i) for i in range(page.party_picker.count())],
                         ["102", "105", "118", "106"])
        self.window._publish_game_state(dict(game_state(), log=self.logs["101"],
                                             freeze_timeline=build_freeze_timeline(self.logs["101"])))
        self.calc._poll(1)
        self.assertEqual(page.party_id, "101")
        self.assertEqual(page.boss_status.text(), "No boss in this party")

        self.client.fetch_display_name.return_value = {"ok": True, "nickname": "Зритель"}
        self.window._publish_game_state(game_state(""))
        self.calc._poll(2)
        self.assertEqual(page.party_id, "102")
        self.logs["102"] = replace(self.logs["102"], state="finished")
        self.calc._poll(3)
        self.calc._poll(4)
        self.assertEqual(page.party_id, "105")
        self.assertEqual(page.party_picker.findData("102"), -1)

    def test_find_freeze_rechecks_a_party_after_a_cached_probe(self):
        parties = current_parties({"r": "ok", "games": [listed(101, "Вера")]})
        self.client.fetch_current_parties.return_value = {"ok": True, "all_parties": parties}
        self.client.fetch_display_name.return_value = {"ok": True, "nickname": "Вера"}
        self.client.fetch_log_state.side_effect = [
            {"ok": True, "log": transcript(DAY_1, roles=None), "receipt": LogReceipt(0, 20, cached=True)},
            {"ok": True, "log": transcript(DAY_1), "receipt": LogReceipt(1, 20)},
        ]
        self.window.find_freeze_action.trigger()
        self.calc._poll(0)
        self.calc._poll(0.5)
        self.assertEqual(self.window.find_freeze_page.party_id, "")
        self.client.fetch_log_state.assert_called_once_with("101")
        self.calc._poll(1)
        self.assertEqual(self.window.find_freeze_page.party_id, "101")
        self.assertEqual(self.client.fetch_log_state.call_count, 2)

    def test_find_freeze_manual_number_and_turn_survive_live_party_and_personal_status_changes(self):
        rows = [*DAY_1, BOSS, system("58:45", "Ход мафии."), *DAY_2]
        rows.extend(f"00:20 [{name}] тут" for name in PLAYERS if name not in {"Вера", "Даша"})
        self.logs["202"] = transcript(rows, game_id=202, finished=True)
        live = transcript(rows)
        timeline = build_freeze_timeline(live)
        self.client.fetch_current_parties.return_value = {"ok": True, "parties": ()}

        self.window.find_freeze_action.trigger()
        page = self.window.find_freeze_page
        live_state = dict(game_state(), log=live, freeze_timeline=timeline, nickname="Вера", own_status="frozen")
        self.window._publish_game_state(live_state)
        self.assertEqual(page._cards["Вера"].property("freezeState"), "possible")
        self.window._publish_game_state(dict(live_state, own_status="alive"))
        self.assertEqual(page._cards["Вера"].property("freezeState"), "quiet")
        self.assertEqual(page._cards["Даша"].property("freezeState"), "confirmed")
        self.window._publish_game_state(dict(live_state, stale=True))
        self.assertEqual(page._cards["Вера"].property("freezeState"), "possible")

        page.auto_advance.setChecked(False)
        self.window._publish_game_state(game_state(""))
        self.calc._poll(1)
        self.assertEqual(page.party_id, "101")
        page.party_input.setText("000202")
        QTest.keyClick(page.party_input, Qt.Key_Return)
        self.calc._poll(2)
        self.assertTrue(page.timeline.is_over)
        self.assertEqual(page.party_picker.currentData(), "202")
        self.assertTrue(page.auto_advance.isEnabled())
        self.assertEqual(page._cards["Вера"].property("freezeState"), "possible")
        self.pick_turn(0)
        self.window._publish_game_state(live_state)
        self.calc._poll(3)
        self.assertEqual((page.party_id, page.turn_picker.currentData()), ("202", ("day", 1)))

        page.auto_advance.setChecked(True)
        self.calc._poll(4)
        self.assertTrue(page.auto_advance.isChecked())
        self.assertEqual((page.party_id, page.turn_picker.currentData()), ("101", ("day", 2)))

        self.window._show_mode_picker()
        self.window.find_freeze_action.trigger()
        self.calc._poll(5)
        self.assertTrue(page.auto_advance.isChecked())
        self.assertEqual((page.party_id, page.turn_picker.currentData()), ("101", ("day", 2)))
        self.assertEqual(page._cards["Вера"].property("freezeState"), "possible")

    def test_calc_switches_real_rosters_and_drops_previous_party_responses(self):
        a, b = self.archive(4449136), self.archive(4698887)
        archived = self.archive(4718887)
        live_a, live_b = self.prefix(a, 3), self.prefix(b, 4)
        self.logs.update({a.game_id: live_a, b.game_id: live_b, archived.game_id: archived})
        parties = tuple(CalcParty(log.game_id, log.started_at, frozenset()) for log in (live_b, live_a))
        self.client.fetch_current_parties.return_value = {"ok": True, "parties": parties}
        self.client.fetch_display_name.return_value = {"ok": True, "nickname": ""}
        self.poll(a.game_id, 0, live_a)
        self.window.calc_action.trigger()
        page = self.window.calc_page
        picker = page.party_picker
        self.calc._poll(0)
        self.assertEqual(picker.currentText(), f"№{a.game_id}")
        first_id, first_view = self.calc._published[0]
        self.assertEqual(page.model.players, displayed_players(live_a))

        picker.setFocus()
        QTest.keyClick(picker, Qt.Key_Up)
        self.assertEqual(picker.currentData(), b.game_id)
        self.window.on_calc_state(first_id, first_view)
        self.assertEqual(page.model.players, ())
        self.calc._poll(0.2)
        self.assertEqual(page.model.players, displayed_players(live_b))

        page.party_input.setText(archived.game_id)
        QTest.keyClick(page.party_input, Qt.Key_Return)
        self.calc._poll(0.4)
        self.assertEqual((picker.currentData(), page.model.players), (archived.game_id, displayed_players(archived)))
        self.poll(b.game_id, 1, live_b)
        self.calc._poll(1)
        self.assertEqual(picker.currentData(), archived.game_id)

        self.pick_item(picker, picker.findData(""))
        self.calc._poll(1.1)
        self.assertEqual((picker.currentData(), page.model.players), (b.game_id, displayed_players(live_b)))

        self.window.find_freeze_action.trigger()
        self.window.calc_action.trigger()
        self.calc._poll(1.2)
        self.assertEqual((picker.currentData(), page.model.players), (b.game_id, displayed_players(live_b)))

        self.client.fetch_current_parties.return_value = {"ok": True, "parties": ()}
        self.poll("", 2)
        self.calc._poll(2)
        self.assertEqual((picker.currentData(), page.status_label.text(), page.model.players), ("", "", ()))

    def test_calc_choosing_the_current_party_keeps_its_final_while_untouched_auto_moves_on(self):
        a, b = self.archive(4449136), self.archive(4698887)
        live_a, live_b = self.prefix(a, 3), self.prefix(b, 4)
        parties = tuple(CalcParty(log.game_id, log.started_at, frozenset()) for log in (live_b, live_a))
        self.client.fetch_display_name.return_value = {"ok": True, "nickname": ""}

        for selection in ("auto", "picker", "input"):
            with self.subTest(selection=selection):
                self.client.fetch_current_parties.return_value = {"ok": True, "parties": parties}
                self.poll(a.game_id, 0, live_a)
                self.window.calc_action.trigger()
                page = self.window.calc_page
                picker = page.party_picker
                self.calc._poll(0)
                self.assertEqual(picker.currentData(), a.game_id)
                if selection == "picker":
                    self.pick_item(picker, picker.currentIndex())
                elif selection == "input":
                    page.party_input.setText(a.game_id)
                    QTest.mouseClick(page.party_submit, Qt.LeftButton)
                self.assertEqual(self.calc._requests[0][1], "" if selection == "auto" else a.game_id)
                self.calc._poll(0.2)

                self.poll(b.game_id, 1, live_b)
                self.logs[a.game_id] = a
                finish_archive_refresh(self.worker, 1)
                self.client.fetch_current_parties.return_value = {"ok": True, "parties": parties[:1]}
                self.calc._poll(1)
                self.calc._poll(1.2)
                expected = live_b if selection == "auto" else a
                self.assertEqual((picker.currentData(), page.model.players), (expected.game_id, displayed_players(expected)))
                self.window.find_freeze_action.trigger()
                # Replay the same match from the start in the next Calc session.
                self.worker = LogMonitorWorker(self.client)
                self.worker.game_state.connect(self.window._publish_game_state)
                self.worker.log_finalized.connect(self.window._publish_final)
                self.calc = self.window.calc_worker = CalcWorker(self.client, self.client)
                self.calc.view_changed.connect(self.window._publish_calc_state)

    @patch("ui.vote_assist_page.time")
    def test_finish_off_drops_previous_day_and_target_when_party_changes(self, clock):
        clock.monotonic.return_value = 10.2  # Same clock as the recorded log and form below.
        a, b = self.archive(4449136), self.archive(4698887)
        self.window.fast_vote_action.trigger()
        page = self.window.session_page
        preview = self.prefix(a, 2)
        opening = next(phase for phase in reversed(preview.phases) if phase.name == "day" and phase.turn == 2)
        before = replace(preview, events=preview.events[:opening.open_index], phases=preview.phases[:-1])
        first_read = self.read_log

        def replay(game_id):
            state = first_read(game_id)
            if state["ok"] and game_id == a.game_id:
                stamp = 10.1 if state["log"] is preview else 10
                state["receipt"] = LogReceipt(stamp, 20)
            return state

        self.client.fetch_log_state.side_effect = replay
        self.poll(a.game_id, 0, before)
        self.poll(a.game_id, 0.3, preview, can_vote=True, vote_phase="day", vote_request_at=10.2,
                  options=[{"name": preview.players[0], "value": "1"}])
        self.assertTrue(page.phase_label.text().startswith("Day 2"))
        page.finish_target_combo.setCurrentIndex(0)
        self.assertTrue(page.finish_button.isEnabled())
        page.finish_target_combo.showPopup()

        self.poll(b.game_id, 1)
        self.assertIsNone(page.turn_timing)
        self.assertEqual(page.finish_target_combo.currentIndex(), -1)
        self.assertFalse(page.finish_target_combo.view().isVisible())
        self.assertFalse(page.finish_button.isEnabled())
        self.poll(b.game_id, 2, self.prefix(b, 4))
        self.assertEqual(page.turn_timing.party_id, b.game_id)
        self.assertTrue(page.phase_label.text().startswith("Day 4"))
        self.assertEqual(page.targets_combo.currentIndex(), -1)
        self.poll("", 3)
        self.assertEqual((page.party_label.text(), page.phase_label.text()), ("", ""))

    def test_rapid_mode_changes_keep_the_event_loop_and_current_page(self):
        window = self.window
        fade = window.stack._fade
        self.addCleanup(self.app.setEffectEnabled, Qt.UI_General, self.app.isEffectEnabled(Qt.UI_General))
        self.app.setEffectEnabled(Qt.UI_General, True)
        ticks = []
        timer = QTimer(window)
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.append(timer.isActive()))
        timer.start()
        for _ in range(4):
            for mode in ("prefire", "findfreeze", "calc"):
                window._switch_app_mode(mode)
                self.assertIs(window.stack.currentWidget(), window._page_for_app_mode(mode))
                self.assertTrue(fade.isVisible())
                self.assertTrue(fade.testAttribute(Qt.WA_TransparentForMouseEvents))
                self.assertIsNone(window.stack.currentWidget().graphicsEffect())
                QTest.qWait(5)
        QTest.qWait(220)
        self.assertGreater(len(ticks), 3)
        self.assertIs(window.stack.currentWidget(), window.calc_page)
        self.assertFalse(fade.isVisible())

        window._switch_app_mode(None)
        self.assertTrue(fade.isVisible())
        window.resize(window.width() - 50, window.height())
        self.assertFalse(fade.isVisible())
        self.assertIs(window.stack.currentWidget(), window.mode_picker_page)

        self.app.setEffectEnabled(Qt.UI_General, False)
        window._switch_app_mode("calc")
        self.assertFalse(fade.isVisible())
