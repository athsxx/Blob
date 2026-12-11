"""Unit tests & <10 ms latency benchmark for green-laser ROI patch detection,
glare rejection, dark-exposure frame quality, and zero R&D burr code verification.
"""

import json
import os
import re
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
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from camera_worker import CameraWorker, _frame_quality  # noqa: E402
from logic_engine import InspectionResult  # noqa: E402
from radiometry import (  # noqa: E402
    DEFAULT_RADIOMETRY_SETTINGS,
    SRGB_GAMMA,
    build_roi_patch_specs,
    measure_roi_patch,
)


def _linear_to_dn(val: float) -> int:
    return int(round(max(0.0, min(1.0, val)) ** (1.0 / SRGB_GAMMA) * 255.0))


class ZeroBurrCodebaseAuditTests(unittest.TestCase):
    """Phase 0 Gate T0.1: Enforce zero R&D burr/borescope code in production files."""

    def test_zero_burr_rnd_symbols_or_files_exist(self):
        self.assertFalse(os.path.exists(os.path.join(PROJECT_ROOT, "src", "burr_baseline.py")))
        self.assertFalse(os.path.exists(os.path.join(PROJECT_ROOT, "tools", "burr_feasibility_harness.py")))
        self.assertFalse(os.path.exists(os.path.join(PROJECT_ROOT, "tests", "test_burr_detection.py")))
        self.assertFalse(hasattr(InspectionResult, "WARN"))

        forbidden = re.compile(
            r"\b(?:burr_baseline|burr_score|burr_reason|burr_telemetry|borescope_confirm|camera_burr_check|burr_feasibility_harness)\b",
            re.IGNORECASE,
        )
        scan_roots = [
            os.path.join(PROJECT_ROOT, "src"),
            os.path.join(PROJECT_ROOT, "tools"),
            os.path.join(PROJECT_ROOT, "tests"),
        ]
        this_file = os.path.abspath(__file__)
        hits = []
        for root in scan_roots:
            if not os.path.isdir(root):
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d != "__pycache__"]
                for fn in filenames:
                    if not fn.endswith((".py", ".md")):
                        continue
                    full = os.path.abspath(os.path.join(dirpath, fn))
                    if full == this_file:
                        continue
                    with open(full, "r", encoding="utf-8", errors="replace") as f:
                        for lineno, line in enumerate(f, 1):
                            if forbidden.search(line):
                                hits.append(f"{os.path.relpath(full, PROJECT_ROOT)}:{lineno}: {line.strip()}")
        layout_path = os.path.join(PROJECT_ROOT, "layout.md")
        if os.path.isfile(layout_path):
            with open(layout_path, "r", encoding="utf-8") as f:
                for lineno, line in enumerate(f, 1):
                    if forbidden.search(line):
                        hits.append(f"layout.md:{lineno}: {line.strip()}")
        self.assertEqual(hits, [], f"Found forbidden R&D symbols:\n" + "\n".join(hits))


class FrameQualityDarkExposureTests(unittest.TestCase):
    def test_dark_short_exposure_with_localized_jd303_spot_is_ok(self):
        frame = np.full((800, 1280, 3), 8, dtype=np.uint8)
        cv2.circle(frame, (640, 400), 105, (10, 240, 10), -1)
        quality, stats = _frame_quality(frame)
        self.assertLess(stats["val_mean"], 40.0)
        self.assertGreater(stats["neon"], 0.025)
        self.assertEqual(quality, "ok")

    def test_dark_neon_horizontal_chroma_stripes_still_rejected(self):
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
            bg_dn = _linear_to_dn(amb_lin)
            f_full = np.full((300, 300, 3), bg_dn, dtype=np.uint8)
            f_half = np.full((300, 300, 3), bg_dn, dtype=np.uint8)
            cv2.circle(f_full, (150, 150), 12, (bg_dn, _linear_to_dn(amb_lin + 0.50), bg_dn), -1)
            cv2.circle(f_half, (150, 150), 12, (bg_dn, _linear_to_dn(amb_lin + 0.25), bg_dn), -1)

            _, _, _, _, tel_f = measure_roi_patch(f_full, spec, DEFAULT_RADIOMETRY_SETTINGS)
            _, _, _, _, tel_h = measure_roi_patch(f_half, spec, DEFAULT_RADIOMETRY_SETTINGS)
            ratios.append(tel_h["effective_flux"] / tel_f["effective_flux"])

        for r in ratios:
            self.assertAlmostEqual(r, 0.50, delta=0.04)

    def test_warm_yellow_glare_produces_zero_strict_green_excess(self):
        roi = {"roi_id": "A_H1", "hole_id": "H1", "cx": 100, "cy": 100, "w": 16, "h": 16, "radius": 16, "angle": 0}
        spec = build_roi_patch_specs([roi], 200, 200)["H1"]
        frame = np.full((200, 200, 3), (40, 170, 210), dtype=np.uint8)
        det, _, _, _, tel = measure_roi_patch(frame, spec, DEFAULT_RADIOMETRY_SETTINGS)
        self.assertFalse(det)
        self.assertEqual(tel["effective_flux"], 0.0)

    def test_saturated_white_core_halo_photometry_scales_monotonically(self):
        roi = {"roi_id": "A_H1", "hole_id": "H1", "cx": 100, "cy": 100, "w": 10, "h": 10, "radius": 10, "angle": 0}
        spec = build_roi_patch_specs([roi], 200, 200)["H1"]

        f_strong = np.full((200, 200, 3), 10, dtype=np.uint8)
        cv2.circle(f_strong, (100, 100), 16, (15, 220, 15), -1)
        cv2.circle(f_strong, (100, 100), 10, (255, 255, 255), -1)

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

        f_unsat = np.full((200, 200, 3), 10, dtype=np.uint8)
        cv2.circle(f_unsat, (100, 100), 10, (15, 220, 15), -1)
        _, _, _, _, tel_u = measure_roi_patch(f_unsat, spec, DEFAULT_RADIOMETRY_SETTINGS)
        self.assertGreater(tel_s["effective_flux"], tel_u["effective_flux"])

    def test_scale_aware_gate_rejects_centre_hole_glare_keeps_small_hole(self):
        small_roi = {"roi_id": "B_Z3", "hole_id": "Z3", "cx": 80, "cy": 80, "w": 6, "h": 6, "radius": 6, "angle": 0}
        big_roi = {"roi_id": "D_CENTRE", "hole_id": "CENTRE", "cx": 300, "cy": 300, "w": 84, "h": 84, "radius": 84, "angle": 0}
        specs = build_roi_patch_specs([small_roi, big_roi], 500, 500)

        frame = np.full((500, 500, 3), 15, dtype=np.uint8)
        cv2.circle(frame, (80, 80), 2, (10, 230, 10), -1)
        cv2.circle(frame, (300, 300), 2, (10, 230, 10), -1)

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
            first = worker.process_frame(frame)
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
