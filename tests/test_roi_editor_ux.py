"""Comprehensive UX & correctness tests for Workstream 1 (Option 1A) ROI Editor."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, Qt  # noqa: E402
from PyQt6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from roi_editor import (  # noqa: E402
    MAX_ZOOM,
    MIN_ZOOM,
    RoiCanvas,
    RoiEditorDialog,
    _load_circles,
    _place_non_overlapping_pill,
    _save_circles,
)


def _make_wheel_event(pos: QPointF, delta_y: int) -> QWheelEvent:
    return QWheelEvent(
        pos,
        pos,
        QPoint(0, 0),
        QPoint(0, delta_y),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )


def _make_mouse_event(
    etype: QEvent.Type,
    pos: QPointF,
    button: Qt.MouseButton,
    buttons: Qt.MouseButton,
) -> QMouseEvent:
    return QMouseEvent(
        etype,
        pos,
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )


class RoiEditorUxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def _make_canvas(self, w: int = 800, h: int = 500, img_w: int = 1280, img_h: int = 800) -> RoiCanvas:
        canvas = RoiCanvas()
        canvas.resize(w, h)
        frame = np.full((img_h, img_w, 3), 28, dtype=np.uint8)
        canvas.set_frame(frame)
        canvas.show()
        self.app.processEvents()
        return canvas

    def test_cursor_centric_zoom_pan_clamping_reset_and_zoomed_drag(self) -> None:
        canvas = self._make_canvas(800, 500, 1280, 800)
        try:
            fit_rect_1x = canvas._dest_rect()
            self.assertEqual(canvas._zoom, 1.0)
            self.assertEqual(canvas._pan, (0.0, 0.0))

            # Pick an off-center screen point inside the image
            anchor = QPointF(620.0, 340.0)
            img_before = canvas._to_image(anchor)
            self.assertIsNotNone(img_before)

            # Zoom in 4 wheel steps around anchor -> same image pixel stays under cursor
            for _ in range(4):
                canvas.wheelEvent(_make_wheel_event(anchor, 120))
            self.assertGreater(canvas._zoom, 2.0)
            img_after = canvas._to_image(anchor)
            self.assertIsNotNone(img_after)
            self.assertAlmostEqual(img_after[0], img_before[0], delta=1e-2)
            self.assertAlmostEqual(img_after[1], img_before[1], delta=1e-2)

            # Zoom in past MAX_ZOOM clamps at MAX_ZOOM
            for _ in range(25):
                canvas.wheelEvent(_make_wheel_event(anchor, 120))
            self.assertAlmostEqual(canvas._zoom, MAX_ZOOM, places=5)

            # Right-button drag panning clamps so image never flies off-screen
            start_pt = QPointF(400.0, 250.0)
            canvas.mousePressEvent(
                _make_mouse_event(
                    QEvent.Type.MouseButtonPress,
                    start_pt,
                    Qt.MouseButton.RightButton,
                    Qt.MouseButton.RightButton,
                )
            )
            self.assertTrue(canvas._panning)
            # Huge pan attempt far off-screen
            far_pt = QPointF(400.0 + 50000.0, 250.0 + 50000.0)
            canvas.mouseMoveEvent(
                _make_mouse_event(
                    QEvent.Type.MouseMove,
                    far_pt,
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.RightButton,
                )
            )
            rf = canvas._dest_rect_f()
            self.assertLessEqual(rf.left(), 0.01)
            self.assertLessEqual(rf.top(), 0.01)
            self.assertGreaterEqual(rf.right(), canvas.width() - 0.01)
            self.assertGreaterEqual(rf.bottom(), canvas.height() - 0.01)

            # Opposite extreme pan attempt
            far_neg = QPointF(400.0 - 50000.0, 250.0 - 50000.0)
            canvas.mouseMoveEvent(
                _make_mouse_event(
                    QEvent.Type.MouseMove,
                    far_neg,
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.RightButton,
                )
            )
            rf2 = canvas._dest_rect_f()
            self.assertLessEqual(rf2.left(), 0.01)
            self.assertLessEqual(rf2.top(), 0.01)
            self.assertGreaterEqual(rf2.right(), canvas.width() - 0.01)
            self.assertGreaterEqual(rf2.bottom(), canvas.height() - 0.01)

            canvas.mouseReleaseEvent(
                _make_mouse_event(
                    QEvent.Type.MouseButtonRelease,
                    far_neg,
                    Qt.MouseButton.RightButton,
                    Qt.MouseButton.NoButton,
                )
            )
            self.assertFalse(canvas._panning)

            # Reset view via reset_view() and hotkeys 0 / F
            canvas.reset_view()
            self.assertEqual(canvas._zoom, MIN_ZOOM)
            self.assertEqual(canvas._pan, (0.0, 0.0))
            self.assertEqual(canvas._dest_rect(), fit_rect_1x)

            # Zoom in to 2.5x via focus_ellipse and drag an ellipse with exact scaled delta
            canvas.ellipses = [{"name": "H1", "cx": 640.0, "cy": 400.0, "w": 20.0, "h": 20.0, "angle": 0.0}]
            canvas.focus_ellipse(0, zoom=2.5)
            self.assertAlmostEqual(canvas._zoom, 2.5, places=4)
            eff_scale = canvas._effective_scale()
            rf_z = canvas._dest_rect_f()
            center_screen = QPointF(rf_z.x() + 640.0 * eff_scale, rf_z.y() + 400.0 * eff_scale)

            canvas.mousePressEvent(
                _make_mouse_event(
                    QEvent.Type.MouseButtonPress,
                    center_screen,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                )
            )
            self.assertEqual(canvas.selected, 0)
            drag_dx, drag_dy = 50.0, -25.0
            moved = QPointF(center_screen.x() + drag_dx, center_screen.y() + drag_dy)
            canvas.mouseMoveEvent(
                _make_mouse_event(
                    QEvent.Type.MouseMove,
                    moved,
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.LeftButton,
                )
            )
            canvas.mouseReleaseEvent(
                _make_mouse_event(
                    QEvent.Type.MouseButtonRelease,
                    moved,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.NoButton,
                )
            )
            self.assertAlmostEqual(canvas.ellipses[0]["cx"], 640.0 + drag_dx / eff_scale, delta=0.5)
            self.assertAlmostEqual(canvas.ellipses[0]["cy"], 400.0 + drag_dy / eff_scale, delta=0.5)

            # Hotkey '0' and 'F' reset view
            canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_0, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(canvas._zoom, 1.0)
            canvas.zoom_by(2.0)
            self.assertAlmostEqual(canvas._zoom, 2.0, places=4)
            canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(canvas._zoom, 1.0)
        finally:
            canvas.close()

    def test_dalia_face_b_three_label_modes_and_zero_pill_overlaps_in_all_mode(self) -> None:
        face_b_path = os.path.join(ROOT, "config", "DALIA", "hole_positions_cam1.json")
        ellipses, cw, ch = _load_circles(face_b_path)
        self.assertEqual(len(ellipses), 27)
        img_w = cw or 1280
        img_h = ch or 720

        canvas = self._make_canvas(960, 600, img_w, img_h)
        try:
            canvas.ellipses = ellipses
            canvas.selected = 5  # CENTRE HOLE
            canvas.hovered = 10  # Ø6.5 (SR. NO. 1185) LD-LD

            # Default mode is "clean"
            self.assertEqual(canvas.label_mode, "clean")
            pm_clean = canvas.grab()
            self.assertFalse(pm_clean.isNull())

            # Cycle via hotkey L: clean -> numbers -> all -> clean
            seen_modes = []
            canvas.label_mode_changed.connect(seen_modes.append)

            canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_L, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(canvas.label_mode, "numbers")
            pm_numbers = canvas.grab()
            self.assertFalse(pm_numbers.isNull())

            canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_L, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(canvas.label_mode, "all")
            pm_all = canvas.grab()
            self.assertFalse(pm_all.isNull())

            # Verify ALL 27 pills placed with ZERO pill-pill overlaps
            placed = list(canvas._last_placed_pills)
            self.assertEqual(len(placed), 27)
            bounds = canvas._dest_rect().intersected(canvas.rect())
            for r in placed:
                self.assertTrue(bounds.contains(r), f"Pill {r} outside bounds {bounds}")
            for i in range(len(placed)):
                for j in range(i + 1, len(placed)):
                    self.assertFalse(
                        placed[i].intersects(placed[j]),
                        f"Overlapping pills in 'all' mode: {i}:{placed[i]} vs {j}:{placed[j]}",
                    )

            # Cycle back to clean
            canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_L, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(canvas.label_mode, "clean")
            self.assertEqual(seen_modes, ["numbers", "all", "clean"])

            # Direct unit check on _place_non_overlapping_pill for stacked ROIs -> displaced=True
            test_bounds = QRect(0, 0, 800, 500)
            r1, disp1 = _place_non_overlapping_pill(
                QPoint(400, 250), 16, 16, 90, 18, test_bounds, [], [QRect(388, 238, 24, 24)], self_idx=0
            )
            self.assertIsNotNone(r1)
            self.assertFalse(disp1)
            r2, disp2 = _place_non_overlapping_pill(
                QPoint(400, 250), 16, 16, 90, 18, test_bounds, [r1], [QRect(388, 238, 24, 24)], self_idx=0
            )
            self.assertIsNotNone(r2)
            self.assertTrue(disp2)
            self.assertFalse(r1.intersects(r2))
        finally:
            canvas.close()

    def test_placement_lightbox_dimming_and_smart_default_radius(self) -> None:
        canvas = self._make_canvas(800, 500, 1280, 800)
        try:
            # Empty face -> fallback 20.0
            self.assertEqual(canvas.default_placement_radius(), 20.0)

            # Small-hole face -> median 10 clamped to [14.0, 26.0] => 14.0
            canvas.ellipses = [
                {"name": f"S{i}", "cx": 200.0 + i * 80.0, "cy": 400.0, "w": 10.0, "h": 10.0, "angle": 0.0}
                for i in range(5)
            ]
            self.assertEqual(canvas.default_placement_radius(), 14.0)

            # Medium-hole face -> median 19.0
            canvas.ellipses = [
                {"name": "M1", "cx": 300.0, "cy": 400.0, "w": 18.0, "h": 20.0, "angle": 0.0},
                {"name": "M2", "cx": 500.0, "cy": 400.0, "w": 20.0, "h": 20.0, "angle": 0.0},
                {"name": "M3", "cx": 700.0, "cy": 400.0, "w": 16.0, "h": 18.0, "angle": 0.0},
            ]
            self.assertEqual(canvas.default_placement_radius(), 19.0)

            # Large-hole face -> median 50 clamped to 26.0
            canvas.ellipses = [
                {"name": "L1", "cx": 300.0, "cy": 400.0, "w": 50.0, "h": 50.0, "angle": 0.0},
            ]
            self.assertEqual(canvas.default_placement_radius(), 26.0)

            # Check lightbox dimming visually by grabbing before vs during placement mode
            canvas.ellipses = [
                {"name": "EXIST", "cx": 320.0, "cy": 400.0, "w": 12.0, "h": 12.0, "angle": 0.0},
            ]
            canvas.selected = -1
            canvas.label_mode = "all"
            img_normal = canvas.grab().toImage()

            canvas.place_name = "NEW_HOLE"
            canvas._cursor_in_image = True
            canvas.cursor_xy = (900.0, 400.0)
            img_lightbox = canvas.grab().toImage()
            # In lightbox mode, all idle pills are suppressed
            self.assertEqual(canvas._last_placed_pills, [])

            # Sample brightness around the EXIST ellipse ring (x=320, y=400, r=12 in 1280x800 -> screen (200, 250), r~7.5)
            rf = canvas._dest_rect_f()
            sc = canvas._effective_scale()
            ex = int(round(rf.x() + 320.0 * sc))
            ey = int(round(rf.y() + 400.0 * sc))

            def max_blue_near(qimg, cx, cy, half=12) -> int:
                best = 0
                for yy in range(cy - half, cy + half + 1):
                    for xx in range(cx - half, cx + half + 1):
                        best = max(best, qimg.pixelColor(xx, yy).blue())
                return best

            blue_normal = max_blue_near(img_normal, ex, ey)
            blue_dimmed = max_blue_near(img_lightbox, ex, ey)
            # Cyan stroke has high blue (~248) normally, and ~30% opacity over dark bg (~28) => ~95
            self.assertGreater(blue_normal, 180)
            self.assertLess(blue_dimmed, blue_normal - 60)

            # Click to place uses smart default radius (14.0 for the 12px existing hole)
            target_screen = QPointF(rf.x() + 900.0 * sc, rf.y() + 400.0 * sc)
            canvas.mousePressEvent(
                _make_mouse_event(
                    QEvent.Type.MouseButtonPress,
                    target_screen,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                )
            )
            self.assertIsNone(canvas.place_name)
            self.assertEqual(len(canvas.ellipses), 2)
            self.assertEqual(canvas.ellipses[1]["name"], "NEW_HOLE")
            self.assertEqual(canvas.ellipses[1]["w"], 14.0)
            self.assertEqual(canvas.ellipses[1]["h"], 14.0)
        finally:
            canvas.close()

    def test_smallest_area_hit_test_and_hover(self) -> None:
        canvas = self._make_canvas(800, 500, 1280, 800)
        try:
            big = {"name": "CENTRE HOLE", "cx": 579.0, "cy": 368.0, "w": 74.0, "h": 74.0, "angle": 0.0}
            small = {"name": "SMALL", "cx": 605.0, "cy": 368.0, "w": 12.0, "h": 12.0, "angle": 0.0}

            # Case 1: big before small
            canvas.ellipses = [dict(big), dict(small)]
            self.assertEqual(canvas._hit_test(605.0, 368.0), 1)
            self.assertEqual(canvas._hit_test(530.0, 368.0), 0)

            # Case 2: small before big (big is later in list, still must pick small!)
            canvas.ellipses = [dict(small), dict(big)]
            self.assertEqual(canvas._hit_test(605.0, 368.0), 0)
            self.assertEqual(canvas._hit_test(530.0, 368.0), 1)

            # Mouse hover & click pick smallest-area ellipse
            rf = canvas._dest_rect_f()
            sc = canvas._effective_scale()
            pt_small = QPointF(rf.x() + 605.0 * sc, rf.y() + 368.0 * sc)
            canvas.mouseMoveEvent(
                _make_mouse_event(
                    QEvent.Type.MouseMove,
                    pt_small,
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.NoButton,
                )
            )
            self.assertEqual(canvas.hovered, 0)
            canvas.mousePressEvent(
                _make_mouse_event(
                    QEvent.Type.MouseButtonPress,
                    pt_small,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                )
            )
            self.assertEqual(canvas.selected, 0)

            # Equal-area tie-break by center distance
            e1 = {"name": "EQ1", "cx": 200.0, "cy": 200.0, "w": 20.0, "h": 20.0, "angle": 0.0}
            e2 = {"name": "EQ2", "cx": 220.0, "cy": 200.0, "w": 20.0, "h": 20.0, "angle": 0.0}
            canvas.ellipses = [e1, e2]
            self.assertEqual(canvas._hit_test(205.0, 200.0), 0)
            self.assertEqual(canvas._hit_test(215.0, 200.0), 1)
        finally:
            canvas.close()

    def test_hold_h_raw_peek_toggle(self) -> None:
        canvas = self._make_canvas(800, 500, 1280, 800)
        try:
            canvas.ellipses = [{"name": "H1", "cx": 640.0, "cy": 400.0, "w": 30.0, "h": 30.0, "angle": 0.0}]
            canvas.selected = 0
            rf = canvas._dest_rect_f()
            sc = canvas._effective_scale()
            cx = int(round(rf.x() + 640.0 * sc))
            cy = int(round(rf.y() + 400.0 * sc))

            # With overlay visible, pixels inside/on selected ROI differ from raw gray (28, 28, 28)
            img_with_roi = canvas.grab().toImage()
            c_roi = img_with_roi.pixelColor(cx, cy)
            self.assertNotEqual((c_roi.red(), c_roi.green(), c_roi.blue()), (28, 28, 28))

            # Press H -> raw peek enabled
            canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_H, Qt.KeyboardModifier.NoModifier))
            self.assertTrue(canvas._peek_raw)

            # Auto-repeat H press keeps raw peek active
            canvas.keyPressEvent(
                QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_H, Qt.KeyboardModifier.NoModifier, "", True)
            )
            self.assertTrue(canvas._peek_raw)

            # Rendered center pixel is now pure raw frame pixel (28, 28, 28)
            img_raw = canvas.grab().toImage()
            c_raw = img_raw.pixelColor(cx, cy)
            self.assertEqual((c_raw.red(), c_raw.green(), c_raw.blue()), (28, 28, 28))

            # Auto-repeat H release is ignored
            canvas.keyReleaseEvent(
                QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_H, Qt.KeyboardModifier.NoModifier, "", True)
            )
            self.assertTrue(canvas._peek_raw)

            # Real H release turns raw peek off
            canvas.keyReleaseEvent(QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_H, Qt.KeyboardModifier.NoModifier))
            self.assertFalse(canvas._peek_raw)
        finally:
            canvas.close()

    def test_dialog_toolbar_list_sync_focus_and_reference_snapshot_save(self) -> None:
        tmp = tempfile.mkdtemp(prefix="roi_ux_test_")
        try:
            dalia_dir = os.path.join(tmp, "DALIA")
            os.makedirs(dalia_dir, exist_ok=True)
            rules_payload = {
                "rules": [
                    {
                        "rule_id": "R1",
                        "input": {"face": "B", "hole_id": "B15"},
                        "expected_outputs": [{"face": "B", "hole_id": "B16", "mandatory": True}],
                    },
                    {
                        "rule_id": "R2",
                        "input": {"face": "B", "hole_id": "A17"},
                        "expected_outputs": [{"face": "B", "hole_id": "B17", "mandatory": True}],
                    },
                ]
            }
            with open(os.path.join(dalia_dir, "connectivity_rules.json"), "w", encoding="utf-8") as f:
                json.dump(rules_payload, f)
            with open(os.path.join(tmp, "manifolds_registry.json"), "w", encoding="utf-8") as f:
                json.dump({"entries": [{"label": "DALIA", "folder": "DALIA"}]}, f)

            # Pre-seed 2 placed ROIs on Face B
            roi_b_path = os.path.join(dalia_dir, "hole_positions_cam1.json")
            _save_circles(
                roi_b_path,
                [
                    {"name": "B15", "cx": 400.0, "cy": 300.0, "w": 12.0, "h": 12.0, "angle": 0.0},
                    {"name": "B16", "cx": 700.0, "cy": 500.0, "w": 12.0, "h": 12.0, "angle": 0.0},
                ],
                1280,
                720,
            )
            # Verify backward-compat: default _save_circles has no ref_image key
            with open(roi_b_path, "r", encoding="utf-8") as f:
                raw_before = json.load(f)
            self.assertNotIn("ref_image", raw_before)

            cameras = [{"face": "B", "usb_index": 1, "enabled": True}]
            with patch.object(RoiEditorDialog, "_capture_current_face", return_value=None):
                dlg = RoiEditorDialog(
                    manifold="DALIA",
                    config_dir=tmp,
                    cameras=cameras,
                    setup_mode=True,
                    initial_face="B",
                )
            try:
                dlg._set_busy(False)
                # Toolbar widgets have NoFocus
                for w in (dlg.label_mode_combo, dlg.btn_zoom_out, dlg.btn_zoom_fit, dlg.btn_zoom_in):
                    self.assertEqual(w.focusPolicy(), Qt.FocusPolicy.NoFocus)

                # Apply a synthetic BGR frame
                frame = np.zeros((720, 1280, 3), dtype=np.uint8)
                frame[:, :, 1] = 90
                frame[100:200, 150:250, 2] = 200
                dlg._apply_captured_frame("B", frame)

                # Verify #1..#N prefixes in hole_list
                self.assertEqual(dlg.hole_list.count(), 4)
                for idx in range(dlg.hole_list.count()):
                    self.assertTrue(dlg.hole_list.item(idx).text().startswith(f"#{idx + 1}  "))

                # Smart default placement radius on small-hole face (12px -> clamped 14.0)
                self.assertEqual(dlg._default_placement_radius(), 14.0)

                # Labels combo <-> canvas sync both ways
                dlg.label_mode_combo.setCurrentIndex(1)  # "# IDs"
                self.assertEqual(dlg.canvas.label_mode, "numbers")
                dlg.canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_L, Qt.KeyboardModifier.NoModifier))
                self.assertEqual(dlg.canvas.label_mode, "all")
                self.assertEqual(dlg.label_mode_combo.currentData(), "all")

                # Canvas selection -> list highlight sync
                dlg.canvas.selected = 1  # B16
                dlg._update_readout()
                cur_item = dlg.hole_list.currentItem()
                self.assertIsNotNone(cur_item)
                self.assertEqual(cur_item.data(Qt.ItemDataRole.UserRole), "B16")

                # Double-click placed item in list -> selects & focuses at 2.5x zoom
                b15_item = next(
                    dlg.hole_list.item(i)
                    for i in range(dlg.hole_list.count())
                    if dlg.hole_list.item(i).data(Qt.ItemDataRole.UserRole) == "B15"
                )
                dlg._on_hole_list_double_clicked(b15_item)
                self.assertEqual(dlg.canvas.selected, 0)
                self.assertAlmostEqual(dlg.canvas._zoom, 2.5, places=4)

                # Zoom Fit button resets zoom to 1.0
                dlg.btn_zoom_fit.click()
                self.assertEqual(dlg.canvas._zoom, 1.0)

                # Save ROIs -> writes hole_positions_cam1.json with ref_image + atomic ref_cam1.png
                with patch("roi_editor.QMessageBox.information", return_value=None):
                    dlg._on_save()

                ref_path = os.path.join(dalia_dir, "ref_cam1.png")
                self.assertTrue(os.path.isfile(ref_path), "ref_cam1.png must be written on save")
                self.assertFalse(os.path.isfile(os.path.join(dalia_dir, ".ref_cam1.png.tmp.png")))
                with open(roi_b_path, "r", encoding="utf-8") as f:
                    saved_json = json.load(f)
                self.assertEqual(saved_json.get("ref_image"), "ref_cam1.png")

                import cv2

                read_back = cv2.imread(ref_path)
                self.assertIsNotNone(read_back)
                self.assertEqual(read_back.shape, (720, 1280, 3))
            finally:
                dlg.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
