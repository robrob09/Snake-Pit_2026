from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from core.calc import calculate_day_lives
from core.critical_phrases import PhraseDetector
from core.finish_off import read_turn_phase
from core.freeze import build_freeze_timeline
from core.log_parser import LogPageParser
from core.turn_closures import timeout_candidates


class LastMafiaTimeoutTests(unittest.TestCase):
    def test_4722650_last_mafia_timeout_and_generic_night(self):
        html = (Path(__file__).parent / "fixtures/4722650.html").read_text(encoding="utf-8")
        log = LogPageParser.parse(html)
        timeout = next(e for e in log.events if e.kind == "timeout" and e.target == "hakim")
        night = next(e for e in log.events if e.index > timeout.index and e.kind == "phase")
        self.assertEqual((timeout.role, timeout.phase), ("mafia", "commissioner"))
        self.assertEqual((night.text, night.reason, night.roles), ("Наступила ночь. Ход.", "night", ()))
        for stop, phase in ((timeout.index + 1, "commissioner"), (night.index + 1, "night")):
            prefix = replace(log, state="active", picture_players=(), events=log.events[:stop])
            self.assertEqual(read_turn_phase(prefix).name, phase)
            self.assertEqual(build_freeze_timeline(prefix, public_only=True).current.status, "no_boss")
        warning = next(e for e in log.events[night.index + 1:] if e.kind == "close")
        closed = replace(log, state="active", picture_players=(), events=log.events[:warning.index + 1])
        self.assertEqual(read_turn_phase(closed).name, "night_closed")
        self.assertEqual(read_turn_phase(log).name, "over")
        self.assertEqual([(c.turn, c.name) for c in timeout_candidates(log)], [(1, "day"), (1, "night")])
        players = {p.name: p for p in calculate_day_lives(log)}
        self.assertEqual((players["hakim"].status, players["Whisky Story"].status), ("timeout", "jailed"))
        detector = PhraseDetector(log.players)
        signals = [s for event in log.events if not event.night_detail for s in detector.feed(event)]
        self.assertTrue(any(s.event_index > night.index and s.targets == ("буля",) for s in signals))
