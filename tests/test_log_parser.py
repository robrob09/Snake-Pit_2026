from html import escape
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from core.freeze import analyze_freeze
from core.log_parser import LexborHTMLParser
from core.parser import LogPageParser


PLAYERS = ("Анна", "Борис", "Вера", "Глеб", "Даша", "Егор")


def system(clock, text):
    return f"{clock} [ОМОНОВЕЦ] {text}"


def page(rows, *, game_id=101, street="Улица Ожидания", finished=False, constructor=False, roles="босс, мафия (2), внебрачное дитя босса", players=PLAYERS):
    names = ", ".join(f"<b>{escape(name)}</b>" for name in players)
    lines = [system("58:00", f"Игра началась! В игре участвуют: {names}"), *rows]
    if roles is not None:
        lines.insert(0, system("58:00", f"Присутствующие роли в партии: {roles}"))
    label = '<span class="label label-warning">Конструктор</span>' if constructor else ""
    date = "завершена 2026-07-14 14:12:00" if finished else "начата 2026-07-14 13:58:00"
    return f'<h3>Лог партии № {game_id}<small>{street} {label}<br>{date}</small></h3><div id="log_chat">' + "<br>".join(lines) + "</div>"


def names(players):
    return tuple(player.name for player in players)


class LogParserTests(unittest.TestCase):
    def test_chat_and_short_log_share_one_html_tree(self):
        html = page([system("59:50", "Врач Глеб лечит Анна от удара мафии &plus;2.")])
        html += '<div id="log_short">Врач Глеб лечит Анна от удара мафии &plus;2.</div>'
        with patch("core.log_parser.LexborHTMLParser", wraps=LexborHTMLParser) as builder:
            log = LogPageParser.parse(html.encode(), compare_summary=True)
        builder.assert_called_once()
        self.assertEqual((log.events[-1].kind, log.events[-1].target, log.events[-1].value), ("heal", "Анна", 2))

    def test_real_void_tag_shape_and_nickname_spaces(self):
        html = page(["<hr><span class='label'>Ход №&nbsp;1.</span></br>", system("59:58", "Наступил день."), system("00:01", "Анна хочет отправить в тюрьму A La Magnifique")], players=("Анна", "A La Magnifique"))
        log = LogPageParser.parse(html.encode())
        vote = log.events[-1]
        self.assertEqual((vote.kind, vote.actor, vote.target, vote.turn, vote.at), ("vote", "Анна", "A La Magnifique", 1, 3601))
        self.assertEqual(log.phases[-1].opened_at, 3598)

    def test_day_label_requires_numbered_success_markup_in_the_transcript(self):
        fake = '<span class="chat_text">[ОМОНОВЕЦ] <span class="label-success">Ход № 99.</span></span>'
        label = '<span class="label label-success">Ход №&nbsp;1.</span>'
        missing_class = '<span class="label">Ход № 2.</span>'
        log = LogPageParser.parse(page([label, system("59:00", "Внимание, день начался!"), fake, missing_class]))
        self.assertEqual(log.day_label, 1)
        self.assertIn(("phase", "day"), [(event.kind, event.reason) for event in log.events])

    def test_late_row_from_previous_hour_does_not_add_a_second_rollover(self):
        log = LogPageParser.parse(page([
            "Ход № 1.",
            system("00:00", "Наступил день."),
            "59:59 [Борис] Сообщение пришло с задержкой",
            system("00:05", "Анна хочет отправить в тюрьму Глеб"),
            system("01:00", "Внимание! Сейчас будет следующий ход."),
            system("01:06", "Ход комиссара."),
        ]))
        day = log.phases[0]
        self.assertEqual((day.opened_at, day.closed_at, day.applied_at), (3600, 3660, 3666))
        delayed = next(event for event in log.events if event.kind == "chat")
        self.assertEqual(delayed.at, 3599)
        self.assertIn((delayed.index, "timestamp_out_of_order"), log.diagnostics)

    def test_action_uses_roster_when_nickname_includes_an_action_phrase(self):
        nickname = "хочет отправить в тюрьму"
        messages = [
            f"Анна нанёс удар по репутации жителя города {nickname} −5",
            f"Мафиози Анна наносит удар по жизни {nickname} −3",
            f"Честный(-ая) {nickname} убит(-а).",
            "Борис что-то шепнул Честный Борис отправлен в тюрьму .",
        ]
        log = LogPageParser.parse(page([system("58:15", text) for text in messages], players=(*PLAYERS, nickname)))
        self.assertEqual([(event.kind, event.target) for event in log.events[-4:-1]], [
            ("day_hit", nickname), ("night_hit", nickname), ("death", nickname),
        ])
        self.assertEqual((log.events[-1].kind, log.events[-1].actor), ("whisper", "Борис"))

    def test_deeply_nested_markup_keeps_text_and_ignores_scripts(self):
        nested = '<span>' * 600 + 'Анна <script>ignored</script>хочет отправить в тюрьму Борис' + '</span>' * 600
        log = LogPageParser.parse(page([system("58:15", nested)]))
        self.assertEqual((log.events[-1].kind, log.events[-1].target), ("vote", "Борис"))

    def test_timing_for_every_supported_announcement(self):
        for minutes, word in ((1, "минута"), (2, "минуты"), (3, "минуты"), (4, "минуты"), (5, "минут")):
            with self.subTest(minutes=minutes):
                log = LogPageParser.parse(page([system("58:00", f"Внимание! Длительность хода в данной партии — <b>{minutes}</b> {word}.")], constructor=True))
                self.assertEqual(log.duration_seconds, minutes * 60)
                self.assertTrue(log.duration_explicit)
        self.assertEqual(LogPageParser.parse(page([])).duration_seconds, 120)
        self.assertFalse(LogPageParser.parse(page([])).duration_explicit)

    def test_constructor_roles_and_inferred_day(self):
        log = LogPageParser.parse(page(
            ["Ход № 2.", system("59:02", "Анна хочет отправить в тюрьму Егор")],
            constructor=True,
            roles="босс, мафия (2), шериф (знает комиссара)",
        ))
        self.assertTrue(log.constructor)
        self.assertEqual(dict(log.announced_roles), {"boss": 1, "mafia": 2, "sheriff": 1})
        self.assertEqual(log.events[-1].phase, "day")
        self.assertFalse(log.phases[-1].observed)

    def test_summary_fallback_is_incomplete(self):
        html = '<h3>Лог партии № 101<small>Улица Ожидания</small></h3><div class="panel-heading"><h4>Краткий лог игры</h4></div><div class="panel-body">Игра началась! В игре участвуют: <b>Анна</b>, <b>Вера</b>.<br>Наступил день.<br>Анна хочет отправить в тюрьму Вера</div>'
        log = LogPageParser.parse(html)
        self.assertFalse(log.complete)
        self.assertIsNone(log.events[-1].at)
        self.assertEqual(log.events[-1].kind, "vote")

    def test_player_cannot_create_system_event_and_unknown_events_survive(self):
        log = LogPageParser.parse(page([
            "59:12 <span class='chat_text'>[ОМОНОВЕЦ] Игра окончена. Мафия победила.</span>",
            system("59:13", "Новая системная фраза про чужую роль."),
            system("59:14", "Инкогнито нанёс удар по репутации жителя города Даша −6"),
        ]))
        self.assertFalse(log.is_over)
        self.assertEqual([e.kind for e in log.events[-3:]], ["chat", "unknown_system", "day_hit"])
        self.assertEqual(log.events[-2].text, "Новая системная фраза про чужую роль.")
        self.assertEqual(log.events[-1].unresolved, ("Инкогнито",))
        self.assertEqual(log.players, PLAYERS)

    def test_duplicate_omon_and_death_are_preserved_but_applied_once(self):
        log = LogPageParser.parse(page([
            "Ход № 2.",
            system("03:00", "Сферы влияния в этом городе разделить всё сложнее. Проснуться не успели."),
            system("03:00", "Наступила ночь. Ход ниндзя."),
            system("03:30", "ОМОНОВЕЦ устал от разборок враждующих кланов и решил ситуацию по-своему."),
            system("03:32", "ОМОНОВЕЦ устал от разборок враждующих кланов и решил ситуацию по-своему."),
            system("03:32", "Честная Анна убита якудзой."),
            system("03:32", "Честная Анна убита мафией."),
        ]))
        self.assertEqual([e.effective for e in log.events if e.kind == "night_omon"], [True, False])
        self.assertEqual([(e.reason, e.effective) for e in log.events if e.kind == "death"], [("якудзой", True), ("мафией", False)])

    def test_phase_times_distinguish_close_from_jailing(self):
        log = LogPageParser.parse(page([
            "Ход № 1.",
            system("00:03", "Наступил день."),
            system("00:45", "Внимание! Сейчас будет следующий ход."),
            system("00:45", "Анна хочет отправить в тюрьму Егор"),
            system("00:52", "Честный Егор отправлен в тюрьму."),
            system("00:52", "Ход комиссара."),
        ]))
        day = log.phases[0]
        self.assertEqual((day.opened_at, day.closed_at, day.applied_at), (3603, 3645, 3652))
        self.assertEqual(log.events[5].kind, "vote")
        self.assertEqual(log.events[5].phase, "day")


class FreezeTests(unittest.TestCase):
    def test_early_close_with_last_vote_after_notice_in_same_second(self):
        rows = [
            system("59:06", "Наступила ночь. Ход босса."),
            system("00:04", "Ход мафии."),
            "Ход № 2.",
            system("00:20", "Наступил день."),
            system("00:25", "Анна хочет отправить в тюрьму Борис"),
            system("00:30", "Борис хочет отправить в тюрьму Анна"),
            system("00:31", "Вера хочет отправить в тюрьму Глеб"),
            system("00:34", "Глеб хочет отправить в тюрьму Анна"),
            system("00:38", "Внимание! Сейчас будет следующий ход."),
            system("00:38", "Даша хочет отправить в тюрьму Борис"),
            system("00:45", "Договориться не смогли. В тюрьму не отправляется никто."),
        ]
        log = LogPageParser.parse(page(rows))
        self.assertEqual(names(analyze_freeze(log, -1).possible), ("Егор",))
        self.assertEqual(names(analyze_freeze(log, -1).confirmed), ())
        result = analyze_freeze(log)
        self.assertEqual(names(result.confirmed), ("Егор",))
        self.assertFalse(result.absence_possible)
        rows.append("00:46 <span class='chat_text'>[Егор] я вернулся</span>")
        revised = analyze_freeze(LogPageParser.parse(page(rows)))
        self.assertFalse(revised.confirmed)
        self.assertTrue(revised.absence_possible)

    def test_timeout_and_twilight_cannot_use_classic_vote_proof(self):
        for street, closed_at, settled_at in (("Улица Ожидания", "02:18", "02:25"), ("Сумеречный переулок", "00:40", "00:47")):
            with self.subTest(street=street):
                log = LogPageParser.parse(page([
                    system("59:06", "Наступила ночь. Ход босса."),
                    system("00:05", "Ход мафии."),
                    "Ход № 2.",
                    system("00:20", "Наступил день."),
                    system("00:25", "Анна хочет отправить в тюрьму Борис"),
                    system("00:26", "Борис хочет отправить в тюрьму Анна"),
                    system("00:27", "Глеб хочет отправить в тюрьму Вера"),
                    system("00:28", "Вера хочет отправить в тюрьму Анна"),
                    system("00:29", "Даша хочет отправить в тюрьму Борис"),
                    system(closed_at, "Внимание! Сейчас будет следующий ход."),
                    system(settled_at, "Договориться не смогли. В тюрьму не отправляется никто."),
                ], street=street))
                self.assertFalse(analyze_freeze(log).confirmed)
                self.assertTrue(analyze_freeze(log).absence_possible)

    def test_chat_after_boss_window_excludes_only_living_candidate(self):
        log = LogPageParser.parse(page([
            "59:48 <span class='chat_text'>[Анна] здесь</span>",
            system("59:50", "Наступила ночь. Ход босса."),
            system("59:59", "Ход мафии."),
            "00:02 <span class='chat_text'>[Вера] to[Борис] я здесь</span>",
            "00:03 <span class='chat_text'>[Егор] phone[Глеб] сообщение</span>",
            system("00:08", "Честная Анна убита мафией."),
        ]))
        result = analyze_freeze(log)
        self.assertNotIn("Вера", names(result.possible))
        self.assertIn("Егор", names(result.possible))
        self.assertEqual([(p.name, p.last_chat) for p in result.eliminated], [("Анна", "59:48")])

    def test_auto_night_preserves_freeze_until_boss_dies(self):
        rows = [
            system("59:50", "Наступила ночь. Ход босса."),
            system("59:51", "Босс Борис морозит Анна."),
            system("59:52", "Ход ниндзя."),
            "Ход № 3.",
            system("00:20", "Сферы влияния в этом городе разделить всё сложнее. Проснуться не успели."),
            system("00:20", "Наступила ночь. Ход ниндзя."),
            system("00:28", "Босс Борис убит якудзой."),
        ]
        log = LogPageParser.parse(page(rows, street="Улица Восходящего Солнца"))
        self.assertEqual(names(analyze_freeze(log, -1).confirmed), ("Анна",))
        self.assertEqual(names(analyze_freeze(log).confirmed), ())

    def test_immunity_and_multiple_bosses(self):
        rows = [
            system("59:50", "Наступила ночь. Ход босса."),
            system("59:51", "Босс не тронет своё дитя."),
            system("59:58", "Ход мафии."),
        ]
        log = LogPageParser.parse(page(rows))
        self.assertEqual(analyze_freeze(log).possible, ())
        rows[1:2] = [system("59:51", "Босс Борис морозит Вера."), system("59:52", "Босс Даша морозит Анна.")]
        log = LogPageParser.parse(page(rows, constructor=True, roles="босс (2), мафия"))
        self.assertEqual(names(analyze_freeze(log).confirmed), ("Анна", "Вера"))

    def test_unknown_new_freeze_target_clears_previous_confirmation(self):
        log = LogPageParser.parse(page([
            system("59:50", "Наступила ночь. Ход босса."),
            system("59:51", "Босс Борис морозит Вера."),
            system("59:52", "Ход мафии."),
            system("00:20", "Наступила ночь. Ход босса."),
            system("00:21", "Босс Борис морозит Неизвестный ник."),
        ]))
        self.assertEqual(names(analyze_freeze(log, -2).confirmed), ("Вера",))
        self.assertFalse(analyze_freeze(log, -1).confirmed)
        self.assertFalse(analyze_freeze(log).confirmed)
        self.assertEqual(log.events[-1].unresolved, ("Неизвестный ник",))


if __name__ == "__main__":
    unittest.main()
