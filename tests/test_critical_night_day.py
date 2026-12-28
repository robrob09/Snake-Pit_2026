"""Causal day/night evidence, competing reports, and contextual denials."""

import unittest
from dataclasses import replace

from core.critical_info import CriticalInfoDetector
from test_critical_info import event


class CriticalNightDayTests(unittest.TestCase):
    def setUp(self):
        self.detector = CriticalInfoDetector(("Аня", "Боря", "Маша", "Крыса"))

    def test_claimant_short_results_are_considered_late_in_night_and_day(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="я серж", at=11))
        found = d.feed(event(3, text="крыса чиж", at=70))
        self.assertTrue(any(s.kind in ("possible_check", "weak_check") for s in found), found)
        found = d.feed(event(4, text="маф)", at=80))
        self.assertTrue(any(s.kind == "weak_check" and not s.targets for s in found), found)
        d.feed(event(5, kind="phase", reason="day", at=90))
        found = d.feed(event(6, text="заяц и крыса чижи", at=160))
        self.assertTrue(any(s.kind in ("possible_check", "weak_check") and not s.targets for s in found), found)
        found = d.feed(event(7, text="все остальные мне чижи", at=161))
        self.assertTrue(any(s.kind == "possible_check" and not s.targets for s in found), found)
        found = d.feed(event(8, text="все чижи закрывают за мной", at=162))
        self.assertFalse(any(s.kind == "possible_check" and s.reason.startswith("role claimant gives a group") for s in found), found)

    def test_preclaim_night_statement_is_reconsidered_only_at_public_disclosure(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        before = d.feed(event(2, text="маф", at=50))
        self.assertFalse(any(s.kind == "retrospective_check_candidate" for s in before), before)
        d.feed(event(3, kind="phase", reason="day", at=60))
        found = d.feed(event(4, text="я ком", at=70))
        retro = [s for s in found if s.kind == "retrospective_check_candidate"]
        self.assertTrue(any(s.event_index == 2 and s.detected_index == 4 and s.level == "review" for s in retro), found)
        repeated = d.feed(event(5, text="я ком", at=71))
        self.assertFalse(any(s.kind == "retrospective_check_candidate" and s.event_index == 2 for s in repeated), repeated)

    def test_public_role_departure_can_reconsider_but_hidden_rows_cannot(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="маф", at=50))
        hidden = replace(event(3, kind="death", target="Аня", at=60, night_detail=True), role="commissioner")
        self.assertEqual(d.feed(hidden), ())
        other = d.feed(event(4, text="Боря ком", at=61))
        self.assertFalse(any(s.kind == "retrospective_check_candidate" for s in other), other)
        public = replace(event(5, kind="jail", target="Аня", at=62), role="commissioner")
        found = d.feed(public)
        self.assertTrue(any(s.kind == "retrospective_check_candidate" and s.event_index == 2
                            and s.detected_index == 5 for s in found), found)

    def test_conflicting_reports_keep_both_versions_and_do_not_choose_truth(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        first = d.feed(event(2, text="to[Боря] маф", at=12))
        d.feed(event(3, kind="close", at=16))
        second = d.feed(event(4, text="to[Боря] чиж", at=20))
        self.assertTrue(any(s.kind == "possible_check" for s in first), first)
        self.assertTrue(any(s.kind == "possible_check" for s in second), second)
        self.assertTrue(any(s.kind == "check_conflict" and s.linked_index == 2
                            and s.event_index == 4 and s.level == "review" for s in second), second)
        self.assertFalse(any(s.kind == "check_conflict" for s in d.feed(event(5, text="to[Маша] чиж", at=21))))

    def test_role_denial_with_following_clause_is_not_a_positive_claim(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        found = d.feed(event(2, text="не ком........ но там маф", at=11))
        self.assertTrue(any(s.kind == "possible_role_denial" and s.role == "commissioner" for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" and s.role == "commissioner" for s in found), found)
        found = d.feed(event(3, text="не ком. не хочу умереть, хочу искать мафию", at=12))
        self.assertTrue(any(s.kind == "possible_role_denial" and s.role == "commissioner" for s in found), found)

    def test_self_denial_with_colloquial_particle(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, text="я ком", at=11))
        found = d.feed(event(3, text="to[Боря] певец такой есть, я ж не ком там какой-то", at=12))
        self.assertTrue(any(s.kind == "role_denial" and s.role == "commissioner" for s in found), found)
        self.assertFalse(d.claims[("аня", "commissioner")])
        question = d.feed(event(4, text="я ж не ком какой?", at=13))
        self.assertFalse(any(s.kind == "role_denial" for s in question), question)

    def test_pronoun_result_after_addressed_check_request_stays_unresolved(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="commissioner", at=10))
        d.feed(event(2, actor="Боря", text="to[Аня] крысу провай", at=11))
        d.feed(event(3, kind="phase", reason="night", at=20))
        found = d.feed(event(4, text="маф она", at=21))
        self.assertTrue(any(s.kind == "weak_check" and s.linked_index == 2 and not s.targets for s in found), found)
        unrelated = d.feed(event(5, actor="Маша", text="маф она", at=22))
        self.assertFalse(any(s.kind == "weak_check" and s.linked_index == 2 for s in unrelated), unrelated)
        later = d.feed(event(6, text="маф она", at=52))
        self.assertFalse(any(s.kind == "weak_check" and s.linked_index == 2 for s in later), later)

    def test_negated_request_does_not_create_followup_context(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, actor="Боря", text="to[Аня] не проверь крысу", at=11))
        found = d.feed(event(3, text="маф она", at=12))
        self.assertFalse(any(s.kind == "weak_check" and s.linked_index == 2 for s in found), found)

    def test_addressed_result_then_names_anywhere_in_phase_has_no_guessed_targets(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        found = d.feed(event(2, text="to[Боря] чиж ну маша и крыса", at=90))
        self.assertTrue(any(s.kind == "weak_check" and not s.targets for s in found), found)
        question = d.feed(event(3, text="to[Боря] чиж ну маша и крыса?", at=91))
        self.assertFalse(any(s.kind == "weak_check" and s.reason.startswith("addressed result followed") for s in question), question)

    def test_distorted_dispute_and_next_abbreviated_result_are_linked(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        dispute = d.feed(event(2, text="ЛЖОООО", at=11))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and not s.targets for s in dispute), dispute)
        result = d.feed(event(3, text="КРЫСА МАФ", at=13))
        self.assertTrue(any(s.kind == "weak_check" and s.linked_index == 2 and not s.targets for s in result), result)
        later = d.feed(event(4, text="КРЫСА МАФ", at=45))
        self.assertFalse(any(s.kind == "weak_check" and s.linked_index == 2 for s in later), later)

    def test_repeated_indirect_question_has_ambiguous_contextual_answer(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, actor="Боря", text="to[Аня] я спросил в чате чиж ли тьы", at=11))
        d.feed(event(3, text="хочу сыграть с машей", at=12))
        found = d.feed(event(4, text="to[Боря] ну да", at=20))
        self.assertTrue(any(s.kind == "ambiguous_answer" and s.role == "honest" and s.linked_index == 2 for s in found), found)
        self.assertNotIn(("аня", "honest"), d.claims)

    def test_you_result_completes_only_recent_addressed_check_context(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        unrelated = d.feed(event(2, text="to[Боря] тебя чижом", at=11))
        self.assertFalse(any(s.kind == "possible_check" and s.linked_index for s in unrelated), unrelated)
        d.feed(event(3, text="to[Боря] ты у него прова чиж", at=12))
        found = d.feed(event(4, text="to[Боря] тебя чижом", at=20))
        self.assertTrue(any(s.kind == "possible_check" and s.linked_index == 3 and s.targets == ("Боря",) for s in found), found)

    def test_colloquial_reports_and_manka_remain_uncertain(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        manka = d.feed(event(2, text="to[Боря] манка", at=11))
        self.assertTrue(any(s.kind == "weak_check" and not s.targets and s.level == "review" for s in manka), manka)
        report = d.feed(event(3, text="я машу мафом давала", at=12))
        self.assertTrue(any(s.kind == "check_mention" and not s.targets for s in report), report)
        report = d.feed(event(4, text="боря по мне машу провнул", at=13))
        self.assertTrue(any(s.kind == "check_mention" and not s.targets for s in report), report)
        unrelated = d.feed(event(5, text="сегодня была вкусная манка", at=14))
        self.assertFalse(any(s.kind == "weak_check" and "манка" in s.reason for s in unrelated), unrelated)

    def test_colloquial_role_disclosures_do_not_assign_group_targets(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        found = d.feed(event(2, text="яы ком", at=11))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "commissioner" for s in found), found)
        self.assertNotIn(("аня", "commissioner"), d.claims)
        group = d.feed(event(3, text="to[Боря] to[Маша] всб", at=12))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "child" for s in group), group)
        self.assertFalse(any(s.kind == "possible_check" and s.targets == ("Боря", "Маша") for s in group), group)
        guard = d.feed(event(4, text="to[Боря] to[Маша] тело", at=13))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "guard" and not s.targets for s in guard), guard)
        child = d.feed(event(5, text="to[Боря] всб так то", at=14))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "child" for s in child), child)

    def test_partial_named_denial_absent_checks_and_joined_words_remain_unverified(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="prepare", at=10))
        joined = d.feed(event(2, text="мирокнеком", at=11))
        self.assertTrue(any(s.kind == "possible_role_denial" and s.role == "commissioner" for s in joined), joined)
        mafia = d.feed(event(3, text="я маф получается", at=12))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "mafia" for s in mafia), mafia)
        d.feed(event(4, kind="phase", reason="day", at=13))
        named = d.feed(event(5, text="ну и санька не ком", at=14))
        self.assertTrue(any(s.kind == "possible_role_denial" and s.role == "commissioner" and not s.targets for s in named), named)
        absent = d.feed(event(6, text="пров не было", at=15))
        self.assertTrue(any(s.kind == "check_mention" for s in absent), absent)
        self.assertNotIn(("аня", "commissioner"), d.claims)

    def test_doctor_refusal_continuation_does_not_cancel_doctor_claim(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="я врач", at=11))
        refusal = d.feed(event(3, text="я не лечу", at=12))
        self.assertTrue(any(s.kind == "healing_report" and s.role == "doctor" for s in refusal), refusal)
        continuation = d.feed(event(4, text="никого", at=14))
        self.assertTrue(any(s.kind == "healing_report" and s.linked_index == 3 for s in continuation), continuation)
        self.assertTrue(d.claims[("аня", "doctor")])

    def test_repeat_result_and_dispute_keep_prior_context_without_guesses(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="прова ман", at=11))
        called = d.feed(event(3, text="to[Боря] маньяк сажаем!", at=12))
        self.assertTrue(any(s.kind == "weak_check" and s.linked_index == 2 and not s.targets for s in called), called)
        repeated = d.feed(event(4, text="боря ман пооаереный", at=13))
        self.assertTrue(any(s.kind == "weak_check" and not s.targets for s in repeated), repeated)
        dispute = d.feed(event(5, actor="Боря", text="to[Аня] тут лже", at=14))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and not s.targets for s in dispute), dispute)

    def test_self_reveal_and_addressed_question_with_temporal_particle(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        found = d.feed(event(2, text="я тут один ком", at=11))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "commissioner" for s in found), found)
        d.feed(event(3, actor="Боря", text="to[Аня] ты снова мороз?", at=12))
        answer = d.feed(event(4, text="to[Боря] да", at=15))
        self.assertTrue(any(s.kind in ("role_claim", "ambiguous_answer") and s.role == "freeze" and s.linked_index == 3 for s in answer), answer)

    def test_freeze_past_denial_current_continuation_and_typo_remain_uncertain(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        denied = d.feed(event(2, text="не морозили меня, вы чо", at=11))
        self.assertTrue(any(s.kind == "freeze_history_denial" and s.role == "freeze" for s in denied), denied)
        self.assertNotIn(("аня", "freeze"), d.claims)
        now = d.feed(event(3, text="мороз сейчас", at=12))
        self.assertTrue(any(s.kind == "freeze_report" and not s.targets for s in now), now)
        continued = d.feed(event(4, text="мороз сохранился", at=13))
        self.assertTrue(any(s.kind == "freeze_report" and not s.targets for s in continued), continued)
        typo = d.feed(event(5, text="боря чиж, маша млроз", at=14))
        self.assertTrue(any(s.kind == "freeze_report" and not s.targets and "one-edit" in s.reason for s in typo), typo)

    def test_elongated_child_and_colloquial_maniac_are_possible_statements(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        child = d.feed(event(2, text="to[Боря] дочььььььь", at=11))
        self.assertTrue(any(s.kind == "possible_check" for s in child), child)
        maniac = d.feed(event(3, text="я манечка", at=12))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "maniac" for s in maniac), maniac)
        mafia = d.feed(event(4, text="я маф, сдаюсь", at=13))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "mafia" for s in mafia), mafia)

    def test_reported_check_intention_denials_and_past_disclosure_remain_unresolved(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        request = d.feed(event(2, text="to[Боря] лжекнешь что маша маф?", at=11))
        self.assertTrue(any(s.kind == "check_mention" for s in request), request)
        being_checked = d.feed(event(3, text="маша проверяется", at=12))
        self.assertTrue(any(s.kind == "check_mention" and not s.targets for s in being_checked), being_checked)
        denied = d.feed(event(4, text="маша не дочь", at=13))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and not s.targets for s in denied), denied)
        false_claim = d.feed(event(5, text="to[Боря] не я лжекала тут", at=14))
        self.assertTrue(any(s.kind == "ambiguous_dispute" for s in false_claim), false_claim)
        narrative = d.feed(event(6, text="мне боря еще раз скажу, вскрылся комом (зачем на чиже?), я его равняла", at=15))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and s.role == "commissioner" for s in narrative), narrative)

    def test_partial_role_denial_and_counted_group_do_not_guess_persons(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        denied = d.feed(event(2, text="ну кстати боря не ком", at=11))
        self.assertTrue(any(s.kind == "possible_role_denial" and not s.targets for s in denied), denied)
        group = d.feed(event(3, text="to[Боря] to[Маша] дыв мира", at=12))
        self.assertTrue(any(s.kind == "weak_check" and not s.targets for s in group), group)

    def test_ordinary_chat_does_not_become_a_check(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        for index, phrase in enumerate(("to[Боря] и чтж", "интересная игра за чижа",
                                        "to[Боря] посмотрю когда тебя маф сажал"), 2):
            found = d.feed(event(index, text=phrase, at=10+index))
            self.assertFalse(any(s.kind in ("possible_check", "check_claim") for s in found), (phrase, found))

    def test_role_addressed_protection_after_speaker_check_remains_a_request(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="первая прова труп", at=11))
        d.feed(event(3, kind="phase", reason="day", at=20))
        request = d.feed(event(4, text="ман не бей меня", at=23))
        self.assertTrue(any(s.kind == "protection_request" and s.linked_index == 2 for s in request), request)
        self.assertFalse(any(s.kind == "role_claim" for s in request), request)
        unrelated = d.feed(event(5, actor="Боря", text="ман не бей меня", at=24))
        self.assertFalse(any(s.kind == "protection_request" and s.linked_index == 2 for s in unrelated), unrelated)

    def test_multiclause_addressed_result_and_role_typo_are_independent_candidates(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        found = d.feed(event(2, text="to[Боря] маф а маша пророк блин я реально комг", at=11))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "commissioner" for s in found), found)
        self.assertTrue(any(s.kind == "possible_check" and s.targets == ("Боря",) and s.level == "review" for s in found), found)
        self.assertNotIn(("аня", "commissioner"), d.claims)

    def test_check_conjugations_separate_plans_requests_denials_and_other_objects(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        plan = d.feed(event(2, text="провну боря", at=11))
        self.assertTrue(any(s.kind == "check_plan" and s.targets == ("Боря",) for s in plan), plan)
        ongoing = d.feed(event(3, text="проваю машу если чиж сажайте крысу", at=12))
        self.assertTrue(any(s.kind == "check_plan" for s in ongoing), ongoing)
        request = d.feed(event(4, text="боря провайте", at=13))
        self.assertTrue(any(s.kind == "check_request" and not s.targets for s in request), request)
        denied = d.feed(event(5, text="не провайте", at=14))
        self.assertTrue(any(s.kind == "check_plan_denial" for s in denied), denied)
        self.assertFalse(any(s.kind in ("check_plan", "check_request", "check_claim") for s in denied), denied)
        denied_current = d.feed(event(6, text="не проверяю борю", at=15))
        self.assertTrue(any(s.kind == "check_plan_denial" for s in denied_current), denied_current)
        non_game = d.feed(event(7, text="проверяю почту", at=16))
        self.assertFalse(any(s.kind in ("check_plan", "check_claim", "check_request") for s in non_game), non_game)
        ambiguous = d.feed(event(8, text="to[Боря] тебя провал, чтоб ты порешал дела", at=17))
        self.assertTrue(any(s.kind == "check_mention" and s.level == "review" for s in ambiguous), ambiguous)
        failure = d.feed(event(9, text="ну это провал да", at=18))
        self.assertFalse(any(s.kind in ("check_mention", "check_plan", "check_claim") for s in failure), failure)
        stretched = d.feed(event(10, text="крыса маф проваааа", at=19))
        self.assertTrue(any(s.kind == "check_mention" for s in stretched), stretched)

    def test_dispute_of_addressed_claim_and_contextual_agreement(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, actor="Боря", text="to[Аня] я ком", at=11))
        found = d.feed(event(3, text="to[Боря] врешь наверняка", at=12))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and s.linked_index == 2 for s in found), found)
        self.assertTrue(d.claims[("боря", "commissioner")])
        d.feed(event(4, actor="Боря", text="to[Аня] я не маф", at=13))
        found = d.feed(event(5, text="to[Боря] я тоже. тогда держимся", at=14))
        self.assertTrue(any(s.kind == "ambiguous_answer" and s.role == "mafia" and s.linked_index == 4 for s in found), found)
        self.assertNotIn(("аня", "mafia"), d.claims)

    def test_role_reference_check_delivery_and_past_attack_remain_uncertain(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day"))
        found = d.feed(event(2, text="боря лжеком"))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and s.role == "commissioner" for s in found), found)
        found = d.feed(event(3, text="маня ну даю там чижа, нафиг там бить"))
        self.assertTrue(any(s.kind == "check_mention" and not s.targets for s in found), found)
        found = d.feed(event(4, text="жаль что спасти не могу никого как врач"))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "doctor" for s in found), found)
        found = d.feed(event(5, text="я добил врача"))
        self.assertTrue(any(s.kind == "action_against_role" and s.role == "doctor" for s in found), found)

    def test_short_unresolved_name_role_does_not_assign_identity(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day"))
        found = d.feed(event(2, text="септа ком"))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "commissioner" and not s.targets for s in found), found)
        found = d.feed(event(3, text="стоп ком"))
        self.assertFalse(any(s.kind == "possible_role" and s.reason.startswith("unresolved name") for s in found), found)

    def test_reported_belief_and_future_freeze_are_not_current_claims(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        belief = d.feed(event(2, text="они подумали что я ком", at=11))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "commissioner" for s in belief), belief)
        self.assertFalse(any(s.kind == "role_claim" and s.role == "commissioner" for s in belief), belief)
        self.assertNotIn(("аня", "commissioner"), d.claims)
        future = d.feed(event(3, text="я мороз будущий", at=12))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "freeze" for s in future), future)
        self.assertNotIn(("аня", "freeze"), d.claims)

    def test_negative_check_plan_and_contextual_self_request(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        prohibition = d.feed(event(2, actor="Боря", text="Крысу не проверять больше", at=11))
        self.assertTrue(any(s.kind == "check_plan_denial" for s in prohibition), prohibition)
        self.assertFalse(any(s.kind == "check_plan" for s in prohibition), prohibition)
        followup = d.feed(event(3, text="меня давай", at=15))
        self.assertTrue(any(s.kind == "check_request" and s.targets == ("Аня",) and s.linked_index == 2 for s in followup), followup)
        d.feed(event(4, actor="Боря", text="привет", at=16))
        unrelated = d.feed(event(5, text="меня давай", at=17))
        self.assertFalse(any(s.kind == "check_request" and s.linked_index for s in unrelated), unrelated)

    def test_short_child_denial_after_prompt_does_not_assign_addressee(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, actor="Боря", text="to[Аня] скажи уже громко сын", at=11))
        found = d.feed(event(3, text="to[Боря] не сын(", at=20))
        self.assertTrue(any(s.kind == "possible_role_denial" and s.role == "child" and s.linked_index == 2 for s in found), found)
        self.assertFalse(any(s.kind == "possible_check" and s.targets == ("Боря",) for s in found), found)
        self.assertNotIn(("аня", "child"), d.claims)

    def test_phonetic_nickname_candidates_are_unique_and_never_confirmed(self):
        d = CriticalInfoDetector(("Аня", "Macarena", "sheqq"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        named = d.feed(event(2, text="Макар чиж прова", at=11))
        self.assertTrue(any(s.kind == "possible_check" and s.targets == ("Macarena",)
                            and s.target_basis == "approximate_name_unique" and s.level == "review" for s in named), named)
        d.feed(event(3, text="to[sheqq] чч", at=12))
        shorthand = d.feed(event(4, text="Шек ман", at=40))
        self.assertTrue(any(s.kind in ("weak_check", "possible_check") and s.targets == ("sheqq",)
                            and s.target_basis == "approximate_name_unique" and s.linked_index == 3 for s in shorthand), shorthand)
        unrelated = d.feed(event(5, text="убей мафию", at=41))
        self.assertFalse(any(s.kind == "weak_check" and s.reason.startswith("name-like fragment") for s in unrelated), unrelated)
        ambiguous = CriticalInfoDetector(("Аня", "sheq", "sheqq"))
        ambiguous.feed(event(1, kind="phase", reason="day", at=10))
        ambiguous.feed(event(2, text="to[sheq] чч", at=11))
        found = ambiguous.feed(event(3, text="Шек ман", at=12))
        self.assertFalse(any(s.targets and s.target_basis == "approximate_name_unique" for s in found), found)

    def test_check_typo_and_lie_admission_keep_their_context_uncertain(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        typo = d.feed(event(2, text="to[Боря] так т провркв", at=11))
        self.assertTrue(any(s.kind == "check_mention" and s.targets == ("Боря",) for s in typo), typo)
        correction = d.feed(event(3, text="to[Боря] прости я лжу", at=40))
        self.assertTrue(any(s.kind == "ambiguous_retraction" and s.linked_index == 2 for s in correction), correction)
        hidden = d.feed(event(4, text="даю непонятные скрытые", at=41))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" for s in hidden), hidden)
        ordinary = d.feed(event(5, text="даю непонятные советы", at=42))
        self.assertFalse(any(s.kind == "ambiguous_disclosure" for s in ordinary), ordinary)

    def test_freeze_emoji_uses_earlier_public_context_only(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        ordinary = d.feed(event(2, actor="Боря", text="to[Аня] {dedmoroz}", at=11))
        self.assertFalse(any(s.kind == "freeze_report" for s in ordinary), ordinary)
        d.feed(event(3, text="я в морозе", at=12))
        emoji = d.feed(event(4, actor="Боря", text="to[Аня] {dedmoroz}", at=13))
        self.assertTrue(any(s.kind == "freeze_report" and s.targets == ("Аня",) and s.linked_index == 3 for s in emoji), emoji)

    def test_indirect_checks_keep_reported_result_and_cautious_target(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        reported = d.feed(event(2, text="ну раз боря за чижа от кома", at=11))
        self.assertTrue(any(s.kind == "check_mention" and s.targets == ("Боря",)
                            and any(c.family == "honest" for c in s.result_cues) for s in reported), reported)
        own = d.feed(event(3, text="я же чиж у второго кома значит он лжеком", at=12))
        self.assertTrue(any(s.kind == "check_mention" and s.targets == ("Аня",)
                            and any(c.family == "honest" for c in s.result_cues) for s in own), own)
        man = d.feed(event(4, text="всб нет, сам труп и мана дал", at=13))
        self.assertTrue(any(s.kind == "check_mention" and any(c.family == "maniac" for c in s.result_cues) for s in man), man)
        self.assertFalse(any(s.kind == "check_claim" and s.targets for s in man), man)
        self_result = d.feed(event(5, text="ну я еще и прова", at=14))
        self.assertTrue(any(s.kind == "check_claim" and s.targets == ("Аня",) for s in self_result), self_result)

    def test_slang_and_later_named_result_keep_ambiguity_and_prior_context(self):
        d = CriticalInfoDetector(("Аня", "oleg_nvrsk", "Macarena", "Sansara"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        normal = d.feed(event(2, text="олег нормис!!!!!прова", at=11))
        self.assertTrue(any(s.kind == "possible_check" and s.targets == ("oleg_nvrsk",)
                            and any(c.family == "ambiguous" for c in s.result_cues) for s in normal), normal)
        d.feed(event(3, text="макар чиж прова", at=12))
        later = d.feed(event(4, text="санса май", at=220))
        self.assertTrue(any(s.kind == "possible_check" and s.targets == ("Sansara",)
                            and s.linked_index == 3 and any(c.family == "ambiguous" for c in s.result_cues) for s in later), later)
        late = d.feed(event(5, text="санса маф", at=620))
        self.assertFalse(any(s.kind == "possible_check" and s.reason.startswith("possible named result after") for s in late), late)

    def test_short_name_as_result_and_one_edit_role_name_stay_review_only(self):
        d = CriticalInfoDetector(("Аня", "Харт", "чичич"))
        d.feed(event(1, kind="phase", reason="commissioner", at=10))
        result = d.feed(event(2, text="харт за ч", at=11))
        self.assertTrue(any(s.kind == "possible_check" and s.targets == ("Харт",) and s.level == "review"
                            and any(c.family == "honest" for c in s.result_cues) for s in result), result)
        role = d.feed(event(3, text="чичик ком", at=12))
        self.assertTrue(any(s.kind == "possible_role" and s.targets == ("чичич",)
                            and s.target_basis == "approximate_name_unique" and s.level == "review" for s in role), role)
        self.assertNotIn(("аня", "commissioner"), d.claims)

    def test_role_question_with_intervening_claim_and_reciprocal_answer(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, actor="Боря", text="to[Аня] снова ком?:)", at=11))
        d.feed(event(3, text="коооом", at=12))
        answer = d.feed(event(4, text="to[Боря] да", at=15))
        self.assertTrue(any(s.role == "commissioner" and s.linked_index == 2 for s in answer), answer)
        d.feed(event(5, actor="Боря", text="to[Аня] ты маф?", at=16))
        answer = d.feed(event(6, text="to[Боря] нет, а ты?", at=17))
        self.assertTrue(any(s.kind == "ambiguous_answer" and s.role == "mafia" and s.linked_index == 5 for s in answer), answer)
        reverse = d.feed(event(7, actor="Боря", text="to[Аня] ия нет", at=18))
        self.assertTrue(any(s.kind == "ambiguous_answer" and s.role == "mafia" and s.linked_index == 6 for s in reverse), reverse)

    def test_guard_lawyer_and_third_party_roles_stay_separate(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="day", at=10))
        bodyguard = d.feed(event(2, text="=====ТЕЛО=====", at=11))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "guard" for s in bodyguard), bodyguard)
        denied = d.feed(event(3, text="я не тело", at=12))
        self.assertTrue(any(s.kind == "possible_role_denial" and s.role == "guard" for s in denied), denied)
        role = d.feed(event(4, text="я адв", at=13))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "lawyer" for s in role), role)
        reported = d.feed(event(5, text="to[Боря] ты серж", at=14))
        self.assertTrue(any(s.kind == "role_report" and s.role == "sergeant" and s.targets == ("Боря",) for s in reported), reported)
        self.assertFalse(any(s.kind == "possible_check" and s.targets == ("Боря",) for s in reported), reported)
        self.assertNotIn(("аня", "sergeant"), d.claims)

    def test_addressed_check_result_crosses_punctuation_without_losing_cues(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        for index, text in enumerate(("to[Боря] чиж. проверка. чиж.", "to[Маша] чиж, настоящая прова"), 2):
            found = d.feed(event(index, text=text, at=10 + index))
            target = "Боря" if index == 2 else "Маша"
            self.assertTrue(any(s.kind == "possible_check" and s.targets == (target,)
                                and any(c.family == "honest" for c in s.result_cues) for s in found), found)
        quoted = d.feed(event(4, text="to[Боря] ты первый написал. Я ошибся крыса не мирный", at=14))
        self.assertTrue(any(s.kind == "quoted_information" and s.targets == ("Крыса",)
                            and any(c.family == "honest" and c.negated for c in s.result_cues) for s in quoted), quoted)
        self.assertFalse(any(s.kind == "role_claim" for s in quoted), quoted)

    def test_missing_verb_refusal_and_targeted_check_plan_keep_context(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="commissioner", at=10))
        first = d.feed(event(2, actor="Боря", text="меня не провай", at=11))
        self.assertTrue(any(s.kind == "check_plan_denial" and s.targets == ("Боря",) for s in first), first)
        reply = d.feed(event(3, text="to[Боря] тебя не буду)", at=15))
        self.assertTrue(any(s.kind == "check_plan_denial" and s.targets == ("Боря",) and s.linked_index == 2 for s in reply), reply)
        request = d.feed(event(4, text="проверяй крысу", at=16))
        self.assertTrue(any(s.kind == "check_request" and s.targets == ("Крыса",)
                            and s.target_basis == "approximate_name_unique" for s in request), request)
        d.feed(event(5, kind="phase", reason="prepare", at=17))
        planned = d.feed(event(6, text="решу кого проверю", at=18))
        self.assertTrue(any(s.kind == "check_plan" for s in planned), planned)
        denied = d.feed(event(7, text="не буду проверят борю", at=19))
        self.assertTrue(any(s.kind == "check_plan_denial" for s in denied), denied)

    def test_later_alias_question_is_only_a_delayed_candidate(self):
        d = CriticalInfoDetector(("Аня", "Пряник", "Сурикаты"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        original = d.feed(event(2, text="сук чиж", at=12))
        self.assertFalse(any(s.targets == ("Сурикаты",) for s in original), original)
        question = d.feed(event(3, actor="Пряник", text="сук это сурик?", at=20))
        self.assertTrue(any(s.kind == "retrospective_check_candidate" and s.event_index == 2 and s.detected_index == 3
                            and s.targets == ("Сурикаты",) and s.target_basis == "later_alias_question" for s in question), question)

    def test_freeze_continuations_do_not_guess_when_multiple_deaths(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, kind="death", target="Боря", at=11))
        reported = d.feed(event(3, text="он в морозе помер", at=12))
        self.assertTrue(any(s.kind == "freeze_history" and s.targets == ("Боря",) and s.linked_index == 2 for s in reported), reported)
        d.feed(event(4, kind="death", target="Маша", at=13))
        ambiguous = d.feed(event(5, text="она в морозе померла", at=14))
        self.assertFalse(any(s.kind == "freeze_history" and s.targets for s in ambiguous), ambiguous)

    def test_ordinary_actions_and_role_words_do_not_become_checks(self):
        d = self.detector
        d.feed(event(1, kind="phase", reason="boss", at=10))
        for index, text in enumerate(("ого бандитка", "а вы чижа посадили, это красиво?", "боря чижей бить предлагает", "машу убей шер"), 2):
            found = d.feed(event(index, text=text, at=10 + index))
            self.assertFalse(any(s.kind == "possible_check" for s in found), (text, found))


if __name__ == "__main__":
    unittest.main()
