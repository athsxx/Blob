"""Save must not replace a face's hole rings when that face has no snapshot.

A failed USB grab used to leave the previous face's rings on the canvas (or an
empty canvas at the default size). Save then overwrote the new face's
calibration file.
"""
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _write_roi(path: str, name: str, cx: int, cy: int) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "calib_width": 1280,
                "calib_height": 720,
                "circles": [
                    {
                        "name": name,
                        "coords": [cx, cy, 20],
                        "w": 20,
                        "h": 20,
                        "angle": 0,
                    }
                ],
            },
            handle,
        )


class RoiSaveGuardTests(unittest.TestCase):
    def setUp(self):
        from PyQt6.QtWidgets import QApplication

        self.app = QApplication.instance() or QApplication([])
        import roi_editor  # noqa: F401  (patch target)

        self._patches = [
            patch("roi_editor.QMessageBox.warning"),
            patch("roi_editor.QMessageBox.information"),
            patch("roi_editor.QMessageBox.critical"),
        ]
        for item in self._patches:
            item.start()
        self.addCleanup(lambda: [item.stop() for item in self._patches])

    def _dialog(self, config_dir: str, frames):
        from PyQt6.QtTest import QTest
        from roi_editor import RoiEditorDialog

        calls = {"n": 0}

        def _grab(*_args, **_kwargs):
            frame = frames[min(calls["n"], len(frames) - 1)]
            calls["n"] += 1
            return frame

        cameras = [
            {"face": "A", "usb_index": 0, "enabled": True},
            {"face": "B", "usb_index": 1, "enabled": True},
        ]
        grab_patch = patch("roi_editor.grab_setup_snapshot", side_effect=_grab)
        grab_patch.start()
        self.addCleanup(grab_patch.stop)
        dlg = RoiEditorDialog(
            manifold="DALIA",
            config_dir=config_dir,
            cameras=cameras,
            setup_mode=True,
        )
        QTest.qWait(200)
        self.app.processEvents()
        return dlg, calls

    def test_failed_grab_does_not_wipe_the_face_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path_a = os.path.join(tmp, "DALIA", "hole_positions_cam0.json")
            _write_roi(path_a, "A1", 100, 80)
            before = _read(path_a)
            dlg, calls = self._dialog(tmp, [None])
            self.assertGreaterEqual(calls["n"], 1)
            self.assertIsNone(dlg._snapshot_face)
            self.assertEqual(dlg.canvas.ellipses, [])
            dlg._on_save()
            self.assertEqual(_read(path_a), before)
            dlg.close()

    def test_failed_switch_does_not_copy_previous_face_rings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path_a = os.path.join(tmp, "DALIA", "hole_positions_cam0.json")
            path_b = os.path.join(tmp, "DALIA", "hole_positions_cam1.json")
            _write_roi(path_a, "A1", 100, 80)
            _write_roi(path_b, "B2", 400, 200)
            before_b = _read(path_b)
            frame = np.zeros((800, 1280, 3), dtype=np.uint8)
            dlg, _calls = self._dialog(tmp, [frame, None])
            self.assertEqual(dlg._snapshot_face, "A")
            self.assertEqual(dlg.canvas.ellipses[0]["name"], "A1")
            # 1280×720 rings letterboxed into the 1280×800 freeze: +40 px in y.
            self.assertAlmostEqual(dlg.canvas.ellipses[0]["cy"], 120.0)
            dlg.face_combo.setCurrentIndex(1)
            self.app.processEvents()
            self.assertEqual(dlg._current_face(), "B")
            self.assertIsNone(dlg._snapshot_face)
            self.assertEqual(dlg.canvas.ellipses, [])
            dlg._on_save()
            self.assertEqual(_read(path_b), before_b)
            dlg.close()

    def test_save_after_snapshot_keeps_the_ring(self):
        with tempfile.TemporaryDirectory() as tmp:
            path_a = os.path.join(tmp, "DALIA", "hole_positions_cam0.json")
            _write_roi(path_a, "A1", 100, 80)
            frame = np.zeros((800, 1280, 3), dtype=np.uint8)
            dlg, _calls = self._dialog(tmp, [frame])
            dlg._on_save()
            with open(path_a, encoding="utf-8") as handle:
                saved = json.load(handle)
            self.assertEqual(saved["calib_width"], 1280)
            self.assertEqual(saved["calib_height"], 800)
            self.assertEqual(saved["circles"][0]["name"], "A1")
            self.assertEqual(saved["circles"][0]["coords"][1], 120)
            dlg.close()


if __name__ == "__main__":
    unittest.main()
