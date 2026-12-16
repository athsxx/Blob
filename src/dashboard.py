"""
Operator Dashboard — PyQt6 (Enterprise Light/Dark Desktop Workstation)

Implements the locked visual architecture and connected page topology in layout.md:
  Bar 1 — Persistent Title / Header Bar (Official Godrej SVG, Job Strip, Light/Dark switch, Clock)
  Bar 2 — Flat 4-Step Linear Workflow Bar (Steps 1–3) / Live Command Toolbar (Step 4)
  Stack 0 — Page 0: Mode Selection + Optical Cell Face Map (Cameras CLOSED)
  Stack 1 — Page 1: Sequential Setup — Manifold & Required Job Details + Recipe Readiness (Cameras CLOSED)
  Stack 2 — Page 2: Manual Setup — Single Rule & Required Job Details + Optical Path Inspector (Cameras CLOSED)
  Stack 3 — Page 3: Camera & ROI Setup — 3-Step Calibration List + Face Readiness Table (Cameras CLOSED)
  Stack 4 — Page 4: Live Inspection Dashboard — 3-Column Split + Grid 3×2 / Focus Active Cameras (Cameras OPEN)
  Bar 3 — Persistent Native Bottom Status Bar
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np

from config_loader import (
    delete_manifold_entry,
    face_roi_basename,
    get_app_dir,
    get_bundle_dir,
    load_last_manifold,
    load_last_session,
    manifold_folder_for_label,
    manifold_labels,
    mark_setup_complete,
    rename_manifold_entry,
    save_last_manifold,
    save_last_session,
    setup_is_complete,
)
from logger import _excel_safe
from logic_engine import parse_face_to_faces, rule_has_unavailable_output

MANUAL_AVAILABLE_FACES: Set[str] = {"A", "B", "C", "D", "E", "F"}


def _face_label(face: str) -> str:
    """Show a compound face as C/F. Stored rules keep C_F."""
    letters = parse_face_to_faces(str(face or ""))
    return "/".join(letters) if letters else str(face or "?")


def _clean_ui_hole(text: Any) -> str:
    return (
        str(text or "?")
        .replace("Ã˜", "Ø")
        .replace("Ã¸", "Ø")
        .replace("Ã\x98", "Ø")
        .strip()
    )


def _slug_preview(text: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", str(text or "").strip()).strip("_")
    return cleaned[:40] if cleaned else fallback


def _output_matches_detected(out: Dict[str, Any], detected: Set[str], detected_canon: Set[str]) -> bool:
    """Return True if at least one candidate face of `out` is currently lit in `detected`."""
    if not detected and not detected_canon:
        return False
    try:
        from connectivity_rules_io import canonical_hole_key
    except ImportError:
        canonical_hole_key = lambda x: re.sub(r"[^A-Z0-9]+", "", str(x or "").upper())
    out_hole = str(out.get("hole_id", "")).strip()
    if not out_hole:
        return False
    out_canon = canonical_hole_key(_clean_ui_hole(out_hole))
    for f in parse_face_to_faces(str(out.get("face", ""))):
        if f"{f}_{out_hole}" in detected or f"{f}_{_clean_ui_hole(out_hole)}" in detected:
            return True
        if out_canon and f"{f}_{out_canon}" in detected_canon:
            return True
    return False


def _step_tree(
    face: str,
    hole: str,
    outs: List[Dict],
    theme: Optional[str] = None,
    detected: Optional[List[str]] = None,
) -> str:
    """One insert hole, then each place the light should appear, in order."""
    c = theme_tokens(theme) if HAS_PYQT6 else {
        "text_primary": "#18181B",
        "text_secondary": "#52525B",
        "text_muted": "#8A8A93",
        "signal_info": "#2F6690",
        "signal_warn": "#9A6B26",
        "signal_pass": "#2E6F4E",
    }
    try:
        from connectivity_rules_io import canonical_hole_key
    except ImportError:
        canonical_hole_key = lambda x: re.sub(r"[^A-Z0-9]+", "", str(x or "").upper())
    det_set: Set[str] = {str(x) for x in (detected or []) if x}
    det_canon: Set[str] = set()
    for raw_k in det_set:
        if "_" in raw_k:
            pf, ph = raw_k.split("_", 1)
            ck = canonical_hole_key(_clean_ui_hole(ph))
            if ck:
                det_canon.add(f"{pf.upper()}_{ck}")

    hole_clean = _clean_ui_hole(hole)
    lines = [
        f"<div style='color:{c['text_primary']};font-weight:600;font-size:13px;margin-bottom:6px'>"
        f"<span style='color:{c['signal_info']};'>●</span> &nbsp;Insert: Face {_face_label(face)} · {hole_clean}</div>"
    ]
    for index, out in enumerate(outs, start=1):
        out_hole = _clean_ui_hole(out.get("hole_id", "?"))
        is_lit = _output_matches_detected(out, det_set, det_canon)
        opt = (
            f" <span style='color:{c['text_muted']};font-weight:400'>(optional)</span>"
            if not out.get("mandatory", True)
            else ""
        )
        dot_color = c["signal_pass"] if is_lit else c["signal_warn"]
        row_color = c["signal_pass"] if is_lit else c["text_secondary"]
        weight = "700" if is_lit else "500"
        lines.append(
            f"<div style='color:{row_color};font-size:12.5px;font-weight:{weight};margin-top:3px'>"
            f"<span style='color:{dot_color};'>●</span> &nbsp;Light {index}: Face {_face_label(out.get('face', '?'))} · {out_hole}{opt}</div>"
        )
    if not outs:
        lines.append(f"<div style='color:{c['text_muted']};font-size:12.5px'>No light-out hole</div>")
    return "".join(lines)


try:
    from PyQt6.QtCore import Qt, QTimer, pyqtSignal, qInstallMessageHandler
    from PyQt6.QtGui import QCloseEvent, QFont, QFontMetrics, QImage, QKeySequence, QPixmap, QShortcut
    from PyQt6.QtWidgets import (
        QAbstractItemView,
        QApplication,
        QButtonGroup,
        QCheckBox,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QFileDialog,
        QFormLayout,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QHeaderView,
        QInputDialog,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QProgressBar,
        QPushButton,
        QRadioButton,
        QScrollArea,
        QSizePolicy,
        QStackedWidget,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget,
    )
    from ui_theme import (
        GodrejLogoWidget,
        OpticalCellFaceMapWidget,
        build_stylesheet,
        get_theme,
        make_svg_icon,
        normalize_theme,
        set_theme,
        status_pill_qss,
        theme_tokens,
    )
    HAS_PYQT6 = True
except ImportError:
    HAS_PYQT6 = False
    print("[Dashboard] PyQt6 not installed. Install with: pip install PyQt6")

if HAS_PYQT6:
    APP_STYLESHEET = build_stylesheet("light")
    try:
        from camera_setup_ui import FaceAssignWizardDialog
        from manifold_setup_ui import AddManifoldDialog
        from roi_editor import RoiEditorDialog
        from session_overlay import SessionBusyOverlay
    except ImportError:
        FaceAssignWizardDialog = None  # type: ignore
        AddManifoldDialog = None  # type: ignore
        SessionBusyOverlay = None  # type: ignore
        RoiEditorDialog = None  # type: ignore
    try:
        from rule_editor_ui import RuleEditorDialog
    except ImportError:
        RuleEditorDialog = None  # type: ignore
else:
    APP_STYLESHEET = ""
    FaceAssignWizardDialog = None  # type: ignore
    AddManifoldDialog = None  # type: ignore
    SessionBusyOverlay = None  # type: ignore
    RoiEditorDialog = None  # type: ignore
    RuleEditorDialog = None  # type: ignore


SHELL_ORG = "Aerospace"
SHELL_APP = "Manifold Optical Inspection"
APP_VERSION = "v2.0"


def _status_pill_qss(state: str) -> str:
    return status_pill_qss(state, get_theme()) if HAS_PYQT6 else ""


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


if HAS_PYQT6:

    # ──────────────────────────────────────────────
    # CameraWidget (Live Camera Tile)
    # ──────────────────────────────────────────────

    class CameraWidget(QFrame):
        """Single camera feed cell with dedicated 24px header bar and aspect-preserved video."""

        sig_toggle_solo = pyqtSignal(str)

        def __init__(self, face: str, usb_index: Optional[int] = None, parent=None):
            super().__init__(parent)
            self.face = str(face).upper()
            self.setObjectName("cameraCell")
            self.setProperty("stepRole", "idle")
            self.setProperty("laserDetected", "false")
            self.setProperty("strayLaser", "false")
            self.setMinimumSize(110, 84)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self._last_pixmap: Optional[QPixmap] = None
            self._step_role: str = "idle"
            self._laser_detected: bool = False
            self._det_count: int = 0
            self._last_fps: float = 0.0
            self._full_target_text: str = ""
            self._tracking_state: Dict[str, Any] = {}
            self._last_visual_key: Optional[Tuple[str, bool, bool]] = None
            self._last_track_key: Optional[Tuple[Any, ...]] = None

            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)

            # Dedicated 24px dark header bar outside the video pixels
            self._header_bar = QFrame(self)
            self._header_bar.setObjectName("cameraTileHeader")
            self._header_bar.setFixedHeight(24)
            hl = QHBoxLayout(self._header_bar)
            hl.setContentsMargins(6, 0, 6, 0)
            hl.setSpacing(5)

            label_text = f"USB {usb_index} · Face {self.face}" if usb_index is not None else f"Face {self.face}"
            self._face_lbl = QLabel(label_text, self._header_bar)
            self._face_lbl.setObjectName("tileFaceLabel")
            hl.addWidget(self._face_lbl)

            self._role_badge = QLabel("", self._header_bar)
            self._role_badge.setObjectName("tileRoleBadge")
            self._role_badge.hide()
            hl.addWidget(self._role_badge)

            self._target_lbl = QLabel("", self._header_bar)
            self._target_lbl.setObjectName("tileTargetLabel")
            self._target_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self._target_lbl.setMinimumWidth(0)
            self._target_lbl.hide()
            hl.addWidget(self._target_lbl, stretch=100)

            hl.addStretch(1)

            self._track_lbl = QLabel("", self._header_bar)
            self._track_lbl.setObjectName("tileTrackBadge")
            self._track_lbl.hide()
            hl.addWidget(self._track_lbl)

            self._fps_lbl = QLabel("-- fps", self._header_bar)
            self._fps_lbl.setObjectName("tileFpsLabel")
            hl.addWidget(self._fps_lbl)

            layout.addWidget(self._header_bar)

            self.feed_label = QLabel()
            self.feed_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.feed_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
            self.feed_label.setMinimumSize(80, 56)
            self.feed_label.setText("No signal")
            self.feed_label.setStyleSheet(
                "background-color: #121418; color: #6B7280; "
                "font-family: 'Segoe UI', 'Inter', sans-serif; font-size: 10.5px; font-weight: 400;"
            )
            self.feed_label.setToolTip(
                "Aspect-preserved live preview. Double-click tile to pin Solo 1×1 inspect."
            )
            layout.addWidget(self.feed_label, stretch=1)

        def set_usb_index(self, usb_index: Optional[int], assigned: bool = True) -> None:
            if not assigned:
                text = f"Face {self.face} · unassigned"
            elif usb_index is not None:
                text = f"USB {usb_index} · Face {self.face}"
            else:
                text = f"Face {self.face}"
            self._face_lbl.setText(text)
            if not assigned:
                self._last_pixmap = None
                self.feed_label.setPixmap(QPixmap())
                self.feed_label.setText("No camera")
                self._fps_lbl.setText("—")

        def _refresh_visual_state(self) -> None:
            role = self._step_role or "idle"
            has_laser = bool(self._laser_detected)
            is_active = role != "idle"
            laser_ok = is_active and has_laser
            stray = (not is_active) and has_laser
            visual_key = (role, laser_ok, stray)
            if visual_key == self._last_visual_key:
                return
            self._last_visual_key = visual_key

            self.setProperty("stepRole", role)
            self.setProperty("laserDetected", "true" if laser_ok else "false")
            self.setProperty("strayLaser", "true" if stray else "false")
            _repolish(self)

            if laser_ok:
                self._role_badge.setText("LASER OK")
                self._role_badge.setStyleSheet(
                    "background-color: #1F2824; color: #64C48E; border: 1px solid #335443; "
                    "font-size: 9px; font-weight: 600; padding: 0px 4px; border-radius: 2px;"
                )
                self._role_badge.show()
            elif stray:
                self._role_badge.setText("STRAY")
                self._role_badge.setStyleSheet(
                    "background-color: #2E1D1F; color: #DF7A7A; border: 1px solid #9E4E4E; "
                    "font-size: 9px; font-weight: 600; padding: 0px 4px; border-radius: 2px;"
                )
                self._role_badge.show()
            elif role == "input":
                self._role_badge.setText("INSERT")
                self._role_badge.setStyleSheet(
                    "background-color: #22262E; color: #78B0DC; border: 1px solid #353B47; "
                    "font-size: 9px; font-weight: 500; padding: 0px 4px; border-radius: 2px;"
                )
                self._role_badge.show()
            elif role == "output":
                self._role_badge.setText("OUTPUT")
                self._role_badge.setStyleSheet(
                    "background-color: #22262E; color: #D9AA5B; border: 1px solid #353B47; "
                    "font-size: 9px; font-weight: 500; padding: 0px 4px; border-radius: 2px;"
                )
                self._role_badge.show()
            elif role == "both":
                self._role_badge.setText("IN + OUT")
                self._role_badge.setStyleSheet(
                    "background-color: #22262E; color: #D8DCE3; border: 1px solid #353B47; "
                    "font-size: 9px; font-weight: 500; padding: 0px 4px; border-radius: 2px;"
                )
                self._role_badge.show()
            else:
                self._role_badge.setText("")
                self._role_badge.hide()

        def set_step_role(self, role: str) -> None:
            self._step_role = role or "idle"
            self._refresh_visual_state()

        def set_target_label(self, hole_id: Optional[str] = None, role: str = "output") -> None:
            if hole_id:
                self._full_target_text = str(hole_id)
                self._target_lbl.setToolTip(self._full_target_text)
                self._target_lbl.setStyleSheet(
                    "color: #C4CAD4; font-size: 10px; font-weight: 400; background: transparent;"
                )
                self._target_lbl.show()
                self._update_elided_target()
                QTimer.singleShot(0, self._update_elided_target)
            else:
                self._full_target_text = ""
                self._target_lbl.setText("")
                self._target_lbl.setToolTip("")
                self._target_lbl.hide()

        def _update_elided_target(self) -> None:
            if not self._full_target_text:
                return
            avail = self._target_lbl.width()
            if avail > 28:
                fm = QFontMetrics(self._target_lbl.font())
                elided = fm.elidedText(self._full_target_text, Qt.TextElideMode.ElideRight, avail - 4)
                self._target_lbl.setText(elided)
            else:
                self._target_lbl.setText(self._full_target_text)

        def _render_scaled_pixmap(self) -> None:
            if self._last_pixmap is None or self._last_pixmap.isNull():
                return
            w = self.feed_label.width()
            h = self.feed_label.height()
            if w < 10 or h < 10:
                return
            scaled = self._last_pixmap.scaled(
                w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            self.feed_label.setPixmap(scaled)

        def update_frame(self, frame: np.ndarray) -> None:
            fh, fw = frame.shape[:2]
            if hasattr(QImage.Format, "Format_BGR888"):
                if not frame.flags["C_CONTIGUOUS"]:
                    frame = np.ascontiguousarray(frame)
                qimg = QImage(frame.data, fw, fh, 3 * fw, QImage.Format.Format_BGR888).copy()
            else:
                rgb = frame[..., ::-1].copy()
                qimg = QImage(rgb.data, fw, fh, 3 * fw, QImage.Format.Format_RGB888).copy()
            self._last_pixmap = QPixmap.fromImage(qimg)
            self._render_scaled_pixmap()

        def update_stats(self, fps: float, det_count: int) -> None:
            self._last_fps = float(fps)
            self._det_count = int(det_count)
            self._laser_detected = self._det_count > 0
            self._fps_lbl.setText(f"{self._last_fps:.1f} fps")
            self._refresh_visual_state()

        def update_tracking(self, tracking: Dict[str, Any]) -> None:
            info = dict(tracking or {})
            self._tracking_state = info
            enabled = bool(info.get("enabled", False))
            state = str(info.get("state") or "off").strip().lower()
            if not enabled or state in ("off", "no_ref"):
                if self._last_track_key != ("hidden",):
                    self._last_track_key = ("hidden",)
                    self._track_lbl.setText("")
                    self._track_lbl.setToolTip("")
                    self._track_lbl.hide()
                return
            dx = float(info.get("dx", 0.0) or 0.0)
            dy = float(info.get("dy", 0.0) or 0.0)
            dtheta = float(info.get("dtheta_deg", 0.0) or 0.0)
            conf = float(info.get("confidence", 0.0) or 0.0)
            if not math.isfinite(dx):
                dx = 0.0
            if not math.isfinite(dy):
                dy = 0.0
            if not math.isfinite(dtheta):
                dtheta = 0.0
            if not math.isfinite(conf):
                conf = 0.0
            inliers = int(info.get("inliers", 0) or 0)
            method = str(info.get("method") or "")
            ix, iy = int(round(dx)), int(round(dy))
            tip = (
                f"Tracking {state.upper()} ({method or 'auto'}): "
                f"dx={dx:+.1f}px, dy={dy:+.1f}px, dtheta={dtheta:+.2f} deg, "
                f"conf={conf:.2f}, inliers={inliers}"
            )
            self._track_lbl.setToolTip(tip)
            track_key = (state, ix if state == "locked" else 0, iy if state == "locked" else 0)
            if track_key == self._last_track_key:
                return
            self._last_track_key = track_key
            if state == "locked":
                if ix == 0 and iy == 0:
                    self._track_lbl.setText("")
                    self._track_lbl.hide()
                    return
                self._track_lbl.setText(f"{ix:+d},{iy:+d}px")
                self._track_lbl.setStyleSheet(
                    "background-color: #22262E; color: #84C9A3; border: 1px solid #343A46; "
                    "font-family: 'Cascadia Mono', 'Consolas', monospace; "
                    "font-size: 9px; font-weight: 500; padding: 0px 4px; border-radius: 2px;"
                )
            elif state == "frozen":
                self._track_lbl.setText("HOLD")
                self._track_lbl.setStyleSheet(
                    "background-color: #22262E; color: #D9AA5B; border: 1px solid #343A46; "
                    "font-family: 'Cascadia Mono', 'Consolas', monospace; "
                    "font-size: 9px; font-weight: 500; padding: 0px 4px; border-radius: 2px;"
                )
            elif state == "out_of_range":
                self._track_lbl.setText("LIMIT")
                self._track_lbl.setStyleSheet(
                    "background-color: #2E1D1F; color: #DF7A7A; border: 1px solid #9E4E4E; "
                    "font-family: 'Cascadia Mono', 'Consolas', monospace; "
                    "font-size: 9px; font-weight: 600; padding: 0px 4px; border-radius: 2px;"
                )
            else:
                self._track_lbl.setText("LOST")
                self._track_lbl.setStyleSheet(
                    "background-color: #2E1D1F; color: #DF7A7A; border: 1px solid #9E4E4E; "
                    "font-family: 'Cascadia Mono', 'Consolas', monospace; "
                    "font-size: 9px; font-weight: 600; padding: 0px 4px; border-radius: 2px;"
                )
            self._track_lbl.show()

        def mouseDoubleClickEvent(self, event) -> None:
            if event.button() == Qt.MouseButton.LeftButton:
                self.sig_toggle_solo.emit(self.face)
            super().mouseDoubleClickEvent(event)

        def resizeEvent(self, event) -> None:
            super().resizeEvent(event)
            self._render_scaled_pixmap()
            self._update_elided_target()

    # ──────────────────────────────────────────────
    # StepListPanel (Left Column on Page 4)
    # ──────────────────────────────────────────────

    class StepListPanel(QFrame):
        """Scrollable, collapsible checklist of all inspection steps (276px ↔ 38px)."""

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setObjectName("stepListPanel")
            self._expanded_width = 276
            self._collapsed_width = 38
            self._collapsed = False
            self.setFixedWidth(self._expanded_width)

            outer = QVBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.setSpacing(0)

            header = QFrame()
            header.setObjectName("stepListHeader")
            header.setStyleSheet("QFrame#stepListHeader { background: transparent; border: none; }")
            header_row = QHBoxLayout(header)
            header_row.setContentsMargins(10, 8, 6, 8)
            header_row.setSpacing(4)
            self._title_lbl = QLabel("Inspection steps")
            self._title_lbl.setObjectName("stepPanelTitle")
            self.btn_collapse = QPushButton("")
            self.btn_collapse.setObjectName("pageGhost")
            self.btn_collapse.setFixedSize(26, 24)
            self.btn_collapse.setToolTip("Collapse / expand step list to give more room to cameras")
            self.btn_collapse.clicked.connect(self.toggle_collapsed)
            header_row.addWidget(self._title_lbl, stretch=1)
            header_row.addWidget(self.btn_collapse)
            outer.addWidget(header)

            self._scroll = QScrollArea()
            self._scroll.setWidgetResizable(True)
            self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

            self._inner = QWidget()
            self._inner.setObjectName("stepListInner")
            self._inner.setStyleSheet("QWidget#stepListInner { background: transparent; }")
            self._vbox = QVBoxLayout(self._inner)
            self._vbox.setContentsMargins(6, 2, 6, 8)
            self._vbox.setSpacing(3)
            self._vbox.addStretch()

            self._scroll.setWidget(self._inner)
            outer.addWidget(self._scroll, stretch=1)

            self._frames: List[QFrame] = []
            self._labels: List[QLabel] = []
            self._icons: List[QLabel] = []
            self._results: Dict[int, bool] = {}
            self._current = -1
            self.apply_theme()

        def apply_theme(self, theme: Optional[str] = None) -> None:
            c = theme_tokens(theme)
            icon_name = "chevron_right" if self._collapsed else "chevron_left"
            self.btn_collapse.setIcon(make_svg_icon(icon_name, c["ink_secondary"], 14))
            for idx in range(len(self._frames)):
                if idx in self._results:
                    self._style_row_result(idx, self._results[idx], theme)
                elif idx == self._current:
                    self._style_row_active(idx, theme)
                else:
                    self._style_row_idle(idx, theme)

        def toggle_collapsed(self) -> None:
            self._collapsed = not self._collapsed
            if self._collapsed:
                self._title_lbl.hide()
                self._scroll.hide()
                self.setFixedWidth(self._collapsed_width)
            else:
                self.setFixedWidth(self._expanded_width)
                self._title_lbl.show()
                self._scroll.show()
            self.apply_theme()

        def _style_row_idle(self, idx: int, theme: Optional[str] = None) -> None:
            c = theme_tokens(theme)
            self._frames[idx].setStyleSheet("QFrame#stepListRow { background: transparent; border: none; border-radius: 3px; }")
            self._labels[idx].setStyleSheet(f"color: {c['ink_secondary']}; font-size: 11.5px; background: transparent;")
            self._icons[idx].setText("○")
            self._icons[idx].setStyleSheet(f"color: {c['ink_muted']}; font-size: 11px; min-width: 14px; background: transparent;")

        def _style_row_active(self, idx: int, theme: Optional[str] = None) -> None:
            c = theme_tokens(theme)
            self._frames[idx].setStyleSheet(
                f"QFrame#stepListRow {{ background-color: {c['surface_selected']}; "
                f"border: none; border-left: 2px solid {c['accent']}; border-radius: 3px; }}"
            )
            self._labels[idx].setStyleSheet(
                f"color: {c['text_primary']}; font-size: 11.5px; font-weight: 600; background: transparent;"
            )
            self._icons[idx].setText("▸")
            self._icons[idx].setStyleSheet(
                f"color: {c['accent']}; font-size: 12px; font-weight: 700; min-width: 14px; background: transparent;"
            )

        def _style_row_result(self, idx: int, passed: bool, theme: Optional[str] = None) -> None:
            c = theme_tokens(theme)
            if passed:
                self._frames[idx].setStyleSheet("QFrame#stepListRow { background: transparent; border: none; border-radius: 3px; }")
                self._labels[idx].setStyleSheet(f"color: {c['text_secondary']}; font-size: 11.5px; background: transparent;")
                self._icons[idx].setText("✓")
                self._icons[idx].setStyleSheet(f"color: {c['signal_pass']}; font-size: 11.5px; font-weight: 700; min-width: 14px; background: transparent;")
            else:
                self._frames[idx].setStyleSheet(
                    f"QFrame#stepListRow {{ background-color: {c['surface_selected']}; border: none; border-left: 2px solid {c['signal_fail']}; border-radius: 3px; }}"
                )
                self._labels[idx].setStyleSheet(f"color: {c['signal_fail']}; font-size: 11.5px; background: transparent;")
                self._icons[idx].setText("✕")
                self._icons[idx].setStyleSheet(f"color: {c['signal_fail']}; font-size: 11.5px; font-weight: 700; min-width: 14px; background: transparent;")

        def load_sequence(self, sequence: List[Dict]) -> None:
            for f in self._frames:
                self._vbox.removeWidget(f)
                f.hide()
                f.setParent(None)
                f.deleteLater()
            self._frames.clear()
            self._labels.clear()
            self._icons.clear()
            self._results.clear()
            self._current = -1

            for idx, step in enumerate(sequence):
                num = step["step_num"]
                face = step["input_face"]
                hole = _clean_ui_hole(step["input_hole"])

                row = QFrame()
                row.setObjectName("stepListRow")
                rl = QHBoxLayout(row)
                rl.setContentsMargins(6, 5, 6, 5)
                rl.setSpacing(6)

                icon = QLabel("○")
                icon.setAlignment(Qt.AlignmentFlag.AlignCenter)

                manual = str(step.get("execution") or "auto") == "manual"
                suffix = "  [M]" if manual else ""
                full_label = f"{num:02d}.  {_face_label(face)} · {hole}{suffix}"
                text = QLabel(full_label)
                text.setWordWrap(True)
                text.setToolTip(full_label)

                rl.addWidget(icon)
                rl.addWidget(text, stretch=1)

                self._vbox.insertWidget(self._vbox.count() - 1, row)
                self._frames.append(row)
                self._labels.append(text)
                self._icons.append(icon)
                self._style_row_idle(idx)

        def set_active(self, index: int) -> None:
            if 0 <= self._current < len(self._frames) and self._current not in self._results:
                self._style_row_idle(self._current)
            self._current = index
            if 0 <= index < len(self._frames):
                self._style_row_active(index)
                self._scroll.ensureWidgetVisible(self._frames[index])

        def mark_result(self, index: int, passed: bool) -> None:
            if not (0 <= index < len(self._frames)):
                return
            self._results[index] = passed
            self._frames[index].setProperty("done", True)
            self._style_row_result(index, passed)

    # ──────────────────────────────────────────────
    # Live Modals: ManualCheckDialog, OverrideDialog, InspectionSummaryDialog
    # ──────────────────────────────────────────────

    class ManualCheckDialog(QDialog):
        """Pass or Fail for one manual hole. Closing without choosing is blocked."""

        sig_result = pyqtSignal(str)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setWindowTitle("Manual check")
            self.setModal(True)
            self.setMinimumWidth(420)
            self.setStyleSheet(build_stylesheet(get_theme()))
            self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
            self._chosen = False

            layout = QVBoxLayout(self)
            layout.setContentsMargins(20, 20, 20, 16)
            layout.setSpacing(12)

            title = QLabel("Manual check")
            title.setObjectName("pageTitleMain")
            layout.addWidget(title)

            self.body = QLabel("")
            self.body.setWordWrap(True)
            self.body.setTextFormat(Qt.TextFormat.RichText)
            layout.addWidget(self.body)

            note = QLabel("Operator visual verification — no countdown timer.")
            note.setWordWrap(True)
            note.setObjectName("pageHint")
            layout.addWidget(note)

            row = QHBoxLayout()
            row.addStretch(1)
            self.btn_fail = QPushButton("Fail")
            self.btn_fail.setObjectName("btnManualFail")
            self.btn_pass = QPushButton("Pass")
            self.btn_pass.setObjectName("btnManualPass")
            self.btn_fail.clicked.connect(lambda: self._choose("FAIL"))
            self.btn_pass.clicked.connect(lambda: self._choose("PASS"))
            row.addWidget(self.btn_fail)
            row.addWidget(self.btn_pass)
            layout.addLayout(row)

        def set_step(self, step: Dict) -> None:
            face = _face_label(step.get("input_face", ""))
            hole = _clean_ui_hole(step.get("input_hole", ""))
            outs = step.get("expected_outputs") or []
            lights = "<br>".join(
                f"Face {_face_label(out.get('face', ''))} · {_clean_ui_hole(out.get('hole_id', ''))}"
                for out in outs
            ) or "No light-out hole"
            self.body.setText(
                f"<b>Insert laser into:</b> Face {face} · {hole}<br><br>"
                f"<b>Light should appear at:</b><br>{lights}"
            )
            self.btn_pass.setEnabled(True)
            self.btn_fail.setEnabled(True)
            self._chosen = False

        def _choose(self, result: str) -> None:
            if self._chosen:
                return
            self._chosen = True
            self.btn_pass.setEnabled(False)
            self.btn_fail.setEnabled(False)
            self.sig_result.emit(result)
            self.accept()

        def reject(self) -> None:
            if not self._chosen:
                return
            super().reject()

        def closeEvent(self, event) -> None:
            if not self._chosen:
                event.ignore()
                return
            super().closeEvent(event)

    class OverrideDialog(QDialog):
        """Manual inspection override dialog."""

        def __init__(self, rule_ids: list, parent=None, active_rule_id: Optional[str] = None):
            super().__init__(parent)
            self.setWindowTitle("Manual override")
            self.setMinimumSize(400, 250)
            self.setStyleSheet(build_stylesheet(get_theme()))
            c = theme_tokens()

            layout = QVBoxLayout(self)
            layout.setSpacing(12)
            layout.setContentsMargins(20, 18, 20, 16)

            title = QLabel("Manual inspection override")
            title.setObjectName("paneTitle")
            layout.addWidget(title)

            rule_row = QHBoxLayout()
            rule_row.addWidget(QLabel("Rule"))
            self.rule_combo = QComboBox()
            self.rule_combo.addItems(rule_ids)
            if active_rule_id and active_rule_id in rule_ids:
                self.rule_combo.setCurrentIndex(rule_ids.index(active_rule_id))
            self.rule_combo.setMinimumWidth(240)
            rule_row.addWidget(self.rule_combo, stretch=1)
            layout.addLayout(rule_row)

            radio_row = QHBoxLayout()
            radio_row.addWidget(QLabel("Result"))
            self.radio_pass = QRadioButton("PASS")
            self.radio_pass.setStyleSheet(f"color: {c['text_primary']}; font-weight: 600;")
            self.radio_fail = QRadioButton("FAIL")
            self.radio_fail.setStyleSheet(f"color: {c['text_primary']}; font-weight: 600;")
            self.radio_pass.setChecked(True)
            grp = QButtonGroup(self)
            grp.addButton(self.radio_pass)
            grp.addButton(self.radio_fail)
            radio_row.addWidget(self.radio_pass)
            radio_row.addWidget(self.radio_fail)
            radio_row.addStretch()
            layout.addLayout(radio_row)

            reason_row = QHBoxLayout()
            reason_row.addWidget(QLabel("Reason *"))
            self.edit_reason = QLineEdit()
            self.edit_reason.setPlaceholderText("Required — why is this step overridden?")
            self.edit_reason.textChanged.connect(self._clear_reason_error)
            reason_row.addWidget(self.edit_reason, stretch=1)
            layout.addLayout(reason_row)

            btn_box = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
            )
            ok_btn = btn_box.button(QDialogButtonBox.StandardButton.Ok)
            if ok_btn:
                ok_btn.setText("Apply override")
                ok_btn.setObjectName("pagePrimary")
            btn_box.accepted.connect(self._on_accept)
            btn_box.rejected.connect(self.reject)
            layout.addWidget(btn_box)

        def _clear_reason_error(self, _txt: str = "") -> None:
            if self.edit_reason.property("missing") == "true":
                self.edit_reason.setProperty("missing", "false")
                _repolish(self.edit_reason)

        def _on_accept(self) -> None:
            if not self.edit_reason.text().strip():
                self.edit_reason.setProperty("missing", "true")
                _repolish(self.edit_reason)
                self.edit_reason.setFocus()
                return
            self.accept()

        def get_reason(self) -> str:
            return self.edit_reason.text().strip()

        def get_selection(self) -> Tuple[str, str]:
            return self.rule_combo.currentText(), ("PASS" if self.radio_pass.isChecked() else "FAIL")

    class InspectionSummaryDialog(QDialog):
        """Post-inspection completion modal (Proposed Window A from layout.md)."""

        ACTION_NEXT_UNIT = "next_unit"
        ACTION_START_SCREEN = "start_screen"
        ACTION_CLOSE = "close"

        def __init__(
            self,
            manifold: str,
            metadata: Dict[str, str],
            passed_count: int,
            failed_count: int,
            duration_s: float,
            records: List[Dict[str, Any]],
            parent=None,
            untested_count: int = 0,
        ):
            super().__init__(parent)
            self.chosen_action = self.ACTION_CLOSE
            self._records = list(records)
            self._manifold = manifold
            self._metadata = dict(metadata or {})

            self.setWindowTitle(f"Inspection complete — {manifold}")
            self.resize(580, 440)
            self.setStyleSheet(build_stylesheet(get_theme()))
            c = theme_tokens()

            root = QVBoxLayout(self)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)

            body = QWidget()
            bl = QVBoxLayout(body)
            bl.setContentsMargins(20, 18, 20, 16)
            bl.setSpacing(12)

            # Verdict Banner (calm neutral + 3px semantic left hairline)
            all_pass = failed_count == 0 and untested_count == 0
            banner = QFrame()
            b_sig = c["signal_pass"] if all_pass else c["signal_fail"]
            banner.setStyleSheet(
                f"background-color: {c['bg_subtle']}; border: 1px solid {c['border']}; "
                f"border-left: 3px solid {b_sig}; border-radius: 4px;"
            )
            bnl = QHBoxLayout(banner)
            bnl.setContentsMargins(14, 10, 14, 10)
            verdict_txt = (
                f"All {passed_count} steps passed"
                if all_pass
                else f"Inspection complete — {failed_count} failed, {untested_count} not tested ({passed_count} passed)"
                if untested_count
                else f"Inspection complete — {failed_count} failed ({passed_count} passed)"
            )
            v_lbl = QLabel(verdict_txt)
            v_lbl.setStyleSheet(f"color: {c['text_primary']}; font-size: 14px; font-weight: 700;")
            bnl.addWidget(v_lbl)
            bl.addWidget(banner)

            # 4-Item Traceability Grid
            mins, secs = divmod(max(0, int(round(duration_s))), 60)
            meta_frame = QFrame()
            meta_frame.setObjectName("subPanel")
            mg = QGridLayout(meta_frame)
            mg.setContentsMargins(12, 10, 12, 10)
            mg.setHorizontalSpacing(18)
            mg.setVerticalSpacing(6)
            items = [
                ("Manifold", manifold),
                ("Duration", f"{mins:02d}m {secs:02d}s"),
                ("Prod order no.", self._metadata.get("prod_order_number") or "—"),
                ("Operation no.", self._metadata.get("operation_number") or "—"),
                ("Salary code", self._metadata.get("salary_code") or "—"),
                ("Totals", f"{passed_count} PASS  /  {failed_count} FAIL" + (f"  /  {untested_count} NOT TESTED" if untested_count else "")),
            ]
            for idx, (k, v) in enumerate(items):
                r, col = divmod(idx, 2)
                kl = QLabel(k)
                kl.setObjectName("pageMeta")
                vl = QLabel(v)
                vl.setObjectName("monoValue")
                mg.addWidget(kl, r, col * 2)
                mg.addWidget(vl, r, col * 2 + 1)
            bl.addWidget(meta_frame)

            # Failed / Notable Steps Table
            failed_rows = [rec for rec in self._records if str(rec.get("result", "")).upper() != "PASS"]
            tbl_title = QLabel(
                f"Failed / overridden steps ({len(failed_rows)})"
                if failed_rows
                else "No failed steps recorded in this run."
            )
            tbl_title.setObjectName("paneTitle" if failed_rows else "pageHint")
            bl.addWidget(tbl_title)

            if failed_rows:
                tbl = QTableWidget(len(failed_rows), 3)
                tbl.setHorizontalHeaderLabels(["Rule ID", "Result", "Missing outputs"])
                tbl.verticalHeader().setVisible(False)
                tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
                hdr = tbl.horizontalHeader()
                hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
                hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
                hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
                for r_idx, rec in enumerate(failed_rows):
                    tbl.setItem(r_idx, 0, QTableWidgetItem(str(rec.get("rule_id", ""))))
                    tbl.setItem(r_idx, 1, QTableWidgetItem(str(rec.get("result", ""))))
                    miss = ", ".join(rec.get("missing_outputs") or []) or "—"
                    tbl.setItem(r_idx, 2, QTableWidgetItem(miss))
                bl.addWidget(tbl, stretch=1)
            else:
                bl.addStretch(1)

            root.addWidget(body, stretch=1)

            # Anchored Footer
            footer = QFrame()
            footer.setObjectName("wizardFooter")
            fl = QHBoxLayout(footer)
            fl.setContentsMargins(16, 10, 16, 10)
            fl.setSpacing(8)

            self.btn_return = QPushButton("Return to start")
            self.btn_return.setObjectName("pageSecondary")
            self.btn_return.clicked.connect(self._on_return)

            self.btn_export = QPushButton("Export report (.csv)")
            self.btn_export.setObjectName("pageSecondary")
            self.btn_export.clicked.connect(self._on_export)

            self.btn_next_unit = QPushButton("Inspect next unit")
            self.btn_next_unit.setObjectName("pagePrimary")
            self.btn_next_unit.clicked.connect(self._on_next_unit)

            fl.addWidget(self.btn_return)
            fl.addStretch(1)
            fl.addWidget(self.btn_export)
            fl.addWidget(self.btn_next_unit)
            root.addWidget(footer)

        def _on_next_unit(self) -> None:
            self.chosen_action = self.ACTION_NEXT_UNIT
            self.accept()

        def _on_return(self) -> None:
            self.chosen_action = self.ACTION_START_SCREEN
            self.accept()

        def _on_export(self) -> None:
            po = _slug_preview(self._metadata.get("prod_order_number", ""), "unit")
            default_name = f"inspection_summary_{self._manifold}_{po}.csv"
            path, _ = QFileDialog.getSaveFileName(self, "Export summary CSV", default_name, "CSV (*.csv)")
            if not path:
                return
            try:
                export_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                with open(path, "w", newline="", encoding="utf-8") as handle:
                    writer = csv.writer(handle)
                    writer.writerow([
                        "Timestamp",
                        "Manifold",
                        "ProdOrderNumber",
                        "OperationNumber",
                        "SalaryCode",
                        "RuleID",
                        "Result",
                        "DecisionSource",
                        "OverrideReason",
                        "Missing",
                    ])
                    for rec in self._records:
                        ts = rec.get("timestamp")
                        if isinstance(ts, (int, float)) and ts > 0:
                            ts_str = datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
                        else:
                            ts_str = str(ts or export_ts)
                        missing_safe = "|".join(
                            _excel_safe(str(m)) for m in (rec.get("missing_outputs") or [])
                        )
                        writer.writerow([
                            _excel_safe(ts_str),
                            _excel_safe(str(self._manifold)),
                            _excel_safe(str(self._metadata.get("prod_order_number", ""))),
                            _excel_safe(str(self._metadata.get("operation_number", ""))),
                            _excel_safe(str(self._metadata.get("salary_code", ""))),
                            _excel_safe(str(rec.get("rule_id", ""))),
                            _excel_safe(str(rec.get("result", ""))),
                            _excel_safe(str(rec.get("decision_source") or "camera")),
                            _excel_safe(str(rec.get("override_reason") or "")),
                            missing_safe,
                        ])
                QMessageBox.information(self, "Export complete", f"Saved inspection summary to:\n{path}")
            except OSError as exc:
                QMessageBox.critical(self, "Export failed", str(exc))

    # ──────────────────────────────────────────────
    # InstructionPanel (Center Column on Page 4)
    # ──────────────────────────────────────────────

    class InstructionPanel(QFrame):
        """Guided operator instruction panel: insert hole, expected outputs, timers, counters."""

        sig_manual_result = pyqtSignal(str)
        sig_prev_step = pyqtSignal()
        sig_next_step = pyqtSignal()

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setObjectName("instructionPanel")

            layout = QVBoxLayout(self)
            layout.setContentsMargins(16, 14, 16, 14)
            layout.setSpacing(10)

            nav_row = QHBoxLayout()
            nav_row.setSpacing(6)
            self.btn_prev_step = QPushButton("Prev")
            self.btn_prev_step.setObjectName("btnSetup")
            self.btn_prev_step.setFixedHeight(28)
            self.btn_prev_step.setToolTip("Go to previous inspection step")
            self.btn_prev_step.clicked.connect(self.sig_prev_step.emit)

            self.step_lbl = QLabel("Step — / —")
            self.step_lbl.setObjectName("monoValue")
            self.step_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

            self.btn_next_step = QPushButton("Next")
            self.btn_next_step.setObjectName("btnSetup")
            self.btn_next_step.setFixedHeight(28)
            self.btn_next_step.setToolTip("Advance to next inspection step")
            self.btn_next_step.clicked.connect(self.sig_next_step.emit)

            nav_row.addWidget(self.btn_prev_step)
            nav_row.addWidget(self.step_lbl, stretch=1)
            nav_row.addWidget(self.btn_next_step)
            layout.addLayout(nav_row)

            # Insert Laser Card
            insert_card = QFrame()
            insert_card.setObjectName("insertCard")
            icl = QVBoxLayout(insert_card)
            icl.setContentsMargins(12, 10, 12, 10)
            icl.setSpacing(4)
            lbl_insert = QLabel("Insert laser into")
            lbl_insert.setObjectName("pageMeta")
            self.face_hole_lbl = QLabel("—")
            self.face_hole_lbl.setWordWrap(True)
            self.face_hole_lbl.setStyleSheet("font-size: 17px; font-weight: 700;")
            icl.addWidget(lbl_insert)
            icl.addWidget(self.face_hole_lbl)
            layout.addWidget(insert_card)

            # Expect Light Card
            expect_card = QFrame()
            expect_card.setObjectName("expectCard")
            ecl = QVBoxLayout(expect_card)
            ecl.setContentsMargins(12, 10, 12, 10)
            ecl.setSpacing(6)
            lbl_expect = QLabel("Expect light at")
            lbl_expect.setObjectName("pageMeta")
            ecl.addWidget(lbl_expect)

            self._out_scroll = QScrollArea()
            self._out_scroll.setWidgetResizable(True)
            self._out_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self._out_widget = QWidget()
            self._out_widget.setObjectName("expectOutWidget")
            self._out_widget.setStyleSheet("QWidget#expectOutWidget { background: transparent; }")
            self._out_layout = QVBoxLayout(self._out_widget)
            self._out_layout.setContentsMargins(0, 0, 0, 0)
            self._out_layout.setSpacing(4)
            self.tree_lbl = QLabel("")
            self.tree_lbl.setWordWrap(True)
            self.tree_lbl.setTextFormat(Qt.TextFormat.RichText)
            self.tree_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            self.tree_lbl.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.MinimumExpanding,
            )
            self._out_layout.addWidget(self.tree_lbl)
            self._out_layout.addStretch(1)
            self._out_scroll.setWidget(self._out_widget)
            ecl.addWidget(self._out_scroll, stretch=1)
            layout.addWidget(expect_card, stretch=1)

            # Status + Timers
            self.status_lbl = QLabel("Waiting for laser")
            self.status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.status_lbl.setStyleSheet("font-size: 17px; font-weight: 700;")
            layout.addWidget(self.status_lbl)

            self.countdown_lbl = QLabel("")
            self.countdown_lbl.setObjectName("monoValue")
            self.countdown_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(self.countdown_lbl)

            self.timeout_bar = QProgressBar()
            self.timeout_bar.setRange(0, 600)
            self.timeout_bar.setValue(600)
            self.timeout_bar.setTextVisible(False)
            self.timeout_bar.setFixedHeight(6)
            layout.addWidget(self.timeout_bar)

            self.monitor_bar = QProgressBar()
            self.monitor_bar.setRange(0, 100)
            self.monitor_bar.setValue(0)
            self.monitor_bar.setFormat("Signal verification: %p%")
            self.monitor_bar.setFixedHeight(18)
            self.monitor_bar.hide()
            layout.addWidget(self.monitor_bar)

            manual_row = QHBoxLayout()
            manual_row.setSpacing(8)
            self.btn_manual_fail = QPushButton("Fail")
            self.btn_manual_fail.setObjectName("btnManualFail")
            self.btn_manual_pass = QPushButton("Pass")
            self.btn_manual_pass.setObjectName("btnManualPass")
            self.btn_manual_fail.clicked.connect(lambda: self.sig_manual_result.emit("FAIL"))
            self.btn_manual_pass.clicked.connect(lambda: self.sig_manual_result.emit("PASS"))
            self.btn_manual_fail.hide()
            self.btn_manual_pass.hide()
            manual_row.addWidget(self.btn_manual_fail, stretch=1)
            manual_row.addWidget(self.btn_manual_pass, stretch=1)
            layout.addLayout(manual_row)

            # Counters
            counters_box = QFrame()
            counters_box.setObjectName("subPanel")
            row = QHBoxLayout(counters_box)
            row.setContentsMargins(12, 8, 12, 8)
            row.setSpacing(12)

            pc = QVBoxLayout()
            self.pass_count = QLabel("0")
            self.pass_count.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pl = QLabel("PASS")
            pl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pc.addWidget(self.pass_count)
            pc.addWidget(pl)
            self._pass_lbl = pl

            fc = QVBoxLayout()
            self.fail_count = QLabel("0")
            self.fail_count.setAlignment(Qt.AlignmentFlag.AlignCenter)
            fl = QLabel("FAIL")
            fl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            fc.addWidget(self.fail_count)
            fc.addWidget(fl)
            self._fail_lbl = fl

            row.addLayout(pc, stretch=1)
            row.addLayout(fc, stretch=1)
            layout.addWidget(counters_box)

            self._pass_total = 0
            self._fail_total = 0
            self._out_labels: List[QLabel] = []
            self._current_manual = False
            self._last_step: Optional[Dict] = None
            self._last_total = 0
            self._last_detected: List[str] = []
            self._visual_state: str = "waiting"
            self._last_countdown_s: int = 60
            self._last_monitor_pct: int = 0
            self.apply_theme()

        def apply_theme(self, theme: Optional[str] = None) -> None:
            c = theme_tokens(theme)
            self.btn_prev_step.setIcon(make_svg_icon("chevron_left", c["ink"], 13))
            self.btn_next_step.setIcon(make_svg_icon("chevron_right", c["ink"], 13))
            self.pass_count.setStyleSheet(
                f"color: {c['text_primary']}; font-family: 'Cascadia Mono', monospace; font-size: 20px; font-weight: 700;"
            )
            self._pass_lbl.setStyleSheet(f"color: {c['signal_pass']}; font-size: 10.5px; font-weight: 700;")
            self.fail_count.setStyleSheet(
                f"color: {c['text_primary']}; font-family: 'Cascadia Mono', monospace; font-size: 20px; font-weight: 700;"
            )
            self._fail_lbl.setStyleSheet(f"color: {c['signal_fail']}; font-size: 10.5px; font-weight: 700;")
            self._update_timeout_bar_color(self.timeout_bar.value() // 10, theme)
            # Re-apply dynamic status_lbl / monitor_bar / countdown_lbl theme colors
            if self._visual_state == "pass":
                self.status_lbl.setStyleSheet(f"color: {c['pass']}; font-size: 22px; font-weight: 700;")
            elif self._visual_state == "fail":
                self.status_lbl.setStyleSheet(f"color: {c['fail']}; font-size: 22px; font-weight: 700;")
            elif self._visual_state == "complete_pass":
                self.status_lbl.setStyleSheet(f"color: {c['pass']}; font-size: 18px; font-weight: 700;")
            elif self._visual_state == "complete_fail":
                self.status_lbl.setStyleSheet(f"color: {c['fail']}; font-size: 18px; font-weight: 700;")
            elif self._visual_state in ("manual", "monitoring"):
                self.status_lbl.setStyleSheet(f"color: {c['accent']}; font-size: 17px; font-weight: 700;")
                if self._visual_state == "monitoring":
                    self.monitor_bar.setStyleSheet(
                        f"QProgressBar {{ border: 1px solid {c['border']}; background-color: {c['pane']}; border-radius: 3px; }}"
                        f"QProgressBar::chunk {{ background-color: {c['accent']}; border-radius: 2px; }}"
                    )
            else:
                self.status_lbl.setStyleSheet(f"color: {c['ink_secondary']}; font-size: 17px; font-weight: 700;")
            if self.countdown_lbl.text():
                s = self._last_countdown_s
                col = c["fail"] if s <= 10 else (c["warn"] if s <= 20 else c["ink_secondary"])
                wt = "700" if s <= 20 else "600"
                self.countdown_lbl.setStyleSheet(
                    f"color: {col}; font-family: 'Cascadia Mono', monospace; font-weight: {wt};"
                )
            if self._last_step is not None:
                self.tree_lbl.setText(
                    _step_tree(
                        self._last_step.get("input_face", "?"),
                        self._last_step.get("input_hole", "?"),
                        self._last_step.get("expected_outputs", []),
                        theme,
                        detected=self._last_detected,
                    )
                )

        def show_step(self, step: Dict, total_steps: int, allow_manual_actions: bool = False) -> None:
            self._last_step = step
            self._last_total = total_steps
            self._last_detected = []
            num = step.get("step_num", "?")
            face = step.get("input_face", "?")
            hole = _clean_ui_hole(step.get("input_hole", "?"))
            outs = step.get("expected_outputs", [])

            self.step_lbl.setText(f"Step {num} of {total_steps}")
            self.face_hole_lbl.setText(f"Face {_face_label(face)} · {hole}")
            self.tree_lbl.setText(_step_tree(face, hole, outs))
            self.tree_lbl.updateGeometry()
            self._current_manual = str(step.get("execution") or "auto") == "manual"
            if self._current_manual:
                self._show_manual_waiting(show_buttons=allow_manual_actions)
            else:
                self.set_waiting()

        def set_detected_outputs(self, detected: List[str]) -> None:
            norm = sorted(str(x) for x in (detected or []) if x)
            if norm == self._last_detected:
                return
            self._last_detected = norm
            if self._last_step is not None:
                self.tree_lbl.setText(
                    _step_tree(
                        self._last_step.get("input_face", "?"),
                        self._last_step.get("input_hole", "?"),
                        self._last_step.get("expected_outputs", []),
                        detected=self._last_detected,
                    )
                )

        def _hide_manual_buttons(self) -> None:
            self.btn_manual_pass.hide()
            self.btn_manual_fail.hide()

        def set_waiting(self) -> None:
            c = theme_tokens()
            self._visual_state = "waiting"
            self._last_countdown_s = 60
            self._hide_manual_buttons()
            self.status_lbl.setText("Waiting for laser")
            self.status_lbl.setStyleSheet(f"color: {c['ink_secondary']}; font-size: 17px; font-weight: 700;")
            self.monitor_bar.hide()
            self.monitor_bar.setValue(0)
            self.countdown_lbl.show()
            self.countdown_lbl.setText("Time left: 60 s")
            self.timeout_bar.show()
            self.timeout_bar.setValue(600)
            self._update_timeout_bar_color(60)

        def _show_manual_waiting(self, show_buttons: bool = True) -> None:
            c = theme_tokens()
            self._visual_state = "manual"
            if show_buttons:
                self.btn_manual_pass.show()
                self.btn_manual_fail.show()
            else:
                self._hide_manual_buttons()
            self.status_lbl.setText("Manual check")
            self.status_lbl.setStyleSheet(f"color: {c['accent']}; font-size: 17px; font-weight: 700;")
            self.monitor_bar.hide()
            self.monitor_bar.setValue(0)
            self.countdown_lbl.hide()
            self.countdown_lbl.setText("")
            self.timeout_bar.hide()

        def reveal_manual_actions(self, show: bool) -> None:
            if show:
                self.btn_manual_pass.show()
                self.btn_manual_fail.show()
            else:
                self._hide_manual_buttons()

        def set_monitoring(self, pct: int = 0) -> None:
            if self._current_manual:
                self.monitor_bar.hide()
                return
            c = theme_tokens()
            self._visual_state = "monitoring"
            self._last_monitor_pct = int(pct)
            self.status_lbl.setText("Monitoring signal…")
            self.status_lbl.setStyleSheet(f"color: {c['accent']}; font-size: 17px; font-weight: 700;")
            self.monitor_bar.setStyleSheet(
                f"QProgressBar {{ border: 1px solid {c['border']}; background-color: {c['pane']}; border-radius: 3px; }}"
                f"QProgressBar::chunk {{ background-color: {c['accent']}; border-radius: 2px; }}"
            )
            self.monitor_bar.show()
            self.monitor_bar.setValue(max(0, min(100, int(pct))))

        def reset_monitoring_to_waiting(self, remaining_s: Optional[int] = None) -> None:
            """Return from mid-dwell monitoring back to waiting while preserving remaining step timeout."""
            if self._current_manual:
                self.monitor_bar.hide()
                return
            c = theme_tokens()
            rem = int(self._last_countdown_s if remaining_s is None else remaining_s)
            rem = max(0, min(60, rem))
            self._visual_state = "waiting"
            self._last_countdown_s = rem
            self._hide_manual_buttons()
            self.status_lbl.setText("Waiting for laser")
            self.status_lbl.setStyleSheet(f"color: {c['ink_secondary']}; font-size: 17px; font-weight: 700;")
            self.monitor_bar.hide()
            self.monitor_bar.setValue(0)
            self.countdown_lbl.show()
            self.countdown_lbl.setText(f"Time left: {rem} s")
            self.timeout_bar.show()
            self.timeout_bar.setValue(rem * 10)
            self._update_timeout_bar_color(rem)

        def set_pass(self) -> None:
            c = theme_tokens()
            self._visual_state = "pass"
            self._hide_manual_buttons()
            self.status_lbl.setText("PASS")
            self.status_lbl.setStyleSheet(f"color: {c['pass']}; font-size: 22px; font-weight: 700;")
            self.monitor_bar.hide()
            self.timeout_bar.hide()
            self.countdown_lbl.setText("")

        def set_fail(self) -> None:
            c = theme_tokens()
            self._visual_state = "fail"
            self._hide_manual_buttons()
            self.status_lbl.setText("FAIL")
            self.status_lbl.setStyleSheet(f"color: {c['fail']}; font-size: 22px; font-weight: 700;")
            self.monitor_bar.hide()
            self.timeout_bar.hide()
            self.countdown_lbl.setText("")
            self._fail_total += 1
            self.fail_count.setText(str(self._fail_total))

        def set_counts(self, passed: int, failed: int) -> None:
            """Counters derive from the per-step verdict map so re-tests never double count."""
            self._pass_total = int(passed)
            self._fail_total = int(failed)
            self.pass_count.setText(str(self._pass_total))
            self.fail_count.setText(str(self._fail_total))

        def reset_counters(self) -> None:
            self._pass_total = 0
            self._fail_total = 0
            self.pass_count.setText("0")
            self.fail_count.setText("0")

        def set_sequence_complete(self, total_steps: int = 0) -> Tuple[int, int]:
            c = theme_tokens()
            self._hide_manual_buttons()
            self.monitor_bar.hide()
            self.timeout_bar.hide()
            self.countdown_lbl.setText("")
            untested = max(0, int(total_steps) - self._pass_total - self._fail_total) if total_steps else 0
            if self._fail_total == 0 and untested == 0:
                self._visual_state = "complete_pass"
                self.status_lbl.setText("All steps passed")
                self.status_lbl.setStyleSheet(f"color: {c['pass']}; font-size: 18px; font-weight: 700;")
            else:
                self._visual_state = "complete_fail"
                parts = []
                if self._fail_total:
                    parts.append(f"{self._fail_total} failed")
                if untested:
                    parts.append(f"{untested} not tested")
                self.status_lbl.setText("Complete — " + ", ".join(parts))
                self.status_lbl.setStyleSheet(f"color: {c['fail']}; font-size: 18px; font-weight: 700;")
            return self._pass_total, self._fail_total

        def set_countdown(self, seconds_remaining: int) -> None:
            if self._current_manual:
                return
            c = theme_tokens()
            self._last_countdown_s = int(seconds_remaining)
            self.countdown_lbl.setText(f"Time left: {seconds_remaining} s")
            self.timeout_bar.setValue(max(0, seconds_remaining * 10))
            self._update_timeout_bar_color(seconds_remaining)
            if seconds_remaining <= 10:
                self.countdown_lbl.setStyleSheet(f"color: {c['fail']}; font-family: 'Cascadia Mono', monospace; font-weight: 700;")
            elif seconds_remaining <= 20:
                self.countdown_lbl.setStyleSheet(f"color: {c['warn']}; font-family: 'Cascadia Mono', monospace; font-weight: 700;")
            else:
                self.countdown_lbl.setStyleSheet(f"color: {c['ink_secondary']}; font-family: 'Cascadia Mono', monospace; font-weight: 600;")

        def _update_timeout_bar_color(self, seconds: int, theme: Optional[str] = None) -> None:
            c = theme_tokens(theme)
            bar_color = c["signal_fail"] if seconds <= 10 else (c["signal_warn"] if seconds <= 20 else c["text_secondary"])
            self.timeout_bar.setStyleSheet(
                f"QProgressBar {{ border: none; background-color: {c['border']}; border-radius: 3px; }}"
                f"QProgressBar::chunk {{ background-color: {bar_color}; border-radius: 3px; }}"
            )

    # ──────────────────────────────────────────────
    # Shared helper: clickable Godrej Purple radio row (Page 0)
    # ──────────────────────────────────────────────

    class _ModeRadioRow(QFrame):
        clicked = pyqtSignal()

        def __init__(self, title: str, description: str, parent=None):
            super().__init__(parent)
            self.setObjectName("radioOptionRow")
            self.setProperty("selected", "false")
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

            lay = QHBoxLayout(self)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(12)

            self.radio = QRadioButton()
            self.radio.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.radio.clicked.connect(self.clicked.emit)
            lay.addWidget(self.radio, alignment=Qt.AlignmentFlag.AlignTop)

            text_col = QVBoxLayout()
            text_col.setSpacing(3)
            self.title_lbl = QLabel(title)
            self.title_lbl.setObjectName("radioTitle")
            self.title_lbl.setProperty("selected", "false")
            self.desc_lbl = QLabel(description)
            self.desc_lbl.setObjectName("radioDesc")
            self.desc_lbl.setWordWrap(True)
            text_col.addWidget(self.title_lbl)
            text_col.addWidget(self.desc_lbl)
            lay.addLayout(text_col, stretch=1)

        def set_selected(self, selected: bool) -> None:
            val = "true" if selected else "false"
            self.setProperty("selected", val)
            self.title_lbl.setProperty("selected", val)
            self.radio.setChecked(selected)
            # Subtle padding magnification on active selection to mirror 1.022x emphasis cleanly in Qt layout
            lay = self.layout()
            if lay is not None:
                lay.setContentsMargins(18 if selected else 16, 17 if selected else 14, 18 if selected else 16, 17 if selected else 14)
            _repolish(self)
            _repolish(self.title_lbl)

        def mousePressEvent(self, event) -> None:
            if event.button() == Qt.MouseButton.LeftButton:
                self.clicked.emit()
            super().mousePressEvent(event)

        def keyPressEvent(self, event) -> None:
            if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.clicked.emit()
                event.accept()
                return
            super().keyPressEvent(event)

    # ──────────────────────────────────────────────
    # Page 0: ModeSelectionPage (Screen 01 v4)
    # ──────────────────────────────────────────────

    class ModeSelectionPage(QWidget):
        """Start screen: Godrej Purple radio selector + Optical Cell Face Map right pane."""

        sig_mode_selected = pyqtSignal(str)
        sig_redo_setup = pyqtSignal()
        sig_open_setup_now = pyqtSignal()
        sig_mode_preview_changed = pyqtSignal(str)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setObjectName("modeSelectionPage")
            self._selected_mode = "sequential"

            root = QHBoxLayout(self)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)

            # LEFT PANE (56%)
            left = QFrame()
            left.setObjectName("leftPane")
            ll = QVBoxLayout(left)
            ll.setContentsMargins(0, 0, 0, 0)
            ll.setSpacing(0)

            top_area = QWidget()
            tl = QVBoxLayout(top_area)
            tl.setContentsMargins(32, 28, 32, 24)
            tl.setSpacing(16)

            heading = QLabel("Select inspection mode")
            heading.setObjectName("pageSectionTitle")
            subtitle = QLabel("Cameras stay off until live inspection begins.")
            subtitle.setObjectName("pageSubtitle")
            tl.addWidget(heading)
            tl.addWidget(subtitle)

            # Conditional InfoBar (visible when camera mapping is incomplete)
            self.setup_infobar = QFrame()
            self.setup_infobar.setObjectName("infoBar")
            ibl = QHBoxLayout(self.setup_infobar)
            ibl.setContentsMargins(12, 9, 12, 9)
            ibl.setSpacing(8)
            self._infobar_icon = QLabel()
            self._infobar_lbl = QLabel(
                "Camera mapping incomplete. Camera setup will open before live inspection."
            )
            self._infobar_lbl.setObjectName("infoBarText")
            self._infobar_lbl.setWordWrap(True)
            ibl.addWidget(self._infobar_icon, alignment=Qt.AlignmentFlag.AlignTop)
            ibl.addWidget(self._infobar_lbl, stretch=1)
            self.setup_infobar.hide()
            tl.addWidget(self.setup_infobar)

            # Radio Selection Rows
            self._row_seq = _ModeRadioRow(
                "Sequential inspection",
                "Run all guided checks across Faces A–F in sequence with automatic laser verification.",
            )
            self._row_manual = _ModeRadioRow(
                "Manual check (single rule)",
                "Inspect one selected face and hole rule for spot verification or rework.",
            )
            self._row_seq.clicked.connect(lambda: self._select_mode("sequential"))
            self._row_manual.clicked.connect(lambda: self._select_mode("custom"))
            tl.addWidget(self._row_seq)
            tl.addWidget(self._row_manual)

            # Compatibility button aliases (hidden programmatic triggers kept for test/caller compatibility)
            self.btn_sequential = QPushButton("Sequential")
            self.btn_sequential.hide()
            self.btn_sequential.clicked.connect(lambda: self.sig_mode_selected.emit("sequential"))
            self.btn_custom = QPushButton("Manual (single rule)")
            self.btn_custom.hide()
            self.btn_custom.clicked.connect(lambda: self.sig_mode_selected.emit("custom"))

            div = QFrame()
            div.setObjectName("hairlineDivider")
            div.setFrameShape(QFrame.Shape.HLine)
            div.setFixedHeight(1)
            tl.addSpacing(4)
            tl.addWidget(div)

            setup_row = QHBoxLayout()
            setup_row.setSpacing(12)
            self.chk_redo_setup = QCheckBox("Run camera and ROI setup before opening live view")
            self.chk_redo_setup.stateChanged.connect(self._update_next_hint)
            self.btn_redo = QPushButton("Open setup now")
            self.btn_redo.setObjectName("pageSecondary")
            self.btn_redo.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_redo.clicked.connect(self.sig_open_setup_now.emit)
            setup_row.addWidget(self.chk_redo_setup, stretch=1)
            setup_row.addWidget(self.btn_redo)
            tl.addLayout(setup_row)
            tl.addStretch(1)
            ll.addWidget(top_area, stretch=1)

            # Anchored Wizard Footer (56px)
            footer = QFrame()
            footer.setObjectName("wizardFooter")
            fl = QHBoxLayout(footer)
            fl.setContentsMargins(32, 12, 32, 12)
            fl.setSpacing(12)
            self.next_step_hint = QLabel("")
            self.next_step_hint.setObjectName("pageSubtitle")
            self.next_step_hint.setWordWrap(True)
            self.btn_continue = QPushButton("Continue")
            self.btn_continue.setObjectName("pagePrimary")
            self.btn_continue.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_continue.setMinimumWidth(116)
            self.btn_continue.clicked.connect(self._on_continue)
            fl.addWidget(self.next_step_hint, stretch=1)
            fl.addWidget(self.btn_continue)
            ll.addWidget(footer)

            # RIGHT PANE (44%): Optical Cell Face Map
            right = QFrame()
            right.setObjectName("rightPane")
            rl = QVBoxLayout(right)
            rl.setContentsMargins(24, 22, 24, 20)
            rl.setSpacing(12)

            rh = QHBoxLayout()
            r_title = QLabel("Optical cell face map")
            r_title.setObjectName("paneTitle")
            self.cell_badge = QLabel("6 / 6 mapped")
            self.cell_badge.setObjectName("monoValue")
            rh.addWidget(r_title)
            rh.addStretch(1)
            rh.addWidget(self.cell_badge)
            rl.addLayout(rh)

            self.cell_map = OpticalCellFaceMapWidget(list("ABCDEF"))
            rl.addWidget(self.cell_map, stretch=1, alignment=Qt.AlignmentFlag.AlignCenter)

            spec_box = QFrame()
            spec_box.setObjectName("subPanel")
            sf = QFormLayout(spec_box)
            sf.setContentsMargins(12, 10, 12, 10)
            sf.setSpacing(6)
            self.lbl_active_manifold = QLabel("DALIA")
            self.lbl_active_manifold.setObjectName("monoValue")
            self.lbl_port_map = QLabel("6 of 6 faces mapped")
            self.lbl_port_map.setObjectName("monoValue")
            self.lbl_capture_profile = QLabel("1280 × 800, 5 fps")
            self.lbl_capture_profile.setObjectName("monoValue")
            sf.addRow("Active manifold", self.lbl_active_manifold)
            sf.addRow("Camera port map", self.lbl_port_map)
            sf.addRow("Capture profile", self.lbl_capture_profile)
            rl.addWidget(spec_box)

            root.addWidget(left, stretch=56)
            root.addWidget(right, stretch=44)

            self._select_mode("sequential")
            self.apply_theme()

        def apply_theme(self, theme: Optional[str] = None) -> None:
            c = theme_tokens(theme)
            self._infobar_icon.setPixmap(make_svg_icon("alert", c["warn"], 16).pixmap(16, 16))
            self.cell_map.apply_theme(theme)

        def refresh_station_status(
            self,
            manifold_name: str,
            rule_count: int,
            mapped_faces: List[str],
            port_map_ready: bool,
            capture_text: str,
        ) -> None:
            c = theme_tokens()
            mapped = [f.upper() for f in mapped_faces]
            self.cell_map.set_mapped_faces(mapped if port_map_ready else [])
            self.lbl_active_manifold.setText(f"{manifold_name} ({rule_count} rules)")
            self.lbl_capture_profile.setText(capture_text)
            missing = [f for f in "ABCDEF" if f not in mapped]
            if not port_map_ready:
                self.cell_badge.setText("Not mapped")
                self.cell_badge.setStyleSheet(f"color: {c['warn']}; font-family: 'Cascadia Mono', monospace; font-weight: 600;")
                self.lbl_port_map.setText("Port map required")
                self._infobar_lbl.setText(
                    "Camera port mapping has not been saved yet. Camera setup will open before live inspection."
                )
                self.setup_infobar.show()
            elif missing:
                self.cell_badge.setText(f"{len(mapped)} / 6 mapped")
                self.cell_badge.setStyleSheet(f"color: {c['warn']}; font-family: 'Cascadia Mono', monospace; font-weight: 600;")
                self.lbl_port_map.setText(f"{len(mapped)} of 6 mapped ({', '.join(missing)} unassigned)")
                self._infobar_lbl.setText(
                    f"Camera mapping incomplete — Face {', '.join(missing)} unassigned. Camera setup can remap ports."
                )
                self.setup_infobar.show()
            else:
                self.cell_badge.setText("6 / 6 mapped")
                self.cell_badge.setStyleSheet(f"color: {c['text_secondary']}; font-family: 'Cascadia Mono', monospace; font-weight: 600;")
                self.lbl_port_map.setText("6 of 6 faces mapped")
                self.setup_infobar.hide()
            self._update_next_hint()

        def _select_mode(self, mode: str) -> None:
            self._selected_mode = mode
            self._row_seq.set_selected(mode == "sequential")
            self._row_manual.set_selected(mode == "custom")
            self._update_next_hint()
            self.sig_mode_preview_changed.emit(mode)

        def _update_next_hint(self) -> None:
            if self._selected_mode == "custom":
                base = "Next: Select manifold, face, rule, and required job details"
            else:
                base = "Next: Select manifold and enter Prod Order, Op No., and Salary Code"
            if self.chk_redo_setup.isChecked():
                base += " (Camera setup queued)"
            self.next_step_hint.setText(base)

        def _on_continue(self) -> None:
            if self.chk_redo_setup.isChecked():
                self.sig_redo_setup.emit()
            self.sig_mode_selected.emit(self._selected_mode)

    # ──────────────────────────────────────────────
    # Page 1: ManifoldSelectionPage (Screen 02)
    # ──────────────────────────────────────────────

    class ManifoldSelectionPage(QWidget):
        """Sequential setup: Manifold recipe + required job traceability + right Recipe Readiness pane."""

        sig_manifold_selected = pyqtSignal(str)
        sig_open_camera_setup = pyqtSignal(str)
        sig_back = pyqtSignal()
        sig_add_manifold = pyqtSignal()
        sig_rename_manifold = pyqtSignal(str)
        sig_delete_manifold = pyqtSignal(str)
        sig_manifold_changed = pyqtSignal(str)

        def __init__(self, config_dir: str, project_root: str, parent=None):
            super().__init__(parent)
            self._config_dir = os.path.abspath(config_dir)
            self._project_root = project_root
            self.setObjectName("manifoldSelectionPage")

            root = QHBoxLayout(self)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)

            # LEFT PANE (58%)
            left = QFrame()
            left.setObjectName("leftPane")
            ll = QVBoxLayout(left)
            ll.setContentsMargins(0, 0, 0, 0)
            ll.setSpacing(0)

            top = QWidget()
            tl = QVBoxLayout(top)
            tl.setContentsMargins(32, 26, 32, 20)
            tl.setSpacing(14)

            heading = QLabel("Manifold and job details")
            heading.setObjectName("pageSectionTitle")
            subtitle = QLabel("Select the manifold recipe and enter all three required traceability fields.")
            subtitle.setObjectName("pageSubtitle")
            tl.addWidget(heading)
            tl.addWidget(subtitle)

            # Manifold Recipe Row
            recipe_row = QHBoxLayout()
            recipe_row.setSpacing(8)
            fld = QLabel("Manifold model")
            fld.setObjectName("formLabel")
            self.combo_manifold = QComboBox()
            self.combo_manifold.setObjectName("pageCombo")
            self.combo_manifold.currentTextChanged.connect(self._on_manifold_changed)
            self.btn_add_manifold = QPushButton("New manifold")
            self.btn_add_manifold.setObjectName("pageSecondary")
            self.btn_add_manifold.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_add_manifold.clicked.connect(self.sig_add_manifold.emit)
            self.btn_rename_manifold = QPushButton("Rename")
            self.btn_rename_manifold.setObjectName("pageSecondary")
            self.btn_rename_manifold.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_rename_manifold.setToolTip("Rename the selected custom manifold (DALIA is protected)")
            self.btn_rename_manifold.clicked.connect(
                lambda: self.sig_rename_manifold.emit(self.combo_manifold.currentText())
            )
            self.btn_delete_manifold = QPushButton("Delete")
            self.btn_delete_manifold.setObjectName("pageSecondary")
            self.btn_delete_manifold.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_delete_manifold.setToolTip("Delete the selected custom manifold (DALIA is protected)")
            self.btn_delete_manifold.clicked.connect(
                lambda: self.sig_delete_manifold.emit(self.combo_manifold.currentText())
            )
            for _mb in (self.btn_add_manifold, self.btn_rename_manifold, self.btn_delete_manifold):
                _mb.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            recipe_row.addWidget(fld)
            recipe_row.addWidget(self.combo_manifold, stretch=1)
            recipe_row.addWidget(self.btn_add_manifold)
            recipe_row.addWidget(self.btn_rename_manifold)
            recipe_row.addWidget(self.btn_delete_manifold)
            tl.addLayout(recipe_row)

            div = QFrame()
            div.setObjectName("hairlineDivider")
            div.setFrameShape(QFrame.Shape.HLine)
            div.setFixedHeight(1)
            tl.addWidget(div)

            meta_form = QFormLayout()
            meta_form.setSpacing(10)
            meta_form.setHorizontalSpacing(14)
            meta_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

            self.edit_prod_order_no = QLineEdit()
            self.edit_prod_order_no.setPlaceholderText("Required — e.g. PO-2026-019")
            self.edit_operation_no = QLineEdit()
            self.edit_operation_no.setPlaceholderText("Required — e.g. OP-040")
            self.edit_salary_code = QLineEdit()
            self.edit_salary_code.setPlaceholderText("Required — e.g. EMP-1042")
            for ed in (self.edit_prod_order_no, self.edit_operation_no, self.edit_salary_code):
                ed.setMinimumHeight(34)
                ed.textChanged.connect(lambda _txt, w=ed: self._on_meta_edited(w))

            for lbl_txt, ed in (
                ("Prod order number *", self.edit_prod_order_no),
                ("Operation number *", self.edit_operation_no),
                ("Salary code *", self.edit_salary_code),
            ):
                lb = QLabel(lbl_txt)
                lb.setObjectName("formLabel")
                meta_form.addRow(lb, ed)
            tl.addLayout(meta_form)

            self.meta_error_lbl = QLabel("")
            self.meta_error_lbl.setObjectName("metaErrorLabel")
            self.meta_error_lbl.setWordWrap(True)
            self.meta_error_lbl.hide()
            tl.addWidget(self.meta_error_lbl)

            tl.addStretch(1)
            ll.addWidget(top, stretch=1)

            # Anchored Wizard Footer (56px)
            footer = QFrame()
            footer.setObjectName("wizardFooter")
            fl = QHBoxLayout(footer)
            fl.setContentsMargins(32, 12, 32, 12)
            fl.setSpacing(10)

            btn_back = QPushButton("Back")
            btn_back.setObjectName("pageSecondary")
            btn_back.clicked.connect(self.sig_back.emit)

            self.btn_setup = QPushButton("Camera && ROI setup")
            self.btn_setup.setObjectName("pageSecondary")
            self.btn_setup.clicked.connect(lambda: self.sig_open_camera_setup.emit(self.combo_manifold.currentText()))

            self.btn_start = QPushButton("Start live inspection")
            self.btn_start.setObjectName("pagePrimary")
            self.btn_start.setMinimumWidth(170)
            self.btn_start.clicked.connect(self._on_start_clicked)

            fl.addWidget(btn_back)
            fl.addWidget(self.btn_setup)
            fl.addStretch(1)
            fl.addWidget(self.btn_start)
            ll.addWidget(footer)

            # RIGHT PANE (42%): Recipe Readiness & Live Log Folder Preview
            right = QFrame()
            right.setObjectName("rightPane")
            rl = QVBoxLayout(right)
            rl.setContentsMargins(24, 22, 24, 20)
            rl.setSpacing(12)

            rh = QHBoxLayout()
            r_title = QLabel("Recipe readiness")
            r_title.setObjectName("paneTitle")
            self.readiness_badge = QLabel("Ready")
            self.readiness_badge.setObjectName("monoValue")
            rh.addWidget(r_title)
            rh.addStretch(1)
            rh.addWidget(self.readiness_badge)
            rl.addLayout(rh)

            self.face_grid_table = QTableWidget(6, 3)
            self.face_grid_table.setHorizontalHeaderLabels(["Face", "ROIs Placed", "Status"])
            self.face_grid_table.verticalHeader().setVisible(False)
            self.face_grid_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.face_grid_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            self.face_grid_table.setFixedHeight(210)
            hdr = self.face_grid_table.horizontalHeader()
            hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            rl.addWidget(self.face_grid_table)

            spec_box = QFrame()
            spec_box.setObjectName("subPanel")
            sf = QFormLayout(spec_box)
            sf.setContentsMargins(12, 10, 12, 10)
            sf.setSpacing(6)
            self.lbl_rules_count = QLabel("—")
            self.lbl_rules_count.setObjectName("monoValue")
            self.lbl_config_folder = QLabel("—")
            self.lbl_config_folder.setObjectName("monoValue")
            self.lbl_log_folder = QLabel("—")
            self.lbl_log_folder.setObjectName("monoValue")
            self.lbl_log_folder.setWordWrap(True)
            sf.addRow("Rules loaded", self.lbl_rules_count)
            sf.addRow("Config folder", self.lbl_config_folder)
            sf.addRow("Session log", self.lbl_log_folder)
            rl.addWidget(spec_box)
            rl.addStretch(1)

            root.addWidget(left, stretch=58)
            root.addWidget(right, stretch=42)
            self._update_log_preview()

        def set_manifold_items(self, labels: List[str], select: Optional[str] = None) -> None:
            cur = self.combo_manifold.currentText()
            self.combo_manifold.blockSignals(True)
            self.combo_manifold.clear()
            for lbl in labels:
                self.combo_manifold.addItem(lbl)
            if select and self.combo_manifold.findText(select) >= 0:
                self.combo_manifold.setCurrentText(select)
            elif cur and self.combo_manifold.findText(cur) >= 0:
                self.combo_manifold.setCurrentText(cur)
            elif self.combo_manifold.count() > 0:
                self.combo_manifold.setCurrentIndex(0)
            self.combo_manifold.blockSignals(False)
            self._refresh_recipe_panel()

        def _on_manifold_changed(self, txt: str) -> None:
            self._refresh_recipe_panel()
            if txt.strip():
                self.sig_manifold_changed.emit(txt.strip())

        def _refresh_recipe_panel(self) -> None:
            c = theme_tokens()
            label = self.combo_manifold.currentText().strip() or "DALIA"
            is_protected = label.upper() == "DALIA" or self.combo_manifold.count() <= 1
            if hasattr(self, "btn_rename_manifold"):
                self.btn_rename_manifold.setEnabled(label.upper() != "DALIA")
            if hasattr(self, "btn_delete_manifold"):
                self.btn_delete_manifold.setEnabled(not is_protected)
            folder = manifold_folder_for_label(label, self._config_dir) or "DALIA"
            self.lbl_config_folder.setText(f"config/{folder}/")
            try:
                from connectivity_rules_io import (
                    canonical_hole_key,
                    hole_ids_for_face,
                    load_rules_file,
                    roi_names_by_face,
                    unknown_holes_vs_rois,
                )
                rules = load_rules_file(os.path.join(self._config_dir, folder, "connectivity_rules.json"))
                rois = roi_names_by_face(self._config_dir, folder)
                missing = unknown_holes_vs_rois(rules, rois)
                manual_n = sum(1 for r in rules if str(r.get("execution") or "auto") == "manual")
                auto_n = len(rules) - manual_n
                self.lbl_rules_count.setText(f"{len(rules)} ({auto_n} auto, {manual_n} manual)")
                for idx, face in enumerate("ABCDEF"):
                    req = hole_ids_for_face(rules, face)
                    drawn = rois.get(face) or set()
                    drawn_keys = {canonical_hole_key(r) for r in drawn if canonical_hole_key(r)}
                    placed = sum(1 for h in req if h in drawn or canonical_hole_key(h) in drawn_keys)
                    self.face_grid_table.setItem(idx, 0, QTableWidgetItem(f"Face {face}"))
                    self.face_grid_table.setItem(idx, 1, QTableWidgetItem(f"{placed} / {len(req)}"))
                    if not rules:
                        st_txt = "No rules"
                    elif placed >= len(req):
                        st_txt = "Ready"
                    else:
                        st_txt = f"{len(req) - placed} missing"
                    self.face_grid_table.setItem(idx, 2, QTableWidgetItem(st_txt))
                has_rules = len(rules) > 0
                is_ready = has_rules and (not missing) and setup_is_complete(self._config_dir, label)
                if not has_rules:
                    self.readiness_badge.setText("0 rules — add connections")
                    self.readiness_badge.setStyleSheet(f"color: {c['warn']}; font-family: 'Cascadia Mono', monospace; font-weight: 600;")
                elif not missing:
                    self.readiness_badge.setText("Ready")
                    self.readiness_badge.setStyleSheet(f"color: {c['pass']}; font-family: 'Cascadia Mono', monospace; font-weight: 600;")
                else:
                    self.readiness_badge.setText(f"{len(missing)} ROI missing")
                    self.readiness_badge.setStyleSheet(f"color: {c['warn']}; font-family: 'Cascadia Mono', monospace; font-weight: 600;")
                self.btn_start.setText("Start live inspection" if is_ready else "Continue to camera setup")
            except Exception:
                self.lbl_rules_count.setText("—")
            self._update_log_preview()

        def _update_log_preview(self) -> None:
            today = datetime.now().strftime("%Y-%m-%d")
            po = _slug_preview(self.edit_prod_order_no.text(), "<prod_order>")
            op = _slug_preview(self.edit_operation_no.text(), "<op_no>")
            self.lbl_log_folder.setText(f"logs/sessions/{today}_S###_{po}_{op}/")

        def _on_meta_edited(self, widget: QLineEdit) -> None:
            self._clear_field_error(widget)
            self._update_log_preview()

        def _clear_field_error(self, widget: QLineEdit) -> None:
            widget.setProperty("missing", "false")
            _repolish(widget)
            if all(
                w.text().strip()
                for w in (self.edit_prod_order_no, self.edit_operation_no, self.edit_salary_code)
            ):
                self.meta_error_lbl.hide()

        def validate_operator_metadata(self, show_dialog: bool = True) -> bool:
            fields = [
                ("Prod order number", self.edit_prod_order_no),
                ("Operation number", self.edit_operation_no),
                ("Salary code", self.edit_salary_code),
            ]
            missing_names: List[str] = []
            first_missing: Optional[QLineEdit] = None
            for label, widget in fields:
                is_empty = not widget.text().strip()
                widget.setProperty("missing", "true" if is_empty else "false")
                _repolish(widget)
                if is_empty:
                    missing_names.append(label)
                    if first_missing is None:
                        first_missing = widget
            if missing_names:
                msg = f"Please enter required field(s): {', '.join(missing_names)}."
                self.meta_error_lbl.setText(msg)
                self.meta_error_lbl.show()
                if first_missing is not None:
                    first_missing.setFocus()
                if show_dialog:
                    QMessageBox.warning(self, "Required details", msg)
                return False
            self.meta_error_lbl.hide()
            return True

        def _on_start_clicked(self) -> None:
            if not self.validate_operator_metadata(show_dialog=True):
                return
            self.sig_manifold_selected.emit(self.combo_manifold.currentText())

        def get_operator_metadata(self) -> Dict[str, str]:
            return {
                "prod_order_number": self.edit_prod_order_no.text().strip(),
                "operation_number": self.edit_operation_no.text().strip(),
                "salary_code": self.edit_salary_code.text().strip(),
            }

        def set_operator_metadata(self, meta: Dict[str, str]) -> None:
            self.edit_prod_order_no.setText(str(meta.get("prod_order_number") or ""))
            self.edit_operation_no.setText(str(meta.get("operation_number") or ""))
            self.edit_salary_code.setText(str(meta.get("salary_code") or ""))
            self._update_log_preview()

    # ──────────────────────────────────────────────
    # Page 2: ManualInspectionSetupPage (Screen 03)
    # ──────────────────────────────────────────────

    class ManualInspectionSetupPage(QWidget):
        """Manual single-rule setup + Selected Rule Optical Path Inspector."""

        sig_continue = pyqtSignal()
        sig_back = pyqtSignal()
        sig_add_manifold = pyqtSignal()
        sig_rename_manifold = pyqtSignal(str)
        sig_delete_manifold = pyqtSignal(str)
        sig_open_camera_setup = pyqtSignal(str)
        sig_manifold_changed = pyqtSignal(str)

        def __init__(self, project_root: str, config_dir: str, parent=None):
            super().__init__(parent)
            self._project_root = project_root
            self._config_dir = os.path.abspath(config_dir)
            self._rules_raw: List[Dict[str, Any]] = []
            self._rules_by_id: Dict[str, Dict[str, Any]] = {}

            root = QHBoxLayout(self)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)

            # LEFT PANE (58%)
            left = QFrame()
            left.setObjectName("leftPane")
            ll = QVBoxLayout(left)
            ll.setContentsMargins(0, 0, 0, 0)
            ll.setSpacing(0)

            top = QWidget()
            tl = QVBoxLayout(top)
            tl.setContentsMargins(32, 24, 32, 18)
            tl.setSpacing(12)

            heading = QLabel("Manual single-rule check")
            heading.setObjectName("pageSectionTitle")
            subtitle = QLabel("Select one manifold, input face, and rule, then enter required job details.")
            subtitle.setObjectName("pageSubtitle")
            tl.addWidget(heading)
            tl.addWidget(subtitle)

            form = QFormLayout()
            form.setSpacing(10)
            form.setHorizontalSpacing(14)
            form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

            m_row = QHBoxLayout()
            m_row.setSpacing(8)
            self.combo_manifold = QComboBox()
            self.combo_manifold.setObjectName("pageCombo")
            self.combo_manifold.currentTextChanged.connect(self._on_manifold_changed)
            self.btn_add_manifold = QPushButton("New manifold")
            self.btn_add_manifold.setObjectName("pageSecondary")
            self.btn_add_manifold.clicked.connect(self.sig_add_manifold.emit)
            self.btn_rename_manifold = QPushButton("Rename")
            self.btn_rename_manifold.setObjectName("pageSecondary")
            self.btn_rename_manifold.clicked.connect(
                lambda: self.sig_rename_manifold.emit(self.combo_manifold.currentText())
            )
            self.btn_delete_manifold = QPushButton("Delete")
            self.btn_delete_manifold.setObjectName("pageSecondary")
            self.btn_delete_manifold.clicked.connect(
                lambda: self.sig_delete_manifold.emit(self.combo_manifold.currentText())
            )
            for _mb in (self.btn_add_manifold, self.btn_rename_manifold, self.btn_delete_manifold):
                _mb.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            m_row.addWidget(self.combo_manifold, stretch=1)
            m_row.addWidget(self.btn_add_manifold)
            m_row.addWidget(self.btn_rename_manifold)
            m_row.addWidget(self.btn_delete_manifold)

            self.combo_face = QComboBox()
            self.combo_face.setObjectName("pageCombo")
            for f in "ABCDEF":
                self.combo_face.addItem(f"Face {f}", userData=f)
            self.combo_face.currentIndexChanged.connect(self._refill_rules_combo)

            self.combo_rule = QComboBox()
            self.combo_rule.setObjectName("pageCombo")
            self.combo_rule.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.combo_rule.setMinimumContentsLength(24)
            self.combo_rule.currentIndexChanged.connect(self._refresh_rule_preview)

            form.addRow(self._mk_label("Manifold model"), m_row)
            form.addRow(self._mk_label("Input face"), self.combo_face)
            form.addRow(self._mk_label("Inspection rule"), self.combo_rule)

            self.edit_prod_order_no = QLineEdit()
            self.edit_prod_order_no.setPlaceholderText("Required — e.g. PO-2026-019")
            self.edit_operation_no = QLineEdit()
            self.edit_operation_no.setPlaceholderText("Required — e.g. OP-040")
            self.edit_salary_code = QLineEdit()
            self.edit_salary_code.setPlaceholderText("Required — e.g. EMP-1042")
            for ed in (self.edit_prod_order_no, self.edit_operation_no, self.edit_salary_code):
                ed.setMinimumHeight(34)
                ed.textChanged.connect(lambda _txt, w=ed: self._on_meta_edited(w))

            form.addRow(self._mk_label("Prod order number *"), self.edit_prod_order_no)
            form.addRow(self._mk_label("Operation number *"), self.edit_operation_no)
            form.addRow(self._mk_label("Salary code *"), self.edit_salary_code)
            tl.addLayout(form)

            self.meta_error_lbl = QLabel("")
            self.meta_error_lbl.setObjectName("metaErrorLabel")
            self.meta_error_lbl.setWordWrap(True)
            self.meta_error_lbl.hide()
            tl.addWidget(self.meta_error_lbl)
            tl.addStretch(1)
            ll.addWidget(top, stretch=1)

            footer = QFrame()
            footer.setObjectName("wizardFooter")
            fl = QHBoxLayout(footer)
            fl.setContentsMargins(32, 12, 32, 12)
            fl.setSpacing(10)
            btn_back = QPushButton("Back")
            btn_back.setObjectName("pageSecondary")
            btn_back.clicked.connect(self.sig_back.emit)
            btn_setup = QPushButton("Camera && ROI setup")
            btn_setup.setObjectName("pageSecondary")
            btn_setup.clicked.connect(lambda: self.sig_open_camera_setup.emit(self.combo_manifold.currentText()))
            self.btn_go = QPushButton("Start manual check")
            self.btn_go.setObjectName("pagePrimary")
            self.btn_go.setMinimumWidth(160)
            self.btn_go.clicked.connect(self._emit_continue_if_ok)
            fl.addWidget(btn_back)
            fl.addWidget(btn_setup)
            fl.addStretch(1)
            fl.addWidget(self.btn_go)
            ll.addWidget(footer)

            # RIGHT PANE (42%): Selected Rule Optical Path Inspector
            right = QFrame()
            right.setObjectName("rightPane")
            rl = QVBoxLayout(right)
            rl.setContentsMargins(24, 22, 24, 20)
            rl.setSpacing(12)

            rh = QHBoxLayout()
            r_title = QLabel("Selected rule path")
            r_title.setObjectName("paneTitle")
            self.exec_badge = QLabel("Auto · 2.0 s dwell")
            self.exec_badge.setObjectName("monoValue")
            rh.addWidget(r_title)
            rh.addStretch(1)
            rh.addWidget(self.exec_badge)
            rl.addLayout(rh)

            path_card = QFrame()
            path_card.setObjectName("subPanel")
            pl = QVBoxLayout(path_card)
            pl.setContentsMargins(14, 14, 14, 14)
            pl.setSpacing(8)
            self.rule_path_lbl = QLabel("Select a rule to preview its laser path.")
            self.rule_path_lbl.setWordWrap(True)
            self.rule_path_lbl.setTextFormat(Qt.TextFormat.RichText)
            pl.addWidget(self.rule_path_lbl)
            rl.addWidget(path_card)

            spec_box = QFrame()
            spec_box.setObjectName("subPanel")
            sf = QFormLayout(spec_box)
            sf.setContentsMargins(12, 10, 12, 10)
            sf.setSpacing(6)
            self.lbl_rule_id = QLabel("—")
            self.lbl_rule_id.setObjectName("monoValue")
            self.lbl_logic = QLabel("—")
            self.lbl_logic.setObjectName("monoValue")
            self.lbl_log_folder = QLabel("—")
            self.lbl_log_folder.setObjectName("monoValue")
            self.lbl_log_folder.setWordWrap(True)
            sf.addRow("Rule ID", self.lbl_rule_id)
            sf.addRow("Logic & timeout", self.lbl_logic)
            sf.addRow("Session log", self.lbl_log_folder)
            rl.addWidget(spec_box)
            rl.addStretch(1)

            root.addWidget(left, stretch=58)
            root.addWidget(right, stretch=42)
            self._update_log_preview()

        @staticmethod
        def _mk_label(text: str) -> QLabel:
            lb = QLabel(text)
            lb.setObjectName("formLabel")
            return lb

        def set_initial_manifold(self, name: str) -> None:
            idx = self.combo_manifold.findText(name)
            if idx >= 0:
                self.combo_manifold.setCurrentIndex(idx)

        def set_manifold_items(self, labels: List[str], select: Optional[str] = None) -> None:
            cur = self.combo_manifold.currentText()
            self.combo_manifold.blockSignals(True)
            self.combo_manifold.clear()
            for lbl in labels:
                self.combo_manifold.addItem(lbl)
            if select and self.combo_manifold.findText(select) >= 0:
                self.combo_manifold.setCurrentText(select)
            elif cur and self.combo_manifold.findText(cur) >= 0:
                self.combo_manifold.setCurrentText(cur)
            elif self.combo_manifold.count() > 0:
                self.combo_manifold.setCurrentIndex(0)
            self.combo_manifold.blockSignals(False)
            self._load_rules_file()
            self._refill_rules_combo()

        def _rules_path(self) -> str:
            label = self.combo_manifold.currentText()
            folder = manifold_folder_for_label(label, self._config_dir) or "DALIA"
            return os.path.normpath(os.path.join(self._config_dir, folder, "connectivity_rules.json"))

        def _load_rules_file(self) -> bool:
            path = self._rules_path()
            self._rules_raw = []
            self._rules_by_id = {}
            if not os.path.isfile(path):
                return False
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._rules_raw = data.get("rules", [])
                self._rules_by_id = {str(r.get("rule_id", "")): r for r in self._rules_raw if r.get("rule_id")}
            except (json.JSONDecodeError, OSError):
                self._rules_raw = []
            return bool(self._rules_raw)

        def _on_manifold_changed(self, txt: str) -> None:
            self._load_rules_file()
            self._refill_rules_combo()
            if txt.strip():
                self.sig_manifold_changed.emit(txt.strip())

        def _update_go_button_label(self) -> None:
            if not hasattr(self, "btn_go"):
                return
            label = self.combo_manifold.currentText().strip() or "DALIA"
            is_protected = label.upper() == "DALIA" or self.combo_manifold.count() <= 1
            if hasattr(self, "btn_rename_manifold"):
                self.btn_rename_manifold.setEnabled(label.upper() != "DALIA")
            if hasattr(self, "btn_delete_manifold"):
                self.btn_delete_manifold.setEnabled(not is_protected)
            ready = bool(self._rules_raw) and setup_is_complete(self._config_dir, label)
            self.btn_go.setText("Start manual check" if ready else "Continue to camera setup")

        def _refill_rules_combo(self) -> None:
            self.combo_rule.blockSignals(True)
            self.combo_rule.clear()
            face = self.combo_face.currentData()
            if face:
                for rule in self._rules_raw:
                    inp = rule.get("input") or {}
                    input_faces = parse_face_to_faces(str(inp.get("face", "")))
                    if face not in input_faces:
                        continue
                    if rule_has_unavailable_output(rule, MANUAL_AVAILABLE_FACES):
                        continue
                    rid = rule.get("rule_id", "")
                    hid = _clean_ui_hole(inp.get("hole_id", ""))
                    tag = " [Manual]" if str(rule.get("execution") or "auto") == "manual" else ""
                    self.combo_rule.addItem(f"{rid}  —  hole {hid}{tag}", userData=rid)
            if self.combo_rule.count() == 0:
                self.combo_rule.addItem("(no rules for this face)", userData=None)
            self.combo_rule.blockSignals(False)
            self._refresh_rule_preview()
            self._update_go_button_label()

        def _refresh_rule_preview(self) -> None:
            c = theme_tokens()
            rid = self.combo_rule.currentData()
            rule = self._rules_by_id.get(str(rid or ""))
            if not rule:
                self.rule_path_lbl.setText("No rule selected.")
                self.lbl_rule_id.setText("—")
                self.lbl_logic.setText("—")
                return
            inp = rule.get("input") or {}
            outs = rule.get("expected_outputs") or []
            is_manual = str(rule.get("execution") or "auto") == "manual"
            self.rule_path_lbl.setText(_step_tree(inp.get("face", "?"), inp.get("hole_id", "?"), outs))
            self.lbl_rule_id.setText(str(rid))
            if is_manual:
                self.exec_badge.setText("Manual · No timer")
                self.exec_badge.setStyleSheet(
                    f"background-color: {c['bg_base']}; color: {c['signal_warn']}; "
                    f"border: 1px solid {c['border']}; border-radius: 3px; padding: 2px 7px; "
                    "font-family: 'Cascadia Mono', monospace; font-weight: 600;"
                )
                self.lbl_logic.setText("Operator Pass / Fail · No timer")
            else:
                self.exec_badge.setText("Auto · 2.0 s dwell")
                self.exec_badge.setStyleSheet(
                    f"background-color: {c['bg_base']}; color: {c['text_secondary']}; "
                    f"border: 1px solid {c['border']}; border-radius: 3px; padding: 2px 7px; "
                    "font-family: 'Cascadia Mono', monospace; font-weight: 600;"
                )
                self.lbl_logic.setText(f"{rule.get('logic', 'AND')} · 60 s timeout")

        def reload_from_disk(self) -> None:
            self._load_rules_file()
            self._refill_rules_combo()

        def _update_log_preview(self) -> None:
            today = datetime.now().strftime("%Y-%m-%d")
            po = _slug_preview(self.edit_prod_order_no.text(), "<prod_order>")
            op = _slug_preview(self.edit_operation_no.text(), "<op_no>")
            self.lbl_log_folder.setText(f"logs/sessions/{today}_S###_{po}_{op}/")

        def _on_meta_edited(self, widget: QLineEdit) -> None:
            self._clear_field_error(widget)
            self._update_log_preview()

        def _clear_field_error(self, widget: QLineEdit) -> None:
            widget.setProperty("missing", "false")
            _repolish(widget)
            if all(
                w.text().strip()
                for w in (self.edit_prod_order_no, self.edit_operation_no, self.edit_salary_code)
            ):
                self.meta_error_lbl.hide()

        def validate_operator_metadata(self, show_dialog: bool = True) -> bool:
            fields = [
                ("Prod order number", self.edit_prod_order_no),
                ("Operation number", self.edit_operation_no),
                ("Salary code", self.edit_salary_code),
            ]
            missing_names: List[str] = []
            first_missing: Optional[QLineEdit] = None
            for label, widget in fields:
                is_empty = not widget.text().strip()
                widget.setProperty("missing", "true" if is_empty else "false")
                _repolish(widget)
                if is_empty:
                    missing_names.append(label)
                    if first_missing is None:
                        first_missing = widget
            if missing_names:
                msg = f"Please enter required field(s): {', '.join(missing_names)}."
                self.meta_error_lbl.setText(msg)
                self.meta_error_lbl.show()
                if first_missing is not None:
                    first_missing.setFocus()
                if show_dialog:
                    QMessageBox.warning(self, "Required details", msg)
                return False
            self.meta_error_lbl.hide()
            return True

        def _emit_continue_if_ok(self) -> None:
            rid = self.combo_rule.currentData()
            if not rid:
                QMessageBox.warning(self, "Manual setup", "Select a rule.")
                return
            if not self.validate_operator_metadata(show_dialog=True):
                return
            self.sig_continue.emit()

        def get_manifold(self) -> str:
            return self.combo_manifold.currentText()

        def get_rule_id(self) -> Optional[str]:
            return self.combo_rule.currentData()

        def get_operator_metadata(self) -> Dict[str, str]:
            return {
                "prod_order_number": self.edit_prod_order_no.text().strip(),
                "operation_number": self.edit_operation_no.text().strip(),
                "salary_code": self.edit_salary_code.text().strip(),
            }

        def set_operator_metadata(self, meta: Dict[str, str]) -> None:
            self.edit_prod_order_no.setText(str(meta.get("prod_order_number") or ""))
            self.edit_operation_no.setText(str(meta.get("operation_number") or ""))
            self.edit_salary_code.setText(str(meta.get("salary_code") or ""))
            self._update_log_preview()

    # ──────────────────────────────────────────────
    # Page 3: PreInspectionSetupPage (Screen 04)
    # ──────────────────────────────────────────────

    class PreInspectionSetupPage(QWidget):
        """Camera & ROI setup: 3-step ordered calibration list + right Face Readiness DataGrid."""

        sig_continue = pyqtSignal()
        sig_back = pyqtSignal()
        sig_assign = pyqtSignal()
        sig_rois = pyqtSignal()
        sig_rois_face = pyqtSignal(str)
        sig_connections = pyqtSignal()

        def __init__(self, parent=None):
            super().__init__(parent)
            root = QHBoxLayout(self)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)

            # LEFT PANE (56%)
            left = QFrame()
            left.setObjectName("leftPane")
            ll = QVBoxLayout(left)
            ll.setContentsMargins(0, 0, 0, 0)
            ll.setSpacing(0)

            top = QWidget()
            tl = QVBoxLayout(top)
            tl.setContentsMargins(32, 26, 32, 20)
            tl.setSpacing(12)

            heading = QLabel("Camera and ROI setup")
            heading.setObjectName("pageSectionTitle")
            self.subtitle_lbl = QLabel(
                "Cameras remain closed while configuring USB face ports, hole ROIs, and hole connections."
            )
            self.subtitle_lbl.setObjectName("pageSubtitle")
            self.subtitle_lbl.setWordWrap(True)
            tl.addWidget(heading)
            tl.addWidget(self.subtitle_lbl)

            self._row1, self.lbl_assign_status, self.btn_assign = self._make_setup_row(
                "1. Assign camera faces",
                "Scan USB cameras one at a time and bind each port to Face A–F.",
                "Assign faces…",
                self.sig_assign.emit,
            )
            self._row2, self.lbl_roi_status, self.btn_rois = self._make_setup_row(
                "2. Place hole ROIs",
                "Freeze one face at a time and align elliptical ROIs over each inspection hole.",
                "Place ROIs…",
                self.sig_rois.emit,
            )
            self._row3, self.lbl_rules_status, self.btn_rules = self._make_setup_row(
                "3. Hole connections",
                "Edit insert-to-exit hole mappings or import/export the Excel inspection sheet.",
                "Edit connections…",
                self.sig_connections.emit,
            )
            for row_w in (self._row1, self._row2, self._row3):
                tl.addWidget(row_w)

            self.preflight_infobar = QFrame()
            self.preflight_infobar.setObjectName("infoBar")
            pil = QHBoxLayout(self.preflight_infobar)
            pil.setContentsMargins(12, 9, 12, 9)
            pil.setSpacing(8)
            self._pf_icon = QLabel()
            self._pf_text = QLabel("")
            self._pf_text.setObjectName("infoBarText")
            self._pf_text.setWordWrap(True)
            pil.addWidget(self._pf_icon, alignment=Qt.AlignmentFlag.AlignTop)
            pil.addWidget(self._pf_text, stretch=1)
            self.preflight_infobar.hide()
            tl.addWidget(self.preflight_infobar)
            tl.addStretch(1)
            ll.addWidget(top, stretch=1)

            footer = QFrame()
            footer.setObjectName("wizardFooter")
            fl = QHBoxLayout(footer)
            fl.setContentsMargins(32, 12, 32, 12)
            fl.setSpacing(10)
            btn_back = QPushButton("Back")
            btn_back.setObjectName("pageSecondary")
            btn_back.clicked.connect(self.sig_back.emit)
            btn_go = QPushButton("Continue to live inspection")
            btn_go.setObjectName("pagePrimary")
            btn_go.setMinimumWidth(190)
            btn_go.clicked.connect(self.sig_continue.emit)
            fl.addWidget(btn_back)
            fl.addStretch(1)
            fl.addWidget(btn_go)
            ll.addWidget(footer)

            # RIGHT PANE (44%): Face-by-Face Readiness DataGrid
            right = QFrame()
            right.setObjectName("rightPane")
            rl = QVBoxLayout(right)
            rl.setContentsMargins(24, 22, 24, 20)
            rl.setSpacing(10)

            r_title = QLabel("Calibration status")
            r_title.setObjectName("paneTitle")
            rl.addWidget(r_title)

            self.readiness_lbl = QLabel("")
            self.readiness_lbl.setWordWrap(True)
            self.readiness_lbl.setTextFormat(Qt.TextFormat.RichText)
            self.readiness_lbl.setObjectName("pageMeta")
            rl.addWidget(self.readiness_lbl)

            self.face_table = QTableWidget(6, 4)
            self.face_table.setHorizontalHeaderLabels(["Face", "USB", "ROI File", "ROIs"])
            self.face_table.verticalHeader().setVisible(False)
            self.face_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.face_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.face_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            self.face_table.setFixedHeight(216)
            self.face_table.cellDoubleClicked.connect(self._on_table_double_click)
            hdr = self.face_table.horizontalHeader()
            hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
            rl.addWidget(self.face_table)

            hint_click = QLabel("Double-click any face row to jump directly to its ROI canvas.")
            hint_click.setObjectName("pageMeta")
            rl.addWidget(hint_click)

            spec_box = QFrame()
            spec_box.setObjectName("subPanel")
            sf = QFormLayout(spec_box)
            sf.setContentsMargins(12, 10, 12, 10)
            sf.setSpacing(6)
            self.lbl_cap_prof = QLabel("1280 × 800, 5 fps, MJPG")
            self.lbl_cap_prof.setObjectName("monoValue")
            self.lbl_pm_file = QLabel("config/camera_port_map.json")
            self.lbl_pm_file.setObjectName("monoValue")
            sf.addRow("Capture profile", self.lbl_cap_prof)
            sf.addRow("Port map file", self.lbl_pm_file)
            rl.addWidget(spec_box)
            rl.addStretch(1)

            root.addWidget(left, stretch=56)
            root.addWidget(right, stretch=44)
            self.apply_theme()

        def apply_theme(self, theme: Optional[str] = None) -> None:
            c = theme_tokens(theme)
            self._pf_icon.setPixmap(make_svg_icon("alert", c["warn"], 16).pixmap(16, 16))

        @staticmethod
        def _make_setup_row(title: str, desc: str, btn_text: str, slot) -> Tuple[QFrame, QLabel, QPushButton]:
            row = QFrame()
            row.setObjectName("setupRow")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(14, 12, 14, 12)
            rl.setSpacing(12)

            text_col = QVBoxLayout()
            text_col.setSpacing(3)
            t_lbl = QLabel(title)
            t_lbl.setObjectName("paneTitle")
            d_lbl = QLabel(desc)
            d_lbl.setObjectName("pageHint")
            d_lbl.setWordWrap(True)
            s_lbl = QLabel("")
            s_lbl.setObjectName("monoValue")
            text_col.addWidget(t_lbl)
            text_col.addWidget(d_lbl)
            text_col.addWidget(s_lbl)
            rl.addLayout(text_col, stretch=1)

            btn = QPushButton(btn_text)
            btn.setObjectName("pageSecondary")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumWidth(134)
            btn.clicked.connect(slot)
            rl.addWidget(btn, alignment=Qt.AlignmentFlag.AlignVCenter)
            return row, s_lbl, btn

        def _on_table_double_click(self, row: int, _col: int) -> None:
            faces = "ABCDEF"
            if 0 <= row < len(faces):
                self.sig_rois_face.emit(faces[row])

        def refresh_readiness(self, config_dir: str, manifold: str, cameras: Optional[List[Dict[str, Any]]] = None) -> None:
            c = theme_tokens()
            if not config_dir or not manifold:
                self.readiness_lbl.setText("<b>ROI & Rule Readiness:</b> Select a manifold.")
                return
            try:
                from camera_indexer import check_port_map_exists
                from connectivity_rules_io import (
                    canonical_hole_key,
                    hole_ids_for_face,
                    load_rules_file,
                    roi_names_by_face,
                    unknown_holes_vs_rois,
                )
                folder = manifold_folder_for_label(manifold, config_dir) or "DALIA"
                rules_path = os.path.join(config_dir, folder, "connectivity_rules.json")
                rules = load_rules_file(rules_path)
                rois_by_face = roi_names_by_face(config_dir, folder)
                missing = unknown_holes_vs_rois(rules, rois_by_face)

                cam_usb = {}
                if cameras:
                    for cam in cameras:
                        f = str(cam.get("face", "")).upper()
                        if f and cam.get("enabled", True) and cam.get("usb_index") is not None:
                            cam_usb[f] = str(cam["usb_index"])

                face_chips = []
                total_req = 0
                total_placed = 0
                for idx, face in enumerate("ABCDEF"):
                    req = hole_ids_for_face(rules, face)
                    drawn = rois_by_face.get(face) or set()
                    drawn_keys = {canonical_hole_key(r) for r in drawn if canonical_hole_key(r)}
                    placed_n = sum(1 for h in req if h in drawn or canonical_hole_key(h) in drawn_keys)
                    total_req += len(req)
                    total_placed += placed_n
                    color = c["text_secondary"] if placed_n >= len(req) else c["signal_warn"]
                    face_chips.append(
                        f"<span style='color:{color};font-weight:600'>Face {face}: {placed_n}/{len(req)}</span>"
                    )
                    self.face_table.setItem(idx, 0, QTableWidgetItem(f"Face {face}"))
                    self.face_table.setItem(idx, 1, QTableWidgetItem(f"USB {cam_usb[face]}" if face in cam_usb else "—"))
                    self.face_table.setItem(idx, 2, QTableWidgetItem(face_roi_basename(face)))
                    self.face_table.setItem(idx, 3, QTableWidgetItem(f"{placed_n} / {len(req)}"))

                try:
                    from capture_profile import load_capture_profile

                    prof = load_capture_profile(config_dir)
                    fourcc = str(prof.get("fourcc") or "MJPG").upper()
                    self.lbl_cap_prof.setText(
                        f"{int(prof.get('width', 1280))} × {int(prof.get('height', 800))}, "
                        f"{int(float(prof.get('fps', 5)))} fps, {fourcc}"
                    )
                except Exception:
                    pass

                pm_ok = bool(check_port_map_exists(config_dir))
                mapped_n = len(cam_usb) if cameras is not None else 6
                if pm_ok and mapped_n == 0 and cameras is None:
                    mapped_n = 6
                self.lbl_assign_status.setText(
                    f"Mapped ({mapped_n} of 6 faces)" if pm_ok else "Required — not mapped yet"
                )
                self.lbl_assign_status.setStyleSheet(
                    f"color: {c['text_secondary'] if pm_ok else c['signal_warn']}; font-family: 'Cascadia Mono', monospace; font-size: 11.5px;"
                )
                self.lbl_roi_status.setText(f"{total_placed} / {total_req} rule holes placed")
                self.lbl_roi_status.setStyleSheet(
                    f"color: {c['text_secondary'] if not missing else c['signal_warn']}; font-family: 'Cascadia Mono', monospace; font-size: 11.5px;"
                )
                self.lbl_rules_status.setText(
                    f"{len(rules)} rules loaded ({folder})"
                    if rules
                    else f"0 rules — load or add connections ({folder})"
                )
                self.lbl_rules_status.setStyleSheet(
                    f"color: {c['text_secondary'] if rules else c['signal_warn']}; font-family: 'Cascadia Mono', monospace; font-size: 11.5px;"
                )

                if not rules:
                    status_color = c["warn"]
                    status_txt = "No connectivity rules loaded — open Hole connections first"
                elif not missing:
                    status_color = c["pass"]
                    status_txt = "All required rule holes have ROIs"
                else:
                    status_color = c["warn"]
                    status_txt = f"{len(missing)} rule hole(s) still need ROI placement"
                self.readiness_lbl.setText(
                    f"<b>{manifold} Readiness ({len(rules)} rules)</b> — "
                    f"<span style='color:{status_color};font-weight:600'>{status_txt}</span><br>"
                    + " &nbsp;·&nbsp; ".join(face_chips)
                )
                if not rules:
                    self._pf_text.setText(
                        "This manifold has 0 connectivity rules. Click 'Edit connections…' to load an Excel/CSV sheet or add rules before continuing."
                    )
                    self.preflight_infobar.show()
                elif missing:
                    self._pf_text.setText(
                        f"{len(missing)} rule hole(s) do not have a placed ROI ellipse yet. "
                        "Place ROIs before starting, or continue anyway."
                    )
                    self.preflight_infobar.show()
                else:
                    self.preflight_infobar.hide()
            except Exception as exc:
                self.readiness_lbl.setText(f"<b>ROI & Rule Readiness:</b> {exc}")

    # ──────────────────────────────────────────────
    # DashboardWindow (Persistent Shell + All 5 Pages)
    # ──────────────────────────────────────────────

    class DashboardWindow(QMainWindow):
        """Main window implementing the unified enterprise desktop shell and all 5 pages."""

        sig_start = pyqtSignal()
        sig_stop = pyqtSignal()
        sig_pause = pyqtSignal()
        sig_resume = pyqtSignal()
        sig_override = pyqtSignal(str, str, str)
        sig_manual_result = pyqtSignal(str, str)
        sig_mode_selected = pyqtSignal(str)
        sig_manifold_selected = pyqtSignal(str)
        sig_reload_rules = pyqtSignal()
        sig_return_to_setup = pyqtSignal()
        sig_next_unit = pyqtSignal()
        sig_voice_toggled = pyqtSignal(bool)
        sig_prev_step = pyqtSignal()
        sig_next_step = pyqtSignal()
        sig_theme_changed = pyqtSignal(str)

        def __init__(
            self,
            total_rules: int = 0,
            cameras: Optional[List[Dict[str, Any]]] = None,
            config_dir: Optional[str] = None,
            project_root: Optional[str] = None,
            cameras_file: Optional[str] = None,
        ):
            super().__init__()
            self.config_dir = config_dir or ""
            self.project_root = project_root or get_app_dir()
            self.bundle_root = get_bundle_dir()
            self.cameras_file = cameras_file or ""
            self._cameras_list: List[Dict[str, Any]] = list(cameras) if cameras else []

            # Restore saved Light/Dark theme preference (defaults to Light)
            saved_theme = "light"
            cdir_init = self.config_dir or os.path.join(self.project_root, "config")
            try:
                saved_theme = normalize_theme(load_last_session(cdir_init).get("theme"))
            except Exception:
                saved_theme = "light"
            self._theme = set_theme(saved_theme)

            self.setWindowTitle("Godrej Aerospace — Manifold Optical Inspection")
            self.setMinimumSize(1100, 720)
            self.resize(1440, 860)

            self._face_to_index: Dict[str, int] = {}
            if cameras:
                for c in cameras:
                    if c.get("face") and c.get("usb_index") is not None:
                        self._face_to_index[str(c["face"]).upper()] = int(c["usb_index"])
            if self.cameras_file and os.path.isfile(self.cameras_file):
                try:
                    with open(self.cameras_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    for c in data.get("cameras", []):
                        if c.get("face") is not None and c.get("usb_index") is not None:
                            self._face_to_index[str(c["face"]).upper()] = int(c["usb_index"])
                except (json.JSONDecodeError, OSError, TypeError, ValueError):
                    pass

            self._rule_ids: list = []
            self._guided_sequence: List[Dict] = []
            self._current_step_index: int = 0
            self._inspection_running = False
            self._inspection_started_ts: float = 0.0
            self._session_records: List[Dict[str, Any]] = []
            self._manual_latched = False
            self._paused = False
            self._header_pill_state: str = "stopped"
            self._full_header_manifold_text: str = ""
            self._step_verdicts: Dict[int, bool] = {}
            self._manual_dialog: Optional[ManualCheckDialog] = None

            self.selected_manifold = None
            self.selected_mode = None
            self.custom_rule_id: Optional[str] = None
            self.operator_metadata: Dict[str, str] = {
                "prod_order_number": "",
                "operation_number": "",
                "salary_code": "",
            }
            self._prep_back_target: int = 1
            self._force_setup = False
            self._setup_event_loop = None
            self._inspect_event_loop = None
            self._handshake_active = False
            self._cameras_ready = False
            self.shutdown_requested = False
            self._roi_session_open = False
            self._comm_queues: Dict[str, Any] = {}
            self._snapshot_queue = None
            self._failed_faces: List[str] = []
            self._busy_overlay = None
            self._voice_enabled = True
            self._camera_layout_mode = "grid"  # "grid" | "focus"
            self._active_step_faces: List[str] = []
            self._idle_rail_visible: bool = True
            self._solo_face: Optional[str] = None
            self._tracking_enabled: bool = True
            self._face_health: Dict[str, Tuple[float, int]] = {f: (0.0, 0) for f in "ABCDEF"}

            central = QWidget()
            self.setCentralWidget(central)
            global_layout = QVBoxLayout(central)
            global_layout.setContentsMargins(0, 0, 0, 0)
            global_layout.setSpacing(0)

            # ── BAR 1: Persistent Enterprise Title / Header Bar (44px) ──
            self.global_header = QFrame()
            self.global_header.setObjectName("headerBar")
            self.global_header.setFixedHeight(44)
            hl = QHBoxLayout(self.global_header)
            hl.setContentsMargins(16, 0, 16, 0)
            hl.setSpacing(12)

            self.godrej_logo = GodrejLogoWidget(self.bundle_root, height_px=22)
            self._logo_fallback = QLabel("Godrej")
            self._logo_fallback.setObjectName("brandMarkFallback")
            if self.godrej_logo.has_svg:
                hl.addWidget(self.godrej_logo, alignment=Qt.AlignmentFlag.AlignVCenter)
                self._logo_fallback.hide()
            else:
                hl.addWidget(self._logo_fallback, alignment=Qt.AlignmentFlag.AlignVCenter)

            org_lbl = QLabel(SHELL_ORG)
            org_lbl.setObjectName("brandOrg")
            sep_lbl = QLabel("|")
            sep_lbl.setObjectName("stepSep")
            app_lbl = QLabel(SHELL_APP)
            app_lbl.setObjectName("brandAppTitle")
            hl.addWidget(org_lbl)
            hl.addWidget(sep_lbl)
            hl.addWidget(app_lbl)
            hl.addStretch(1)

            # Inline session badges (visible once manifold/job selected or on Live page)
            self.header_manifold_badge = QLabel("")
            self.header_manifold_badge.setObjectName("sessionStripBadge")
            self.header_manifold_badge.setMinimumWidth(80)
            self.header_manifold_badge.hide()
            self.header_mode_badge = QLabel("")
            self.header_mode_badge.setObjectName("headerStatus")
            self.header_mode_badge.hide()
            self.header_status = QLabel("Stopped")
            self.header_status.setObjectName("headerStatus")
            self.header_status.hide()
            hl.addWidget(self.header_manifold_badge)
            hl.addWidget(self.header_mode_badge)
            hl.addWidget(self.header_status)

            # Segmented Light / Dark Theme Switch
            theme_host = QFrame()
            theme_host.setObjectName("segmentedHost")
            thl = QHBoxLayout(theme_host)
            thl.setContentsMargins(2, 2, 2, 2)
            thl.setSpacing(2)
            self.btn_theme_light = QPushButton("Light")
            self.btn_theme_light.setObjectName("segBtn")
            self.btn_theme_light.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_theme_light.clicked.connect(lambda: self.apply_theme("light"))
            self.btn_theme_dark = QPushButton("Dark")
            self.btn_theme_dark.setObjectName("segBtn")
            self.btn_theme_dark.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_theme_dark.clicked.connect(lambda: self.apply_theme("dark"))
            thl.addWidget(self.btn_theme_light)
            thl.addWidget(self.btn_theme_dark)
            hl.addWidget(theme_host)

            self.clock_lbl = QLabel()
            self.clock_lbl.setObjectName("headerClock")
            hl.addWidget(self.clock_lbl)
            global_layout.addWidget(self.global_header)

            # ── BAR 2: Flat 4-Step Linear Workflow Bar (36px, visible on Stack 0..3) ──
            self.step_bar = QFrame()
            self.step_bar.setObjectName("stepBar")
            self.step_bar.setFixedHeight(36)
            sbl = QHBoxLayout(self.step_bar)
            sbl.setContentsMargins(18, 0, 18, 0)
            sbl.setSpacing(4)
            self._step_btns: List[QPushButton] = []
            step_defs = [
                ("1. Mode", self._on_stepbar_mode),
                ("2. Manifold & Job", self._on_stepbar_job),
                ("3. Camera Setup", self._on_stepbar_setup),
                ("4. Live Inspection", None),
            ]
            for idx, (lbl_text, handler) in enumerate(step_defs):
                if idx > 0:
                    sep = QLabel("›")
                    sep.setObjectName("stepSep")
                    sbl.addWidget(sep)
                btn = QPushButton(lbl_text)
                btn.setObjectName("stepItem")
                btn.setProperty("stepState", "upcoming")
                if handler is not None:
                    btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    btn.clicked.connect(handler)
                sbl.addWidget(btn)
                self._step_btns.append(btn)
            sbl.addStretch(1)
            global_layout.addWidget(self.step_bar)

            # ── CENTRAL STACK (Pages 0..4) ──
            self.stacked_widget = QStackedWidget()
            global_layout.addWidget(self.stacked_widget, stretch=1)

            # Stack 0: Start & Mode Selection
            self.mode_page = ModeSelectionPage()
            self.mode_page.sig_mode_selected.connect(self._on_mode_selected)
            self.mode_page.sig_redo_setup.connect(self._on_redo_camera_setup)
            self.mode_page.sig_open_setup_now.connect(self._on_open_setup_direct)
            self.mode_page.sig_mode_preview_changed.connect(self._on_mode_preview_changed)
            self.stacked_widget.addWidget(self.mode_page)

            # Stack 1: Sequential Setup (Manifold & Required Job Details)
            self.manifold_page = ManifoldSelectionPage(self.config_dir, self.project_root, self)
            self.manifold_page.sig_manifold_selected.connect(self._on_manifold_selected)
            self.manifold_page.sig_open_camera_setup.connect(self._on_manifold_open_setup)
            self.manifold_page.sig_back.connect(self._on_manifold_back)
            self.manifold_page.sig_add_manifold.connect(self._on_add_manifold)
            self.manifold_page.sig_rename_manifold.connect(self._on_rename_manifold)
            self.manifold_page.sig_delete_manifold.connect(self._on_delete_manifold)
            self.manifold_page.sig_manifold_changed.connect(self._on_active_manifold_preview_changed)
            self.stacked_widget.addWidget(self.manifold_page)

            # Stack 2: Manual Setup (Single Rule & Required Job Details)
            self.manual_setup_page = ManualInspectionSetupPage(self.project_root, self.config_dir, self)
            self.manual_setup_page.sig_continue.connect(self._on_manual_setup_continue)
            self.manual_setup_page.sig_back.connect(self._on_manual_setup_back)
            self.manual_setup_page.sig_add_manifold.connect(self._on_add_manifold)
            self.manual_setup_page.sig_rename_manifold.connect(self._on_rename_manifold)
            self.manual_setup_page.sig_delete_manifold.connect(self._on_delete_manifold)
            self.manual_setup_page.sig_open_camera_setup.connect(self._on_manual_open_setup)
            self.manual_setup_page.sig_manifold_changed.connect(self._on_active_manifold_preview_changed)
            self.stacked_widget.addWidget(self.manual_setup_page)

            _mlabels = manifold_labels(cdir_init)
            self.manifold_page.set_manifold_items(_mlabels)
            self.manual_setup_page.set_manifold_items(_mlabels)

            # Stack 3: Camera & ROI Setup
            self.prep_page = PreInspectionSetupPage(self)
            self.prep_page.sig_continue.connect(self._on_prep_continue)
            self.prep_page.sig_back.connect(self._on_prep_back)
            self.prep_page.sig_assign.connect(self._on_assign_faces)
            self.prep_page.sig_rois.connect(self._on_edit_hole_rois)
            self.prep_page.sig_rois_face.connect(self._on_edit_hole_rois_for_face)
            self.prep_page.sig_connections.connect(self._on_edit_hole_connections)
            self.stacked_widget.addWidget(self.prep_page)

            # Stack 4: Live Inspection Dashboard
            self.dashboard_page = QWidget()
            self.stacked_widget.addWidget(self.dashboard_page)

            root = QVBoxLayout(self.dashboard_page)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)

            # Live Command Toolbar (42px)
            ctrl_bar = QFrame()
            ctrl_bar.setObjectName("controlBar")
            ctrl_bar.setFixedHeight(44)
            cl = QHBoxLayout(ctrl_bar)
            cl.setContentsMargins(14, 6, 14, 6)
            cl.setSpacing(8)

            self.btn_start = self._make_btn("Start", "btnStart", self._on_start, enabled=False)
            self.btn_stop = self._make_btn("Stop", "btnStop", self._on_stop_clicked, enabled=False)
            self.btn_pause = self._make_btn("Pause", "btnPause", self._on_pause, enabled=False)
            self.btn_resume = self._make_btn("Resume", "btnResume", self._on_resume, enabled=False)
            self.btn_resume.hide()
            for b in (self.btn_start, self.btn_stop, self.btn_pause, self.btn_resume):
                cl.addWidget(b)

            cl.addSpacing(4)
            self.btn_override = self._make_btn("Override…", "btnOverride", self._on_override, enabled=False)
            self.btn_voice = self._make_btn("Voice: On", "btnSetup", self._on_toggle_voice, enabled=True)
            self.btn_voice.setToolTip("Toggle spoken step instructions and PASS/FAIL announcements")
            cl.addWidget(self.btn_override)
            cl.addWidget(self.btn_voice)

            # Segmented Camera View Switch: Grid 2×3 | Focus Active
            cam_mode_host = QFrame()
            cam_mode_host.setObjectName("segmentedHost")
            cmhl = QHBoxLayout(cam_mode_host)
            cmhl.setContentsMargins(2, 2, 2, 2)
            cmhl.setSpacing(2)
            self.btn_cam_grid = QPushButton("Grid 2×3")
            self.btn_cam_grid.setObjectName("segBtn")
            self.btn_cam_grid.setProperty("active", "true")
            self.btn_cam_grid.clicked.connect(lambda: self.set_camera_layout_mode("grid"))
            self.btn_cam_focus = QPushButton("Focus Active")
            self.btn_cam_focus.setObjectName("segBtn")
            self.btn_cam_focus.setProperty("active", "false")
            self.btn_cam_focus.clicked.connect(lambda: self.set_camera_layout_mode("focus"))
            cmhl.addWidget(self.btn_cam_grid)
            cmhl.addWidget(self.btn_cam_focus)
            cl.addSpacing(4)
            cl.addWidget(cam_mode_host)

            cl.addStretch(1)

            self.progress_bar = QProgressBar()
            self.progress_bar.setRange(0, max(total_rules, 1))
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("%v / %m steps")
            self.progress_bar.setFixedHeight(20)
            self.progress_bar.setMinimumWidth(160)
            self.progress_bar.setMaximumWidth(230)
            cl.addWidget(self.progress_bar)

            self.state_lbl = QLabel("Stopped")
            self.state_lbl.setObjectName("monoValue")
            cl.addWidget(self.state_lbl)

            self.btn_start_screen = self._make_btn("Start screen", "btnSetup", self._on_return_to_start, enabled=True)
            cl.addWidget(self.btn_start_screen)
            root.addWidget(ctrl_bar)

            # Full-Bleed 3-Column Live Workspace (0px margins, 1px splitters)
            body = QWidget()
            body_layout = QHBoxLayout(body)
            body_layout.setContentsMargins(0, 0, 0, 0)
            body_layout.setSpacing(0)

            self.step_list = StepListPanel()
            body_layout.addWidget(self.step_list)

            self.instruction_panel = InstructionPanel()
            self.instruction_panel.setFixedWidth(320)
            self.instruction_panel.sig_manual_result.connect(self._on_manual_choice)
            self.instruction_panel.sig_prev_step.connect(self.sig_prev_step.emit)
            self.instruction_panel.sig_next_step.connect(self.sig_next_step.emit)
            body_layout.addWidget(self.instruction_panel)

            right_panel = QFrame()
            right_panel.setObjectName("cameraWorkspace")
            right_layout = QVBoxLayout(right_panel)
            right_layout.setContentsMargins(6, 5, 6, 6)
            right_layout.setSpacing(5)

            # Camera Stage Top Bar: legend + tracking controls + idle rail toggle
            stage_hdr = QFrame()
            stage_hdr.setObjectName("cameraStageHeader")
            shl = QHBoxLayout(stage_hdr)
            shl.setContentsMargins(2, 0, 2, 0)
            shl.setSpacing(6)

            legend = QLabel(
                "<span style='color:#6BA3CC;'>●</span> Insert"
                " &nbsp;·&nbsp; "
                "<span style='color:#C79A4B;'>●</span> Output"
                " &nbsp;·&nbsp; "
                "<span style='color:#4EA879;'>●</span> Laser"
                " &nbsp;·&nbsp; "
                "<span style='color:#C86464;'>●</span> Stray"
            )
            legend.setObjectName("cameraLegend")
            legend.setTextFormat(Qt.TextFormat.RichText)
            shl.addWidget(legend)
            shl.addStretch(1)

            self.btn_track_toggle = self._make_btn("Track: On", "stageBtn", self._on_toggle_tracking, enabled=True)
            self.btn_track_toggle.setProperty("active", "true")
            self.btn_track_toggle.setToolTip("Toggle real-time manifold shift tracking on all cameras")
            self.btn_lock_ref = self._make_btn("Lock Ref", "stageBtn", self._on_lock_reference, enabled=True)
            self.btn_lock_ref.setToolTip("Lock current manifold view as tracking reference on all cameras")
            self.btn_reset_track = self._make_btn("Reset", "stageBtn", self._on_reset_tracking, enabled=True)
            self.btn_reset_track.setToolTip("Reset live tracking offset to zero on all cameras")
            shl.addWidget(self.btn_track_toggle)
            shl.addWidget(self.btn_lock_ref)
            shl.addWidget(self.btn_reset_track)

            self._stage_sep = QFrame()
            self._stage_sep.setFixedSize(1, 16)
            self._stage_sep.setStyleSheet("background-color: #333945; border: none;")
            self._stage_sep.hide()
            shl.addWidget(self._stage_sep)

            self.btn_idle_rail = self._make_btn("Idle: Rail", "stageBtn", self._on_toggle_idle_rail, enabled=True)
            self.btn_idle_rail.setProperty("railActive", "true")
            self.btn_idle_rail.setToolTip("Toggle live idle thumbnails vs compact 28px stray-laser health bar")
            self.btn_idle_rail.hide()
            shl.addWidget(self.btn_idle_rail)
            right_layout.addWidget(stage_hdr)

            # Solo Pin Banner (shown when a tile is pinned to Solo 1x1 Inspect)
            self.solo_banner = QFrame()
            self.solo_banner.setObjectName("soloBanner")
            self.solo_banner.setFixedHeight(28)
            sbl_solo = QHBoxLayout(self.solo_banner)
            sbl_solo.setContentsMargins(10, 0, 8, 0)
            sbl_solo.setSpacing(8)
            self.solo_banner_lbl = QLabel("")
            self.solo_banner_lbl.setObjectName("soloBannerText")
            self.btn_unpin_solo = self._make_btn("Unpin", "stageBtn", self.exit_solo_mode, enabled=True)
            self.btn_unpin_solo.setToolTip("Exit Solo 1×1 inspect (Esc)")
            sbl_solo.addWidget(self.solo_banner_lbl)
            sbl_solo.addStretch(1)
            sbl_solo.addWidget(self.btn_unpin_solo)
            self.solo_banner.hide()
            right_layout.addWidget(self.solo_banner)

            self.camera_grid_frame = QFrame()
            self.camera_grid_frame.setObjectName("cameraGridFrame")
            self.camera_grid = QGridLayout(self.camera_grid_frame)
            self.camera_grid.setContentsMargins(0, 0, 0, 0)
            self.camera_grid.setSpacing(4)
            right_layout.addWidget(self.camera_grid_frame, stretch=1)

            # Compact 28px Idle Health Pill Bar (shown when Idle Rail is OFF or in Solo mode)
            self.idle_pill_bar = QFrame()
            self.idle_pill_bar.setObjectName("idlePillBar")
            self.idle_pill_bar.setFixedHeight(28)
            ipl = QHBoxLayout(self.idle_pill_bar)
            ipl.setContentsMargins(8, 0, 8, 0)
            ipl.setSpacing(6)
            self._idle_pill_title = QLabel("Idle faces:")
            self._idle_pill_title.setObjectName("idlePillTitle")
            ipl.addWidget(self._idle_pill_title)
            self._idle_pills: Dict[str, QPushButton] = {}
            for face in "ABCDEF":
                pill = QPushButton(f"Face {face} · -- fps")
                pill.setObjectName("idleHealthPill")
                pill.setProperty("strayLaser", "false")
                pill.setProperty("laserDetected", "false")
                pill.setCursor(Qt.CursorShape.PointingHandCursor)
                pill.setToolTip(f"Click to pin Face {face} in Solo 1×1 inspect")
                pill.clicked.connect(lambda _=False, f=face: self.toggle_solo_face(f))
                pill.hide()
                ipl.addWidget(pill)
                self._idle_pills[face] = pill
            ipl.addStretch(1)
            self.idle_pill_bar.hide()
            right_layout.addWidget(self.idle_pill_bar)

            body_layout.addWidget(right_panel, stretch=1)
            root.addWidget(body, stretch=1)

            self.camera_widgets: Dict[str, CameraWidget] = {}
            for face in "ABCDEF":
                cw = CameraWidget(face, usb_index=self._face_to_index.get(face), parent=self.camera_grid_frame)
                cw.sig_toggle_solo.connect(self.toggle_solo_face)
                self.camera_widgets[f"CAM_{face}"] = cw
            self._current_hero = None
            self._laid_out_faces = None
            self._layout_cameras()

            self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
            self._esc_shortcut.activated.connect(self._on_escape_shortcut)

            # ── BAR 3: Persistent Native Bottom Status Bar (26px) ──
            self.status_bar = QFrame()
            self.status_bar.setObjectName("statusBar")
            self.status_bar.setFixedHeight(26)
            stl = QHBoxLayout(self.status_bar)
            stl.setContentsMargins(14, 0, 14, 0)
            stl.setSpacing(10)
            self.status_dot = QLabel("●")
            self.status_left = QLabel("Idle — cameras closed")
            self.status_left.setObjectName("statusBarText")
            self.status_cfg = QLabel("config/DALIA")
            self.status_cfg.setObjectName("statusBarMono")
            self.status_right = QLabel(f"Godrej Aerospace · Plant 8   |   {APP_VERSION}")
            self.status_right.setObjectName("statusBarMono")
            stl.addWidget(self.status_dot)
            stl.addWidget(self.status_left)
            stl.addWidget(QLabel("|"))
            stl.addWidget(self.status_cfg)
            stl.addStretch(1)
            stl.addWidget(self.status_right)
            global_layout.addWidget(self.status_bar)

            # Clock timer
            self._clock = QTimer(self)
            self._clock.timeout.connect(self._tick_clock)
            self._clock.start(1000)
            self._tick_clock()

            self.stacked_widget.currentChanged.connect(self._on_stack_page_changed)
            if SessionBusyOverlay is not None:
                self._busy_overlay = SessionBusyOverlay(central)

            self.apply_theme(self._theme, persist=False)
            self.stacked_widget.setCurrentIndex(0)
            self._on_stack_page_changed(0)
            self._refresh_start_page_status()
            self.showMaximized()

        # ── Theme Switching ─────────────────────

        def apply_theme(self, theme: str, persist: bool = True) -> None:
            self._theme = set_theme(theme)
            qss = build_stylesheet(self._theme)
            app = QApplication.instance()
            if app is not None:
                app.setStyleSheet(qss)
            self.setStyleSheet(qss)

            is_dark = self._theme == "dark"
            self.btn_theme_light.setProperty("active", "false" if is_dark else "true")
            self.btn_theme_dark.setProperty("active", "true" if is_dark else "false")
            _repolish(self.btn_theme_light)
            _repolish(self.btn_theme_dark)

            self.godrej_logo.apply_theme(self._theme)
            self.mode_page.apply_theme(self._theme)
            self.manifold_page._refresh_recipe_panel()
            self.manual_setup_page._refresh_rule_preview()
            self.prep_page.apply_theme(self._theme)
            cdir_theme = self.config_dir or os.path.join(self.project_root, "config")
            self.prep_page.refresh_readiness(
                cdir_theme, self.selected_manifold or "DALIA", self._all_camera_configs()
            )
            self.step_list.apply_theme(self._theme)
            self.instruction_panel.apply_theme(self._theme)
            self.header_status.setStyleSheet(_status_pill_qss(self._header_pill_state))
            if self._busy_overlay is not None:
                self._busy_overlay.apply_theme(self._theme)

            c = theme_tokens(self._theme)
            self.btn_start.setIcon(make_svg_icon("play", "#FFFFFF", 13))
            self.btn_stop.setIcon(make_svg_icon("stop", c["signal_fail"], 13))
            self.btn_pause.setIcon(make_svg_icon("pause", c["text_secondary"], 13))
            self.btn_resume.setIcon(make_svg_icon("resume", "#FFFFFF", 13))
            self.btn_override.setIcon(make_svg_icon("override", c["ink"], 13))
            self.btn_voice.setIcon(
                make_svg_icon("volume_on" if self._voice_enabled else "volume_off", c["ink"], 13)
            )
            self.btn_cam_grid.setIcon(make_svg_icon("grid", c["ink"], 13))
            self.btn_cam_focus.setIcon(make_svg_icon("focus", c["ink"], 13))
            self.btn_start_screen.setIcon(make_svg_icon("home", c["ink"], 13))
            self._refresh_stage_button_icons()
            self._update_status_bar()
            self._refresh_start_page_status()

            if persist:
                cdir = self.config_dir or os.path.join(self.project_root, "config")
                try:
                    save_last_session(cdir, theme=self._theme)
                except Exception:
                    pass
            self.sig_theme_changed.emit(self._theme)

        def current_stylesheet(self) -> str:
            return build_stylesheet(self._theme)

        # ── Step Bar & Status Bar Updates ───────

        def _on_mode_preview_changed(self, mode: str) -> None:
            if len(self._step_btns) >= 2:
                self._step_btns[1].setText("2. Rule & Job" if mode == "custom" else "2. Manifold & Job")

        def _on_stepbar_mode(self) -> None:
            if self.stacked_widget.currentIndex() in (1, 2, 3):
                self.stacked_widget.setCurrentIndex(0)

        def _on_stepbar_job(self) -> None:
            if self.stacked_widget.currentIndex() == 3:
                self.stacked_widget.setCurrentIndex(self._prep_back_target)

        def _on_stepbar_setup(self) -> None:
            idx = self.stacked_widget.currentIndex()
            if idx == 0:
                self._on_open_setup_direct()
            elif idx == 1:
                self._on_manifold_open_setup(self.manifold_page.combo_manifold.currentText())
            elif idx == 2:
                self._on_manual_open_setup(self.manual_setup_page.get_manifold())

        def _update_step_bar(self, stack_idx: int) -> None:
            self.step_bar.setVisible(stack_idx != 4)
            step_num = {0: 0, 1: 1, 2: 1, 3: 2, 4: 3}.get(stack_idx, 0)
            if len(self._step_btns) >= 2:
                self._step_btns[1].setText(
                    "2. Rule & Job" if self.selected_mode == "custom" else "2. Manifold & Job"
                )
            for i, btn in enumerate(self._step_btns):
                if i < step_num:
                    state = "done"
                elif i == step_num:
                    state = "active"
                else:
                    state = "upcoming"
                btn.setProperty("stepState", state)
                _repolish(btn)

        def _update_status_bar(self) -> None:
            c = theme_tokens(self._theme)
            idx = self.stacked_widget.currentIndex()
            m = (self.selected_manifold or load_last_manifold(self.config_dir or os.path.join(self.project_root, "config")) or "DALIA").strip()
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            folder = manifold_folder_for_label(m, cdir) or "DALIA"
            self.status_cfg.setText(f"config/{folder}")
            if idx == 4:
                if self._inspection_running:
                    if self._paused:
                        self.status_dot.setStyleSheet(f"color: {c['warn']}; font-size: 11px;")
                        self.status_left.setText("Paused — cameras live")
                    else:
                        self.status_dot.setStyleSheet(f"color: {c['pass']}; font-size: 11px;")
                        self.status_left.setText("Running — cameras live")
                elif self._header_pill_state == "complete":
                    self.status_dot.setStyleSheet(f"color: {c['pass']}; font-size: 11px;")
                    self.status_left.setText("Inspection complete — cameras open")
                elif self._cameras_ready:
                    self.status_dot.setStyleSheet(f"color: {c['pass']}; font-size: 11px;")
                    self.status_left.setText("Ready — cameras open")
                else:
                    self.status_dot.setStyleSheet(f"color: {c['warn']}; font-size: 11px;")
                    self.status_left.setText("Opening cameras…")
            else:
                pm_ok = self._port_map_ready()
                self.status_dot.setStyleSheet(
                    f"color: {c['pass'] if pm_ok else c['warn']}; font-size: 11px;"
                )
                self.status_left.setText("Idle — cameras closed")

        def _refresh_start_page_status(self) -> None:
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            labels = manifold_labels(cdir)
            m = load_last_manifold(cdir, labels)
            folder = manifold_folder_for_label(m, cdir) or "DALIA"
            rule_n = 0
            try:
                from connectivity_rules_io import load_rules_file
                rule_n = len(load_rules_file(os.path.join(cdir, folder, "connectivity_rules.json")))
            except Exception:
                rule_n = 0
            cap_txt = "1280 × 800, 5 fps"
            try:
                from capture_profile import load_capture_profile
                prof = load_capture_profile(cdir)
                cap_txt = f"{int(prof.get('width', 1280))} × {int(prof.get('height', 800))}, {int(float(prof.get('fps', 5)))} fps"
            except Exception:
                pass
            self.mode_page.refresh_station_status(
                manifold_name=m,
                rule_count=rule_n,
                mapped_faces=self.enabled_faces(),
                port_map_ready=self._port_map_ready(),
                capture_text=cap_txt,
            )

        def _update_header_badges(self) -> None:
            m = (self.selected_manifold or "").strip()
            meta = getattr(self, "operator_metadata", {}) or {}
            bits = []
            if m:
                bits.append(f"MANIFOLD: {m}")
            if meta.get("prod_order_number"):
                bits.append(f"PROD ORDER: {meta['prod_order_number']}")
            if meta.get("operation_number"):
                bits.append(f"OP NO: {meta['operation_number']}")
            if meta.get("salary_code"):
                bits.append(f"SALARY: {meta['salary_code']}")
            if bits:
                full_txt = "  ·  ".join(bits)
                self._full_header_manifold_text = full_txt
                self.header_manifold_badge.setToolTip(full_txt)
                self._apply_elided_header_badge()
                self.header_manifold_badge.show()
            else:
                self._full_header_manifold_text = ""
                self.header_manifold_badge.setText("")
                self.header_manifold_badge.setToolTip("")
                self.header_manifold_badge.hide()

            mode = (self.selected_mode or "").strip()
            if mode == "custom":
                self.header_mode_badge.setText("MODE: MANUAL")
                self.header_mode_badge.show()
            elif mode == "sequential":
                self.header_mode_badge.setText("MODE: SEQUENTIAL")
                self.header_mode_badge.show()
            else:
                self.header_mode_badge.hide()

        def _apply_elided_header_badge(self) -> None:
            full_txt = getattr(self, "_full_header_manifold_text", "")
            if not full_txt:
                return
            win_w = max(self.width(), 1100)
            # Reserve ~560px for brand title, mode pill, status pill, Light/Dark segmented switch, and clock
            max_px = max(240, win_w - 560)
            fm = QFontMetrics(self.header_manifold_badge.font())
            if fm.horizontalAdvance(full_txt) > max_px:
                self.header_manifold_badge.setText(
                    fm.elidedText(full_txt, Qt.TextElideMode.ElideRight, max_px)
                )
            else:
                self.header_manifold_badge.setText(full_txt)

        def _on_stack_page_changed(self, index: int) -> None:
            self._update_step_bar(index)
            self._update_header_badges()
            self._update_status_bar()
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            if index == 0:
                self._refresh_start_page_status()
            elif index == 1:
                self.manifold_page._refresh_recipe_panel()
            elif index == 3:
                self.prep_page.refresh_readiness(
                    cdir, self.selected_manifold or "DALIA", self._all_camera_configs()
                )

        def resizeEvent(self, event) -> None:
            super().resizeEvent(event)
            self._apply_elided_header_badge()
            if self._busy_overlay is not None and self.centralWidget() is not None:
                self._busy_overlay.setGeometry(self.centralWidget().rect())

        # ── Navigation & Setup Guards ───────────

        def _port_map_ready(self) -> bool:
            from camera_indexer import check_port_map_exists
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            return bool(check_port_map_exists(cdir))

        def _camera_setup_due(self, manifold: Optional[str] = None) -> bool:
            if self._force_setup or not self._port_map_ready():
                return True
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            target = manifold or self.selected_manifold
            if target:
                folder = manifold_folder_for_label(target, cdir)
                if not folder:
                    return True
                from config_loader import connectivity_rules_path_ok
                ok_rules, _ = connectivity_rules_path_ok(cdir, folder)
                if not ok_rules:
                    return True
            return not setup_is_complete(cdir, target)

        def _go_live_or_prep(self, manifold: str, prep_back: int) -> None:
            self.selected_manifold = manifold
            self._update_header_badges()
            if self._camera_setup_due(manifold):
                self._prep_back_target = prep_back
                cdir = self.config_dir or os.path.join(self.project_root, "config")
                self.prep_page.refresh_readiness(cdir, manifold, self._all_camera_configs())
                self.stacked_widget.setCurrentIndex(3)
            else:
                self._enter_live_dashboard(manifold)

        def _on_mode_selected(self, mode: str) -> None:
            self.selected_mode = mode
            self._update_header_badges()
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            labels = manifold_labels(cdir)
            last = load_last_manifold(cdir, labels)
            if mode == "custom":
                self.custom_rule_id = None
                self.manual_setup_page.set_manifold_items(labels, last)
                self.manual_setup_page.set_initial_manifold(last)
                self.manual_setup_page.reload_from_disk()
                self.stacked_widget.setCurrentIndex(2)
                return
            self.manifold_page.set_manifold_items(labels, last)
            self.stacked_widget.setCurrentIndex(1)

        def _on_open_setup_direct(self) -> None:
            """Jump directly from Page 0 'Open setup now' to Page 3 for the active manifold."""
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            labels = manifold_labels(cdir)
            m = self.selected_manifold or load_last_manifold(cdir, labels)
            self.selected_manifold = m
            # Always sync with the mode radio currently selected on Page 0
            self.selected_mode = self.mode_page._selected_mode
            self._prep_back_target = 2 if self.selected_mode == "custom" else 1
            self.manifold_page.set_manifold_items(labels, m)
            self.manual_setup_page.set_manifold_items(labels, m)
            self.prep_page.refresh_readiness(cdir, m, self._all_camera_configs())
            self.stacked_widget.setCurrentIndex(3)

        def _on_manifold_selected(self, manifold: str) -> None:
            self.selected_manifold = manifold
            self.operator_metadata = self.manifold_page.get_operator_metadata()
            self.manual_setup_page.set_operator_metadata(self.operator_metadata)
            self._update_header_badges()
            if self.selected_mode == "custom":
                self.custom_rule_id = None
                self.manual_setup_page.set_initial_manifold(manifold)
                self.manual_setup_page.reload_from_disk()
                self.stacked_widget.setCurrentIndex(2)
            else:
                self.custom_rule_id = None
                self._go_live_or_prep(manifold, 1)

        def _on_manifold_open_setup(self, manifold: str) -> None:
            self.selected_manifold = manifold
            self.operator_metadata = self.manifold_page.get_operator_metadata()
            self.manual_setup_page.set_operator_metadata(self.operator_metadata)
            self.custom_rule_id = None
            self._prep_back_target = 1
            self._update_header_badges()
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            self.prep_page.refresh_readiness(cdir, manifold, self._all_camera_configs())
            self.stacked_widget.setCurrentIndex(3)

        def _on_manual_open_setup(self, manifold: str) -> None:
            self.selected_manifold = manifold
            self.custom_rule_id = self.manual_setup_page.get_rule_id()
            self.operator_metadata = self.manual_setup_page.get_operator_metadata()
            self.manifold_page.set_operator_metadata(self.operator_metadata)
            self._prep_back_target = 2
            self._update_header_badges()
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            self.prep_page.refresh_readiness(cdir, manifold, self._all_camera_configs())
            self.stacked_widget.setCurrentIndex(3)

        def _on_manifold_back(self) -> None:
            self.stacked_widget.setCurrentIndex(0)

        def _on_add_manifold(self) -> None:
            if AddManifoldDialog is None:
                return
            cf = self.cameras_file or os.path.join(self.config_dir or "", "cameras.json")
            dlg = AddManifoldDialog(
                self.config_dir or os.path.join(self.project_root, "config"),
                self.project_root,
                cf,
                self.current_stylesheet(),
                self,
            )
            dlg.exec()
            if dlg.created_label:
                self.refresh_manifold_labels(dlg.created_label)

        def _on_rename_manifold(self, label: str) -> None:
            target = (label or "").strip()
            if not target:
                return
            if self._inspection_running or self._workers_live():
                QMessageBox.warning(self, "Rename manifold", "Stop live inspection before renaming a manifold.")
                return
            if target.upper() == "DALIA":
                QMessageBox.information(self, "Rename manifold", "The shipped 'DALIA' manifold cannot be renamed.")
                return
            new_name, ok = QInputDialog.getText(
                self,
                "Rename manifold",
                f"New display name for '{target}':",
                text=target,
            )
            if not ok:
                return
            new_clean = str(new_name or "").strip()
            if not new_clean or new_clean == target:
                return
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            renamed_ok, err = rename_manifold_entry(cdir, target, new_clean)
            if not renamed_ok:
                QMessageBox.warning(self, "Rename manifold", err)
                return
            self.refresh_manifold_labels(new_clean)

        def _on_delete_manifold(self, label: str) -> None:
            target = (label or "").strip()
            if not target:
                return
            if self._inspection_running or self._workers_live():
                QMessageBox.warning(self, "Delete manifold", "Stop live inspection before deleting a manifold.")
                return
            if target.upper() == "DALIA":
                QMessageBox.information(self, "Delete manifold", "The shipped 'DALIA' manifold cannot be deleted.")
                return
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            folder = manifold_folder_for_label(target, cdir) or ""
            ans = QMessageBox.question(
                self,
                "Delete manifold",
                f"Delete manifold '{target}'?\n\n"
                f"This removes '{target}' from the manifold registry and deletes config/{folder}/ from disk.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            deleted_ok, err = delete_manifold_entry(cdir, target, remove_files=True)
            if not deleted_ok:
                QMessageBox.warning(self, "Delete manifold", err)
                return
            if err:
                QMessageBox.information(self, "Delete manifold", err)
            fallback = load_last_manifold(cdir, manifold_labels(cdir))
            self.refresh_manifold_labels(fallback)

        def _on_active_manifold_preview_changed(self, manifold: str) -> None:
            m = (manifold or "").strip()
            if not m:
                return
            self.selected_manifold = m
            self._update_status_bar()
            self._refresh_start_page_status()

        def refresh_manifold_labels(self, select: Optional[str] = None) -> None:
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            labels = manifold_labels(cdir)
            self.manifold_page.set_manifold_items(labels, select)
            self.manual_setup_page.set_manifold_items(labels, select)
            if select:
                self.selected_manifold = select
            self._update_status_bar()
            self._refresh_start_page_status()

        def _on_manual_setup_back(self) -> None:
            self.stacked_widget.setCurrentIndex(0)

        def _on_manual_setup_continue(self) -> None:
            rid = self.manual_setup_page.get_rule_id()
            if not rid:
                return
            self.custom_rule_id = rid
            self.selected_manifold = self.manual_setup_page.get_manifold()
            self.operator_metadata = self.manual_setup_page.get_operator_metadata()
            self.manifold_page.set_operator_metadata(self.operator_metadata)
            self._go_live_or_prep(self.selected_manifold, 2)

        def _on_redo_camera_setup(self) -> None:
            self._force_setup = True

        def _on_prep_continue(self) -> None:
            m = (self.selected_manifold or "").strip()
            if not m:
                QMessageBox.warning(self, "Manifold", "Select a manifold before continuing to live inspection.")
                return
            if self.selected_mode == "custom" and not self.custom_rule_id:
                self.custom_rule_id = self.manual_setup_page.get_rule_id()
                if not self.custom_rule_id:
                    QMessageBox.warning(
                        self,
                        "Select inspection rule",
                        "Select an inspection rule on the Manual check page before opening live view.",
                    )
                    self.stacked_widget.setCurrentIndex(2)
                    return
            meta = self.operator_metadata or {}
            missing_meta = [
                lbl
                for key, lbl in (
                    ("prod_order_number", "Prod order number"),
                    ("operation_number", "Operation number"),
                    ("salary_code", "Salary code"),
                )
                if not str(meta.get(key) or "").strip()
            ]
            if missing_meta:
                QMessageBox.warning(
                    self,
                    "Required details",
                    f"Enter required field(s) before starting live inspection: {', '.join(missing_meta)}.",
                )
                self.stacked_widget.setCurrentIndex(self._prep_back_target)
                target_page = self.manual_setup_page if self._prep_back_target == 2 else self.manifold_page
                target_page.validate_operator_metadata(show_dialog=False)
                return
            if not self._port_map_ready():
                QMessageBox.warning(
                    self,
                    "Assign camera faces",
                    "Assign each USB camera to a face before opening the live view.",
                )
                return
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            try:
                from connectivity_rules_io import load_rules_file, roi_names_by_face, unknown_holes_vs_rois
                folder = manifold_folder_for_label(m, cdir)
                if not folder:
                    QMessageBox.warning(
                        self,
                        "Manifold not found",
                        f"Manifold '{m}' is not registered in config/manifolds_registry.json.",
                    )
                    return
                rules = load_rules_file(os.path.join(cdir, folder, "connectivity_rules.json"))
                if not rules:
                    QMessageBox.warning(
                        self,
                        "No hole connections",
                        f"Manifold '{m}' has 0 connectivity rules.\n\n"
                        "Click 'Edit connections…' to load an Excel/CSV sheet or add rules before starting live inspection.",
                    )
                    return
                rois = roi_names_by_face(cdir, folder)
                missing = unknown_holes_vs_rois(rules, rois)
                if missing:
                    lines = [f"  • Face {f}: {h}" for f, h in missing[:15]]
                    if len(missing) > 15:
                        lines.append(f"  … and {len(missing) - 15} more")
                    ans = QMessageBox.question(
                        self,
                        "Pre-flight ROI check",
                        f"{len(missing)} rule hole(s) do not have a placed ROI ellipse yet:\n\n"
                        + "\n".join(lines)
                        + "\n\nContinue to live inspection anyway?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    if ans != QMessageBox.StandardButton.Yes:
                        return
            except Exception:
                pass
            mark_setup_complete(cdir, True, m)
            self._force_setup = False
            self.mode_page.chk_redo_setup.setChecked(False)
            self._enter_live_dashboard(m)

        def _on_prep_back(self) -> None:
            self.stacked_widget.setCurrentIndex(self._prep_back_target)

        # ── Worker IPC & Handshake ──────────────

        def bind_worker_ipc(self, comm_queues: Dict[str, Any], snapshot_queue) -> None:
            self._comm_queues = comm_queues if comm_queues is not None else {}
            self._snapshot_queue = snapshot_queue

        def unbind_worker_ipc(self) -> None:
            self._comm_queues = {}
            self._snapshot_queue = None

        def _lock_live_bar(self, locked: bool) -> None:
            if locked:
                for b in (
                    self.btn_start,
                    self.btn_stop,
                    self.btn_pause,
                    self.btn_resume,
                    self.btn_override,
                    self.btn_start_screen,
                    self.btn_track_toggle,
                    self.btn_lock_ref,
                    self.btn_reset_track,
                ):
                    b.setEnabled(False)
                return
            self.btn_start_screen.setEnabled(True)
            for b in (self.btn_track_toggle, self.btn_lock_ref, self.btn_reset_track):
                b.setEnabled(True)
            if self._cameras_ready and not self.btn_stop.isEnabled():
                self.btn_start.setEnabled(True)

        def begin_camera_handshake(self, total: int) -> None:
            self._handshake_active = True
            self._cameras_ready = False
            self._failed_faces = []
            self._lock_live_bar(True)
            self._update_status_bar()
            if self._busy_overlay is not None:
                self._busy_overlay.show_message(
                    "Opening cameras",
                    f"Face A (1 of {max(total, 1)}) — Do not close this window.",
                    progress=0,
                    maximum=max(total, 1),
                )

        def report_camera_opening(self, face: str, index: int, total: int) -> None:
            if self._busy_overlay is not None:
                self._busy_overlay.show_message(
                    "Opening cameras",
                    f"Face {face} ({index} of {total}) — Do not close this window.",
                    progress=index,
                    maximum=max(total, 1),
                )

        def report_camera_result(self, face: str, ok: bool) -> None:
            if ok:
                return
            self._failed_faces.append(str(face).upper())
            if self._busy_overlay is not None:
                self._busy_overlay.show_message(
                    "Opening cameras",
                    f"Face {face} did not open. Continuing with remaining cameras.",
                )

        def finish_camera_handshake(self) -> None:
            self._handshake_active = False
            self._cameras_ready = True
            if self._busy_overlay is not None:
                self._busy_overlay.clear()
            self._lock_live_bar(False)
            self._update_status_bar()
            if self._guided_sequence:
                self.update_guided_step(self._current_step_index or 0)
            failed = ", ".join(self._failed_faces)
            if failed:
                QMessageBox.warning(
                    self,
                    "Some cameras did not open",
                    f"These faces did not open: {failed}.\n"
                    "The others stay live. Start is available for the faces that opened.",
                )

        def _inspection_is_running(self) -> bool:
            return self.btn_stop.isEnabled() and not self.btn_resume.isEnabled()

        def _require_cameras_closed(self, title: str) -> bool:
            if self._handshake_active:
                QMessageBox.information(
                    self, title, "Cameras are still opening. Wait, then use Start screen to close them."
                )
                return False
            if self._workers_live():
                QMessageBox.warning(
                    self,
                    title,
                    "Cameras are still open on the live view.\n"
                    "Use Start screen to close them, then open camera setup.",
                )
                return False
            return True

        def _workers_live(self) -> bool:
            return bool(self._comm_queues)

        # ── Calibration Dialog Launchers ────────

        def _on_assign_faces(self) -> None:
            if FaceAssignWizardDialog is None:
                QMessageBox.warning(self, "Assign faces", "Face assignment UI is unavailable.")
                return
            if self._roi_session_open:
                QMessageBox.information(self, "Assign faces", "Close the ROI editor first.")
                return
            if not self._require_cameras_closed("Assign camera faces"):
                return
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            dlg = FaceAssignWizardDialog(cdir, self.current_stylesheet(), self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.apply_resolved_cameras(self._all_camera_configs())
                self.prep_page.refresh_readiness(cdir, self.selected_manifold or "DALIA", self._all_camera_configs())
                self._refresh_start_page_status()

        def apply_resolved_cameras(self, cameras: List[Dict[str, Any]]) -> None:
            self._cameras_list = list(cameras)
            enabled_set = set()
            for c in cameras:
                face = str(c.get("face", "")).upper()
                if not face:
                    continue
                if c.get("usb_index") is not None:
                    self._face_to_index[face] = int(c["usb_index"])
                if c.get("enabled", True):
                    enabled_set.add(face)
            for face in "ABCDEF":
                cw = self.camera_widgets.get(f"CAM_{face}")
                if cw:
                    cw.set_usb_index(self._face_to_index.get(face), assigned=face in enabled_set)
            enabled = self.enabled_faces()
            if enabled:
                self.set_hero_camera(self._current_hero if self._current_hero in enabled else enabled[0])
            self._refresh_start_page_status()

        def _all_camera_configs(self) -> List[Dict[str, Any]]:
            if self.cameras_file and os.path.isfile(self.cameras_file):
                try:
                    with open(self.cameras_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    return list(data.get("cameras", []))
                except (json.JSONDecodeError, OSError):
                    pass
            return list(self._cameras_list)

        def _on_edit_hole_rois(self) -> None:
            self._on_edit_hole_rois_for_face(None)

        def _on_edit_hole_rois_for_face(self, initial_face: Optional[str]) -> None:
            if RoiEditorDialog is None:
                QMessageBox.warning(self, "Edit hole ROIs", "ROI editor is unavailable.")
                return
            if not self._require_cameras_closed("Edit hole ROIs"):
                return
            if not self._port_map_ready():
                QMessageBox.information(
                    self, "Place hole ROIs", "Assign camera faces first so each face has a USB camera."
                )
                return
            manifold = (self.selected_manifold or "").strip()
            if not manifold:
                QMessageBox.warning(self, "Edit hole ROIs", "Select a manifold first.")
                return
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            self._roi_session_open = True
            try:
                dlg = RoiEditorDialog(
                    manifold,
                    cdir,
                    self._all_camera_configs(),
                    None,
                    None,
                    self.current_stylesheet(),
                    self,
                    setup_mode=True,
                    initial_face=initial_face,
                )
                dlg.exec()
            finally:
                self._roi_session_open = False
                self.prep_page.refresh_readiness(cdir, manifold, self._all_camera_configs())
                self.manifold_page._refresh_recipe_panel()

        def _on_edit_hole_connections(self) -> None:
            if RuleEditorDialog is None:
                QMessageBox.warning(self, "Hole connections", "Hole connections UI is unavailable.")
                return
            manifold = (self.selected_manifold or "").strip()
            if not manifold:
                QMessageBox.warning(self, "Hole connections", "Select a manifold first.")
                return
            if self.btn_stop.isEnabled():
                QMessageBox.warning(self, "Hole connections", "Stop inspection before editing hole connections.")
                return
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            dlg = RuleEditorDialog(
                manifold,
                cdir,
                self.current_stylesheet(),
                inspection_running=self.btn_stop.isEnabled(),
                available_faces=set(self.enabled_faces()) or set("ABCDEF"),
                parent=self,
            )
            if dlg.exec() == QDialog.DialogCode.Accepted and getattr(dlg, "saved", False):
                self.manual_setup_page.reload_from_disk()
                self.prep_page.refresh_readiness(cdir, manifold, self._all_camera_configs())
                self.manifold_page._refresh_recipe_panel()
                self.sig_reload_rules.emit()

        def _enter_live_dashboard(self, manifold: str) -> None:
            self.selected_manifold = manifold
            self._update_header_badges()
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            save_last_manifold(cdir, manifold)
            self.stacked_widget.setCurrentIndex(4)
            self.header_status.show()
            self.btn_start.setEnabled(False)
            if self._busy_overlay is not None:
                self._busy_overlay.show_message(
                    "Preparing inspection",
                    f"Loading rules and camera mapping for {manifold}…",
                )
            QApplication.processEvents()
            self.sig_manifold_selected.emit(manifold)

        # ── Helpers & Camera Grid / Focus Layouts ─

        def _make_btn(self, text: str, obj_name: str, slot, enabled: bool = True) -> QPushButton:
            b = QPushButton(text)
            b.setObjectName(obj_name)
            b.setEnabled(enabled)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(slot)
            return b

        def _tick_clock(self) -> None:
            self.clock_lbl.setText(datetime.now().strftime("%H:%M:%S"))

        def _refresh_stage_button_icons(self) -> None:
            self.btn_track_toggle.setIcon(
                make_svg_icon("crosshair", "#4EA879" if self._tracking_enabled else "#9CA3AF", 12)
            )
            self.btn_lock_ref.setIcon(make_svg_icon("lock", "#D1D5DB", 12))
            self.btn_reset_track.setIcon(make_svg_icon("refresh", "#D1D5DB", 12))
            self.btn_idle_rail.setIcon(
                make_svg_icon("layers", "#6BA3CC" if self._idle_rail_visible else "#9CA3AF", 12)
            )
            self.btn_unpin_solo.setIcon(make_svg_icon("x", "#D1D5DB", 12))

        def set_camera_layout_mode(self, mode: str) -> None:
            m = "focus" if mode == "focus" else "grid"
            self._camera_layout_mode = m
            self._solo_face = None
            self.btn_cam_grid.setProperty("active", "true" if m == "grid" else "false")
            self.btn_cam_focus.setProperty("active", "true" if m == "focus" else "false")
            _repolish(self.btn_cam_grid)
            _repolish(self.btn_cam_focus)
            self.btn_idle_rail.setVisible(m == "focus")
            self._stage_sep.setVisible(m == "focus")
            self._laid_out_faces = None
            self._layout_cameras()

        def set_idle_rail_visible(self, visible: bool) -> None:
            self._idle_rail_visible = bool(visible)
            self.btn_idle_rail.setText("Idle: Rail" if self._idle_rail_visible else "Idle: Bar")
            self.btn_idle_rail.setProperty("railActive", "true" if self._idle_rail_visible else "false")
            _repolish(self.btn_idle_rail)
            self._refresh_stage_button_icons()
            self._laid_out_faces = None
            self._layout_cameras()

        def _on_toggle_idle_rail(self) -> None:
            self.set_idle_rail_visible(not self._idle_rail_visible)

        def toggle_solo_face(self, face: str) -> None:
            f = str(face or "").upper()
            if f not in "ABCDEF":
                return
            self._solo_face = None if self._solo_face == f else f
            self._laid_out_faces = None
            self._layout_cameras()

        def exit_solo_mode(self) -> None:
            if self._solo_face is None:
                return
            self._solo_face = None
            self._laid_out_faces = None
            self._layout_cameras()

        def _on_escape_shortcut(self) -> None:
            if self._solo_face is not None and self.stacked_widget.currentIndex() == 4:
                self.exit_solo_mode()

        def _refresh_idle_pill(self, face: str) -> None:
            f = str(face or "").upper()
            pill = self._idle_pills.get(f)
            if pill is None:
                return
            fps, det_count = self._face_health.get(f, (0.0, 0))
            is_active = f in self._active_step_faces
            has_laser = det_count > 0
            stray = has_laser and not is_active
            laser_ok = has_laser and is_active
            if stray:
                pill.setText(f"Face {f} · STRAY")
            elif laser_ok:
                pill.setText(f"Face {f} · LASER")
            elif fps > 0.0:
                pill.setText(f"Face {f} · {fps:.1f} fps")
            else:
                pill.setText(f"Face {f} · -- fps")
            pill.setProperty("strayLaser", "true" if stray else "false")
            pill.setProperty("laserDetected", "true" if laser_ok else "false")
            _repolish(pill)

        def _refresh_idle_pill_bar(self, hidden_faces: List[str], solo_mode: bool = False) -> None:
            if not hidden_faces:
                self.idle_pill_bar.hide()
                for pill in self._idle_pills.values():
                    pill.hide()
                return
            self._idle_pill_title.setText("Other faces:" if solo_mode else "Idle faces:")
            hidden_set = set(hidden_faces)
            for face in "ABCDEF":
                pill = self._idle_pills.get(face)
                if pill is None:
                    continue
                if face in hidden_set:
                    self._refresh_idle_pill(face)
                    pill.show()
                else:
                    pill.hide()
            self.idle_pill_bar.show()

        def enabled_faces(self) -> List[str]:
            source = self._cameras_list or self._all_camera_configs()
            enabled: List[str] = []
            for c in source:
                face = str(c.get("face", "")).upper()
                if face and c.get("enabled", True) and face not in enabled:
                    enabled.append(face)
            if not enabled:
                return ["A", "B", "C", "D", "E", "F"]
            order = "ABCDEF"
            enabled.sort(key=lambda f: order.index(f) if f in order else 99)
            return enabled

        def set_hero_camera(self, face_id: str) -> None:
            self._current_hero = face_id
            self._layout_cameras()

        def _layout_cameras(self) -> None:
            faces = ["A", "B", "C", "D", "E", "F"]
            active = [f for f in self._active_step_faces if f in faces]
            mode = self._camera_layout_mode
            solo = self._solo_face if self._solo_face in faces else None
            rail = bool(self._idle_rail_visible)
            signature = (mode, tuple(active), solo, rail)
            if signature == self._laid_out_faces:
                return

            while self.camera_grid.count():
                item = self.camera_grid.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.hide()
            for cw in self.camera_widgets.values():
                cw.hide()

            for r in range(6):
                self.camera_grid.setRowStretch(r, 0)
            for col in range(6):
                self.camera_grid.setColumnStretch(col, 0)

            if solo is not None:
                # Solo 1x1 Inspect mode: single pinned face takes full stage
                self.solo_banner_lbl.setText(
                    f"Pinned: Face {solo}  (Double-click tile or press Esc to return)"
                )
                self.solo_banner.show()
                self.camera_grid.setRowStretch(0, 1)
                self.camera_grid.setColumnStretch(0, 1)
                cw = self.camera_widgets.get(f"CAM_{solo}")
                if cw:
                    self.camera_grid.addWidget(cw, 0, 0, 1, 1)
                    cw.setVisible(True)
                other_faces = [f for f in faces if f != solo]
                self._refresh_idle_pill_bar(other_faces, solo_mode=True)
            elif mode == "focus" and active:
                self.solo_banner.hide()
                idle = [f for f in faces if f not in active]
                n_act = len(active)
                if rail:
                    self._refresh_idle_pill_bar([], solo_mode=False)
                    if n_act == 1:
                        # 1 active: 1x1 hero on top (stretch 3), 5 idle tiles evenly across bottom row (stretch 1)
                        self.camera_grid.setRowStretch(0, 3)
                        self.camera_grid.setRowStretch(1, 1)
                        for c_idx in range(5):
                            self.camera_grid.setColumnStretch(c_idx, 1)
                        hero_cw = self.camera_widgets.get(f"CAM_{active[0]}")
                        if hero_cw:
                            self.camera_grid.addWidget(hero_cw, 0, 0, 1, 5)
                            hero_cw.setVisible(True)
                        for idx, face in enumerate(idle):
                            cw = self.camera_widgets.get(f"CAM_{face}")
                            if cw:
                                self.camera_grid.addWidget(cw, 1, idx, 1, 1)
                                cw.setVisible(True)
                    elif n_act == 2:
                        # 2 active: left col (stretch 17) = 2 stacked, right col (stretch 10) = 4 idle stacked
                        self.camera_grid.setColumnStretch(0, 17)
                        self.camera_grid.setColumnStretch(1, 10)
                        for r in range(4):
                            self.camera_grid.setRowStretch(r, 1)
                        for idx, face in enumerate(active):
                            cw = self.camera_widgets.get(f"CAM_{face}")
                            if cw:
                                self.camera_grid.addWidget(cw, idx * 2, 0, 2, 1)
                                cw.setVisible(True)
                        for idx, face in enumerate(idle):
                            cw = self.camera_widgets.get(f"CAM_{face}")
                            if cw:
                                self.camera_grid.addWidget(cw, idx, 1, 1, 1)
                                cw.setVisible(True)
                    elif n_act == 3:
                        # 3 active: top 2x2 (rows 0-1, equal stretch 3; slot (1,1) empty matte), bottom row = 3 idle across 6 cols
                        self.camera_grid.setRowStretch(0, 3)
                        self.camera_grid.setRowStretch(1, 3)
                        self.camera_grid.setRowStretch(2, 1)
                        for c_idx in range(6):
                            self.camera_grid.setColumnStretch(c_idx, 1)
                        positions = [(0, 0, 1, 3), (0, 3, 1, 3), (1, 0, 1, 3)]
                        for face, (r, c, rs, cs) in zip(active, positions):
                            cw = self.camera_widgets.get(f"CAM_{face}")
                            if cw:
                                self.camera_grid.addWidget(cw, r, c, rs, cs)
                                cw.setVisible(True)
                        for idx, face in enumerate(idle):
                            cw = self.camera_widgets.get(f"CAM_{face}")
                            if cw:
                                self.camera_grid.addWidget(cw, 2, idx * 2, 1, 2)
                                cw.setVisible(True)
                    elif n_act == 4:
                        # 4 active: top 2x2 equal widths (rows 0-1, stretch 3), bottom row = 2 idle (row 2, stretch 1)
                        self.camera_grid.setRowStretch(0, 3)
                        self.camera_grid.setRowStretch(1, 3)
                        self.camera_grid.setRowStretch(2, 1)
                        self.camera_grid.setColumnStretch(0, 1)
                        self.camera_grid.setColumnStretch(1, 1)
                        for idx, face in enumerate(active):
                            cw = self.camera_widgets.get(f"CAM_{face}")
                            if cw:
                                r, c = divmod(idx, 2)
                                self.camera_grid.addWidget(cw, r, c, 1, 1)
                                cw.setVisible(True)
                        for idx, face in enumerate(idle):
                            cw = self.camera_widgets.get(f"CAM_{face}")
                            if cw:
                                self.camera_grid.addWidget(cw, 2, idx, 1, 1)
                                cw.setVisible(True)
                    else:
                        # 5-6 active: clean 2x3 equal grid (active faces first)
                        for col in range(2):
                            self.camera_grid.setColumnStretch(col, 1)
                        for row in range(3):
                            self.camera_grid.setRowStretch(row, 1)
                        ordered = active + idle
                        for idx, face in enumerate(ordered):
                            cw = self.camera_widgets.get(f"CAM_{face}")
                            if cw:
                                r, c = divmod(idx, 2)
                                self.camera_grid.addWidget(cw, r, c, 1, 1)
                                cw.setVisible(True)
                else:
                    # Compact 28px Idle Health Pill Bar mode: active cameras get 100% of stage
                    if n_act == 1:
                        self.camera_grid.setRowStretch(0, 1)
                        self.camera_grid.setColumnStretch(0, 1)
                        cw = self.camera_widgets.get(f"CAM_{active[0]}")
                        if cw:
                            self.camera_grid.addWidget(cw, 0, 0, 1, 1)
                            cw.setVisible(True)
                    elif n_act == 2:
                        # 1 col x 2 rows stacked landscape
                        self.camera_grid.setColumnStretch(0, 1)
                        self.camera_grid.setRowStretch(0, 1)
                        self.camera_grid.setRowStretch(1, 1)
                        for idx, face in enumerate(active):
                            cw = self.camera_widgets.get(f"CAM_{face}")
                            if cw:
                                self.camera_grid.addWidget(cw, idx, 0, 1, 1)
                                cw.setVisible(True)
                    elif n_act in (3, 4):
                        # 2x2 equal grid
                        for col in range(2):
                            self.camera_grid.setColumnStretch(col, 1)
                        for row in range(2):
                            self.camera_grid.setRowStretch(row, 1)
                        for idx, face in enumerate(active):
                            cw = self.camera_widgets.get(f"CAM_{face}")
                            if cw:
                                r, c = divmod(idx, 2)
                                self.camera_grid.addWidget(cw, r, c, 1, 1)
                                cw.setVisible(True)
                    else:
                        # 5-6 active: 2x3 equal grid
                        for col in range(2):
                            self.camera_grid.setColumnStretch(col, 1)
                        for row in range(3):
                            self.camera_grid.setRowStretch(row, 1)
                        for idx, face in enumerate(active):
                            cw = self.camera_widgets.get(f"CAM_{face}")
                            if cw:
                                r, c = divmod(idx, 2)
                                self.camera_grid.addWidget(cw, r, c, 1, 1)
                                cw.setVisible(True)
                    self._refresh_idle_pill_bar(idle, solo_mode=False)
            else:
                # Classic equal Grid 2x3 (2 cols x 3 rows, all 6 visible)
                self.solo_banner.hide()
                self._refresh_idle_pill_bar([], solo_mode=False)
                for col in range(2):
                    self.camera_grid.setColumnStretch(col, 1)
                for row in range(3):
                    self.camera_grid.setRowStretch(row, 1)
                for index, face in enumerate(faces):
                    cw = self.camera_widgets.get(f"CAM_{face}")
                    if not cw:
                        continue
                    row, col = divmod(index, 2)
                    self.camera_grid.addWidget(cw, row, col, 1, 1)
                    cw.setVisible(True)

            self._laid_out_faces = signature

        # ── Guided Sequence API ─────────────────

        def load_guided_sequence(self, sequence: List[Dict]) -> None:
            self._guided_sequence = sequence
            total = len(sequence)
            self.step_list.load_sequence(sequence)
            denom = max(total, 1)
            self.progress_bar.setRange(0, denom)
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat(f"%v / {denom} steps")
            if sequence:
                self._current_step_index = 0
                self.update_guided_step(0)
            else:
                self._current_step_index = 0
                self.instruction_panel.status_lbl.setText("No guided steps")
                self.instruction_panel.face_hole_lbl.setText(
                    "Check connectivity rules and camera availability, or use manual mode."
                )

        def enter_start_screen(self) -> None:
            self._inspection_running = False
            self.dismiss_manual_check()
            self._handshake_active = False
            self._cameras_ready = False
            self._roi_session_open = False
            self._solo_face = None
            self._active_step_faces = []
            self._tracking_enabled = True
            self.btn_track_toggle.setText("Track: On")
            self.btn_track_toggle.setProperty("active", "true")
            _repolish(self.btn_track_toggle)
            self._refresh_stage_button_icons()
            self._face_health = {f: (0.0, 0) for f in "ABCDEF"}
            for f, cw in ((f, self.camera_widgets.get(f"CAM_{f}")) for f in "ABCDEF"):
                if cw is not None:
                    cw.set_step_role("idle")
                    cw.set_target_label(None)
                    cw.update_stats(0.0, 0)
                    cw.update_tracking({"enabled": False, "state": "off"})
                self._refresh_idle_pill(f)
            self._laid_out_faces = None
            self._layout_cameras()
            self.unbind_worker_ipc()
            if self._busy_overlay is not None:
                self._busy_overlay.clear()
            self.header_status.hide()
            self.stacked_widget.setCurrentIndex(0)
            self.btn_start.setEnabled(False)
            self.btn_stop.setEnabled(False)
            self.btn_pause.setEnabled(False)
            self.btn_pause.show()
            self.btn_resume.setEnabled(False)
            self.btn_resume.hide()
            self.btn_override.setEnabled(False)
            self._header_pill_state = "stopped"
            self.state_lbl.setText("Stopped")
            self.header_status.setText("Stopped")
            self.header_status.setStyleSheet(_status_pill_qss("stopped"))
            self._refresh_start_page_status()

        def _on_return_to_start(self) -> None:
            if self._handshake_active:
                QMessageBox.information(self, "Start screen", "Wait until cameras have finished opening.")
                return
            if self._roi_session_open:
                QMessageBox.information(self, "Start screen", "Close the ROI editor first.")
                return
            if self._workers_live() or self.stacked_widget.currentIndex() == 4:
                box = QMessageBox(self)
                box.setWindowTitle("Close cameras")
                box.setText("Close all cameras and return to the start screen?")
                box.setInformativeText("USB cameras will be cleanly released before returning.")
                stay = box.addButton("Stay", QMessageBox.ButtonRole.RejectRole)
                close_btn = box.addButton("Close cameras", QMessageBox.ButtonRole.AcceptRole)
                box.setDefaultButton(stay)
                box.exec()
                if box.clickedButton() != close_btn:
                    return
            if self._busy_overlay is not None:
                self._busy_overlay.show_message(
                    "Closing cameras", "Releasing USB devices, then returning to the start screen."
                )
            self.sig_stop.emit()
            self.sig_return_to_setup.emit()

        def set_setup_event_loop(self, loop) -> None:
            self._setup_event_loop = loop

        def set_inspect_event_loop(self, loop) -> None:
            self._inspect_event_loop = loop

        def closeEvent(self, event: QCloseEvent) -> None:
            from PyQt6.QtCore import QEventLoop

            if self._handshake_active:
                box = QMessageBox(self)
                box.setWindowTitle("Cameras are still opening")
                box.setText("Cameras are still opening. Stop and quit?")
                box.setInformativeText("Closing now can leave USB cameras in a bad state.")
                stay = box.addButton("Stay", QMessageBox.ButtonRole.RejectRole)
                quit_btn = box.addButton("Stop and quit", QMessageBox.ButtonRole.AcceptRole)
                box.setDefaultButton(stay)
                box.exec()
                if box.clickedButton() != quit_btn:
                    event.ignore()
                    return
                self._handshake_active = False
                if self._busy_overlay is not None:
                    self._busy_overlay.clear()
            elif self._inspection_running:
                box = QMessageBox(self)
                box.setWindowTitle("Inspection in progress")
                box.setText("An inspection is currently running. Stop inspection and quit?")
                box.setInformativeText("Current step progress will end and all USB cameras will be closed.")
                stay = box.addButton("Continue inspection", QMessageBox.ButtonRole.RejectRole)
                quit_btn = box.addButton("Stop and quit", QMessageBox.ButtonRole.AcceptRole)
                box.setDefaultButton(stay)
                box.exec()
                if box.clickedButton() != quit_btn:
                    event.ignore()
                    return
                self._on_stop()

            self.shutdown_requested = True
            for loop in (getattr(self, "_setup_event_loop", None), getattr(self, "_inspect_event_loop", None)):
                if loop is not None and isinstance(loop, QEventLoop) and loop.isRunning():
                    QTimer.singleShot(0, loop.quit)
            super().closeEvent(event)

        def update_guided_step(self, step_index: int) -> None:
            if not self._guided_sequence:
                return
            total = len(self._guided_sequence)
            if 0 <= step_index < total:
                self._current_step_index = step_index
                self.step_list.set_active(step_index)
                step = self._guided_sequence[step_index]
                self.instruction_panel.show_step(
                    step,
                    total,
                    allow_manual_actions=bool(self._inspection_running and not self._paused),
                )
                self.progress_bar.setValue(step_index)
                # Prev only after step 1; Next is disabled while running (every step must be tested/overridden).
                self.instruction_panel.btn_prev_step.setEnabled(step_index > 0)
                self.instruction_panel.btn_next_step.setEnabled(
                    (not self._inspection_running) and step_index < total - 1
                )

                input_face = step.get("input_face")
                input_hole = step.get("input_hole", "")
                expected_outputs = step.get("expected_outputs", [])
                visible = set(self.enabled_faces())
                input_cameras = [f for f in parse_face_to_faces(str(input_face or "")) if f in visible]
                inputs_by_face: Dict[str, List[str]] = {}
                outputs_by_face: Dict[str, List[str]] = {}
                labels: Dict[str, List[str]] = {}
                if input_hole:
                    for face in input_cameras:
                        inputs_by_face.setdefault(face, []).append(input_hole)
                        labels.setdefault(face, []).append(f"Insert: {_clean_ui_hole(input_hole)}")
                for out in expected_outputs:
                    out_hole = out.get("hole_id", "")
                    if not out_hole:
                        continue
                    for face in parse_face_to_faces(str(out.get("face", ""))):
                        if face in visible:
                            outputs_by_face.setdefault(face, []).append(out_hole)
                            labels.setdefault(face, []).append(f"Expect: {_clean_ui_hole(out_hole)}")

                active_order: List[str] = []
                for f in list(inputs_by_face.keys()) + list(outputs_by_face.keys()):
                    if f not in active_order:
                        active_order.append(f)
                self._active_step_faces = active_order
                if self._camera_layout_mode == "focus":
                    self._layout_cameras()
                for f in "ABCDEF":
                    self._refresh_idle_pill(f)

                for face, cw in ((f, self.camera_widgets.get(f"CAM_{f}")) for f in "ABCDEF"):
                    if not cw:
                        continue
                    has_in = face in inputs_by_face
                    has_out = face in outputs_by_face
                    role = "both" if (has_in and has_out) else ("input" if has_in else ("output" if has_out else "idle"))
                    cw.set_step_role(role)
                    cw.set_target_label(None)
                for face, parts in labels.items():
                    cw = self.camera_widgets.get(f"CAM_{face}")
                    if not cw:
                        continue
                    role = (
                        "both"
                        if (face in inputs_by_face and face in outputs_by_face)
                        else ("input" if face in inputs_by_face else "output")
                    )
                    cw.set_target_label(" | ".join(parts), role=role)
                self._tell_workers_highlights(inputs_by_face, outputs_by_face)

        def present_manual_check(self) -> None:
            if not self._inspection_running or not self._guided_sequence:
                return
            step = self._guided_sequence[self._current_step_index]
            if str(step.get("execution") or "auto") != "manual":
                return
            self._manual_latched = False
            self.instruction_panel.reveal_manual_actions(True)

        def dismiss_manual_check(self) -> None:
            self.instruction_panel.reveal_manual_actions(False)
            if self._manual_dialog is not None:
                self._manual_dialog.hide()

        def _on_manual_choice(self, result: str) -> None:
            if self._paused or self._manual_latched or not self._inspection_running or not self._guided_sequence:
                return
            step = self._guided_sequence[self._current_step_index]
            if str(step.get("execution") or "auto") != "manual":
                return
            rule_id = str(step.get("rule_id") or "")
            if not rule_id or result not in {"PASS", "FAIL"}:
                return
            self._manual_latched = True
            self.dismiss_manual_check()
            self.sig_manual_result.emit(rule_id, result)

        def update_step_result(self, step_index: int, passed: bool) -> None:
            if step_index < 0 or not self._guided_sequence or step_index >= len(self._guided_sequence):
                return
            self._step_verdicts[step_index] = bool(passed)
            self.step_list.mark_result(step_index, passed)
            if passed:
                self.instruction_panel.set_pass()
            else:
                self.instruction_panel.set_fail()
            n_pass = sum(1 for v in self._step_verdicts.values() if v)
            n_fail = len(self._step_verdicts) - n_pass
            self.instruction_panel.set_counts(n_pass, n_fail)
            self.progress_bar.setValue(len(self._step_verdicts))

        def untested_count(self) -> int:
            total = len(self._guided_sequence or [])
            return max(0, total - len(self._step_verdicts))

        def update_monitoring_progress(self, pct: int) -> None:
            self.instruction_panel.set_monitoring(pct)

        def reset_monitoring_to_waiting(self, remaining_s: Optional[int] = None) -> None:
            self.instruction_panel.reset_monitoring_to_waiting(remaining_s)

        def update_frame(self, camera_id: str, frame: np.ndarray) -> None:
            w = self.camera_widgets.get(camera_id)
            if w:
                w.update_frame(frame)

        def update_health(self, camera_id: str, fps: float, det_count: int) -> None:
            w = self.camera_widgets.get(camera_id)
            if w is None and camera_id:
                w = self.camera_widgets.get(f"CAM_{str(camera_id).upper()}")
            if w:
                w.update_stats(fps, det_count)
                self._face_health[w.face] = (float(fps), int(det_count))
                self._refresh_idle_pill(w.face)

        def update_tracking(self, camera_id: str, tracking: Dict[str, Any]) -> None:
            w = self.camera_widgets.get(camera_id)
            if w is None and camera_id:
                w = self.camera_widgets.get(f"CAM_{str(camera_id).upper()}")
            if w:
                w.update_tracking(tracking)

        def update_result(self, result: Dict[str, Any]) -> None:
            self._session_records.append(dict(result))
            res = result.get("result", "")
            if res == "FAIL":
                self._header_pill_state = "fail"
                self.header_status.setText("Fail detected")
                self.header_status.setStyleSheet(_status_pill_qss("fail"))
            elif res == "PASS":
                self._header_pill_state = "running"
                self.header_status.setText("Running")
                self.header_status.setStyleSheet(_status_pill_qss("running"))

        def update_detected_state(self, detected: List[str]) -> None:
            self.instruction_panel.set_detected_outputs(detected)

        def update_monitoring(self, monitoring: List[Dict[str, Any]]) -> None:  # noqa: ARG002
            pass

        def set_rule_ids(self, rule_ids: list) -> None:
            self._rule_ids = rule_ids

        def show_inspection_summary(self, passed_count: int, failed_count: int) -> None:
            """Present completion summary dialog with Inspect Next Unit & Export options."""
            duration = (datetime.now().timestamp() - self._inspection_started_ts) if self._inspection_started_ts else 0.0
            untested = 0
            if self._guided_sequence:
                passed_count = sum(1 for v in self._step_verdicts.values() if v)
                failed_count = len(self._step_verdicts) - passed_count
                untested = self.untested_count()
            latest: Dict[str, Dict[str, Any]] = {}
            for rec in self._session_records:
                rid = str(rec.get("rule_id", ""))
                latest.pop(rid, None)
                latest[rid] = rec
            dlg = InspectionSummaryDialog(
                manifold=self.selected_manifold or "DALIA",
                metadata=self.operator_metadata,
                passed_count=passed_count,
                failed_count=failed_count,
                duration_s=duration,
                records=list(latest.values()),
                parent=self,
                untested_count=untested,
            )
            dlg.exec()
            if dlg.chosen_action == InspectionSummaryDialog.ACTION_NEXT_UNIT:
                if self._cameras_ready and not self._handshake_active:
                    self.sig_next_unit.emit()
                    self._on_start()
            elif dlg.chosen_action == InspectionSummaryDialog.ACTION_START_SCREEN:
                self._on_return_to_start()

        # ── Transport Handlers ──────────────────

        def _on_start(self) -> None:
            if not self._cameras_ready or self._handshake_active:
                QMessageBox.information(self, "Start", "Wait until cameras have finished opening.")
                return
            self._inspection_running = True
            self._paused = False
            self._step_verdicts.clear()
            self._inspection_started_ts = datetime.now().timestamp()
            self._session_records.clear()
            self.instruction_panel.reset_counters()
            if self._guided_sequence:
                self.step_list.load_sequence(self._guided_sequence)
                self.update_guided_step(0)
            self.sig_start.emit()
            self.btn_start.setEnabled(False)
            self.btn_stop.setEnabled(True)
            self.btn_pause.setEnabled(True)
            self.btn_pause.show()
            self.btn_resume.setEnabled(False)
            self.btn_resume.hide()
            self.btn_override.setEnabled(True)
            self._header_pill_state = "running"
            self.state_lbl.setText("Running")
            self.header_status.setText("Running")
            self.header_status.setStyleSheet(_status_pill_qss("running"))
            self._update_status_bar()

        def _on_toggle_voice(self) -> None:
            self._voice_enabled = not self._voice_enabled
            c = theme_tokens(self._theme)
            self.btn_voice.setText("Voice: On" if self._voice_enabled else "Voice: Off")
            self.btn_voice.setIcon(
                make_svg_icon("volume_on" if self._voice_enabled else "volume_off", c["ink"], 13)
            )
            self.sig_voice_toggled.emit(self._voice_enabled)

        def _send_worker_command(self, payload: Dict[str, Any]) -> None:
            sent_ids: Set[int] = set()
            for face in "ABCDEF":
                q = self._queue_for_face(face)
                if q is None or id(q) in sent_ids:
                    continue
                sent_ids.add(id(q))
                try:
                    q.put_nowait(dict(payload))
                except Exception:
                    pass

        def _on_toggle_tracking(self) -> None:
            self._tracking_enabled = not self._tracking_enabled
            self.btn_track_toggle.setText("Track: On" if self._tracking_enabled else "Track: Off")
            self.btn_track_toggle.setProperty("active", "true" if self._tracking_enabled else "false")
            _repolish(self.btn_track_toggle)
            self._refresh_stage_button_icons()
            self._send_worker_command({"action": "set_tracking", "enabled": self._tracking_enabled})

        def _on_lock_reference(self) -> None:
            box = QMessageBox(self)
            box.setWindowTitle("Lock tracking reference")
            box.setText("Re-lock the tracking reference to the current camera view?")
            box.setInformativeText(
                "Use this only when the manifold is correctly seated and no hand or laser is in view. "
                "The new reference applies to this session only; saved ROI references are not changed."
            )
            cancel_btn = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            lock_btn = box.addButton("Lock reference", QMessageBox.ButtonRole.AcceptRole)
            box.setDefaultButton(cancel_btn)
            box.exec()
            if box.clickedButton() != lock_btn:
                return
            self._send_worker_command({"action": "lock_reference", "persist": False})
            self.status_left.setText("Locking tracking reference (this session only)…")

        def on_lock_reference_ack(self, ack: Dict[str, Any]) -> None:
            face = str(ack.get("face", "?"))
            if ack.get("ok"):
                self.status_left.setText("Tracking reference locked (this session only)")
            elif ack.get("error") == "laser_active":
                self.status_left.setText(f"Lock Ref refused on Face {face}: laser or hand in view")
            else:
                self.status_left.setText(
                    f"Lock Ref failed on Face {face}: {ack.get('error') or 'unknown error'}"
                )

        def _on_reset_tracking(self) -> None:
            self._send_worker_command({"action": "reset_offset"})
            self.status_left.setText("Tracking offset reset to 0 px")

        def _tell_workers_highlights(
            self, inputs_by_face: Dict[str, List[str]], outputs_by_face: Dict[str, List[str]]
        ) -> None:
            for face in "ABCDEF":
                q = self._queue_for_face(face)
                if q is None:
                    continue
                try:
                    q.put_nowait({
                        "action": "set_highlights",
                        "input_holes": list(inputs_by_face.get(face) or []),
                        "output_holes": list(outputs_by_face.get(face) or []),
                    })
                except Exception:
                    pass

        def _queue_for_face(self, face: str):
            queues = self._comm_queues or {}
            key = str(face).upper()
            if key in queues:
                return queues[key]
            cam_key = f"CAM_{key}"
            if cam_key in queues:
                return queues[cam_key]
            for name, q in queues.items():
                norm = str(name).upper()
                if norm == key or norm == cam_key:
                    return q
            return None

        def _clear_hole_highlights(self) -> None:
            self._active_step_faces = []
            for f in "ABCDEF":
                cw = self.camera_widgets.get(f"CAM_{f}")
                if cw is not None:
                    cw.set_step_role("idle")
                    cw.set_target_label(None)
                self._refresh_idle_pill(f)
            if self._camera_layout_mode == "focus":
                self._layout_cameras()
            self._tell_workers_highlights({}, {})

        def _on_stop_clicked(self) -> None:
            if self._inspection_running:
                done = len(self._step_verdicts)
                total = len(self._guided_sequence or [])
                ans = QMessageBox.question(
                    self,
                    "Stop inspection",
                    f"Stop the active inspection ({done} of {total} step(s) completed)?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if ans != QMessageBox.StandardButton.Yes:
                    return
            self._on_stop()

        def _on_stop(self) -> None:
            self._inspection_running = False
            self._paused = False
            self.dismiss_manual_check()
            self._clear_hole_highlights()
            self.sig_stop.emit()
            if self._guided_sequence:
                self.instruction_panel.btn_next_step.setEnabled(
                    self._current_step_index < len(self._guided_sequence) - 1
                )
            self.btn_start.setEnabled(self._cameras_ready)
            self.btn_stop.setEnabled(False)
            self.btn_pause.setEnabled(False)
            self.btn_pause.show()
            self.btn_resume.setEnabled(False)
            self.btn_resume.hide()
            self.btn_override.setEnabled(False)
            self._header_pill_state = "stopped"
            self.state_lbl.setText("Stopped")
            self.header_status.setText("Stopped")
            self.header_status.setStyleSheet(_status_pill_qss("stopped"))
            self._update_status_bar()

        def on_sequence_complete(self) -> None:
            """Transition dashboard chrome cleanly when all guided steps finish."""
            self._inspection_running = False
            self._paused = False
            self.dismiss_manual_check()
            self._clear_hole_highlights()
            if self._guided_sequence:
                self.instruction_panel.btn_next_step.setEnabled(
                    self._current_step_index < len(self._guided_sequence) - 1
                )
            self.btn_start.setEnabled(self._cameras_ready)
            self.btn_stop.setEnabled(False)
            self.btn_pause.setEnabled(False)
            self.btn_pause.show()
            self.btn_resume.setEnabled(False)
            self.btn_resume.hide()
            self.btn_override.setEnabled(False)
            has_issues = any(not v for v in self._step_verdicts.values()) or self.untested_count() > 0
            self._header_pill_state = "fail" if has_issues else "complete"
            self.state_lbl.setText("Complete")
            self.header_status.setText("Complete — check failures" if has_issues else "Complete")
            self.header_status.setStyleSheet(_status_pill_qss("fail" if has_issues else "running"))
            self._update_status_bar()

        def _on_pause(self) -> None:
            self._paused = True
            self.instruction_panel.reveal_manual_actions(False)
            if self.instruction_panel._visual_state == "monitoring":
                self.instruction_panel.reset_monitoring_to_waiting()
            self.sig_pause.emit()
            self.btn_pause.setEnabled(False)
            self.btn_pause.hide()
            self.btn_resume.setEnabled(True)
            self.btn_resume.show()
            self.btn_override.setEnabled(False)
            self._header_pill_state = "paused"
            self.state_lbl.setText("Paused")
            self.header_status.setText("Paused")
            self.header_status.setStyleSheet(_status_pill_qss("paused"))
            self._update_status_bar()

        def _on_resume(self) -> None:
            self._paused = False
            if self._guided_sequence and 0 <= self._current_step_index < len(self._guided_sequence):
                cur_step = self._guided_sequence[self._current_step_index]
                if str(cur_step.get("execution") or "auto") == "manual" and not self._manual_latched:
                    self.instruction_panel.reveal_manual_actions(True)
            self.sig_resume.emit()
            self.btn_pause.setEnabled(True)
            self.btn_pause.show()
            self.btn_resume.setEnabled(False)
            self.btn_resume.hide()
            self.btn_override.setEnabled(True)
            self._header_pill_state = "running"
            self.state_lbl.setText("Running")
            self.header_status.setText("Running")
            self.header_status.setStyleSheet(_status_pill_qss("running"))
            self._update_status_bar()

        def _on_override(self) -> None:
            if not self._rule_ids or self._paused:
                return
            active_rid = None
            if self._guided_sequence and 0 <= self._current_step_index < len(self._guided_sequence):
                active_rid = str(self._guided_sequence[self._current_step_index].get("rule_id") or "")
            dlg = OverrideDialog(self._rule_ids, self, active_rule_id=active_rid)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                rule_id, result = dlg.get_selection()
                self.sig_override.emit(rule_id, result, dlg.get_reason())

        def run_face_assign_wizard(self, required: bool = False) -> bool:
            if FaceAssignWizardDialog is None:
                if required:
                    QMessageBox.warning(self, "Camera faces not assigned", "Assign camera faces could not open.")
                return False
            cdir = self.config_dir or os.path.join(self.project_root, "config")
            try:
                dlg = FaceAssignWizardDialog(cdir, self.current_stylesheet(), self)
                saved = dlg.exec() == QDialog.DialogCode.Accepted
            except Exception as exc:
                QMessageBox.critical(self, "Assign camera faces", f"Could not open Assign camera faces.\n\n{exc}")
                return False
            if saved:
                self.apply_resolved_cameras(self._all_camera_configs())
            elif required:
                QMessageBox.warning(
                    self,
                    "Camera faces not assigned",
                    "Assign camera faces on the camera setup page before opening live cameras.",
                )
            return saved


# ──────────────────────────────────────────────
# OpenCV fallback (headless / no PyQt6)
# ──────────────────────────────────────────────

class OpenCVDashboard:
    """Minimal OpenCV-based display when PyQt6 is unavailable."""

    def __init__(self, total_rules: int = 0, cameras=None):
        self._frames: Dict[str, Any] = {}
        self._pass = 0
        self._fail = 0

    def update_frame(self, camera_id: str, frame):
        self._frames[camera_id] = frame

    def update_health(self, camera_id: str, fps: float, det_count: int):
        pass

    def update_tracking(self, camera_id: str, tracking: Dict[str, Any]):
        pass

    def update_result(self, result: Dict[str, Any]):
        res = result.get("result", "")
        if res == "PASS":
            self._pass += 1
        elif res == "FAIL":
            self._fail += 1
        print(f"[Dashboard] {res}  PASS:{self._pass}  FAIL:{self._fail}")

    def update_detected_state(self, detected):
        pass

    def update_monitoring(self, monitoring):
        pass

    def load_guided_sequence(self, sequence):
        pass

    def update_guided_step(self, index):
        pass

    def update_step_result(self, index, passed):
        pass

    def update_monitoring_progress(self, pct):
        pass

    def reset_monitoring_to_waiting(self, remaining_s=None):
        pass

    def set_rule_ids(self, rule_ids):
        pass

    def show(self):
        import cv2
        for cid, frame in self._frames.items():
            cv2.imshow(cid, frame)
        return cv2.waitKey(1) & 0xFF

    def close(self):
        import cv2
        cv2.destroyAllWindows()


# ──────────────────────────────────────────────
# Factory
# ──────────────────────────────────────────────

if HAS_PYQT6:
    def _quiet_qt_message(_mode, _context, message) -> None:
        text = str(message)
        if "Point size <= 0" in text:
            return
        sys.stderr.write(text + "\n")

    class InspectionApplication(QApplication):
        """Keeps one failed click or paint from closing the inspection window."""

        def __init__(self, argv):
            super().__init__(argv)
            self._handling_error = False

        def notify(self, receiver, event):
            try:
                return super().notify(receiver, event)
            except Exception as exc:
                if self._handling_error:
                    return False
                self._handling_error = True
                try:
                    QMessageBox.critical(
                        None,
                        "Something went wrong",
                        "That action did not finish. Cameras were left as they were.\n\n"
                        f"{type(exc).__name__}: {exc}",
                    )
                finally:
                    self._handling_error = False
                return False


def create_dashboard(
    total_rules: int = 0,
    force_cv: bool = False,
    cameras=None,
    config_dir: Optional[str] = None,
    project_root: Optional[str] = None,
    cameras_file: Optional[str] = None,
):
    """Returns (dashboard, qt_app_or_None)."""
    if HAS_PYQT6 and not force_cv:
        qInstallMessageHandler(_quiet_qt_message)
        app = QApplication.instance() or InspectionApplication(sys.argv)
        font = QFont("Segoe UI", 10)
        font.setStyleHint(QFont.StyleHint.SansSerif)
        app.setFont(font)
        win = DashboardWindow(
            total_rules=total_rules,
            cameras=cameras,
            config_dir=config_dir,
            project_root=project_root,
            cameras_file=cameras_file,
        )
        win.show()
        return win, app
    return OpenCVDashboard(total_rules=total_rules, cameras=cameras), None
