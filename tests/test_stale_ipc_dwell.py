"""A blocked UI must not PASS a guided hole from queued stale detections."""
import json
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from logic_engine import LogicEngine, RuleState  # noqa: E402


def _write_rules(tmpdir: str) -> str:
    path = os.path.join(tmpdir, "connectivity_rules.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "rules": [
                    {
                        "rule_id": "FACE_A_A1",
                        "input": {"face": "A", "hole_id": "A1"},
                        "expected_outputs": [
                            {"face": "F", "hole_id": "A2", "mandatory": True}
                        ],
                        "logic": "AND",
                        "execution": "auto",
                    }
                ]
            },
            handle,
        )
    return path


def _packet(laser: bool, age_s: float = 0.0) -> dict:
    now = time.time()
    return {
        "face": "F",
        "camera_id": "CAM_F",
        "timestamp_epoch": now - age_s,
        "detections": [{"hole_id": "A2", "laser": laser, "confidence": 0.95}],
        "health": {"connected": True, "fps": 5.0},
    }


class StaleIpcDwellTests(unittest.TestCase):
    def test_stale_laser_on_packet_after_ui_stall_does_not_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = LogicEngine(_write_rules(tmp), stable_window_s=0.25)
            engine.build_guided_sequence(set("ABCDEF"))
            engine.guided_mode = True
            engine.set_guided_step(0)
            engine.start()

            self.assertEqual(engine.update_state(_packet(True)), [])
            tracker = engine._rule_trackers["FACE_A_A1"]
            self.assertEqual(tracker.state, RuleState.MONITORING)

            # Override / Stop dialog blocks queue drain past the dwell window.
            time.sleep(0.30)
            stale_on = engine.update_state(_packet(True, age_s=0.90))
            self.assertEqual(stale_on, [])
            self.assertEqual(tracker.state, RuleState.IDLE)

            live_off = engine.update_state(_packet(False))
            self.assertEqual(live_off, [])
            self.assertNotEqual(tracker.state, RuleState.DECIDED)

    def test_fresh_packets_still_pass_after_sustained_dwell(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = LogicEngine(_write_rules(tmp), stable_window_s=0.20)
            engine.build_guided_sequence(set("ABCDEF"))
            engine.guided_mode = True
            engine.set_guided_step(0)
            engine.start()

            deadline = time.time() + 0.45
            passed = []
            while time.time() < deadline:
                passed.extend(engine.update_state(_packet(True)))
                if passed:
                    break
                time.sleep(0.03)
            self.assertEqual(len(passed), 1)
            self.assertEqual(passed[0].result.value, "PASS")


if __name__ == "__main__":
    unittest.main()
