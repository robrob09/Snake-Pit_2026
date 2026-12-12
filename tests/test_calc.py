from dataclasses import replace
from html import escape
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from core.calc import CalcMonitor, calculate_day_lives, current_twilight_parties, select_calc_party
from core.log_parser import LogPageParser, LogPlayer
from core.parser import GamePageParser
from core.turn_timing import LogReceipt


PLAYERS = ("Лера", "Даша", "Борис", "Кармелита", "Иван", "Фёдор", "Оля")


def game_html(*lines, players=PLAYERS, game_id="101", street="Сумеречный переулок", finished=False, vip=False):
    names = ", ".join(f"<b>{escape(name)}</b>" for name in players)
    state = "завершена" if finished else "начата"
    label = ' <span class="label">VIP</span>' if vip else ""
    return f"""
      <h3>Лог партии № {game_id}<small>{street}{label} {state} 2026-11-26 16:00:00</small></h3>
      <div id="log_chat">00:00 [ОМОНОВЕЦ] Игра началась! В игре участвуют: {names}<br>
      Ход 1<br>00:02 [ОМОНОВЕЦ] Наступил день. Честные люди ищут мафию.<br>
      {'<br>'.join(lines)}</div>
    """


def game(*lines, **kwargs):
    return LogPageParser.parse(game_html(*lines, **kwargs))


def hit(target, damage, clock="00:10", actor="Даша"):
    return f"{clock} [ОМОНОВЕЦ] {actor} нанёс удар по репутации жителя города {target} −{damage}"


def jail(target, role="Честная", clock="00:59"):
    return f"{clock} [ОМОНОВЕЦ] {role} {target} имеет очень низкую репутацию в городе. Она отправляется в тюрьму."


def listed(game_id, *names, start="2026-11-26 16:00:00", street="ul3", vip=False):
    return {"id": game_id, "start": start, "ul": street, "users": [{"-1": name} for name in names], "vip": vip}


def catalogue(*parties):
    return current_twilight_parties({"r": "ok", "games": list(parties)})


class DailyLifeTests(unittest.TestCase):
    def test_verified_starting_values(self):
        for size, hp in ((6, 20), (7, 20), (8, 20), (9, 25), (10, 25), (11, 25), (12, 30), (13, 30), (21, 30), (22, 30)):
            with self.subTest(size=size):
                players = tuple(f"Игрок {i}" for i in range(size))
                self.assertEqual({row.hp for row in calculate_day_lives(game(players=players))}, {hp})

    def test_22_roster_with_four_mafia_keeps_30_and_pending_jail_is_distinct(self):
        players = (*PLAYERS, *(f"Игрок {i}" for i in range(15)))
        start = game(players=players, vip=True)
        gallery = tuple(LogPlayer(name, "boss" if i == 0 else "mafia" if i < 4 else "citizen", "alive") for i, name in enumerate(players))
        self.assertEqual(calculate_day_lives(replace(start, picture_players=gallery))[0].hp, 30)
        day_two = "01:01 [ОМОНОВЕЦ] Наступил день. Честные люди ищут мафию."
        blows = (hit("Лера", 12), hit("Лера", 17, "00:40"), "Ход 2", day_two)
        one_left = calculate_day_lives(game(*blows, players=players))[0]
        pending = calculate_day_lives(game(*blows, hit("Лера", 1, "01:12"), players=players))[0]
        confirmed = calculate_day_lives(game(*blows, hit("Лера", 1, "01:12"), jail("Лера", "Босс", "01:59"), players=players))[0]
        self.assertEqual((one_left.hp, one_left.status), (1, "alive"))
        self.assertEqual((pending.hp, pending.status, pending.role), (0, "pending_jail", ""))
        self.assertEqual((confirmed.hp, confirmed.status, confirmed.role), (None, "jailed", "boss"))

    def test_damage_carries_over_night_and_ignores_night_attacks_and_healing(self):
        log = game(
            hit("Лера", 4),
            "00:50 [ОМОНОВЕЦ] Наступила ночь. Ход мафии.",
            "00:51 [ОМОНОВЕЦ] Мафиози Фёдор наносит удар по жизни Лера −8",
            "00:52 [ОМОНОВЕЦ] Врач Иван лечит Лера от удара мафии +5",
            "Ход 2", "01:01 [ОМОНОВЕЦ] Наступил день. Честные люди ищут мафию.",
            hit("Лера", 3, "01:12"),
        )
        self.assertEqual(calculate_day_lives(log)[0].hp, 13)

    def test_overkill_and_zero_hits_do_not_produce_negative_lives(self):
        rows = calculate_day_lives(game(hit("Лера", 21), hit("Даша", 0)))
        self.assertEqual((rows[0].hp, rows[0].status), (0, "pending_jail"))
        self.assertEqual((rows[1].hp, rows[1].status), (20, "alive"))

    def test_warning_and_overlapping_day_are_not_jail_events(self):
        log = game(
            hit("Лера", 20),
            "00:12 [ОМОНОВЕЦ] Внимание! Сейчас будет следующий ход.",
            "00:13 [ОМОНОВЕЦ] Наступила ночь. Ход мафии.",
        )
        self.assertEqual(calculate_day_lives(log)[0].status, "pending_jail")

    def test_unknown_actor_can_damage_known_target_but_unknown_target_adds_no_row(self):
        log = game(hit("Лера", 3, actor="Призрак"), hit("Фантом", 4))
        rows = calculate_day_lives(log)
        self.assertEqual(len(rows), len(PLAYERS))
        self.assertEqual(rows[0].hp, 17)

    def test_player_message_with_damage_text_is_not_damage(self):
        log = game(f'<span class="chat_text">00:10 [ОМОНОВЕЦ] Даша нанёс удар по репутации жителя города Лера −9</span>')
        self.assertEqual(calculate_day_lives(log)[0].hp, 20)

    def test_role_and_status_for_each_twilight_role_and_elimination(self):
        labels = (
            ("Внебрачная дочь босса", "child"), ("Честный(-ая)", "citizen"), ("Сержант", "sergeant"),
            ("Комиссар", "commissioner"), ("Бандитка", "mafia"), ("Босс", "boss"),
            ("Врач", "doctor"), ("Маньяк(-чка)", "maniac"),
        )
        for label, role in labels:
            lines = (
                (jail("Лера", label), "jailed"),
                (f"00:31 [ОМОНОВЕЦ] {label} Лера убита мафией.", "dead"),
                (f"00:31 [ОМОНОВЕЦ] {label} Лера вышла из партии по тайм-ауту.", "timeout"),
            )
            for line, expected in lines:
                with self.subTest(role=role, status=expected):
                    row = calculate_day_lives(game(hit("Лера", 3), line))[0]
                    self.assertEqual((row.hp, row.status, row.role), (None, expected, role))

    def test_later_exit_and_duplicate_death_preserve_confirmed_state(self):
        log = game(
            "00:30 [ОМОНОВЕЦ] Бандитка Лера убита маньяком.",
            "00:30 [ОМОНОВЕЦ] Бандитка Лера убита мафией.",
            "00:31 [ОМОНОВЕЦ] Лера воспользовалась правом выйти из партии.",
        )
        row = calculate_day_lives(log)[0]
        self.assertEqual((row.hp, row.status, row.role), (None, "dead", "mafia"))

    def test_later_role_reveal_keeps_first_departure(self):
        log = game(
            "00:30 [ОМОНОВЕЦ] Лера вышла из партии по тайм-ауту.",
            "00:31 [ОМОНОВЕЦ] Босс Лера убита мафией.",
        )
        row = calculate_day_lives(log)[0]
        self.assertEqual((row.hp, row.status, row.role), (None, "timeout", "boss"))

    def test_promoted_sergeant_uses_role_at_elimination(self):
        log = game(
            "00:25 [ОМОНОВЕЦ] Сержант получает повышение. Мои поздравления, господин комиссар.",
            "00:30 [ОМОНОВЕЦ] Комиссар Лера убита мафией.",
            finished=True,
        )
        row = calculate_day_lives(replace(log, picture_players=(LogPlayer("Лера", "sergeant", "dead"),)))[0]
        self.assertEqual((row.status, row.role), ("dead", "commissioner"))

    def test_finished_pictures_can_fill_role_or_status_missing_from_events(self):
        log = game(finished=True)
        pics = (LogPlayer("Лера", "boss", "timeout"), LogPlayer("Даша", "doctor", "alive"))
        rows = calculate_day_lives(replace(log, picture_players=pics))
        self.assertEqual((rows[0].hp, rows[0].status, rows[0].role), (None, "timeout", "boss"))
        self.assertEqual((rows[1].hp, rows[1].role), (20, "doctor"))
        live = calculate_day_lives(replace(log, state="active", picture_players=pics))
        self.assertEqual(live[1].role, "")

    def test_incomplete_and_unsupported_game_show_unknown_lives(self):
        log = game(hit("Лера", 4), "00:32 [ОМОНОВЕЦ] Врач Даша убита мафией.")
        for altered in (replace(log, complete=False), replace(log, constructor=True), replace(log, players=("Лера", "Даша"))):
            with self.subTest(complete=altered.complete, constructor=altered.constructor, size=len(altered.players)):
                rows = calculate_day_lives(altered)
                self.assertIsNone(rows[0].hp)
                self.assertEqual((rows[1].status, rows[1].role), ("dead", "doctor"))

    def test_other_locations_are_filtered_even_with_damage(self):
        for code in ("ul1", "ul2", "ul4", "ul5", ""):
            with self.subTest(street=code):
                self.assertEqual(calculate_day_lives(replace(game(hit("Лера", 10)), street_code=code)), ())

    def test_self_goes_last_with_case_and_spaces_normalized(self):
        names = ("Лера", "  Публичный Паспорт", *PLAYERS[2:])
        rows = calculate_day_lives(game(players=names), "  ПУБЛИЧНЫЙ    паспорт ")
        self.assertEqual([row.name for row in rows], ["Лера", *PLAYERS[2:], "Публичный Паспорт"])


class CurrentPartyTests(unittest.TestCase):
    def test_current_games_uses_actual_street_and_vip_rules(self):
        parties = catalogue(listed(1, "Даша", street="ul4", vip=True), listed(2, "Даша", vip=True), listed(3, "Марта"))
        self.assertEqual([(row.game_id, row.vip) for row in parties], [("3", False), ("2", True)])

    def test_same_start_uses_numeric_not_string_game_id(self):
        self.assertEqual([p.game_id for p in catalogue(listed(9), listed(10))], ["10", "9"])

    def test_empty_and_broken_catalogue_responses_are_distinct(self):
        self.assertEqual(current_twilight_parties({"r": "none"}), ())
        self.assertEqual(current_twilight_parties({"r": "ok", "games": []}), ())
        for bad in (None, {"r": "fail"}, {"r": "ok"}, {"r": "ok", "games": [listed(0)]}, {"r": "ok", "games": [listed(1, 33)]}):
            with self.subTest(payload=bad), self.assertRaises(ValueError):
                current_twilight_parties(bad)

    def test_newest_current_passport_match_wins_over_newer_unrelated_party(self):
        parties = catalogue(listed(9, "Лёля", "Паспорт"), listed(11, "паспорт"), listed(12, "Старый паспорт"))
        self.assertEqual(select_calc_party(parties, "", "ПАСПОРТ"), "11")
        self.assertEqual(select_calc_party(parties, "", "Старый паспорт"), "12")
        self.assertEqual(select_calc_party(parties, "", "Другой"), "12")

    def test_own_party_overrides_roster_match_but_yields_to_manual_selection(self):
        parties = catalogue(listed(9, "Чужой"), listed(11, "Паспорт"))
        self.assertEqual(select_calc_party(parties, "9", "Паспорт"), "9")
        self.assertEqual(select_calc_party(parties, "9", "Паспорт", manual_id="11"), "11")

    def test_identity_parses_the_authorized_chat_name_and_quoted_forms(self):
        html = """<script>const myName = "Паспорт \\"А\\"";\nconst myNameId = 123;</script>"""
        self.assertEqual(GamePageParser.parse_display_name(html), 'Паспорт "А"')
        self.assertEqual(GamePageParser.parse_display_name("<script>let myName = 'Имя    с пробелом';</script>"), "Имя с пробелом")
        self.assertEqual(GamePageParser.parse_display_name("<div>var myName = 'Подмена';</div>"), "")
        self.assertEqual(GamePageParser.parse_display_name("<script>var myName = getName();</script>"), "")


class CalcMonitorTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.parties = catalogue(listed(101, "Паспорт"), listed(102, "Даша"))
        self.client.fetch_current_parties.return_value = {"ok": True, "parties": self.parties}
        self.client.fetch_display_name.return_value = {"ok": True, "nickname": "Паспорт"}
        self.client.fetch_log_state.side_effect = lambda gid: {"ok": True, "log": game(game_id=gid)}
        self.monitor = CalcMonitor(self.client)
        self.request = (1, "")

    def poll(self, seconds, *, presence=None, manual=None, final=None):
        return self.monitor.poll(self.request if manual is None else manual, presence or {}, final, seconds)

    def test_lobby_and_two_parties_prefers_passport_roster(self):
        self.assertEqual(self.poll(0).game_id, "101")
        self.client.fetch_log_state.assert_called_once_with("101")

    def test_own_fresh_monitor_snapshot_is_reused_without_duplicate_get(self):
        log = game(hit("Лера", 5), game_id="102")
        view = self.poll(0, presence={"party_id": "102", "log": log})
        self.assertEqual((view.game_id, view.players[0].hp), ("102", 15))
        self.client.fetch_log_state.assert_not_called()

    def test_own_party_not_yet_in_catalogue_has_priority(self):
        view = self.poll(0, presence={"party_id": "103", "log": game(game_id="103")})
        self.assertEqual(view.game_id, "103")
        self.client.fetch_log_state.assert_not_called()

    def test_automatic_party_selection_ignores_own_other_street(self):
        log = game(game_id="103", street="Улица Правосудия")
        self.assertEqual(self.poll(0, presence={"party_id": "103", "log": log}).game_id, "101")

    def test_catalogue_runs_once_second_and_log_runs_each_monitor_tick(self):
        for seconds in (0, 0.2, 0.4, 0.6, 0.8, 1.0):
            self.poll(seconds)
        self.assertEqual(self.client.fetch_current_parties.call_count, 2)
        self.assertEqual(self.client.fetch_log_state.call_count, 6)

    def test_reentry_and_presence_change_refresh_catalogue_immediately(self):
        self.poll(0)
        self.poll(0.2, manual=(2, ""))
        self.poll(0.4, manual=(2, ""), presence={"party_id": "102", "log": game(game_id="102")})
        self.assertEqual(self.client.fetch_current_parties.call_count, 3)

    def test_new_passport_in_lobby_reselects_by_exact_name(self):
        self.assertEqual(self.poll(0).game_id, "101")
        self.client.fetch_display_name.return_value = {"ok": True, "nickname": "Даша"}
        self.assertEqual(self.poll(1).game_id, "102")

    def test_manual_request_survives_own_party_change(self):
        for when, generation, own in ((0, 1, ""), (0.2, 1, "101"), (0.4, 2, "103")):
            view = self.poll(when, manual=(generation, "102"), presence={"party_id": own, "log": game(game_id=own or "103")})
            self.assertEqual(view.game_id, "102")
        self.assertEqual(self.poll(0.6, manual=(3, ""), presence={"party_id": "101"}).game_id, "101")

    def test_read_error_keeps_only_its_own_last_snapshot(self):
        previous = self.poll(0)
        self.client.fetch_log_state.side_effect = None
        self.client.fetch_log_state.return_value = {"ok": False, "retry_after": 2}
        stale = self.poll(0.2)
        self.assertEqual((stale.status, stale.players), ("stale", previous.players))
        switched = self.poll(0.4, manual=(2, "102"))
        self.assertEqual((switched.game_id, switched.status, switched.players), ("102", "unavailable", ()))

    def test_mismatched_log_id_cannot_show_wrong_party(self):
        self.client.fetch_log_state.side_effect = None
        self.client.fetch_log_state.return_value = {"ok": True, "log": game(game_id="190")}
        view = self.poll(0)
        self.assertEqual((view.game_id, view.players, view.status), ("101", (), "unavailable"))

    def test_cached_live_page_cannot_restore_lost_lives(self):
        self.client.fetch_log_state.side_effect = [
            {"ok": True, "log": game(hit("Лера", 8))},
            {"ok": True, "log": game(), "receipt": LogReceipt(0.2, 20, cached=True)},
            {"ok": True, "log": game(hit("Лера", 9))},
        ]
        self.assertEqual(self.poll(0).players[0].hp, 12)
        stale = self.poll(0.2)
        self.assertEqual((stale.status, stale.players[0].hp), ("stale", 12))
        self.assertEqual(self.poll(0.4).status, "stale")
        self.assertEqual(self.poll(1).players[0].hp, 11)

    def test_revised_snapshot_recalculates_and_catalogue_failure_keeps_options(self):
        self.assertEqual(self.poll(0).players[0].hp, 20)
        self.client.fetch_current_parties.return_value = {"ok": False, "retry_after": 5}
        self.client.fetch_log_state.side_effect = None
        self.client.fetch_log_state.return_value = {"ok": True, "log": game(hit("Лера", 8))}
        view = self.poll(1)
        self.assertEqual((view.players[0].hp, view.parties), (12, self.parties))
        self.assertTrue(view.catalogue_stale)

    def test_unmatched_damage_is_reported_without_creating_a_new_player(self):
        self.client.fetch_log_state.side_effect = None
        self.client.fetch_log_state.return_value = {"ok": True, "log": game(hit("Чужой ник", 8), hit("Лера", 2, actor="Чужой ник"))}
        view = self.poll(0)
        self.assertTrue(view.unmatched_damage)
        self.assertEqual(view.players[0].hp, 18)
        self.assertNotIn("Чужой ник", [row.name for row in view.players])

        self.client.fetch_log_state.return_value = {"ok": True, "log": game()}
        self.assertFalse(self.poll(0.2).unmatched_damage)

    def test_spectator_final_is_retained_and_refreshed_once(self):
        self.client.fetch_log_state.side_effect = None
        self.client.fetch_log_state.return_value = {"ok": True, "log": game(game_id="102", finished=True)}
        self.assertEqual(self.poll(0, manual=(1, "102")).status, "finished")
        self.assertEqual(self.poll(0.2, manual=(1, "102")).game_id, "102")
        self.poll(1, manual=(1, "102"))
        self.poll(2, manual=(1, "102"))
        self.assertEqual(self.client.fetch_log_state.call_count, 2)

    def test_manual_missing_log_stays_selected_and_can_be_submitted_again(self):
        self.client.fetch_log_state.side_effect = [{"ok": False, "http_status": 404}, {"ok": True, "log": game(game_id="103", finished=True)}]
        view = self.poll(0, manual=(1, "103"))
        self.assertEqual((view.game_id, view.status, view.players), ("103", "not_found", ()))
        self.assertEqual(self.poll(5, manual=(1, "103"), presence={"party_id": "102"}).status, "not_found")
        self.client.fetch_log_state.assert_called_once_with("103")
        retried = self.poll(5.2, manual=(2, "103"))
        self.assertEqual((retried.game_id, retried.status), ("103", "finished"))

    def test_wrong_street_reports_the_selected_party_without_loading_a_different_log(self):
        log = game(game_id="103", street="Улица Правосудия", finished=True)
        self.client.fetch_log_state.side_effect = None
        self.client.fetch_log_state.return_value = {"ok": True, "log": log}
        for seconds in (0, 1, 2):
            view = self.poll(seconds, manual=(1, "103"))
            self.assertEqual((view.game_id, view.status, view.players), ("103", "wrong_street", ()))
        self.client.fetch_log_state.assert_called_once_with("103")

    def test_auto_moves_off_finished_game_and_keeps_manual_result(self):
        self.client.fetch_log_state.side_effect = lambda gid: {"ok": True, "log": game(game_id=gid, finished=(gid == "101"))}
        self.assertEqual(self.poll(0).status, "finished")
        self.assertEqual(self.poll(0.2).game_id, "102")
        self.assertEqual(self.poll(0.4, manual=(2, "101")).status, "finished")

    def test_empty_catalogue_after_finish_clears_current_party_but_preserves_manual_result(self):
        self.client.fetch_current_parties.return_value = {"ok": True, "parties": ()}
        self.assertEqual(self.poll(0).status, "empty")
        final = game(finished=True)
        self.poll(0.2, presence={"party_id": "101", "log": game()})
        view = self.poll(0.4, final=final)
        self.assertEqual((view.game_id, view.status, view.players), ("", "empty", ()))
        manual = self.poll(0.5, manual=(2, "101"))
        self.assertEqual((manual.game_id, manual.status), ("101", "finished"))

    def test_current_twilight_party_wins_even_before_log_and_catalogue_include_it(self):
        presence = {"party_id": "103", "location": "Игровая площадь (Сумеречный переулок)"}
        view = self.poll(0, presence=presence)
        self.assertEqual((view.game_id, view.status, view.players), ("103", "loading", ()))
        live = self.poll(0.2, presence=dict(presence, log=game(game_id="103")))
        self.assertEqual((live.game_id, live.status), ("103", "ready"))

    def test_reentering_in_auto_cannot_restore_previous_manual_party(self):
        self.assertEqual(self.poll(0, manual=(1, "102")).game_id, "102")
        self.client.fetch_current_parties.return_value = {"ok": True, "parties": ()}
        view = self.poll(0.2, manual=(2, ""))
        self.assertEqual((view.game_id, view.players, view.status), ("", (), "empty"))

    def test_close_during_catalogue_fetch_skips_identity_and_log_requests(self):
        self.assertIsNone(self.monitor.poll(self.request, {}, None, 0, still_open=lambda: False))
        self.client.fetch_display_name.assert_not_called()
        self.client.fetch_log_state.assert_not_called()

    def test_incomplete_finish_can_be_replaced_and_later_errors_keep_the_confirmed_result(self):
        final = game(hit("Лера", 7), finished=True)
        partial = replace(final, complete=False, events=())
        self.client.fetch_log_state.side_effect = [
            {"ok": True, "log": partial}, {"ok": True, "log": final}, {"ok": False, "error_kind": "read_timeout"},
        ]
        self.assertEqual(self.poll(0, manual=(1, "101")).status, "finished_incomplete")
        full = self.poll(1, manual=(1, "101"))
        self.assertEqual((full.status, full.players[0].hp), ("finished", 13))
        stale = self.poll(2, manual=(1, "101"), presence={"stale": True})
        self.assertEqual((stale.status, stale.players[0].hp), ("finished", 13))

    def test_automatic_selection_can_retry_a_bad_catalogue_id_response(self):
        self.client.fetch_log_state.side_effect = [{"ok": False, "http_status": 404}, {"ok": True, "log": game()}]
        self.assertEqual(self.poll(0).status, "not_found")
        self.assertEqual(self.poll(1).status, "ready")
