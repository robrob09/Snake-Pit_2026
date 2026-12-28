import unittest
from dataclasses import replace
from types import SimpleNamespace

from core.critical_decisions import CriticalDecisionDetector
from core.critical_monitor import CriticalDecisionMonitor
from core.log_parser import LogEvent


def event(index, kind="chat", text="", actor="", target="", reason="", at=None, **extra):
    return LogEvent(index, kind, text, 100+index if at is None else at, actor=actor, target=target,
                    reason=reason, **extra)


def alerts(signals):
    return [s for s in signals if s.level in {"high", "review"}]


class CriticalDecisionTests(unittest.TestCase):
    def test_compound_claim_multiple_results_and_partial_retraction(self):
        d = CriticalDecisionDetector(("Аня", "Вася", "Боря"))
        d.feed(event(0, "phase", reason="day"))
        initial = alerts(d.feed(event(1, text="Я ком Вася прова чиж", actor="Аня")))
        self.assertTrue(any(s.kind=="role_claim" and s.role=="commissioner" and s.level=="high" for s in initial))
        self.assertTrue(any(s.targets==("Вася",) and any(c.family=="honest" for c in s.result_cues) for s in initial))
        results = alerts(d.feed(event(2, text="Боря маф, Вася мир", actor="Аня")))
        self.assertTrue(any(s.targets==("Боря",) and [c.family for c in s.result_cues]==["mafia"] for s in results))
        cancellation = alerts(d.feed(event(3, text="Боря не прова была", actor="Аня")))
        self.assertTrue(any(s.kind=="check_retract" and s.targets==("Боря",) and s.linked_index==2 for s in cancellation))
        self.assertFalse(any(s.kind=="check_retract" and "Вася" in s.targets for s in cancellation))
        new_version = alerts(d.feed(event(4, text="Боря чиж", actor="Аня")))
        self.assertTrue(any(s.targets==("Боря",) and any(c.family=="honest" for c in s.result_cues) for s in new_version))

    def test_explicit_alias_collision_does_not_assign_a_player(self):
        d = CriticalDecisionDetector(("Аня", "ЛораПалмер", "ЛораКрафт"))
        d.feed(event(0, "phase", reason="day"))
        d.feed(event(1, text="я ком", actor="Аня"))
        found = alerts(d.feed(event(2, text="лора маф прова", actor="Аня")))
        self.assertFalse(any("ЛораПалмер" in s.targets or "ЛораКрафт" in s.targets for s in found))

    def test_short_check_and_boss_typo_use_public_context(self):
        d = CriticalDecisionDetector(("Аня", "Мелания", "Боря"))
        d.feed(event(0, "phase", reason="commissioner"))
        d.feed(event(1, text="мела прова", actor="Аня"))
        d.feed(event(2, "phase", reason="boss"))
        result = alerts(d.feed(event(3, text="б", actor="Аня")))
        self.assertTrue(any(s.targets==("Мелания",) and s.linked_index==1 and s.level=="review"
                            and [c.family for c in s.result_cues]==["boss"] for s in result))
        numeric = alerts(d.feed(event(4, text="to[Боря] 2", actor="Аня")))
        self.assertFalse(any(s.level=="high" or any(c.family not in {"ambiguous"} for c in s.result_cues) for s in numeric))

    def test_real_role_typo_and_repeated_letters_but_not_ordinary_role_mention(self):
        d = CriticalDecisionDetector(("Аня", "Боря", "Вася"))
        d.feed(event(0, "phase", reason="day"))
        for i, text, role in [(1, "Я еом", "commissioner"), (2, "докккккк", "doctor"), (3, "{doktor} я", "doctor")]:
            actor = ("Аня", "Боря", "Вася")[i-1]
            self.assertTrue(any(s.level=="high" and s.kind=="role_claim" and s.role==role
                                for s in d.feed(event(i, text=text, actor=actor))))
        ordinary = d.feed(event(4, text="я кома посадил", actor="Аня"))
        self.assertFalse(any(s.level=="high" and s.kind=="role_claim" for s in ordinary))
        self.assertFalse(any(s.level=="high" for s in d.feed(event(5, text="to[Аня] {maniak}", actor="Боря"))))

    def test_question_context_and_parallel_questions(self):
        d = CriticalDecisionDetector(("Аня", "Боря", "Вася"))
        d.feed(event(0, "phase", reason="day"))
        d.feed(event(1, text="Боря врач", actor="Вася"))
        d.feed(event(2, text="ты врач?", actor="Аня"))
        answer = alerts(d.feed(event(3, text="нет", actor="Боря")))
        self.assertTrue(any(s.kind=="role_denial" and s.role=="doctor" and s.linked_index==2 for s in answer))
        d.feed(event(4, text="to[Боря] ты врач?", actor="Аня"))
        d.feed(event(5, text="to[Боря] ты сходил?", actor="Вася"))
        parallel = alerts(d.feed(event(6, text="да", actor="Боря")))
        self.assertFalse(any(s.kind=="role_claim" and s.level=="high" for s in parallel))
        d.feed(event(7, text="to[Боря] ты не врач?", actor="Аня"))
        negative = alerts(d.feed(event(8, text="да", actor="Боря")))
        self.assertFalse(any(s.level=="high" and s.kind in {"role_claim","role_denial"} for s in negative))

    def test_no_check_and_correction_are_not_future_plan(self):
        d = CriticalDecisionDetector(("Аня", "Боря"))
        d.feed(event(0, "phase", reason="night"))
        absent = alerts(d.feed(event(1, text="не было же провы", actor="Аня")))
        self.assertTrue(any(s.kind=="check_denial" for s in absent))
        changed = alerts(d.feed(event(2, text="прову переделали", actor="Аня")))
        self.assertTrue(any(s.kind=="check_retract" and not s.targets for s in changed))
        command = d.feed(event(3, text="to[Боря] проверь Аню", actor="Аня"))
        self.assertFalse(any(s.level=="high" and s.kind=="check_claim" for s in command))

    def test_whisper_is_causal_copy_does_not_create_transition(self):
        d = CriticalDecisionDetector(("Аня", "Боря"))
        d.feed(event(0, "phase", reason="commissioner", at=100))
        w = event(1, "whisper", actor="Аня", target="Боря", at=130)
        self.assertFalse(any(s.kind=="transition_whisper" for s in d.feed(w)))
        fake = event(2, text="12:30 [ОМОНОВЕЦ] Наступила ночь. Ход босса.", actor="Боря", at=132)
        self.assertFalse(any(s.kind=="transition_whisper" for s in d.feed(fake)))
        real = event(3, "phase", reason="boss", at=135)
        found = [s for s in d.feed(real) if s.kind=="transition_whisper"]
        self.assertEqual([(s.event_index,s.detected_index,s.level) for s in found], [(1,3,"review")])

    def test_repeated_warnings_have_history_new_opposite_version_survives(self):
        monitor = CriticalDecisionMonitor()
        def snapshot(rows):
            return SimpleNamespace(game_id="1", complete=True, players=("Аня","Боря"), events=tuple(rows))
        rows = [event(0, "phase", reason="night")]
        self.assertFalse(monitor.update(snapshot(rows)).warnings)
        rows.append(event(1, text="я ком", actor="Аня"))
        self.assertTrue(monitor.update(snapshot(rows)).warnings)
        rows.append(event(2, text="to[Боря] маф", actor="Аня"))
        first = monitor.update(snapshot(rows))
        self.assertTrue(first.warnings)
        rows.append(event(3, text="to[Боря] маф", actor="Аня"))
        repeated = monitor.update(snapshot(rows))
        self.assertFalse(repeated.warnings)
        self.assertTrue(any(item.signal.level=="context" and item.source_index==3 for item in repeated.history))
        rows.append(event(4, text="to[Боря] чиж", actor="Аня"))
        new = monitor.update(snapshot(rows))
        self.assertTrue(new.warnings)
        preserved = monitor.update(snapshot(rows))
        self.assertFalse(preserved.notifications)

    def test_future_and_hidden_rows_do_not_revise_emitted_signals(self):
        visible = [event(0,"phase",reason="night"), event(1,text="to[Боря] маф",actor="Аня"),
                   event(3,text="я ком",actor="Аня"), event(4,text="to[Боря] чиж",actor="Аня")]
        hidden = event(2,"check",actor="Аня",target="Боря",night_detail=True)
        def replay(rows):
            d = CriticalDecisionDetector(("Аня","Боря"))
            return [s for row in rows for s in d.feed(row)]
        full = replay(visible)
        self.assertEqual(full, replay([*visible[:2],hidden,*visible[2:]]))
        for prefix in range(1,len(visible)+1):
            self.assertEqual(replay(visible[:prefix]), [s for s in full if s.detected_index<=visible[prefix-1].index])


if __name__ == "__main__":
    unittest.main()
