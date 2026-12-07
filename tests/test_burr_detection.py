"""Unit tests & latency benchmark for Phases 0-2 internal burr detection."""

import csv
import json
import os
import sys
import tempfile
import time
import unittest
from queue import Queue
from threading import Event

import cv2
import numpy as np

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(PROJECT_ROOT, "src")
TOOLS_DIR = os.path.join(PROJECT_ROOT, "tools")
for _p in (SRC_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from burr_baseline import (  # noqa: E402
    build_rule_baseline_entry,
    compute_session_power_scale,
)
from burr_feasibility_harness import (  # noqa: E402
    cohens_d,
    compute_separability_report,
    distribution_overlap_pct,
    roc_auc_clean_gt_burr,
)
from camera_worker import CameraWorker, _frame_quality  # noqa: E402
from config_loader import load_burr_baseline, save_burr_baseline  # noqa: E402
from logger import CSV_COLUMNS, InspectionLogger  # noqa: E402
from logic_engine import InspectionResult, LogicEngine  # noqa: E402
from radiometry import (  # noqa: E402
    DEFAULT_RADIOMETRY_SETTINGS,
    SRGB_GAMMA,
    build_roi_patch_specs,
    measure_roi_patch,
)


def _linear_to_dn(val: float) -> int:
    return int(round(max(0.0, min(1.0, val)) ** (1.0 / SRGB_GAMMA) * 255.0))


class FrameQualityDarkExposureTests(unittest.TestCase):
    def test_dark_short_exposure_with_localized_jd303_spot_is_ok(self):
        # Dark workshop frame under 2ms manual exposure + localized green laser spot (~3.5% area)
        frame = np.full((800, 1280, 3), 8, dtype=np.uint8)
        cv2.circle(frame, (640, 400), 105, (10, 240, 10), -1)
        quality, stats = _frame_quality(frame)
        self.assertLess(stats["val_mean"], 40.0)
        self.assertGreater(stats["neon"], 0.025)
        self.assertEqual(quality, "ok")

    def test_dark_neon_horizontal_chroma_stripes_still_rejected(self):
        # Genuine USB MJPG corruption: dark frame (val_mean < 40) with neon chroma stripes
        frame = np.full((800, 1280, 3), 5, dtype=np.uint8)
        for y in range(0, 800, 80):
            frame[y:y + 10, :, :] = (0, 220, 0)
        quality, stats = _frame_quality(frame)
        self.assertLess(stats["val_mean"], 40.0)
        self.assertEqual(quality, "corrupt_neon_dark")


class RadiometryPhysicsTests(unittest.TestCase):
    def test_inverse_gamma_linearity_invariant_to_workshop_ambient(self):
        roi = {"roi_id": "A_H1", "hole_id": "H1", "cx": 150, "cy": 150, "w": 18, "h": 18, "radius": 18, "angle": 0}
        specs = build_roi_patch_specs([roi], 300, 300)
        spec = specs["H1"]

        ratios = []
        for amb_lin in (0.0, 0.08, 0.22):
            # Full laser = +0.50 linear green; 50% burr = +0.25 linear green
            bg_dn = _linear_to_dn(amb_lin)
            f_clean = np.full((300, 300, 3), bg_dn, dtype=np.uint8)
            f_burr = np.full((300, 300, 3), bg_dn, dtype=np.uint8)
            cv2.circle(f_clean, (150, 150), 12, (bg_dn, _linear_to_dn(amb_lin + 0.50), bg_dn), -1)
            cv2.circle(f_burr, (150, 150), 12, (bg_dn, _linear_to_dn(amb_lin + 0.25), bg_dn), -1)

            _, _, _, _, tel_c = measure_roi_patch(f_clean, spec, DEFAULT_RADIOMETRY_SETTINGS)
            _, _, _, _, tel_b = measure_roi_patch(f_burr, spec, DEFAULT_RADIOMETRY_SETTINGS)
            ratios.append(tel_b["effective_flux"] / tel_c["effective_flux"])

        for r in ratios:
            self.assertAlmostEqual(r, 0.50, delta=0.04)

    def test_warm_yellow_glare_produces_zero_strict_green_excess(self):
        roi = {"roi_id": "A_H1", "hole_id": "H1", "cx": 100, "cy": 100, "w": 16, "h": 16, "radius": 16, "angle": 0}
        spec = build_roi_patch_specs([roi], 200, 200)["H1"]
        # Warm yellow/orange workshop glare: R=210 > G=170 > B=40 (BGR=(40,170,210))
        frame = np.full((200, 200, 3), (40, 170, 210), dtype=np.uint8)
        det, _, _, _, tel = measure_roi_patch(frame, spec, DEFAULT_RADIOMETRY_SETTINGS)
        self.assertFalse(det)
        self.assertEqual(tel["effective_flux"], 0.0)

    def test_saturated_white_core_halo_photometry_scales_monotonically(self):
        roi = {"roi_id": "A_H1", "hole_id": "H1", "cx": 100, "cy": 100, "w": 10, "h": 10, "radius": 10, "angle": 0}
        spec = build_roi_patch_specs([roi], 200, 200)["H1"]

        # Bright JD-303: pure white clipped core + strong green halo skirt
        f_strong = np.full((200, 200, 3), 10, dtype=np.uint8)
        cv2.circle(f_strong, (100, 100), 16, (15, 220, 15), -1)
        cv2.circle(f_strong, (100, 100), 10, (255, 255, 255), -1)

        # Partially blocked JD-303: core still clipped white, but dimmer green halo skirt
        f_dim = np.full((200, 200, 3), 10, dtype=np.uint8)
        cv2.circle(f_dim, (100, 100), 16, (15, 140, 15), -1)
        cv2.circle(f_dim, (100, 100), 10, (255, 255, 255), -1)

        det_s, _, _, _, tel_s = measure_roi_patch(f_strong, spec, DEFAULT_RADIOMETRY_SETTINGS)
        det_d, _, _, _, tel_d = measure_roi_patch(f_dim, spec, DEFAULT_RADIOMETRY_SETTINGS)
        self.assertTrue(det_s)
        self.assertTrue(det_d)
        self.assertGreater(tel_s["sat_px"], 0)
        self.assertGreater(tel_s["halo_ring_flux"], tel_d["halo_ring_flux"] * 2.0)
        self.assertGreater(tel_s["effective_flux"], tel_d["effective_flux"])

        # Regression: white-clipped bright JD-303 core must NEVER report lower flux
        # than an unsaturated green spot (no white-clipping flux inversion!)
        f_unsat = np.full((200, 200, 3), 10, dtype=np.uint8)
        cv2.circle(f_unsat, (100, 100), 10, (15, 220, 15), -1)
        _, _, _, _, tel_u = measure_roi_patch(f_unsat, spec, DEFAULT_RADIOMETRY_SETTINGS)
        self.assertGreater(tel_s["effective_flux"], tel_u["effective_flux"])

    def test_scale_aware_gate_rejects_centre_hole_glare_keeps_small_hole(self):
        small_roi = {"roi_id": "B_Z3", "hole_id": "Z3", "cx": 80, "cy": 80, "w": 6, "h": 6, "radius": 6, "angle": 0}
        big_roi = {"roi_id": "D_CENTRE", "hole_id": "CENTRE", "cx": 300, "cy": 300, "w": 84, "h": 84, "radius": 84, "angle": 0}
        specs = build_roi_patch_specs([small_roi, big_roi], 500, 500)

        frame = np.full((500, 500, 3), 15, dtype=np.uint8)
        # Put ~15 bright green pixels inside BOTH holes
        cv2.circle(frame, (80, 80), 2, (10, 230, 10), -1)      # ~13 px inside 113 px^2 hole -> PASS
        cv2.circle(frame, (300, 300), 2, (10, 230, 10), -1)    # ~13 px inside 22,167 px^2 hole -> REJECT

        det_small, _, px_s, _, _ = measure_roi_patch(frame, specs["Z3"], DEFAULT_RADIOMETRY_SETTINGS)
        det_big, _, px_b, _, _ = measure_roi_patch(frame, specs["CENTRE"], DEFAULT_RADIOMETRY_SETTINGS)
        self.assertGreaterEqual(px_s, 8)
        self.assertTrue(det_small)
        self.assertGreaterEqual(px_b, 8)
        self.assertFalse(det_big)

    def test_cam_b_tight_neighbors_have_zero_halo_or_bg_bleed_into_other_cores(self):
        cam1_path = os.path.join(PROJECT_ROOT, "config", "DALIA", "hole_positions_cam1.json")
        with open(cam1_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        rois = [
            {
                "roi_id": f"B_{c['name']}",
                "hole_id": c["name"],
                "cx": c["coords"][0],
                "cy": c["coords"][1],
                "radius": c["coords"][2],
                "w": c.get("w", c["coords"][2]),
                "h": c.get("h", c["coords"][2]),
                "angle": c.get("angle", 0),
            }
            for c in data["circles"]
        ]
        specs = build_roi_patch_specs(rois, 800, 1280)
        # Reconstruct full-frame core masks to assert zero halo/bg overlap with ANY neighbor core
        core_full = {}
        for hid, sp in specs.items():
            m = np.zeros((800, 1280), dtype=bool)
            m[sp.y0:sp.y1, sp.x0:sp.x1] = sp.core_mask
            core_full[hid] = m

        for hid, sp in specs.items():
            halo_full = np.zeros((800, 1280), dtype=bool)
            halo_full[sp.y0:sp.y1, sp.x0:sp.x1] = sp.halo_mask
            bg_full = np.zeros((800, 1280), dtype=bool)
            bg_full[sp.y0:sp.y1, sp.x0:sp.x1] = sp.bg_mask
            for other_hid, other_core in core_full.items():
                if other_hid == hid:
                    continue
                self.assertFalse(np.any(halo_full & other_core), f"{hid} halo bled into {other_hid}")
                self.assertFalse(np.any(bg_full & other_core), f"{hid} bg bled into {other_hid}")


class LogicEngineThreeStateBurrTests(unittest.TestCase):
    def _make_rules_file(self, tmpdir: str) -> str:
        rules = {
            "rules": [
                {
                    "rule_id": "FACE_A_A1",
                    "input": {"face": "A", "hole_id": "A1"},
                    "expected_outputs": [
                        {"face": "F", "hole_id": "A2", "mandatory": True},
                        {"face": "D", "hole_id": "A25", "mandatory": True},
                    ],
                    "logic": "AND",
                    "execution": "auto",
                }
            ]
        }
        path = os.path.join(tmpdir, "connectivity_rules.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rules, f)
        return path

    def _make_baseline(self) -> dict:
        samples = {
            "F_A2": [{"t": i * 0.2, "effective_flux": 20000.0, "fill_ratio": 0.70, "g_p90": 210.0, "sat_ratio": 0.05} for i in range(10)],
            "D_A25": [{"t": i * 0.2, "effective_flux": 30000.0, "fill_ratio": 0.75, "g_p90": 220.0, "sat_ratio": 0.08} for i in range(10)],
        }
        entry = build_rule_baseline_entry(samples)
        return {
            "schema_version": 1,
            "manifold": "DALIA",
            "session_reference": {
                "enabled": True,
                "rule_id": "FACE_A_A7",
                "output_key": "B_CENTRE HOLE",
                "golden_ref_flux": 40000.0,
                "valid_scale_range": [0.40, 2.00],
            },
            "policy": {"enabled": True, "trim_initial_s": 0.0, "warn_flux_ratio": 0.65, "balance_warn_delta": 0.25},
            "rules": {"FACE_A_A1": entry},
        }

    def _feed_dwell(self, engine: LogicEngine, flux_f: float, flux_d: float, is_held: bool = False):
        results = []
        for step in range(4):
            res_f = {
                "face": "F",
                "is_held_frame": is_held,
                "detections": [{
                    "hole_id": "A2",
                    "laser": True,
                    "confidence": 0.95,
                    "telemetry": {"effective_flux": flux_f, "fill_ratio": 0.70, "sat_ratio": 0.05},
                }],
            }
            res_d = {
                "face": "D",
                "is_held_frame": is_held,
                "detections": [{
                    "hole_id": "A25",
                    "laser": True,
                    "confidence": 0.95,
                    "telemetry": {"effective_flux": flux_d, "fill_ratio": 0.75, "sat_ratio": 0.08},
                }],
            }
            results.extend(engine.update_state(res_f))
            results.extend(engine.update_state(res_d))
            time.sleep(0.03)
        return results

    def test_clean_pass_and_50pct_burr_warn_and_borescope_resolve(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            rules_path = self._make_rules_file(tmpdir)
            baseline = self._make_baseline()
            # Test save/load round-trip
            save_burr_baseline(tmpdir, "DALIA", baseline)
            loaded = load_burr_baseline(tmpdir, "DALIA")
            self.assertIsNotNone(loaded)

            engine = LogicEngine(rules_path, stable_window_s=0.06, burr_baseline=loaded)
            engine.guided_mode = True
            engine.build_guided_sequence(set("ABCDEF"))
            engine.start()
            engine.set_guided_step(0)

            # 1) Clean part -> PASS with burr_score ~ 1.0
            res_clean = self._feed_dwell(engine, 19500.0, 29500.0)
            self.assertEqual(len(res_clean), 1)
            self.assertEqual(res_clean[0].result, InspectionResult.PASS)
            assert res_clean[0].burr_score is not None
            self.assertAlmostEqual(res_clean[0].burr_score, 0.975, delta=0.02)

            # 2) Re-test with 50% blockage in D_A25 -> WARN
            self.assertTrue(engine.retest_active_rule())
            res_burr = self._feed_dwell(engine, 20000.0, 14000.0)
            self.assertEqual(len(res_burr), 1)
            self.assertEqual(res_burr[0].result, InspectionResult.WARN)
            self.assertIn("D_A25", res_burr[0].burr_reason)
            assert res_burr[0].burr_score is not None
            self.assertAlmostEqual(res_burr[0].burr_score, 0.467, delta=0.02)

            # 3) Operator confirms burr via borescope -> FAIL preserving prior burr_score
            resolved = engine.resolve_warning("FACE_A_A1", "FAIL", note="borescope_burr_confirmed")
            self.assertIsNotNone(resolved)
            assert resolved is not None
            self.assertEqual(resolved.result, InspectionResult.FAIL)
            self.assertEqual(resolved.decision_source, "borescope_confirm")
            assert resolved.burr_score is not None
            self.assertAlmostEqual(resolved.burr_score, 0.467, delta=0.02)
            self.assertIn("borescope_burr_confirmed", resolved.burr_reason)

    def test_session_power_scale_compensates_40pct_jd303_battery_droop(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            rules_path = self._make_rules_file(tmpdir)
            baseline = self._make_baseline()
            engine = LogicEngine(rules_path, stable_window_s=0.06, burr_baseline=baseline)
            engine.guided_mode = True
            engine.build_guided_sequence(set("ABCDEF"))
            engine.start()
            engine.set_guided_step(0)

            # Simulate JD-303 at 60% power (24,000 vs 40,000 golden ref)
            scale, valid, _ = engine.apply_session_power_reference(24000.0)
            self.assertTrue(valid)
            self.assertAlmostEqual(scale, 0.60, delta=0.01)

            # Clean manifold at 60% laser power -> 12,000 and 18,000 should PASS!
            res = self._feed_dwell(engine, 12000.0, 18000.0)
            self.assertEqual(len(res), 1)
            self.assertEqual(res[0].result, InspectionResult.PASS)
            assert res[0].burr_score is not None
            self.assertAlmostEqual(res[0].burr_score, 1.0, delta=0.02)

            # Out-of-range battery check (<40%) flags invalid
            _, ok_low, msg_low = compute_session_power_scale(baseline, 10000.0)
            self.assertFalse(ok_low)
            self.assertIn("outside", msg_low)

    def test_held_frames_excluded_from_dwell_samples_and_no_baseline_graceful_pass(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            rules_path = self._make_rules_file(tmpdir)
            engine = LogicEngine(rules_path, stable_window_s=0.05, burr_baseline=None)
            engine.guided_mode = True
            engine.build_guided_sequence(set("ABCDEF"))
            engine.start()
            engine.set_guided_step(0)
            res = self._feed_dwell(engine, 5000.0, 5000.0, is_held=True)
            self.assertEqual(len(res), 1)
            self.assertEqual(res[0].result, InspectionResult.PASS)
            self.assertIsNone(res[0].burr_score)
            tracker = engine._rule_trackers["FACE_A_A1"]
            self.assertEqual(tracker.telemetry_samples, {})


class SidecarLoggerAndFeasibilityStatsTests(unittest.TestCase):
    def test_warn_writes_jsonl_sidecar_while_preserving_15col_csv(self):
        with tempfile.TemporaryDirectory() as log_dir:
            logger = InspectionLogger(log_dir)
            logger.log_inspection({
                "rule_id": "FACE_A_A1",
                "result": "WARN",
                "input_hole": "A_A1",
                "expected_outputs": ["F_A2", "D_A25"],
                "detected_outputs": ["F_A2", "D_A25"],
                "missing_outputs": [],
                "decision_source": "camera_burr_check",
                "burr_score": 0.48,
                "burr_reason": "D_A25 flux 48% of golden",
                "output_metrics": {"D_A25": {"flux_ratio": 0.48}},
            })
            logger.stop()

            csv_path = os.path.join(log_dir, "inspection_report.csv")
            with open(csv_path, encoding="utf-8") as f:
                raw_csv = f.read()
            self.assertNotIn("intensity", raw_csv.lower())
            with open(csv_path, newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(list(rows[0].keys()), CSV_COLUMNS)
            self.assertEqual(rows[1]["Result"], "WARN")

            with open(logger.session_meta_path, encoding="utf-8") as f:
                meta = json.load(f)
            self.assertEqual(meta["warn_count"], 1)

            with open(logger.session_burr_log_path, encoding="utf-8") as f:
                lines = [json.loads(line) for line in f if line.strip()]
            self.assertEqual(len(lines), 1)
            self.assertEqual(lines[0]["burr_score"], 0.48)
            self.assertEqual(lines[0]["decision_source"], "camera_burr_check")

    def test_feasibility_separability_stats_go_and_upgrade_verdicts(self):
        self.assertGreater(cohens_d([100, 105, 98, 102, 95], [45, 50, 48, 52, 47]), 10.0)
        self.assertEqual(roc_auc_clean_gt_burr([100, 105, 98], [45, 50, 48]), 1.0)
        self.assertEqual(distribution_overlap_pct([100, 105, 98], [45, 50, 48]), 0.0)

        rows = []
        for i, v in enumerate([10000, 10400, 9800, 10200, 9900]):
            rows.append({"probe": "led", "exposure": "-8", "rule_id": "R1", "output_key": "B_H1",
                         "condition": "clean", "repeat": i + 1, "flux_p75": v, "fill_p75": 0.8, "sat_ratio_p75": 0.02})
        for i, v in enumerate([4800, 5100, 4900, 5200, 4700]):
            rows.append({"probe": "led", "exposure": "-8", "rule_id": "R1", "output_key": "B_H1",
                         "condition": "burr_50", "repeat": i + 1, "flux_p75": v, "fill_p75": 0.4, "sat_ratio_p75": 0.0})
        report = compute_separability_report(rows)
        self.assertEqual(report["entries"][0]["verdict"], "GO")


class CamBLatencyBenchmarkTests(unittest.TestCase):
    def test_cam_b_27_rois_1280x800_process_frame_under_10ms(self):
        cam1_path = os.path.join(PROJECT_ROOT, "config", "DALIA", "hole_positions_cam1.json")
        with tempfile.TemporaryDirectory() as tmpdir:
            worker = CameraWorker(
                usb_index=1,
                face="B",
                config_file=cam1_path,
                result_queue=Queue(),
                control_event=Event(),
                capture_settings={"log_dir": tmpdir},
            )
            self.assertTrue(worker.load_rois())
            self.assertEqual(len(worker.rois), 27)
            frame = np.full((800, 1280, 3), 20, dtype=np.uint8)
            cv2.circle(frame, (640, 400), 15, (10, 230, 10), -1)
            # Warmup (builds ROI patch specs)
            first = worker.process_frame(frame)
            self.assertIn("telemetry", first["detections"][0])
            self.assertFalse(first["is_held_frame"])

            times_ms = []
            for _ in range(50):
                t0 = time.perf_counter()
                worker.process_frame(frame)
                times_ms.append((time.perf_counter() - t0) * 1000.0)
            worker.trace.close()

        median_ms = float(np.median(times_ms))
        self.assertLess(median_ms, 10.0, f"Cam B 27-ROI process_frame median={median_ms:.2f}ms (budget <10ms)")


if __name__ == "__main__":
    unittest.main()
