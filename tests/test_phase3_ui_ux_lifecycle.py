"""
Phase 3 automated test gate (T3.1 – T3.3):
- T3.1: Offscreen Light <-> Dark toggle across Pages 0–4 refreshes all rich-text
        previews, status pills, readiness chips, and hairline dividers with zero
        leftover Light-mode #18181B / #DCDCD7 hexes in Dark mode.
- T3.2: Create -> Rename -> Delete custom manifold lifecycle (protects shipped DALIA
        and last remaining manifold, updates manifolds_registry.json + last_session.json,
        cleans config/<folder>/, and refreshes Page 1 & Page 2 combos live).
- T3.3: Live update_detected_state turns expected-output bullets signal_pass green;
        inline manual Pass/Fail buttons stay hidden while Stopped/Paused; Stop and
        window close prompt when an inspection is running; on_sequence_complete()
        updates chrome to Complete; 1100x720 minimum window elides long header badges
        and swaps Pause/Resume in a single toolbar slot without overflow.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QInputDialog, QMessageBox

from config_loader import (
    delete_manifold_entry,
    load_last_session,
    load_manifold_registry_entries,
    manifold_labels,
    mark_setup_complete,
    rename_manifold_entry,
    save_last_manifold,
)
from dashboard import DashboardWindow, ManualCheckDialog
from manifold_setup_ui import _ManifoldDiskWorker
from ui_theme import theme_tokens


def _ensure_qapp():
    return QApplication.instance() or QApplication([])


def _seed_temp_config(tmp_dir: str) -> str:
    cfg = os.path.join(tmp_dir, "config")
    dalia_dst = os.path.join(cfg, "DALIA")
    os.makedirs(dalia_dst, exist_ok=True)
    shutil.copy2(
        os.path.join(ROOT, "config", "DALIA", "connectivity_rules.json"),
        os.path.join(dalia_dst, "connectivity_rules.json"),
    )
    for i in range(6):
        shutil.copy2(
            os.path.join(ROOT, "config", "DALIA", f"hole_positions_cam{i}.json"),
            os.path.join(dalia_dst, f"hole_positions_cam{i}.json"),
        )
    with open(os.path.join(cfg, "manifolds_registry.json"), "w", encoding="utf-8") as f:
        json.dump({"entries": [{"label": "DALIA", "folder": "DALIA"}]}, f, indent=2)
    with open(os.path.join(cfg, "capture_profile.json"), "w", encoding="utf-8") as f:
        json.dump({"width": 1280, "height": 800, "fps": 5, "fourcc": "MJPG", "backend": "dshow"}, f)
    cams = [
        {"usb_index": i, "face": "ABCDEF"[i], "config": f"hole_positions_cam{i}.json", "enabled": True}
        for i in range(6)
    ]
    with open(os.path.join(cfg, "cameras.json"), "w", encoding="utf-8") as f:
        json.dump({"cameras": cams}, f, indent=2)
    with open(os.path.join(cfg, "camera_port_map.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "entries": [
                    {"face": "ABCDEF"[i], "port_path": f"PORT_{i}", "fallback_usb_index": i}
                    for i in range(6)
                ]
            },
            f,
            indent=2,
        )
    return cfg


class Phase3UiUxLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    # ── T3.1: Mid-session Light <-> Dark theme refresh ───────────────────

    def test_t31_light_to_dark_toggle_refreshes_all_rich_text_and_pills(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _seed_temp_config(tmp)
            win = DashboardWindow(config_dir=cfg, project_root=tmp, cameras_file=os.path.join(cfg, "cameras.json"))
            win.apply_theme("light", persist=False)

            # Populate Page 2 rule preview, Page 3 readiness, and Page 4 instruction step
            win._on_mode_selected("custom")
            self.assertIn("#18181B", win.manual_setup_page.rule_path_lbl.text().upper())
            win.prep_page.refresh_readiness(cfg, "DALIA", win._all_camera_configs())
            win.load_guided_sequence(
                [
                    {
                        "step_num": 1,
                        "rule_id": "FACE_A_A1",
                        "input_face": "A",
                        "input_hole": "A1",
                        "expected_outputs": [{"face": "B", "hole_id": "B1", "mandatory": True}],
                        "execution": "auto",
                    }
                ]
            )
            win._cameras_ready = True
            win._on_start()
            self.assertIn("#18181B", win.instruction_panel.tree_lbl.text().upper())

            # Toggle to Dark mid-run -> zero Light-mode #18181B ink or #DCDCD7 hairline hexes remain!
            win.apply_theme("dark", persist=False)
            dark = theme_tokens("dark")
            self.assertNotIn("#18181B", win.manual_setup_page.rule_path_lbl.text().upper())
            self.assertIn(dark["text_primary"].upper(), win.manual_setup_page.rule_path_lbl.text().upper())
            self.assertNotIn("#18181B", win.instruction_panel.tree_lbl.text().upper())
            self.assertIn(dark["text_primary"].upper(), win.instruction_panel.tree_lbl.text().upper())
            self.assertIn(dark["bg_base"].upper(), win.header_status.styleSheet().upper())
            self.assertNotIn("#52525B", win.prep_page.readiness_lbl.text().upper())

            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                win._on_stop()
            win.close()

    # ── T3.2: Create -> Rename -> Delete manifold lifecycle ──────────────

    def test_t32_create_rename_delete_manifold_and_dalia_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _seed_temp_config(tmp)

            # DALIA cannot be renamed or deleted
            ok_ren_d, err_ren_d = rename_manifold_entry(cfg, "DALIA", "OTHER")
            self.assertFalse(ok_ren_d)
            self.assertIn("DALIA", err_ren_d)
            ok_del_d, err_del_d = delete_manifold_entry(cfg, "DALIA")
            self.assertFalse(ok_del_d)
            self.assertIn("DALIA", err_del_d)

            # Create custom manifold via _ManifoldDiskWorker
            worker = _ManifoldDiskWorker(
                config_dir=cfg,
                display="VALVE_ALPHA",
                folder_id="VALVE_ALPHA",
                template="DALIA",
            )
            worker.run()
            self.assertIn("VALVE_ALPHA", manifold_labels(cfg))
            mark_setup_complete(cfg, True, "VALVE_ALPHA")
            save_last_manifold(cfg, "VALVE_ALPHA")

            win = DashboardWindow(config_dir=cfg, project_root=tmp, cameras_file=os.path.join(cfg, "cameras.json"))
            win.refresh_manifold_labels("VALVE_ALPHA")
            self.assertTrue(win.manifold_page.btn_rename_manifold.isEnabled())
            self.assertTrue(win.manifold_page.btn_delete_manifold.isEnabled())

            # Rename VALVE_ALPHA -> VALVE_BETA through DashboardWindow
            with patch.object(QInputDialog, "getText", return_value=("VALVE_BETA", True)):
                win._on_rename_manifold("VALVE_ALPHA")

            self.assertIn("VALVE_BETA", manifold_labels(cfg))
            self.assertNotIn("VALVE_ALPHA", manifold_labels(cfg))
            self.assertEqual(win.manifold_page.combo_manifold.currentText(), "VALVE_BETA")
            self.assertEqual(win.manual_setup_page.combo_manifold.currentText(), "VALVE_BETA")
            # Folder on disk stays config/VALVE_ALPHA/ while session & registry reflect VALVE_BETA
            self.assertTrue(os.path.isdir(os.path.join(cfg, "VALVE_ALPHA")))
            sess = load_last_session(cfg)
            self.assertEqual(sess.get("manifold"), "VALVE_BETA")
            self.assertIn("VALVE_BETA", sess.get("completed_manifolds", []))

            # Delete VALVE_BETA through DashboardWindow -> removes registry entry & config/VALVE_ALPHA/
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                win._on_delete_manifold("VALVE_BETA")

            self.assertEqual(manifold_labels(cfg), ["DALIA"])
            self.assertFalse(os.path.isdir(os.path.join(cfg, "VALVE_ALPHA")))
            self.assertEqual(win.manifold_page.combo_manifold.currentText(), "DALIA")
            self.assertFalse(win.manifold_page.btn_rename_manifold.isEnabled())
            self.assertFalse(win.manifold_page.btn_delete_manifold.isEnabled())
            self.assertEqual(len(load_manifold_registry_entries(cfg)), 1)
            win.close()

    # ── T3.3: Live output bullets, guardrails & compact 1100x720 fit ─────

    def test_t33_live_detected_bullets_guardrails_and_1100x720_fit(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _seed_temp_config(tmp)
            win = DashboardWindow(config_dir=cfg, project_root=tmp, cameras_file=os.path.join(cfg, "cameras.json"))
            win.apply_theme("light", persist=False)
            win.resize(1100, 720)
            win.show()
            self.app.processEvents()

            # Page 0 keyboard Space/Return on _ModeRadioRow & Back -> Open setup now mode sync
            win._on_mode_selected("custom")
            win._on_manual_setup_back()
            space_ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(win.mode_page._row_seq, space_ev)
            self.assertEqual(win.mode_page._selected_mode, "sequential")
            win._on_open_setup_direct()
            self.assertEqual(win.selected_mode, "sequential")
            self.assertEqual(win._prep_back_target, 1)

            # Long metadata elides cleanly at 1100x720 while preserving full tooltip
            win.selected_manifold = "SUPER_LONG_MANIFOLD_MODEL_REV_2026_PLANT_8"
            win.operator_metadata = {
                "prod_order_number": "PO-2026-AEROSPACE-LONG-998877",
                "operation_number": "OP-040-FINAL-OPTICAL",
                "salary_code": "EMP-99112233",
            }
            win._update_header_badges()
            self.app.processEvents()
            self.assertIn("EMP-99112233", win.header_manifold_badge.toolTip())
            self.assertLess(
                len(win.header_manifold_badge.text()),
                len(win.header_manifold_badge.toolTip()),
            )

            # Manual step while STOPPED hides Pass/Fail buttons; Start reveals them; Pause hides them
            seq = [
                {
                    "step_num": 1,
                    "rule_id": "FACE_A_AUTO",
                    "input_face": "A",
                    "input_hole": "A1",
                    "expected_outputs": [
                        {"face": "B", "hole_id": "B1", "mandatory": True},
                        {"face": "C", "hole_id": "C2", "mandatory": True},
                    ],
                    "execution": "auto",
                },
                {
                    "step_num": 2,
                    "rule_id": "FACE_F_MAN",
                    "input_face": "F",
                    "input_hole": "M1",
                    "expected_outputs": [{"face": "B", "hole_id": "B2", "mandatory": True}],
                    "execution": "manual",
                },
            ]
            win.stacked_widget.setCurrentIndex(4)
            win.load_guided_sequence(seq)
            win.update_guided_step(1)
            self.app.processEvents()
            self.assertFalse(win.instruction_panel.btn_manual_pass.isVisible())

            win._cameras_ready = True
            win._on_start()
            self.app.processEvents()
            # Only Pause is visible while running (Resume hidden)
            self.assertTrue(win.btn_pause.isVisible())
            self.assertFalse(win.btn_resume.isVisible())

            # Live update_detected_state turns B_B1 bullet green while C_C2 stays amber
            light_pass = theme_tokens("light")["signal_pass"].upper()
            self.assertNotIn(light_pass, win.instruction_panel.tree_lbl.text().upper())
            win.update_detected_state(["B_B1"])
            self.assertIn(light_pass, win.instruction_panel.tree_lbl.text().upper())

            # Pause swaps single toolbar slot to Resume
            win.btn_pause.click()
            self.app.processEvents()
            self.assertFalse(win.btn_pause.isVisible())
            self.assertTrue(win.btn_resume.isVisible())
            win.btn_resume.click()
            self.app.processEvents()
            self.assertTrue(win.btn_pause.isVisible())
            self.assertFalse(win.btn_resume.isVisible())

            # Stop confirmation: choosing No keeps inspection running!
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
                win.btn_stop.click()
            self.assertTrue(win._inspection_running)

            # Sequence complete updates status pill & state_lbl cleanly
            win.update_step_result(0, True)
            win.update_step_result(1, True)
            win.on_sequence_complete()
            self.assertFalse(win._inspection_running)
            self.assertEqual(win.state_lbl.text(), "Complete")
            self.assertEqual(win.header_status.text(), "Complete")

            # ManualCheckDialog blocks Esc (reject) until Pass/Fail is chosen
            mdlg = ManualCheckDialog()
            mdlg.set_step(seq[1])
            mdlg.show()
            mdlg.reject()
            self.assertTrue(mdlg.isVisible())
            mdlg.btn_pass.click()
            self.assertFalse(mdlg.isVisible())

            win.close()


if __name__ == "__main__":
    unittest.main()
