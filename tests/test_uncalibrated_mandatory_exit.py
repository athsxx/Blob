"""Auto steps cannot camera-PASS a mandatory exit that has no ROI.

DALIA FACE_A_E_A26 requires Face D SEC. JK-JK, but hole_positions_cam3.json
has no ring for that hole. Lighting the calibrated exits B11 and CENTRE HOLE
never starts MONITORING, so the 60 s step clock records FAIL on a good part.
"""
import json
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from connectivity_rules_io import roi_names_by_face  # noqa: E402
from logic_engine import LogicEngine, RuleState  # noqa: E402


def _pkt(face, holes):
    return {
        "face": face,
        "camera_id": f"CAM_{face}",
        "is_held_frame": False,
        "detections": [
            {"hole_id": hole, "laser": True, "confidence": 0.95} for hole in holes
        ],
        "health": {"connected": True, "fps": 5.0},
    }


class UncalibratedMandatoryExitTests(unittest.TestCase):
    def test_dalia_a26_cannot_camera_pass_without_jkjk_roi(self):
        rules = os.path.join(ROOT, "config", "DALIA", "connectivity_rules.json")
        rois = roi_names_by_face(os.path.join(ROOT, "config"), "DALIA")
        self.assertNotIn("SEC. JK-JK", rois.get("D") or set())

        engine = LogicEngine(rules, stable_window_s=0.05)
        sequence = engine.build_guided_sequence(set("ABCDEF"))
        step = next(s for s in sequence if s["rule_id"] == "FACE_A_E_A26")
        self.assertEqual(step["execution"], "auto")

        engine.guided_mode = True
        engine.set_guided_step(sequence.index(step))
        engine.start()
        results = []
        for _ in range(8):
            results.extend(engine.update_state(_pkt("E", ["B11"])))
            results.extend(engine.update_state(_pkt("D", ["CENTRE HOLE"])))
            time.sleep(0.02)
        self.assertEqual(results, [])
        self.assertEqual(engine._rule_trackers["FACE_A_E_A26"].state, RuleState.IDLE)

    def test_uncalibrated_mandatory_exit_becomes_manual(self):
        rules = os.path.join(ROOT, "config", "DALIA", "connectivity_rules.json")
        rois = roi_names_by_face(os.path.join(ROOT, "config"), "DALIA")
        engine = LogicEngine(rules, stable_window_s=0.05)
        sequence = engine.build_guided_sequence(
            set("ABCDEF"), roi_names_by_face=rois
        )
        by_id = {step["rule_id"]: step for step in sequence}
        self.assertEqual(by_id["FACE_A_E_A26"]["execution"], "manual")
        # Optional uncalibrated exits must not flip an otherwise camera-checkable step.
        self.assertEqual(by_id["FACE_B_B16"]["execution"], "auto")
        self.assertEqual(by_id["FACE_A_A1"]["execution"], "auto")
        # Original sheet order is preserved: A26 stays with the Face A inserts.
        ids = [step["rule_id"] for step in sequence]
        self.assertLess(ids.index("FACE_A_E_A26"), ids.index("FACE_B_A13"))

        custom = engine.build_single_guided_step(
            "FACE_A_E_A26",
            set("ABCDEF"),
            roi_names_by_face=rois,
        )
        self.assertIsNotNone(custom)
        self.assertEqual(custom["execution"], "manual")

    def test_adding_the_missing_roi_restores_auto(self):
        rule = {
            "rule_id": "FACE_A_E_A26",
            "input": {"face": "A_E", "hole_id": "A26"},
            "expected_outputs": [
                {"face": "D", "hole_id": "SEC. JK-JK", "mandatory": True},
                {"face": "E", "hole_id": "B11", "mandatory": True},
            ],
            "logic": "AND",
            "execution": "auto",
        }
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "rules.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"rules": [rule]}, handle)
            engine = LogicEngine(path, stable_window_s=0)
            missing = engine.build_guided_sequence(
                set("ABCDEF"),
                roi_names_by_face={"D": set(), "E": {"B11"}},
            )
            self.assertEqual(missing[0]["execution"], "manual")
            restored = engine.build_guided_sequence(
                set("ABCDEF"),
                roi_names_by_face={"D": {"SEC. JK-JK"}, "E": {"B11"}},
            )
            self.assertEqual(restored[0]["execution"], "auto")


if __name__ == "__main__":
    unittest.main()
