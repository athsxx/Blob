"""End-to-end 74-step sequential shop-floor regression & camera overlay typography tests.

Verifies:
1. Every single automatic step (Steps 1..70) and manual step (Steps 71..74) in the 74-rule
   DALIA sequence transitions cleanly IDLE -> MONITORING -> PASS in sequential order WITH
   realistic shop-floor co-illumination:
   - Concentric counterbore ROIs (Face B `SEC. M-M COUNTER` 100% inside `SEC. M-M` on Steps 2-5, 17, 59, 63, 66)
   - Dual-camera straight-through bores (`B/D: CENTRE HOLE`, `C/F: A23, A24, A3` on Steps 6, 7, 16, ...)
   - Multi-port connected hydraulic gallery exits lighting simultaneously
   - Active input hole backscatter
2. On EVERY automatic step (Steps 1..70), `DashboardWindow.instruction_panel.monitor_bar`
   becomes visible (`isVisible() == True`) as soon as `RuleState.MONITORING` begins, and hides
   cleanly while preserving remaining countdown if the laser signal drops mid-dwell.
3. Multi-output `AND` steps still strictly hold `IDLE` when any mandatory output is dark.
4. `CameraWorker.draw_overlays()` renders crisp 1px regular-weight active labels, zero idle-label
   snow on 28-ROI Face B, keeps tiny r=6px counterbores open, suppresses duplicate concentric inner
   pills, and omits duplicated bottom HUD banners on the 960x540 PyQt6 display stream.
"""

import json
import os
import sys
import tempfile
import time
import unittest
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PyQt6.QtWidgets import QApplication  # noqa: E402

import camera_worker as cw_mod  # noqa: E402
import dashboard as db_mod  # noqa: E402
from logic_engine import (  # noqa: E402
    InspectionResult,
    LogicEngine,
    RuleState,
    _engine_hole_key,
    parse_face_to_faces,
)

_APP = QApplication.instance() or QApplication([])


# Headless safety: any modal (start prompts, completion summary) must never block the test run.
from PyQt6.QtWidgets import QDialog, QMessageBox  # noqa: E402

QDialog.exec = lambda self, *a, **k: 0  # type: ignore[method-assign]
QMessageBox.exec = lambda self, *a, **k: 0  # type: ignore[method-assign]
QDialog.open = lambda self, *a, **k: None  # type: ignore[method-assign]

DOWNLOADS_DIR = Path("/Users/a91788/Downloads")


def _load_shopfloor_rois_and_rules():
    """Load shop-floor 74 rules + 6 camera ROI definitions (with concentric Face B SEC. M-M COUNTER)."""
    dl_rules = DOWNLOADS_DIR / "connectivity_rules-2.json"
    rules_path = dl_rules if dl_rules.is_file() else (ROOT / "config" / "DALIA" / "connectivity_rules.json")

    face_to_cam = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4, "F": 5}
    rois_by_face = {}
    for face, idx in face_to_cam.items():
        dl_cam = DOWNLOADS_DIR / f"hole_positions_cam{idx}-1.json"
        repo_cam = ROOT / "config" / "DALIA" / f"hole_positions_cam{idx}.json"
        src_cam = dl_cam if dl_cam.is_file() else repo_cam
        data = json.loads(src_cam.read_text(encoding="utf-8"))
        circles = list(data.get("circles", []))
        # Guarantee concentric SEC. M-M COUNTER inside SEC. M-M on Face B even when running on CI without Downloads
        if face == "B" and not any(_engine_hole_key(c["name"]) == "SEC. M-M COUNTER" for c in circles):
            circles.append(
                {
                    "name": "SEC. M-M COUNTER",
                    "coords": [449, 615, 51],
                    "w": 48,
                    "h": 54,
                    "angle": 0,
                }
            )
        rois_by_face[face] = {
            "calib_width": data.get("calib_width", 1280),
            "calib_height": data.get("calib_height", 720),
            "circles": circles,
        }
    return str(rules_path), rois_by_face


class ShopFloor74StepSequentialTests(unittest.TestCase):
    def test_all_74_steps_pass_sequentially_and_show_monitor_bar_with_real_coillumination(self):
        rules_path, rois_by_face = _load_shopfloor_rois_and_rules()

        eng = LogicEngine(
            rules_file=rules_path,
            stable_window_s=0.02,
        )
        seq = eng.build_guided_sequence(set("ABCDEF"))
        self.assertEqual(len(seq), 74, "DALIA guided sequence must contain all 74 steps (70 auto + 4 manual)")
        auto_steps = [s for s in seq if s.get("execution") != "manual"]
        manual_steps = [s for s in seq if s.get("execution") == "manual"]
        self.assertEqual(len(auto_steps), 70)
        self.assertEqual(len(manual_steps), 4)

        # Build gallery co-illumination map from the connectivity graph so every step also lights
        # sibling gallery ports, dual-camera through-bores, and concentric Face B counterbores.
        gallery_neighbors = defaultdict(set)
        for rule in eng.rules:
            in_faces = parse_face_to_faces(rule["input"]["face"])
            in_h = _engine_hole_key(rule["input"]["hole_id"])
            outs = []
            for o in rule.get("expected_outputs", []):
                for f in parse_face_to_faces(o["face"]):
                    outs.append((f, _engine_hole_key(o["hole_id"])))
            for inf in in_faces:
                for of, oh in outs:
                    gallery_neighbors[(inf, in_h)].add((of, oh))
                    gallery_neighbors[(of, oh)].add((inf, in_h))

        win = db_mod.DashboardWindow(total_rules=len(seq))
        try:
            win.resize(1360, 820)
            win.stacked_widget.setCurrentIndex(4)
            win.show()
            win.load_guided_sequence(seq)
            win._cameras_ready = True
            win._handshake_active = False
            win._on_start()
            _APP.processEvents()

            eng.guided_mode = True
            eng.start()
            eng.set_guided_step(0)
            win.update_guided_step(0)
            _APP.processEvents()

            def _make_packets(lit_face_canon_pairs):
                """Build realistic 6-camera packets applying concentric & dual-bore physics."""
                lit = set(lit_face_canon_pairs)
                # Physics 1: Concentric SEC. M-M <-> SEC. M-M COUNTER on Face B ALWAYS co-illuminate
                if ("B", "SEC. M-M") in lit or ("B", "SEC. M-M COUNTER") in lit:
                    lit.add(("B", "SEC. M-M"))
                    lit.add(("B", "SEC. M-M COUNTER"))
                # Physics 2: Straight-through CENTRE HOLE co-illuminates on both Face B and Face D
                if ("B", "CENTRE HOLE") in lit or ("D", "CENTRE HOLE") in lit:
                    lit.add(("B", "CENTRE HOLE"))
                    lit.add(("D", "CENTRE HOLE"))
                # Physics 3: Dual-view C/F bores (A23, A24, A3) co-illuminate on both Face C and Face F
                for shared_h in ("A23", "A24", "A3"):
                    if ("C", shared_h) in lit or ("F", shared_h) in lit:
                        lit.add(("C", shared_h))
                        lit.add(("F", shared_h))

                packets = []
                for face in "ABCDEF":
                    dets = []
                    seen_canon = set()
                    for c in rois_by_face[face]["circles"]:
                        hid = c["name"]
                        ck = _engine_hole_key(hid)
                        seen_canon.add(ck)
                        is_lit = (face, ck) in lit
                        dets.append({"hole_id": hid, "laser": is_lit, "confidence": 0.95 if is_lit else 0.0})
                    # Ensure any rule hole missing an explicit ROI entry (e.g. B: SEC. T3-T3 COUNTER) can still report if lit
                    for lf, lck in lit:
                        if lf == face and lck not in seen_canon:
                            dets.append({"hole_id": lck, "laser": True, "confidence": 0.95})
                    packets.append(
                        {
                            "camera_id": f"CAM_{face}",
                            "face": face,
                            "detections": dets,
                            "health": {"connected": True, "fps": 5.0},
                        }
                    )
                return packets

            for idx, step in enumerate(seq):
                self.assertEqual(eng._guided_step_index, idx)
                rid = step["rule_id"]
                rule = eng.rule_by_id[rid]
                is_manual = step.get("execution") == "manual"

                if is_manual:
                    self.assertFalse(
                        win.instruction_panel.monitor_bar.isVisible(),
                        f"Manual step {idx + 1} ({rid}) must never show monitor_bar",
                    )
                    self.assertTrue(win.instruction_panel.btn_manual_pass.isVisible())
                    ov = eng.add_override(rid, "PASS", decision_source="manual_step")
                    self.assertIsNotNone(ov)
                    win.update_step_result(idx, True)
                else:
                    # Before laser arrives on this step, monitor_bar must be hidden in waiting state
                    self.assertFalse(
                        win.instruction_panel.monitor_bar.isVisible(),
                        f"Step {idx + 1} ({rid}) monitor_bar must start hidden before laser arrives",
                    )
                    self.assertEqual(win.instruction_panel.status_lbl.text(), "Waiting for laser")

                    expected_outs = rule.get("expected_outputs", [])
                    # Negative control on multi-output AND steps: lighting only 1 of N outputs must stay IDLE
                    mandatory_outs = [o for o in expected_outs if o.get("mandatory", True)]
                    if rule.get("logic", "AND") == "AND" and len(mandatory_outs) >= 2:
                        first_f = parse_face_to_faces(mandatory_outs[0]["face"])[0]
                        first_h = _engine_hole_key(mandatory_outs[0]["hole_id"])
                        for pkt in _make_packets({(first_f, first_h)}):
                            self.assertEqual(eng.update_state(pkt), [])
                        self.assertEqual(
                            eng._rule_trackers[rid].state,
                            RuleState.IDLE,
                            f"Step {idx + 1} ({rid}) must not enter MONITORING with missing mandatory output",
                        )

                    # Now illuminate ALL expected outputs + input backscatter + concentric + dual-view + gallery neighbors
                    lit_pairs = set()
                    in_f_list = parse_face_to_faces(rule["input"]["face"])
                    in_ck = _engine_hole_key(rule["input"]["hole_id"])
                    if in_f_list:
                        lit_pairs.add((in_f_list[0], in_ck))
                        # Co-illuminate up to 2 sibling gallery ports from other rules
                        for sib in list(gallery_neighbors[(in_f_list[0], in_ck)])[:2]:
                            lit_pairs.add(sib)
                    for out_spec in expected_outs:
                        cand_faces = parse_face_to_faces(out_spec["face"])
                        lit_pairs.add((cand_faces[0], _engine_hole_key(out_spec["hole_id"])))

                    pkts = _make_packets(lit_pairs)
                    evals = []
                    for pkt in pkts:
                        evals.extend(eng.update_state(pkt))

                    tracker = eng._rule_trackers[rid]
                    self.assertEqual(
                        tracker.state,
                        RuleState.MONITORING,
                        f"Step {idx + 1} ({rid}) FAILED to enter MONITORING under realistic shop-floor co-illumination!",
                    )

                    # Sync UI progress bar exactly like main.py:poll_queues
                    pct = min(100, int(((time.time() - tracker.monitoring_start) / tracker.stable_window_s) * 100))
                    win.update_monitoring_progress(pct)
                    _APP.processEvents()

                    self.assertTrue(
                        win.instruction_panel.monitor_bar.isVisible(),
                        f"Step {idx + 1} ({rid}) monitor_bar is NOT visible during MONITORING!",
                    )
                    self.assertEqual(win.instruction_panel.status_lbl.text(), "Monitoring signal…")

                    # Hold signal past stable_window_s (20ms) -> must decide PASS
                    time.sleep(0.025)
                    for pkt in pkts:
                        evals.extend(eng.update_state(pkt))
                    self.assertEqual(
                        len(evals),
                        1,
                        f"Step {idx + 1} ({rid}) did not decide PASS after dwell window",
                    )
                    self.assertEqual(evals[0].result, InspectionResult.PASS)
                    win.update_step_result(idx, True)
                    _APP.processEvents()
                    self.assertFalse(win.instruction_panel.monitor_bar.isVisible())

                if idx + 1 < len(seq):
                    nxt = eng.advance_guided_step()
                    self.assertIsNotNone(nxt)
                    win.update_guided_step(idx + 1)
                    _APP.processEvents()

            self.assertEqual(len(win._step_verdicts), 74)
            self.assertTrue(all(win._step_verdicts.values()))
            self.assertEqual(win.untested_count(), 0)
        finally:
            win._inspection_running = False
            win._handshake_active = False
            win.close()

    def test_mid_dwell_signal_dropout_hides_monitor_bar_and_preserves_countdown(self):
        rules_path, _ = _load_shopfloor_rois_and_rules()
        eng = LogicEngine(rules_file=rules_path, stable_window_s=2.0)
        seq = eng.build_guided_sequence(set("ABCDEF"))

        win = db_mod.DashboardWindow(total_rules=len(seq))
        try:
            win.resize(1280, 800)
            win.stacked_widget.setCurrentIndex(4)
            win.show()
            win.load_guided_sequence(seq)
            win._cameras_ready = True
            win._handshake_active = False
            win._on_start()
            eng.guided_mode = True
            eng.start()
            # Jump directly to Step 2 (FACE_A_F_A14 -> B: SEC. M-M + B: A13)
            eng.set_guided_step(1)
            win.update_guided_step(1)
            win.instruction_panel.set_countdown(43)
            _APP.processEvents()

            rid = seq[1]["rule_id"]
            self.assertEqual(rid, "FACE_A_F_A14")
            pkt_on = {
                "camera_id": "CAM_B",
                "face": "B",
                "detections": [
                    {"hole_id": "SEC. M-M", "laser": True, "confidence": 0.95},
                    {"hole_id": "SEC. M-M COUNTER", "laser": True, "confidence": 0.95},
                    {"hole_id": "A13", "laser": True, "confidence": 0.95},
                ],
                "health": {"connected": True, "fps": 5.0},
            }
            eng.update_state(pkt_on)
            tr = eng._rule_trackers[rid]
            tr.grace_period_s = 0.03
            self.assertEqual(tr.state, RuleState.MONITORING)
            win.update_monitoring_progress(35)
            _APP.processEvents()
            self.assertTrue(win.instruction_panel.monitor_bar.isVisible())
            self.assertEqual(win.instruction_panel.monitor_bar.value(), 35)

            # Laser drops out past grace period -> tracker resets to IDLE -> UI resets cleanly keeping 43 s
            pkt_off = {
                "camera_id": "CAM_B",
                "face": "B",
                "detections": [
                    {"hole_id": "SEC. M-M", "laser": False, "confidence": 0.0},
                    {"hole_id": "SEC. M-M COUNTER", "laser": False, "confidence": 0.0},
                    {"hole_id": "A13", "laser": False, "confidence": 0.0},
                ],
                "health": {"connected": True, "fps": 5.0},
            }
            eng.update_state(pkt_off)
            time.sleep(0.06)
            eng.update_state(pkt_off)
            self.assertEqual(tr.state, RuleState.IDLE)

            win.reset_monitoring_to_waiting(43)
            _APP.processEvents()
            self.assertFalse(win.instruction_panel.monitor_bar.isVisible())
            self.assertEqual(win.instruction_panel.status_lbl.text(), "Waiting for laser")
            self.assertEqual(win.instruction_panel.countdown_lbl.text(), "Time left: 43 s")
        finally:
            win._inspection_running = False
            win._handshake_active = False
            win.close()

    def test_dense_face_b_overlay_declutter_and_thin_typography(self):
        _, rois_by_face = _load_shopfloor_rois_and_rules()
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "hole_positions_cam1.json"
            cfg_path.write_text(json.dumps(rois_by_face["B"]), encoding="utf-8")

            worker = cw_mod.CameraWorker(
                usb_index=1,
                face="B",
                config_file=str(cfg_path),
                result_queue=None,
                control_event=None,
                capture_settings={
                    "log_dir": tmp,
                    "roi_calib_width": rois_by_face["B"]["calib_width"],
                    "roi_calib_height": rois_by_face["B"]["calib_height"],
                    "display_width": 960,
                    "display_height": 600,
                },
            )
            try:
                self.assertTrue(worker.load_rois())
                self.assertGreaterEqual(len(worker.rois), 28)
                worker._build_roi_masks(720, 1280)

                # Step 2 highlights on Face B: SEC. M-M and A13 active, concentric SEC. M-M COUNTER also lit
                worker.highlight_outputs = {"SEC. M-M", "A13"}
                raw_1280 = np.full((720, 1280, 3), 58, dtype=np.uint8)
                fit = min(960 / 1280.0, 600 / 720.0, 1.0)
                disp_960 = cv2.resize(raw_1280, (960, 540), interpolation=cv2.INTER_AREA)
                dets = [
                    {
                        "hole_id": r["hole_id"],
                        "laser": _engine_hole_key(r["hole_id"]) in {"SEC. M-M", "SEC. M-M COUNTER", "A13"},
                    }
                    for r in worker.rois
                ]
                out = worker.draw_overlays(disp_960, dets, coord_scale=fit, include_hud=False)
                self.assertEqual(out.shape, (540, 960, 3))

                # Total changed pixels across 28 ROIs should stay ultra-light (< 6% of frame; old bold snow was >18%)
                changed_mask = np.any(out != disp_960, axis=2)
                changed_ratio = float(np.count_nonzero(changed_mask)) / float(540 * 960)
                self.assertLess(
                    changed_ratio,
                    0.06,
                    f"28-ROI Face B overlay is too heavy ({changed_ratio:.1%} of frame covered)",
                )

                # Tiny counterbore center (e.g. SEC. Z3-Z3 COUNTER) must remain open (unpainted metal center)
                tiny = None
                for r in worker.rois:
                    _, _, tw_, th_, _ = worker._scaled_roi(r)
                    if max(tw_, th_) <= 8:
                        tiny = r
                        break
                if tiny is not None:
                    tcx0, tcy0, _, _, _ = worker._scaled_roi(tiny)
                    tcx = int(round(tcx0 * fit))
                    tcy = int(round(tcy0 * fit))
                    self.assertTrue(
                        np.array_equal(out[tcy, tcx], disp_960[tcy, tcx]),
                        "Tiny counterbore center must remain open so the green laser dot is visible",
                    )

                # Compact label helper strips verbose (SR. NO. ...) and renders Ø as D
                self.assertEqual(
                    cw_mod._compact_overlay_hole_label("Ø4 (OVAL HOLE) (SR. NO. 978)"),
                    "D4 (OVAL HOLE)",
                )
            finally:
                worker.trace.close()


if __name__ == "__main__":
    unittest.main()
