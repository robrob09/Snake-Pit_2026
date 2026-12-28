from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from critical_alerts import display
from core.critical_decisions import DecisionSignal
from core.critical_monitor import ObservedCriticalSignal


class CriticalAlertsTests(unittest.TestCase):
    def test_snapshot_json_uses_original_indices_for_source_detection_and_link(self):
        signal = DecisionSignal("transition_whisper", 1, 3, "00:05", "Аня", "шёпот",
                                targets=("Боря",), level="review", linked_index=0, origin="Аня")
        observed = ObservedCriticalSignal(signal, source_index=7, detected_index=12)
        output = StringIO()
        with redirect_stdout(output):
            display((observed,), weak=True, public_indices=(5, 7, 9, 12))
        result = json.loads(output.getvalue())
        self.assertEqual((result["source_index"], result["event_index"], result["detected_index"], result["linked_index"]),
                         (7, 7, 12, 5))
        self.assertEqual(result["origin"], "Аня")
        output = StringIO()
        with redirect_stdout(output):
            display((observed,), weak=False, public_indices=(5, 7, 9, 12))
        self.assertEqual(output.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
