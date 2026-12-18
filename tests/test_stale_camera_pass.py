"""A silent camera must not leave a latched laser that the other cameras pass.

Guided mode decides from the last stored hit. The camera that owns the exit
sends no "laser off" packet when DirectShow stalls or gives up reconnecting.
The other five cameras keep calling the engine, and the 2s window used to
finish on that frozen hit.
"""
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from logic_engine import DETECTION_FRESH_S, LogicEngine  # noqa: E402


def _packet(face, holes):
    return {
        "face": face,
        "camera_id": f"CAM_{face}",
        "detections": [
            {
                "hole_id": hole_id,
                "laser": bool(lit),
                "confidence": 0.9 if lit else 0.0,
            }
            for hole_id, lit in holes.items()
        ],
        "health": {},
    }


class StaleCameraPassTests(unittest.TestCase):
    def setUp(self):
        rule = {
            "rule_id": "FACE_B_B15",
            "input": {"face": "B", "hole_id": "B15"},
            "expected_outputs": [
                {"face": "C", "hole_id": "SEC. P-P", "mandatory": True},
            ],
            "logic": "AND",
            "execution": "auto",
        }
        self.tmp = tempfile.TemporaryDirectory()
        path = os.path.join(self.tmp.name, "rules.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"rules": [rule]}, handle)
        self.engine = LogicEngine(path, stable_window_s=2.0)
        self.engine.build_guided_sequence(set("ABCDEF"))
        self.engine.guided_mode = True
        self.engine.set_guided_step(0)
        self.engine.start()

    def tearDown(self):
        self.tmp.cleanup()

    def _feed(self, mock_time, at, face, holes):
        mock_time.return_value = at
        return self.engine.update_state(_packet(face, holes))

    def test_other_cameras_cannot_finish_a_pass_after_the_exit_camera_stalls(self):
        lit = {"SEC. P-P": True}
        dark_other = {"A1": False}
        with patch("logic_engine.time.time") as mock_time:
            self.assertEqual(self._feed(mock_time, 1000.0, "C", lit), [])
            self.assertEqual(self._feed(mock_time, 1000.2, "C", lit), [])

            # Face C stops reporting. Faces A and B keep the poll alive past
            # the 2s window. The latched P-P hit must not become a PASS.
            self.assertEqual(self._feed(mock_time, 1001.0, "A", dark_other), [])
            self.assertGreater(1001.0 - 1000.2, DETECTION_FRESH_S)
            results = self._feed(mock_time, 1002.4, "B", dark_other)
            self.assertEqual(results, [])
            self.assertEqual(self.engine._rule_trackers["FACE_B_B15"].state.name, "IDLE")

    def test_steady_reports_still_pass_and_one_dropped_frame_does_not_reset(self):
        lit = {"SEC. P-P": True}
        with patch("logic_engine.time.time") as mock_time:
            t = 2000.0
            saw_gap = False
            while t < 2002.0 - 1e-9:
                self.assertEqual(self._feed(mock_time, t, "C", lit), [])
                if abs(t - 2000.2) < 1e-9:
                    # One missed frame at 5 fps is a 0.4s gap.
                    t += 0.4
                    saw_gap = True
                    self.assertLessEqual(0.4, DETECTION_FRESH_S)
                else:
                    t += 0.2
            self.assertTrue(saw_gap)
            passed = self._feed(mock_time, 2002.0, "C", lit)
            self.assertEqual([item.result.value for item in passed], ["PASS"])


if __name__ == "__main__":
    unittest.main()
