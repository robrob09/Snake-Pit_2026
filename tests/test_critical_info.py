import unittest

from core.critical_info import CriticalInfoDetector
from core.log_parser import LogEvent


def event(index, kind="chat", text="", actor="Аня", target="", at=None, reason="", night_detail=False):
    return LogEvent(index, kind, text, index if at is None else at, actor=actor, target=target,
                    reason=reason, night_detail=night_detail)


class CriticalInfoTests(unittest.TestCase):
    def setUp(self):
        self.detector = CriticalInfoDetector(("Аня", "Боря", "Врач Саша", "Лорик"))

    def test_self_claims_and_negated_roles(self):
        first = self.detector.feed(event(1, text="Стоп, я КООООМ!"))
        self.assertIn(("role_claim", "commissioner"), [(x.kind, x.role) for x in first])
        second = self.detector.feed(event(2, text="я не ком, не врач"))
        self.assertEqual({(x.kind, x.role) for x in second}, {("role_denial", "commissioner"), ("role_denial", "doctor")})

    def test_bare_claim_and_reversed_self(self):
        self.assertEqual(self.detector.feed(event(1, text="серж если что"))[0].role, "sergeant")
        self.assertEqual(self.detector.feed(event(2, text="мороз я"))[0].role, "freeze")

    def test_self_named_role_claim_and_denial_do_not_transfer_other_people(self):
        detector = CriticalInfoDetector(("Аня", "Боря", "Йогурт"))
        found = detector.feed(event(1, text="Комиссар Аня", actor="Аня"))
        self.assertIn(("role_claim", "commissioner", "high"), [(s.kind, s.role, s.level) for s in found])
        found = detector.feed(event(2, text="Аня не ком", actor="Аня"))
        self.assertIn(("role_denial", "commissioner"), [(s.kind, s.role) for s in found])
        found = detector.feed(event(3, text="Замороженный Йогурт", actor="Йогурт"))
        self.assertIn(("role_claim", "freeze", "review"), [(s.kind, s.role, s.level) for s in found])
        found = detector.feed(event(4, text="Комиссар Боря", actor="Аня"))
        self.assertTrue(any(s.kind == "role_report" and s.role == "commissioner" and s.targets == ("Боря",) for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" and s.actor == "Аня" for s in found), found)
        found = detector.feed(event(5, text="Боря ком?", actor="Боря"))
        self.assertFalse(any(s.kind == "role_claim" for s in found), found)

    def test_sergeant_typo_is_uncertain_and_exact_nickname_is_not_a_role(self):
        found = self.detector.feed(event(1, text="я серд, Боря ком"))
        self.assertIn(("role_claim", "sergeant", "review"), [(s.kind, s.role, s.level) for s in found])
        found = self.detector.feed(event(2, text="Боря серд"))
        self.assertTrue(any(s.kind == "role_report" and s.role == "sergeant" and s.targets == ("Боря",) for s in found))
        self.assertFalse(any(s.role == "sergeant" for s in self.detector.feed(event(3, text="я сердцем чувствую"))))
        detector = CriticalInfoDetector(("Аня", "серд"))
        self.assertFalse(any(s.role == "sergeant" for s in detector.feed(event(1, text="я серд"))))

    def test_role_of_another_person_and_object_forms_are_not_self_claims(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        for i, text in enumerate(("я кома не вскрывала", "Боря ком, я его не трогаю", "я врача посадила"), 2):
            found = self.detector.feed(event(i, text=text))
            self.assertFalse(any(s.kind == "role_claim" for s in found), (text, found))
        found = self.detector.feed(event(5, text="Боря врач"))
        self.assertIn(("role_report", "doctor", ("Боря",)), [(s.kind, s.role, s.targets) for s in found])
        found = self.detector.feed(event(6, text="Боря не ком"))
        self.assertIn(("role_dispute", "commissioner", ("Боря",)), [(s.kind, s.role, s.targets) for s in found])
        found = self.detector.feed(event(7, text="Боря врача посадил"))
        self.assertFalse(any(s.kind in {"role_report", "possible_check"} for s in found))
        found = self.detector.feed(event(8, text="я комом дала скрытую"))
        self.assertIn(("role_claim", "commissioner"), [(s.kind, s.role) for s in found])
        for i, body in enumerate(("to[Боря] ком не ты", "to[Боря] ты не ком"), 9):
            found = self.detector.feed(event(i, text=body))
            self.assertTrue(any(s.kind == "role_dispute" and s.role == "commissioner" and s.targets == ("Боря",) for s in found), found)
            self.assertFalse(any(s.kind == "role_denial" and s.actor == "Аня" for s in found))

    def test_invariant_or_inflected_role_as_object_is_not_the_actors_role(self):
        for i, body in enumerate(("я шера проверил", "я копа пнул", "я полицейского проверил", "я храна посадил"), 1):
            found = self.detector.feed(event(i, text=body))
            self.assertFalse(any(s.kind == "role_claim" for s in found), (body, found))
        found = self.detector.feed(event(5, text="Боря всб посадил"))
        self.assertFalse(any(s.kind == "role_report" and s.role == "child" for s in found), found)
        found = self.detector.feed(event(6, text="Боря всб"))
        self.assertTrue(any(s.kind == "role_report" and s.role == "child" for s in found), found)

    def test_past_disclosure_and_reported_speech_keep_source_and_time_uncertain(self):
        found = self.detector.feed(event(1, text="я вскрылась комиссаром"))
        self.assertIn(("role_claim", "commissioner", "review"), [(s.kind, s.role, s.level) for s in found])
        self.assertNotEqual(self.detector.claims.get(("аня", "commissioner")), True)
        found = self.detector.feed(event(2, text="я не вскрылась врачом"))
        self.assertIn(("role_disclosure_denial", "doctor"), [(s.kind, s.role) for s in found])
        self.assertFalse(any(s.kind == "role_denial" for s in found))
        for i, body in enumerate(("Боря писал что серж", "Боря вскрылся сержантом"), 3):
            found = self.detector.feed(event(i, text=body))
            self.assertTrue(any(s.kind == "role_report" and s.role == "sergeant" and s.targets == ("Боря",) for s in found), found)
            self.assertFalse(any(s.kind == "role_claim" and s.actor == "Аня" for s in found))

    def test_denied_or_unrelated_reported_speech_does_not_confirm_a_role(self):
        found = self.detector.feed(event(1, text="Боря не вскрылся комом"))
        self.assertTrue(any(s.kind == "role_disclosure_denial" and s.role == "commissioner" and s.targets == ("Боря",) for s in found), found)
        self.assertFalse(any(s.kind == "role_report" and s.role == "commissioner" for s in found))
        for i, body in enumerate(("ком же писал сержу", "как сказал ком"), 2):
            found = self.detector.feed(event(i, text=body))
            self.assertFalse(any(s.kind == "role_report" for s in found), found)
        found = self.detector.feed(event(4, text="Боря вскрылся комом если бы я был мафом"))
        self.assertFalse(any(s.kind == "role_report" and s.role == "commissioner" for s in found))
        found = self.detector.feed(event(5, text="Ева говорила врач и она"))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "doctor" and not s.targets for s in found), found)

    def test_denial_of_disclosure_is_not_a_positive_role_claim(self):
        for i, body in enumerate(("я не вскрываюсь комом", "не вскрываюсь врачом"), 1):
            with self.subTest(body=body):
                found = self.detector.feed(event(i, text=body))
                self.assertTrue(any(s.kind == "role_disclosure_denial" for s in found), found)
                self.assertFalse(any(s.kind in {"role_claim", "role_denial"} for s in found), found)
        found = self.detector.feed(event(3, text="я не вскрываюсь комом, но я врач"))
        self.assertIn(("role_disclosure_denial", "commissioner"), [(s.kind, s.role) for s in found])
        self.assertIn(("role_claim", "doctor"), [(s.kind, s.role) for s in found])

    def test_shouting_and_freeze_prepositions(self):
        self.assertEqual(self.detector.feed(event(1, text="КОМ КОМ КОМ"))[0].role, "commissioner")
        self.assertEqual(self.detector.feed(event(2, text="я в морозе"))[0].kind, "role_claim")
        self.assertEqual(self.detector.feed(event(3, text="я не в морозе"))[0].kind, "role_denial")
        self.assertFalse(any(s.role == "freeze" for s in self.detector.feed(event(4, text="я морозил"))))

    def test_self_references_to_a_freeze_keep_timing_uncertain(self):
        found = self.detector.feed(event(1, text="зачем меня в морозе били"))
        self.assertTrue(any(s.kind == "freeze_history" and s.role == "freeze" and s.level == "review" for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" and s.role == "freeze" for s in found), found)
        self.assertNotEqual(self.detector.claims.get(("аня", "freeze")), True)
        found = self.detector.feed(event(2, text="меня ком в морозе лечил"))
        self.assertFalse(any(s.kind == "freeze_history" and s.actor == "Аня" for s in found), found)

    def test_search_for_freeze_and_previous_games_are_not_current_reports(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        found = self.detector.feed(event(2, text="to[Боря] боссс ищем мороз"))
        self.assertNotIn("freeze_report", [s.kind for s in found])
        found = self.detector.feed(event(3, text="2 партии у тебя, в 1й труп, во 2й ман мороз"))
        self.assertIn("freeze_history", [s.kind for s in found])
        self.assertNotIn("freeze_report", [s.kind for s in found])
        found = self.detector.feed(event(4, text="ман мороз"))
        self.assertIn("freeze_report", [s.kind for s in found])
        found = self.detector.feed(event(5, text="нет мороза"))
        self.assertIn("freeze_dispute", [s.kind for s in found])
        self.assertNotIn("freeze_report", [s.kind for s in found])
        found = self.detector.feed(event(6, text="проверяем мороз"))
        self.assertNotIn("freeze_report", [s.kind for s in found])
        found = self.detector.feed(event(7, text="щас хул в морозе будет"))
        self.assertIn("freeze_forecast", [s.kind for s in found])
        self.assertNotIn("freeze_report", [s.kind for s in found])
        self.assertNotIn("possible_check", [s.kind for s in found])
        found = self.detector.feed(event(8, text="так он еще в первый день мороз тогда"))
        self.assertIn("freeze_history", [s.kind for s in found])
        self.assertNotIn("freeze_report", [s.kind for s in found])
        found = self.detector.feed(event(9, text="Боря был мороз, скажет куда тебе ходить"))
        self.assertIn("freeze_history", [s.kind for s in found])
        self.assertNotIn("freeze_report", [s.kind for s in found])

    def test_mixed_alphabets_and_spaced_shouts_are_normalized(self):
        first = self.detector.feed(event(1, text="я кoм"))
        self.assertIn(("role_claim", "commissioner"), [(s.kind, s.role) for s in first])
        second = self.detector.feed(event(2, text="К О М"))
        self.assertIn(("role_claim", "commissioner"), [(s.kind, s.role) for s in second])
        self.detector.feed(event(3, kind="phase", reason="boss"))
        for i, body in enumerate(("мaф", "М А Ф"), 4):
            found = self.detector.feed(event(i, text="to[Боря] " + body))
            self.assertTrue(any(s.kind == "possible_check" and s.targets == ("Боря",) for s in found))

    def test_discovered_result_variants_are_candidates_not_established_roles(self):
        self.detector.feed(event(1, kind="phase", reason="boss", at=10))
        for i, body in enumerate(("tмаф", "имаф", "мавия", "пистик", "xb;", "mir", "моняк", "доча", "чиж блин", "чиж обычный", "маф 15", "просто чиж", "и тут чиж", "чиж прикиньте"), 2):
            found = self.detector.feed(event(i, text="to[Боря] " + body, at=10 + i))
            checks = [s for s in found if s.kind == "possible_check"]
            self.assertTrue(checks, (body, found))
            self.assertTrue(all(s.level == "review" and s.target_basis == "address_only" for s in checks), (body, found))
            self.assertFalse(any(s.kind == "role_claim" for s in found), (body, found))
        found = self.detector.feed(event(20, text="to[Боря] пистик", at=30))
        cue = [s for s in found if s.kind == "possible_check"][0].result_cues[0]
        self.assertEqual(cue.family, "image_or_object")

    def test_very_short_result_spellings_require_context_and_never_assign_a_target(self):
        self.detector.feed(event(1, kind="phase", reason="day", at=0))
        self.assertFalse(self.detector.feed(event(2, text="to[Боря] сиж", at=30)))
        self.detector.feed(event(3, kind="phase", reason="boss", at=50))
        for i, body in enumerate(("иж", "сиж", "бо", "сс", "чс", "tм"), 4):
            found = self.detector.feed(event(i, text="to[Боря] " + body, at=50 + i))
            self.assertTrue(any(s.kind == "weak_check" and not s.targets and s.level == "review" for s in found), (body, found))
            self.assertFalse(any(s.kind in {"role_claim", "possible_check"} for s in found), (body, found))

    def test_one_edit_spelling_is_only_a_contextual_unassigned_hint(self):
        detector = CriticalInfoDetector(("Аня", "Боря"))
        detector.feed(event(1, kind="phase", reason="day", at=0))
        self.assertFalse(detector.feed(event(2, text="to[Боря] мфаф", at=30)))
        detector.feed(event(3, kind="phase", reason="boss", at=50))
        for i, body in enumerate(("чиэ", "смаф", "мфаф", "бссс", "дочб", "мыаф"), 4):
            found = detector.feed(event(i, text="to[Боря] " + body, at=50 + i))
            self.assertTrue(any(s.kind == "weak_check" and s.level == "review" and not s.targets for s in found), (body, found))
            self.assertFalse(any(s.kind in {"role_claim", "possible_check"} for s in found), (body, found))
        for i, body in enumerate(("все", "всю", "ночь", "мат", "ячиж", "мур"), 10):
            found = detector.feed(event(i, text="to[Боря] " + body, at=50 + i))
            self.assertFalse(any(s.kind == "weak_check" for s in found), (body, found))

    def test_supporting_a_role_is_not_an_asserted_self_claim(self):
        result = self.detector.feed(event(1, text="я за кома"))
        self.assertIn(("possible_role", "commissioner"), [(s.kind, s.role) for s in result])
        self.assertFalse(any(s.kind == "role_claim" for s in result))
        result = self.detector.feed(event(2, text="я милиция"))
        self.assertIn(("role_claim", "commissioner"), [(s.kind, s.role) for s in result])

    def test_questions_speculation_and_other_people_do_not_become_self_claims(self):
        for i, text in enumerate(("ты ком?", "я думаю что он врач", "если я ком то что", "я говорил что он мороз"), 1):
            self.assertFalse(any(x.kind == "role_claim" for x in self.detector.feed(event(i, text=text))), text)

    def test_probable_role_is_a_review_candidate_not_a_definite_claim(self):
        found = self.detector.feed(event(1, text="вероятно я ком"))
        self.assertIn(("possible_role", "commissioner", "review"), [(s.kind, s.role, s.level) for s in found])
        self.assertFalse(any(s.kind == "role_claim" for s in found))
        self.assertNotEqual(self.detector.claims.get(("аня", "commissioner")), True)
        found = self.detector.feed(event(2, text="вдруг я ком"))
        self.assertIn(("possible_role", "commissioner", "review"), [(s.kind, s.role, s.level) for s in found])
        self.assertFalse(any(s.kind == "role_claim" for s in found))
        found = self.detector.feed(event(3, text="мб я не всб"))
        self.assertIn(("possible_role", "child", "review"), [(s.kind, s.role, s.level) for s in found])
        self.assertFalse(any(s.kind == "role_denial" for s in found))

    def test_following_question_does_not_hide_an_earlier_explicit_claim(self):
        result = self.detector.feed(event(1, text="я ком, кто не понял?"))
        self.assertIn(("role_claim", "commissioner"), [(s.kind, s.role) for s in result])
        result = self.detector.feed(event(2, text="я мороз! кто ещё?"))
        self.assertIn(("role_claim", "freeze"), [(s.kind, s.role) for s in result])
        result = self.detector.feed(event(3, text="Боря маф проверка, что вы делаете?"))
        self.assertTrue(any(s.kind == "check_claim" and s.targets == ("Боря",) for s in result))
        result = self.detector.feed(event(4, text="ман мороз, кто ещё?"))
        self.assertIn("freeze_report", [s.kind for s in result])
        result = self.detector.feed(event(5, text="я лже, вы поняли?"))
        self.assertIn("ambiguous_retraction", [s.kind for s in result])

    def test_question_about_freezing_action_is_not_a_freeze_status_question(self):
        self.detector.feed(event(1, text="to[Боря] ты морозил?", at=10))
        result = self.detector.feed(event(2, text="нет", actor="Боря", at=11))
        self.assertFalse(any(s.kind == "role_denial" and s.role == "freeze" for s in result))

    def test_role_in_nickname_does_not_count(self):
        self.assertFalse(self.detector.feed(event(1, text="to[Врач Саша] привет")))

    def test_short_answer_requires_a_recent_addressed_role_question(self):
        self.detector.feed(event(1, text="to[Боря] ты врач?", at=10))
        self.assertFalse(self.detector.feed(event(2, text="нет", actor="Врач Саша", at=12)))
        found = self.detector.feed(event(3, text="to[Аня] нет", actor="Боря", at=13))
        self.assertEqual([(x.kind, x.role, x.linked_index) for x in found], [("role_denial", "doctor", 1)])
        self.assertFalse(self.detector.feed(event(4, text="нет", actor="Боря", at=14)))

    def test_short_answer_to_addressed_alignment_question_keeps_question_context(self):
        asked = self.detector.feed(event(1, text="to[Боря] МАФ!?", at=10))
        self.assertFalse(any(s.kind in {"possible_check", "check_claim"} for s in asked), asked)
        found = self.detector.feed(event(2, text="ДА", actor="Боря", at=20))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "mafia" and s.level == "review" and s.linked_index == 1 for s in found), found)
        self.detector.feed(event(3, text="to[Боря] ты не маф?", at=21))
        found = self.detector.feed(event(4, text="нет", actor="Боря", at=22))
        self.assertTrue(any(s.kind == "ambiguous_answer" and s.role == "mafia" for s in found), found)
        self.assertFalse(any(s.kind in {"role_claim", "role_denial"} for s in found), found)
        self.detector.feed(event(5, text="to[Боря] чиж или маф?", at=23))
        found = self.detector.feed(event(6, text="нет", actor="Боря", at=24))
        self.assertEqual({s.role for s in found if s.kind == "ambiguous_answer"}, {"honest", "mafia"})
        self.detector.feed(event(7, text="to[Боря] ты чо маф?", at=25))
        found = self.detector.feed(event(8, text="нет", actor="Боря", at=26))
        self.assertTrue(any(s.kind == "role_denial" and s.role == "mafia" and s.linked_index == 7 for s in found), found)

    def test_game_title_result_uses_cautious_extended_night_window(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=100))
        found = self.detector.feed(event(2, text="to[Боря] мафия онлайн", at=116))
        self.assertTrue(any(s.kind == "weak_check" and not s.targets for s in found), found)
        self.assertFalse(any(s.kind in {"possible_check", "check_claim"} for s in found), found)
        found = self.detector.feed(event(3, text="to[Боря] мафия онлайн", at=121))
        self.assertFalse(any(s.kind == "weak_check" for s in found), found)

    def test_negated_result_does_not_flag_unrelated_verbs_or_adjectives(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=0))
        for i, body in enumerate(("ком не видит больше нас", "всб не жалко"), 2):
            found = self.detector.feed(event(i, text="to[Боря] " + body, at=i))
            self.assertNotIn("weak_check", [s.kind for s in found], (body, found))
        found = self.detector.feed(event(4, text="to[Боря] мирок не потопляемый (скрытая)", at=4))
        self.assertIn("weak_check", [s.kind for s in found])

    def test_elongated_negative_is_linked_to_the_direct_question(self):
        self.detector.feed(event(1, text="to[Боря] ты врач?", at=10))
        result = self.detector.feed(event(2, text="нееет", actor="Боря", at=11))
        self.assertEqual([(s.kind, s.role, s.linked_index) for s in result], [("role_denial", "doctor", 1)])

    def test_unaddressed_or_expired_question_does_not_create_an_answer(self):
        self.detector.feed(event(1, text="врач есть?", at=10))
        self.assertFalse(self.detector.feed(event(2, text="нет", actor="Боря", at=11)))
        self.detector.feed(event(3, text="to[Боря] ты врач?", at=20))
        self.assertFalse(self.detector.feed(event(4, text="нет", actor="Боря", at=66)))

    def test_exact_named_question_can_link_answer_without_to_syntax(self):
        self.detector.feed(event(1, text="Боря, ты врач?", at=10))
        found = self.detector.feed(event(2, text="нет", actor="Боря", at=15))
        self.assertEqual([(s.kind, s.role, s.linked_index) for s in found], [("role_denial", "doctor", 1)])
        self.detector.feed(event(3, text="Боря, ты ком?", at=20))
        self.detector.feed(event(4, text="Боря, ты готов?", at=21))
        self.assertFalse(self.detector.feed(event(5, text="нет", actor="Боря", at=22)))
        self.detector.feed(event(6, text="Боря, ты маф?", at=23))
        found = self.detector.feed(event(7, text="да", actor="Боря", at=24))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "mafia" and s.linked_index == 6 for s in found), found)

    def test_intervening_question_invalidates_a_short_answer(self):
        self.detector.feed(event(1, text="to[Боря] ты врач?", at=10))
        self.detector.feed(event(2, text="to[Боря] ты готов?", at=11))
        self.assertFalse(self.detector.feed(event(3, text="нет", actor="Боря", at=12)))

    def test_answer_to_negative_question_is_marked_ambiguous(self):
        self.detector.feed(event(1, text="to[Боря] ты не врач?", at=10))
        found = self.detector.feed(event(2, text="нет", actor="Боря", at=11))
        self.assertEqual([(x.kind, x.role) for x in found], [("ambiguous_answer", "doctor")])

    def test_answer_to_multi_role_question_does_not_confirm_both(self):
        self.detector.feed(event(1, text="to[Боря] ты ком или врач?", at=10))
        found = self.detector.feed(event(2, text="да", actor="Боря", at=11))
        self.assertEqual({(x.kind, x.role) for x in found}, {("ambiguous_answer", "commissioner"), ("ambiguous_answer", "doctor")})

    def test_questions_about_someone_else_do_not_assign_the_answerer_a_role(self):
        self.detector.feed(event(1, text="to[Боря] ком жив?", at=10))
        self.assertFalse(any(s.kind in {"role_claim", "role_denial"} for s in self.detector.feed(event(2, text="нет", actor="Боря", at=11))))
        self.detector.feed(event(3, text="to[Боря] ты знаешь врача?", at=20))
        self.assertFalse(any(s.kind in {"role_claim", "role_denial"} for s in self.detector.feed(event(4, text="нет", actor="Боря", at=21))))

    def test_unpunctuated_question_gets_an_ambiguous_answer_only(self):
        self.detector.feed(event(1, text="to[Боря] ты врач", at=10))
        result = self.detector.feed(event(2, text="нет", actor="Боря", at=11))
        self.assertEqual([(s.kind, s.role) for s in result], [("ambiguous_answer", "doctor")])

    def test_short_result_can_follow_a_separate_address(self):
        self.detector.feed(event(1, kind="phase", reason="boss", at=100))
        self.detector.feed(event(2, text="to[Лорик]", at=101))
        found = self.detector.feed(event(3, text="ч", at=102))
        self.assertEqual([(x.kind, x.targets) for x in found], [("possible_check", ("Лорик",))])
        self.assertEqual(found[0].target_basis, "recent_address_only")

    def test_addressee_is_not_automatically_the_player_being_discussed(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=100))
        self_report = self.detector.feed(event(2, text="to[Боря] я маф", at=101))
        self.assertTrue(any(x.kind == "possible_role" and x.role == "mafia" and not x.targets for x in self_report), self_report)
        self.assertFalse(any("Боря" in x.targets for x in self_report), self_report)
        self.assertFalse(self.detector.feed(event(3, text="to[Боря] он маф", at=102)))
        found = self.detector.feed(event(4, text="to[Боря] Лорик маф", at=103))
        self.assertEqual([(x.kind, x.targets, x.target_basis) for x in found], [("possible_check", ("Лорик",), "named_in_text")])

    def test_unresolved_and_numeric_checks_remain_candidates(self):
        self.detector.feed(event(1, kind="phase", reason="boss", at=100))
        found = self.detector.feed(event(2, text="ортега чч", at=101))
        self.assertEqual([(x.kind, x.targets) for x in found], [("possible_check", ())])
        found = self.detector.feed(event(3, text="to[Боря] 2", at=102))
        self.assertEqual([(x.kind, x.targets) for x in found], [("possible_check", ("Боря",))])
        self.assertIn("uncertain", found[0].reason)

    def test_check_result_cues_preserve_negation_and_ambiguous_abbreviations(self):
        self.detector.feed(event(1, kind="phase", reason="boss", at=100))
        found = self.detector.feed(event(2, text="to[Боря] не маф", at=101))
        cue = next(s for s in found if s.kind == "possible_check").result_cues[0]
        self.assertEqual((cue.text, cue.family, cue.negated), ("маф", "mafia", True))
        found = self.detector.feed(event(3, text="to[Боря] м", at=102))
        cue = next(s for s in found if s.kind == "possible_check").result_cues[0]
        self.assertEqual((cue.text, cue.family), ("м", "ambiguous"))
        found = self.detector.feed(event(4, text="to[Боря] 2", at=103))
        cue = next(s for s in found if s.kind == "possible_check").result_cues[0]
        self.assertEqual((cue.text, cue.family), ("2", "ambiguous"))
        found = self.detector.feed(event(5, text="to[Боря] 44", at=104))
        cue = next(s for s in found if s.kind == "possible_check").result_cues[0]
        self.assertEqual((cue.text, cue.family), ("44", "ambiguous"))

    def test_false_verification_is_a_dispute_not_a_new_check(self):
        found = self.detector.feed(event(1, text="to[Боря] не прова"))
        self.assertEqual([x.kind for x in found], ["check_dispute"])

    def test_public_whisper_before_transition_is_reported_only_after_boundary(self):
        self.detector.feed(event(1, kind="phase", reason="commissioner", at=100))
        self.assertFalse(self.detector.feed(event(2, kind="whisper", actor="Аня", target="Боря", at=150)))
        found = self.detector.feed(event(3, kind="phase", reason="boss", at=154))
        self.assertEqual([(x.kind, x.event_index, x.detected_index) for x in found], [("transition_whisper", 2, 3)])
        found = self.detector.feed(event(4, kind="whisper", actor="Аня", target="Боря", at=156))
        self.assertEqual([(x.kind, x.detected_index) for x in found], [("transition_whisper", 4)])
        self.assertFalse(self.detector.feed(event(5, kind="whisper", actor="Аня", target="Аня", at=157)))
        self.assertFalse(self.detector.feed(event(6, kind="whisper", actor="Аня", target="Боря", at=170)))

    def test_future_night_detail_does_not_change_results(self):
        self.detector.feed(event(1, kind="check", target="Лорик", night_detail=True))
        self.detector.feed(event(2, kind="phase", reason="night"))
        signals = self.detector.feed(event(3, text="to[Лорик] маф"))
        self.assertEqual([(s.kind, s.level) for s in signals], [("possible_check", "review")])

    def test_retraction_does_not_confirm_a_new_role(self):
        self.detector.feed(event(1, text="я ком"))
        result = self.detector.feed(event(2, text="откат"))
        self.assertEqual([(s.kind, s.role) for s in result], [("ambiguous_retraction", "")])
        self.detector.feed(event(3, text="я врач"))
        result = self.detector.feed(event(4, text="да, я лже врач"))
        self.assertEqual([(s.kind, s.role) for s in result], [("role_retraction", "doctor")])
        result = self.detector.feed(event(5, text="откат кома я врач"))
        self.assertIn(("role_retraction", "commissioner"), [(s.kind, s.role) for s in result])
        self.assertNotIn(("role_retraction", "doctor"), [(s.kind, s.role) for s in result])
        result = self.detector.feed(event(6, text="я лже, конечно, но смотрите сами"))
        self.assertIn("ambiguous_retraction", [s.kind for s in result])

    def test_request_or_third_person_retraction_does_not_retract_speaker(self):
        self.detector.feed(event(1, text="я ком"))
        self.assertFalse(any(s.kind.endswith("retraction") for s in self.detector.feed(event(2, text="я не отказываюсь от этой версии"))))
        self.assertFalse(any(s.kind.endswith("retraction") for s in self.detector.feed(event(3, text="to[Боря] откати"))))
        result = self.detector.feed(event(4, text="Боря откатил кома"))
        self.assertEqual([s.kind for s in result if s.kind.endswith("retraction")], ["ambiguous_retraction"])
        self.assertTrue(self.detector.claims[("аня", "commissioner")])

    def test_false_claim_is_not_an_object_or_another_persons_allegation(self):
        self.detector.feed(event(1, text="я ком"))
        for i, body in enumerate(("я лжекома посадил", "я лжекома пнул"), 2):
            found = self.detector.feed(event(i, text=body))
            self.assertFalse(any(s.kind == "role_retraction" for s in found), found)
            self.assertTrue(self.detector.claims[("аня", "commissioner")])
        found = self.detector.feed(event(4, text="по версии откатившего кома я проверка"))
        self.assertFalse(any(s.kind == "role_retraction" for s in found), found)
        self.assertIn("ambiguous_retraction", [s.kind for s in found])
        self.assertTrue(self.detector.claims[("аня", "commissioner")])
        found = self.detector.feed(event(5, text="я тычу того, кто говорит, что я лжеврач"))
        self.assertFalse(any(s.kind == "role_retraction" for s in found), found)
        self.assertIn("ambiguous_retraction", [s.kind for s in found])
        found = self.detector.feed(event(6, text="я лжекомил один раз"))
        self.assertIn(("role_retraction", "review"), [(s.kind, s.level) for s in found])
        self.assertTrue(self.detector.claims[("аня", "commissioner")])
        for i, body in enumerate(("как я лжекомом стал", "а я лжеком получаюсь", "еще скажи что я лжекомила"), 7):
            found = self.detector.feed(event(i, text=body))
            self.assertFalse(any(s.kind == "role_retraction" for s in found), found)
            self.assertIn("ambiguous_retraction", [s.kind for s in found])
        for i, body in enumerate(("это же не я лжеком", "они считают что я лжекомила", "у тебя я лжеком"), 10):
            found = self.detector.feed(event(i, text=body))
            self.assertFalse(any(s.kind == "role_retraction" for s in found), (body, found))
            self.assertIn("ambiguous_retraction", [s.kind for s in found])
            self.assertTrue(self.detector.claims[("аня", "commissioner")])

    def test_addressed_unspecified_lie_accusation_is_not_self_retraction(self):
        self.detector.feed(event(1, kind="phase", reason="day", at=0))
        found = self.detector.feed(event(2, text="to[Боря] лже", at=4))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and not s.role for s in found), found)
        self.assertFalse(any(s.kind == "role_retraction" for s in found), found)

    def test_retraction_verb_and_unspecified_subject_are_distinguished(self):
        found = self.detector.feed(event(1, text="по версии откатившего кома я прова"))
        self.assertTrue(any(s.kind == "ambiguous_retraction" and s.role == "commissioner" for s in found), found)
        self.assertNotIn(("аня", "commissioner"), self.detector.claims)
        found = self.detector.feed(event(2, text="откатываю от кома"))
        self.assertTrue(any(s.kind == "role_retraction" and s.role == "commissioner" for s in found), found)

    def test_bare_role_denial_does_not_inherit_a_previous_addressee(self):
        self.detector.feed(event(1, kind="phase", reason="boss", at=100))
        self.detector.feed(event(2, text="to[Боря] привет", at=101))
        found = self.detector.feed(event(3, text="не ком", at=102))
        self.assertIn(("role_denial", "commissioner"), [(s.kind, s.role) for s in found])
        self.assertFalse(any(s.kind == "possible_check" and s.targets == ("Боря",) for s in found))

    def test_check_denial_is_not_a_command_not_to_check(self):
        self.assertFalse(any(s.kind == "check_dispute" for s in self.detector.feed(event(1, text="умных не проверяй"))))
        self.assertFalse(any(s.kind == "check_dispute" for s in self.detector.feed(event(2, text="меня не провай"))))
        result = self.detector.feed(event(3, text="я не проверяла"))
        self.assertIn("check_action_denial", [s.kind for s in result])
        result = self.detector.feed(event(4, text="снимаю проверку"))
        self.assertIn("check_retraction", [s.kind for s in result])
        result = self.detector.feed(event(5, text="я не проверялся"))
        self.assertIn("check_mention", [s.kind for s in result])
        self.assertNotIn("check_action_denial", [s.kind for s in result])

    def test_opinion_future_or_without_check_is_not_a_completed_check(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        found = self.detector.feed(event(2, text="Боря маф без провы"))
        self.assertIn("check_dispute", [s.kind for s in found])
        self.assertNotIn("check_claim", [s.kind for s in found])
        for i, body in enumerate(("я думала Боря проверка", "пинал мафа до провы"), 3):
            found = self.detector.feed(event(i, text=body))
            self.assertIn("check_mention", [s.kind for s in found], (body, found))
            self.assertNotIn("check_claim", [s.kind for s in found], (body, found))
        found = self.detector.feed(event(5, text="давайте посадим кома что б серж проверял"))
        self.assertIn("check_plan", [s.kind for s in found])
        self.assertNotIn("check_claim", [s.kind for s in found])
        found = self.detector.feed(event(6, text="я предлагаю посадить Борю чтоб не тратить на него прову"))
        self.assertNotIn("check_plan", [s.kind for s in found])
        self.assertNotIn("check_claim", [s.kind for s in found])

    def test_check_diminutives_inflections_and_chek_slang_keep_intent(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        for i, body in enumerate(("Боря чиж проверочка", "Боря чиж проверки", "Боря чиж проверку"), 2):
            found = self.detector.feed(event(i, text=body))
            self.assertTrue(any(s.kind == "check_claim" for s in found), (body, found))
        found = self.detector.feed(event(5, text="to[Боря] я тебя чекнул"))
        self.assertTrue(any(s.kind == "check_claim" and s.targets == ("Боря",) for s in found), found)
        found = self.detector.feed(event(6, text="я не чекал"))
        self.assertIn("check_action_denial", [s.kind for s in found])
        found = self.detector.feed(event(7, text="я чекну Борю"))
        self.assertIn("check_plan", [s.kind for s in found])
        self.assertNotIn("check_claim", [s.kind for s in found])
        found = self.detector.feed(event(8, text="я чекнул чат"))
        self.assertFalse(any(s.kind == "check_claim" and s.level == "high" for s in found), found)
        self.assertIn("check_mention", [s.kind for s in found])
        found = self.detector.feed(event(9, text="to[Боря] чек"))
        self.assertNotIn("check_claim", [s.kind for s in found])
        self.assertIn("check_mention", [s.kind for s in found])
        for i, body in enumerate(("проверку напиши", "ждем проверки комиссара в переход", "напомните проверки", "проверку успей"), 10):
            found = self.detector.feed(event(i, text=body))
            self.assertFalse(any(s.kind in {"check_claim", "check_mention"} for s in found), (body, found))

    def test_mental_report_subject_change_and_negated_self_are_not_self_checks(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        for i, body in enumerate(("я поняла что Тики проверили", "я серж ком мой проверил"), 2):
            found = self.detector.feed(event(i, text=body))
            self.assertFalse(any(s.kind == "check_claim" and s.level == "high" for s in found), (body, found))
            self.assertTrue(any(s.kind == "check_mention" for s in found), (body, found))
        found = self.detector.feed(event(4, text="даже не я проверила его"))
        self.assertIn("check_action_denial", [s.kind for s in found])
        self.assertFalse(any(s.kind == "check_claim" and s.level == "high" for s in found), found)
        found = self.detector.feed(event(5, text="я хз что даст моя проверка чижом"))
        self.assertIn("check_plan", [s.kind for s in found])
        self.assertFalse(any(s.kind == "check_claim" and s.level == "high" for s in found), found)

    def test_denial_of_a_future_check_is_not_a_plan_to_check(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        for i, body in enumerate(("там не надо проверять", "меня не проверять", "я не буду проверять", "Борю проверять не буду"), 2):
            found = self.detector.feed(event(i, text=body))
            self.assertTrue(any(s.kind == "check_plan_denial" for s in found), (body, found))
            self.assertFalse(any(s.kind in {"check_plan", "check_claim"} for s in found), (body, found))
        for i, body in enumerate(("чтоб прову не успел", "го проверим шепот"), 6):
            found = self.detector.feed(event(i, text=body))
            self.assertIn("check_mention", [s.kind for s in found], (body, found))
            self.assertFalse(any(s.kind in {"check_plan", "check_claim"} for s in found), (body, found))
        found = self.detector.feed(event(8, text="меня не проверять. прова в мусорку"))
        self.assertIn("check_plan_denial", [s.kind for s in found])
        self.assertNotIn("check_plan", [s.kind for s in found])
        found = self.detector.feed(event(9, text="проверю пилю кома или нет"))
        self.assertNotIn("check_plan", [s.kind for s in found])

    def test_result_followed_by_my_check_in_separate_clause_keeps_link(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        found = self.detector.feed(event(2, text="to[Боря] тут чиж, моя проверка"))
        self.assertTrue(any(s.kind == "check_claim" and s.targets == ("Боря",) for s in found), found)
        found = self.detector.feed(event(3, text="to[Боря] ты маф?, моя проверка"))
        self.assertFalse(any(s.kind == "check_claim" and s.level == "high" for s in found), found)

    def test_abbreviated_nickname_result_is_a_candidate_without_an_assigned_target(self):
        detector = CriticalInfoDetector(("Аня", "ЛораПалмер", "Ростовский", "Ростовец", "пинай всб"))
        detector.feed(event(1, kind="phase", reason="day", at=0))
        found = detector.feed(event(2, text="ЛОРА МИР", at=30))
        self.assertTrue(any(s.kind == "possible_check" and not s.targets and s.level == "review" for s in found), found)
        for i, body in enumerate(("Лора мафит", "ростов маф", "пинай всб"), 3):
            found = detector.feed(event(i, text=body, at=30 + i))
            self.assertFalse(any(s.kind == "possible_check" for s in found), found)

    def test_exact_name_and_emphatic_result_are_a_review_candidate(self):
        detector = CriticalInfoDetector(("Аня", "Ирландец"))
        detector.feed(event(1, kind="phase", reason="night", at=0))
        found = detector.feed(event(2, text="Ирландец точно маф", at=30))
        self.assertTrue(any(s.kind == "possible_check" and s.targets == ("Ирландец",) and s.level == "review" for s in found), found)

    def test_quoted_words_are_not_attributed_to_the_current_speaker(self):
        result = self.detector.feed(event(1, text="12:34 [Боря] я врач"))
        self.assertEqual([(s.kind, s.targets) for s in result], [("quoted_information", ("Боря",))])
        result = self.detector.feed(event(2, text="я ком. 12:34 [Боря] я врач"))
        self.assertIn(("role_claim", "commissioner"), [(s.kind, s.role) for s in result])
        self.assertNotIn(("role_claim", "doctor"), [(s.kind, s.role) for s in result])

    def test_plain_quotation_preserves_information_without_claiming_its_author(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        found = self.detector.feed(event(2, text='"Я бы хотел вскрыться комиссаром. Я проверил игрока, и он мафия."'))
        self.assertIn("quoted_information", [s.kind for s in found])
        self.assertFalse(any(s.kind in {"role_claim", "check_claim"} for s in found), found)
        found = self.detector.feed(event(3, text='Боря писал "я врач", я ком'))
        self.assertIn("quoted_information", [s.kind for s in found])
        self.assertTrue(any(s.kind == "role_claim" and s.role == "commissioner" for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" and s.role == "doctor" for s in found), found)
        found = self.detector.feed(event(4, text='он шел по "прове"'))
        self.assertNotIn("quoted_information", [s.kind for s in found])
        found = self.detector.feed(event(5, text='Боря написал "ком"'))
        self.assertIn("quoted_information", [s.kind for s in found])
        found = self.detector.feed(event(6, text='я "ком"'))
        self.assertIn("quoted_information", [s.kind for s in found])
        for i, body in enumerate(('"давайте поищем мафа"', '"самый быстрый слив мафии"'), 7):
            found = self.detector.feed(event(i, text=body))
            self.assertNotIn("quoted_information", [s.kind for s in found], (body, found))

    def test_real_short_results_and_icon_are_only_possible_checks(self):
        self.detector.feed(event(1, kind="phase", reason="boss", at=100))
        for i, body in enumerate(("ну маф", "2 маф", "маф да", "тут чиж", "мирки", "пакет", "пистоль", "капюшон", "чид", "чмж", "маы", "мвф", "vfa", "chizh", "xx", "{gun}", "{maniak}", "{doktor}"), 2):
            with self.subTest(body=body):
                result = self.detector.feed(event(i, text="to[Боря] " + body, at=100+i))
                self.assertTrue(any(s.kind == "possible_check" and s.targets == ("Боря",) and s.level == "review" for s in result), result)

    def test_observed_typos_and_modifiers_are_only_weak_result_candidates(self):
        self.detector.feed(event(1, kind="phase", reason="boss", at=100))
        for i, body in enumerate(("ты же чиж", "чиииж рули", "чж", "моф", "мпф", "chiz", "маф конечно", "чч ===== прости", "2й", "чы", "ну маф(", "чч (не москвичка)", "ч живите с этим", "чиж дно", "вторая да", "бооооооссс"), 2):
            with self.subTest(body=body):
                result = self.detector.feed(event(i, text="to[Боря] " + body, at=100+i))
                self.assertTrue(any(s.kind == "possible_check" and s.targets == ("Боря",) and s.level == "review" for s in result), result)
        self.assertFalse(any(s.kind == "possible_check" for s in self.detector.feed(event(20, text="to[Боря] мафия онлайн", at=120))))
        result = self.detector.feed(event(21, text="не ком", at=121))
        self.assertIn(("role_denial", "commissioner"), [(s.kind, s.role) for s in result])
        self.assertFalse(any(s.kind == "possible_check" for s in result))

    def test_ambiguous_game_title_and_negation_stay_targetless(self):
        self.detector.feed(event(1, kind="phase", reason="boss", at=100))
        for i, body in enumerate(("мафия онлайн", "мав онлэйн", "чиж не танк"), 2):
            with self.subTest(body=body):
                found = self.detector.feed(event(i, text="to[Боря] " + body, at=100+i))
                self.assertTrue(any(s.kind == "weak_check" and not s.targets for s in found), found)
                self.assertFalse(any(s.kind == "possible_check" and s.targets for s in found), found)
        found = self.detector.feed(event(5, text="to[Боря] ну я не пойму ты или Лорик чижами не понимают", at=105))
        self.assertFalse(any(s.kind == "weak_check" for s in found), found)
        found = self.detector.feed(event(6, text="to[Боря] мафия онлайн", at=125))
        self.assertFalse(any(s.kind == "weak_check" for s in found))

    def test_protection_request_needs_recent_boundary_and_role_claim(self):
        self.detector.feed(event(1, kind="phase", reason="boss", at=100))
        self.assertFalse(any(s.kind == "protection_request" for s in self.detector.feed(event(2, text="to[Боря] не бей", at=101))))
        self.detector.feed(event(3, text="я ком", at=102))
        found = self.detector.feed(event(4, text="to[Боря] не бей", at=103))
        self.assertTrue(any(s.kind == "protection_request" and not s.targets for s in found), found)
        found = self.detector.feed(event(5, text="не бей меня", at=104))
        self.assertTrue(any(s.kind == "protection_request" and s.targets == ("Аня",) for s in found), found)
        self.assertFalse(any(s.kind == "protection_request" for s in self.detector.feed(event(6, text="не бей", at=130))))

    def test_self_result_and_behavioral_opinion_are_not_checks_of_addressee(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=100))
        for i, body in enumerate(("to[Боря] мир я", "Боря тут мафит", "согласитесь глупо мафу досадить врача", "видишь мафы очень много пишут"), 2):
            with self.subTest(body=body):
                found = self.detector.feed(event(i, text=body, at=100+i))
                self.assertFalse(any(s.kind == "possible_check" for s in found), found)

    def test_boss_child_claim_and_fake_freeze_are_uncertain(self):
        self.detector.feed(event(1, kind="phase", reason="boss"))
        found = self.detector.feed(event(2, text="я всб"))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "child" and s.level == "review" for s in found))
        found = self.detector.feed(event(3, text="Боря лжеморозился"))
        self.assertTrue(any(s.kind == "freeze_dispute" and s.targets == ("Боря",) for s in found))

    def test_role_address_or_doctor_icon_does_not_establish_the_speaker_role(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        result = self.detector.feed(event(2, text="to[Боря] врач"))
        self.assertIn("possible_check", [s.kind for s in result])
        self.assertNotEqual(self.detector.claims.get(("аня", "doctor")), True)
        result = self.detector.feed(event(3, text="я {doktor}"))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "doctor" and s.level == "review" for s in result))
        self.assertNotEqual(self.detector.claims.get(("аня", "doctor")), True)
        result = self.detector.feed(event(4, text="я сержусь"))
        self.assertFalse(any(s.role == "sergeant" for s in result))

    def test_prior_public_check_plan_can_link_a_short_result(self):
        self.detector.feed(event(1, kind="phase", reason="commissioner", at=100))
        plan = self.detector.feed(event(2, text="Боря проверка, постараюсь успеть", at=110))
        self.assertEqual([(s.kind, s.targets) for s in plan], [("check_plan", ("Боря",))])
        self.detector.feed(event(3, kind="phase", reason="boss", at=120))
        result = self.detector.feed(event(4, text="ч", at=121))
        self.assertEqual([(s.kind, s.targets, s.linked_index, s.target_basis) for s in result],
                         [("possible_check", ("Боря",), 2, "recent_check_plan")])

    def test_freeze_is_a_statement_and_thaw_is_a_separate_event(self):
        result = self.detector.feed(event(1, text="он заморозил меня"))
        self.assertEqual([(s.kind, s.role) for s in result], [("role_claim", "freeze")])
        result = self.detector.feed(event(2, text="я разморозился"))
        self.assertEqual([(s.kind, s.role) for s in result], [("freeze_ended", "freeze")])

    def test_past_freeze_and_other_players_freeze_are_not_current_self_claims(self):
        result = self.detector.feed(event(1, text="я мороз была"))
        self.assertIn(("freeze_history", "freeze"), [(s.kind, s.role) for s in result])
        self.assertFalse(self.detector.claims.get(("аня", "freeze"), False))
        result = self.detector.feed(event(2, text="ман мороз"))
        self.assertIn("freeze_report", [s.kind for s in result])
        self.assertFalse(any(s.kind == "role_claim" and s.role == "freeze" for s in result))
        result = self.detector.feed(event(3, text="я не мороз была"))
        self.assertIn("freeze_history_denial", [s.kind for s in result])
        self.assertFalse(any(s.kind == "freeze_history" for s in result))

    def test_unknown_freeze_subject_is_preserved_without_guessing_a_player(self):
        self.detector.feed(event(1, kind="phase", reason="boss"))
        for i, text in enumerate(("онли мороз", "в морозе булошка"), 2):
            found = self.detector.feed(event(i, text=text))
            self.assertTrue(any(s.kind == "freeze_report" and s.targets == () for s in found), found)
            self.assertFalse(any(s.kind == "role_claim" and s.role == "freeze" for s in found))
        for i, text in enumerate(("го мороз проверим", "фраза про мороз это был сарказм", "ищите мороз"), 4):
            found = self.detector.feed(event(i, text=text))
            self.assertFalse(any(s.kind == "freeze_report" for s in found), found)

    def test_freeze_target_must_be_adjacent_to_the_freeze_statement(self):
        detector = CriticalInfoDetector(("Аня", "Хоккинг", "Боря", "Лорик"))
        detector.feed(event(1, kind="phase", reason="boss"))
        found = detector.feed(event(2, text="Хоккинг труп и бейбик мороз"))
        self.assertTrue(any(s.kind == "freeze_report" and not s.targets for s in found), found)
        self.assertFalse(any("Хоккинг" in s.targets for s in found if s.kind.startswith("freeze")))
        found = detector.feed(event(3, text="Боря труп и Лорик мороз"))
        self.assertTrue(any(s.kind == "freeze_report" and s.targets == ("Лорик",) for s in found), found)
        found = detector.feed(event(4, text="Боря врач в морозе"))
        self.assertTrue(any(s.kind == "freeze_report" and s.targets == ("Боря",) for s in found), found)
        found = detector.feed(event(5, text="Боря видимо мороз"))
        self.assertTrue(any(s.kind == "freeze_report" and s.targets == ("Боря",) for s in found), found)
        found = detector.feed(event(6, text="Возможные морозы: Боря, Лорик"))
        self.assertTrue(any(s.kind == "freeze_candidates" and s.targets == ("Боря", "Лорик") for s in found), found)
        self.assertFalse(any(s.kind == "freeze_report" for s in found))
        found = detector.feed(event(7, actor="АНЯ", text="Возможные морозы: Аня, Боря"))
        self.assertTrue(any(s.kind == "freeze_candidates" and s.targets == ("Боря",) for s in found), found)

    def test_completed_check_is_detected_without_guessing_an_inflected_name(self):
        result = self.detector.feed(event(1, text="я Еву проверила потому что она круг не сделала"))
        check = next(s for s in result if s.kind == "check_claim")
        self.assertEqual(check.targets, ())
        result = self.detector.feed(event(2, text="он меня проверил, я чиж"))
        check = next(s for s in result if s.kind == "check_claim")
        self.assertEqual((check.targets, check.target_basis), (("Аня",), "self_named"))

    def test_healing_is_a_review_signal_not_a_confirmed_doctor_role(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        result = self.detector.feed(event(2, text="кому шептала, того лечила"))
        self.assertIn("healing_report", [s.kind for s in result])
        self.assertFalse(any(s.kind == "role_claim" and s.role == "doctor" for s in result))
        result = self.detector.feed(event(3, text="я не лечил"))
        self.assertIn("healing_denial", [s.kind for s in result])
        result = self.detector.feed(event(4, text="ВРАЧ, Боря леченый"))
        self.assertIn(("possible_role", "doctor"), [(s.kind, s.role) for s in result])
        self.assertIn("healing_report", [s.kind for s in result])
        self.assertFalse(any(s.kind == "role_claim" and s.role == "doctor" for s in result))
        result = self.detector.feed(event(5, text="тут лечена"))
        self.assertIn("healing_report", [s.kind for s in result])

    def test_mixed_assertions_do_not_assign_an_unrelated_player_as_check_target(self):
        detector = CriticalInfoDetector(("Аня", "Боря", "Тошич", "Стыд Испанский", "Темный", "leona", "Глад", "Infinite"))
        detector.feed(event(1, kind="phase", reason="night"))
        a = detector.feed(event(2, text="to[Боря] ком жив и прова, маф сдается"))
        self.assertFalse(any("Боря" in s.targets for s in a if s.kind.startswith("check_")))
        b = detector.feed(event(3, text="Тошич серж, поэтому проверка стыд"))
        self.assertFalse(any("Тошич" in s.targets for s in b if s.kind.startswith("check_")))
        c = detector.feed(event(4, text="Глад чиж, темный мороз, Леона босс прова"))
        check = next(s for s in c if s.kind == "check_claim")
        self.assertEqual((check.targets, check.target_basis), (("leona",), "transliterated_unique"))
        self.assertFalse(any(cue.family == "honest" for cue in check.result_cues))
        d = detector.feed(event(5, text="to[Infinite] ты чыжа посадила"))
        self.assertFalse(any(s.kind == "possible_check" and "Infinite" in s.targets for s in d))

    def test_multiple_addressed_results_are_not_assigned_as_one_combined_target(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        result = self.detector.feed(event(2, text="to[Боря] чиж to[Лорик] маф"))
        split = [s for s in result if s.kind == "possible_check" and s.target_basis == "address_group"]
        self.assertEqual([(s.targets, s.result_cues[0].family) for s in split],
                         [(("Боря",), "honest"), (("Лорик",), "mafia")])
        self.assertFalse(any(s.targets == ("Боря", "Лорик") for s in result))

    def test_consecutive_addresses_share_a_single_result(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        result = self.detector.feed(event(2, text="to[Боря] to[Лорик] чижи"))
        self.assertTrue(any(s.kind == "possible_check" and s.targets == ("Боря", "Лорик") for s in result))

    def test_multiple_named_clauses_keep_result_hints_with_their_own_targets(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        result = self.detector.feed(event(2, text="Боря чиж, Лорик маф проверка"))
        checks = [s for s in result if s.kind == "check_claim"]
        self.assertEqual([(s.targets, s.result_cues[0].family) for s in checks], [(("Лорик",), "mafia")])
        others = [s for s in result if s.kind == "possible_check" and s.target_basis == "named_in_clause"]
        self.assertEqual([(s.targets, s.result_cues[0].family) for s in others], [(("Боря",), "honest")])

    def test_player_discussed_as_the_checker_is_not_assigned_as_the_check_target(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        result = self.detector.feed(event(2, text="Боря проверил Лорик"))
        self.assertFalse(any("Боря" in s.targets for s in result if s.kind.startswith("check_")))

    def test_mention_of_check_without_target_remains_an_ambiguous_candidate(self):
        result = self.detector.feed(event(1, text="прова тут ^"))
        self.assertEqual([s.kind for s in result], ["check_mention"])
        self.assertFalse(any(s.kind == "check_mention" for s in self.detector.feed(event(2, text="садить без провы"))))
        self.assertFalse(any(s.kind == "check_mention" for s in self.detector.feed(event(3, text="шепни прову темному"))))

    def test_discussion_of_checks_is_not_a_high_confidence_result(self):
        self.detector.feed(event(1, text="я ком"))
        result = self.detector.feed(event(2, text="чижово на мои провы реагирует"))
        self.assertFalse(any(s.kind == "check_claim" and s.level == "high" for s in result))
        self.detector.feed(event(3, kind="phase", reason="commissioner"))
        result = self.detector.feed(event(4, text="to[Боря] прова"))
        self.assertTrue(any(s.kind == "check_claim" and s.level == "review" for s in result))

    def test_uncertain_compound_check_is_preserved_without_assigning_targets(self):
        self.detector.feed(event(1, kind="phase", reason="boss"))
        found = self.detector.feed(event(2, text="to[Боря] чижи Боря и Лорик прова Лорик врач вроде как"))
        self.assertTrue(any(s.kind == "check_mention" for s in found))
        for item in (s for s in found if s.kind == "check_mention"):
            self.assertEqual((item.targets, item.level), ((), "review"))

    def test_checking_an_abstract_idea_and_checker_role_do_not_become_strong_results(self):
        self.detector.feed(event(1, kind="phase", reason="boss"))
        self.detector.feed(event(2, text="я ком"))
        found = self.detector.feed(event(3, text="нет я кома спасал и проверял свобю правоту"))
        self.assertFalse(any(s.kind == "check_claim" for s in found))
        found = self.detector.feed(event(4, text="to[Боря] тебя ком проверил"))
        self.assertTrue(any(s.kind == "check_claim" and s.level == "review" for s in found))
        self.assertFalse(any(s.kind == "check_claim" and s.level == "high" for s in found))
        found = self.detector.feed(event(5, text="проерила"))
        self.assertTrue(any(s.kind == "check_mention" and s.level == "review" for s in found))

    def test_subject_change_and_non_player_checks_are_not_strong_self_checks(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        for i, body in enumerate(("я думал ты проверила", "я проверила шепот", "я проверяла партии"), 2):
            with self.subTest(body=body):
                found = self.detector.feed(event(i, text=body))
                self.assertFalse(any(s.kind == "check_claim" and s.level == "high" for s in found), found)
                self.assertTrue(any(s.kind == "check_mention" for s in found), found)
        found = self.detector.feed(event(5, text="я Борю проверила"))
        self.assertTrue(any(s.kind == "check_claim" and s.level == "high" for s in found))
        self.detector.feed(event(6, kind="phase", reason="prepare"))
        found = self.detector.feed(event(7, text="я проверила"))
        self.assertTrue(any(s.kind == "check_claim" and s.level == "review" for s in found))

    def test_reflexive_or_nongame_check_is_not_a_completed_player_check(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        for i, body in enumerate(("я пнула и проверилась", "я проверил ночь", "я проверила напа по логууу",
                                  "я проверил этот пин код", "я проверял аргумент", "я проверял ее ход", "я проверил в личных"), 2):
            with self.subTest(body=body):
                found = self.detector.feed(event(i, text=body))
                self.assertTrue(any(s.kind == "check_mention" for s in found), found)
                self.assertFalse(any(s.kind == "check_claim" for s in found), found)
        found = self.detector.feed(event(9, text="я бы Борю проверил, я проверилась"))
        self.assertIn("check_plan", [s.kind for s in found])
        self.assertIn("check_mention", [s.kind for s in found])
        self.assertFalse(any(s.kind == "check_claim" for s in found))

    def test_testing_attention_or_reaction_is_not_a_role_check(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        for i, body in enumerate(("to[Боря] я тебя на вниматочность проверял", "я проверял у тебя плохая реакция была"), 2):
            found = self.detector.feed(event(i, text=body))
            self.assertTrue(any(s.kind == "check_mention" for s in found), found)
            self.assertFalse(any(s.kind == "check_claim" for s in found), found)

    def test_conditional_and_recalled_checks_are_not_asserted_as_completed(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        for i, body in enumerate(("я б тоже Борю проверил", "я б проверил", "я б Борю проверял", "я бы Борю проверил"), 2):
            with self.subTest(body=body):
                found = self.detector.feed(event(i, text=body))
                self.assertTrue(any(s.kind == "check_plan" for s in found), found)
                self.assertFalse(any(s.kind == "check_claim" for s in found), found)
        for i, body in enumerate(("она писала, что я ей маф и проверила", "нет ничего в чате, я проверила"), 6):
            with self.subTest(body=body):
                found = self.detector.feed(event(i, text=body))
                self.assertTrue(any(s.kind == "check_mention" for s in found), found)
                self.assertFalse(any(s.kind == "check_claim" for s in found), found)

    def test_conditional_check_does_not_hide_a_separate_completed_check(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        for i, body in enumerate(("я проверил Борю, я бы Лорик проверил", "я бы Борю проверил, я проверил Лорик"), 2):
            with self.subTest(body=body):
                found = self.detector.feed(event(i, text=body))
                self.assertTrue(any(s.kind == "check_plan" for s in found), found)
                self.assertTrue(any(s.kind == "check_claim" for s in found), found)

    def test_coordinated_check_and_role_do_not_share_a_guessed_target(self):
        self.detector.feed(event(1, kind="phase", reason="day"))
        found = self.detector.feed(event(2, text="есть проверка и сдавшийся маф Боря"))
        self.assertTrue(any(s.kind == "check_mention" and not s.targets for s in found))
        self.assertFalse(any(s.kind == "check_claim" for s in found))
        self.assertTrue(any(s.kind == "possible_check" and s.targets == ("Боря",) for s in found))

    def test_transliterated_target_is_only_an_uncertain_candidate(self):
        detector = CriticalInfoDetector(("Аня", "Ortega"))
        detector.feed(event(1, kind="phase", reason="boss", at=100))
        result = detector.feed(event(2, text="Ортега чч", at=102))
        self.assertEqual([(s.kind, s.targets, s.target_basis) for s in result],
                         [("possible_check", ("Ortega",), "transliterated_unique")])

    def test_confusable_roster_names_are_not_collapsed_to_one_player(self):
        detector = CriticalInfoDetector(("Аня", "Аба", "Aбa"))
        detector.feed(event(1, kind="phase", reason="boss", at=100))
        result = detector.feed(event(2, text="Аба чч", at=102))
        self.assertTrue(any(s.kind == "possible_check" and not s.targets for s in result))

    def test_adjacent_result_chain_and_ordinary_word_nicknames_do_not_guess_targets(self):
        detector = CriticalInfoDetector(("Аня", "Тошич", "Осторожно"))
        detector.feed(event(1, kind="phase", reason="boss"))
        found = detector.feed(event(2, text="скрп всб тошич ком"))
        self.assertFalse(any(s.role == "child" and s.targets == ("Тошич",) for s in found))
        self.assertFalse(any(s.kind == "possible_check" and s.targets == ("Тошич",) and any(c.family == "child" for c in s.result_cues) for s in found))
        self.assertTrue(any(s.kind == "role_report" and s.role == "commissioner" and s.targets == ("Тошич",) for s in found))
        found = detector.feed(event(3, text="Осторожно шериф в морозе"))
        self.assertTrue(any(s.kind == "freeze_report" and not s.targets for s in found))
        self.assertFalse(any(s.targets == ("Осторожно",) for s in found))
        found = detector.feed(event(4, text="to[Осторожно] маф"))
        self.assertTrue(any(s.kind == "possible_check" and s.targets == ("Осторожно",) for s in found))

    def test_check_result_and_claim_can_appear_in_one_message(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        found = self.detector.feed(event(2, text="to[Лорик] маф прова я ком"))
        self.assertIn(("role_claim", "commissioner"), [(x.kind, x.role) for x in found])
        check = next(x for x in found if x.kind == "check_claim")
        self.assertEqual((check.targets, check.target_basis), (("Лорик",), "address_only"))
        typo = self.detector.feed(event(3, text="to[Лорик] мафия проверкка"))
        self.assertTrue(any(x.kind == "check_claim" for x in typo))

    def test_self_role_hedges_and_colloquial_police_aliases_are_cautious(self):
        self.detector.feed(event(1, text="я ком"))
        found = self.detector.feed(event(2, text="я вроде не ком"))
        self.assertIn(("possible_role_denial", "commissioner", "review"), [(s.kind, s.role, s.level) for s in found])
        self.assertTrue(self.detector.claims[("аня", "commissioner")], "a hedge must not silently erase the earlier claim")
        found = self.detector.feed(event(3, text="я опать комисар"))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "commissioner" for s in found))
        for i, body in enumerate(("я блюстьитель порядка в этом городе", "я камерс"), 4):
            found = self.detector.feed(event(i, text=body))
            self.assertTrue(any(s.role == "commissioner" and s.level == "review" for s in found), (body, found))
        law = CriticalInfoDetector(("Аня",))
        law.feed(event(1, text="я блюститель порядка"))
        self.assertNotEqual(law.claims.get(("аня", "commissioner")), True)
        found = self.detector.feed(event(6, text="он комерас"))
        self.assertTrue(any(s.role == "commissioner" and not s.targets and s.level == "review" for s in found), found)
        found = self.detector.feed(event(7, text="я убил блюстителя порядка"))
        self.assertFalse(any(s.kind == "role_claim" for s in found), found)
        found = self.detector.feed(event(8, text="я кажется мороз тычу"))
        self.assertFalse(any(s.kind in ("role_claim", "possible_role") and s.role == "freeze" for s in found), found)
        found = self.detector.feed(event(9, text="я снова мороз буду"))
        self.assertFalse(any(s.kind == "role_claim" and s.role == "freeze" for s in found), found)

    def test_freeze_end_and_indirect_past_self_freeze(self):
        self.detector.feed(event(1, text="я мороз"))
        found = self.detector.feed(event(2, text="я больше не мороз"))
        self.assertTrue(any(s.kind == "freeze_ended" for s in found), found)
        self.assertFalse(self.detector.claims[("аня", "freeze")])
        found = self.detector.feed(event(3, text="я больше не морозил"))
        self.assertFalse(any(s.kind == "freeze_ended" for s in found), found)
        found = self.detector.feed(event(4, text="так вот почему я в морозе была)))"))
        self.assertTrue(any(s.kind == "freeze_history" for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" and s.role == "freeze" for s in found), found)
        found = self.detector.feed(event(5, text="почему я в морозе была?"))
        self.assertFalse(any(s.kind == "freeze_history" for s in found), found)

    def test_implicit_check_mentions_keep_result_and_target_unresolved(self):
        self.detector.feed(event(1, kind="phase", reason="day", at=10))
        for i, body in enumerate(("там если чо прова была скрытая", "прова была на 6 сек если что"), 2):
            found = self.detector.feed(event(i, text=body, at=10 + i))
            self.assertTrue(any(s.kind == "check_mention" for s in found), (body, found))
            self.assertFalse(any(s.kind == "check_claim" for s in found), (body, found))
        for i, body in enumerate(("ой надо же проверку нажать", "я тоже, но хочется быстрее проверки дать"), 4):
            found = self.detector.feed(event(i, text=body, at=10 + i))
            self.assertTrue(any(s.kind == "check_plan" for s in found), (body, found))
            self.assertFalse(any(s.kind == "check_claim" for s in found), (body, found))
        found = self.detector.feed(event(6, text="не хочу проверку дать", at=16))
        self.assertFalse(any(s.kind == "check_plan" for s in found), found)
        found = self.detector.feed(event(7, text="вижу скрытую", at=17))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and not s.targets for s in found), found)
        found = self.detector.feed(event(8, text="там лже", at=18))
        self.assertTrue(any(s.kind == "ambiguous_dispute" for s in found), found)
        found = self.detector.feed(event(9, text="to[Боря] ты тоже провп", at=19))
        self.assertTrue(any(s.kind == "check_mention" and s.level == "review" for s in found), found)
        found = self.detector.feed(event(10, text="вижу скрытую", at=200))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" for s in found), found)
        found = self.detector.feed(event(11, text="вижу скрытую камеру", at=201))
        self.assertFalse(any(s.kind == "ambiguous_disclosure" for s in found), found)
        for i, body in enumerate(("он меня за чижа давал, если вы помните",
                                  "Зачем ты в Лорик то ткнула ) она же прова была",
                                  "зачем опять ком при посадке мафа дает прову на чижа"), 12):
            found = self.detector.feed(event(i, text=body, at=201 + i))
            self.assertTrue(any(s.kind == "check_mention" for s in found), (body, found))
            self.assertFalse(any(s.kind == "check_claim" for s in found), (body, found))
        found = self.detector.feed(event(15, text="надеюсь подкошу под кома с провой на Лорик", at=216))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" and s.role == "commissioner" for s in found), found)

    def test_freeze_time_continuation_needs_a_recent_self_claim(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=10))
        self.detector.feed(event(2, text="я мороз", at=12))
        found = self.detector.feed(event(3, text="to[Боря] она в ту ночь, а я в эту!", at=20))
        self.assertTrue(any(s.kind == "freeze_report" and s.targets == ("Аня",) and s.linked_index == 2 for s in found), found)
        found = self.detector.feed(event(4, text="она в ту ночь, а я в эту!", at=100))
        self.assertFalse(any(s.kind == "freeze_report" for s in found), found)
        detector = CriticalInfoDetector(("Аня", "Лекарство от скуки"))
        detector.feed(event(1, kind="phase", reason="day", at=10))
        found = detector.feed(event(2, text="так вроде лекарство же мороз", at=11))
        self.assertTrue(any(s.kind == "freeze_report" and not s.targets for s in found), found)
        found = detector.feed(event(3, text="вроде ветер же мороз", at=12))
        self.assertFalse(any(s.kind == "freeze_report" for s in found), found)

    def test_past_freeze_question_and_extended_negative_answer_are_linked(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=10))
        self.detector.feed(event(2, text="to[Боря] а ты была морозом?", at=11))
        found = self.detector.feed(event(3, text="to[Аня] нет, я писала", actor="Боря", at=13))
        self.assertTrue(any(s.kind == "freeze_history_denial" and s.linked_index == 2 for s in found), found)
        self.assertNotEqual(self.detector.claims.get(("боря", "freeze")), False)
        self.detector.feed(event(4, text="to[Боря] а ты была морозом?", at=20))
        self.detector.feed(event(5, text="to[Аня] прова?", actor="Боря", at=21))
        found = self.detector.feed(event(6, text="to[Аня] не, я писала", actor="Боря", at=22))
        self.assertTrue(any(s.kind == "freeze_history_denial" and s.linked_index == 4 for s in found), found)
        self.detector.feed(event(7, text="to[Боря] а ты мороз?", at=30))
        found = self.detector.feed(event(8, text="нет, я врач", actor="Боря", at=31))
        self.assertFalse(any(s.kind == "role_denial" and s.role == "freeze" for s in found), found)
        self.detector.feed(event(9, text="to[Боря] а ты мороз была?", at=40))
        self.detector.feed(event(10, text="to[Аня] прова?", actor="Боря", at=41))
        found = self.detector.feed(event(11, text="to[Аня] не , я писала", actor="Боря", at=42))
        self.assertTrue(any(s.kind == "freeze_history_denial" and s.linked_index == 9 for s in found), found)

    def test_informal_guard_and_freeze_are_cautious_and_preserve_time(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=10))
        guard = self.detector.feed(event(2, text="тело я", at=11))
        self.assertTrue(any(s.role == "guard" and s.level == "review" for s in guard), guard)
        typo = self.detector.feed(event(3, text="марос", at=12))
        self.assertTrue(any(s.role == "freeze" and s.level == "review" for s in typo), typo)
        denial = self.detector.feed(event(4, text="немарос", at=13))
        self.assertTrue(any(s.kind == "possible_role_denial" and s.role == "freeze" for s in denial), denial)
        history = self.detector.feed(event(5, text="я была первый мороз", at=14))
        self.assertTrue(any(s.kind == "freeze_history" for s in history), history)
        self.assertFalse(any(s.kind == "role_claim" and s.role == "freeze" for s in history), history)

    def test_prior_police_claim_allows_partial_names_without_guessing_targets(self):
        detector = CriticalInfoDetector(("Аня", "Ledi на velosipede", "Ростовский", "Боря"))
        detector.feed(event(1, kind="phase", reason="day", at=10))
        detector.feed(event(2, text="я ком", at=11))
        found = detector.feed(event(3, text="леди и рост чижи", at=40))
        self.assertTrue(any(s.kind == "possible_check" and not s.targets for s in found), found)
        found = detector.feed(event(4, text="леди чиж", at=41))
        self.assertTrue(any(s.kind == "possible_check" and not s.targets for s in found), found)
        found = detector.feed(event(5, text="погода и ветер чижи", at=42))
        self.assertFalse(any(s.kind == "possible_check" and not s.targets for s in found), found)
        detector = CriticalInfoDetector(("Аня", "Ledi на velosipede"))
        detector.feed(event(1, kind="phase", reason="day", at=10))
        found = detector.feed(event(2, text="леди чиж", at=40))
        self.assertFalse(any(s.kind == "possible_check" and not s.targets for s in found), found)

    def test_dispute_of_claimant_during_preparation_and_repeated_lzhe(self):
        self.detector.feed(event(1, kind="phase", reason="prepare", at=10))
        self.detector.feed(event(2, text="я ком", actor="Боря", at=11))
        found = self.detector.feed(event(3, text="to[Боря] лже", at=12))
        self.assertTrue(any(s.kind == "ambiguous_dispute" for s in found), found)
        self.detector.feed(event(4, kind="phase", reason="day", at=20))
        found = self.detector.feed(event(5, text="to[Боря] лжеее", at=21))
        self.assertTrue(any(s.kind == "ambiguous_dispute" for s in found), found)

    def test_check_questions_idioms_and_typographical_variants_remain_review(self):
        self.detector.feed(event(1, kind="phase", reason="commissioner", at=10))
        self.detector.feed(event(2, text="я ком", at=11))
        for i, body in enumerate(("кого вам проверить?", "проверить Борю всб?"), 3):
            found = self.detector.feed(event(i, text=body, at=10 + i))
            self.assertTrue(any(s.kind == "check_plan" and s.level == "review" for s in found), (body, found))
            self.assertFalse(any(s.kind == "check_claim" for s in found), (body, found))
        found = self.detector.feed(event(5, text="to[Боря] чиж почему то думала мб она дочь", at=15))
        self.assertTrue(any(s.kind == "possible_check" for s in found), found)
        for i, body in enumerate(("Боря проа", "ну лан как скажет провва", "мафа в переход дают", "зачем он прову садит"), 6):
            found = self.detector.feed(event(i, text=body, at=10 + i))
            self.assertTrue(any(s.kind in ("check_mention", "check_claim") for s in found), (body, found))
        found = self.detector.feed(event(10, text="он сейчас всб пнет", at=20))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" for s in found), found)
        found = self.detector.feed(event(11, text="не нашел же хул во мне. мафа", at=21))
        self.assertTrue(any(s.kind == "check_mention" and s.targets == ("Аня",) for s in found), found)

    def test_whisper_evidence_links_to_visible_transition_without_assuming_content(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=10))
        self.detector.feed(event(2, text="я ком", at=11))
        self.detector.feed(event(3, text="to[Боря] чиж", at=12))
        whisper = LogEvent(4, "whisper", "Боря что-то шепнул Аня .", 13, "00:13", actor="Боря", target="Аня")
        self.detector.feed(whisper)
        found = self.detector.feed(event(5, text="я Борю шептала", at=14))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and not s.targets for s in found), found)
        found = self.detector.feed(event(6, text="Боря шептал же", at=15))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and s.linked_index == 4 for s in found), found)
        found = self.detector.feed(event(7, text="00:13 [ОМОНОВЕЦ] Боря что-то шепнул Аня .", at=16))
        self.assertTrue(any(s.kind == "quoted_information" and s.linked_index == 4 for s in found), found)
        other = CriticalInfoDetector(("Аня", "Боря"))
        other.feed(event(1, kind="phase", reason="night", at=10))
        found = other.feed(event(2, text="я Борю шептала", at=11))
        self.assertFalse(any(s.kind == "ambiguous_disclosure" for s in found), found)

    def test_latin_commissioner_aliases_and_negation_after_fillers(self):
        self.detector.feed(event(1, kind="phase", reason="prepare", at=0))
        found = self.detector.feed(event(2, text="to[Боря] KOM", at=1))
        self.assertTrue(any(s.role == "commissioner" and s.level == "review" for s in found), found)
        found = self.detector.feed(event(3, text="неть я камерас", at=2))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "commissioner" for s in found), found)
        found = self.detector.feed(event(4, text="Боря не ком, просто я точно уже не ком", at=3))
        self.assertTrue(any(s.kind == "role_denial" and s.role == "commissioner" for s in found), found)
        found = self.detector.feed(event(5, text="сына дали( даже не полжекомишь", at=4))
        self.assertTrue(any(s.role == "child" and s.level == "review" for s in found), found)

    def test_hedged_and_delayed_addressed_answers_keep_question_context(self):
        self.detector.feed(event(1, kind="phase", reason="day", at=0))
        self.detector.feed(event(2, text="to[Боря] ты ком?", at=10))
        found = self.detector.feed(event(3, text="to[Аня] ну скажем так, очень даже не исключено", actor="Боря", at=20))
        self.assertTrue(any(s.kind == "ambiguous_answer" and s.role == "commissioner" and s.linked_index == 2 for s in found), found)
        self.assertNotEqual(self.detector.claims.get(("боря", "commissioner")), True)
        self.detector.feed(event(4, text="to[Боря] ты мафия?", at=30))
        self.detector.feed(event(5, kind="close", at=120))
        found = self.detector.feed(event(6, text="to[Аня] нет", actor="Боря", at=121))
        self.assertTrue(any(s.kind == "role_denial" and s.role == "mafia" and s.linked_index == 4 for s in found), found)
        self.detector.feed(event(7, text="to[Боря] ты врач?", at=130))
        self.detector.feed(event(8, kind="close", at=180))
        self.detector.feed(event(9, kind="phase", reason="night", at=185))
        found = self.detector.feed(event(10, text="to[Аня] нет", actor="Боря", at=220))
        self.assertFalse(any(s.kind == "role_denial" and s.role == "doctor" for s in found), found)

    def test_recent_explicit_check_allows_unresolved_number_and_followup(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=10))
        self.detector.feed(event(2, text="to[Боря] маф прова", at=11))
        for i, body in enumerate(("Лорик 2", "Лорик вторая"), 3):
            found = self.detector.feed(event(i, text=body, at=10 + i))
            self.assertTrue(any(s.kind == "possible_check" and not s.targets for s in found), (body, found))
        found = self.detector.feed(event(5, text="ну я в переход писала", at=15))
        self.assertTrue(any(s.kind == "check_mention" for s in found), found)
        found = self.detector.feed(event(6, text="to[Боря] xb; nen", at=16))
        self.assertTrue(any(s.kind == "possible_check" for s in found), found)
        found = self.detector.feed(event(7, text="я тебе сказала Лорик и Боря", at=17))
        self.assertTrue(any(s.kind == "check_mention" and not s.targets for s in found), found)
        found = self.detector.feed(event(8, text="я тебе сказала привет и пока", at=18))
        self.assertFalse(any(s.kind == "check_mention" for s in found), found)

    def test_other_implicit_check_mentions_keep_unknown_targets(self):
        self.detector.feed(event(1, kind="phase", reason="day", at=10))
        for i, body in enumerate(("потому что он додумался Борю проверить", "тут было признание, кого проверили",
                                  "у тебя одна проверка между Боря и Лорик"), 2):
            found = self.detector.feed(event(i, text=body, at=10 + i))
            self.assertTrue(any(s.kind == "check_mention" and not s.targets for s in found), (body, found))
        self.detector.feed(event(5, text="я ком", actor="Боря", at=15))
        self.detector.feed(event(6, text="to[Аня] маф прова", actor="Боря", at=16))
        found = self.detector.feed(event(7, text="лже там", at=40))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and not s.targets for s in found), found)
        self.detector.feed(event(8, kind="phase", reason="night", at=50))
        found = self.detector.feed(event(9, text="to[Боря] лже", at=61))
        self.assertTrue(any(s.kind == "ambiguous_dispute" for s in found), found)

    def test_quoted_transition_whisper_with_different_clock_is_only_possible_match(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=10))
        whisper = LogEvent(2, "whisper", "Боря что-то шепнул Аня .", 11, "00:11", actor="Боря", target="Аня")
        self.detector.feed(whisper)
        found = self.detector.feed(event(3, text="00:01 [ОМОНОВЕЦ] Боря что-то шепнул Аня .", at=12))
        self.assertTrue(any(s.kind == "quoted_information" and s.linked_index == 2 and "clock" in s.reason for s in found), found)

    def test_ordinary_fairly_and_negative_number_are_not_result_cues(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=10))
        found = self.detector.feed(event(2, text="to[Боря] все по честному", at=11))
        self.assertFalse(any(s.kind == "possible_check" for s in found), found)
        found = self.detector.feed(event(3, text="to[Боря] -3", at=12))
        self.assertFalse(any(s.kind == "possible_check" for s in found), found)
        found = self.detector.feed(event(4, text="to[Боря] 2", at=13))
        self.assertTrue(any(s.kind == "possible_check" for s in found), found)

    def test_long_inline_quote_and_reported_false_claim_are_not_self_retractions(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        for i, body in enumerate(("173:05 [Боря] я проверила Лорик там маф",
                                  "2:17 [Боря] я проверила Лорик там маф"), 2):
            found = self.detector.feed(event(i, text=body))
            self.assertTrue(any(s.kind == "quoted_information" for s in found), (body, found))
            self.assertFalse(any(s.kind == "check_claim" and s.level == "high" for s in found), (body, found))
        found = self.detector.feed(event(4, text="грит я лжеком, я не видела чтобы я там лжекала"))
        self.assertTrue(any(s.kind == "ambiguous_retraction" for s in found), found)
        self.assertFalse(any(s.kind == "role_retraction" and s.level == "high" for s in found), found)

    def test_official_role_icon_link_is_only_an_unattributed_reference(self):
        self.detector.feed(event(1, kind="phase", reason="day"))
        found = self.detector.feed(event(2, text="гастон скинул https://st.mafiaonline.ru/images/roles_new/std/alive/64/chizh_u.png"))
        self.assertTrue(any(s.kind == "role_icon_reference" and not s.targets and s.level == "review" for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" for s in found), found)
        found = self.detector.feed(event(3, text="https://st.mafiaonline.ru.evil.example/images/roles_new/std/alive/64/chizh_u.png"))
        self.assertFalse(any(s.kind == "role_icon_reference" for s in found), found)

    def test_refusing_to_give_a_check_is_not_a_positive_plan(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        found = self.detector.feed(event(2, text="не дам прову"))
        self.assertTrue(any(s.kind == "check_plan_denial" for s in found), found)
        self.assertFalse(any(s.kind in ("check_plan", "check_claim") for s in found), found)

    def test_other_players_reveal_survives_unknown_role_spelling(self):
        self.detector.feed(event(1, kind="phase", reason="night"))
        found = self.detector.feed(event(2, text="он тожемкомимсаром вскрылся с тобой"))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and not s.targets for s in found), found)
        found = self.detector.feed(event(3, text="он не вскрылся"))
        self.assertTrue(any(s.kind == "role_disclosure_denial" for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" for s in found), found)

    def test_explicit_negative_check_command_and_present_being_checked(self):
        self.detector.feed(event(1, kind="phase", reason="night", at=10))
        found = self.detector.feed(event(2, text="не проверяй малого", at=11))
        self.assertTrue(any(s.kind == "check_plan_denial" for s in found), found)
        self.assertFalse(any(s.kind == "check_claim" for s in found), found)
        found = self.detector.feed(event(3, text="нет меня еще и проверяют", at=12))
        self.assertTrue(any(s.kind == "check_mention" and s.targets == ("Аня",) for s in found), found)
        self.assertFalse(any(s.kind == "check_claim" and s.level == "high" for s in found), found)

    def test_answer_to_retraction_question_is_ambiguous_and_keeps_claim(self):
        self.detector.feed(event(1, kind="phase", reason="day", at=10))
        self.detector.feed(event(2, text="я ком", actor="Боря", at=11))
        self.detector.feed(event(3, text="to[Боря] не откатываешь?", at=12))
        found = self.detector.feed(event(4, text="to[Аня] нет", actor="Боря", at=15))
        self.assertTrue(any(s.kind == "ambiguous_answer" and s.linked_index == 3 for s in found), found)
        self.assertTrue(self.detector.claims[("боря", "commissioner")])

    def test_bare_role_with_dispute_and_insulted_citizen_result_are_review(self):
        detector = CriticalInfoDetector(("Аня", "Макарена", "Боря"))
        detector.feed(event(1, kind="phase", reason="day", at=10))
        found = detector.feed(event(2, text="ком, макарена лже", at=11))
        self.assertTrue(any(s.role == "commissioner" and s.level == "review" for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" and s.level == "high" for s in found), found)
        detector.feed(event(3, text="я ком", at=12))
        detector.feed(event(4, kind="phase", reason="night", at=20))
        found = detector.feed(event(5, text="to[Боря] дночиж", at=22))
        self.assertTrue(any(s.kind == "possible_check" and s.level == "review" for s in found), found)

    def test_number_with_unique_nickname_after_police_claim_stays_unresolved(self):
        detector = CriticalInfoDetector(("Аня", "Я прячу свои слезы", "Боря"))
        detector.feed(event(1, kind="phase", reason="day", at=10))
        detector.feed(event(2, text="я ком", at=11))
        detector.feed(event(3, kind="phase", reason="night", at=20))
        found = detector.feed(event(4, text="слезы 2", at=25))
        self.assertTrue(any(s.kind == "possible_check" and not s.targets for s in found), found)
        found = detector.feed(event(5, text="слезы 13", at=26))
        self.assertFalse(any(s.kind == "possible_check" for s in found), found)

    def test_retraction_of_previous_possible_result_is_linked(self):
        detector = CriticalInfoDetector(("Аня", "Боря"))
        detector.feed(event(1, kind="phase", reason="night", at=10))
        detector.feed(event(2, text="Боря всб", at=12))
        found = detector.feed(event(3, text="лже ладно", at=53))
        self.assertTrue(any(s.kind == "ambiguous_retraction" and s.linked_index == 2 for s in found), found)
        other = CriticalInfoDetector(("Аня", "Боря"))
        other.feed(event(1, kind="phase", reason="night", at=10))
        other.feed(event(2, text="Боря всб", at=12))
        other.feed(event(3, text="другой разговор", at=13))
        found = other.feed(event(4, text="лже ладно", at=14))
        self.assertFalse(any(s.kind == "ambiguous_retraction" for s in found), found)


if __name__ == "__main__":
    unittest.main()
