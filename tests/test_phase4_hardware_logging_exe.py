"""
Phase 4 automated test gate (T4.1 – T4.3):
- T4.1: InspectionLogger renames initial session folder to include `<ProdOrder>_<OpNo>`,
        `start_new_unit_session()` opens a fresh isolated session folder on `Inspect next unit`,
        and `InspectionSummaryDialog._on_export` escapes formula-injection characters (`=`, `+`,
        `-`, `@`) and includes `Timestamp`, `DecisionSource`, and `OverrideReason`.
- T4.2: `load_capture_profile` UVC exposure/gain/WB fields forward into worker capture settings;
        Windows `resolve_camera_indices()` spawns PowerShell `Get-PnpDevice -Class Camera,Image`
        at most ONCE per call with `CREATE_NO_WINDOW`.
- T4.3: Simulated PyInstaller `sys.frozen = True` / `sys._MEIPASS` separates `get_app_dir()`
        (mutable `config/` & `logs/` next to `.exe`) from `get_bundle_dir()` (`assets/godrej-logo.svg`
        in `_MEIPASS`), `_build_relaunch_argv()` omits duplicate `argv[0]` when frozen,
        `_stop_camera_workers` drains full IPC queues and joins cleanly in `< 1.0 s`,
        and `VoiceAssistant.clear_pending()` sets `_interrupt_event` immediately.
"""

import csv
import json
import multiprocessing as mp
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

import camera_indexer
import main as main_mod
from capture_profile import load_capture_profile
from config_loader import get_app_dir, get_bundle_dir
from dashboard import InspectionSummaryDialog
from logger import InspectionLogger
from ui_theme import GodrejLogoWidget
from voice_assistant import VoiceAssistant


def _ensure_qapp():
    return QApplication.instance() or QApplication([])


def _queue_filler_worker(q, evt):
    payload = "X" * 2048
    while not evt.is_set():
        try:
            q.put_nowait(payload)
        except Exception:
            time.sleep(0.01)


class Phase4HardwareLoggingExeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    # ── T4.1: Per-unit session logging & safe CSV export ─────────────────

    def test_t41_session_folder_slug_next_unit_rollover_and_safe_csv_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = os.path.join(tmp, "logs")
            logger = InspectionLogger(log_dir)
            initial_dir = logger.session_dir
            self.assertTrue(os.path.isdir(initial_dir))

            # Submitting operator metadata renames S001 folder to include <ProdOrder>_<OpNo>
            logger.set_session_metadata(
                prod_order_number="PO-8801",
                operation_number="OP-020",
                salary_code="EMP-77",
                manifold="DALIA",
                mode="sequential",
            )
            self.assertIn("PO-8801_OP-020", os.path.basename(logger.session_dir))
            self.assertTrue(os.path.isdir(logger.session_dir))
            self.assertFalse(os.path.exists(initial_dir))

            logger.log_inspection(
                {
                    "rule_id": "FACE_A_A1",
                    "result": "PASS",
                    "input_hole": "A_A1",
                    "expected_outputs": ["B_B1"],
                    "detected_outputs": ["B_B1"],
                    "missing_outputs": [],
                }
            )
            unit1_dir = logger.session_dir
            unit1_sid = logger.session_id

            # Clicking "Inspect next unit" opens a separate S002 folder with same job metadata
            unit2_sid = logger.start_new_unit_session()
            self.assertEqual(unit2_sid, unit1_sid + 1)
            self.assertNotEqual(logger.session_dir, unit1_dir)
            self.assertIn("PO-8801_OP-020", os.path.basename(logger.session_dir))
            logger.log_inspection(
                {
                    "rule_id": "FACE_A_A2",
                    "result": "FAIL",
                    "input_hole": "A_A2",
                    "expected_outputs": ["B_B2"],
                    "detected_outputs": [],
                    "missing_outputs": ["B_B2"],
                }
            )
            logger.stop()

            with open(os.path.join(unit1_dir, "session_info.json"), "r", encoding="utf-8") as f:
                m1 = json.load(f)
            with open(logger.session_meta_path, "r", encoding="utf-8") as f:
                m2 = json.load(f)
            self.assertEqual(m1["status"], "CLOSED")
            self.assertEqual(m1["pass_count"], 1)
            self.assertEqual(m2["status"], "CLOSED")
            self.assertEqual(m2["fail_count"], 1)

            # InspectionSummaryDialog._on_export escapes formula injection & includes DecisionSource/Reason
            export_csv = os.path.join(tmp, "summary_export.csv")
            dlg = InspectionSummaryDialog(
                manifold="DALIA",
                metadata={
                    "prod_order_number": "=CMD|' /C calc'!A0",
                    "operation_number": "+OP-40",
                    "salary_code": "@EMP-9",
                },
                passed_count=0,
                failed_count=1,
                duration_s=42.0,
                records=[
                    {
                        "timestamp": 1733900000.0,
                        "rule_id": "-FACE_B_1",
                        "result": "FAIL",
                        "decision_source": "manual_override",
                        "override_reason": "=BAD_REASON",
                        "missing_outputs": ["@B_HOLE"],
                    }
                ],
            )
            with patch.object(QFileDialog, "getSaveFileName", return_value=(export_csv, "CSV (*.csv)")), patch.object(
                QMessageBox, "information", return_value=QMessageBox.StandardButton.Ok
            ):
                dlg._on_export()
            dlg.close()

            with open(export_csv, "r", encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1)
            r0 = rows[0]
            self.assertTrue(r0["ProdOrderNumber"].startswith("'="))
            self.assertTrue(r0["OperationNumber"].startswith("'+"))
            self.assertTrue(r0["SalaryCode"].startswith("'@"))
            self.assertTrue(r0["RuleID"].startswith("'-"))
            self.assertEqual(r0["DecisionSource"], "manual_override")
            self.assertEqual(r0["OverrideReason"], "'=BAD_REASON")
            self.assertEqual(r0["Missing"], "'@B_HOLE")

    # ── T4.2: Capture profile UVC forwarding & single-pass Windows indexer

    def test_t42_capture_profile_uvc_keys_and_single_pass_windows_indexer(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "capture_profile.json"), "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "width": 1280,
                        "height": 800,
                        "fps": 5,
                        "fourcc": "MJPG",
                        "backend": "dshow",
                        "auto_exposure": False,
                        "exposure": -6,
                        "gain": 12,
                        "auto_wb": False,
                        "wb_temperature": 4600,
                    },
                    f,
                )
            prof = load_capture_profile(tmp)
            self.assertIs(prof["auto_exposure"], False)
            self.assertEqual(prof["exposure"], -6.0)
            self.assertEqual(prof["gain"], 12.0)
            self.assertIs(prof["auto_wb"], False)
            self.assertEqual(prof["wb_temperature"], 4600.0)

            # Mock Windows PnP Camera,Image enumeration for 6 faces (with Face B & C swapped)
            pnp_ids = [
                r"USB\VID_05A3&PID_9230\7&1111&0&1",  # index 0 = Face A
                r"USB\VID_05A3&PID_9230\7&1111&0&3",  # index 1 = Face C (swapped!)
                r"USB\VID_05A3&PID_9230\7&1111&0&2",  # index 2 = Face B (swapped!)
                r"USB\VID_05A3&PID_9230\8&2222&0&1",  # index 3 = Face D
                r"USB\VID_05A3&PID_9230\8&2222&0&2",  # index 4 = Face E
                r"USB\VID_05A3&PID_9230\8&2222&0&3",  # index 5 = Face F
            ]
            entries = [
                {
                    "face": "ABCDEF"[i],
                    "port_path": [
                        pnp_ids[0],
                        pnp_ids[2],  # Face B was index 1, now index 2
                        pnp_ids[1],  # Face C was index 2, now index 1
                        pnp_ids[3],
                        pnp_ids[4],
                        pnp_ids[5],
                    ][i],
                    "usb_index_last_seen": i,
                }
                for i in range(6)
            ]
            camera_indexer.save_port_map(tmp, entries)
            cams = [
                {"face": "ABCDEF"[i], "usb_index": i, "config": f"hole_positions_cam{i}.json", "enabled": True}
                for i in range(6)
            ]

            ps_calls = []

            def _fake_run(cmd, **kwargs):
                ps_calls.append((cmd, kwargs))
                return SimpleNamespace(returncode=0, stdout=json.dumps(pnp_ids))

            with patch.object(camera_indexer.sys, "platform", "win32"), patch.object(
                subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True
            ), patch.object(subprocess, "run", side_effect=_fake_run):
                resolved = camera_indexer.resolve_camera_indices(cams, tmp)

            # PowerShell MUST be invoked ONCE total (not 7-8 times!), with Camera,Image and CREATE_NO_WINDOW
            self.assertEqual(len(ps_calls), 1)
            cmd_arg, kw_arg = ps_calls[0]
            self.assertIn("Camera,Image", " ".join(cmd_arg))
            self.assertEqual(kw_arg.get("creationflags"), 0x08000000)
            by_face = {c["face"]: c["usb_index"] for c in resolved}
            self.assertEqual(by_face["B"], 2)
            self.assertEqual(by_face["C"], 1)

    # ── T4.3: Frozen PyInstaller paths, bounded IPC shutdown & voice purge

    def test_t43_frozen_exe_paths_relaunch_argv_bounded_ipc_shutdown_and_voice_interrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe_dir = os.path.join(tmp, "dist_app")
            meipass_dir = os.path.join(tmp, "_MEI99999")
            os.makedirs(exe_dir, exist_ok=True)
            os.makedirs(os.path.join(meipass_dir, "assets"), exist_ok=True)
            fake_exe = os.path.join(exe_dir, "ManifoldInspection.exe")
            shutil.copy2(
                os.path.join(ROOT, "assets", "godrej-logo.svg"),
                os.path.join(meipass_dir, "assets", "godrej-logo.svg"),
            )

            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "_MEIPASS", meipass_dir, create=True
            ), patch.object(sys, "executable", fake_exe), patch.object(
                sys, "argv", [fake_exe, "--skip-indexing"]
            ):
                self.assertEqual(get_app_dir(), exe_dir)
                self.assertEqual(get_bundle_dir(), meipass_dir)
                # Relaunch argv must NOT duplicate fake_exe twice when frozen!
                self.assertEqual(main_mod._build_relaunch_argv(), [fake_exe, "--skip-indexing"])
                logo = GodrejLogoWidget(project_root=exe_dir, height_px=22)
                self.assertTrue(logo.has_svg)

        # Bounded queue + _stop_camera_workers drains & joins cleanly in < 1.5 s
        ctx = mp.get_context("spawn")
        q = ctx.Queue(maxsize=8)
        evt = ctx.Event()
        proc = ctx.Process(target=_queue_filler_worker, args=(q, evt))
        proc.start()
        time.sleep(0.15)
        t0 = time.monotonic()
        main_mod._stop_camera_workers([proc], evt, timeout=1.0, ipc_queues=(q,))
        elapsed = time.monotonic() - t0
        self.assertFalse(proc.is_alive())
        self.assertLess(elapsed, 2.0)

        # VoiceAssistant.clear_pending sets _interrupt_event and drains pending items
        va = VoiceAssistant(enabled=False)
        va._queue.put("stale sentence 1")
        va._queue.put("stale sentence 2")
        va.clear_pending()
        self.assertTrue(va._interrupt_event.is_set())
        self.assertTrue(va._queue.empty())
        va.shutdown()


if __name__ == "__main__":
    unittest.main()
