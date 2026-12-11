"""
Phase 2 automated test gate (T2.1 – T2.4):
- T2.1: RoiEditorDialog snapshot failure protection, cross-face overwrite block,
        unsaved _dirty prompt, Esc key consumption, empty-save ref_camN.png cleanup,
        and orphan/duplicate ROIs surfaced in hole_list.
- T2.2: RuleEditorDialog & connectivity_rules_io round-trip preservation of
        mandatory=False / logic="OR", cp1252 CSV encoding fallback, compound face
        validation ("B-G"), non-destructive ROI pruning default + .bak backup,
        exact token-set matching (no A1 -> A1 COUNTER hijack), and incomplete row errors.
- T2.3: Page 2 -> Page 3 -> Page 4 custom_rule_id preservation when opening setup from
        ManualInspectionSetupPage.
- T2.4: AddManifoldDialog -> FaceAssignWizardDialog 3-arg launch signature,
        _FaceAssignScanThread cooperative stop/cancel, and unique_manifold_folder_id
        collision deduplication.
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

import roi_editor
from camera_setup_ui import FaceAssignWizardDialog, _FaceAssignScanThread
from config_loader import unique_manifold_folder_id
from connectivity_rules_io import (
    apply_roi_alignment,
    load_rules_file,
    normalize_output_face,
    parse_csv_file,
    plan_roi_alignment,
    validate_rules,
)
from dashboard import DashboardWindow
from logic_engine import parse_face_to_faces
from manifold_setup_ui import AddManifoldDialog
from roi_editor import RoiEditorDialog
from rule_editor_ui import RuleEditorDialog


def _ensure_qapp():
    return QApplication.instance() or QApplication([])


def _seed_two_face_config(tmp_dir: str) -> str:
    cfg = os.path.join(tmp_dir, "config")
    dalia = os.path.join(cfg, "DALIA")
    os.makedirs(dalia, exist_ok=True)
    with open(os.path.join(cfg, "manifolds_registry.json"), "w", encoding="utf-8") as f:
        json.dump({"manifolds": [{"label": "DALIA", "folder": "DALIA"}]}, f)
    with open(os.path.join(cfg, "cameras.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "cameras": [
                    {"usb_index": 0, "face": "A", "config": "hole_positions_cam0.json", "enabled": True},
                    {"usb_index": 1, "face": "B", "config": "hole_positions_cam1.json", "enabled": True},
                ]
            },
            f,
        )
    rules = [
        {
            "rule_id": "FACE_A_A1",
            "input": {"face": "A", "hole_id": "A1"},
            "expected_outputs": [{"face": "B", "hole_id": "B1", "mandatory": True}],
            "logic": "AND",
            "execution": "auto",
        },
        {
            "rule_id": "FACE_A_A2",
            "input": {"face": "A", "hole_id": "A2"},
            "expected_outputs": [{"face": "B", "hole_id": "B2", "mandatory": True}],
            "logic": "AND",
            "execution": "auto",
        },
    ]
    with open(os.path.join(dalia, "connectivity_rules.json"), "w", encoding="utf-8") as f:
        json.dump({"rules": rules}, f, indent=2)
    with open(os.path.join(dalia, "hole_positions_cam0.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "calib_width": 640,
                "calib_height": 400,
                "circles": [
                    {"name": "A1", "coords": [120, 140, 18], "w": 18, "h": 18, "angle": 0},
                    {"name": "ORPHAN_OLD", "coords": [220, 140, 18], "w": 18, "h": 18, "angle": 0},
                ],
            },
            f,
            indent=2,
        )
    with open(os.path.join(dalia, "hole_positions_cam1.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "calib_width": 640,
                "calib_height": 400,
                "circles": [
                    {"name": "B1", "coords": [300, 200, 20], "w": 20, "h": 20, "angle": 0},
                ],
            },
            f,
            indent=2,
        )
    return cfg


def _read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


class Phase2ModalsAndIoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    # ── T2.1: RoiEditorDialog safety ─────────────────────────────────────

    def test_t21_roi_editor_failed_capture_protects_json_and_reverts_face_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _seed_two_face_config(tmp)
            cams = [
                {"usb_index": 0, "face": "A", "enabled": True},
                {"usb_index": 1, "face": "B", "enabled": True},
            ]
            cam0_path = os.path.join(cfg, "DALIA", "hole_positions_cam0.json")
            cam1_path = os.path.join(cfg, "DALIA", "hole_positions_cam1.json")
            cam0_before = _read_text(cam0_path)
            cam1_before = _read_text(cam1_path)

            # 1) Failed snapshot on initial open with no ref_cam0.png -> Save disabled, disk untouched
            with patch.object(roi_editor, "grab_setup_snapshot", return_value=None), patch.object(
                QMessageBox, "warning", return_value=QMessageBox.StandardButton.Ok
            ):
                dlg_fail = RoiEditorDialog("DALIA", cfg, cams, None, None, setup_mode=True)
                dlg_fail._capture_current_face()
                self.assertIsNone(dlg_fail._loaded_face)
                self.assertFalse(dlg_fail.btn_save.isEnabled())
                self.assertFalse(dlg_fail._save_face("A", quiet=True))
                self.assertEqual(_read_text(cam0_path), cam0_before)
                dlg_fail.close()

            # 2) Open Face A cleanly, then fail snapshot when switching to Face B:
            #    face_combo MUST revert to Face A and Face B JSON must remain untouched!
            frame_a = np.full((400, 640, 3), 80, dtype=np.uint8)

            def _grab(usb_idx, *_args, **_kwargs):
                return frame_a.copy() if usb_idx == 0 else None

            with patch.object(roi_editor, "grab_setup_snapshot", side_effect=_grab), patch.object(
                QMessageBox, "warning", return_value=QMessageBox.StandardButton.Ok
            ):
                dlg = RoiEditorDialog("DALIA", cfg, cams, None, None, setup_mode=True)
                dlg._capture_current_face()
                self.assertEqual(dlg._loaded_face, "A")
                self.assertTrue(dlg.btn_save.isEnabled())

                # Orphan ROI "ORPHAN_OLD" is surfaced in hole_list
                list_texts = [dlg.hole_list.item(i).text() for i in range(dlg.hole_list.count())]
                self.assertTrue(any("ORPHAN_OLD" in t and "Extra" in t for t in list_texts))

                # Attempt switch to Face B (USB 1 fails) -> reverts to Face A
                idx_b = dlg.face_combo.findData("B")
                dlg.face_combo.setCurrentIndex(idx_b)
                self.assertEqual(dlg._current_face(), "A")
                self.assertEqual(dlg._loaded_face, "A")
                self.assertEqual(_read_text(cam1_path), cam1_before)

                # Esc key cancels placement / deselects without closing dialog
                dlg.show()
                idx_a2 = dlg.hole_combo.findData("A2")
                dlg.hole_combo.setCurrentIndex(idx_a2)
                dlg._on_place()
                self.assertEqual(dlg.canvas.place_name, "A2")
                esc_ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
                QApplication.sendEvent(dlg.canvas, esc_ev)
                self.assertIsNone(dlg.canvas.place_name)
                self.assertTrue(dlg.isVisible())

                # Dirty prompt on close: Cancel blocks close, Discard allows close
                dlg._on_add_at_cursor(260, 220)
                self.assertTrue(dlg._dirty)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
                    dlg.reject()
                    self.assertTrue(dlg.isVisible())

                # Deleting all ellipses and saving removes stale ref_cam0.png
                ref0 = os.path.join(cfg, "DALIA", "ref_cam0.png")
                cv2.imwrite(ref0, frame_a)
                self.assertTrue(os.path.isfile(ref0))
                dlg.canvas.ellipses.clear()
                dlg.canvas.selected = -1
                with patch.object(QMessageBox, "information", return_value=QMessageBox.StandardButton.Ok):
                    self.assertTrue(dlg._save_face("A", quiet=True))
                self.assertFalse(os.path.isfile(ref0))
                dlg.close()

    # ── T2.2: RuleEditorDialog & connectivity_rules_io data integrity ─────

    def test_t22_rule_editor_preserves_dalia_optional_outputs_and_validates_io(self):
        real_dalia_rules_path = os.path.join(ROOT, "config", "DALIA", "connectivity_rules.json")
        orig_rules = load_rules_file(real_dalia_rules_path)
        self.assertEqual(len(orig_rules), 74)
        orig_optional = sum(
            1
            for r in orig_rules
            for o in (r.get("expected_outputs") or [])
            if o.get("mandatory") is False
        )
        self.assertEqual(orig_optional, 9)

        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "config")
            dalia = os.path.join(cfg, "DALIA")
            os.makedirs(dalia, exist_ok=True)
            shutil.copy2(real_dalia_rules_path, os.path.join(dalia, "connectivity_rules.json"))
            # Add an extra rule with logic="OR" to confirm OR preservation too
            rules_plus_or = list(orig_rules) + [
                {
                    "rule_id": "FACE_A_OR_TEST",
                    "input": {"face": "A", "hole_id": "OR_IN"},
                    "expected_outputs": [
                        {"face": "B", "hole_id": "OR_OUT_1", "mandatory": False},
                        {"face": "C", "hole_id": "OR_OUT_2", "mandatory": False},
                    ],
                    "logic": "OR",
                    "execution": "auto",
                }
            ]
            with open(os.path.join(dalia, "connectivity_rules.json"), "w", encoding="utf-8") as f:
                json.dump({"rules": rules_plus_or}, f, indent=2)

            dlg = RuleEditorDialog("DALIA", cfg)
            self.assertFalse(dlg.chk_prune_rois.isChecked())
            self.assertFalse(dlg._is_table_dirty())
            self.assertEqual(dlg._validate_incomplete_table_rows(), [])
            rebuilt = dlg._rules_from_table()
            self.assertEqual(len(rebuilt), 75)
            rebuilt_optional = sum(
                1
                for r in rebuilt
                for o in (r.get("expected_outputs") or [])
                if o.get("mandatory") is False
            )
            self.assertEqual(rebuilt_optional, 11)
            or_rule = next(r for r in rebuilt if r["input"]["hole_id"] == "OR_IN")
            self.assertEqual(or_rule.get("logic"), "OR")

            # Incomplete row triggers error instead of silently dropping row
            dlg._add_row({"insert": "HALF_HOLE", "insert_view": "A", "inspection": "", "exit_view": "B"})
            self.assertTrue(dlg._is_table_dirty())
            errs2 = dlg._validate_incomplete_table_rows()
            self.assertTrue(any("For Inspection is empty" in e for e in errs2))
            dlg._clean_signature = dlg._table_signature()
            dlg.close()

        # Invalid compound face "B-G" must NOT be silently turned into "B"
        self.assertEqual(parse_face_to_faces("B_G"), [])
        norm_bg = normalize_output_face("B-G")
        self.assertNotEqual(norm_bg, "B")
        bad_rule = [
            {
                "rule_id": "BAD_FACE",
                "input": {"face": "A", "hole_id": "A1"},
                "expected_outputs": [{"face": norm_bg, "hole_id": "B1", "mandatory": True}],
                "logic": "AND",
            }
        ]
        self.assertTrue(len(validate_rules(bad_rule)) > 0)

        # cp1252 CSV containing diameter symbol Ø (0xD8 in cp1252, invalid UTF-8) parses cleanly
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "cp1252_sheet.csv")
            content = "Manual,Insert Rod,View,For Inspection,View\n,Ø4 (ROUND HOLE),A,B1,B\n"
            with open(csv_path, "wb") as f:
                f.write(content.encode("cp1252"))
            parsed = parse_csv_file(csv_path, apply_legacy_aliases=False)
            self.assertEqual(parsed.errors, [])
            self.assertEqual(len(parsed.rows), 1)
            self.assertIn("Ø4", parsed.rows[0].input_hole)

        # Non-destructive ROI alignment (drop_unmatched=False) + .bak backup + no A1 -> A1 COUNTER hijack
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _seed_two_face_config(tmp)
            # Rule only has "A1 COUNTER", while ROI file has "A1" and "EXTRA_KEEP"
            rules_counter = [
                {
                    "rule_id": "FACE_A_A1_COUNTER",
                    "input": {"face": "A", "hole_id": "A1 COUNTER"},
                    "expected_outputs": [{"face": "B", "hole_id": "B1", "mandatory": True}],
                    "logic": "AND",
                }
            ]
            cam0 = os.path.join(cfg, "DALIA", "hole_positions_cam0.json")
            with open(cam0, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "calib_width": 640,
                        "calib_height": 400,
                        "circles": [
                            {"name": "A1", "coords": [100, 100, 15], "w": 15, "h": 15, "angle": 0},
                            {"name": "A1_COUNTER", "coords": [200, 100, 15], "w": 15, "h": 15, "angle": 0},
                        ],
                    },
                    f,
                )
            plan_keep = plan_roi_alignment(cfg, "DALIA", rules_counter, drop_unmatched=False)
            kept_names = plan_keep.names_after.get("A") or set()
            # A1_COUNTER renames to A1 COUNTER, while A1 is preserved untouched (NOT hijacked or dropped!)
            self.assertIn("A1", kept_names)
            self.assertIn("A1 COUNTER", kept_names)
            apply_roi_alignment(plan_keep, backup=True)
            self.assertTrue(os.path.isfile(cam0 + ".bak"))

    # ── T2.3: Page 2 -> Page 3 -> Page 4 custom_rule_id preservation ─────

    def test_t23_manual_setup_to_camera_prep_preserves_custom_rule_id(self):
        win = DashboardWindow(config_dir=os.path.join(ROOT, "config"))
        win._on_mode_selected("custom")
        expected_rule = win.manual_setup_page.get_rule_id()
        self.assertTrue(bool(expected_rule))
        # Operator clicks "Camera & ROI setup" from Page 2 before Continue
        win._on_manual_open_setup("DALIA")
        self.assertEqual(win.stacked_widget.currentIndex(), 3)
        self.assertEqual(win.custom_rule_id, expected_rule)
        win.close()

    # ── T2.4: FaceAssignWizardDialog 3-arg launch, scan stop & slug dedup ─

    def test_t24_add_manifold_face_wizard_signature_scan_cancel_and_slug_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _seed_two_face_config(tmp)
            os.makedirs(os.path.join(cfg, "Plant_8_Line_B"), exist_ok=True)

            # Colliding display names get unique folder IDs automatically
            slug = unique_manifold_folder_id(cfg, "Plant 8 / Line B")
            self.assertEqual(slug, "Plant_8_Line_B_2")

            # AddManifoldDialog._on_open_roi_editor passes (config_dir, stylesheet, self) cleanly
            dlg = AddManifoldDialog(cfg, tmp, os.path.join(cfg, "cameras.json"))
            dlg.created_label = "DALIA"
            dlg._created_folder = "DALIA"
            called_args = []

            class _FakeWiz:
                def __init__(self, *args, **kwargs):
                    called_args.append((args, kwargs))

                def exec(self):
                    return QDialog.DialogCode.Rejected

            with patch("camera_setup_ui.FaceAssignWizardDialog", _FakeWiz), patch.object(
                QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
            ):
                dlg._on_open_roi_editor()

            self.assertEqual(len(called_args), 1)
            pos_args, _kw = called_args[0]
            self.assertEqual(len(pos_args), 3)
            self.assertEqual(pos_args[0], cfg)
            self.assertIs(pos_args[2], dlg)
            dlg.close()

            # _FaceAssignScanThread exits cooperatively when request_stop() is called mid-scan
            probed = []

            def _slow_scan(max_index=9, progress=None, width=1280, height=800, fps=5, stop_check=None):
                for idx in range(max_index + 1):
                    if stop_check and stop_check():
                        break
                    probed.append(idx)
                    time.sleep(0.02)
                return []

            with patch("camera_assign.scan_cameras", side_effect=_slow_scan), patch(
                "camera_assign.attach_port_paths"
            ):
                th = _FaceAssignScanThread(config_dir=cfg, max_index=9)
                th.start()
                time.sleep(0.03)
                th.request_stop()
                self.assertTrue(th.wait(1500))
                self.assertLess(len(probed), 10)


if __name__ == "__main__":
    unittest.main()
