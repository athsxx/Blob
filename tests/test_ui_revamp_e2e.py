"""Comprehensive end-to-end verification for the revamped PyQt6 UI, backend links,
Light/Dark theming, all buttons/signals, modals, and ROI placement/movement/rendering.
"""
import json
import os
import queue
import shutil
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from unittest.mock import patch
from PyQt6.QtWidgets import QApplication, QMessageBox

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from camera_worker import CameraWorker  # noqa: E402
from dashboard import (  # noqa: E402
    DashboardWindow,
    InspectionSummaryDialog,
    ManualCheckDialog,
    OverrideDialog,
)
from logic_engine import LogicEngine  # noqa: E402
from manifold_setup_ui import AddManifoldDialog, IMPORT_SPREADSHEET  # noqa: E402
from roi_editor import (  # noqa: E402
    RoiCanvas,
    RoiEditorDialog,
    _load_circles,
    _save_circles,
)
from rule_editor_ui import RuleEditorDialog  # noqa: E402
from ui_theme import build_stylesheet, get_theme  # noqa: E402


class UiRevampEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_temp_config(self) -> str:
        tmp = tempfile.mkdtemp(prefix="manifold_ui_test_")
        shutil.copytree(os.path.join(ROOT, "config"), os.path.join(tmp, "config"))
        # Ensure port map exists for setup-complete navigation tests
        pm = os.path.join(tmp, "config", "camera_port_map.json")
        if not os.path.isfile(pm):
            with open(pm, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "entries": [
                            {"face": face, "usb_index": idx, "port_path": f"PORT_{idx}"}
                            for idx, face in enumerate("ABCDEF")
                        ]
                    },
                    f,
                )
        return tmp

    def test_theme_switching_and_godrej_svg_persistence(self):
        tmp = self._make_temp_config()
        try:
            cdir = os.path.join(tmp, "config")
            win = DashboardWindow(
                total_rules=74,
                cameras=[],
                project_root=ROOT,
                config_dir=cdir,
                cameras_file=os.path.join(cdir, "cameras.json"),
            )
            self.assertTrue(win.godrej_logo.has_svg, "Official assets/godrej-logo.svg must load")

            win.apply_theme("dark", persist=True)
            self.assertEqual(get_theme(), "dark")
            self.assertEqual(win.btn_theme_dark.property("active"), "true")
            self.assertEqual(win.btn_theme_light.property("active"), "false")

            with open(os.path.join(cdir, "last_session.json"), encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved.get("theme"), "dark")

            win.apply_theme("light", persist=True)
            self.assertEqual(get_theme(), "light")
            self.assertEqual(win.btn_theme_light.property("active"), "true")
            win.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_all_pages_buttons_signals_and_stepper_navigation(self):
        tmp = self._make_temp_config()
        try:
            cdir = os.path.join(tmp, "config")
            win = DashboardWindow(
                total_rules=74,
                cameras=[],
                project_root=ROOT,
                config_dir=cdir,
                cameras_file=os.path.join(cdir, "cameras.json"),
            )
            win.resize(1360, 820)
            win.show()
            self.app.processEvents()

            # Page 0: Mode selection radio rows & Step Bar live update
            self.assertEqual(win.stacked_widget.currentIndex(), 0)
            self.assertEqual(win.mode_page._row_seq.property("selected"), "true")
            win.mode_page._row_manual.clicked.emit()
            self.assertEqual(win.mode_page._row_manual.property("selected"), "true")
            self.assertEqual(win._step_btns[1].text(), "2. Rule & Job")
            win.mode_page._row_seq.clicked.emit()
            self.assertEqual(win._step_btns[1].text(), "2. Manifold & Job")

            # Open setup now jumps straight to Page 3
            win.mode_page.btn_redo.click()
            self.assertEqual(win.stacked_widget.currentIndex(), 3)
            self.assertEqual(win.prep_page.face_table.rowCount(), 6)

            # Step Bar 1. Mode returns to Page 0
            win._step_btns[0].click()
            self.assertEqual(win.stacked_widget.currentIndex(), 0)

            # Page 0 Continue -> Page 1 (Sequential)
            win.mode_page.chk_redo_setup.setChecked(True)
            win.mode_page.btn_continue.click()
            self.assertEqual(win.stacked_widget.currentIndex(), 1)
            self.assertTrue(win._force_setup)

            # Page 1: Required fields block empty submit & update live log folder preview
            self.assertFalse(win.manifold_page.validate_operator_metadata(show_dialog=False))
            self.assertEqual(win.manifold_page.edit_prod_order_no.property("missing"), "true")
            win.manifold_page.edit_prod_order_no.setText("PO-2026-019")
            win.manifold_page.edit_operation_no.setText("OP-040")
            win.manifold_page.edit_salary_code.setText("EMP-1042")
            self.assertIn("PO-2026-019_OP-040", win.manifold_page.lbl_log_folder.text())
            self.assertTrue(win.manifold_page.validate_operator_metadata(show_dialog=False))
            self.assertEqual(win.manifold_page.edit_prod_order_no.property("missing"), "false")

            # Page 1 Back -> Page 0 -> Manual -> Page 2
            win.manifold_page.sig_back.emit()
            self.assertEqual(win.stacked_widget.currentIndex(), 0)
            win.mode_page._row_manual.clicked.emit()
            win.mode_page.btn_continue.click()
            self.assertEqual(win.stacked_widget.currentIndex(), 2)
            self.assertTrue(win.manual_setup_page.lbl_rule_id.text() not in ("", "—"))

            # Page 2 -> Camera & ROI Setup -> Page 3 -> Back -> Page 2
            win.manual_setup_page.sig_open_camera_setup.emit("DALIA")
            self.assertEqual(win.stacked_widget.currentIndex(), 3)
            win._step_btns[1].click()
            self.assertEqual(win.stacked_widget.currentIndex(), 2)

            # Page 4: Live Dashboard transport, voice, prev/next, Grid 3x2 <-> Focus Active
            engine = LogicEngine(os.path.join(cdir, "DALIA", "connectivity_rules.json"))
            seq = engine.build_guided_sequence(set("ABCDEF"))
            win.load_guided_sequence(seq)
            win.stacked_widget.setCurrentIndex(4)
            win.begin_camera_handshake(6)
            win.report_camera_opening("A", 1, 6)
            win.finish_camera_handshake()
            self.assertTrue(win.btn_start.isEnabled())

            events = []
            win.sig_start.connect(lambda: events.append("start"))
            win.sig_pause.connect(lambda: events.append("pause"))
            win.sig_resume.connect(lambda: events.append("resume"))
            win.sig_stop.connect(lambda: events.append("stop"))
            win.sig_voice_toggled.connect(lambda on: events.append(f"voice:{on}"))
            win.sig_prev_step.connect(lambda: events.append("prev"))
            win.sig_next_step.connect(lambda: events.append("next"))

            win.btn_start.click()
            self.assertIn("start", events)
            self.assertTrue(win.btn_stop.isEnabled())
            self.assertTrue(win.btn_pause.isEnabled())

            win.btn_pause.click()
            self.assertIn("pause", events)
            self.assertTrue(win.btn_resume.isEnabled())

            win.btn_resume.click()
            self.assertIn("resume", events)

            win.btn_voice.click()
            self.assertIn("voice:False", events)
            self.assertEqual(win.btn_voice.text(), "Voice: Off")

            # Next is disabled while running; Prev is disabled on step 1 and enabled afterwards
            self.assertFalse(win.instruction_panel.btn_next_step.isEnabled())
            self.assertFalse(win.instruction_panel.btn_prev_step.isEnabled())
            win.update_guided_step(1)
            self.assertTrue(win.instruction_panel.btn_prev_step.isEnabled())
            win.instruction_panel.btn_prev_step.click()
            self.assertIn("prev", events)
            self.assertNotIn("next", events)

            # Toggle Focus Active <-> Grid 2x3 camera layouts & verify cut-to-cut fill
            self.assertEqual(win.btn_cam_grid.text(), "Grid 2×3")
            win.set_camera_layout_mode("focus")
            self.assertEqual(win._camera_layout_mode, "focus")
            self.assertEqual(win.camera_grid.count(), 6)
            win.set_camera_layout_mode("grid")
            self.assertEqual(win._camera_layout_mode, "grid")
            self.assertEqual(win.camera_grid.count(), 6)
            # Feed scales with KeepAspectRatio inside feed_label (zero clipping, preserved aspect ratio)
            sample_frame = np.full((400, 640, 3), 40, dtype=np.uint8)
            cw_a = win.camera_widgets["CAM_A"]
            cw_a.update_frame(sample_frame)
            self.app.processEvents()
            pm = cw_a.feed_label.pixmap()
            self.assertIsNotNone(pm)
            self.assertGreater(pm.width(), 0)
            self.assertGreater(pm.height(), 0)
            self.assertLessEqual(pm.width(), cw_a.feed_label.width())
            self.assertLessEqual(pm.height(), cw_a.feed_label.height())
            self.assertTrue(
                pm.width() == cw_a.feed_label.width() or pm.height() == cw_a.feed_label.height(),
                "KeepAspectRatio must fit tightly against at least one axis",
            )
            self.assertAlmostEqual(pm.width() / pm.height(), 640 / 400, delta=0.05)

            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                win.btn_stop.click()
            self.assertIn("stop", events)
            self.assertTrue(win.btn_start.isEnabled())
            win.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_live_modals_manual_override_and_summary(self):
        # ManualCheckDialog blocks accidental close until Pass/Fail is clicked
        m_dlg = ManualCheckDialog()
        m_dlg.set_step({
            "input_face": "F",
            "input_hole": "SEC. M1-M1",
            "expected_outputs": [{"face": "B", "hole_id": "B14"}],
        })
        chosen = []
        m_dlg.sig_result.connect(chosen.append)
        m_dlg.btn_pass.click()
        self.assertEqual(chosen, ["PASS"])

        # OverrideDialog selection
        o_dlg = OverrideDialog(["FACE_A_A1", "FACE_B_B17"])
        o_dlg.rule_combo.setCurrentIndex(1)
        o_dlg.radio_fail.setChecked(True)
        self.assertEqual(o_dlg.get_selection(), ("FACE_B_B17", "FAIL"))

        # InspectionSummaryDialog verdict & next-unit action
        s_dlg = InspectionSummaryDialog(
            manifold="DALIA",
            metadata={"prod_order_number": "PO-1", "operation_number": "OP-2", "salary_code": "SAL-3"},
            passed_count=73,
            failed_count=1,
            duration_s=125.0,
            records=[{"rule_id": "FACE_B_B17", "result": "FAIL", "missing_outputs": ["C_B18"]}],
        )
        s_dlg.btn_next_unit.click()
        self.assertEqual(s_dlg.chosen_action, InspectionSummaryDialog.ACTION_NEXT_UNIT)

    def test_roi_canvas_placement_bounded_drag_keys_spinboxes_and_rendering(self):
        tmp = self._make_temp_config()
        try:
            canvas = RoiCanvas()
            canvas.resize(800, 500)
            frame = np.full((800, 1280, 3), 24, dtype=np.uint8)
            canvas.set_frame(frame)
            canvas.show()
            self.app.processEvents()

            # 1. Place hole by clicking image center
            canvas.place_name = "A1"
            rect = canvas._dest_rect()
            center_pt = QPointF(rect.center())
            press = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                center_pt,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            canvas.mousePressEvent(press)
            self.assertEqual(len(canvas.ellipses), 1)
            self.assertIsNone(canvas.place_name)
            self.assertEqual(canvas.selected, 0)
            orig_cx = canvas.ellipses[0]["cx"]

            # 2. Drag ellipse by +40px screen delta
            canvas.mousePressEvent(press)
            moved_pt = QPointF(rect.center().x() + 40, rect.center().y() + 20)
            move = QMouseEvent(
                QEvent.Type.MouseMove,
                moved_pt,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            canvas.mouseMoveEvent(move)
            release = QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                moved_pt,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            canvas.mouseReleaseEvent(release)
            self.assertGreater(canvas.ellipses[0]["cx"], orig_cx + 30)

            # 3. Verify clamping when nudging past (0, 0)
            canvas.ellipses[0]["cx"] = 0.0
            canvas.ellipses[0]["cy"] = 2.0
            canvas._nudge_pos(-10.0, -10.0)
            self.assertEqual(canvas.ellipses[0]["cx"], 0.0)
            self.assertEqual(canvas.ellipses[0]["cy"], 0.0)

            # 4. Verify keyboard width/height/rotate/nudge
            w0 = canvas.ellipses[0]["w"]
            h0 = canvas.ellipses[0]["h"]
            a0 = canvas.ellipses[0]["angle"]
            canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Plus, Qt.KeyboardModifier.NoModifier))
            canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_BracketRight, Qt.KeyboardModifier.NoModifier))
            canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier))
            self.assertGreater(canvas.ellipses[0]["w"], w0)
            self.assertGreater(canvas.ellipses[0]["h"], h0)
            self.assertNotEqual(canvas.ellipses[0]["angle"], a0)

            # 5. Add a second unselected ellipse + render full canvas (exercises both pills + top-edge clamping)
            canvas.ellipses.append({"name": "TOP_EDGE_HOLE", "cx": 20.0, "cy": 4.0, "w": 25.0, "h": 25.0, "angle": 0.0})
            pm = canvas.grab()
            self.assertFalse(pm.isNull())

            # 6. Save & reload round-trip
            roi_path = os.path.join(tmp, "roi_roundtrip.json")
            _save_circles(roi_path, canvas.ellipses, 1280, 800)
            loaded, cw, ch = _load_circles(roi_path)
            self.assertEqual((cw, ch), (1280, 800))
            self.assertEqual(len(loaded), 2)
            self.assertEqual(loaded[0]["name"], "A1")
            canvas.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_camera_worker_overlay_colors_and_clamping(self):
        with tempfile.TemporaryDirectory() as tmp:
            roi_file = os.path.join(tmp, "hole_positions_cam0.json")
            _save_circles(
                roi_file,
                [
                    {"name": "IDLE_H", "cx": 80, "cy": 12, "w": 16, "h": 16, "angle": 0},
                    {"name": "IN_H", "cx": 200, "cy": 100, "w": 20, "h": 20, "angle": 0},
                    {"name": "OUT_H", "cx": 320, "cy": 100, "w": 20, "h": 20, "angle": 0},
                ],
                640,
                400,
            )
            worker = CameraWorker(
                usb_index=0,
                face="A",
                config_file=roi_file,
                result_queue=None,
                control_event=None,
                capture_settings={"log_dir": tmp},
            )
            worker.load_rois()
            worker.highlight_inputs = {"IN_H"}
            worker.highlight_outputs = {"OUT_H"}
            frame = np.full((400, 640, 3), 20, dtype=np.uint8)
            out = worker.draw_overlays(
                frame,
                [
                    {"hole_id": "IDLE_H", "laser": False},
                    {"hole_id": "IN_H", "laser": False},
                    {"hole_id": "OUT_H", "laser": True},
                ],
            )
            worker.trace.close()
            self.assertEqual(out.shape, frame.shape)
            # Idle ROI pixel at right edge (80+16, 12) should be crisp white/silver (~232,236,242), NOT bright red (0,0,255)
            b, g, r = [int(v) for v in out[12, 96]]
            self.assertFalse(b < 20 and g < 20 and r > 220, f"Idle ROI must not be alarm red; got BGR={(b, g, r)}")
            self.assertGreater(min(b, g, r), 180, f"Idle ROI ring should be bright white/silver; got BGR={(b, g, r)}")
            # Verify ROI center coordinates stay invariant with _scaled_roi at full 1280x800 capture resolution
            worker._build_roi_masks(800, 1280)
            cx_s, cy_s, w_s, h_s, _ = worker._scaled_roi(worker.rois[1])
            self.assertEqual((cx_s, cy_s), (400, 200))
            self.assertEqual((w_s, h_s), (40, 40))

    def test_calibration_dialogs_rule_editor_and_add_manifold(self):
        tmp = self._make_temp_config()
        try:
            cdir = os.path.join(tmp, "config")
            # RuleEditorDialog loads DALIA rules & supports add/remove row
            rdlg = RuleEditorDialog("DALIA", cdir, build_stylesheet("dark"))
            initial_rows = rdlg.table.rowCount()
            self.assertGreater(initial_rows, 50)
            rdlg._add_row({"insert": "TEST_H", "insert_view": "A", "inspection": "TEST_OUT", "exit_view": "B"})
            self.assertEqual(rdlg.table.rowCount(), initial_rows + 1)
            rdlg._remove_row()
            self.assertEqual(rdlg.table.rowCount(), initial_rows)
            rdlg.close()

            # AddManifoldDialog auto-slugifies & toggles Excel picker
            adlg = AddManifoldDialog(cdir, ROOT, os.path.join(cdir, "cameras.json"), build_stylesheet("light"))
            adlg.edit_name.setText("Plant 8 — Line B")
            self.assertEqual(adlg.edit_folder.text(), "Plant_8_Line_B")
            idx_xlsx = adlg.combo_template.findData(IMPORT_SPREADSHEET)
            self.assertGreaterEqual(idx_xlsx, 0)
            adlg.combo_template.setCurrentIndex(idx_xlsx)
            self.assertFalse(adlg._xlsx_row_widget.isHidden())
            adlg.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_focus_mode_adaptive_layouts_solo_pin_laser_states_and_tracking(self):
        tmp = self._make_temp_config()
        try:
            cdir = os.path.join(tmp, "config")
            win = DashboardWindow(
                total_rules=74,
                cameras=[],
                project_root=ROOT,
                config_dir=cdir,
                cameras_file=os.path.join(cdir, "cameras.json"),
            )
            win.resize(1440, 860)
            win.stacked_widget.setCurrentIndex(4)
            win.show()
            self.app.processEvents()

            def _pos(face: str):
                cw = win.camera_widgets[f"CAM_{face}"]
                idx = win.camera_grid.indexOf(cw)
                self.assertGreaterEqual(idx, 0, f"CAM_{face} not found in camera_grid")
                return win.camera_grid.getItemPosition(idx)

            # 1. Focus mode with Idle Rail ON across 1, 2, 3, and 4 active faces
            win.set_camera_layout_mode("focus")
            self.assertFalse(win.btn_idle_rail.isHidden())
            self.assertTrue(win._idle_rail_visible)
            self.assertTrue(win.idle_pill_bar.isHidden())

            # 1 active: 1x1 hero on row 0 spanning 5 cols + 5 idle on row 1
            win._active_step_faces = ["A"]
            win._laid_out_faces = None
            win._layout_cameras()
            self.app.processEvents()
            self.assertEqual(win.camera_grid.count(), 6)
            self.assertEqual(_pos("A"), (0, 0, 1, 5))
            for col_i, f in enumerate("BCDEF"):
                self.assertEqual(_pos(f), (1, col_i, 1, 1))

            # 2 active: left col (stretch 17) 2 stacked + right col (stretch 10) 4 idle stacked
            win._active_step_faces = ["A", "B"]
            win._laid_out_faces = None
            win._layout_cameras()
            self.app.processEvents()
            self.assertEqual(win.camera_grid.count(), 6)
            self.assertEqual(_pos("A"), (0, 0, 2, 1))
            self.assertEqual(_pos("B"), (2, 0, 2, 1))
            self.assertEqual(win.camera_grid.columnStretch(0), 17)
            self.assertEqual(win.camera_grid.columnStretch(1), 10)
            for row_i, f in enumerate("CDEF"):
                self.assertEqual(_pos(f), (row_i, 1, 1, 1))

            # 3 active: top 2x2 (equal colSpan=3 each) + bottom row 3 idle (colSpan=2 each)
            win._active_step_faces = ["A", "B", "C"]
            win._laid_out_faces = None
            win._layout_cameras()
            self.app.processEvents()
            self.assertEqual(win.camera_grid.count(), 6)
            self.assertEqual(_pos("A"), (0, 0, 1, 3))
            self.assertEqual(_pos("B"), (0, 3, 1, 3))
            self.assertEqual(_pos("C"), (1, 0, 1, 3))
            for idx_i, f in enumerate("DEF"):
                self.assertEqual(_pos(f), (2, idx_i * 2, 1, 2))

            # 4 active: top 2x2 EQUAL colSpan=1 widths (fixes old [1,2,1,2] bug!) + 2 idle on row 2
            win._active_step_faces = ["A", "B", "C", "D"]
            win._laid_out_faces = None
            win._layout_cameras()
            self.app.processEvents()
            self.assertEqual(win.camera_grid.count(), 6)
            self.assertEqual(_pos("A"), (0, 0, 1, 1))
            self.assertEqual(_pos("B"), (0, 1, 1, 1))
            self.assertEqual(_pos("C"), (1, 0, 1, 1))
            self.assertEqual(_pos("D"), (1, 1, 1, 1))
            self.assertEqual(win.camera_grid.columnStretch(0), win.camera_grid.columnStretch(1))
            self.assertEqual(_pos("E"), (2, 0, 1, 1))
            self.assertEqual(_pos("F"), (2, 1, 1, 1))

            # 2. Idle Rail OFF -> 28px Idle Health Pill Bar + 100% stage for active feeds
            win.btn_idle_rail.click()
            self.app.processEvents()
            self.assertFalse(win._idle_rail_visible)
            self.assertEqual(win.btn_idle_rail.text(), "Idle: Bar")
            self.assertFalse(win.idle_pill_bar.isHidden())
            self.assertEqual(win.idle_pill_bar.height(), 28)
            self.assertEqual(win.camera_grid.count(), 4)
            self.assertFalse(win._idle_pills["E"].isHidden())
            self.assertFalse(win._idle_pills["F"].isHidden())
            self.assertTrue(win._idle_pills["A"].isHidden())

            # 2 active with Idle Rail OFF -> 1 col x 2 rows stacked landscape
            win._active_step_faces = ["A", "B"]
            win._laid_out_faces = None
            win._layout_cameras()
            self.app.processEvents()
            self.assertEqual(win.camera_grid.count(), 2)
            self.assertEqual(_pos("A"), (0, 0, 1, 1))
            self.assertEqual(_pos("B"), (1, 0, 1, 1))

            # Stray laser on idle face D highlights idle pill in stray state
            win.camera_widgets["CAM_D"].set_step_role("idle")
            win.update_health("CAM_D", 5.0, 1)
            self.assertEqual(win._idle_pills["D"].property("strayLaser"), "true")
            self.assertIn("STRAY", win._idle_pills["D"].text())

            # Clicking idle pill D pins Solo 1x1 Inspect on Face D
            win._idle_pills["D"].click()
            self.app.processEvents()
            self.assertEqual(win._solo_face, "D")
            self.assertFalse(win.solo_banner.isHidden())
            self.assertIn("Pinned: Face D", win.solo_banner_lbl.text())
            self.assertEqual(win.camera_grid.count(), 1)
            self.assertEqual(_pos("D"), (0, 0, 1, 1))

            # Unpin button exits Solo mode
            win.btn_unpin_solo.click()
            self.app.processEvents()
            self.assertIsNone(win._solo_face)
            self.assertTrue(win.solo_banner.isHidden())

            # 3. Double-click Solo Pin & Unpin + Esc shortcut
            win.set_camera_layout_mode("grid")
            self.app.processEvents()
            cw_b = win.camera_widgets["CAM_B"]
            dbl = QMouseEvent(
                QEvent.Type.MouseButtonDblClick,
                QPointF(20, 20),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            cw_b.mouseDoubleClickEvent(dbl)
            self.app.processEvents()
            self.assertEqual(win._solo_face, "B")
            self.assertEqual(win.camera_grid.count(), 1)
            self.assertFalse(win.solo_banner.isHidden())

            # Second double-click on pinned tile unpins
            cw_b.mouseDoubleClickEvent(dbl)
            self.app.processEvents()
            self.assertIsNone(win._solo_face)
            self.assertEqual(win.camera_grid.count(), 6)
            self.assertTrue(win.solo_banner.isHidden())

            # Esc unpins Solo mode cleanly
            win.toggle_solo_face("C")
            self.assertEqual(win._solo_face, "C")
            win._on_escape_shortcut()
            self.assertIsNone(win._solo_face)

            # 4. Dedicated 24px header bar, role="both", and live laserDetected / strayLaser states
            cw_a = win.camera_widgets["CAM_A"]
            cw_f = win.camera_widgets["CAM_F"]
            self.assertEqual(cw_a._header_bar.height(), 24)
            self.assertGreaterEqual(cw_a.feed_label.y(), 24)

            cw_a.set_step_role("both")
            self.assertEqual(cw_a.property("stepRole"), "both")
            self.assertEqual(cw_a._role_badge.text(), "IN + OUT")
            self.assertFalse(cw_a._role_badge.isHidden())

            win.update_health("CAM_A", 5.0, 2)
            self.assertEqual(cw_a.property("laserDetected"), "true")
            self.assertEqual(cw_a.property("strayLaser"), "false")
            self.assertEqual(cw_a._role_badge.text(), "LASER OK")
            self.assertEqual(cw_a._fps_lbl.text(), "5.0 fps")

            win.update_health("CAM_A", 5.0, 0)
            self.assertEqual(cw_a.property("laserDetected"), "false")
            self.assertEqual(cw_a._role_badge.text(), "IN + OUT")

            cw_f.set_step_role("idle")
            win.update_health("CAM_F", 4.9, 1)
            self.assertEqual(cw_f.property("strayLaser"), "true")
            self.assertEqual(cw_f.property("laserDetected"), "false")
            self.assertEqual(cw_f._role_badge.text(), "STRAY")

            win.update_health("CAM_F", 4.9, 0)
            self.assertEqual(cw_f.property("strayLaser"), "false")
            self.assertTrue(cw_f._role_badge.isHidden())

            # 5. Tracking toolbar commands & update_tracking() badge updates
            queues = {face: queue.Queue() for face in "ABCDEF"}
            win.bind_worker_ipc(queues, None)

            win.btn_track_toggle.click()
            self.assertEqual(win.btn_track_toggle.text(), "Track: Off")
            for face, q in queues.items():
                self.assertEqual(q.get_nowait(), {"action": "set_tracking", "enabled": False})

            win.btn_track_toggle.click()
            self.assertEqual(win.btn_track_toggle.text(), "Track: On")
            for face, q in queues.items():
                self.assertEqual(q.get_nowait(), {"action": "set_tracking", "enabled": True})

            # Lock Ref asks for confirmation; cancelling sends nothing
            with patch.object(QMessageBox, "exec", return_value=0), \
                    patch.object(QMessageBox, "clickedButton", return_value=None):
                win.btn_lock_ref.click()
            for face, q in queues.items():
                self.assertTrue(q.empty())

            # Confirming sends a session-only (non-persistent) reference lock
            class _FakeBtn:
                pass

            def _confirm(box_self):
                return next(
                    b for b in box_self.buttons()
                    if b.text() == "Lock reference"
                )

            with patch.object(QMessageBox, "exec", return_value=0), \
                    patch.object(QMessageBox, "clickedButton", _confirm):
                win.btn_lock_ref.click()
            for face, q in queues.items():
                self.assertEqual(q.get_nowait(), {"action": "lock_reference", "persist": False})

            win.on_lock_reference_ack({"action": "lock_reference", "face": "A", "ok": False, "error": "laser_active"})
            self.assertIn("refused", win.status_left.text())

            win.btn_reset_track.click()
            for face, q in queues.items():
                self.assertEqual(q.get_nowait(), {"action": "reset_offset"})

            win.update_tracking(
                "CAM_A",
                {
                    "enabled": True,
                    "state": "locked",
                    "dx": 8.2,
                    "dy": -3.1,
                    "dtheta_deg": 0.4,
                    "confidence": 0.92,
                    "inliers": 45,
                    "method": "orb",
                },
            )
            self.assertFalse(cw_a._track_lbl.isHidden())
            self.assertEqual(cw_a._track_lbl.text(), "+8,-3px")

            win.update_tracking("CAM_A", {"enabled": True, "state": "frozen", "dx": 8.2, "dy": -3.1})
            self.assertEqual(cw_a._track_lbl.text(), "HOLD")

            win.update_tracking("CAM_A", {"enabled": True, "state": "out_of_range", "dx": 90.0, "dy": 0.0})
            self.assertEqual(cw_a._track_lbl.text(), "LIMIT")

            win.update_tracking("CAM_A", {"enabled": True, "state": "lost", "dx": 0.0, "dy": 0.0})
            self.assertEqual(cw_a._track_lbl.text(), "LOST")

            win.update_tracking("CAM_A", {"enabled": False, "state": "off", "dx": 0.0, "dy": 0.0})
            self.assertTrue(cw_a._track_lbl.isHidden())

            win.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
