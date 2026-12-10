"""Comprehensive tests for Workstream 2:
- Real-time laser-immune rigid manifold offset tracking (Option 2A)
- Fast-shift RoiPatchSpec preservation of zero-neighbor-bleed masks (< 1 ms)
- CameraWorker integration, commands, and combined INSERT | LOOK overlay banner
"""

import json
import math
import os
import sys
import tempfile
import time
import unittest
from queue import Queue
from threading import Event
from typing import List, Tuple

import cv2
import numpy as np

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(PROJECT_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from camera_worker import CameraWorker  # noqa: E402
from manifold_tracker import (  # noqa: E402
    ManifoldTracker,
    TrackingState,
    shift_roi_patch_specs,
    transform_roi_geometry,
)
from radiometry import build_roi_patch_specs  # noqa: E402


def _make_machined_manifold_frame(
    width: int = 1280,
    height: int = 800,
    seed: int = 42,
    mean_scale: float = 1.0,
) -> Tuple[np.ndarray, List[Tuple[int, int, int, int, float]]]:
    """Synthesize a realistic textured aerospace metal manifold frame with drilled holes."""
    rng = np.random.default_rng(seed)

    # Brushed aluminum base + fine machining grain
    y_grad = np.linspace(85.0, 145.0, height, dtype=np.float32)[:, None]
    x_grad = np.linspace(-18.0, 22.0, width, dtype=np.float32)[None, :]
    grain = rng.normal(0.0, 11.0, (height, width)).astype(np.float32)
    # Mild horizontal brushed streaks
    streaks = cv2.GaussianBlur(grain, (15, 3), 0) * 0.7 + grain * 0.5
    base = np.clip(y_grad + x_grad + streaks, 20.0, 220.0).astype(np.uint8)

    frame = cv2.merge([
        np.clip(base.astype(np.int16) + 4, 0, 255).astype(np.uint8),
        base,
        np.clip(base.astype(np.int16) - 3, 0, 255).astype(np.uint8),
    ])

    # Outer manifold block edge, chamfers, machined ribs, and bolt bosses
    cv2.rectangle(frame, (110, 70), (width - 110, height - 70), (190, 192, 195), 4)
    cv2.rectangle(frame, (132, 92), (width - 132, height - 92), (65, 68, 72), 2)

    # Machined flange pockets and high-contrast corner fiducials across all quadrants
    for fx in (190, 440, 840, 1080):
        for fy in (145, 395, 650):
            cv2.rectangle(frame, (fx - 26, fy - 18), (fx + 26, fy + 18), (72, 74, 78), 2)
            cv2.line(frame, (fx - 22, fy), (fx + 22, fy), (185, 188, 192), 2)
            cv2.line(frame, (fx, fy - 14), (fx, fy + 14), (55, 58, 62), 2)
            cv2.circle(frame, (fx - 15, fy - 10), 4, (205, 205, 205), -1)
            cv2.circle(frame, (fx + 15, fy + 10), 4, (45, 45, 48), -1)

    # Engraved serial markings and machined bolt heads
    cv2.putText(frame, "GODREJ AERO DALIA-M04", (250, 130), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (48, 50, 54), 2)
    cv2.putText(frame, "REV-C SN-2026-088", (780, 710), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (195, 198, 202), 2)

    # Drilled manifold holes (dark interiors + bright chamfered rims)
    rois: List[Tuple[int, int, int, int, float]] = [
        (320, 260, 22, 22, 0.0),
        (640, 250, 28, 28, 0.0),
        (960, 270, 20, 20, 0.0),
        (340, 540, 24, 24, 0.0),
        (650, 520, 32, 32, 0.0),
        (940, 550, 18, 18, 0.0),
    ]
    for cx, cy, rw, rh, _ in rois:
        cv2.circle(frame, (cx, cy), rw + 5, (198, 202, 205), 3)
        cv2.circle(frame, (cx, cy), rw, (16, 18, 20), -1)

    if mean_scale != 1.0:
        frame = np.clip(frame.astype(np.float32) * mean_scale, 0.0, 255.0).astype(np.uint8)

    return frame, rois


def _warp_rigid(
    frame: np.ndarray,
    dx: float,
    dy: float,
    dtheta_deg: float,
) -> np.ndarray:
    """Apply exact rigid rotation (CCW around center) + translation to frame."""
    h, w = frame.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), dtheta_deg, 1.0)
    M[0, 2] += dx
    M[1, 2] += dy
    return cv2.warpAffine(
        frame,
        M,
        (w, h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REFLECT_101,
    )


class ManifoldTrackerAccuracyTests(unittest.TestCase):
    def test_rigid_translation_and_rotation_with_laser_bloom_and_20pct_hand_occlusion(self):
        ref, rois = _make_machined_manifold_frame(1280, 800, seed=101)
        tracker = ManifoldTracker()
        self.assertTrue(tracker.set_reference(ref, rois_scaled=rois))

        # Apply rigid shift dx=+22, dy=-15, dtheta=+2.8 deg CCW
        live = _warp_rigid(ref, dx=22.0, dy=-15.0, dtheta_deg=2.8)

        # Add 110px green laser bloom with white-clipped core over a hole
        cv2.circle(live, (660, 235), 110, (18, 235, 22), -1)
        cv2.circle(live, (660, 235), 35, (255, 255, 255), -1)

        # Add 20% area hand occlusion on the right side (256 x 800 = 20% of 1280x800)
        hand_x0 = int(1280 * 0.80)
        live[:, hand_x0:] = (115, 138, 178)  # smooth skin tone

        st = tracker.update(live, laser_active=False, is_held=False, frame_ok=True)
        self.assertEqual(st.state, "locked")
        self.assertIn(st.method, ("orb", "ncc"))
        self.assertAlmostEqual(st.dx, 22.0, delta=1.5)
        self.assertAlmostEqual(st.dy, -15.0, delta=1.5)
        self.assertAlmostEqual(st.dtheta_deg, 2.8, delta=0.3)
        self.assertGreater(st.confidence, 0.4)

    def test_dark_short_exposure_frame_tracking_accuracy(self):
        # Mean ~ 12 dark short-exposure workshop frame
        ref_dark, rois = _make_machined_manifold_frame(1280, 800, seed=202, mean_scale=0.105)
        self.assertGreater(float(np.mean(ref_dark)), 8.0)
        self.assertLess(float(np.mean(ref_dark)), 18.0)

        tracker = ManifoldTracker()
        self.assertTrue(tracker.set_reference(ref_dark, rois_scaled=rois))

        live_dark = _warp_rigid(ref_dark, dx=-18.0, dy=14.0, dtheta_deg=-1.9)
        st = tracker.update(live_dark, laser_active=False, is_held=False, frame_ok=True)
        self.assertEqual(st.state, "locked")
        self.assertAlmostEqual(st.dx, -18.0, delta=1.5)
        self.assertAlmostEqual(st.dy, 14.0, delta=1.5)
        self.assertAlmostEqual(st.dtheta_deg, -1.9, delta=0.3)

    def test_laser_active_freeze_gate_holds_exact_previous_offset(self):
        ref, rois = _make_machined_manifold_frame(1280, 800, seed=303)
        tracker = ManifoldTracker()
        tracker.set_reference(ref, rois_scaled=rois)

        live_initial = _warp_rigid(ref, dx=14.0, dy=-9.0, dtheta_deg=1.2)
        st1 = tracker.update(live_initial)
        self.assertEqual(st1.state, "locked")
        locked_dx, locked_dy, locked_dt = st1.dx, st1.dy, st1.dtheta_deg

        # Feed a completely different frame while laser_active=True -> MUST freeze and hold exact pose
        perturbed = _warp_rigid(ref, dx=-30.0, dy=25.0, dtheta_deg=-3.0)
        st_frozen = tracker.update(perturbed, laser_active=True)
        self.assertEqual(st_frozen.state, "frozen")
        self.assertEqual(st_frozen.method, "hold")
        self.assertEqual(st_frozen.dx, locked_dx)
        self.assertEqual(st_frozen.dy, locked_dy)
        self.assertEqual(st_frozen.dtheta_deg, locked_dt)

        # Also verify is_held=True and frame_ok=False freeze gates
        st_held = tracker.update(perturbed, is_held=True)
        self.assertEqual(st_held.state, "frozen")
        self.assertEqual(st_held.dx, locked_dx)

        st_bad = tracker.update(perturbed, frame_ok=False)
        self.assertEqual(st_bad.state, "frozen")
        self.assertEqual(st_bad.dx, locked_dx)

    def test_out_of_range_rejection_holds_pose_and_refuses_to_jump(self):
        ref, rois = _make_machined_manifold_frame(1280, 800, seed=404)
        tracker = ManifoldTracker(max_shift_px=60.0, max_rot_deg=6.0)
        tracker.set_reference(ref, rois_scaled=rois)

        # First establish a valid lock at (+10, -6, 0.0)
        live_ok = _warp_rigid(ref, dx=10.0, dy=-6.0, dtheta_deg=0.0)
        st1 = tracker.update(live_ok)
        self.assertEqual(st1.state, "locked")
        locked_dx, locked_dy = st1.dx, st1.dy

        # Now shift manifold by dx=+95 px (well outside 60 px hard limit)
        live_far = _warp_rigid(ref, dx=95.0, dy=0.0, dtheta_deg=0.0)
        # Allow any motion-freeze gate to settle if thumbnail diff > 14
        st_oor = None
        for _ in range(4):
            st_oor = tracker.update(live_far)
            if st_oor.state != "frozen":
                break

        assert st_oor is not None
        self.assertEqual(st_oor.state, "out_of_range")
        self.assertAlmostEqual(st_oor.dx, locked_dx, delta=1e-6)
        self.assertAlmostEqual(st_oor.dy, locked_dy, delta=1e-6)

    def test_bump_requires_two_consecutive_consistent_measurements(self):
        ref, rois = _make_machined_manifold_frame(1280, 800, seed=505)
        tracker = ManifoldTracker()
        tracker.set_reference(ref, rois_scaled=rois)

        # Initial lock at (0, 0)
        st0 = tracker.update(ref)
        self.assertEqual(st0.state, "locked")
        self.assertAlmostEqual(st0.dx, 0.0, delta=0.5)

        # Real bump to (+20, -12): settle motion gate first if triggered
        bumped = _warp_rigid(ref, dx=20.0, dy=-12.0, dtheta_deg=0.0)
        # Keep feeding bumped until motion gate clears; first post-motion reading must HOLD previous (0, 0)
        states = []
        for _ in range(6):
            st = tracker.update(bumped)
            if st.state != "frozen":
                states.append(st)
            if len(states) >= 2:
                break

        self.assertGreaterEqual(len(states), 2)
        # 1st consistent reading holds old pose
        self.assertEqual(states[0].method, "hold")
        self.assertAlmostEqual(states[0].dx, 0.0, delta=0.5)
        # 2nd consecutive consistent reading snaps to bumped pose
        self.assertIn(states[1].method, ("orb", "ncc"))
        self.assertAlmostEqual(states[1].dx, 20.0, delta=1.5)
        self.assertAlmostEqual(states[1].dy, -12.0, delta=1.5)

    def test_tier2_ncc_fallback_recovers_shift_when_orb_is_unavailable(self):
        ref, rois = _make_machined_manifold_frame(1280, 800, seed=606)
        tracker = ManifoldTracker()
        tracker.set_reference(ref, rois_scaled=rois)
        # Force Tier-1 ORB to yield nothing so Tier-2 NCC fallback is exercised
        tracker._ref_des = None
        tracker._ref_kps = []

        live = _warp_rigid(ref, dx=16.0, dy=-12.0, dtheta_deg=0.0)
        st = tracker.update(live)
        self.assertEqual(st.state, "locked")
        self.assertEqual(st.method, "ncc")
        self.assertAlmostEqual(st.dx, 16.0, delta=1.5)
        self.assertAlmostEqual(st.dy, -12.0, delta=1.5)

    def test_transform_roi_geometry_matches_rigid_warp(self):
        cx, cy, rw, rh, angle = 900, 260, 22, 18, 15.0
        px, py = 640.0, 400.0
        dx, dy, dtheta = 22.0, -15.0, 2.8
        nx, ny, nrw, nrh, nangle = transform_roi_geometry(
            cx, cy, rw, rh, angle, dx, dy, dtheta, px, py
        )
        M = cv2.getRotationMatrix2D((px, py), dtheta, 1.0)
        M[0, 2] += dx
        M[1, 2] += dy
        exp_x = M[0, 0] * cx + M[0, 1] * cy + M[0, 2]
        exp_y = M[1, 0] * cx + M[1, 1] * cy + M[1, 2]
        self.assertEqual(nx, int(round(exp_x)))
        self.assertEqual(ny, int(round(exp_y)))
        self.assertEqual((nrw, nrh), (rw, rh))
        # OpenCV cv2.ellipse angle is clockwise (+CW), opposite to CCW dtheta_deg
        self.assertAlmostEqual(nangle, angle - dtheta, places=5)
        # Verify an oblique ellipse rotated by +dtheta CCW matches cv2.warpAffine pixel-for-pixel
        base_mask = np.zeros((800, 1280), dtype=np.uint8)
        cv2.ellipse(base_mask, (cx, cy), (rw * 2, max(4, rh // 2)), angle, 0, 360, 255, -1)
        warped_mask = cv2.warpAffine(base_mask, M, (1280, 800), flags=cv2.INTER_NEAREST)
        transformed_mask = np.zeros((800, 1280), dtype=np.uint8)
        cv2.ellipse(transformed_mask, (nx, ny), (nrw * 2, max(4, nrh // 2)), nangle, 0, 360, 255, -1)
        inter = int(np.count_nonzero((warped_mask > 0) & (transformed_mask > 0)))
        union = int(np.count_nonzero((warped_mask > 0) | (transformed_mask > 0)))
        self.assertGreater(inter / max(union, 1), 0.90)

    def test_motion_gate_freezes_and_requires_two_still_frames_to_unfreeze(self):
        ref, rois = _make_machined_manifold_frame(1280, 800, seed=909)
        tracker = ManifoldTracker()
        tracker.set_reference(ref, rois_scaled=rois)

        st0 = tracker.update(ref)
        self.assertEqual(st0.state, "locked")

        # Sudden large brightness/hand wave across frame (mean Red abs diff > 14)
        waved = np.clip(ref.astype(np.int16) + 40, 0, 255).astype(np.uint8)
        st_wave = tracker.update(waved)
        self.assertEqual(st_wave.state, "frozen")
        self.assertEqual(st_wave.method, "hold")

        # 1st still frame -> must remain frozen
        st_still1 = tracker.update(waved)
        self.assertEqual(st_still1.state, "frozen")

        # 2nd consecutive still frame -> unfreezes and locks again
        st_still2 = tracker.update(waved)
        self.assertEqual(st_still2.state, "locked")

    def test_over_20pct_laser_glare_mask_triggers_freeze(self):
        ref, rois = _make_machined_manifold_frame(1280, 800, seed=910)
        tracker = ManifoldTracker()
        tracker.set_reference(ref, rois_scaled=rois)
        self.assertEqual(tracker.update(ref).state, "locked")

        # Cover 30% of frame with bright green laser glare (still keep red thumb diff <= 14)
        flooded = ref.copy()
        flooded[:, : int(1280 * 0.30), 1] = 250  # Green channel saturated, Red unchanged
        st = tracker.update(flooded)
        self.assertEqual(st.state, "frozen")
        self.assertEqual(st.method, "hold")

    def test_tracking_state_to_dict_is_json_safe(self):
        st = TrackingState(
            enabled=True,
            state="locked",
            dx=12.3456,
            dy=-7.891,
            dtheta_deg=1.23456,
            confidence=0.87654,
            inliers=42,
            method="orb",
        )
        d = st.to_dict()
        encoded = json.dumps(d)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["state"], "locked")
        self.assertEqual(decoded["inliers"], 42)
        self.assertEqual(decoded["method"], "orb")
        self.assertAlmostEqual(decoded["dx"], 12.35, places=2)
        self.assertAlmostEqual(decoded["dtheta_deg"], 1.235, places=3)


class FastShiftFaceBZeroBleedTests(unittest.TestCase):
    def test_shift_roi_patch_specs_preserves_zero_bleed_and_under_1ms_on_face_b(self):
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
        self.assertEqual(len(rois), 27)
        base_specs = build_roi_patch_specs(rois, 800, 1280)

        # Benchmark shift_roi_patch_specs over 100 iterations
        times_ms = []
        shifted = None
        for _ in range(100):
            t0 = time.perf_counter()
            shifted = shift_roi_patch_specs(base_specs, 18, -12, 800, 1280)
            times_ms.append((time.perf_counter() - t0) * 1000.0)

        self.assertIsNotNone(shifted)
        assert shifted is not None
        self.assertEqual(len(shifted), 27)
        median_ms = float(np.median(times_ms))
        self.assertLess(median_ms, 1.0, f"shift_roi_patch_specs median={median_ms:.3f}ms (budget <1ms)")

        # Verify mask arrays are reused zero-copy and zero halo/bg bleed into any neighbor core
        core_full = {}
        for hid, sp in shifted.items():
            base = base_specs[hid]
            self.assertIs(sp.core_mask, base.core_mask)
            self.assertIs(sp.halo_mask, base.halo_mask)
            self.assertIs(sp.bg_mask, base.bg_mask)
            self.assertEqual(sp.cx, base.cx + 18)
            self.assertEqual(sp.cy, base.cy - 12)
            m = np.zeros((800, 1280), dtype=bool)
            m[sp.y0 : sp.y1, sp.x0 : sp.x1] = sp.core_mask
            core_full[hid] = m

        for hid, sp in shifted.items():
            halo_full = np.zeros((800, 1280), dtype=bool)
            halo_full[sp.y0 : sp.y1, sp.x0 : sp.x1] = sp.halo_mask
            bg_full = np.zeros((800, 1280), dtype=bool)
            bg_full[sp.y0 : sp.y1, sp.x0 : sp.x1] = sp.bg_mask
            for other_hid, other_core in core_full.items():
                if other_hid == hid:
                    continue
                self.assertFalse(np.any(halo_full & other_core), f"{hid} halo bled into {other_hid}")
                self.assertFalse(np.any(bg_full & other_core), f"{hid} bg bled into {other_hid}")

        # Boundary clipping must return None so caller falls back to full rebuild
        self.assertIsNone(shift_roi_patch_specs(base_specs, 1200, 0, 800, 1280))


class CameraWorkerTrackingAndBannerTests(unittest.TestCase):
    def _make_worker_with_temp_config(self, tmpdir: str, ref_img: np.ndarray) -> CameraWorker:
        cfg_path = os.path.join(tmpdir, "hole_positions_cam0.json")
        ref_path = os.path.join(tmpdir, "ref_cam0.png")
        cv2.imwrite(ref_path, ref_img)
        cfg = {
            "calib_width": 1280,
            "calib_height": 800,
            "circles": [
                {"name": "A1", "coords": [320, 260, 22], "w": 22, "h": 22, "angle": 0},
                {"name": "A2", "coords": [640, 250, 28], "w": 28, "h": 28, "angle": 0},
                {"name": "A3", "coords": [960, 270, 20], "w": 20, "h": 20, "angle": 0},
            ],
        }
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        worker = CameraWorker(
            usb_index=0,
            face="A",
            config_file=cfg_path,
            result_queue=Queue(),
            control_event=Event(),
            capture_settings={"log_dir": tmpdir},
            snapshot_queue=Queue(),
        )
        self.assertTrue(worker.load_rois())
        return worker

    def test_worker_loads_ref_shifts_rois_and_handles_tracking_commands(self):
        ref, _ = _make_machined_manifold_frame(1280, 800, seed=707)
        with tempfile.TemporaryDirectory() as tmpdir:
            worker = self._make_worker_with_temp_config(tmpdir, ref)
            try:
                # Shifted live frame with green laser inside shifted A2 hole (640+20, 250-14)
                live = _warp_rigid(ref, dx=20.0, dy=-14.0, dtheta_deg=0.0)
                st = worker._update_tracking(live, is_held_frame=False, frame_ok=True, force=True)
                self.assertEqual(st.state, "locked")
                self.assertAlmostEqual(st.dx, 20.0, delta=1.5)
                self.assertAlmostEqual(st.dy, -14.0, delta=1.5)

                # Verify active ROI spec moved to follow manifold
                spec_a2 = worker.roi_specs["A2"]
                self.assertAlmostEqual(spec_a2.cx, 660, delta=2)
                self.assertAlmostEqual(spec_a2.cy, 236, delta=2)

                # Process frame includes additive 'tracking' dict
                res = worker.process_frame(live)
                self.assertIn("tracking", res)
                self.assertEqual(res["tracking"]["state"], "locked")
                self.assertAlmostEqual(res["tracking"]["dx"], 20.0, delta=1.5)

                # Disable tracking -> resets offset & restores base ROI specs
                worker._handle_command({"action": "set_tracking", "enabled": False})
                self.assertEqual(worker._active_track_offset, (0.0, 0.0, 0.0))
                self.assertEqual(worker.roi_specs["A2"].cx, 640)
                self.assertEqual(worker.roi_specs["A2"].cy, 250)
                self.assertEqual(worker._last_tracking_state.state, "off")

                # Re-enable, lock_reference with persist=True, and reset_offset
                worker._handle_command({"action": "set_tracking", "enabled": True})
                worker._last_good = live.copy()
                worker._handle_command({"action": "lock_reference", "persist": True})
                self.assertEqual(worker._active_track_offset, (0.0, 0.0, 0.0))
                self.assertTrue(os.path.isfile(os.path.join(tmpdir, "ref_cam0.png")))

                # Drain acks from snapshot_queue and verify lock_reference ack
                acks = []
                while not worker.snapshot_queue.empty():
                    acks.append(worker.snapshot_queue.get_nowait())
                lock_acks = [a for a in acks if a.get("action") == "lock_reference"]
                self.assertEqual(len(lock_acks), 1)
                self.assertTrue(lock_acks[0]["ok"])
                self.assertTrue(lock_acks[0]["persisted"])

                worker._handle_command({"action": "reset_offset"})
                self.assertEqual(worker._active_track_offset, (0.0, 0.0, 0.0))
            finally:
                worker.trace.close()

    def test_combined_insert_and_look_banner_and_tracking_pill_rendering(self):
        ref, _ = _make_machined_manifold_frame(1280, 800, seed=808)
        with tempfile.TemporaryDirectory() as tmpdir:
            worker = self._make_worker_with_temp_config(tmpdir, ref)
            try:
                worker._build_roi_masks(800, 1280)
                # Dual-role same-face step (e.g. DALIA same-face I/O rule)
                worker._handle_command({
                    "action": "set_highlights",
                    "input_holes": ["A1"],
                    "output_holes": ["A2", "A3"],
                })
                banner_text, banner_color = worker._build_overlay_banner()
                self.assertEqual(banner_text, "INSERT: A1 | LOOK: A2, A3")
                self.assertEqual(banner_color, (196, 152, 82))

                # Input-only and output-only remain clean
                worker._handle_command({"action": "set_highlights", "input_holes": ["A1"], "output_holes": []})
                self.assertEqual(worker._build_overlay_banner()[0], "INSERT: A1")
                worker._handle_command({"action": "set_highlights", "input_holes": [], "output_holes": ["A2"]})
                self.assertEqual(worker._build_overlay_banner()[0], "LOOK: A2")

                # Restore dual-role and test tracking pills for every state
                worker._handle_command({
                    "action": "set_highlights",
                    "input_holes": ["A1"],
                    "output_holes": ["A2"],
                })
                worker._last_tracking_state = TrackingState(
                    enabled=True, state="locked", dx=8.0, dy=-3.0, dtheta_deg=0.9
                )
                pill_text, pill_color = worker._build_tracking_pill()
                self.assertEqual(pill_text, "TRK +8,-3px +0.9deg")
                self.assertEqual(pill_color, (128, 194, 118))

                worker._last_tracking_state = TrackingState(enabled=True, state="locked")
                self.assertEqual(worker._build_tracking_pill()[0], "TRK LOCKED")

                worker._last_tracking_state = TrackingState(enabled=True, state="frozen")
                self.assertEqual(worker._build_tracking_pill()[0], "TRK HOLD")

                worker._last_tracking_state = TrackingState(enabled=True, state="out_of_range")
                self.assertEqual(worker._build_tracking_pill()[0], "TRK LIMIT")

                # Draw overlays and ensure bottom-left banner and bottom-right pill render cleanly
                drawn = worker.draw_overlays(ref, [])
                self.assertEqual(drawn.shape, ref.shape)
                # Bottom-left banner region should differ from raw frame
                self.assertTrue(np.any(drawn[740:800, 0:420] != ref[740:800, 0:420]))
                # Bottom-right pill region should differ from raw frame
                self.assertTrue(np.any(drawn[740:800, 960:1280] != ref[740:800, 960:1280]))
            finally:
                worker.trace.close()


if __name__ == "__main__":
    unittest.main()
