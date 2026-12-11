"""In-app freeze-and-drag hole ROI editor (High-contrast Light/Dark PyQt6 workstation dialog).

Setup (start screen): opens one USB camera at the capture-profile size, freezes
a frame, then releases. Live workers must not be running.

Live session: snapshot from the worker that already owns the device. Never a
second VideoCapture while workers are alive.
"""
from __future__ import annotations

import json
import math
import os
import queue
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from PyQt6.QtCore import Qt, QPoint, QPointF, QRect, QRectF, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QWheelEvent,
)
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from capture_profile import load_capture_profile
from config_loader import (
    face_ref_image_basename,
    face_roi_basename,
    hole_ids_for_face,
    load_rules,
    manifold_data_subdirectory,
    manifold_folder_for_label,
)
from session_overlay import SessionBusyOverlay
from ui_theme import build_stylesheet, get_theme, make_svg_icon, theme_tokens

SNAPSHOT_TIMEOUT_S = 5.0
APPLY_TIMEOUT_S = 3.0
FACE_ORDER = "ABCDEF"
DEFAULT_AXIS = 40.0
DEFAULT_PLACE_RADIUS = 20.0
PLACE_RADIUS_MIN = 14.0
PLACE_RADIUS_MAX = 26.0
MIN_AXIS = 5.0
AXIS_STEP = 2.0
ROTATE_STEP = 5.0
MAX_INTEGER_SCALE = 3
MIN_ZOOM = 1.0
MAX_ZOOM = 8.0
ZOOM_STEP = 1.2
LABEL_MODES = ("clean", "numbers", "all")

# Calm industrial CAD overlay palette (Option A: technical silver + muted Godrej Plum)
CANVAS_BG = QColor("#181A1F")
HALO_DARK = QColor(14, 16, 20, 215)
ROI_IDLE_STROKE = QColor("#CBD5E1")       # Cool technical silver on dark metal
ROI_HOVER_STROKE = QColor("#F8FAFC")      # Crisp white hover emphasis
ROI_SEL_STROKE = QColor("#C86B9D")        # Muted Godrej Plum selected
ROI_SEL_FILL = QColor(200, 107, 157, 26)  # Faint interior highlight
ROI_GHOST_STROKE = QColor("#E2E8F0")      # Crisp ivory-white dashed placement reticle
PILL_IDLE_BG = QColor(24, 26, 31, 215)
PILL_IDLE_TEXT = QColor("#E2E8F0")
PILL_HOVER_BG = QColor(30, 34, 42, 235)   # Neutral graphite hover pill
PILL_HOVER_BORDER = QColor("#CBD5E1")
PILL_HOVER_TEXT = QColor("#FFFFFF")
PILL_SEL_BG = QColor(122, 31, 87, 238)    # Restrained Godrej Plum pill
PILL_SEL_BORDER = QColor("#B884A3")
PILL_SEL_TEXT = QColor("#FFFFFF")
HUD_BG = QColor(24, 26, 31, 232)
HUD_BORDER = QColor("#434752")
HUD_TEXT = QColor("#ECEEF2")
LEADER_LINE_COLOR = QColor(148, 163, 184, 155)
LEADER_SEL_COLOR = QColor(212, 157, 190, 210)
LEADER_HOVER_COLOR = QColor(203, 213, 225, 200)


def grab_setup_snapshot(usb_index: int, config_dir: str, process_events=None):
    """
    Open one camera, grab a warmed frame at the locked capture size, release.

    Same MJPG / width / height as live workers so saved ellipses match detection.
    """
    import cv2

    profile = load_capture_profile(config_dir)
    width = int(profile.get("width") or 1280)
    height = int(profile.get("height") or 800)
    fps = float(profile.get("fps") or 5)
    if sys.platform == "win32":
        backend = cv2.CAP_DSHOW
    elif sys.platform == "darwin":
        backend = cv2.CAP_AVFOUNDATION
    else:
        backend = cv2.CAP_ANY
    cap = None
    frame = None
    prev_log = None
    try:
        prev_log = cv2.utils.logging.getLogLevel()
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
    except Exception:
        prev_log = None
    try:
        cap = cv2.VideoCapture(int(usb_index), backend)
        if cap is None or not cap.isOpened():
            return None
        if sys.platform == "win32":
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            cap.set(cv2.CAP_PROP_FPS, fps)
        for i in range(20):
            if process_events is not None:
                process_events()
            ok, im = cap.read()
            if ok and im is not None and getattr(im, "size", 0) > 0:
                frame = im
            elif i == 0:
                time.sleep(0.4)
            else:
                time.sleep(0.05)
        return None if frame is None else frame.copy()
    except Exception:
        return None
    finally:
        if cap is not None:
            cap.release()
        if prev_log is not None:
            try:
                cv2.utils.logging.setLogLevel(prev_log)
            except Exception:
                pass
        time.sleep(0.3)


def _bgr_to_qimage(frame: np.ndarray) -> QImage:
    h, w = frame.shape[:2]
    rgb = np.ascontiguousarray(frame[..., ::-1])
    return QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


def _load_circles(path: str) -> Tuple[List[Dict[str, Any]], Optional[int], Optional[int]]:
    if not os.path.isfile(path):
        return [], None, None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return [], None, None
    calib_w = data.get("calib_width")
    calib_h = data.get("calib_height")
    ellipses: List[Dict[str, Any]] = []
    for i, c in enumerate(data.get("circles") or []):
        if isinstance(c, list) and len(c) >= 3:
            cx, cy, r = c[0], c[1], c[2]
            ellipses.append({"name": f"H{i+1}", "cx": float(cx), "cy": float(cy), "w": float(r), "h": float(r), "angle": 0.0})
        elif isinstance(c, dict) and "coords" in c:
            coords = c.get("coords") or [0, 0, 8]
            cx, cy, r = coords[0], coords[1], coords[2] if len(coords) > 2 else 8
            ellipses.append({
                "name": str(c.get("name") or f"H{i+1}"),
                "cx": float(cx),
                "cy": float(cy),
                "w": float(c.get("w", r)),
                "h": float(c.get("h", r)),
                "angle": float(c.get("angle", 0)),
            })
    return ellipses, (int(calib_w) if calib_w else None), (int(calib_h) if calib_h else None)


def _save_circles(
    path: str,
    ellipses: List[Dict[str, Any]],
    width: int,
    height: int,
    ref_image: Optional[str] = None,
) -> None:
    circles = []
    for e in ellipses:
        radius = int(round((float(e["w"]) + float(e["h"])) / 2.0))
        circles.append({
            "name": e["name"],
            "coords": [int(round(e["cx"])), int(round(e["cy"])), max(1, radius)],
            "w": int(round(e["w"])),
            "h": int(round(e["h"])),
            "angle": int(round(e["angle"])),
        })
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    payload: Dict[str, Any] = {
        "calib_width": int(width),
        "calib_height": int(height),
        "circles": circles,
    }
    if ref_image:
        payload["ref_image"] = str(ref_image)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
        f.write("\n")


def _median_placement_radius(ellipses: List[Dict[str, Any]]) -> float:
    """Smart default placement radius: median of existing ROI radii clamped to [14, 26], fallback 20."""
    radii: List[float] = []
    for e in ellipses:
        try:
            r = (float(e["w"]) + float(e["h"])) / 2.0
            if r > 0:
                radii.append(r)
        except (KeyError, TypeError, ValueError):
            continue
    if not radii:
        return DEFAULT_PLACE_RADIUS
    radii.sort()
    n = len(radii)
    med = radii[n // 2] if (n % 2 == 1) else 0.5 * (radii[n // 2 - 1] + radii[n // 2])
    return max(PLACE_RADIUS_MIN, min(PLACE_RADIUS_MAX, float(med)))


def _clamp_pill_to_bounds(x: int, y: int, w: int, h: int, bounds: QRect) -> Tuple[QRect, bool]:
    min_x = bounds.left() + 2
    max_x = max(min_x, bounds.right() - w - 2)
    min_y = bounds.top() + 2
    max_y = max(min_y, bounds.bottom() - h - 2)
    cx = max(min_x, min(x, max_x))
    cy = max(min_y, min(y, max_y))
    clamped = (cx != x) or (cy != y)
    return QRect(cx, cy, w, h), clamped


def _place_non_overlapping_pill(
    center: QPoint,
    rx: float,
    ry: float,
    pill_w: int,
    pill_h: int,
    bounds: QRect,
    placed_rects: List[QRect],
    roi_center_rects: List[QRect],
    self_idx: int = -1,
) -> Tuple[Optional[QRect], bool]:
    """Greedy collision-avoidance placer testing 8 radial slots + outer rings.

    Returns ``(pill_rect, displaced)`` where ``pill_rect`` is guaranteed not to
    overlap any rect in ``placed_rects``. ``displaced`` is True whenever the pill
    was moved off its default above-ROI slot so the caller can draw a leader line.
    """
    if bounds.width() < pill_w + 4 or bounds.height() < pill_h + 4:
        return None, False

    cx, cy = center.x(), center.y()
    irx = int(round(rx))
    iry = int(round(ry))
    drx = int(round(rx * 0.72))
    dry = int(round(ry * 0.72))
    gap = 6

    # Candidate list: (raw_x, raw_y, slot_idx, ring_idx)
    candidates: List[Tuple[int, int, int, int]] = [
        (cx - pill_w // 2, cy - iry - gap - pill_h, 0, 0),            # 0: above
        (cx - pill_w // 2, cy + iry + gap, 1, 0),                     # 1: below
        (cx + irx + gap, cy - pill_h // 2, 2, 0),                     # 2: right
        (cx - irx - gap - pill_w, cy - pill_h // 2, 3, 0),            # 3: left
        (cx + drx + gap, cy - dry - gap - pill_h, 4, 0),              # 4: top-right
        (cx - drx - gap - pill_w, cy - dry - gap - pill_h, 5, 0),     # 5: top-left
        (cx + drx + gap, cy + dry + gap, 6, 0),                       # 6: bottom-right
        (cx - drx - gap - pill_w, cy + dry + gap, 7, 0),              # 7: bottom-left
    ]

    ring_angles_deg = (
        -90.0, 90.0, 0.0, 180.0,
        -45.0, -135.0, 45.0, 135.0,
        -22.5, -157.5, 22.5, 157.5,
        -67.5, -112.5, 67.5, 112.5,
    )
    outer_offsets = (22, 44, 68, 96, 128, 164, 204, 248)
    for r_idx, extra in enumerate(outer_offsets, start=1):
        rad_x = rx + extra + pill_w * 0.5 + gap
        rad_y = ry + extra + pill_h * 0.5 + gap
        for s_idx, deg in enumerate(ring_angles_deg):
            ang = math.radians(deg)
            px = int(round(cx + math.cos(ang) * rad_x - pill_w * 0.5))
            py = int(round(cy + math.sin(ang) * rad_y - pill_h * 0.5))
            candidates.append((px, py, s_idx, r_idx))

    def hits_placed(cand: QRect) -> bool:
        padded = cand.adjusted(-2, -2, 2, 2)
        return any(padded.intersects(r) for r in placed_rects)

    def hits_other_roi(cand: QRect) -> bool:
        for idx, r in enumerate(roi_center_rects):
            if idx == self_idx:
                continue
            if cand.intersects(r):
                return True
        return False

    first_pill_free: Optional[Tuple[QRect, bool]] = None
    seen_coords = set()

    for raw_x, raw_y, slot_idx, ring_idx in candidates:
        rect, clamped = _clamp_pill_to_bounds(raw_x, raw_y, pill_w, pill_h, bounds)
        key = (rect.x(), rect.y())
        if key in seen_coords:
            continue
        seen_coords.add(key)
        if hits_placed(rect):
            continue
        displaced = (ring_idx > 0) or (slot_idx != 0) or clamped
        if not hits_other_roi(rect):
            return rect, displaced
        if first_pill_free is None:
            first_pill_free = (rect, displaced)

    if first_pill_free is not None:
        return first_pill_free

    # Final fallback: coarse grid search around bounds sorted by distance to center
    step_x = max(16, pill_w // 2)
    step_y = max(12, pill_h + 2)
    grid_pts: List[Tuple[float, int, int]] = []
    for gy in range(bounds.top() + 2, bounds.bottom() - pill_h - 1, step_y):
        for gx in range(bounds.left() + 2, bounds.right() - pill_w - 1, step_x):
            dx = (gx + pill_w * 0.5) - cx
            dy = (gy + pill_h * 0.5) - cy
            grid_pts.append((dx * dx + dy * dy, gx, gy))
    grid_pts.sort(key=lambda t: t[0])
    for _, gx, gy in grid_pts:
        rect = QRect(gx, gy, pill_w, pill_h)
        if not hits_placed(rect):
            return rect, True

    return None, False


def _inside_ellipse(e: Dict[str, Any], x: float, y: float, pad: float = 1.2) -> bool:
    dx = x - float(e["cx"])
    dy = y - float(e["cy"])
    ang = math.radians(-float(e.get("angle", 0)))
    rx = dx * math.cos(ang) - dy * math.sin(ang)
    ry = dx * math.sin(ang) + dy * math.cos(ang)
    w = max(1.0, float(e["w"]))
    h = max(1.0, float(e["h"]))
    return (rx / w) ** 2 + (ry / h) ** 2 <= pad


class RoiCanvas(QWidget):
    """Freeze canvas: cursor-centric zoom/pan, 3-mode labels, placement lightbox, raw metal peek."""

    edited = pyqtSignal()
    geometry_modified = pyqtSignal()
    holes_changed = pyqtSignal()
    recapture_requested = pyqtSignal()
    add_at_cursor = pyqtSignal(float, float)
    copy_requested = pyqtSignal()
    label_mode_changed = pyqtSignal(str)
    view_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(640, 480)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._image: Optional[QImage] = None
        self._img_w = 1
        self._img_h = 1
        self.ellipses: List[Dict[str, Any]] = []
        self.selected = -1
        self.hovered: int = -1
        self.label_mode: str = "clean"
        self.hole_numbers: Dict[str, int] = {}
        self._drag = None
        self._grab = (0.0, 0.0)
        self.place_name: Optional[str] = None
        self.busy = False
        self.cursor_xy: Tuple[float, float] = (0.0, 0.0)
        self._cursor_in_image = False
        self._zoom: float = MIN_ZOOM
        self._pan: Tuple[float, float] = (0.0, 0.0)
        self._panning: bool = False
        self._pan_start: QPoint = QPoint()
        self._pan_origin: Tuple[float, float] = (0.0, 0.0)
        self._peek_raw: bool = False
        self._last_placed_pills: List[QRect] = []

    def set_frame(self, frame: np.ndarray) -> None:
        old_size = (self._img_w, self._img_h)
        self._img_h, self._img_w = frame.shape[:2]
        self._image = _bgr_to_qimage(frame)
        self.cursor_xy = (self._img_w / 2.0, self._img_h / 2.0)
        if (self._img_w, self._img_h) != old_size:
            self._pan = self._clamp_pan(self._pan[0], self._pan[1])
        self.update()

    def set_label_mode(self, mode: str) -> None:
        m = str(mode or "clean").strip().lower()
        if m not in LABEL_MODES:
            m = "clean"
        if m == self.label_mode:
            return
        self.label_mode = m
        self.label_mode_changed.emit(m)
        self.update()

    def cycle_label_mode(self) -> str:
        try:
            idx = LABEL_MODES.index(self.label_mode)
        except ValueError:
            idx = 0
        nxt = LABEL_MODES[(idx + 1) % len(LABEL_MODES)]
        self.set_label_mode(nxt)
        return nxt

    def default_placement_radius(self) -> float:
        return _median_placement_radius(self.ellipses)

    def _fit_scale(self) -> float:
        wr = max(self.width(), 1)
        hr = max(self.height(), 1)
        sx = wr / float(max(self._img_w, 1))
        sy = hr / float(max(self._img_h, 1))
        return min(sx, sy)

    def _effective_scale(self) -> float:
        return self._fit_scale() * float(self._zoom)

    def _clamp_pan(self, pan_x: float, pan_y: float) -> Tuple[float, float]:
        if self._zoom <= MIN_ZOOM + 1e-9 or self._image is None:
            return 0.0, 0.0
        scale = self._effective_scale()
        dw = self._img_w * scale
        dh = self._img_h * scale
        max_px = max(0.0, (dw - float(self.width())) / 2.0)
        max_py = max(0.0, (dh - float(self.height())) / 2.0)
        cx = max(-max_px, min(max_px, float(pan_x)))
        cy = max(-max_py, min(max_py, float(pan_y)))
        return cx, cy

    def _dest_rect_f(self) -> QRectF:
        if self._image is None:
            return QRectF()
        scale = self._effective_scale()
        dw = max(1.0, float(self._img_w) * scale)
        dh = max(1.0, float(self._img_h) * scale)
        if self._zoom <= MIN_ZOOM + 1e-9:
            dw_i = max(1, int(round(dw)))
            dh_i = max(1, int(round(dh)))
            return QRectF(
                float((self.width() - dw_i) // 2),
                float((self.height() - dh_i) // 2),
                float(dw_i),
                float(dh_i),
            )
        base_x = (float(self.width()) - dw) / 2.0
        base_y = (float(self.height()) - dh) / 2.0
        px, py = self._clamp_pan(self._pan[0], self._pan[1])
        return QRectF(base_x + px, base_y + py, dw, dh)

    def _dest_rect(self) -> QRect:
        rf = self._dest_rect_f()
        if not rf.isValid():
            return QRect()
        return QRect(
            int(round(rf.x())),
            int(round(rf.y())),
            max(1, int(round(rf.width()))),
            max(1, int(round(rf.height()))),
        )

    def _to_image(self, pos: QPoint | QPointF) -> Optional[Tuple[float, float]]:
        rf = self._dest_rect_f()
        scale = self._effective_scale()
        if rf.width() <= 0 or rf.height() <= 0 or scale <= 0:
            return None
        px = float(pos.x())
        py = float(pos.y())
        if not rf.contains(QPointF(px, py)):
            return None
        x = (px - rf.x()) / float(scale)
        y = (py - rf.y()) / float(scale)
        if x < 0.0 or y < 0.0 or x >= self._img_w or y >= self._img_h:
            return None
        return x, y

    def _clamp_xy(self, x: float, y: float) -> Tuple[float, float]:
        cx = max(0.0, min(float(max(self._img_w - 1, 0)), float(x)))
        cy = max(0.0, min(float(max(self._img_h - 1, 0)), float(y)))
        return cx, cy

    def reset_view(self) -> None:
        self._zoom = MIN_ZOOM
        self._pan = (0.0, 0.0)
        self._panning = False
        self.view_changed.emit()
        self.update()

    def zoom_by(self, factor: float, anchor_pos: Optional[QPoint | QPointF] = None) -> None:
        if self._image is None or factor <= 0:
            return
        old_rf = self._dest_rect_f()
        old_scale = self._effective_scale()
        if old_scale <= 0:
            return
        if anchor_pos is None:
            ax = float(self.width()) / 2.0
            ay = float(self.height()) / 2.0
        else:
            ax = float(anchor_pos.x())
            ay = float(anchor_pos.y())

        img_x = (ax - old_rf.x()) / old_scale
        img_y = (ay - old_rf.y()) / old_scale

        new_zoom = max(MIN_ZOOM, min(MAX_ZOOM, float(self._zoom) * float(factor)))
        if new_zoom <= MIN_ZOOM + 1e-9:
            self._zoom = MIN_ZOOM
            self._pan = (0.0, 0.0)
        else:
            self._zoom = new_zoom
            new_scale = self._effective_scale()
            new_dw = float(self._img_w) * new_scale
            new_dh = float(self._img_h) * new_scale
            new_base_x = (float(self.width()) - new_dw) / 2.0
            new_base_y = (float(self.height()) - new_dh) / 2.0
            new_rx = ax - img_x * new_scale
            new_ry = ay - img_y * new_scale
            self._pan = self._clamp_pan(new_rx - new_base_x, new_ry - new_base_y)
        self.view_changed.emit()
        self.update()

    def focus_ellipse(self, idx: int, zoom: float = 2.5) -> None:
        if self._image is None or not (0 <= idx < len(self.ellipses)):
            return
        e = self.ellipses[idx]
        self._zoom = max(MIN_ZOOM, min(MAX_ZOOM, float(zoom)))
        if self._zoom <= MIN_ZOOM + 1e-9:
            self._zoom = MIN_ZOOM
            self._pan = (0.0, 0.0)
        else:
            scale = self._effective_scale()
            rx = float(self.width()) / 2.0 - float(e["cx"]) * scale
            ry = float(self.height()) / 2.0 - float(e["cy"]) * scale
            base_x = (float(self.width()) - float(self._img_w) * scale) / 2.0
            base_y = (float(self.height()) - float(self._img_h) * scale) / 2.0
            self._pan = self._clamp_pan(rx - base_x, ry - base_y)
        self.view_changed.emit()
        self.update()

    def _hit_test(self, x: float, y: float) -> int:
        """Smallest-area hit test among all ellipses containing (x, y); tie-break by center distance."""
        best_idx = -1
        best_key: Optional[Tuple[float, float, int]] = None
        for i, e in enumerate(self.ellipses):
            if not _inside_ellipse(e, x, y, pad=1.2):
                continue
            area = max(1.0, float(e["w"])) * max(1.0, float(e["h"]))
            dx = x - float(e["cx"])
            dy = y - float(e["cy"])
            dist2 = dx * dx + dy * dy
            key = (area, dist2, i)
            if best_key is None or key < best_key:
                best_key = key
                best_idx = i
        return best_idx

    def _badge_number_for(self, idx: int, e: Dict[str, Any]) -> int:
        if self.hole_numbers:
            name = str(e.get("name") or "")
            if name in self.hole_numbers:
                return int(self.hole_numbers[name])
            upper = name.strip().upper()
            if upper in self.hole_numbers:
                return int(self.hole_numbers[upper])
        return idx + 1

    def selected_ellipse(self) -> Optional[Dict[str, Any]]:
        if 0 <= self.selected < len(self.ellipses):
            return self.ellipses[self.selected]
        return None

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._pan = self._clamp_pan(self._pan[0], self._pan[1])

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        changed = False
        if self.hovered != -1:
            self.hovered = -1
            changed = True
        if self._cursor_in_image:
            self._cursor_in_image = False
            changed = True
        if changed:
            self.update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if self._peek_raw:
            self._peek_raw = False
            self.update()

    def paintEvent(self, event) -> None:  # noqa: ARG002
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            p.fillRect(self.rect(), CANVAS_BG)
            rf = self._dest_rect_f()
            rect = self._dest_rect()
            if self._image is not None and rf.isValid():
                p.drawImage(rf, self._image)
            if self._image is None:
                p.setPen(QColor("#9DA3AE"))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Waiting for camera snapshot…")
                return

            self._last_placed_pills = []

            # Raw metal peek: zero overlays + small top-center HUD pill
            if self._peek_raw:
                self._paint_hud_pill(p, "Raw preview (release H)")
                return

            scale = float(self._effective_scale())
            visible_bounds = rect.intersected(self.rect())
            if not visible_bounds.isValid():
                visible_bounds = self.rect()

            def map_pt(x, y) -> QPoint:
                return QPoint(
                    int(round(rf.x() + float(x) * scale)),
                    int(round(rf.y() + float(y) * scale)),
                )

            placing = bool(self.place_name)

            # Pass 1: draw all ellipses (unselected -> hovered -> selected)
            for i, e in enumerate(self.ellipses):
                if i == self.selected or i == self.hovered:
                    continue
                try:
                    self._paint_ellipse(p, e, False, False, placing, scale, map_pt)
                except Exception:
                    continue
            if 0 <= self.hovered < len(self.ellipses) and self.hovered != self.selected:
                try:
                    self._paint_ellipse(p, self.ellipses[self.hovered], False, True, placing, scale, map_pt)
                except Exception:
                    pass
            if 0 <= self.selected < len(self.ellipses):
                try:
                    self._paint_ellipse(p, self.ellipses[self.selected], True, False, placing, scale, map_pt)
                except Exception:
                    pass

            # Placement Focus Mode ("Lightbox"): suppress all pills/badges, draw crisp reticle + fixed HUD pill
            if placing:
                if self._cursor_in_image:
                    gx, gy = self.cursor_xy
                    r = self.default_placement_radius()
                    ghost = {"name": self.place_name, "cx": gx, "cy": gy, "w": r, "h": r, "angle": 0.0}
                    self._paint_ghost(p, ghost, scale, map_pt)
                self._paint_hud_pill(
                    p,
                    f"Placing: {self.place_name}  ·  Click hole center  ·  Wheel: zoom  ·  Esc: cancel",
                )
                return

            # Pass 2: label rendering according to label_mode ("clean" | "numbers" | "all")
            if self.label_mode == "clean":
                if 0 <= self.hovered < len(self.ellipses) and self.hovered != self.selected:
                    self._paint_single_pill(p, self.ellipses[self.hovered], "hover", scale, map_pt, visible_bounds)
                if 0 <= self.selected < len(self.ellipses):
                    self._paint_single_pill(p, self.ellipses[self.selected], "selected", scale, map_pt, visible_bounds)
            elif self.label_mode == "numbers":
                for i, e in enumerate(self.ellipses):
                    if i == self.selected or i == self.hovered:
                        continue
                    center = map_pt(float(e["cx"]), float(e["cy"]))
                    if not visible_bounds.adjusted(-24, -24, 24, 24).contains(center):
                        continue
                    rx = max(3.0, float(e["w"]) * scale)
                    ry = max(3.0, float(e["h"]) * scale)
                    self._paint_number_badge(p, self._badge_number_for(i, e), center, rx, ry, visible_bounds)
                if 0 <= self.hovered < len(self.ellipses) and self.hovered != self.selected:
                    self._paint_single_pill(p, self.ellipses[self.hovered], "hover", scale, map_pt, visible_bounds)
                if 0 <= self.selected < len(self.ellipses):
                    self._paint_single_pill(p, self.ellipses[self.selected], "selected", scale, map_pt, visible_bounds)
            else:
                # "all" mode: 2-pass collision-free pill layout (Selected > Hovered > rest)
                order: List[int] = []
                if 0 <= self.selected < len(self.ellipses):
                    order.append(self.selected)
                if 0 <= self.hovered < len(self.ellipses) and self.hovered != self.selected:
                    order.append(self.hovered)
                for i in range(len(self.ellipses)):
                    if i != self.selected and i != self.hovered:
                        order.append(i)

                centers: List[QPoint] = []
                radii: List[Tuple[float, float]] = []
                roi_center_rects: List[QRect] = []
                for e in self.ellipses:
                    c = map_pt(float(e["cx"]), float(e["cy"]))
                    rx = max(3.0, float(e["w"]) * scale)
                    ry = max(3.0, float(e["h"]) * scale)
                    centers.append(c)
                    radii.append((rx, ry))
                    pad_r = max(6, int(round(min(rx, ry, 18.0))))
                    roi_center_rects.append(QRect(c.x() - pad_r, c.y() - pad_r, pad_r * 2, pad_r * 2))

                placed_rects: List[QRect] = []
                draw_queue: List[Tuple[int, QRect, bool, str]] = []

                for i in order:
                    e = self.ellipses[i]
                    text = str(e.get("name") or "")
                    if not text:
                        continue
                    c = centers[i]
                    rx, ry = radii[i]
                    if not visible_bounds.adjusted(-int(rx) - 4, -int(ry) - 4, int(rx) + 4, int(ry) + 4).contains(c):
                        continue
                    style = "selected" if i == self.selected else ("hover" if i == self.hovered else "idle")
                    pill_w, pill_h = self._measure_pill(text, style == "selected")
                    pill_rect, displaced = _place_non_overlapping_pill(
                        c, rx, ry, pill_w, pill_h, visible_bounds, placed_rects, roi_center_rects, self_idx=i
                    )
                    if pill_rect is None:
                        continue
                    placed_rects.append(pill_rect)
                    draw_queue.append((i, pill_rect, displaced, style))

                self._last_placed_pills = list(placed_rects)

                # Draw in reverse priority order so selected/hovered render cleanly on top
                for i, pill_rect, displaced, style in reversed(draw_queue):
                    e = self.ellipses[i]
                    c = centers[i]
                    rx, ry = radii[i]
                    ang = float(e.get("angle", 0) or 0)
                    if displaced:
                        l_col = (
                            LEADER_SEL_COLOR if style == "selected"
                            else (LEADER_HOVER_COLOR if style == "hover" else LEADER_LINE_COLOR)
                        )
                        self._paint_leader_line(p, c, rx, ry, ang, pill_rect, l_col)
                    self._paint_pill_rect(p, pill_rect, str(e.get("name") or ""), style)
        except Exception:
            return
        finally:
            p.end()

    def _pill_font(self, selected: bool) -> QFont:
        return QFont("Segoe UI", 9, QFont.Weight.Bold if selected else QFont.Weight.DemiBold)

    def _measure_pill(self, text: str, selected: bool) -> Tuple[int, int]:
        font = self._pill_font(selected)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text)
        th = fm.height()
        return tw + 12, th + 4

    def _paint_pill_rect(self, p: QPainter, pill_rect: QRect, text: str, style: str) -> None:
        if not text:
            return
        selected = style == "selected"
        hovered = style == "hover"
        font = self._pill_font(selected)
        p.setFont(font)
        if selected:
            bg, border, fg = PILL_SEL_BG, PILL_SEL_BORDER, PILL_SEL_TEXT
        elif hovered:
            bg, border, fg = PILL_HOVER_BG, PILL_HOVER_BORDER, PILL_HOVER_TEXT
        else:
            bg, border, fg = PILL_IDLE_BG, ROI_IDLE_STROKE, PILL_IDLE_TEXT
        p.setBrush(QBrush(bg))
        p.setPen(QPen(border, 1.2 if (selected or hovered) else 1.0))
        p.drawRoundedRect(pill_rect, 3, 3)
        p.setPen(QPen(fg))
        p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_single_pill(
        self,
        p: QPainter,
        e: Dict[str, Any],
        style: str,
        scale: float,
        map_pt,
        bounds: QRect,
    ) -> None:
        text = str(e.get("name") or "")
        if not text:
            return
        center = map_pt(float(e["cx"]), float(e["cy"]))
        lift_px = max(float(e["w"]), float(e["h"])) * scale
        pill_w, pill_h = self._measure_pill(text, style == "selected")
        px = center.x() - pill_w // 2
        py = center.y() - int(round(lift_px)) - pill_h - 6
        if py < bounds.top() + 2:
            py = center.y() + int(round(lift_px)) + 6
        pill_rect, _ = _clamp_pill_to_bounds(px, py, pill_w, pill_h, bounds)
        self._paint_pill_rect(p, pill_rect, text, style)

    def _paint_leader_line(
        self,
        p: QPainter,
        center: QPoint,
        rx: float,
        ry: float,
        angle_deg: float,
        pill_rect: QRect,
        color: QColor,
    ) -> None:
        ax = max(pill_rect.left(), min(center.x(), pill_rect.right()))
        ay = max(pill_rect.top(), min(center.y(), pill_rect.bottom()))
        vx = float(ax - center.x())
        vy = float(ay - center.y())
        dist = math.hypot(vx, vy)
        if dist < 2.0:
            return
        rad = math.radians(-angle_deg)
        ca, sa = math.cos(rad), math.sin(rad)
        lx = vx * ca - vy * sa
        ly = vx * sa + vy * ca
        norm = math.hypot(lx / max(rx, 1.0), ly / max(ry, 1.0))
        if norm <= 1e-6:
            return
        t = 1.0 / norm
        if t >= 0.98:
            # Pill anchor is already inside/touching the ellipse rim
            return
        rlx, rly = lx * t, ly * t
        # Rotate back by +angle_deg
        r_ca, r_sa = math.cos(-rad), math.sin(-rad)
        rim_x = center.x() + rlx * r_ca - rly * r_sa
        rim_y = center.y() + rlx * r_sa + rly * r_ca
        p.save()
        try:
            p.setPen(QPen(color, 1.0))
            p.drawLine(QPointF(rim_x, rim_y), QPointF(float(ax), float(ay)))
        finally:
            p.restore()

    def _paint_number_badge(
        self,
        p: QPainter,
        number: int,
        center: QPoint,
        rx: float,
        ry: float,
        bounds: QRect,
    ) -> None:
        text = str(number)
        font = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        p.setFont(font)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text)
        badge_w = max(18, tw + 6)
        badge_h = 15
        px = center.x() - badge_w // 2
        py = center.y() - int(round(ry)) - badge_h - 3
        if py < bounds.top() + 2:
            py = center.y() + int(round(ry)) + 3
        badge_rect, _ = _clamp_pill_to_bounds(px, py, badge_w, badge_h, bounds)
        p.setBrush(QBrush(PILL_IDLE_BG))
        p.setPen(QPen(ROI_IDLE_STROKE, 0.9))
        p.drawRoundedRect(badge_rect, 3, 3)
        p.setPen(QPen(PILL_IDLE_TEXT))
        p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_hud_pill(self, p: QPainter, text: str) -> None:
        if not text:
            return
        font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        p.setFont(font)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text)
        th = fm.height()
        pill_w = min(self.width() - 16, tw + 22)
        pill_h = th + 10
        px = (self.width() - pill_w) // 2
        py = 12
        pill_rect = QRect(px, py, pill_w, pill_h)
        p.save()
        try:
            p.setBrush(QBrush(HUD_BG))
            p.setPen(QPen(HUD_BORDER, 1.2))
            p.drawRoundedRect(pill_rect, 5, 5)
            p.setPen(QPen(HUD_TEXT))
            p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, text)
        finally:
            p.restore()

    def _paint_ellipse(
        self,
        p: QPainter,
        e: Dict[str, Any],
        selected: bool,
        hovered: bool,
        dimmed: bool,
        scale: float,
        map_pt,
    ) -> None:
        center = map_pt(float(e["cx"]), float(e["cy"]))
        rx = max(3, int(round(float(e["w"]) * scale)))
        ry = max(3, int(round(float(e["h"]) * scale)))
        ang = float(e.get("angle", 0) or 0)

        p.save()
        try:
            if dimmed:
                p.setOpacity(0.30)
            p.translate(center)
            p.rotate(ang)

            if selected and not dimmed:
                # Selected ROI: bold contrast halo, Godrej Purple stroke, translucent fill, handles
                p.setBrush(QBrush(ROI_SEL_FILL))
                p.setPen(QPen(HALO_DARK, 4.5))
                p.drawEllipse(QPoint(0, 0), rx, ry)

                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(ROI_SEL_STROKE, 2.4))
                p.drawEllipse(QPoint(0, 0), rx, ry)

                cross = 5 if min(rx, ry) >= 10 else 3
                p.setPen(QPen(PILL_SEL_BORDER, 1.2))
                p.drawLine(-cross, 0, cross, 0)
                p.drawLine(0, -cross, 0, cross)
                p.setBrush(QBrush(QColor("#FFFFFF")))
                p.setPen(QPen(HALO_DARK, 1.0))
                for hx, hy in ((rx, 0), (-rx, 0), (0, ry), (0, -ry)):
                    p.drawRect(hx - 2, hy - 2, 5, 5)
            else:
                # Unselected / hovered ROI: scale-aware thin strokes (2.4px halo + 1.5px bright)
                stroke = ROI_HOVER_STROKE if (hovered and not dimmed) else ROI_IDLE_STROKE
                halo_w = 2.8 if (hovered and not dimmed) else 2.4
                stroke_w = 1.9 if (hovered and not dimmed) else 1.5
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(HALO_DARK, halo_w))
                p.drawEllipse(QPoint(0, 0), rx, ry)

                p.setPen(QPen(stroke, stroke_w))
                p.drawEllipse(QPoint(0, 0), rx, ry)

                # Omit center dot on small holes (<10px radius on screen) so metal interior stays clear
                if min(rx, ry) >= 10:
                    p.setBrush(QBrush(stroke))
                    p.setPen(QPen(HALO_DARK, 0.9))
                    p.drawEllipse(QPoint(0, 0), 2, 2)
        finally:
            p.restore()

    def _paint_ghost(self, p: QPainter, e: Dict[str, Any], scale: float, map_pt) -> None:
        """Crisp dashed aiming reticle + thin crosshair (no text pill glued to cursor)."""
        center = map_pt(float(e["cx"]), float(e["cy"]))
        rx = max(3, int(round(float(e["w"]) * scale)))
        ry = max(3, int(round(float(e["h"]) * scale)))
        arm = max(10, min(rx, ry) + 6)
        p.save()
        try:
            # Subtle dark outer halo for reticle legibility on bright glare
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(HALO_DARK, 3.0))
            p.drawEllipse(center, rx, ry)

            pen = QPen(ROI_GHOST_STROKE, 1.6, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(QBrush(QColor(226, 232, 240, 18)))
            p.drawEllipse(center, rx, ry)

            # Thin precision crosshair with open center gap so exact hole center stays unobstructed
            gap = 3
            p.setPen(QPen(ROI_GHOST_STROKE, 1.0))
            p.drawLine(center.x() - arm, center.y(), center.x() - gap, center.y())
            p.drawLine(center.x() + gap, center.y(), center.x() + arm, center.y())
            p.drawLine(center.x(), center.y() - arm, center.x(), center.y() - gap)
            p.drawLine(center.x(), center.y() + gap, center.x(), center.y() + arm)
        finally:
            p.restore()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self.busy or self._image is None:
            event.ignore()
            return
        ad = event.angleDelta().y()
        pd = event.pixelDelta().y()
        if ad != 0:
            steps = float(ad) / 120.0
        elif pd != 0:
            steps = float(pd) / 60.0
        else:
            event.ignore()
            return
        steps = max(-10.0, min(10.0, steps))
        factor = ZOOM_STEP ** steps
        self.zoom_by(factor, anchor_pos=event.position())
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            if not self.busy and self._zoom > MIN_ZOOM + 1e-9:
                self._panning = True
                self._pan_start = event.position().toPoint()
                self._pan_origin = self._pan
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if self.busy:
            return
        img = self._to_image(event.position())
        if img is None:
            if self.place_name:
                return
            self.selected = -1
            self.edited.emit()
            self.update()
            return
        x, y = self._clamp_xy(*img)
        self.cursor_xy = (x, y)
        if self.place_name:
            r = self.default_placement_radius()
            self.ellipses.append({
                "name": self.place_name,
                "cx": x,
                "cy": y,
                "w": r,
                "h": r,
                "angle": 0.0,
            })
            self.selected = len(self.ellipses) - 1
            self.place_name = None
            self.unsetCursor()
            self.holes_changed.emit()
            self.geometry_modified.emit()
            self.edited.emit()
            self.update()
            return
        hit = self._hit_test(x, y)
        if hit >= 0:
            self.selected = hit
            self._drag = "move"
            self._grab = (x - float(self.ellipses[hit]["cx"]), y - float(self.ellipses[hit]["cy"]))
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.edited.emit()
            self.update()
            return
        self.selected = -1
        self.edited.emit()
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            pt = event.position().toPoint()
            dx = float(pt.x() - self._pan_start.x())
            dy = float(pt.y() - self._pan_start.y())
            self._pan = self._clamp_pan(self._pan_origin[0] + dx, self._pan_origin[1] + dy)
            self.view_changed.emit()
            self.update()
            return
        img = self._to_image(event.position())
        self._cursor_in_image = img is not None
        if img is not None:
            self.cursor_xy = img
        if self.busy:
            return
        if self._drag == "move" and self.selected >= 0:
            if img is None:
                return
            x, y = img
            e = self.ellipses[self.selected]
            cx, cy = self._clamp_xy(x - self._grab[0], y - self._grab[1])
            e["cx"] = cx
            e["cy"] = cy
            self.geometry_modified.emit()
            self.edited.emit()
            self.update()
            return
        if self.place_name:
            if self.hovered != -1:
                self.hovered = -1
            self.setCursor(Qt.CursorShape.CrossCursor)
            self.update()
            return
        new_hover = self._hit_test(img[0], img[1]) if img is not None else -1
        if new_hover != self.hovered:
            self.hovered = new_hover
            self.update()
        if new_hover >= 0:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.unsetCursor()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton) and self._panning:
            self._panning = False
            if self.place_name:
                self.setCursor(Qt.CursorShape.CrossCursor)
            elif self.hovered >= 0:
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.unsetCursor()
            event.accept()
            return
        self._drag = None
        if self.place_name:
            self.setCursor(Qt.CursorShape.CrossCursor)
        elif self.hovered >= 0:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.unsetCursor()

    def _nudge_axis(self, axis: str, delta: float) -> None:
        e = self.selected_ellipse()
        if e is None:
            return
        e[axis] = max(MIN_AXIS, float(e[axis]) + delta)
        self.geometry_modified.emit()
        self.edited.emit()
        self.update()

    def _nudge_angle(self, delta: float) -> None:
        e = self.selected_ellipse()
        if e is None:
            return
        e["angle"] = (float(e.get("angle", 0) or 0) + delta) % 360.0
        self.geometry_modified.emit()
        self.edited.emit()
        self.update()

    def _nudge_pos(self, dx: float, dy: float) -> None:
        e = self.selected_ellipse()
        if e is None:
            return
        e["cx"], e["cy"] = self._clamp_xy(float(e["cx"]) + dx, float(e["cy"]) + dy)
        self.geometry_modified.emit()
        self.edited.emit()
        self.update()

    def _delete_selected(self) -> None:
        if self.selected < 0:
            return
        del self.ellipses[self.selected]
        self.selected = -1
        self.hovered = -1
        self.holes_changed.emit()
        self.geometry_modified.emit()
        self.edited.emit()
        self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.busy:
            super().keyPressEvent(event)
            return
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key.Key_H:
            if not event.isAutoRepeat() and not self._peek_raw:
                self._peek_raw = True
                self.update()
            event.accept()
            return
        if key in (Qt.Key.Key_0, Qt.Key.Key_F):
            self.reset_view()
            event.accept()
            return
        if key == Qt.Key.Key_L:
            if not event.isAutoRepeat():
                self.cycle_label_mode()
            event.accept()
            return
        if mods & Qt.KeyboardModifier.ShiftModifier:
            if key == Qt.Key.Key_Left:
                self._nudge_pos(-1.0, 0.0)
                event.accept()
                return
            if key == Qt.Key.Key_Right:
                self._nudge_pos(1.0, 0.0)
                event.accept()
                return
            if key == Qt.Key.Key_Up:
                self._nudge_pos(0.0, -1.0)
                event.accept()
                return
            if key == Qt.Key.Key_Down:
                self._nudge_pos(0.0, 1.0)
                event.accept()
                return
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self._nudge_axis("w", AXIS_STEP)
        elif key in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore):
            self._nudge_axis("w", -AXIS_STEP)
        elif key == Qt.Key.Key_BracketRight:
            self._nudge_axis("h", AXIS_STEP)
        elif key == Qt.Key.Key_BracketLeft:
            self._nudge_axis("h", -AXIS_STEP)
        elif key == Qt.Key.Key_Left:
            self._nudge_angle(-ROTATE_STEP)
        elif key == Qt.Key.Key_Right:
            self._nudge_angle(ROTATE_STEP)
        elif key == Qt.Key.Key_A:
            x, y = self.cursor_xy
            self.add_at_cursor.emit(x, y)
        elif key == Qt.Key.Key_C:
            self.copy_requested.emit()
        elif key in (Qt.Key.Key_D, Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self._delete_selected()
        elif key == Qt.Key.Key_Space:
            self.recapture_requested.emit()
        elif key == Qt.Key.Key_Escape:
            if self.place_name:
                self.place_name = None
                self.unsetCursor()
                self.update()
            elif self.selected >= 0:
                self.selected = -1
                self.edited.emit()
                self.update()
            event.accept()
            return
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_H:
            if not event.isAutoRepeat() and self._peek_raw:
                self._peek_raw = False
                self.update()
            event.accept()
            return
        super().keyReleaseEvent(event)


def wait_worker_event(snap_q, face: str, action: str, timeout_s: float) -> Optional[dict]:
    from PyQt6.QtWidgets import QApplication

    deadline = time.time() + timeout_s
    face = str(face).upper()
    leftover = []
    found = None
    while time.time() < deadline:
        QApplication.processEvents()
        try:
            msg = snap_q.get_nowait()
        except queue.Empty:
            time.sleep(0.03)
            continue
        if not isinstance(msg, dict):
            continue
        if str(msg.get("face", "")).upper() == face and msg.get("action") == action:
            found = msg
            break
        leftover.append(msg)
    for item in leftover:
        try:
            snap_q.put_nowait(item)
        except Exception:
            break
    return found


class RoiEditorDialog(QDialog):
    """Setup-page ROI session: one camera at a time, then release. Live workers must not be running."""

    def __init__(
        self,
        manifold: str,
        config_dir: str,
        cameras: List[Dict[str, Any]],
        comm_queues: Optional[Dict[str, Any]] = None,
        snapshot_queue=None,
        stylesheet: str = "",
        parent=None,
        setup_mode: bool = False,
        initial_face: Optional[str] = None,
    ):
        super().__init__(parent)
        self._manifold = manifold
        self._config_dir = config_dir
        self._cameras = cameras
        self._comm = comm_queues or {}
        self._snap_q = snapshot_queue
        self._setup_mode = bool(setup_mode) or not self._comm
        self._busy_flag = False
        self._syncing_spins = False
        self._syncing_list = False
        self._loaded_face: Optional[str] = None
        self._dirty: bool = False
        self._last_frame: Optional[np.ndarray] = None
        self._frame_size = (1280, 800)
        self._subdir = manifold_data_subdirectory(manifold, config_dir)
        folder = manifold_folder_for_label(manifold, config_dir) or self._subdir
        self._rules = load_rules(os.path.join(config_dir, folder, "connectivity_rules.json"))

        self.setWindowTitle(f"Place hole ROIs — {manifold}")
        self.resize(1280, 760)
        self.setStyleSheet(stylesheet or build_stylesheet(get_theme()))
        c = theme_tokens()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Top Tool Bar (Matches Screen 04 Modal 08)
        tool_bar = QFrame()
        tool_bar.setObjectName("controlBar")
        tools = QHBoxLayout(tool_bar)
        tools.setContentsMargins(14, 8, 14, 8)
        tools.setSpacing(8)

        tools.addWidget(QLabel("Face"))
        self.face_combo = QComboBox()
        self.face_combo.setObjectName("pageCombo")
        self.face_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        enabled = {
            str(cam.get("face", "")).upper()
            for cam in cameras
            if cam.get("enabled", True) and cam.get("face")
        }
        for letter in FACE_ORDER:
            if letter not in enabled:
                continue
            if not self._setup_mode and letter not in self._comm:
                continue
            if self._setup_mode and self._usb_index(letter) is None:
                continue
            n_holes = len(hole_ids_for_face(self._rules, letter))
            self.face_combo.addItem(f"Face {letter}  ({n_holes} holes)", userData=letter)
        if initial_face:
            idx = self.face_combo.findData(str(initial_face).upper())
            if idx >= 0:
                self.face_combo.setCurrentIndex(idx)
        tools.addWidget(self.face_combo)

        tools.addWidget(QLabel("Hole"))
        self.hole_combo = QComboBox()
        self.hole_combo.setObjectName("pageCombo")
        self.hole_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        tools.addWidget(self.hole_combo, stretch=1)

        self.btn_place = QPushButton("Place on image")
        self.btn_place.setIcon(make_svg_icon("plus", c["ink"], 14))
        self.btn_place.setObjectName("pageSecondary")
        self.btn_place.clicked.connect(self._on_place)

        self.btn_copy = QPushButton("Copy (C)")
        self.btn_copy.setIcon(make_svg_icon("copy", c["ink"], 14))
        self.btn_copy.setObjectName("pageSecondary")
        self.btn_copy.clicked.connect(self._on_copy)

        self.btn_delete = QPushButton("Delete (D)")
        self.btn_delete.setIcon(make_svg_icon("trash", c["ink"], 14))
        self.btn_delete.setObjectName("pageSecondary")
        self.btn_delete.clicked.connect(self._on_delete)

        self.btn_recapture = QPushButton("Recapture")
        self.btn_recapture.setIcon(make_svg_icon("refresh", c["ink"], 14))
        self.btn_recapture.setObjectName("pageSecondary")
        self.btn_recapture.clicked.connect(self._on_recapture)

        for b in (self.btn_place, self.btn_copy, self.btn_delete, self.btn_recapture):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setAutoDefault(False)
            b.setDefault(False)
            tools.addWidget(b)

        tools.addWidget(QLabel("Labels"))
        self.label_mode_combo = QComboBox()
        self.label_mode_combo.setObjectName("pageCombo")
        self.label_mode_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.label_mode_combo.setToolTip("ROI label display mode (hotkey: L)")
        self.label_mode_combo.addItem("Clean", userData="clean")
        self.label_mode_combo.addItem("# IDs", userData="numbers")
        self.label_mode_combo.addItem("All", userData="all")
        self.label_mode_combo.currentIndexChanged.connect(self._on_label_mode_combo_changed)
        tools.addWidget(self.label_mode_combo)

        self.btn_zoom_out = QPushButton("−")
        self.btn_zoom_out.setObjectName("pageSecondary")
        self.btn_zoom_out.setFixedWidth(30)
        self.btn_zoom_out.setToolTip("Zoom out (Mouse wheel down)")
        self.btn_zoom_out.clicked.connect(lambda: self.canvas.zoom_by(1.0 / ZOOM_STEP))

        self.btn_zoom_fit = QPushButton("Fit")
        self.btn_zoom_fit.setObjectName("pageSecondary")
        self.btn_zoom_fit.setMinimumWidth(44)
        self.btn_zoom_fit.setToolTip("Reset zoom & pan (0 or F)")
        self.btn_zoom_fit.clicked.connect(lambda: self.canvas.reset_view())

        self.btn_zoom_in = QPushButton("+")
        self.btn_zoom_in.setObjectName("pageSecondary")
        self.btn_zoom_in.setFixedWidth(30)
        self.btn_zoom_in.setToolTip("Zoom in (Mouse wheel up)")
        self.btn_zoom_in.clicked.connect(lambda: self.canvas.zoom_by(ZOOM_STEP))

        for b in (self.btn_zoom_out, self.btn_zoom_fit, self.btn_zoom_in):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setAutoDefault(False)
            b.setDefault(False)
            tools.addWidget(b)
        root.addWidget(tool_bar)

        # Edge-to-Edge Split Body: Canvas Left (68%) + Inspector Right (32%)
        body = QWidget()
        picture = QHBoxLayout(body)
        picture.setContentsMargins(0, 0, 0, 0)
        picture.setSpacing(0)

        canvas_wrap = QWidget()
        cwl = QVBoxLayout(canvas_wrap)
        cwl.setContentsMargins(0, 0, 0, 0)
        cwl.setSpacing(0)

        self.canvas = RoiCanvas(self)
        self.canvas.edited.connect(self._update_readout)
        self.canvas.geometry_modified.connect(self._mark_dirty)
        self.canvas.holes_changed.connect(lambda: self._refresh_hole_combo(self._current_face()))
        self.canvas.add_at_cursor.connect(self._on_add_at_cursor)
        self.canvas.copy_requested.connect(self._on_copy)
        self.canvas.recapture_requested.connect(self._on_recapture)
        self.canvas.label_mode_changed.connect(self._sync_label_mode_combo)
        self.canvas.view_changed.connect(self._update_zoom_ui)
        cwl.addWidget(self.canvas, stretch=1)

        info_strip = QFrame()
        info_strip.setObjectName("statusBar")
        isl = QHBoxLayout(info_strip)
        isl.setContentsMargins(12, 4, 12, 4)
        self.status = QLabel("Capturing snapshot…")
        self.status.setObjectName("statusBarText")
        self.readout = QLabel("No selection")
        self.readout.setObjectName("statusBarMono")
        isl.addWidget(self.status, stretch=1)
        isl.addWidget(self.readout)
        cwl.addWidget(info_strip)
        picture.addWidget(canvas_wrap, stretch=1)

        # Right Inspector Pane (300px)
        inspector = QFrame()
        inspector.setObjectName("rightPane")
        inspector.setFixedWidth(300)
        il = QVBoxLayout(inspector)
        il.setContentsMargins(14, 12, 14, 12)
        il.setSpacing(10)

        hl_title = QLabel("Rule holes on this face")
        hl_title.setObjectName("paneTitle")
        il.addWidget(hl_title)

        hl_hint = QLabel(
            "Click a placed hole to select it, double-click to zoom in, "
            "or click an unplaced hole to drop it on the frame."
        )
        hl_hint.setObjectName("pageMeta")
        hl_hint.setWordWrap(True)
        il.addWidget(hl_hint)

        self.hole_list = QListWidget()
        self.hole_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hole_list.itemClicked.connect(self._on_hole_list_clicked)
        self.hole_list.itemDoubleClicked.connect(self._on_hole_list_double_clicked)
        il.addWidget(self.hole_list, stretch=1)

        # Numeric Geometry Properties
        geo_title = QLabel("Selected ROI geometry")
        geo_title.setObjectName("paneTitle")
        il.addWidget(geo_title)

        geo_form = QFormLayout()
        geo_form.setSpacing(6)
        self.spin_cx = QSpinBox(); self.spin_cx.setRange(0, 4096)
        self.spin_cy = QSpinBox(); self.spin_cy.setRange(0, 4096)
        self.spin_w = QSpinBox(); self.spin_w.setRange(int(MIN_AXIS), 1000)
        self.spin_h = QSpinBox(); self.spin_h.setRange(int(MIN_AXIS), 1000)
        self.spin_angle = QSpinBox(); self.spin_angle.setRange(-360, 360)
        for sp in (self.spin_cx, self.spin_cy, self.spin_w, self.spin_h, self.spin_angle):
            sp.setEnabled(False)
            sp.valueChanged.connect(self._on_geometry_spin_changed)
        geo_form.addRow("Center X", self.spin_cx)
        geo_form.addRow("Center Y", self.spin_cy)
        geo_form.addRow("Radius W", self.spin_w)
        geo_form.addRow("Radius H", self.spin_h)
        geo_form.addRow("Angle (°)", self.spin_angle)
        il.addLayout(geo_form)

        keys = QLabel(
            "Keys (click image first): Wheel zoom · R-drag pan · 0/F fit · L labels · Hold H raw · "
            "+/- width · [ ] height · Left/Right rotate · Shift+Arrows nudge 1px · "
            "A add · C copy · D delete · Space recapture"
        )
        keys.setObjectName("pageMeta")
        keys.setWordWrap(True)
        il.addWidget(keys)

        picture.addWidget(inspector)
        root.addWidget(body, stretch=1)

        # Anchored Modal Footer Bar
        footer = QFrame()
        footer.setObjectName("wizardFooter")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(16, 10, 16, 10)
        fl.setSpacing(10)
        legend = QLabel("Silver: idle ROI   ·   Plum: selected ROI (with 4 resize markers)   ·   Dashed: placing")
        legend.setObjectName("pageMeta")
        fl.addWidget(legend, stretch=1)

        self.btn_close = QPushButton("Close")
        self.btn_close.setObjectName("pageSecondary")
        self.btn_close.clicked.connect(self.reject)
        self.btn_save = QPushButton("Save ROIs")
        self.btn_save.setObjectName("pagePrimary")
        self.btn_save.clicked.connect(self._on_save)
        for b in (self.btn_close, self.btn_save):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setAutoDefault(False)
            b.setDefault(False)
            fl.addWidget(b)
        root.addWidget(footer)

        self._overlay = SessionBusyOverlay(self)
        self.face_combo.currentIndexChanged.connect(self._on_face_changed)
        if self.face_combo.count() == 0:
            if self._setup_mode:
                self.status.setText("Assign camera faces first, then edit hole ROIs.")
            else:
                self.status.setText("No live camera workers. Return to the start screen to edit ROIs.")
        else:
            self._set_busy(True, "Capturing snapshot…", "Opening camera at locked capture size…")
            QTimer.singleShot(50, self._capture_current_face)

    def _usb_index(self, face: str) -> Optional[int]:
        for cam in self._cameras:
            if str(cam.get("face", "")).upper() != str(face).upper():
                continue
            if cam.get("usb_index") is None:
                return None
            return int(cam["usb_index"])
        return None

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._overlay.setGeometry(self.rect())

    def _current_face(self) -> str:
        return str(self.face_combo.currentData() or "A")

    def _roi_path(self, face: str) -> str:
        return os.path.normpath(os.path.join(self._config_dir, self._subdir, face_roi_basename(face)))

    def _set_busy(self, on: bool, title: str = "", detail: str = "") -> None:
        self._busy_flag = on
        self.canvas.busy = on
        for w in (
            self.face_combo,
            self.hole_combo,
            self.btn_place,
            self.btn_copy,
            self.btn_delete,
            self.btn_recapture,
            self.label_mode_combo,
            self.btn_zoom_out,
            self.btn_zoom_fit,
            self.btn_zoom_in,
            self.btn_save,
            self.btn_close,
        ):
            w.setEnabled(not on)
        if not on:
            self.btn_save.setEnabled(self._loaded_face is not None and self._loaded_face == self._current_face())
        if on:
            self._overlay.show_message(title, detail)
        else:
            self._overlay.clear()
            self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)

    def _on_label_mode_combo_changed(self) -> None:
        if self._busy_flag:
            return
        mode = str(self.label_mode_combo.currentData() or "clean")
        self.canvas.set_label_mode(mode)

    def _sync_label_mode_combo(self, mode: str) -> None:
        idx = self.label_mode_combo.findData(str(mode))
        if idx >= 0 and idx != self.label_mode_combo.currentIndex():
            self.label_mode_combo.blockSignals(True)
            self.label_mode_combo.setCurrentIndex(idx)
            self.label_mode_combo.blockSignals(False)

    def _update_zoom_ui(self) -> None:
        z = float(self.canvas._zoom)
        if z <= MIN_ZOOM + 1e-3:
            self.btn_zoom_fit.setText("Fit")
        else:
            self.btn_zoom_fit.setText(f"{int(round(z * 100))}%")

    def _default_placement_radius(self) -> float:
        return self.canvas.default_placement_radius()

    def _find_ellipse_index_for_name(self, name: str) -> int:
        try:
            from connectivity_rules_io import canonical_hole_key
        except ImportError:
            canonical_hole_key = lambda x: str(x or "").strip().upper()
        key = canonical_hole_key(name)
        return next(
            (
                i
                for i, e in enumerate(self.canvas.ellipses)
                if e["name"] == name or (key and canonical_hole_key(e["name"]) == key)
            ),
            -1,
        )

    def _sync_hole_list_selection(self) -> None:
        if self._syncing_list:
            return
        self._syncing_list = True
        try:
            e = self.canvas.selected_ellipse()
            if e is None:
                self.hole_list.clearSelection()
                self.hole_list.setCurrentRow(-1)
                return
            try:
                from connectivity_rules_io import canonical_hole_key
            except ImportError:
                canonical_hole_key = lambda x: str(x or "").strip().upper()
            sel_name = str(e.get("name") or "")
            sel_key = canonical_hole_key(sel_name)
            matched_row = -1
            for row in range(self.hole_list.count()):
                it = self.hole_list.item(row)
                if it is None:
                    continue
                item_name = str(it.data(Qt.ItemDataRole.UserRole) or "")
                if item_name == sel_name or (sel_key and canonical_hole_key(item_name) == sel_key):
                    matched_row = row
                    break
            if matched_row >= 0:
                if self.hole_list.currentRow() != matched_row:
                    self.hole_list.setCurrentRow(matched_row)
                it = self.hole_list.item(matched_row)
                if it is not None:
                    self.hole_list.scrollToItem(it)
            else:
                self.hole_list.clearSelection()
                self.hole_list.setCurrentRow(-1)
        finally:
            self._syncing_list = False

    def _refresh_hole_combo(self, face: str) -> None:
        try:
            from connectivity_rules_io import canonical_hole_key
        except ImportError:
            canonical_hole_key = lambda x: str(x or "").strip().upper()
        used = {e["name"] for e in self.canvas.ellipses}
        used_keys = {canonical_hole_key(u) for u in used if canonical_hole_key(u)}
        c = theme_tokens()
        self.hole_combo.clear()
        self.hole_list.clear()
        names = hole_ids_for_face(self._rules, face)
        hole_numbers: Dict[str, int] = {}
        if not names and not self.canvas.ellipses:
            self.hole_combo.addItem("(no rule holes for this face)", userData="")
            self.canvas.hole_numbers = {}
            return
        rule_keys = set()
        if not names:
            self.hole_combo.addItem("(no rule holes for this face)", userData="")
        for idx, name in enumerate(names, start=1):
            hole_numbers[name] = idx
            ck = canonical_hole_key(name)
            if ck:
                rule_keys.add(ck)
                if ck not in hole_numbers:
                    hole_numbers[ck] = idx
            is_placed = name in used or (ck in used_keys)
            suffix = " — Placed" if is_placed else " — Missing"
            self.hole_combo.addItem(f"{name}{suffix}", userData=name)
            item = QListWidgetItem(f"#{idx}  {name}   ({'Placed' if is_placed else 'Unplaced'})")
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setIcon(make_svg_icon("check" if is_placed else "alert", c["pass"] if is_placed else c["warn"], 13))
            self.hole_list.addItem(item)
        # Also surface any orphan / duplicate ellipses not matching rule holes so operator can inspect/delete them
        seen_canon: Dict[str, int] = {}
        for e_idx, e in enumerate(self.canvas.ellipses):
            ename = str(e.get("name") or "").strip()
            eck = canonical_hole_key(ename)
            count = seen_canon.get(eck or ename, 0) + 1
            seen_canon[eck or ename] = count
            is_orphan = (ename not in names) and (not eck or eck not in rule_keys)
            if is_orphan or count > 1:
                tag = "Duplicate" if count > 1 else "Extra — not in rules"
                extra_item = QListWidgetItem(f"[!]  {ename or '?'}   ({tag})")
                extra_item.setData(Qt.ItemDataRole.UserRole, ename)
                extra_item.setData(Qt.ItemDataRole.UserRole + 1, e_idx)
                extra_item.setIcon(make_svg_icon("alert", c["warn"], 13))
                self.hole_list.addItem(extra_item)
        self.canvas.hole_numbers = hole_numbers
        self._sync_hole_list_selection()

    def _on_hole_list_clicked(self, item: QListWidgetItem) -> None:
        if self._busy_flag or self._syncing_list:
            return
        explicit_idx = item.data(Qt.ItemDataRole.UserRole + 1)
        if isinstance(explicit_idx, int) and 0 <= explicit_idx < len(self.canvas.ellipses):
            self.canvas.selected = explicit_idx
            self.canvas.place_name = None
            self.canvas.unsetCursor()
            self._update_readout()
            self.canvas.update()
            self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        name = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        if not name:
            return
        idx_combo = self.hole_combo.findData(name)
        if idx_combo >= 0:
            self.hole_combo.setCurrentIndex(idx_combo)
        self._on_place()

    def _on_hole_list_double_clicked(self, item: QListWidgetItem) -> None:
        if self._busy_flag:
            return
        name = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        if not name:
            return
        idx_combo = self.hole_combo.findData(name)
        if idx_combo >= 0:
            self.hole_combo.setCurrentIndex(idx_combo)
        existing = self._find_ellipse_index_for_name(name)
        if existing >= 0:
            self.canvas.selected = existing
            self.canvas.place_name = None
            self.canvas.unsetCursor()
            self.canvas.focus_ellipse(existing, zoom=2.5)
            self.status.setText(f"Focused on {name} (2.5×). Wheel to zoom · 0/F to fit.")
            self._update_readout()
            self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        self._on_place()

    def _mark_dirty(self) -> None:
        if self._loaded_face is not None:
            self._dirty = True

    def _revert_face_combo_to_loaded(self) -> None:
        if self._loaded_face is None:
            self.btn_save.setEnabled(False)
            return
        idx = self.face_combo.findData(self._loaded_face)
        if idx >= 0 and idx != self.face_combo.currentIndex():
            self.face_combo.blockSignals(True)
            self.face_combo.setCurrentIndex(idx)
            self.face_combo.blockSignals(False)
        self.btn_save.setEnabled(self._loaded_face == self._current_face())

    def _handle_failed_capture(self, face: str) -> None:
        """Never leave target face selected with previous face's frame/ellipses and Save ROIs active."""
        if self._loaded_face is not None and self._loaded_face != face:
            self._revert_face_combo_to_loaded()
            return
        if self._loaded_face is None:
            # Try loading existing saved reference snapshot + ellipses for offline editing if present
            path = self._roi_path(face)
            ref_path = os.path.join(os.path.dirname(path), face_ref_image_basename(face))
            fallback_frame = None
            if os.path.isfile(ref_path):
                try:
                    import cv2
                    img = cv2.imread(ref_path, cv2.IMREAD_COLOR)
                    if img is not None and img.size > 0:
                        fallback_frame = img
                except Exception:
                    fallback_frame = None
            if fallback_frame is not None:
                self._apply_captured_frame(face, fallback_frame, keep_ellipses=False)
                self.status.setText(f"Camera offline — loaded saved reference image for Face {face}.")
                return
            self.btn_save.setEnabled(False)

    def _confirm_discard_or_save_dirty(self) -> bool:
        """Return True if safe to proceed (saved or discarded), False if user cancelled."""
        if not self._dirty or not self._loaded_face:
            return True
        ans = QMessageBox.question(
            self,
            "Unsaved ROI changes",
            f"Face {self._loaded_face} has unsaved ROI changes.\n\nSave changes before continuing?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if ans == QMessageBox.StandardButton.Cancel:
            return False
        if ans == QMessageBox.StandardButton.Save:
            return self._save_face(self._loaded_face, quiet=True)
        self._dirty = False
        return True

    def _on_geometry_spin_changed(self) -> None:
        if self._syncing_spins or self._busy_flag:
            return
        e = self.canvas.selected_ellipse()
        if e is None:
            return
        e["cx"], e["cy"] = self.canvas._clamp_xy(self.spin_cx.value(), self.spin_cy.value())
        e["w"] = float(max(MIN_AXIS, self.spin_w.value()))
        e["h"] = float(max(MIN_AXIS, self.spin_h.value()))
        e["angle"] = float(self.spin_angle.value())
        self._mark_dirty()
        self.canvas.update()
        self._update_readout(sync_spins=True)

    def _on_face_changed(self) -> None:
        if self._busy_flag:
            return
        target = self._current_face()
        if self._loaded_face and target == self._loaded_face:
            return
        if not self._confirm_discard_or_save_dirty():
            self._revert_face_combo_to_loaded()
            return
        self._capture_current_face()

    def _capture_current_face(self, keep_ellipses: bool = False) -> None:
        face = self._current_face()
        if self._setup_mode:
            self._capture_setup_face(face, keep_ellipses=keep_ellipses)
            return
        cq = self._comm.get(face)
        if cq is None or self._snap_q is None:
            self.status.setText(f"Face {face} has no live worker.")
            QMessageBox.warning(self, "Edit hole ROIs", f"Face {face} is not running. Cameras were not killed.")
            self._handle_failed_capture(face)
            return
        self._set_busy(True, "Capturing snapshot…", f"Face {face}. Do not close the main window.")
        self.status.setText(f"Capturing Face {face}…")
        try:
            cq.put({"action": "snapshot"})
        except Exception as exc:
            self._set_busy(False)
            QMessageBox.warning(self, "Edit hole ROIs", f"Could not request snapshot: {exc}")
            self._handle_failed_capture(face)
            return
        msg = wait_worker_event(self._snap_q, face, "snapshot", SNAPSHOT_TIMEOUT_S)
        self._set_busy(False)
        if not msg or not msg.get("ok") or msg.get("frame") is None:
            self.status.setText("No frame — cameras are still running.")
            QMessageBox.warning(
                self,
                "Edit hole ROIs",
                f"No snapshot from Face {face} within {int(SNAPSHOT_TIMEOUT_S)}s.\n"
                "Cameras stay up. Try again after the tile shows a picture.",
            )
            self._handle_failed_capture(face)
            return
        self._apply_captured_frame(face, msg["frame"], keep_ellipses=keep_ellipses)

    def _capture_setup_face(self, face: str, keep_ellipses: bool = False) -> None:
        from PyQt6.QtWidgets import QApplication

        usb = self._usb_index(face)
        if usb is None:
            self.status.setText(f"Face {face} has no USB index. Assign camera faces first.")
            QMessageBox.warning(
                self,
                "Edit hole ROIs",
                f"Face {face} has no camera index. Assign camera faces first.",
            )
            self._handle_failed_capture(face)
            return
        self._set_busy(True, "Capturing snapshot…", f"Face {face} USB {usb}. Other cameras stay closed.")
        self.status.setText(f"Opening Face {face} (USB {usb})…")
        QApplication.processEvents()
        frame = grab_setup_snapshot(
            usb,
            self._config_dir,
            process_events=QApplication.processEvents,
        )
        self._set_busy(False)
        if frame is None:
            self.status.setText(f"No frame from Face {face}. Camera was released.")
            QMessageBox.warning(
                self,
                "Edit hole ROIs",
                f"Could not freeze Face {face} (USB {usb}).\n"
                "The camera was released. Check the cable, then try again.",
            )
            self._handle_failed_capture(face)
            return
        self._apply_captured_frame(face, frame, keep_ellipses=keep_ellipses)

    def _apply_captured_frame(self, face: str, frame, keep_ellipses: bool = False) -> None:
        h, w = frame.shape[:2]
        self._frame_size = (w, h)
        self.spin_cx.setRange(0, max(0, w - 1))
        self.spin_cy.setRange(0, max(0, h - 1))
        self._last_frame = frame.copy() if frame is not None else None
        self._loaded_face = str(face).upper()
        self.canvas.set_frame(frame)
        self.canvas.place_name = None
        self.canvas._drag = None
        path = self._roi_path(face)
        if not keep_ellipses:
            self._dirty = False
            self.canvas.reset_view()
            ellipses, calib_w, calib_h = _load_circles(path)
            if calib_w and calib_h and (calib_w != w or calib_h != h):
                scale = min(w / float(calib_w), h / float(calib_h))
                ox = (w - calib_w * scale) / 2.0
                oy = (h - calib_h * scale) / 2.0
                for e in ellipses:
                    e["cx"] = float(e["cx"]) * scale + ox
                    e["cy"] = float(e["cy"]) * scale + oy
                    e["w"] = max(MIN_AXIS, float(e["w"]) * scale)
                    e["h"] = max(MIN_AXIS, float(e["h"]) * scale)
            self.canvas.ellipses = ellipses
            self.canvas.selected = 0 if ellipses else -1
            self._refresh_hole_combo(face)
        released = "  ·  camera released" if self._setup_mode else ""
        n = len(self.canvas.ellipses)
        recap = "  ·  freeze recaptured" if keep_ellipses else ""
        self.status.setText(
            f"Face {face}  {w}×{h}  ·  {n} hole(s)  ·  {os.path.basename(path)}{released}{recap}"
        )
        self._update_readout()
        self.btn_save.setEnabled(self._loaded_face == self._current_face())
        self.canvas.update()
        self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)

    def _on_place(self) -> None:
        if self._busy_flag:
            return
        name = str(self.hole_combo.currentData() or "").strip()
        if not name:
            QMessageBox.information(self, "Edit hole ROIs", "Pick a hole name from the rule list.")
            return
        existing = self._find_ellipse_index_for_name(name)
        if existing >= 0:
            self.canvas.selected = existing
            self.canvas.place_name = None
            self.canvas.unsetCursor()
            self.status.setText(f"{name} is already placed — drag it onto the hole or adjust geometry.")
            self._update_readout()
            self.canvas.update()
            self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        r = int(round(self._default_placement_radius()))
        self.canvas.place_name = name
        self.canvas.setCursor(Qt.CursorShape.CrossCursor)
        self.status.setText(f"Click on the image to place {name} (r={r}px). Wheel to zoom · Esc cancels.")
        self.canvas.update()
        self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)

    def _unused_rule_names(self) -> List[str]:
        try:
            from connectivity_rules_io import canonical_hole_key
        except ImportError:
            canonical_hole_key = lambda x: str(x or "").strip().upper()
        used = {e["name"] for e in self.canvas.ellipses}
        used_keys = {canonical_hole_key(u) for u in used if canonical_hole_key(u)}
        return [
            n
            for n in hole_ids_for_face(self._rules, self._current_face())
            if n and n not in used and (not canonical_hole_key(n) or canonical_hole_key(n) not in used_keys)
        ]

    def _combo_hole_name(self) -> str:
        return str(self.hole_combo.currentData() or "").strip()

    def _on_add_at_cursor(self, x: float, y: float) -> None:
        if self._busy_flag or self._loaded_face is None:
            return
        name = self._combo_hole_name()
        if not name:
            unused = self._unused_rule_names()
            name = unused[0] if unused else ""
        if not name:
            self.status.setText("Pick a hole name from the rule list.")
            return
        existing = self._find_ellipse_index_for_name(name)
        if existing >= 0:
            unused = self._unused_rule_names()
            if not unused:
                self.canvas.selected = existing
                self.status.setText(f"{name} is already on this face — all rule holes are placed.")
                self._update_readout()
                self.canvas.update()
                return
            name = unused[0]
        cx, cy = self.canvas._clamp_xy(x, y)
        r = self._default_placement_radius()
        self.canvas.ellipses.append({
            "name": name,
            "cx": cx,
            "cy": cy,
            "w": r,
            "h": r,
            "angle": 0.0,
        })
        self.canvas.selected = len(self.canvas.ellipses) - 1
        self.canvas.place_name = None
        self.canvas.unsetCursor()
        self._mark_dirty()
        self._refresh_hole_combo(self._current_face())
        self.status.setText(
            f"Placed {name}. Drag to move; +/- width; [ ] height; arrows rotate."
        )
        self._update_readout()
        self.canvas.update()

    def _on_copy(self) -> None:
        if self._busy_flag or self.canvas.selected < 0:
            return
        unused = self._unused_rule_names()
        if not unused:
            self.status.setText("Cannot copy — every rule hole on this face is already placed.")
            return
        e = self.canvas.ellipses[self.canvas.selected]
        cx, cy = self.canvas._clamp_xy(float(e["cx"]) + 20.0, float(e["cy"]) + 20.0)
        self.canvas.ellipses.append({
            "name": unused[0],
            "cx": cx,
            "cy": cy,
            "w": float(e["w"]),
            "h": float(e["h"]),
            "angle": float(e.get("angle", 0) or 0),
        })
        self.canvas.selected = len(self.canvas.ellipses) - 1
        self._mark_dirty()
        self._refresh_hole_combo(self._current_face())
        self.status.setText(f"Copied as {unused[0]} (+20 px).")
        self._update_readout()
        self.canvas.update()

    def _on_recapture(self) -> None:
        if self._busy_flag:
            return
        self._capture_current_face(keep_ellipses=True)

    def _update_readout(self, sync_spins: bool = True) -> None:
        e = self.canvas.selected_ellipse()
        self._sync_hole_list_selection()
        if e is None:
            self.readout.setText("No selection")
            if sync_spins:
                self._syncing_spins = True
                for sp in (self.spin_cx, self.spin_cy, self.spin_w, self.spin_h, self.spin_angle):
                    sp.setEnabled(False)
                self._syncing_spins = False
            return
        cx = int(round(float(e["cx"])))
        cy = int(round(float(e["cy"])))
        w = int(round(float(e["w"])))
        h = int(round(float(e["h"])))
        ang = int(round(float(e.get("angle", 0) or 0)))
        self.readout.setText(f"{e.get('name') or '?'}   ({cx}, {cy})   w={w}  h={h}  {ang}°")
        if sync_spins:
            self._syncing_spins = True
            for sp, val in (
                (self.spin_cx, cx),
                (self.spin_cy, cy),
                (self.spin_w, w),
                (self.spin_h, h),
                (self.spin_angle, ang),
            ):
                sp.setEnabled(True)
                sp.setValue(val)
            self._syncing_spins = False

    def _on_delete(self) -> None:
        if self._busy_flag or self.canvas.selected < 0:
            return
        self.canvas._delete_selected()
        self._refresh_hole_combo(self._current_face())
        self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)

    def _save_reference_snapshot(self, face: str, roi_path: str) -> Optional[str]:
        """Atomically save ref_cam{idx}.png alongside hole_positions_cam{idx}.json."""
        if self._last_frame is None:
            return None
        ref_basename = face_ref_image_basename(face)
        ref_dir = os.path.dirname(roi_path) or "."
        os.makedirs(ref_dir, exist_ok=True)
        ref_path = os.path.join(ref_dir, ref_basename)
        tmp_path = os.path.join(ref_dir, f".{ref_basename}.tmp.png")
        try:
            wrote = False
            try:
                import cv2

                wrote = bool(cv2.imwrite(tmp_path, self._last_frame))
            except Exception:
                wrote = False
            if not wrote:
                qimg = _bgr_to_qimage(self._last_frame)
                wrote = bool(qimg.save(tmp_path, "PNG"))
            if not wrote or not os.path.isfile(tmp_path):
                return None
            os.replace(tmp_path, ref_path)
            return ref_basename
        except OSError:
            try:
                if os.path.isfile(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            return None

    def _save_face(self, face: str, quiet: bool = False) -> bool:
        if self._busy_flag:
            return False
        if self._loaded_face is None or self._loaded_face != str(face).upper():
            QMessageBox.warning(
                self,
                "Edit hole ROIs",
                f"Cannot save Face {face} because no valid snapshot/ROI set is loaded for this face.",
            )
            return False
        path = self._roi_path(face)
        w, h = self._frame_size
        busy_detail = (
            f"Saving Face {face}. Camera stays closed."
            if self._setup_mode
            else f"Saving Face {face} and reloading masks. Cameras stay open."
        )
        self._set_busy(True, "Applying ROIs…", busy_detail)
        try:
            if self.canvas.ellipses:
                ref_basename = self._save_reference_snapshot(face, path)
            else:
                ref_basename = None
                stale_ref = os.path.join(os.path.dirname(path) or ".", face_ref_image_basename(face))
                if os.path.isfile(stale_ref):
                    try:
                        os.remove(stale_ref)
                    except OSError:
                        pass
            _save_circles(path, self.canvas.ellipses, w, h, ref_image=ref_basename)
        except OSError as exc:
            self._set_busy(False)
            QMessageBox.critical(self, "Edit hole ROIs", f"Could not write:\n{path}\n{exc}")
            return False
        self._dirty = False
        self._refresh_hole_combo(face)
        cq = self._comm.get(face)
        if self._setup_mode or cq is None:
            self._set_busy(False)
            if not quiet:
                QMessageBox.information(
                    self,
                    "ROIs saved",
                    f"Saved {len(self.canvas.ellipses)} hole(s) for Face {face}.\n"
                    f"{path}\n\n"
                    "Start inspection when ready. Workers will load these hole ROIs.",
                )
            return True
        try:
            cq.put({"action": "reload_rois"})
        except Exception as exc:
            self._set_busy(False)
            if not quiet:
                QMessageBox.warning(
                    self,
                    "Saved on disk",
                    f"ROIs saved, but reload could not be sent ({exc}). "
                    "Restart the app if overlays are missing. Cameras were not killed.",
                )
            return True
        msg = wait_worker_event(self._snap_q, face, "reload_rois", APPLY_TIMEOUT_S)
        self._set_busy(False)
        if not quiet:
            if msg and msg.get("ok"):
                self.status.setText(f"Saved and reloaded {msg.get('rois', 0)} ROI(s) on Face {face}.")
            else:
                self.status.setText(f"Saved {path} — live worker will pick up changes shortly.")
        return True

    def _on_save(self) -> None:
        if self._busy_flag:
            return
        self._save_face(self._current_face(), quiet=False)

    def reject(self) -> None:
        if self._busy_flag:
            return
        if not self._confirm_discard_or_save_dirty():
            return
        super().reject()

    def closeEvent(self, event) -> None:
        if self._busy_flag:
            event.ignore()
            return
        if not self._confirm_discard_or_save_dirty():
            event.ignore()
            return
        super().closeEvent(event)
