"""Phase 1 gate: live-inspection QA integrity (verdict map, pause safety, stray-laser guard,
held/disconnected frames, honest override audit trail, safe Lock Ref)."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from queue import Queue
from threading import Event

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PyQt6.QtWidgets import QApplication, QLabel

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from camera_worker import CameraWorker  # noqa: E402
from dashboard import (  # noqa: E402
    DashboardWindow,
    InspectionSummaryDialog,
    OverrideDialog,
)
from logic_engine import InspectionResult, LogicEngine, RuleState  # noqa: E402
from step_advance import StepAdvanceController  # noqa: E402


def _write_rules(tmpdir: str, rules=None) -> str:
    rules = rules or [
        {
            "rule_id": "FACE_A_A1",
            "input": {"face": "A", "hole_id": "A1"},
            "expected_outputs": [{"face": "F", "hole_id": "A2", "mandatory": True}],
            "logic": "AND",
            "execution": "auto",
        }
    ]
    path = os.path.join(tmpdir, "connectivity_rules.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"rules": rules}, f)
    return path


def _pkt(face: str, hole: str, laser: bool, held: bool = False, connected: bool = True):
    return {
        "face": face,
        "camera_id": f"CAM_{face}",
        "is_held_frame": held,
        "detections": [{"hole_id": hole, "laser": laser, "confidence": 0.95}],
        "health": {"connected": connected, "fps": 5.0},
    }


def _started_engine(path: str, window: float = 0.05) -> LogicEngine:
    eng = LogicEngine(path, stable_window_s=window)
    eng.build_guided_sequence(set("ABCDEF"))
    eng.guided_mode = True
    eng.set_guided_step(0)
    eng.start()
    return eng


def _feed(eng: LogicEngine, packets, repeats=6, dt=0.03):
    results = []
    for _ in range(repeats):
        for p in packets:
            results.extend(eng.update_state(p))
        time.sleep(dt)
    return results


class EngineIntegrityTests(unittest.TestCase):
    def test_unrelated_stray_blocks_pass_but_expected_coillumination_does_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_rules(tmp)
            # An unrelated lit hole (cross-drill / flood) must not PASS, and is still recorded.
            eng = _started_engine(path)
            res = _feed(eng, [_pkt("F", "A2", True), _pkt("D", "X9", True)])
            self.assertEqual(res, [])
            self.assertNotEqual(eng._rule_trackers["FACE_A_A1"].state, RuleState.DECIDED)
            self.assertIn("D_X9", eng._last_guided_stray_holes)

            # Same bore on another camera is dual-view co-illumination, not a defect.
            eng_dual = _started_engine(path)
            eng_dual.update_state(_pkt("F", "A2", True))
            eng_dual.update_state(_pkt("D", "A2", True))
            self.assertEqual(eng_dual._rule_trackers["FACE_A_A1"].state, RuleState.MONITORING)
            res_dual = _feed(eng_dual, [_pkt("F", "A2", True), _pkt("D", "A2", True)])
            self.assertEqual([r.result for r in res_dual], [InspectionResult.PASS])
            self.assertEqual(res_dual[0].decision_source, "camera")

            # A same-face COUNTER bore of the expected exit does not block.
            eng_counter = _started_engine(path)
            eng_counter.update_state(_pkt("F", "A2", True))
            eng_counter.update_state(_pkt("F", "A2 COUNTER", True))
            self.assertEqual(eng_counter._rule_trackers["FACE_A_A1"].state, RuleState.MONITORING)
            res_counter = _feed(eng_counter, [_pkt("F", "A2", True), _pkt("F", "A2 COUNTER", True)])
            self.assertEqual([r.result for r in res_counter], [InspectionResult.PASS])

            # A hole that shares a connectivity rule with this step is a gallery neighbor.
            path_gallery = _write_rules(tmp, rules=[
                {
                    "rule_id": "FACE_A_A1",
                    "input": {"face": "A", "hole_id": "A1"},
                    "expected_outputs": [{"face": "F", "hole_id": "A2", "mandatory": True}],
                    "logic": "AND",
                    "execution": "auto",
                },
                {
                    "rule_id": "FACE_F_A2",
                    "input": {"face": "F", "hole_id": "A2"},
                    "expected_outputs": [{"face": "D", "hole_id": "G1", "mandatory": True}],
                    "logic": "AND",
                    "execution": "auto",
                },
            ])
            eng_gallery = _started_engine(path_gallery)
            eng_gallery.update_state(_pkt("F", "A2", True))
            eng_gallery.update_state(_pkt("D", "G1", True))
            self.assertEqual(eng_gallery._rule_trackers["FACE_A_A1"].state, RuleState.MONITORING)
            res_gallery = _feed(eng_gallery, [_pkt("F", "A2", True), _pkt("D", "G1", True)])
            self.assertEqual([r.result for r in res_gallery], [InspectionResult.PASS])

            # Negative control: if only an unrelated hole lights without expected F:A2, stay IDLE
            eng2 = _started_engine(path)
            res2 = _feed(eng2, [_pkt("F", "A2", False), _pkt("D", "X9", True)])
            self.assertEqual(res2, [])
            self.assertEqual(eng2._rule_trackers["FACE_A_A1"].state, RuleState.IDLE)

    def test_held_frames_never_advance_dwell(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = _started_engine(_write_rules(tmp))
            res = _feed(eng, [_pkt("F", "A2", True, held=True)], repeats=10)
            self.assertEqual(res, [])
            tracker = eng._rule_trackers["FACE_A_A1"]
            self.assertEqual(tracker.state, RuleState.IDLE)

    def test_camera_disconnect_clears_stale_laser_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = _started_engine(_write_rules(tmp), window=5.0)
            eng.update_state(_pkt("F", "A2", True))
            self.assertTrue(eng.global_state.get_detected_holes())
            eng.update_state({
                "face": "F", "camera_id": "CAM_F", "detections": [],
                "health": {"connected": False, "fps": 0.0},
            })
            self.assertFalse(eng.global_state.get_detected_holes())

    def test_pause_resets_inflight_dwell(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = _started_engine(_write_rules(tmp), window=5.0)
            eng.update_state(_pkt("F", "A2", True))
            tracker = eng._rule_trackers["FACE_A_A1"]
            self.assertEqual(tracker.state, RuleState.MONITORING)
            eng.pause()
            self.assertEqual(tracker.state, RuleState.IDLE)
            eng.resume()
            self.assertEqual(eng.update_state(_pkt("F", "A2", True)), [])

    def test_decision_sources_are_distinguishable_in_audit_trail(self):
        with tempfile.TemporaryDirectory() as tmp:
            eng = _started_engine(_write_rules(tmp))
            ov = eng.add_override("FACE_A_A1", "PASS", "manual_override", "supervisor release")
            self.assertEqual(ov.decision_source, "manual_override")
            self.assertEqual(ov.override_reason, "supervisor release")
            self.assertEqual(ov.detected_outputs, [], "Overrides must not fabricate camera detections")
            vis = eng.add_override("FACE_A_A1", "FAIL", "manual_visual", "operator visual check")
            self.assertEqual(vis.decision_source, "manual_visual")
            to = eng.add_override("FACE_A_A1", "FAIL", "timeout", "60 s step timeout")
            self.assertEqual(to.decision_source, "timeout")


class LockRefSafetyTests(unittest.TestCase):
    def test_lock_reference_refused_while_laser_in_view(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "hole_positions_cam0.json")
            with open(cfg, "w", encoding="utf-8") as f:
                json.dump({
                    "calib_width": 1280, "calib_height": 800,
                    "circles": [{"name": "A1", "coords": [320, 260, 22], "w": 22, "h": 22, "angle": 0}],
                }, f)
            worker = CameraWorker(
                usb_index=0, face="A", config_file=cfg, result_queue=Queue(),
                control_event=Event(), capture_settings={"log_dir": tmp}, snapshot_queue=Queue(),
            )
            try:
                self.assertTrue(worker.load_rois())
                worker._last_good = np.full((800, 1280, 3), 40, dtype=np.uint8)
                worker.last_detections = [{"hole_id": "A1", "laser": True}]
                worker._handle_command({"action": "lock_reference", "persist": True})
                ack = worker.snapshot_queue.get_nowait()
                self.assertFalse(ack["ok"])
                self.assertEqual(ack["error"], "laser_active")
                self.assertFalse(os.path.isfile(os.path.join(tmp, "ref_cam0.png")))

                worker.last_detections = []
                worker.detection_history = {}
                worker._handle_command({"action": "lock_reference", "persist": False})
                ack2 = worker.snapshot_queue.get_nowait()
                self.assertTrue(ack2["ok"])
                self.assertFalse(ack2["persisted"], "Session-only lock must not write ref_cam*.png")
            finally:
                worker.trace.close()


class DashboardIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _window(self):
        tmp = tempfile.mkdtemp(prefix="phase1_")
        cdir = os.path.join(tmp, "config")
        shutil.copytree(os.path.join(ROOT, "config"), cdir)
        win = DashboardWindow(
            total_rules=74, cameras=[], project_root=ROOT, config_dir=cdir,
            cameras_file=os.path.join(cdir, "cameras.json"),
        )
        eng = LogicEngine(os.path.join(cdir, "DALIA", "connectivity_rules.json"))
        seq = eng.build_guided_sequence(set("ABCDEF"))
        win.load_guided_sequence(seq)
        win.set_rule_ids([s["rule_id"] for s in seq])
        return win, seq, tmp

    def test_verdict_map_counts_never_inflate_and_untested_blocks_all_passed(self):
        win, seq, tmp = self._window()
        try:
            total = len(seq)
            win.update_step_result(0, False)
            self.assertEqual((win.instruction_panel._pass_total, win.instruction_panel._fail_total), (0, 1))
            # Re-test the same step via Prev: it now passes, counts stay consistent (no 1P/1F double count)
            win.update_step_result(0, True)
            self.assertEqual((win.instruction_panel._pass_total, win.instruction_panel._fail_total), (1, 0))
            win.update_step_result(1, True)
            self.assertEqual(win.untested_count(), total - 2)

            p, f = win.instruction_panel.set_sequence_complete(total)
            self.assertEqual((p, f), (2, 0))
            self.assertIn("not tested", win.instruction_panel.status_lbl.text())
            self.assertNotIn("All steps passed", win.instruction_panel.status_lbl.text())

            dlg = InspectionSummaryDialog(
                manifold="DALIA", metadata={}, passed_count=2, failed_count=0,
                duration_s=5.0, records=[], untested_count=total - 2,
            )
            texts = " ".join(lbl.text() for lbl in dlg.findChildren(QLabel))
            self.assertIn("not tested", texts)
            self.assertNotIn("All 2 steps passed", texts)
        finally:
            win.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_all_steps_tested_and_passed_gives_honest_all_passed(self):
        win, seq, tmp = self._window()
        try:
            for i in range(len(seq)):
                win.update_step_result(i, True)
            self.assertEqual(win.untested_count(), 0)
            win.instruction_panel.set_sequence_complete(len(seq))
            self.assertEqual(win.instruction_panel.status_lbl.text(), "All steps passed")
        finally:
            win.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_next_disabled_while_running_prev_disabled_on_first_step_and_pause_guards(self):
        win, seq, tmp = self._window()
        try:
            win._cameras_ready = True
            win._handshake_active = False
            win._on_start()
            self.assertFalse(win.instruction_panel.btn_next_step.isEnabled())
            self.assertFalse(win.instruction_panel.btn_prev_step.isEnabled())
            win.update_guided_step(2)
            self.assertTrue(win.instruction_panel.btn_prev_step.isEnabled())
            self.assertFalse(win.instruction_panel.btn_next_step.isEnabled())

            # Paused: Override disabled and manual Pass/Fail ignored
            seq[2]["execution"] = "manual"
            manual_events = []
            win.sig_manual_result.connect(lambda rid, res: manual_events.append((rid, res)))
            win._on_pause()
            self.assertFalse(win.btn_override.isEnabled())
            win._on_manual_choice("PASS")
            self.assertEqual(manual_events, [])
            win._on_resume()
            self.assertTrue(win.btn_override.isEnabled())
            win._on_manual_choice("PASS")
            self.assertEqual(manual_events, [(seq[2]["rule_id"], "PASS")])

            win._on_stop()
            self.assertTrue(win.instruction_panel.btn_next_step.isEnabled())
        finally:
            win.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_override_dialog_preselects_active_rule_and_requires_reason(self):
        ids = ["FACE_A_A1", "FACE_B_B17", "FACE_C_C3"]
        dlg = OverrideDialog(ids, active_rule_id="FACE_B_B17")
        self.assertEqual(dlg.rule_combo.currentText(), "FACE_B_B17")
        dlg._on_accept()
        self.assertEqual(dlg.result(), 0, "Override without a reason must not be accepted")
        self.assertEqual(dlg.edit_reason.property("missing"), "true")
        dlg.edit_reason.setText("  fixture sticker hides hole  ")
        dlg._on_accept()
        self.assertEqual(dlg.result(), 1)
        self.assertEqual(dlg.get_reason(), "fixture sticker hides hole")

    def test_step_advance_controller_pause_resume_and_cancel_races(self):
        from PyQt6.QtCore import QEventLoop, QTimer

        advances = []
        running = [True]
        paused = [False]
        ctl = StepAdvanceController(
            delay_ms=40,
            advance=lambda: advances.append("advanced"),
            is_running=lambda: running[0],
            is_paused=lambda: paused[0],
            resume_delay_ms=20,
        )

        # 1. Pause during the post-decision delay defers advance; Resume finishes it (zero deadlock)
        ctl.schedule()
        self.assertTrue(ctl.active)
        paused[0] = True
        ctl.on_pause()
        self.assertFalse(ctl.active)
        self.assertTrue(ctl.pending)
        self.assertEqual(advances, [])

        paused[0] = False
        self.assertTrue(ctl.on_resume())
        loop = QEventLoop()
        QTimer.singleShot(60, loop.quit)
        loop.exec()
        self.assertEqual(advances, ["advanced"])
        self.assertFalse(ctl.pending)

        # 2. Prev / Stop cancel drops queued timer so it never double-skips a step
        ctl.schedule()
        ctl.cancel()
        loop2 = QEventLoop()
        QTimer.singleShot(70, loop2.quit)
        loop2.exec()
        self.assertEqual(advances, ["advanced"])


if __name__ == "__main__":
    unittest.main()
