from dataclasses import replace
from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from test_calc import PLAYERS, game, game_html, hit, jail, listed
from test_find_freeze import BOSS, DAY_2, transcript, vote_check_day
from test_log_integration import response
from test_log_parser import system

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import QAbstractAnimation, QPoint, Qt
from PyQt5.QtGui import QFont, QMouseEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QScrollArea

from core.client import MafiaClient
from core.live_log import LiveLogMonitor, LiveLogRequest, LiveLogView, LogMessage, build_live_log
from core.log_parser import LogPageParser, LogPlayer
from core.parties import current_parties
from core.workers import CalcWorker
from ui.language import Language
from ui.live_log_page import LiveLogPage
from ui.main_window import MainWindow


TWILIGHT = "Сумеречный переулок"


def players_in(log):
    return {player.name: player for player in build_live_log(log).players}


def available(*entries):
    return current_parties({"r": "ok", "games": list(entries)})


class LiveLogDataTests(unittest.TestCase):
    def test_marks_follow_street_size_and_constructor_roles(self):
        for street, size, expected in (
            ("Улица Крещения", 21, ("citizen", "mafia")),
            ("Улица Ожидания", 11, ("citizen", "mafia")),
            ("Улица Ожидания", 12, ("citizen", "mafia", "maniac")),
            (TWILIGHT, 8, ("citizen", "mafia")),
            (TWILIGHT, 9, ("citizen", "mafia", "maniac")),
            ("Улица Правосудия", 19, ("citizen", "mafia")),
            ("Улица Восходящего солнца", 9, ("citizen", "mafia", "yakuza")),
        ):
            log = game(street=street, players=tuple(f"Игрок {i}" for i in range(size)))
            self.assertEqual(build_live_log(log).mark_options, expected)
        custom = replace(game(), constructor=True, announced_roles=(("mafia", 1), ("ninja", 1)))
        self.assertEqual(build_live_log(custom).mark_options, ("citizen", "mafia", "yakuza"))

    def test_daytime_lives_across_roster_sizes_and_formats(self):
        for size in range(1, 25):
            names = tuple(f"Игрок {n}" for n in range(size))
            log = game(players=names)
            for constructor in (False, True):
                for complete in (False, True):
                    with self.subTest(size=size, constructor=constructor, complete=complete):
                        hp = None
                        if complete and not constructor and 6 <= size <= 22:
                            hp = 20 if size <= 8 else 25 if size <= 11 else 30
                        view = build_live_log(replace(log, constructor=constructor, complete=complete))
                        self.assertEqual(len(view.players), size)
                        self.assertEqual({(p.hp, p.status) for p in view.players}, {(hp, "alive")})
        for street in ("Улица Ожидания", "Улица Правосудия", "Улица Крещения", "Улица Восходящего Солнца"):
            with self.subTest(street=street):
                self.assertEqual({p.hp for p in build_live_log(game(street=street)).players}, {None})

    def test_damage_carries_across_night_and_zero_waits_for_confirmed_jail(self):
        rows = (
            hit("Лера", 3), hit("Даша", 20, "00:12", "Иван"), hit("Даша", 7, "00:13", "Иван"),
            hit("Несуществующий игрок", 5, "00:14", "Иван"),
            hit("Иван", 0, "00:15"),
            "00:30 [ОМОНОВЕЦ] Наступила ночь. Ход мафии.",
            "00:31 [ОМОНОВЕЦ] Мафиози Фёдор наносит удар по жизни Лера −8",
            "00:32 [ОМОНОВЕЦ] Врач Иван лечит Лера от удара мафии +5",
            "Ход 2", "01:01 [ОМОНОВЕЦ] Наступил день. Честные люди ищут мафию.",
            hit("Лера", 4, "01:15", "Ник вне состава"),
        )
        log = game(*rows)
        current = players_in(log)
        self.assertEqual((current["Лера"].hp, current["Лера"].status), (13, "alive"))
        self.assertEqual((current["Даша"].hp, current["Даша"].status), (0, "pending_jail"))
        self.assertEqual(current["Иван"].hp, 20)
        self.assertNotIn("Несуществующий игрок", current)
        self.assertTrue(build_live_log(log).unmatched_damage)
        jailed = players_in(game(*rows, jail("Даша", "Бандитка", "01:20")))["Даша"]
        self.assertEqual((jailed.hp, jailed.status, jailed.role), (None, "jailed", "mafia"))

    def test_all_departure_states_first_departure_roles_and_picture_fallback(self):
        rows = (
            "00:31 [ОМОНОВЕЦ] Врач Лера убита мафией.",
            "00:32 [ОМОНОВЕЦ] Лера воспользовалась правом выйти из партии.",
            "00:33 [ОМОНОВЕЦ] Честная Даша вышла из партии по тайм-ауту.",
            "00:34 [ОМОНОВЕЦ] Честный Борис воспользовался правом выйти из партии.",
            "00:35 [ОМОНОВЕЦ] ОМОНОВЕЦ сам отправил Врач Кармелита в тюрьму.",
            hit("Иван", 21, "00:36"),
        )
        gallery = (LogPlayer("Фёдор", "boss", "alive"), LogPlayer("ОЛЯ", "maniac", "dead"),
                   LogPlayer("Гость", "doctor", "jailed"))
        for street in (TWILIGHT, "Улица Ожидания"):
            log = replace(game(*rows, street=street), picture_players=gallery)
            current = players_in(log)
            expected = {
                "Лера": ("dead", "doctor"), "Даша": ("timeout", "citizen"), "Борис": ("left", "citizen"),
                "Кармелита": ("jailed", "doctor"), "Фёдор": ("alive", ""),
                "Оля": ("dead", "maniac"), "Гость": ("jailed", "doctor"),
            }
            self.assertEqual({name: (current[name].status, current[name].role) for name in expected}, expected)
            self.assertTrue(all(current[name].hp is None for name in expected if name != "Фёдор"))
            self.assertEqual(current["Иван"].status, "pending_jail" if street == TWILIGHT else "alive")
            finished = players_in(replace(log, state="finished"))
            self.assertEqual(finished["Фёдор"].role, "boss")
            self.assertEqual(finished["Иван"].status, "alive")

    def test_messages_keep_source_order_duplicates_unicode_and_visibility(self):
        tail = (
            "Ход № 2.", "00:03 [Лера] Всем&nbsp;привет &lt;img src=x&gt; 🐍",
            "00:03 [Лера] Всем&nbsp;привет &lt;img src=x&gt; 🐍",
            "00:03 [Борис] to[Лера] <img alt=':)' src='/smile'>",
            "00:04 [Кармелита] phone[Фёдор] whisper[Даша] private[Иван] &amp;",
            "00:06 [ОМОНОВЕЦ] Комиссар Иван проверил жителя Фёдор.",
            "00:05 [ОМОНОВЕЦ] Врач Фёдор лечит Иван от удара мафии +4.",
            "00:07 [ОМОНОВЕЦ] Наступил день.",
        )
        active = build_live_log(game(*tail))
        expected = (
            LogMessage("", "turn", "Ход № 2.", value=2),
            LogMessage("00:03", "chat", "Всем привет <img src=x> 🐍", "Лера"),
            LogMessage("00:03", "chat", "Всем привет <img src=x> 🐍", "Лера"),
            LogMessage("00:03", "chat", "to[Лера] :)", "Борис"),
            LogMessage("00:04", "private_chat", "phone[Фёдор] whisper[Даша] private[Иван] &", "Кармелита"),
            LogMessage("00:07", "phase", "Наступил день."),
        )
        self.assertEqual(active.messages[-6:], expected)
        archive = build_live_log(game(*tail, finished=True))
        self.assertEqual([m.kind for m in archive.messages[-3:]], ["check", "heal", "phase"])
        self.assertEqual([m.clock for m in archive.messages[-3:]], ["00:06", "00:05", "00:07"])
        self.assertEqual(archive.messages[-2].value, 4)

    def test_current_freeze_evidence_and_historical_departure(self):
        for close, majority, expected in (
            ("00:40", False, ("Вера", "confirmed", "alive")),
            ("00:40", True, ("Анна", "possible", "dead")),
            ("02:13", False, ("Анна", "confirmed", "dead")),
        ):
            log = transcript(vote_check_day(close=close, majority=majority), street=TWILIGHT)
            with self.subTest(close=close, majority=majority):
                player = players_in(log)[expected[0]]
                self.assertEqual((player.name, player.freeze, player.status), expected)
                self.assertTrue(build_live_log(log).show_freeze_option)
        rows = [BOSS, system("58:48", "Босс Борис морозит Вера."), system("58:49", "Ход мафии."), *DAY_2]
        log = transcript(rows, street=TWILIGHT, roles="босс, мафия")
        self.assertEqual(players_in(log)["Вера"].freeze, "possible")
        self.assertNotIn("freeze", {message.kind for message in build_live_log(log).messages})
        no_boss = transcript([], street=TWILIGHT, roles="мафия, комиссар")
        self.assertFalse(build_live_log(no_boss).show_freeze_option)
        self.assertEqual({player.freeze for player in build_live_log(no_boss).players}, {"clear"})


class LiveLogMonitorTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.catalogue = available(listed(101, street="ul4"), listed(99))
        self.client.fetch_current_parties.side_effect = lambda: {"ok": True, "all_parties": self.catalogue}
        self.client.fetch_display_name.return_value = {"ok": True, "nickname": "Наблюдатель"}
        self.monitor = LiveLogMonitor(self.client)
        self.request = LiveLogRequest(1)

    def poll(self, now, *, finals=None, request=None, presence=None, recent_own_id=""):
        return self.monitor.poll(request or self.request, presence or {}, recent_own_id, finals or {}, now,
                                 still_open=lambda: True)

    def test_auto_follows_newest_personal_start_even_while_another_party_is_open(self):
        self.client.fetch_log_state.side_effect = lambda game_id: {"ok": True, "log": game(game_id=game_id)}
        self.client.fetch_display_name.return_value = {"ok": True, "nickname": "  МоЙ   ник  "}
        self.assertEqual(self.poll(0).game_id, "101")
        older = listed(102, "мой ник", street="ul4", start="2026-11-26 16:01:00")
        other = listed(104, "Другой", start="2026-11-26 16:04:00")
        self.catalogue = available(listed(101), older, other)
        self.assertEqual(self.poll(1).game_id, "102")
        # The authenticated game can still point at the first street.
        presence = {"party_id": "102", "nickname": "МОЙ НИК"}
        self.catalogue = available(older, other, listed(99, "Мой ник", start="2026-11-26 16:03:00"))
        self.assertEqual(self.poll(2, presence=presence).game_id, "99")
        self.assertEqual(self.poll(3, presence=presence).game_id, "99")
        finals = {"99": (game(game_id="99", finished=True), None)}
        self.assertEqual(self.poll(4, presence=presence, finals=finals).game_id, "102")
        self.assertEqual(self.poll(5, presence=presence).game_id, "102")

    def test_auto_uses_last_own_match_even_if_identity_is_temporarily_unavailable(self):
        self.client.fetch_display_name.return_value = {"ok": False, "retry_after": 6}
        self.client.fetch_log_state.side_effect = lambda game_id: {"ok": True, "log": game(game_id=game_id)}
        self.assertEqual(self.poll(0, recent_own_id="99").game_id, "99")
        self.catalogue = available(listed(101), listed(99), listed(202, "Паспорт"))
        self.client.fetch_display_name.return_value = {"ok": True, "nickname": "паспорт"}
        self.assertEqual(self.poll(1, recent_own_id="99").game_id, "99")
        self.assertEqual(self.poll(6, recent_own_id="99").game_id, "202")

    def test_manual_selection_stays_pinned_until_auto_resumes_with_own_game(self):
        self.client.fetch_log_state.side_effect = lambda game_id: {"ok": True, "log": game(game_id=game_id)}
        self.request = LiveLogRequest(1, "101")
        presence = {"party_id": "99", "nickname": "Паспорт"}
        self.assertEqual(self.poll(0, presence=presence).game_id, "101")
        self.assertEqual(self.poll(1, presence=presence, request=LiveLogRequest(2)).game_id, "99")
        self.client.fetch_display_name.assert_not_called()

    def test_worker_switches_immediately_on_join_before_catalogue_or_archive_update(self):
        self.client.fetch_log_state.side_effect = lambda game_id: {"ok": True, "log": game(game_id=game_id)}
        worker = CalcWorker(self.client, self.client)
        published = []
        worker.view_changed.connect(lambda window, generation, view: published.append((window, view.game_id)))
        worker.set_request(0, self.request)
        worker.set_request(1, LiveLogRequest(1, "101"))
        worker._poll(0)
        worker.update_game_state({"party_id": "202"})
        worker._poll(0.1)
        worker.update_game_state({"party_id": "303"})
        worker._poll(0.2)
        self.assertEqual(published, [(0, "101"), (1, "101"), (0, "202"), (0, "303")])

    def test_automatic_selection_stays_on_current_until_final_archive_and_wait(self):
        initial = game(street="Улица Правосудия")
        finalizing = game("00:11 [ОМОНОВЕЦ] Игра окончена. Мафия победила.")
        final = game("00:11 [ОМОНОВЕЦ] Игра окончена. Мафия победила.", finished=True)
        self.client.fetch_log_state.side_effect = lambda game_id: {"ok": True, "log": {
            "101": self.source, "102": game(game_id="102"),
        }[game_id]}
        self.source = initial
        self.assertEqual(self.poll(0).game_id, "101")
        self.catalogue = available(listed(102), listed(101, street="ul4"))
        self.assertEqual(self.poll(1).game_id, "101")
        self.catalogue = available(listed(102))
        self.source = finalizing
        self.assertEqual(self.poll(2).status, "finalizing")
        self.assertEqual(self.poll(8).game_id, "101")
        reads = self.client.fetch_log_state.call_count
        self.assertEqual(self.poll(9, finals={"101": (final, None)}).status, "ready")
        self.assertTrue(self.poll(11.9).log.is_over)
        self.assertEqual(self.client.fetch_log_state.call_count, reads)
        self.assertEqual(self.poll(12).game_id, "102")

    def test_manual_match_survives_end_missing_and_retry_then_resumes_auto(self):
        self.request = LiveLogRequest(1, "4040")
        self.client.fetch_log_state.return_value = {"ok": False, "http_status": 404}
        self.assertEqual(self.poll(0).status, "not_found")
        self.poll(5)
        self.client.fetch_log_state.assert_called_once_with("4040")
        self.client.fetch_log_state.return_value = {"ok": True, "log": game(game_id="4040", finished=True)}
        self.assertEqual(self.poll(6).status, "ready")
        self.assertEqual(self.poll(200).game_id, "4040")
        self.assertEqual(self.client.fetch_log_state.call_count, 2)
        self.client.fetch_log_state.return_value = {"ok": True, "log": game(street="Улица Правосудия")}
        self.assertEqual(self.poll(201, request=LiveLogRequest(2)).game_id, "101")

    def test_cached_truncated_and_unavailable_reads_keep_messages_and_hp(self):
        before = game(hit("Даша", 12), "00:15 [Лера] Свежее сообщение")
        cached = game()
        changed = game(hit("Даша", 12), "00:15 [Лера] Свежее сообщение", hit("Даша", 3, "00:19"))
        self.client.fetch_log_state.side_effect = (
            {"ok": True, "log": before},
            {"ok": True, "log": cached, "receipt": Mock(cached=True)},
            {"ok": True, "log": replace(cached, complete=False)},
            {"ok": False, "http_status": 503, "retry_after": 6},
            {"ok": True, "log": changed},
        )
        active = self.poll(0)
        self.assertEqual(active.log.players[1].hp, 8)
        for now in (1, 3, 4, 5):
            with self.subTest(now=now):
                view = self.poll(now)
                self.assertIs(view.log, active.log)
                self.assertEqual(view.status, "stale")
        self.assertEqual(self.poll(11).log.players[1].hp, 5)

    def test_catalogue_tolerates_invalid_rows_and_empty_state_allows_archive(self):
        catalogue = available(None, listed(15, start="wrong date"), listed("101", street="ul4"))
        self.assertEqual([party.game_id for party in catalogue], ["101"])
        self.catalogue = ()
        self.assertEqual(self.poll(0), LiveLogView(()))
        self.client.fetch_log_state.assert_not_called()
        self.client.fetch_log_state.return_value = {"ok": True, "log": game(game_id="4080", finished=True)}
        self.assertTrue(self.poll(0.1, request=LiveLogRequest(2, "4080")).log.is_over)

    def test_client_rejects_stale_same_second_private_message_and_departure(self):
        client = MafiaClient()
        self.addCleanup(client.close)
        client.log_session.get = Mock()
        latest = (hit("Лера", 4), "00:30 [Даша] private[Лера] Свежая реплика",
                  "00:30 [ОМОНОВЕЦ] Врач Лера убита мафией.")
        older = (hit("Лера", 4), "00:30 [Даша] private[Лера] Старая реплика",
                 "00:30 [Лера] Старая реплика")
        appended = (*latest, "00:30 [Даша] private[Лера] Ещё реплика")
        client.log_session.get.side_effect = [response(200, game_html(*rows)) for rows in (latest, older, appended)]
        self.assertTrue(client.fetch_log_state("101")["ok"])
        self.assertEqual(client.fetch_log_state("101")["error_kind"], "older_log")
        self.assertTrue(client.fetch_log_state("101")["ok"])

    def test_worker_discards_a_delayed_response_from_the_previous_selection(self):
        worker = CalcWorker(self.client, self.client)
        published = []
        worker.view_changed.connect(lambda window, generation, view: published.append((window, generation, view.game_id)))
        worker.set_request(0, LiveLogRequest(1, "101"))

        def fetch(game_id):
            if game_id == "101":
                worker.set_request(0, LiveLogRequest(2, "102"))
            return {"ok": True, "log": game(game_id=game_id)}

        self.client.fetch_log_state.side_effect = fetch
        worker._poll(0)
        self.assertEqual(published, [])
        worker._poll(1)
        self.assertEqual(published, [(0, 2, "102")])


class LiveLogUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.page = LiveLogPage(Language("ru"))
        self.page.resize(960, 680)
        self.page.show()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)

    def show(self, log):
        self.page.present(LiveLogView((), log.game_id, build_live_log(log), "ready"))
        self.app.processEvents()

    def test_renders_time_speaker_targets_and_amounts_as_literal_formatted_text(self):
        log = game(hit("Лера", 7), "00:15 [Даша] to[Лера] phone[Иван] &lt;b&gt;текст&lt;/b&gt; 🐍")
        self.show(log)
        document = self.page.transcript.document()
        self.assertIn("00:10\tДаша нанёс удар по репутации жителя города Лера −7", document.toPlainText())
        self.assertIn("00:15\tДаша to[Лера] phone[Иван] <b>текст</b> 🐍", document.toPlainText())

        def emphasized(block):
            parts = []
            fragments = block.begin()
            while not fragments.atEnd():
                fragment = fragments.fragment()
                if fragment.charFormat().fontWeight() >= QFont.DemiBold:
                    parts.append(fragment.text().strip())
                fragments += 1
            return parts

        self.assertEqual(emphasized(document.lastBlock().previous()), ["Даша", "Лера", "−7"])
        self.assertEqual(emphasized(document.lastBlock()), ["Даша", "Лера", "Иван"])

    def test_only_important_reacts_to_later_messages_and_restores_every_row(self):
        rows = ("01:00 [Даша] привет", "01:01 [Лера] я комиссар", "01:02 [Фёдор] я в морозе")
        self.show(game(*rows))
        check = self.page.important_only
        self.assertFalse(check.isChecked())
        original = self.page.transcript.toPlainText()
        self.assertIn("привет", original)
        check.click()
        self.assertNotIn("привет", self.page.transcript.toPlainText())
        self.assertIn("я комиссар", self.page.transcript.toPlainText())
        self.assertIn("я в морозе", self.page.transcript.toPlainText())
        self.show(game(*rows, "01:03 [Иван] привет", "01:04 [Лера] проверка Борис маф"))
        self.assertIn("проверка Борис маф", self.page.transcript.toPlainText())
        self.assertNotIn("привет", self.page.transcript.toPlainText())
        check.click()
        self.assertTrue(self.page.transcript.toPlainText().startswith(original))
        self.assertEqual(self.page.transcript.toPlainText().count("привет"), 2)
        check.click()
        self.show(game("01:00 [Иван] привет", game_id="102"))
        self.assertTrue(self.page.transcript.document().isEmpty())
        check.click()
        self.assertIn("Иван", self.page.transcript.toPlainText())

    def test_roster_display_options_and_status_changes_do_not_touch_feed(self):
        names = ("Лёд", "Тихий Лис", *PLAYERS[2:])
        rows = (hit("Лёд", 20, actor="Тихий Лис"), "00:21 [Тихий Лис] Всем привет")
        self.show(game(*rows, players=names))
        stream = self.page.transcript.toPlainText()
        player = self.page._player_rows["Лёд"]
        self.assertIn("♥ 0", player.meta_label.full_text)
        self.assertIn("Ожидает посадки", player.meta_label.full_text)
        self.assertFalse(hasattr(self.page, "filter"))
        self.assertTrue(all(row.isVisible() for row in self.page._player_rows.values()))
        self.assertTrue(self.page.show_lives.isVisible())
        self.assertEqual(self.page.show_freeze.isVisible(), bool(self.page._view.log.show_freeze_option))
        self.page.show_lives.setChecked(False)
        self.assertNotIn("♥", player.meta_label.full_text)
        self.page.show_lives.setChecked(True)
        self.assertEqual(self.page.transcript.toPlainText(), stream)
        self.show(game(*rows, jail("Лёд", "Врач"), players=names))
        self.assertEqual(player.meta_label.full_text, "В тюрьме")
        self.assertIn("Врач", player.extra_label.full_text)
        self.assertNotIn("♥", player.meta_label.full_text)
        self.page.roster_toggle.click()
        self.assertFalse(self.page.show_lives.isVisible())
        self.assertFalse(self.page.show_freeze.isVisible())
        self.assertTrue(self.page.transcript.isVisible())
        self.page.roster_toggle.click()
        self.assertTrue(self.page.show_lives.isVisible())
        self.assertEqual(self.page.show_freeze.isVisible(), bool(self.page._view.log.show_freeze_option))
        self.show(game(game_id="102", street="Улица Ожидания"))
        self.assertFalse(self.page.show_lives.isVisible())
        self.assertNotIn("Всем привет", self.page.transcript.toPlainText())

    def test_current_and_departed_freeze_badges_can_be_hidden(self):
        log = transcript(vote_check_day(), street=TWILIGHT)
        self.show(log)
        candidate = self.page._player_rows["Вера"]
        self.assertEqual(candidate.freeze_label.text(), "В морозе")
        self.assertIn("background: #ffffff;", candidate.styleSheet())
        self.page.show_freeze.setChecked(False)
        self.assertTrue(candidate.freeze_badge.isHidden())
        self.assertIn("background: #ffffff;", candidate.styleSheet())
        self.show(transcript(vote_check_day(close="02:13"), street=TWILIGHT))
        candidate = self.page._player_rows["Анна"]
        self.page.show_freeze.setChecked(True)
        self.assertIn("Был в морозе", candidate.freeze_label.text())
        self.assertIn("Погиб", candidate.meta_label.full_text)

    def test_personal_marks_are_party_specific_persistent_and_do_not_override_revealed_roles(self):
        from core.player_marks import PlayerMarks
        from core.settings_store import SettingsStore

        with TemporaryDirectory() as folder:
            store = SettingsStore(str(Path(folder) / "settings.json"))
            marks = PlayerMarks(store)
            page = LiveLogPage(self.page.language, marks)
            other = LiveLogPage(self.page.language, marks)
            self.addCleanup(page.close)
            self.addCleanup(other.close)
            log = replace(game(players=PLAYERS), constructor=True,
                          announced_roles=(("mafia", 1), ("maniac", 1), ("ninja", 1)))
            view = LiveLogView((), log.game_id, build_live_log(log), "ready")
            page.present(view)
            other.present(view)
            card = page._player_rows[PLAYERS[0]]
            self.assertEqual(card.role_button.text(), "?")
            self.assertIn("background: #ffffff;", card.styleSheet())
            for key, color in (("citizen", "#deebfd"), ("maniac", "#efe2fa"), ("yakuza", "#fff0c8")):
                card.actions[key].trigger()
                self.assertEqual(card.property("faction"), key)
                self.assertIn(f"background: {color};", card.styleSheet())
            card.actions["mafia"].trigger()
            self.assertEqual(card.role_button.text(), "Маф")
            self.assertIn("background: #fae1e3;", card.styleSheet())
            self.assertIn("Метка: Маф", card.extra_label.full_text)
            self.assertEqual(other._player_rows[PLAYERS[0]].role_button.text(), "Маф")
            self.assertEqual(PlayerMarks(store).for_party(log.game_id)[PLAYERS[0].casefold()], "mafia")

            revealed = game(jail(PLAYERS[0], "Врач"), players=PLAYERS)
            page.present(LiveLogView((), revealed.game_id, build_live_log(revealed), "ready"))
            card = page._player_rows[PLAYERS[0]]
            self.assertEqual(card.role_button.text(), "Врач")
            self.assertIn("Врач · Метка: Маф", card.extra_label.full_text)
            self.assertIn("В тюрьме", card.meta_label.full_text)
            self.assertEqual(card.property("faction"), "citizen")
            self.assertTrue(card.property("departed"))
            self.assertIn("background: #c2d4eb;", card.styleSheet())
            self.assertNotEqual(card.styleSheet(), page._player_rows[PLAYERS[1]].styleSheet())

            another = game(game_id="102", players=PLAYERS)
            page.present(LiveLogView((), another.game_id, build_live_log(another), "ready"))
            self.assertEqual(page._player_rows[PLAYERS[0]].role_button.text(), "?")
            page.present(view)
            card = page._player_rows[PLAYERS[0]]
            self.assertEqual(card.role_button.text(), "Маф")
            card.actions[""].trigger()
            self.assertEqual(card.role_button.text(), "?")
            self.assertNotIn(PLAYERS[0].casefold(), PlayerMarks(store).for_party(log.game_id))

    def test_roster_reflows_above_feed_in_its_scroll_area(self):
        names = tuple(f"Игрок {index}" for index in range(22))
        self.show(game("00:20 [Игрок 1] Привет", players=names))
        for width, minimum_columns in ((420, 2), (960, 4)):
            self.page.resize(width, 720)
            for _ in range(5):
                self.app.processEvents()
            self.assertGreaterEqual(self.page.players_widget.columns, minimum_columns)
            self.assertIs(self.page.roster.findChild(QScrollArea), self.page.roster_scroll)
            self.assertEqual(len([card for card in self.page._player_rows.values() if card.isVisible()]), 22)
            card = self.page._player_rows[names[0]]
            self.assertLessEqual(card.role_button.geometry().left(), 2)
            self.assertGreaterEqual(card.role_button.height(), card.height() - 4)
            self.assertLess(self.page.roster.mapTo(self.page.page_scroll.widget(), QPoint()).y(),
                            self.page.feed.mapTo(self.page.page_scroll.widget(), QPoint()).y())

    def test_splitter_resizes_panels_and_roster_scrolls_without_recreating_cards(self):
        names = tuple(f"Игрок {index}" for index in range(22))
        self.show(game("00:20 [Игрок 1] Привет", players=names))
        for width, height in ((420, 400), (520, 600), (960, 720), (1280, 900)):
            with self.subTest(size=(width, height)):
                self.page.resize(width, height)
                for _ in range(5):
                    self.app.processEvents()
                splitter = self.page.splitter
                cards = tuple(self.page._player_rows.values())
                total = sum(splitter.sizes())
                # On wide displays all 22 players can fit in a quarter of the
                # splitter. Exercise overflow at the smallest open roster size.
                splitter.setSizes([1, total])
                self.app.processEvents()
                small = splitter.sizes()
                self.assertGreater(self.page.roster_scroll.verticalScrollBar().maximum(), 0)
                splitter.setSizes([total * 3 // 4, total - total * 3 // 4])
                self.app.processEvents()
                large = splitter.sizes()
                self.assertGreater(large[0], small[0])
                self.assertLess(large[1], small[1])
                self.assertEqual(cards, tuple(self.page._player_rows.values()))
                self.assertGreaterEqual(self.page.transcript.height(), 44)
                self.page.roster_toggle.click()
                self.app.processEvents()
                self.assertTrue(self.page.roster_scroll.isHidden())
                self.page.roster_toggle.click()
                self.app.processEvents()
                self.assertFalse(self.page.roster_scroll.isHidden())

    def test_dragging_the_handle_changes_available_space(self):
        names = tuple(f"Игрок {index}" for index in range(22))
        self.show(game("00:20 [Игрок 1] Привет", players=names))
        for _ in range(5):
            self.app.processEvents()
        splitter = self.page.splitter
        handle = splitter.handle(1)
        before = splitter.sizes()
        start = handle.rect().center()
        QTest.mousePress(handle, Qt.LeftButton, pos=start)
        target = handle.mapToGlobal(start) + QPoint(0, 40)
        move = QMouseEvent(QMouseEvent.MouseMove, handle.mapFromGlobal(target), target,
                           Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(handle, move)
        release = QMouseEvent(QMouseEvent.MouseButtonRelease, handle.mapFromGlobal(target), target,
                              Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        QApplication.sendEvent(handle, release)
        self.app.processEvents()
        self.assertGreater(splitter.sizes()[0], before[0])
        self.assertLess(splitter.sizes()[1], before[1])

    def test_departed_cards_move_to_the_end_without_recreating_them(self):
        self.page.resize(520, 720)
        original = build_live_log(game())
        view = LiveLogView((), "101", original, "ready")
        self.page.present(view)
        self.app.processEvents()
        grid = self.page.players_widget
        cards = tuple(grid.cards)
        start = cards[0].pos()
        updated = replace(original, players=tuple(
            replace(player, status="jailed" if index == 0 else "pending_jail", hp=None if index == 0 else 0)
            if index < 2 else player for index, player in enumerate(original.players)
        ))
        self.page.present(replace(view, log=updated))
        self.app.processEvents()
        self.assertEqual(grid.cards, [*cards[1:], cards[0]])
        self.assertEqual(grid._movement.state(), QAbstractAnimation.Running)
        self.assertEqual(cards[0].pos(), start)
        grid._movement.setCurrentTime(grid.MOVE_DURATION_MS // 2)
        middle = cards[0].pos()
        grid._movement.setCurrentTime(grid.MOVE_DURATION_MS)
        end = cards[0].pos()
        self.assertLess(start.y(), middle.y())
        self.assertLess(middle.y(), end.y())
        updated = replace(updated, players=tuple(
            replace(player, status="dead" if index == 1 else "timeout", hp=None) if index in (1, 2) else player
            for index, player in enumerate(updated.players)
        ))
        self.page.present(replace(view, log=updated))
        self.app.processEvents()
        grid._movement.setCurrentTime(grid.MOVE_DURATION_MS)
        self.assertEqual(grid.cards, [*cards[3:], *cards[:3]])
        self.assertEqual(grid._movement.state(), QAbstractAnimation.Stopped)
        self.page.present(replace(view, log=updated))
        self.app.processEvents()
        self.assertEqual(grid._movement.state(), QAbstractAnimation.Stopped)
        self.assertEqual(grid.grid.count(), len(cards))
        self.assertEqual(grid.cards, [*cards[3:], *cards[:3]])

    def test_only_live_log_uses_player_marks(self):
        from core.calc import CalcView, calculate_day_lives
        from core.player_marks import PlayerMarks
        from ui.calc_page import CalcPage, PLAYER_ROLE

        marks = PlayerMarks()
        log_page = LiveLogPage(self.page.language, marks)
        calc = CalcPage(self.page.language)
        self.addCleanup(log_page.close)
        self.addCleanup(calc.close)
        log = game()
        log_page.present(LiveLogView((), log.game_id, build_live_log(log), "ready"))
        calc.present(CalcView((), log.game_id, calculate_day_lives(log), "ready",
                              mark_options=build_live_log(log).mark_options))
        index = calc.model.index(0, 0)
        log_page._player_rows[PLAYERS[0]].actions["citizen"].trigger()
        self.assertEqual(log_page._player_rows[PLAYERS[0]].role_button.text(), "Мир")
        self.assertEqual(index.data(PLAYER_ROLE), "")
        self.assertIsNone(index.data(Qt.BackgroundRole))
        self.assertFalse(hasattr(calc, "mark_menu"))

    def test_unread_count_tracks_corrected_important_rows(self):
        rows = [f"00:15 [Даша] я комиссар {i}" for i in range(80)]
        log = game(*rows)
        original = build_live_log(log)
        messages = tuple(replace(row, important=True) for row in original.messages)
        self.page.important_only.setChecked(True)

        def display(rows):
            view = replace(original, messages=rows)
            self.page.present(LiveLogView((), log.game_id, view, "ready"))
            self.app.processEvents()

        display(messages[:-1])
        self.page.transcript.verticalScrollBar().setValue(90)
        display(messages)
        self.assertEqual(self.page._unread, 1)
        display((*messages[:-1], replace(messages[-1], important=False)))
        self.assertTrue(self.page.jump.isHidden())
        self.assertEqual(self.page.transcript.verticalScrollBar().value(), 90)

    def test_follows_live_messages_preserves_history_position_and_opens_archive_at_end(self):
        lines = [f"00:15 [Даша] Реплика {index}" for index in range(240)]
        self.show(game(*lines[:180]))
        bar = self.page.transcript.verticalScrollBar()
        self.assertGreater(bar.maximum(), 400)
        self.assertEqual(bar.value(), bar.maximum())
        bar.setValue(92)
        with patch.object(self.page.transcript, "_insert_message", wraps=self.page.transcript._insert_message) as write:
            self.show(game(*lines[:181]))
            self.assertEqual(write.call_count, 1)
        self.assertEqual(bar.value(), 92)
        self.assertEqual(self.page.jump.text(), "К новым сообщениям (1)")
        self.page.jump.click()
        self.assertTrue(self.page.jump.isHidden())
        self.assertEqual(bar.value(), bar.maximum())
        self.show(game(*lines, game_id="102", finished=True))
        self.assertEqual(bar.value(), bar.maximum())
        self.assertTrue(self.page.jump.isHidden())

    def test_party_context_and_statuses_retranslate_without_reloading_messages(self):
        log = game("00:20 [Лера] Всем привет", finished=True)
        self.show(log)
        self.assertEqual(self.page.street.text(), "Сумеречный переулок")
        self.assertEqual(self.page.party_state.text(), "Завершена")
        transcript_text = self.page.transcript.toPlainText()
        self.page.language.select("en")
        self.assertEqual(self.page.street.text(), "Twilight Alley")
        self.assertEqual(self.page.party_state.text(), "Finished")
        self.assertEqual(self.page.transcript.toPlainText(), transcript_text)

    def test_selection_validation_and_compact_layout(self):
        control = self.page.party_controls
        selected = []
        self.page.party_selected.connect(selected.append)
        for value in ("102", " № 102 ", "https://mafiaonline.ru/log/102/", "https://www.mafiaonline.ru/log/102"):
            control.field.setText(value)
            QTest.keyClick(control.field, Qt.Key_Return)
        self.assertEqual(selected, ["102"] * 4)
        for invalid in ("0", "01", "11223344556677889900", "https://mafiaonline.ru/other/102",
                        "https://example.test/log/102", "https://mafiaonline.ru/log/102?party=4"):
            control.field.setText(invalid)
            QTest.keyClick(control.field, Qt.Key_Return)
            self.assertTrue(self.page.input_status.isVisible())
        self.assertEqual(selected, ["102"] * 4)
        control.field.clear()
        self.show(game(hit("Лера", 3)))
        for width, height in ((420, 300), (490, 520), (980, 720), (1280, 900)):
            with self.subTest(size=(width, height)):
                self.page.resize(width, height)
                self.app.processEvents()
                self.assertEqual((self.page.width(), self.page.height()), (width, height))
                for widget in (self.page.feed, self.page.transcript, self.page.roster, control.field):
                    self.page.page_scroll.ensureWidgetVisible(widget, 0, 0)
                    self.app.processEvents()
                    rect = widget.rect().translated(widget.mapTo(self.page, QPoint()))
                    self.assertGreaterEqual(rect.left(), 0, rect)
                    self.assertLessEqual(rect.right(), self.page.rect().right(), rect)
                    self.assertTrue(self.page.rect().intersects(rect), rect)

    def test_main_window_mode_worker_navigation_help_and_auth_controls(self):
        with TemporaryDirectory() as folder, patch(
                "core.paths.QStandardPaths.writableLocation", return_value=str(Path(folder))):
            window = MainWindow()
            window.show()
            self.app.processEvents()
            checkbox = window.auth_page.save_checkbox
            checkbox.setFocus()
            QTest.keyClick(checkbox, Qt.Key_Space)
            self.assertTrue(checkbox.isChecked())
            self.app.processEvents()
            rectangle = checkbox.geometry()
            QTest.mouseMove(checkbox, checkbox.rect().center())
            self.app.processEvents()
            steady = checkbox.grab().toImage()
            QTest.qWait(120)
            self.assertEqual(checkbox.grab().toImage(), steady)
            self.assertEqual(checkbox.geometry(), rectangle)
            self.assertTrue(window.help_menu.actions()[1].isSeparator())
            self.assertIn("QMenu#helpMenu::separator { height: 6px; background: transparent; }", window.styleSheet())
            window._set_session_shell(True)
            window.mode_picker_page.buttons["livelog"].click()
            self.assertIs(window.stack.currentWidget(), window.live_log_page)
            window.on_open_user_guide()
            self.assertEqual(window.help_dialog.mode_combo.currentData(), "livelog")
            account = window.client
            public = Mock()
            public.fetch_current_parties.return_value = {"ok": True, "all_parties": available(listed(101), listed(202))}
            public.fetch_log_state.side_effect = lambda game_id: {
                "ok": True, "log": game(hit("Лера", 3), game_id=game_id),
            }
            worker = window.calc_worker = CalcWorker(account, public)
            worker.view_changed.connect(window._publish_calc_state)
            window.live_log_page.party_selected.emit("101")
            second = window._open_mode_window()
            second.live_log_action.trigger()
            second.live_log_page.party_selected.emit("202")
            worker._poll(0)
            self.assertEqual([item.live_log_page.party_id for item in (window, second)], ["101", "202"])
            self.assertEqual(window.live_log_page._view.log.players[0].hp, 17)
            public.fetch_log_state.reset_mock()
            second.live_log_page.party_selected.emit("101")
            worker._poll(1)
            public.fetch_log_state.assert_called_once_with("101")
            # Resume automatic selection in one window while the other stays pinned.
            worker.update_game_state({"party_id": "202", "nickname": "Паспорт"})
            picker = second.live_log_page.party_controls.picker
            picker.activated[int].emit(picker.findData(""))
            worker._poll(1.1)
            self.assertEqual(picker.currentData(), "")
            self.assertEqual([item.live_log_page.party_id for item in (window, second)], ["101", "202"])
            public.fetch_current_parties.return_value["all_parties"] = available(
                listed(202), listed(99, "Паспорт", start="2026-11-26 16:01:00"), listed(101),
            )
            worker._poll(2.1)
            self.assertEqual(picker.currentData(), "")
            self.assertEqual([item.live_log_page.party_id for item in (window, second)], ["101", "99"])
            window.calc_action.trigger()
            self.assertEqual(window.calc_page.party_id, "101")
            window.live_log_action.trigger()
            self.assertEqual(window.live_log_page.party_id, "")
            self.assertFalse(hasattr(window.live_log_page, "filter"))
            window.live_log_page.party_selected.emit("101")
            worker._poll(3)
            window.find_freeze_action.trigger()
            self.assertEqual(window.find_freeze_page.party_id, "101")
            self.assertEqual(second.app_mode, "livelog")
            window.close()
            for _ in range(12):
                if not window.isVisible():
                    break
                QTest.qWait(20)
            self.assertFalse(window.isVisible())
