import gzip
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import analyze_critical_corpus as analysis
import mine_transition_delays as transitions
import mine_critical_misses as misses
import mine_critical_contrast as contrast
import mine_typo_candidates as typo_candidates
from test_log_parser import page, system


class CriticalCorpusAnalysisTests(unittest.TestCase):
    def test_phrase_contrast_window_uses_only_matching_strata(self):
        near, late = ("ul1", "night", "0-5"), ("ul1", "night", "16-30")
        totals = (Counter({near: 10, late: 5}), Counter({near: 20, late: 10}))
        counts = (Counter({(near, "маф"): 3, (late, "маф"): 4}),
                  Counter({(near, "маф"): 2, (late, "маф"): 5}))
        result = contrast.summarize_strata(totals, counts, [near], "маф")
        self.assertEqual((result["proxy_game_strata"], result["control_game_strata"]), (3, 2))
        self.assertEqual((result["proxy_total"], result["control_total"]), (10, 20))
        self.assertEqual(result["expected_under_controls"], 1.19)
        self.assertIsNone(contrast.summarize_strata(totals, counts, [], "маф")["descriptive_lift"])

    def test_one_edit_discovery_excludes_exact_and_two_edit_words(self):
        for word in ("чиэ", "счиж", "чи", "чжи"):
            self.assertTrue(typo_candidates.one_edit(word, "чиж"), word)
        for word in ("чиж", "кот", "ч"):
            self.assertFalse(typo_candidates.one_edit(word, "чиж"), word)

    def test_index_preserves_source_and_later_detection_of_a_whisper(self):
        rows = [system("59:00", "Наступила ночь. Ход босса."),
                system("59:20", "Анна что-то шепнула Борис."),
                system("59:24", "Ход мафии.")]
        data = page(rows, game_id=101, finished=True).encode("utf-8")
        with TemporaryDirectory() as directory:
            corpus = Path(directory)
            path = corpus / "html" / "0" / "101.html.gz"
            path.parent.mkdir(parents=True)
            path.write_bytes(gzip.compress(data))
            with patch.object(analysis, "CORPUS", corpus):
                result = analysis.analyze_batch(([(101, sha256(data).hexdigest(), "2026-07-14")], True))
        counts, _, _, _, _, _, games, signals, errors = result
        self.assertFalse(errors)
        self.assertEqual((counts["games"], len(games)), (1, 1))
        whisper, = [item for item in signals if item[8] == "transition_whisper"]
        self.assertLess(whisper[1], whisper[2])
        self.assertEqual((whisper[3], whisper[4]), (3560, 3564))
        self.assertEqual(json.loads(whisper[10]), ["Борис"])
        self.assertTrue(any(row[1] == "whisper" for row in json.loads(whisper[16])))

    def test_mismatching_hash_does_not_enter_the_index(self):
        data = page([], game_id=101, finished=True).encode("utf-8")
        with TemporaryDirectory() as directory:
            corpus = Path(directory)
            path = corpus / "html" / "0" / "101.html.gz"
            path.parent.mkdir(parents=True)
            path.write_bytes(gzip.compress(data))
            with patch.object(analysis, "CORPUS", corpus):
                result = analysis.analyze_batch(([(101, "wrong hash", "2026-07-14")], True))
        self.assertEqual(result[0]["games"], 0)
        self.assertEqual(result[6:8], ([], []))
        self.assertEqual(result[-1][0][0], 101)

    def test_exact_whisper_and_warning_offsets_use_visible_event_order(self):
        rows = [system("59:00", "Наступила ночь. Ход босса."),
                system("59:05", "Внимание! Сейчас будет следующий ход."),
                system("59:08", "Анна что-то шепнула Борис."),
                system("59:12", "Ход мафии."),
                system("59:13", "Борис что-то шепнул Анна."),
                system("59:25", "Наступил день. Честные люди ищут мафию.")]
        data = page(rows, game_id=101, finished=True).encode("utf-8")
        with TemporaryDirectory() as directory:
            corpus = Path(directory)
            path = corpus / "html" / "0" / "101.html.gz"
            path.parent.mkdir(parents=True)
            path.write_bytes(gzip.compress(data))
            with patch.object(transitions, "CORPUS", corpus):
                close, before, _, after, _ = transitions.inspect_game((101, sha256(data).hexdigest()))
        self.assertEqual(dict(close), {7: 1})
        self.assertEqual(dict(before), {4: 1, 12: 1})
        self.assertEqual(dict(after), {3: 1, 1: 1})

    def test_phrase_mining_checks_the_saved_html_digest(self):
        data = page(["59:02 [Анна] я ком"], game_id=101, finished=True).encode("utf-8")
        with TemporaryDirectory() as directory:
            corpus = Path(directory)
            path = corpus / "html" / "0" / "101.html.gz"
            path.parent.mkdir(parents=True)
            path.write_bytes(gzip.compress(data))
            with patch.object(misses, "CORPUS", corpus):
                valid = misses.batch(([(101, sha256(data).hexdigest(), "2026-12-18")], True))
                invalid = misses.batch(([(101, "wrong", "2026-12-18")], True))
        self.assertEqual(valid[0]["games"], 1)
        self.assertFalse(valid[-1])
        self.assertEqual(invalid[0]["games"], 0)
        self.assertEqual(invalid[-1][0][0], 101)

    def test_phrase_contrast_checks_the_saved_html_digest(self):
        data = page(["59:02 [Анна] я ком"], game_id=101, finished=True).encode("utf-8")
        with TemporaryDirectory() as directory:
            corpus = Path(directory)
            path = corpus / "html" / "0" / "101.html.gz"
            path.parent.mkdir(parents=True)
            path.write_bytes(gzip.compress(data))
            with patch.object(contrast, "CORPUS", corpus):
                valid = contrast.batch([(101, sha256(data).hexdigest(), "2026-12-18")])
                invalid = contrast.batch([(101, "wrong", "2026-12-18")])
        self.assertFalse(valid[-1])
        self.assertEqual(invalid[-1][0][0], 101)


if __name__ == "__main__":
    unittest.main()
