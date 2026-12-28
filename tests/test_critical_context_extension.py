"""Regressions for causal links and carefully scoped uncertain claims."""

import unittest

from core.critical_info import CriticalInfoDetector
from test_critical_info import event


class CriticalContextExtensionTests(unittest.TestCase):
    def test_repeated_self_pronoun_and_unattributed_role_denial(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        claim = d.feed(event(2, text="яя ком", at=11))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "commissioner" for s in claim), claim)
        denial = d.feed(event(3, text="что-то он не ком", at=12))
        self.assertTrue(any(s.kind == "possible_role_denial" and not s.targets for s in denial), denial)
        self.assertTrue(d.claims[("аня", "commissioner")])
        bare = d.feed(event(4, text="не ком конечно", actor="Боря", at=13))
        self.assertTrue(any(s.kind == "possible_role_denial" and s.level == "review" for s in bare), bare)
        self.assertNotIn(("боря", "commissioner"), d.claims)
        question = d.feed(event(5, text="он не ком?", actor="Боря", at=14))
        self.assertFalse(any(s.kind == "possible_role_denial" for s in question), question)

    def test_reported_disclosure_and_denial_do_not_assign_speaker(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day"))
        found = d.feed(event(2, text="ком вскрылся"))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and s.role == "commissioner" for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" for s in found), found)
        denied = d.feed(event(3, text="ком не вскрылся"))
        self.assertTrue(any(s.kind == "role_disclosure_denial" for s in denied), denied)
        question = d.feed(event(4, text="ком вскрылся?"))
        self.assertFalse(any(s.kind == "ambiguous_disclosure" for s in question), question)

    def test_ambiguous_named_fake_dispute_keeps_prior_claim(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day"))
        d.feed(event(2, text="я ком", actor="Боря"))
        found = d.feed(event(3, text="борик лже"))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and not s.targets for s in found), found)
        self.assertTrue(d.claims[("боря", "commissioner")])
        unrelated = CriticalInfoDetector(("Аня", "Боря"))
        unrelated.feed(event(1, kind="phase", reason="day"))
        found = unrelated.feed(event(2, text="рецепт лже"))
        self.assertFalse(any(s.kind == "ambiguous_dispute" for s in found), found)

    def test_check_result_and_word_in_separate_messages_are_linked_at_second(self):
        d = CriticalInfoDetector(("Аня", "Светская львица", "Боря"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, text="львица маф", at=11))
        found = d.feed(event(3, text="прова", at=12))
        self.assertTrue(any(s.kind == "check_claim" and s.linked_index == 2 and s.detected_index == 3
                            and s.level == "review" and not s.targets for s in found), found)
        followup = d.feed(event(4, text="в переход не попал", at=15))
        self.assertTrue(any(s.kind == "check_mention" and s.linked_index == 3 for s in followup), followup)
        other = CriticalInfoDetector(("Аня", "Боря"))
        other.feed(event(1, kind="phase", reason="day", at=10))
        other.feed(event(2, text="врач лечи борю", at=11))
        found = other.feed(event(3, text="прова", at=12))
        self.assertFalse(any(s.kind == "check_claim" and s.linked_index == 2 for s in found), found)

    def test_short_denial_addressed_to_result_author_does_not_change_role(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="я ком", at=11))
        d.feed(event(3, text="to[Боря] босс", at=12))
        found = d.feed(event(4, actor="Боря", text="to[Аня] да нет же", at=16))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and s.linked_index == 3 for s in found), found)
        self.assertTrue(d.claims[("аня", "commissioner")])
        other = CriticalInfoDetector(("Аня", "Боря", "Саша"))
        other.feed(event(1, kind="phase", reason="night", at=10))
        other.feed(event(2, text="to[Боря] босс", at=11))
        found = other.feed(event(3, actor="Боря", text="to[Саша] нет", at=12))
        self.assertFalse(any(s.kind == "ambiguous_dispute" for s in found), found)

    def test_joke_after_role_claim_is_uncertain_not_automatic_cancellation(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, text="я ком", at=11))
        found = d.feed(event(3, text="лан я пошутила", at=20))
        self.assertTrue(any(s.kind == "ambiguous_retraction" and s.linked_index == 2 for s in found), found)
        self.assertTrue(d.claims[("аня", "commissioner")])
        other = CriticalInfoDetector(("Аня", "Боря"))
        other.feed(event(1, kind="phase", reason="day", at=10))
        other.feed(event(2, text="я люблю чай", at=11))
        found = other.feed(event(3, text="я пошутила", at=12))
        self.assertFalse(any(s.kind == "ambiguous_retraction" for s in found), found)

    def test_named_freeze_in_reverse_order_and_found_freeze_do_not_guess_target(self):
        d = CriticalInfoDetector(("Аня", "Крафтверк", "Боря"))
        d.feed(event(1, kind="phase", reason="day"))
        found = d.feed(event(2, text="мороз крафт, я знаю"))
        self.assertTrue(any(s.kind == "freeze_report" and not s.targets for s in found), found)
        found = d.feed(event(3, text="я тебя нашла морозом"))
        self.assertTrue(any(s.kind == "freeze_history" and not s.targets for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" for s in found), found)

    def test_partial_name_role_reports_and_rare_mode_roles(self):
        d = CriticalInfoDetector(("Аня", "Светская львица", "Боря"))
        d.feed(event(1, kind="phase", reason="day"))
        found = d.feed(event(2, text="львица ком"))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "commissioner" and not s.targets for s in found), found)
        found = d.feed(event(3, text="я самурай"))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "samurai" for s in found), found)
        found = d.feed(event(4, text="Боря не самурай"))
        self.assertTrue(any(s.kind in ("role_dispute", "possible_role_denial") and s.role == "samurai" for s in found), found)
        found = d.feed(event(5, text="я самурая пнул"))
        self.assertFalse(any(s.kind == "role_claim" and s.role == "samurai" for s in found), found)

    def test_partial_role_in_preparation_and_following_result_with_filler(self):
        d = CriticalInfoDetector(("Аня", "Светская львица", "медовые котята"))
        d.feed(event(1, kind="phase", reason="prepare", at=10))
        found = d.feed(event(2, text="львица ком", at=11))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "commissioner" for s in found), found)
        d.feed(event(3, kind="phase", reason="day", at=12))
        d.feed(event(4, text="львица маф", at=13))
        d.feed(event(5, text="прова", at=14))
        found = d.feed(event(6, text="котята дочь кстати", at=15))
        self.assertTrue(any(s.kind == "possible_check" and not s.targets for s in found), found)

    def test_role_exposure_and_action_are_reports_not_self_claims(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day"))
        found = d.feed(event(2, text="боря шером спалился"))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and s.role == "sheriff" for s in found), found)
        found = d.feed(event(3, text="кома садят на яке"))
        self.assertTrue(any(s.kind == "action_against_role" and s.role == "commissioner" for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" for s in found), found)
        found = d.feed(event(4, text="кома садят?"))
        self.assertFalse(any(s.kind == "action_against_role" for s in found), found)

    def test_freeze_time_and_negative_answer_to_addressed_freeze(self):
        d = CriticalInfoDetector(("Аня", "Боря", "Маша"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, text="to[Боря] to[Маша] тут мороз", at=11))
        found = d.feed(event(3, actor="Боря", text="to[Аня] нет", at=40))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and s.linked_index == 2 for s in found), found)
        found = d.feed(event(4, text="мороз два дня", at=41))
        self.assertTrue(any(s.kind == "freeze_history" and not s.targets for s in found), found)

    def test_who_has_role_question_and_answer_use_only_prior_context(self):
        d = CriticalInfoDetector(("Аня", "Боря", "Саша"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, text="to[Боря] а ком кто?", at=11))
        found = d.feed(event(3, actor="Боря", text="to[Аня] саша", at=20))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "commissioner" and s.linked_index == 2
                            and not s.targets for s in found), found)
        other = CriticalInfoDetector(("Аня", "Боря", "Саша"))
        other.feed(event(1, kind="phase", reason="day", at=10))
        other.feed(event(2, text="to[Боря] а ком кто?", at=11))
        found = other.feed(event(3, actor="Боря", text="to[Саша] саша", at=20))
        self.assertFalse(any(s.kind == "possible_role" and s.linked_index == 2 for s in found), found)

    def test_likely_keyboard_typo_is_uncertain_and_joke_is_linked(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        found = d.feed(event(2, text="я уом", at=11))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "commissioner" and s.level == "review" for s in found), found)
        self.assertNotIn(("аня", "commissioner"), d.claims)
        found = d.feed(event(3, text="я пошутила", at=20))
        self.assertTrue(any(s.kind == "ambiguous_retraction" and s.linked_index == 2 for s in found), found)
        found = d.feed(event(4, text="я дом", at=21))
        self.assertFalse(any(s.kind == "possible_role" and s.role == "commissioner" for s in found), found)

    def test_check_dispute_and_negated_result_do_not_assert_a_target(self):
        d = CriticalInfoDetector(("Аня", "Боря", "Маша"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        found = d.feed(event(2, text="днарь с провой на мана зачем меня сажать", at=11))
        self.assertTrue(any(s.kind == "check_mention" and not s.targets for s in found), found)
        found = d.feed(event(3, text="они обе лжекают чижом", at=12))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and not s.targets for s in found), found)
        found = d.feed(event(4, text="офис даже не всб", at=13))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and not s.targets for s in found), found)

    def test_claimant_short_unknown_name_result_remains_unresolved(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="я серж", at=11))
        found = d.feed(event(3, text="сердце маф", at=12))
        self.assertTrue(any(s.kind == "possible_check" and not s.targets for s in found), found)
        found = d.feed(event(4, text="мнение маф", at=13))
        self.assertFalse(any(s.kind == "possible_check" for s in found), found)

    def test_multiple_addressed_results_near_boundary_do_not_mix_targets(self):
        d = CriticalInfoDetector(("Аня", "Боря", "Маша"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        found = d.feed(event(2, text="to[Боря] всб и маша мир", at=11))
        self.assertTrue(any(s.kind == "possible_check" and not s.targets and len(s.result_cues) >= 2 for s in found), found)

    def test_check_related_report_and_immediate_freeze_followup_are_uncertain(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="я ком", at=11))
        d.feed(event(3, text="to[Боря] ман", at=12))
        found = d.feed(event(4, text="мана на чижей даю", at=13))
        self.assertTrue(any(s.kind == "check_mention" and not s.targets for s in found), found)
        d.feed(event(5, text="я тебя нашла морозом", at=14))
        found = d.feed(event(6, text="боря сказал, что не он, значит ты", at=15))
        self.assertTrue(any(s.kind == "freeze_history" and s.linked_index == 5 and not s.targets for s in found), found)
        other = CriticalInfoDetector(("Аня", "Боря"))
        other.feed(event(1, kind="phase", reason="day", at=10))
        found = other.feed(event(2, text="боря сказал, что не он, значит ты", at=11))
        self.assertFalse(any(s.kind == "freeze_history" for s in found), found)

    def test_denial_of_maniac_and_reports_of_multiple_commissioners(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day"))
        found = d.feed(event(2, text="я даже не ман"))
        self.assertTrue(any(s.kind == "role_denial" and s.role == "maniac" for s in found), found)
        found = d.feed(event(3, text="сейчас 2 комиссара"))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and s.role == "commissioner" for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" for s in found), found)
        found = d.feed(event(4, text="я мана проверил"))
        self.assertFalse(any(s.kind == "role_claim" and s.role == "maniac" for s in found), found)
        found = d.feed(event(5, text="ман", actor="Боря"))
        self.assertNotIn(("боря", "maniac"), d.claims)

    def test_reported_disclosures_and_refusal_to_give_check(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day"))
        found = d.feed(event(2, text="все танки комами вскрылись"))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and s.role == "commissioner" for s in found), found)
        found = d.feed(event(3, text="прову решила не давать"))
        self.assertTrue(any(s.kind == "check_plan_denial" for s in found), found)
        self.assertFalse(any(s.kind == "check_claim" and s.level == "high" for s in found), found)
        found = d.feed(event(4, text="танки комами вскрылись?"))
        self.assertFalse(any(s.kind == "ambiguous_disclosure" for s in found), found)

    def test_i_as_answer_to_open_question_only_with_prior_self_claim(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, text="я ком", actor="Боря", at=11))
        d.feed(event(3, text="кто еще ком?", at=12))
        found = d.feed(event(4, text="я", actor="Боря", at=15))
        self.assertTrue(any(s.kind == "ambiguous_answer" and s.role == "commissioner" and s.linked_index == 3 for s in found), found)
        other = CriticalInfoDetector(("Аня", "Боря"))
        other.feed(event(1, kind="phase", reason="day", at=10))
        other.feed(event(2, text="кто еще ком?", at=11))
        found = other.feed(event(3, text="я", actor="Боря", at=12))
        self.assertFalse(any(s.kind == "ambiguous_answer" for s in found), found)

    def test_open_question_about_check_then_immediate_yes(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, text="мороз проверили?", at=11))
        found = d.feed(event(3, text="ага", actor="Боря", at=15))
        self.assertTrue(any(s.kind == "check_mention" and s.role == "freeze" and s.linked_index == 2 for s in found), found)
        other = CriticalInfoDetector(("Аня", "Боря"))
        other.feed(event(1, kind="phase", reason="day", at=10))
        other.feed(event(2, text="мороз проверили?", at=11))
        other.feed(event(3, text="привет", at=12))
        found = other.feed(event(4, text="ага", actor="Боря", at=13))
        self.assertFalse(any(s.kind == "check_mention" and s.linked_index == 2 for s in found), found)

    def test_your_false_claim_and_common_noncheck_phrases(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="я ком", actor="Боря", at=11))
        found = d.feed(event(3, text="у вас лже", at=12))
        self.assertTrue(any(s.kind == "ambiguous_dispute" and not s.targets for s in found), found)
        for i, body in enumerate(("to[Боря] не честно! не пинай меня больше!",
                                   "to[Боря] постарайся определить бандита и ходи в него"), 4):
            found = d.feed(event(i, text=body, at=10+i))
            self.assertFalse(any(s.kind == "possible_check" for s in found), (body, found))
        found = d.feed(event(6, text="вместо радости грусть что не маф", at=16))
        self.assertFalse(any(s.kind == "ambiguous_dispute" for s in found), found)

    def test_generic_writing_at_transition_requires_police_claim_for_check_context(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="я прова", at=11))
        found = d.feed(event(3, text="я как раз в переход писал", at=12))
        self.assertFalse(any(s.kind == "check_mention" for s in found), found)
        d.feed(event(4, text="to[Аня] всб прова", at=13))
        found = d.feed(event(5, text="я как раз в переход писал", at=14))
        self.assertFalse(any(s.kind == "check_mention" for s in found), found)

    def test_past_roles_do_not_replace_current_claims(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day"))
        d.feed(event(2, text="я ком"))
        found = d.feed(event(3, text="я раньше был комиссаром"))
        self.assertTrue(any(s.kind == "role_history" and s.role == "commissioner" for s in found), found)
        self.assertTrue(d.claims[("аня", "commissioner")])
        found = d.feed(event(4, text="я не был маньяком"))
        self.assertTrue(any(s.kind == "role_history_denial" and s.role == "maniac" for s in found), found)
        self.assertNotIn(("аня", "maniac"), d.claims)
        found = d.feed(event(5, text="я врачом была"))
        self.assertTrue(any(s.kind == "role_history" and s.role == "doctor" for s in found), found)
        self.assertNotIn(("аня", "doctor"), d.claims)

    def test_colloquial_role_named_self_and_abbreviated_child(self):
        d = CriticalInfoDetector(("Аня", "Ирэн на белой Ауди", "Боря"))
        d.feed(event(1, kind="phase", reason="prepare", at=10))
        found = d.feed(event(2, text="ирэн снова ком", at=11))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "commissioner" for s in found), found)
        found = d.feed(event(3, text="я снова комес, ура", at=12))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "commissioner" for s in found), found)
        found = d.feed(event(4, text="комиссар Аня в деле", at=13))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "commissioner" for s in found), found)
        found = d.feed(event(5, text="я фсб", at=14))
        self.assertTrue(any(s.kind == "role_claim" and s.role == "child" and s.level == "review" for s in found), found)
        found = d.feed(event(6, text="to[Боря] фсб", at=15))
        self.assertFalse(any(s.kind == "role_claim" and s.role == "child" for s in found), found)

    def test_joke_spelling_after_ambiguous_role_and_recent_doctor(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, text="опять ком", at=11))
        found = d.feed(event(3, text="япошутил", at=15))
        self.assertTrue(any(s.kind == "ambiguous_retraction" and s.linked_index == 2 for s in found), found)
        d.feed(event(4, text="я врач", at=20))
        found = d.feed(event(5, text="я шутканул боре в ответ", at=120))
        self.assertTrue(any(s.kind == "ambiguous_retraction" and s.linked_index == 4 for s in found), found)
        self.assertTrue(d.claims[("аня", "doctor")])

    def test_checked_spelling_healing_inflection_and_mafia_self_denial(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        found = d.feed(event(2, text="to[Боря] маняк проверен вот тут", at=11))
        self.assertTrue(any(s.kind in ("check_claim", "check_mention", "possible_check") for s in found), found)
        found = d.feed(event(3, text="еще и мафа лечит сидит", at=12))
        self.assertTrue(any(s.kind == "healing_report" for s in found), found)
        found = d.feed(event(4, text="не маф я не маф!", at=13))
        self.assertTrue(any(s.kind == "role_denial" and s.role == "mafia" for s in found), found)
        found = d.feed(event(5, text="я мафа проверил", at=14))
        self.assertFalse(any(s.kind == "role_claim" and s.role == "mafia" for s in found), found)

    def test_non_delivery_hidden_check_and_question_are_uncertain(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, text="я ком", at=11))
        found = d.feed(event(3, text="прову не давай плиз", at=12))
        self.assertTrue(any(s.kind == "check_plan_denial" for s in found), found)
        d.feed(event(4, text="to[Боря] чиж прова", at=13))
        found = d.feed(event(5, text="это скрытая", at=14))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and s.linked_index == 4 for s in found), found)
        found = d.feed(event(6, text="а зачем нужна была проверка бори?", at=15))
        self.assertTrue(any(s.kind == "check_mention" for s in found), found)
        found = d.feed(event(7, text="to[Боря] тебе прово даю", at=16))
        self.assertTrue(any(s.kind in ("check_mention", "check_plan", "check_claim") for s in found), found)

    def test_immediate_unaddressed_yes_after_result_and_bare_number_filter(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        found = d.feed(event(2, text="1", at=11))
        self.assertFalse(any(s.kind == "possible_check" for s in found), found)
        d.feed(event(3, text="to[Боря] маф", at=12))
        found = d.feed(event(4, text="да...", actor="Боря", at=13))
        self.assertTrue(any(s.kind == "ambiguous_answer" and s.linked_index == 3 for s in found), found)

    def test_self_reveal_and_split_role_then_i_are_linked(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        found = d.feed(event(2, text="по математике вскрываюсь", at=11))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" for s in found), found)
        d.feed(event(3, text="и всб", at=12))
        found = d.feed(event(4, text="я", at=13))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "child" and s.linked_index == 3 for s in found), found)
        self.assertNotIn(("аня", "child"), d.claims)

    def test_reports_of_action_without_check_and_forced_disclosure(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day"))
        for i, body in enumerate(("Боря сел без пров", "Боря без провы садится"), 2):
            found = d.feed(event(i, text=body))
            self.assertTrue(any(s.kind == "check_mention" for s in found), (body, found))
        found = d.feed(event(4, text="этот пас кома вскрыл"))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and s.role == "commissioner" for s in found), found)
        found = d.feed(event(5, text="зачем ком на один голос вскрылся"))
        self.assertTrue(any(s.kind == "ambiguous_disclosure" and s.role == "commissioner" for s in found), found)

    def test_short_name_role_report_in_clause_and_rare_role(self):
        d = CriticalInfoDetector(("Аня", "Скорпион1995", "Sveti"))
        d.feed(event(1, kind="phase", reason="day"))
        found = d.feed(event(2, text="скорп яком уснул, у него клиенты"))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "yakuza" and not s.targets for s in found), found)
        found = d.feed(event(3, text="свети ниндзя, потом и босса найдем"))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "ninja" and not s.targets for s in found), found)

    def test_reported_role_departure_and_unknown_freeze_reference(self):
        d = CriticalInfoDetector(("Аня", "Боря", "Маша"))
        d.feed(event(1, kind="phase", reason="day", at=10))
        d.feed(event(2, text="я мороз", actor="Маша", at=11))
        found = d.feed(event(3, text="ком и серж мертвы", at=12))
        self.assertTrue(any(s.kind == "role_report" for s in found), found)
        found = d.feed(event(4, text="мороз гавера", at=13))
        self.assertTrue(any(s.kind == "freeze_report" and not s.targets for s in found), found)
        found = d.feed(event(5, text="от позешна", at=14))
        self.assertTrue(any(s.kind == "freeze_report" and s.linked_index == 4 for s in found), found)
        found = d.feed(event(6, text="вышел из мороза", actor="Боря", at=15))
        self.assertTrue(any(s.kind == "freeze_ended" and s.level == "review" for s in found), found)
        self.assertNotIn(("боря", "freeze"), d.claims)

    def test_short_joke_and_fact_answer_preserve_uncertainty(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="я ман", at=11))
        found = d.feed(event(3, text="шутка", at=12))
        self.assertTrue(any(s.kind == "ambiguous_retraction" and s.linked_index == 2 for s in found), found)
        self.assertTrue(d.claims[("аня", "maniac")])
        d.feed(event(4, text="Боря ч", at=13))
        found = d.feed(event(5, text="to[Аня] факт", actor="Боря", at=14))
        self.assertTrue(any(s.kind == "ambiguous_answer" and s.linked_index == 4 for s in found), found)

    def test_protect_prior_check_and_correction_do_not_assign_target(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        d.feed(event(2, text="я ком", at=11))
        d.feed(event(3, text="to[Боря] чиж прова", at=12))
        found = d.feed(event(4, text="ман борю не пили", at=13))
        self.assertTrue(any(s.kind == "protection_request" and not s.targets for s in found), found)
        d.feed(event(5, text="я проверила", at=14))
        found = d.feed(event(6, text="а нет", at=15))
        self.assertTrue(any(s.kind == "ambiguous_retraction" and s.linked_index == 5 for s in found), found)

    def test_check_result_and_answer_questions_with_unknown_subjects(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="night", at=10))
        found = d.feed(event(2, text="to[Боря] честная пихта", at=11))
        self.assertTrue(any(s.kind == "weak_check" and not s.targets for s in found), found)
        d.feed(event(3, text="так ты маф прова", at=12))
        d.feed(event(4, text="я?", actor="Боря", at=13))
        found = d.feed(event(5, text="да", at=14))
        self.assertTrue(any(s.kind == "check_mention" and s.linked_index == 4 for s in found), found)
        found = d.feed(event(6, text="я ман кого?", at=15))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "maniac" for s in found), found)

    def test_role_activity_and_addressed_praise_do_not_infer_self_role(self):
        d = CriticalInfoDetector(("Аня", "Боря"))
        d.feed(event(1, kind="phase", reason="day"))
        found = d.feed(event(2, text="дочь досадит потом кого надо"))
        self.assertTrue(any(s.kind == "role_report" and s.role == "child" and not s.targets for s in found), found)
        found = d.feed(event(3, text="to[Боря] крутой ком"))
        self.assertTrue(any(s.kind == "possible_role" and s.role == "commissioner" and not s.targets for s in found), found)
        self.assertFalse(any(s.kind == "role_claim" for s in found), found)


if __name__ == "__main__":
    unittest.main()
