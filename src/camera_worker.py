"""
Camera Worker Module

Handles individual camera capture in a separate process.
Loads ROIs from per-camera config files and outputs standardized
detection results via IPC queue.

Features:
- Auto-reconnect on camera disconnect
- Health status monitoring
- Standardized JSON output contract
"""

import cv2
import numpy as np
import os
import re
import json
import time
import sys
from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Any, Optional, Set, Tuple

try:
    from connectivity_rules_io import canonical_hole_key as _canonical_hole_key, normalize_hole_id as _normalize_hole_id
except ImportError:
    _canonical_hole_key = None
    _normalize_hole_id = None

from radiometry import (
    DEFAULT_RADIOMETRY_SETTINGS,
    RoiPatchSpec,
    apply_capture_props,
    build_roi_patch_specs,
    measure_roi_patch,
)
from manifold_tracker import (
    ManifoldTracker,
    TrackingState,
    shift_roi_patch_specs,
    transform_roi_geometry,
)

try:
    from config_loader import face_ref_image_basename as _face_ref_image_basename
except ImportError:
    def _face_ref_image_basename(face: str) -> str:
        letter = str(face).strip().upper()
        order = "ABCDEF"
        idx = order.index(letter) if letter in order else 0
        return f"ref_cam{idx}.png"


def _hole_key(value: Any) -> str:
    """Match a rule hole to the ring name without caring about case, mojibake, or aliases."""
    if _canonical_hole_key is not None:
        return _canonical_hole_key(value)
    text = str(value or "").strip().upper()
    text = text.replace("Ã˜", "Ø").replace("Ã¸", "Ø").replace("Ø", "DIA ")
    return " ".join(text.split())


def _clean_display_hole_id(value: Any) -> str:
    """Repair cp1252 mojibake in hole_id strings while preserving human-readable display text."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    return raw.replace("Ã˜", "Ø").replace("Ã¸", "Ø").replace("Ã\x98", "Ø")


def _cv2_safe_text(text: str) -> str:
    """OpenCV Hershey font only supports ASCII; render Ø as DIA so it never prints '?'."""
    return (
        str(text or "")
        .replace("Ã˜", "DIA ")
        .replace("Ã¸", "DIA ")
        .replace("Ø", "DIA ")
        .replace("ø", "DIA ")
        .replace("→", "->")
        .replace("°", "deg")
    )


_SR_NO_SUFFIX_RE = re.compile(r"\s*\(\s*SR\.?\s*NO\.?[^)]*\)", re.IGNORECASE)


def _compact_overlay_hole_label(hole_id: str) -> str:
    """Compact ASCII hole callout for active video pills (keeps full detail in side panel & tile header)."""
    s = _clean_display_hole_id(hole_id)
    s = _SR_NO_SUFFIX_RE.sub("", s).strip()
    return (
        s.replace("Ø", "D")
        .replace("ø", "D")
        .replace("→", "->")
        .replace("°", "deg")
    )


# HSV detection settings for green laser (Rejects white specular glare & 1-pixel noise)
GREEN_LASER_SETTINGS = {
    'hue_min': 35,
    'hue_max': 85,
    'sat_min': 70,
    'val_min': 100,
    'pixel_thresh': 8,
    'dominance_ratio': 1.3,
}

# Only treat a buffer as dead if it is essentially all zeros (USB underrun).
# Dim metal in workshop light often has mean < 8 and must still be shown.
_DEAD_FRAME_MAX = 1.5


def _fourcc_name(value: float) -> str:
    try:
        v = int(value)
        chars = "".join(chr((v >> (8 * i)) & 0xFF) for i in range(4))
        if all(32 <= ord(c) < 127 for c in chars):
            return chars
        return f"0x{v:08x}"
    except Exception:
        return "?"


def _frame_quality(frame: Optional[np.ndarray]) -> Tuple[str, Dict[str, float]]:
    """Classify a buffer: ok / dead_* / corrupt_*. Stats are for logs."""
    stats: Dict[str, float] = {
        "mean": -1.0,
        "max": -1.0,
        "val_mean": -1.0,
        "neon": -1.0,
        "chroma_rows": -1.0,
        "w": 0.0,
        "h": 0.0,
    }
    if frame is None or getattr(frame, "size", 0) == 0:
        return "dead_empty", stats
    try:
        stats["h"] = float(frame.shape[0])
        stats["w"] = float(frame.shape[1])
        stats["max"] = float(np.max(frame))
        stats["mean"] = float(np.mean(frame))
        if stats["max"] < _DEAD_FRAME_MAX:
            return "dead_black", stats
        small = cv2.resize(frame, (80, 60), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        sat = hsv[:, :, 1]
        val = hsv[:, :, 2]
        stats["val_mean"] = float(val.mean())
        stats["neon"] = float(((sat > 160) & (val > 30)).mean())
        g = small[:, :, 1].astype(np.int16)
        r = small[:, :, 2].astype(np.int16)
        row_chroma = np.abs(g - r).mean(axis=1)
        stats["chroma_rows"] = float((row_chroma > 45).mean())
        # Require horizontal chroma striping so legitimate dark short-exposure
        # frames containing a bright green JD-303 spot are not dropped as garbage.
        if stats["val_mean"] < 40.0 and stats["neon"] > 0.025 and stats["chroma_rows"] > 0.08:
            return "corrupt_neon_dark", stats
        if stats["neon"] > 0.12 and stats["chroma_rows"] > 0.10:
            return "corrupt_neon", stats
        if stats["chroma_rows"] > 0.30:
            return "corrupt_chroma_stripes", stats
        return "ok", stats
    except Exception as exc:
        stats["error"] = -1.0
        return f"quality_error:{exc}", stats


def _frame_is_dead(frame: Optional[np.ndarray]) -> bool:
    reason, _ = _frame_quality(frame)
    return reason.startswith("dead_")


def _frame_is_corrupt(frame: Optional[np.ndarray]) -> bool:
    reason, _ = _frame_quality(frame)
    return reason.startswith("corrupt_")


def _fmt_stats(stats: Dict[str, float]) -> str:
    return (
        f"mean={stats.get('mean', -1):.1f} val={stats.get('val_mean', -1):.1f} "
        f"max={stats.get('max', -1):.0f} neon={stats.get('neon', -1):.3f} "
        f"chroma={stats.get('chroma_rows', -1):.3f} "
        f"{int(stats.get('w', 0))}x{int(stats.get('h', 0))}"
    )


class _CamTrace:
    """Per-face diagnostic log: console + logs/camera_face_X.log (flushed)."""

    def __init__(self, face: str, log_dir: str):
        self.face = face
        os.makedirs(log_dir, exist_ok=True)
        self.path = os.path.join(log_dir, f"camera_face_{face}.log")
        self._fp = open(self.path, "a", encoding="utf-8")
        self.n: Dict[str, int] = defaultdict(int)
        self.emit(f"=== trace open file={self.path} pid={os.getpid()} ===")

    def emit(self, msg: str) -> None:
        line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} [CAM_{self.face}] {msg}"
        print(line, flush=True)
        try:
            self._fp.write(line + "\n")
            self._fp.flush()
        except Exception:
            pass

    def bump(self, key: str) -> int:
        self.n[key] += 1
        return self.n[key]

    def maybe(self, key: str, msg: str, first: int = 3, every: int = 25) -> int:
        n = self.bump(key)
        if n <= first or n % every == 0:
            self.emit(f"{msg} (count={n})")
        return n

    def close(self) -> None:
        try:
            self.emit("=== trace close ===")
            self._fp.close()
        except Exception:
            pass


class CameraWorker:
    """
    Manages a single camera's capture and detection loop.
    Designed to run in a separate process.
    """
    
    def __init__(self, usb_index: int, face: str, config_file: str,
                 result_queue, control_event, display_queue=None,
                 capture_settings: Optional[Dict[str, Any]] = None,
                 hub_id: Optional[int] = None,
                 open_semaphore=None,
                 command_queue=None,
                 ready_queue=None,
                 snapshot_queue=None):
        """
        Args:
            usb_index: USB camera index (0-5)
            face: Manifold face this camera views (A-F)
            config_file: Path to hole positions JSON
            result_queue: Multiprocessing queue for detection results
            control_event: Event to signal shutdown
            display_queue: Optional queue for frames to display
            snapshot_queue: Optional queue for snapshot / reload_rois acks (no extra VideoCapture)
        """
        self.usb_index = usb_index
        self.face = face
        self.config_file = config_file
        self.result_queue = result_queue
        self.control_event = control_event
        self.display_queue = display_queue
        self.capture_settings = capture_settings or {}
        self.hub_id = hub_id
        self.open_semaphore = open_semaphore
        self.command_queue = command_queue
        self.ready_queue = ready_queue
        self.snapshot_queue = snapshot_queue
        log_dir = str(self.capture_settings.get("log_dir") or "")
        if not log_dir:
            log_dir = os.path.abspath(os.path.join(os.path.dirname(self.config_file), "..", "..", "logs"))
        self.trace = _CamTrace(self.face, log_dir)
        self.trace.emit(
            f"worker init usb={self.usb_index} hub={self.hub_id} "
            f"target_fps={self.capture_settings.get('target_fps')} "
            f"config={self.config_file}"
        )
        
        # State
        self.cap = None
        self.rois = []
        self.target_hole_id = None  # Hole ID to highlight as next target
        self.highlight_inputs: Set[str] = set()
        self.highlight_outputs: Set[str] = set()
        self.is_connected = False
        self.reconnect_attempts = 0
        self._gave_up = False
        self._ready_emitted = False
        # Robust mode settings
        self.robust_mode = bool(self.capture_settings.get("robust_mode", False))
        self.max_read_retries = int(self.capture_settings.get("max_read_retries", 3))
        self.max_reconnect_attempts = int(self.capture_settings.get("max_reconnect_attempts", 8))
        self.min_width = int(self.capture_settings.get("min_width", 0))
        self.reconnect_backoff_s = float(self.capture_settings.get("reconnect_cooldown", 1.0))
        self.reconnect_backoff_initial = self.reconnect_backoff_s
        self.reconnect_backoff_max_s = 10.0
        # Frame throttling settings
        self.target_fps = float(self.capture_settings.get("target_fps", 15))
        self.reject_high_res = bool(self.capture_settings.get("reject_high_res", False))
        self.reject_high_fps = bool(self.capture_settings.get("reject_high_fps", False))
        self.frame_interval = 1.0 / self.target_fps if self.target_fps > 0 else 0
        self.last_process_time = 0
        self.display_fps = float(self.capture_settings.get("display_fps", self.target_fps or 5))
        self.display_interval = 1.0 / self.display_fps if self.display_fps > 0 else 0
        self.last_display_time = 0
        self._roi_scale = (1.0, 1.0)
        self._roi_origin = (0.0, 0.0)
        self._roi_calib = (
            int(self.capture_settings.get("roi_calib_width", 640)),
            int(self.capture_settings.get("roi_calib_height", 480)),
        )
        # Detection settings (merge legacy green-laser keys + radiometry defaults)
        self.detection_settings = {**DEFAULT_RADIOMETRY_SETTINGS, **GREEN_LASER_SETTINGS}
        # Pre-computed HSV bounds (set once, reuse every frame)
        s = self.detection_settings
        self._lower_green = np.array([s['hue_min'], s['sat_min'], s['val_min']], dtype=np.uint8)
        self._upper_green = np.array([s['hue_max'], 255, 255], dtype=np.uint8)
        
        # Pre-computed tight-bbox ROI specs (built once after first frame size is known)
        self.roi_specs: Dict[str, RoiPatchSpec] = {}
        self._base_roi_specs: Dict[str, RoiPatchSpec] = {}
        self.roi_masks: Dict[str, np.ndarray] = {}
        self.roi_mask_bools: Dict[str, np.ndarray] = {}  # legacy dict (populated lazily if needed)
        self._masks_built = False
        self._frame_size: Optional[Tuple[int, int]] = None  # (h, w)
        self._capture_props_report: Dict[str, Any] = {}

        # Real-time laser-immune rigid manifold offset tracking
        self.tracker = ManifoldTracker(
            enabled=bool(self.capture_settings.get("tracking_enabled", True))
        )
        self._ref_image_bgr: Optional[np.ndarray] = None
        self._ref_image_path: Optional[str] = None
        self._active_track_offset: Tuple[float, float, float] = (0.0, 0.0, 0.0)
        self._last_tracking_state: TrackingState = TrackingState(
            enabled=self.tracker.enabled,
            state="off" if not self.tracker.enabled else "no_ref",
        )
        self._last_track_time: float = 0.0
        self._track_frame_counter: int = 0
        
        # Display frame size (960x600 avoids 2x upscaling blur in Focus/Solo tiles while keeping IPC compact)
        self.display_size = (
            int(self.capture_settings.get("display_width", 960)),
            int(self.capture_settings.get("display_height", 600)),
        )
        self.last_detections = []  # Store last detections for display overlay
        
        # Health metrics
        self.frame_count = 0
        self.last_frame_time = 0
        self.fps_actual = 0
        self._last_good: Optional[np.ndarray] = None
        self._gave_up_at = 0.0
        
        # Detection history for temporal stability
        self.detection_history: Dict[str, List[bool]] = {}
        self.min_stable_frames = int(self.capture_settings.get("min_stable_frames", 2))
    
    def load_rois(self) -> bool:
        """Load ROI definitions from config file."""
        if not os.path.exists(self.config_file):
            self.trace.emit(f"Warning: Config not found: {self.config_file}")
            return False
        
        try:
            with open(self.config_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            raw_circles = data.get('circles', [])
            calib_w = data.get('calib_width')
            calib_h = data.get('calib_height')
            if calib_w and calib_h:
                self._roi_calib = (int(calib_w), int(calib_h))
            self.rois = []
            self.detection_history = {}
            
            for i, c in enumerate(raw_circles):
                if isinstance(c, list):
                    # Old format: [cx, cy, r]
                    if len(c) < 3:
                        continue
                    name = f"H{i+1}"
                    cx, cy, r = c[0], c[1], c[2]
                    w, h, angle = r, r, 0
                elif isinstance(c, dict):
                    # New format: {'name': 'A1', 'coords': [cx, cy, r], 'w': .., 'h': .., 'angle': ..}
                    coords = c.get('coords') or []
                    if len(coords) < 2:
                        continue
                    name = _clean_display_hole_id(c.get('name', f"H{i+1}"))
                    cx, cy = coords[0], coords[1]
                    r = coords[2] if len(coords) > 2 else 8
                    w = c.get('w', r)
                    h = c.get('h', r)
                    angle = c.get('angle', 0)
                else:
                    continue
                
                self.rois.append({
                    'roi_id': f"{self.face}_{name}",
                    'hole_id': name,
                    'cx': cx,
                    'cy': cy,
                    'radius': r,
                    'w': w,
                    'h': h,
                    'angle': angle
                })
                
                # Initialize detection history
                self.detection_history[name] = []

            # Load sibling reference image (ref_cam{idx}.png or data["ref_image"]) for offset tracking
            cfg_dir = os.path.dirname(os.path.abspath(self.config_file))
            ref_name = data.get("ref_image") or _face_ref_image_basename(self.face)
            ref_path = ref_name if os.path.isabs(str(ref_name)) else os.path.join(cfg_dir, str(ref_name))
            self._ref_image_path = ref_path
            self._ref_image_bgr = None
            if self.rois and os.path.isfile(ref_path):
                ref_img = cv2.imread(ref_path, cv2.IMREAD_COLOR)
                if ref_img is not None and ref_img.size > 0:
                    self._ref_image_bgr = ref_img
                    self.trace.emit(
                        f"Loaded tracking reference {ref_path} "
                        f"({ref_img.shape[1]}x{ref_img.shape[0]})"
                    )
            if self._ref_image_bgr is None:
                self.tracker.clear_reference()
            self._active_track_offset = (0.0, 0.0, 0.0)
            self._base_roi_specs = {}
            self._last_track_time = 0.0

            self.trace.emit(f"Loaded {len(self.rois)} ROIs from {self.config_file}")
            self._masks_built = False  # Force mask rebuild on next frame
            return True
            
        except Exception as e:
            self.trace.emit(f"Error loading config: {e}")
            return False

    def _sync_roi_scale(self, frame_w: int, frame_h: int) -> None:
        """Map saved pixels onto the live frame with one scale, no stretch.

        A freeze saved at the live size stays 1:1. A different size is fitted
        and centered, so a ring does not slide off the hole it was drawn on.
        """
        calib_w, calib_h = self._roi_calib
        if not calib_w or not calib_h or (calib_w == frame_w and calib_h == frame_h):
            self._roi_scale = (1.0, 1.0)
            self._roi_origin = (0.0, 0.0)
            return
        scale = min(frame_w / float(calib_w), frame_h / float(calib_h))
        used_w = calib_w * scale
        used_h = calib_h * scale
        self._roi_scale = (scale, scale)
        self._roi_origin = ((frame_w - used_w) / 2.0, (frame_h - used_h) / 2.0)

    def _scaled_roi(self, roi: Dict[str, Any], apply_tracking: bool = True) -> Tuple[int, int, int, int, float]:
        sx, sy = self._roi_scale
        ox, oy = self._roi_origin
        cx = int(round(roi["cx"] * sx + ox))
        cy = int(round(roi["cy"] * sy + oy))
        w = max(1, int(round(roi.get("w", roi.get("radius", 20)) * sx)))
        h = max(1, int(round(roi.get("h", roi.get("radius", 20)) * sy)))
        angle = float(roi.get("angle", 0))
        if apply_tracking and self._frame_size is not None:
            dx, dy, dtheta = self._active_track_offset
            if abs(dx) >= 0.5 or abs(dy) >= 0.5 or abs(dtheta) >= 0.05:
                fh, fw = self._frame_size
                cx, cy, w, h, angle = transform_roi_geometry(
                    cx, cy, w, h, angle, dx, dy, dtheta, fw / 2.0, fh / 2.0
                )
        return cx, cy, w, h, float(angle)

    def _apply_active_tracking_offset(self, dx: float, dy: float, dtheta: float) -> None:
        """Apply a quantized rigid offset to active ROI specs using fast shift when rotation is negligible."""
        self._active_track_offset = (float(dx), float(dy), float(dtheta))
        if self._frame_size is None or not self._base_roi_specs:
            return
        fh, fw = self._frame_size
        if abs(dx) < 0.5 and abs(dy) < 0.5 and abs(dtheta) < 0.25:
            self.roi_specs = dict(self._base_roi_specs)
            return
        if abs(dtheta) < 0.25:
            shifted = shift_roi_patch_specs(
                self._base_roi_specs, int(round(dx)), int(round(dy)), fh, fw
            )
            if shifted is not None:
                self.roi_specs = shifted
                return
        self.roi_specs = build_roi_patch_specs(
            self.rois, fh, fw, scale_fn=lambda r: self._scaled_roi(r, apply_tracking=True)
        )

    def _build_roi_masks(self, frame_h: int, frame_w: int):
        """Pre-compute tight-bbox ROI patch specs once when frame size is known."""
        self.roi_masks = {}
        self.roi_mask_bools = {}
        self._frame_size = (frame_h, frame_w)
        self._sync_roi_scale(frame_w, frame_h)
        base_specs = build_roi_patch_specs(
            self.rois, frame_h, frame_w, scale_fn=lambda r: self._scaled_roi(r, apply_tracking=False)
        )
        self._base_roi_specs = dict(base_specs)
        self.roi_specs = dict(base_specs)
        self._masks_built = True

        if self._ref_image_bgr is not None:
            ref_img = self._ref_image_bgr
            if ref_img.shape[0] != frame_h or ref_img.shape[1] != frame_w:
                ref_img = cv2.resize(ref_img, (frame_w, frame_h), interpolation=cv2.INTER_AREA)
            base_rois_scaled = [self._scaled_roi(r, apply_tracking=False) for r in self.rois]
            self.tracker.set_reference(ref_img, rois_scaled=base_rois_scaled)
            self._last_tracking_state = TrackingState(
                enabled=self.tracker.enabled,
                state="off" if not self.tracker.enabled else "locked",
                dx=0.0,
                dy=0.0,
                dtheta_deg=0.0,
                confidence=1.0 if self.tracker.enabled else 0.0,
                inliers=0,
                method="none",
            )
        else:
            self.tracker.clear_reference()
            self._last_tracking_state = TrackingState(
                enabled=self.tracker.enabled,
                state="off" if not self.tracker.enabled else "no_ref",
            )

        if self._active_track_offset != (0.0, 0.0, 0.0):
            self._apply_active_tracking_offset(*self._active_track_offset)

        self.trace.emit(
            f"Built {len(self.roi_specs)} ROI patch specs "
            f"({frame_w}x{frame_h}, scale {self._roi_scale[0]:.2f}x{self._roi_scale[1]:.2f}, "
            f"tracker_ref={self.tracker.has_reference})"
        )

    def _update_tracking(
        self,
        frame: np.ndarray,
        is_held_frame: bool = False,
        frame_ok: bool = True,
        force: bool = False,
    ) -> TrackingState:
        """
        Throttled (~2 Hz) rigid manifold offset update. Runs before process_frame()
        in the worker loop so per-frame radiometry stays untouched and < 5 ms.
        """
        if frame is None or getattr(frame, "size", 0) == 0:
            return self._last_tracking_state

        fh, fw = frame.shape[:2]
        if not self._masks_built or self._frame_size != (fh, fw):
            self._build_roi_masks(fh, fw)

        if not self.tracker.enabled:
            self._last_tracking_state = TrackingState(enabled=False, state="off")
            return self._last_tracking_state

        if not self.tracker.has_reference:
            self._last_tracking_state = TrackingState(enabled=True, state="no_ref")
            return self._last_tracking_state

        now = time.monotonic()
        self._track_frame_counter += 1
        if not force and self._last_track_time > 0.0 and (now - self._last_track_time) < 0.45:
            return self._last_tracking_state
        self._last_track_time = now

        laser_active = any(bool(d.get("raw_detection")) for d in self.last_detections)
        try:
            state = self.tracker.update(
                frame,
                laser_active=laser_active,
                is_held=bool(is_held_frame),
                frame_ok=bool(frame_ok),
            )
            self._last_tracking_state = state

            if state.state == "locked":
                cur_dx, cur_dy, cur_dt = self._active_track_offset
                q_dx = float(round(state.dx))
                q_dy = float(round(state.dy))
                q_dt = 0.0 if abs(state.dtheta_deg) < 0.25 else round(state.dtheta_deg * 4.0) / 4.0
                if (
                    abs(q_dx - cur_dx) >= 1.0
                    or abs(q_dy - cur_dy) >= 1.0
                    or abs(q_dt - cur_dt) >= 0.25
                ):
                    self._apply_active_tracking_offset(q_dx, q_dy, q_dt)
        except Exception as exc:
            self.trace.maybe("track_exc", f"tracking error: {exc!r}", first=5, every=25)
            return self._last_tracking_state

        return state

    def detect_green_laser_in_roi(self, green_mask, b_ch, g_ch, r_ch, roi):
        """
        Legacy per-ROI green-laser detector preserved for direct callers/tests.
        Evaluates inside the tight precomputed ROI bbox patch.

        Returns:
            (detected: bool, confidence: float, pixel_count: int, max_intensity: float)
        """
        hole_id = roi['hole_id']
        spec = self.roi_specs.get(hole_id)
        if spec is None:
            return False, 0.0, 0, 0.0

        gm_crop = green_mask[spec.y0:spec.y1, spec.x0:spec.x1]
        if gm_crop.shape != spec.core_mask.shape:
            return False, 0.0, 0, 0.0

        green_px_bool = (gm_crop > 0) & spec.core_mask
        pixel_count = int(green_px_bool.sum())

        settings = self.detection_settings
        base_thresh = max(1, int(settings.get('pixel_thresh', 8)))
        if settings.get('scale_aware_gate', True):
            pixel_thresh = max(
                base_thresh,
                int(round(float(settings.get('min_fill_fraction', 0.0025)) * spec.area_px)),
            )
        else:
            pixel_thresh = base_thresh
        dom_thresh = float(settings.get('dominance_ratio', 1.3))
        bright_thresh = float(settings.get('min_bright_green', 130.0))

        if pixel_count > 0:
            g_val = g_ch[spec.y0:spec.y1, spec.x0:spec.x1][green_px_bool].astype(float)
            r_val = r_ch[spec.y0:spec.y1, spec.x0:spec.x1][green_px_bool].astype(float)
            b_val = b_ch[spec.y0:spec.y1, spec.x0:spec.x1][green_px_bool].astype(float)
            max_green = float(np.max(g_val))
            rb_avg = np.maximum(1.0, (r_val + b_val) / 2.0)
            dominance_ratio = float(np.max(g_val / rb_avg)) if max_green > 0 else 0.0
        else:
            max_green = 0.0
            dominance_ratio = 0.0

        has_enough_green = pixel_count >= pixel_thresh
        has_bright_green = max_green >= bright_thresh
        has_green_dominant = dominance_ratio >= dom_thresh
        detected = has_enough_green and has_bright_green and has_green_dominant

        pixel_score = min(1.0, pixel_count / (pixel_thresh * 3))
        intensity_score = min(1.0, max_green / 255.0)
        dominance_score = min(1.0, dominance_ratio / (dom_thresh * 2))
        confidence = (pixel_score * 0.3 + intensity_score * 0.4 + dominance_score * 0.3)
        if not detected:
            confidence = min(confidence, 0.49)

        return detected, round(confidence, 3), pixel_count, round(max_green, 1)
    
    def connect(self) -> bool:
        """Attempt to connect to the camera."""
        try:
            backend_name = str(self.capture_settings.get("backend", "auto")).lower().strip()
            allow_fallback = bool(self.capture_settings.get("allow_backend_fallback", True))
            if backend_name in {"auto", "default", ""}:
                if sys.platform == "darwin":
                    backend_candidates = [("avfoundation", cv2.CAP_AVFOUNDATION), ("any", cv2.CAP_ANY)]
                elif sys.platform == "win32":
                    # Prefer DirectShow so indices match camera_indexer / CAP_DSHOW.
                    backend_candidates = [("dshow", cv2.CAP_DSHOW), ("msmf", cv2.CAP_MSMF), ("any", cv2.CAP_ANY)]
                else:
                    backend_candidates = [("v4l2", cv2.CAP_V4L2), ("any", cv2.CAP_ANY)]
            elif backend_name in {"avfoundation", "avf"}:
                # Try AVFoundation first; fall back to CAP_ANY if index 0 fails (e.g. no device, or in use)
                backend_candidates = [("avfoundation", cv2.CAP_AVFOUNDATION), ("any", cv2.CAP_ANY)]
            elif backend_name == "ffmpeg":
                backend_candidates = [("ffmpeg", cv2.CAP_FFMPEG)]
            elif backend_name == "msmf":
                backend_candidates = [("msmf", cv2.CAP_MSMF)]
                if allow_fallback and sys.platform == "win32":
                    backend_candidates += [("dshow", cv2.CAP_DSHOW), ("any", cv2.CAP_ANY)]
            elif backend_name == "dshow":
                backend_candidates = [("dshow", cv2.CAP_DSHOW)]
                if allow_fallback and sys.platform == "win32":
                    # MSMF as last resort only — index order can differ from DSHOW.
                    backend_candidates += [("msmf", cv2.CAP_MSMF), ("any", cv2.CAP_ANY)]
            elif backend_name == "v4l2":
                backend_candidates = [("v4l2", cv2.CAP_V4L2)]
            else:
                backend_candidates = [("any", cv2.CAP_ANY)]

            used_backend_name = None
            used_fourcc = None
            if self.open_semaphore is not None:
                self.open_semaphore.acquire()
            try:
                presets = self.capture_settings.get("presets")
                if not presets:
                    presets = [self.capture_settings]
                warmup_reads = int(self.capture_settings.get("warmup_reads", 1))
                settle_s = float(self.capture_settings.get("open_settle_s", 1.0))

                self.cap = None
                # Use stable device_path if set (e.g. /dev/v4l/by-path/... on Linux), else usb_index
                open_target = self.capture_settings.get("device_path") or self.usb_index
                for preset in presets:
                    for name, backend in backend_candidates:
                        width = preset.get("width")
                        height = preset.get("height")
                        fps = preset.get("fps")
                        fourcc = preset.get("fourcc")
                        self.trace.emit(
                            f"try open target={open_target} backend={name} "
                            f"want={width}x{height}@{fps} fourcc={fourcc or 'native'}"
                        )
                        cap = cv2.VideoCapture(open_target, backend)
                        if not cap.isOpened():
                            self.trace.emit(f"open FAILED isOpened=false backend={name} target={open_target}")
                            cap.release()
                            continue

                        # Apply preset properties. On Windows DirectShow, set FOURCC
                        # before width/height so the driver renegotiates once onto a
                        # bandwidth-friendly format (MJPG) instead of default YUY2.
                        if fourcc:
                            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*str(fourcc)))
                        if width:
                            cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(width))
                        if height:
                            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(height))
                        if fps:
                            cap.set(cv2.CAP_PROP_FPS, float(fps))
                            cap.set(cv2.CAP_PROP_FPS, float(fps))

                        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

                        actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                        actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                        actual_fps = cap.get(cv2.CAP_PROP_FPS)
                        self.trace.emit(
                            f"negotiated {actual_w}x{actual_h} fps={actual_fps:.2f} "
                            f"fourcc={_fourcc_name(cap.get(cv2.CAP_PROP_FOURCC))} "
                            f"buf={int(cap.get(cv2.CAP_PROP_BUFFERSIZE))}"
                        )

                        live = None
                        saw_zero_buffer = False
                        warmup_ok = 0
                        warmup_fail = 0
                        last_q = "none"
                        last_stats: Dict[str, float] = {}
                        for _ in range(max(1, warmup_reads)):
                            ok, frame = cap.read()
                            if not ok or frame is None:
                                warmup_fail += 1
                                time.sleep(0.08)
                                continue
                            last_q, last_stats = _frame_quality(frame)
                            if last_q.startswith("dead_"):
                                saw_zero_buffer = True
                                warmup_fail += 1
                                time.sleep(0.05)
                                continue
                            warmup_ok += 1
                            live = frame
                            break
                        if live is None:
                            reason = "all-zero buffers" if saw_zero_buffer else "no frames"
                            self.trace.emit(
                                f"warmup FAIL ({reason}) reads_ok={warmup_ok} reads_fail={warmup_fail} "
                                f"last={last_q} {_fmt_stats(last_stats)} — next format"
                            )
                            cap.release()
                            continue
                        self.trace.emit(
                            f"warmup OK after {warmup_ok + warmup_fail} reads "
                            f"last={last_q} {_fmt_stats(last_stats)}"
                        )

                        actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                        actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                        actual_fps = cap.get(cv2.CAP_PROP_FPS)

                        if self.min_width and actual_w and actual_w < self.min_width:
                            self.trace.emit(
                                f"Rejecting {actual_w}x{actual_h} (need width ≥ {self.min_width})"
                            )
                            cap.release()
                            continue

                        # Reject cameras that stay at high resolution (USB bandwidth issue)
                        if self.reject_high_res and actual_w > 640:
                            self.trace.emit(f"Rejecting {actual_w}x{actual_h} - resolution too high (need ≤640)")
                            cap.release()
                            continue

                        # Reject cameras that report excessively high FPS
                        if self.reject_high_fps and actual_fps > 30:
                            self.trace.emit(f"Rejecting @ {actual_fps}fps - FPS too high (need ≤30)")
                            cap.release()
                            continue

                        self.cap = cap
                        if live is not None:
                            if len(live.shape) == 2:
                                live = cv2.cvtColor(live, cv2.COLOR_GRAY2BGR)
                            elif live.shape[2] == 4:
                                live = cv2.cvtColor(live, cv2.COLOR_BGRA2BGR)
                            self._last_good = live.copy()
                        used_backend_name = name
                        used_fourcc = fourcc
                        self._used_backend_name = name
                        break
                    if self.cap is not None and self.cap.isOpened():
                        break

                # Settle delay — let the USB stack fully establish the connection
                # before the next camera tries to open on the same hub.
                if self.cap is not None and self.cap.isOpened() and settle_s > 0:
                    time.sleep(settle_s)
            finally:
                if self.open_semaphore is not None:
                    self.open_semaphore.release()
            
            if self.cap is not None and self.cap.isOpened():
                self.is_connected = True
                self.reconnect_attempts = 0
                self.reconnect_backoff_s = 0.5
                if self.target_fps > 0:
                    self.cap.set(cv2.CAP_PROP_FPS, float(self.target_fps))
                # Apply optional UVC exposure/gain/WB locks AFTER warmup so DirectShow/V4L2
                # filter graphs keep them instead of resetting during negotiation.
                self._capture_props_report = apply_capture_props(
                    self.cap,
                    self.capture_settings,
                    used_backend_name or backend_name,
                )
                if self._capture_props_report.get("requested"):
                    self.trace.emit(
                        f"UVC props applied={self._capture_props_report.get('applied')} "
                        f"req={self._capture_props_report.get('requested')} "
                        f"readback={self._capture_props_report.get('readback')} "
                        f"warn={self._capture_props_report.get('warnings')}"
                    )
                actual_w = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                actual_h = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                actual_fps = self.cap.get(cv2.CAP_PROP_FPS)
                open_desc = self.capture_settings.get("device_path") or f"USB {self.usb_index}"
                reported_fourcc = _fourcc_name(self.cap.get(cv2.CAP_PROP_FOURCC))
                self.trace.emit(
                    f"CONNECTED {open_desc} {actual_w}x{actual_h} "
                    f"reported_fps={actual_fps:.2f} backend={used_backend_name or backend_name} "
                    f"req_fourcc={used_fourcc or 'native'} got_fourcc={reported_fourcc}"
                )
                return True
            else:
                open_desc = self.capture_settings.get("device_path") or f"USB index {self.usb_index}"
                tried = ",".join(n for n, _ in backend_candidates)
                self.trace.emit(
                    f"FAILED open {open_desc} requested={backend_name} tried={tried}"
                )
                return False
                
        except Exception as e:
            self.trace.emit(f"Connection error: {e}")
            if self.cap is not None:
                try:
                    self.cap.release()
                except Exception:
                    pass
                self.cap = None
            return False
    
    def reconnect(self) -> bool:
        """Attempt to reconnect after disconnect."""
        self.reconnect_attempts += 1
        self.trace.emit(
            f"reconnect attempt {self.reconnect_attempts} backoff={self.reconnect_backoff_s:.1f}s"
        )
        
        # Release old capture and wait for OS to fully release device
        if self.cap:
            self.cap.release()
            self.cap = None
            # Extra delay to ensure OS releases the camera device
            time.sleep(0.3)
        
        time.sleep(self.reconnect_backoff_s)
        success = self.connect()
        if not success:
            self.reconnect_backoff_s = min(
                self.reconnect_backoff_s * 1.5,
                self.reconnect_backoff_max_s
            )
            if self.reconnect_attempts >= self.max_reconnect_attempts:
                self._gave_up = True
                self._gave_up_at = time.time()
                self.trace.emit(
                    f"giving up after {self.reconnect_attempts} failed opens; retry in 45s"
                )
        else:
            # Reset backoff on success
            self.reconnect_backoff_s = self.reconnect_backoff_initial
            self._gave_up = False
        return success
    
    def process_frame(self, frame: np.ndarray, is_held_frame: bool = False) -> Dict[str, Any]:
        """
        Process a single frame, detect lasers in all ROIs, and compute
        LUT-linearized radiometric + halo telemetry inside tight ROI patches.
        
        Returns:
            Detection result dict matching PRD contract + additive 'telemetry'
            and 'is_held_frame' keys.
        """
        timestamp = datetime.now()
        h, w = frame.shape[:2]
        
        # Build tight-bbox ROI patch specs on first frame (or if frame size changes)
        if not self._masks_built or self._frame_size != (h, w):
            self._build_roi_masks(h, w)
        
        detections = []
        
        for roi in self.rois:
            hole_id = roi['hole_id']
            spec = self.roi_specs.get(hole_id)
            if spec is not None:
                detected, confidence, pixels, intensity, telemetry = measure_roi_patch(
                    frame,
                    spec,
                    self.detection_settings,
                    self._lower_green,
                    self._upper_green,
                )
            else:
                detected, confidence, pixels, intensity, telemetry = False, 0.0, 0, 0.0, {}
            
            # Update detection history for temporal stability
            history = self.detection_history.get(hole_id, [])
            history.append(detected)
            if len(history) > self.min_stable_frames:
                history = history[-self.min_stable_frames:]
            self.detection_history[hole_id] = history
            
            # Check stability: laser must be detected for N consecutive frames
            stable_detection = len(history) >= self.min_stable_frames and all(history)
            stable_frames = sum(history)
            
            detections.append({
                'roi_id': roi['roi_id'],
                'hole_id': hole_id,
                'laser': stable_detection,
                'raw_detection': detected,
                'confidence': confidence,
                'stable_frames': stable_frames,
                'intensity': intensity,
                'pixels': pixels,
                'telemetry': telemetry,
            })
        
        # Build output contract
        result = {
            'camera_id': f"CAM_{self.face}",
            'face': self.face,
            'usb_index': self.usb_index,
            'timestamp': timestamp.isoformat(),
            'timestamp_epoch': timestamp.timestamp(),
            'is_held_frame': bool(is_held_frame),
            'detections': detections,
            'tracking': self._last_tracking_state.to_dict(),
            'health': {
                'connected': self.is_connected,
                'fps': self.fps_actual,
                'frame_count': self.frame_count
            }
        }
        
        return result
    
    def draw_overlays(
        self,
        frame: np.ndarray,
        detections: List[Dict],
        coord_scale: float = 1.0,
        include_hud: bool = True,
    ) -> np.ndarray:
        """Draw slim ROI rings and compact, regular-weight labels for active targets only."""
        display = frame.copy()
        h_frame, w_frame = display.shape[:2]
        # Gentle typography scaling calibrated around 960px display buffer with 1px non-bold strokes.
        ui_scale = max(0.85, min(1.30, w_frame / 960.0))

        # Map detections by hole_id for O(1) lookup
        det_map = {d['hole_id']: d for d in detections}

        # Draw idle ROIs first and active (IN / OUT / laser OK) ROIs last so active rings/labels sit on top
        ordered_rois = []
        active_targets: List[Tuple[int, int, int, int]] = []
        for roi in self.rois:
            hole_id = roi['hole_id']
            hole_key = _hole_key(hole_id)
            is_input = hole_key in self.highlight_inputs or (
                self.target_hole_id and hole_key == _hole_key(self.target_hole_id)
            )
            is_output = hole_key in self.highlight_outputs
            det = det_map.get(hole_id)
            light_seen = bool(det and det.get("laser"))
            is_active = bool(light_seen or is_input or is_output)
            cx0, cy0, w0, h0, angle = self._scaled_roi(roi)
            if abs(coord_scale - 1.0) > 1e-4:
                cx = int(round(cx0 * coord_scale))
                cy = int(round(cy0 * coord_scale))
                w = max(2, int(round(w0 * coord_scale)))
                h = max(2, int(round(h0 * coord_scale)))
            else:
                cx, cy, w, h = cx0, cy0, w0, h0
            if is_input or is_output:
                active_targets.append((cx, cy, w, h))
            ordered_rois.append((is_active, is_input, is_output, light_seen, det, roi, cx, cy, w, h, angle))
        ordered_rois.sort(key=lambda item: 1 if item[0] else 0)

        placed_pills: List[Tuple[int, int, int, int]] = []

        for is_active, is_input, is_output, light_seen, det, roi, cx, cy, w, h, angle in ordered_rois:
            hole_id = roi['hole_id']

            # Desaturated industrial instrument overlay colors (BGR):
            # Sage = laser detected, Steel-Blue = active insert, Ochre = expected output, Technical Silver = idle.
            if light_seen:
                color = (128, 194, 118)
            elif is_input:
                color = (196, 152, 82)
            elif is_output:
                color = (88, 172, 214)
            else:
                color = (224, 228, 234)

            # Slim strokes keep tiny r=5..7px counterbores open so green laser dots remain clearly visible
            thickness = max(1, int(round(1.5 * ui_scale))) if is_active else 1
            halo_thick = thickness + 2

            if w == h:
                cv2.circle(display, (cx, cy), w, (14, 16, 22), halo_thick, cv2.LINE_AA)
                cv2.circle(display, (cx, cy), w, color, thickness, cv2.LINE_AA)
            else:
                cv2.ellipse(display, (cx, cy), (w, h), angle, 0, 360, (14, 16, 22), halo_thick, cv2.LINE_AA)
                cv2.ellipse(display, (cx, cy), (w, h), angle, 0, 360, color, thickness, cv2.LINE_AA)

            # Idle ROIs render subtle rings only (zero text snow/clutter on dense 28-hole faces)
            if not is_active:
                continue

            # Suppress duplicate text pill on a non-target concentric inner ROI (e.g. SEC. M-M COUNTER
            # inside SEC. M-M) when an active step target encloses its center; its green ring still shows.
            if not (is_input or is_output) and active_targets:
                inside_target = any(
                    ((cx - tcx) ** 2 + (cy - tcy) ** 2) <= (max(tw_r, th_r) ** 2)
                    for tcx, tcy, tw_r, th_r in active_targets
                )
                if inside_target:
                    continue

            if is_input and is_output:
                prefix = "IN/OUT "
            elif is_input:
                prefix = "IN "
            elif is_output:
                prefix = "OUT "
            else:
                prefix = ""
            compact_hole = _compact_overlay_hole_label(hole_id)
            label = f"{prefix}{compact_hole}"
            if light_seen:
                label += " OK"

            # Always font_thick = 1 (crisp, regular weight; never bold/chunky Hershey strokes)
            font_scale = round(0.40 * ui_scale, 3)
            font_thick = 1
            pad_x = max(3, int(round(4 * ui_scale)))
            pad_y = max(2, int(round(2.5 * ui_scale)))
            gap = max(4, int(round(5 * ui_scale)))
            (tw, th), baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, font_thick)

            rad_x, rad_y = max(4, w), max(4, h)
            candidates = [
                (cx - tw // 2, cy - rad_y - gap - baseline),                    # above
                (cx - tw // 2, cy + rad_y + th + gap),                          # below
                (cx + rad_x + gap + pad_x, cy + th // 2),                       # right
                (cx - rad_x - gap - tw - pad_x, cy + th // 2),                  # left
            ]

            best_box = None
            best_pos = None
            for cand_tx, cand_ty in candidates:
                tx = max(pad_x + 2, min(cand_tx, w_frame - tw - pad_x - 3))
                ty = max(th + pad_y + 2, min(cand_ty, h_frame - baseline - pad_y - 3))
                bx1 = max(1, tx - pad_x)
                by1 = max(1, ty - th - pad_y)
                bx2 = min(w_frame - 2, tx + tw + pad_x)
                by2 = min(h_frame - 2, ty + baseline + pad_y)
                overlaps = any(
                    not (bx2 + 2 < ox1 or bx1 - 2 > ox2 or by2 + 2 < oy1 or by1 - 2 > oy2)
                    for ox1, oy1, ox2, oy2 in placed_pills
                )
                if best_box is None:
                    best_box = (bx1, by1, bx2, by2)
                    best_pos = (tx, ty)
                if not overlaps:
                    best_box = (bx1, by1, bx2, by2)
                    best_pos = (tx, ty)
                    break

            x1, y1, x2, y2 = best_box
            tx, ty = best_pos
            placed_pills.append((x1, y1, x2, y2))

            # Semi-translucent dark slate pill (78% alpha) with 1px hairline border
            if x2 > x1 and y2 > y1:
                roi_patch = display[y1:y2 + 1, x1:x2 + 1]
                bg = np.full_like(roi_patch, (20, 23, 29))
                cv2.addWeighted(bg, 0.78, roi_patch, 0.22, 0.0, dst=roi_patch)
            cv2.rectangle(display, (x1, y1), (x2, y2), color, 1)
            cv2.putText(
                display,
                label,
                (tx, ty),
                cv2.FONT_HERSHEY_SIMPLEX,
                font_scale,
                (234, 237, 242),
                font_thick,
                cv2.LINE_AA,
            )

        if not include_hud:
            return display

        # Compact standalone HUD (omitted on PyQt6 dashboard where CameraWidget._header_bar displays this)
        banner_text, banner_color = self._build_overlay_banner()
        banner_right_x = 0
        if banner_text and banner_color:
            b_scale = round(0.42 * ui_scale, 3)
            b_thick = 1
            b_pad_x = max(5, int(round(5 * ui_scale)))
            b_pad_y = max(3, int(round(3 * ui_scale)))
            (bw, bh), bbase = cv2.getTextSize(banner_text, cv2.FONT_HERSHEY_SIMPLEX, b_scale, b_thick)
            bx = max(8, int(round(10 * ui_scale)))
            by = h_frame - max(8, int(round(10 * ui_scale)))
            banner_right_x = min(w_frame - 4, bx + bw + b_pad_x)
            cv2.rectangle(
                display,
                (bx - b_pad_x, by - bh - b_pad_y),
                (banner_right_x, by + bbase + b_pad_y),
                (22, 25, 31),
                -1,
            )
            cv2.rectangle(
                display,
                (bx - b_pad_x, by - bh - b_pad_y),
                (banner_right_x, by + bbase + b_pad_y),
                banner_color,
                1,
            )
            cv2.putText(
                display,
                banner_text,
                (bx, by),
                cv2.FONT_HERSHEY_SIMPLEX,
                b_scale,
                (234, 237, 242),
                b_thick,
                cv2.LINE_AA,
            )

        pill_text, pill_color = self._build_tracking_pill()
        if pill_text and pill_color:
            p_scale = round(0.38 * ui_scale, 3)
            p_thick = 1
            p_pad_x = max(4, int(round(5 * ui_scale)))
            p_pad_y = max(3, int(round(3 * ui_scale)))
            (pw, ph), pbase = cv2.getTextSize(pill_text, cv2.FONT_HERSHEY_SIMPLEX, p_scale, p_thick)
            margin_x = max(8, int(round(10 * ui_scale)))
            px = max(8, w_frame - pw - p_pad_x - margin_x)
            py = h_frame - max(8, int(round(10 * ui_scale)))
            pill_left_x = max(2, px - p_pad_x)
            if banner_right_x > 0 and pill_left_x <= banner_right_x + max(6, int(round(8 * ui_scale))):
                py = ph + p_pad_y + max(8, int(round(8 * ui_scale)))
            cv2.rectangle(
                display,
                (pill_left_x, max(2, py - ph - p_pad_y)),
                (min(w_frame - 2, px + pw + p_pad_x), min(h_frame - 2, py + pbase + p_pad_y)),
                (22, 25, 31),
                -1,
            )
            cv2.rectangle(
                display,
                (pill_left_x, max(2, py - ph - p_pad_y)),
                (min(w_frame - 2, px + pw + p_pad_x), min(h_frame - 2, py + pbase + p_pad_y)),
                pill_color,
                1,
            )
            cv2.putText(
                display,
                pill_text,
                (px, py),
                cv2.FONT_HERSHEY_SIMPLEX,
                p_scale,
                (234, 237, 242),
                p_thick,
                cv2.LINE_AA,
            )

        return display

    def _build_overlay_banner(self) -> Tuple[Optional[str], Optional[Tuple[int, int, int]]]:
        """Build bottom-left OpenCV role banner text and BGR accent color (supports dual-role faces)."""
        has_in = bool(self.highlight_inputs or self.target_hole_id)
        has_out = bool(self.highlight_outputs)
        if has_in and has_out:
            in_shown = ", ".join(sorted(self.highlight_inputs)) or str(self.target_hole_id)
            out_shown = ", ".join(sorted(self.highlight_outputs))
            return _cv2_safe_text(f"INSERT: {in_shown} | LOOK: {out_shown}"), (196, 152, 82)
        if has_in:
            shown = ", ".join(sorted(self.highlight_inputs)) or str(self.target_hole_id)
            return _cv2_safe_text(f"INSERT: {shown}"), (196, 152, 82)
        if has_out:
            shown = ", ".join(sorted(self.highlight_outputs))
            return _cv2_safe_text(f"LOOK: {shown}"), (88, 172, 214)
        return None, None

    def _build_tracking_pill(self) -> Tuple[Optional[str], Optional[Tuple[int, int, int]]]:
        """Build compact bottom-right tracking status pill text and BGR border color."""
        st = self._last_tracking_state
        if not st.enabled or st.state in ("off", "no_ref"):
            return None, None
        if st.state == "locked":
            if abs(st.dx) >= 1.0 or abs(st.dy) >= 1.0 or abs(st.dtheta_deg) >= 0.25:
                return (
                    _cv2_safe_text(f"TRK {st.dx:+.0f},{st.dy:+.0f}px {st.dtheta_deg:+.1f}°"),
                    (128, 194, 118),
                )
            return "TRK LOCKED", (112, 168, 108)
        if st.state == "frozen":
            return "TRK HOLD", (88, 172, 214)
        if st.state == "out_of_range":
            return "TRK LIMIT", (96, 102, 205)
        if st.state == "lost":
            return "TRK LOST", (96, 102, 205)
        return None, None
    
    def run(self):
        """Main capture loop. Call this in a separate process."""
        self.trace.emit(f"Starting worker...")
        
        # Load ROIs
        self.load_rois()
        
        # Initial connection
        ok = self.connect()
        if not ok:
            self.trace.emit(f"Initial connection failed. Will retry...")
        self._emit_ready(ok)
        
        last_fps_time = time.time()
        fps_frame_count = 0
        next_use = 0.0
        fail_streak = 0
        corrupt_streak = 0
        hold_since = None
        holding = False
        last_heartbeat = time.time()
        last_quality = "ok"
        last_stats: Dict[str, float] = {}
        expired_holds = 0
        last_disconnect_emit = 0.0
        t0 = time.time()

        def _drain_commands() -> None:
            if self.command_queue:
                while True:
                    try:
                        cmd = self.command_queue.get_nowait()
                    except Exception:
                        break
                    self._handle_command(cmd)

        def _emit_disconnected_health() -> None:
            nonlocal last_disconnect_emit
            now_d = time.time()
            if self.result_queue is None or (now_d - last_disconnect_emit) < 1.0:
                return
            last_disconnect_emit = now_d
            try:
                self.result_queue.put_nowait({
                    "camera_id": f"CAM_{self.face}",
                    "face": self.face,
                    "usb_index": self.usb_index,
                    "timestamp": datetime.now().isoformat(),
                    "timestamp_epoch": now_d,
                    "is_held_frame": False,
                    "detections": [],
                    "tracking": self._last_tracking_state.to_dict(),
                    "health": {
                        "connected": False,
                        "fps": 0.0,
                        "frame_count": self.frame_count,
                    },
                })
            except Exception:
                pass
        
        while not self.control_event.is_set():
            _drain_commands()
            # Check connection
            if not self.is_connected:
                _emit_disconnected_health()
                if self._gave_up:
                    if time.time() - self._gave_up_at > 45.0:
                        self.trace.emit("Cooldown over — retrying camera open")
                        self._gave_up = False
                        self.reconnect_attempts = 0
                    else:
                        time.sleep(1)
                        continue
                if not self.reconnect():
                    time.sleep(1)
                    continue

            # Always dequeue a USB sample. Sleeping between reads lets DirectShow
            # stall after a few minutes and the tile looks frozen.
            try:
                grabbed = bool(self.cap is not None and self.cap.grab())
            except Exception as exc:
                grabbed = False
                self.trace.maybe("grab_exc", f"grab exception: {exc!r}", first=5, every=50)
            if not grabbed:
                fail_streak += 1
                self.trace.maybe(
                    "grab_fail",
                    f"grab FAIL streak={fail_streak} cap={self.cap is not None}",
                    first=5,
                    every=25,
                )
                if fail_streak >= 25:
                    self.trace.emit("DirectShow grab stalled — reconnecting")
                    self.is_connected = False
                    fail_streak = 0
                    if self.cap:
                        self.cap.release()
                        self.cap = None
                    _emit_disconnected_health()
                else:
                    time.sleep(0.01)
                continue
            self.trace.bump("grab_ok")

            now = time.time()
            if self.frame_interval > 0 and now < next_use:
                time.sleep(0.001)
                continue
            next_use = now + (self.frame_interval if self.frame_interval > 0 else 0.2)

            try:
                ok, frame = self.cap.retrieve()
            except Exception as exc:
                ok, frame = False, None
                self.trace.maybe("retrieve_exc", f"retrieve exception: {exc!r}", first=5, every=50)
            if not ok or frame is None:
                fail_streak += 1
                self.trace.maybe(
                    "retrieve_fail",
                    f"retrieve FAIL streak={fail_streak}",
                    first=5,
                    every=25,
                )
                if fail_streak >= 25:
                    self.trace.emit("Frame retrieve stalled — reconnecting")
                    self.is_connected = False
                    fail_streak = 0
                    if self.cap:
                        self.cap.release()
                        self.cap = None
                continue
            fail_streak = 0
            self.trace.bump("retrieve_ok")

            # Color-space safety: ensure frame is 3-channel BGR
            if len(frame.shape) == 2:
                frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
            elif frame.shape[2] == 4:
                frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)

            last_quality, last_stats = _frame_quality(frame)
            if last_quality != "ok":
                self.trace.bump(last_quality)
                self.trace.maybe(
                    f"q_{last_quality}",
                    f"BAD frame {last_quality} {_fmt_stats(last_stats)}",
                    first=5,
                    every=20,
                )

            # Short hold on neon USB garbage, then force a refresh so tiles cannot
            # freeze on last-good for minutes.
            is_held_frame = False
            live_bad = last_quality != "ok"
            if live_bad:
                corrupt_streak += 1
                if self._last_good is not None and corrupt_streak >= 3:
                    if hold_since is None:
                        hold_since = now
                        holding = True
                        self.trace.emit(
                            f"HOLD last-good start reason={last_quality} {_fmt_stats(last_stats)}"
                        )
                    if now - hold_since < 1.5:
                        frame = self._last_good
                        is_held_frame = True
                        self.trace.bump("hold_frames")
                    else:
                        expired_holds += 1
                        self.trace.emit(
                            f"HOLD expired ({expired_holds}) reason={last_quality} {_fmt_stats(last_stats)}"
                        )
                        hold_since = None
                        holding = False
                        corrupt_streak = 0
                        self.trace.bump("hold_refresh")
                        if expired_holds >= 3:
                            self.trace.emit("Persistent dead/corrupt stream — forcing reconnect")
                            self.is_connected = False
                            expired_holds = 0
                            if self.cap:
                                self.cap.release()
                                self.cap = None
                            _emit_disconnected_health()
                            continue
                        is_held_frame = True
                elif self._last_good is None:
                    if corrupt_streak < 5:
                        self.trace.bump("drop_no_last_good")
                        continue
                    corrupt_streak = 0
                    continue
            else:
                if holding:
                    self.trace.emit(f"HOLD end — live OK {_fmt_stats(last_stats)}")
                corrupt_streak = 0
                expired_holds = 0
                hold_since = None
                holding = False
                self._last_good = frame.copy()
            
            self.frame_count += 1
            fps_frame_count += 1
            
            now = time.time()
            if now - last_fps_time >= 1.0:
                self.fps_actual = fps_frame_count / (now - last_fps_time)
                fps_frame_count = 0
                last_fps_time = now
            if now - last_heartbeat >= 10.0:
                laser_n = sum(1 for d in self.last_detections if d.get("laser"))
                self.trace.emit(
                    f"HEARTBEAT uptime={now - t0:.0f}s fps={self.fps_actual:.2f} "
                    f"used_frames={self.frame_count} grab_ok={self.trace.n['grab_ok']} "
                    f"grab_fail={self.trace.n['grab_fail']} retrieve_ok={self.trace.n['retrieve_ok']} "
                    f"retrieve_fail={self.trace.n['retrieve_fail']} "
                    f"dead_black={self.trace.n['dead_black']} "
                    f"corrupt_neon_dark={self.trace.n['corrupt_neon_dark']} "
                    f"corrupt_neon={self.trace.n['corrupt_neon']} "
                    f"hold_frames={self.trace.n['hold_frames']} "
                    f"hold_refresh={self.trace.n['hold_refresh']} "
                    f"display_drop={self.trace.n['display_drop']} "
                    f"result_drop={self.trace.n['result_drop']} "
                    f"holding={holding} last_q={last_quality} {_fmt_stats(last_stats)} "
                    f"lasers={laser_n}"
                )
                last_heartbeat = now
            
            _drain_commands()

            t_proc = time.time()
            result = self.process_frame(frame, is_held_frame=is_held_frame)
            proc_ms = (time.time() - t_proc) * 1000.0
            if proc_ms > 80:
                self.trace.maybe("slow_proc", f"process_frame slow {proc_ms:.0f}ms", first=3, every=20)
            self.last_detections = result['detections']
            # Run tracking after process_frame so laser_active reflects the current frame (zero 1-frame stale lag)
            self._update_tracking(frame, is_held_frame=is_held_frame, frame_ok=not live_bad)
            result['tracking'] = self._last_tracking_state.to_dict()

            if self.display_queue:
                try:
                    fh, fw = frame.shape[:2]
                    if not self._masks_built or self._frame_size != (fh, fw):
                        self._build_roi_masks(fh, fw)
                    dw, dh = self.display_size
                    fit = min(dw / float(fw), dh / float(fh), 1.0) if fw and fh else 1.0
                    if fit < 0.999:
                        base_disp = cv2.resize(
                            frame,
                            (max(1, int(round(fw * fit))), max(1, int(round(fh * fit)))),
                            interpolation=cv2.INTER_AREA,
                        )
                    else:
                        base_disp = frame
                        fit = 1.0
                    # Draw overlays at display buffer resolution (960x540 / 960x600) with exact
                    # coord_scale=fit so 1px strokes never get blurred by post-draw downsampling,
                    # and omit duplicate bottom HUD banners already shown in CameraWidget._header_bar.
                    small = self.draw_overlays(
                        base_disp,
                        self.last_detections,
                        coord_scale=fit,
                        include_hud=False,
                    )
                    self.display_queue.put_nowait((f"CAM_{self.face}", small))
                    self.last_display_time = now
                except Exception as exc:
                    self.trace.maybe("display_drop", f"display queue drop: {exc!r}", first=3, every=50)
            
            try:
                self.result_queue.put_nowait(result)
            except Exception:
                # Queue is full because the UI stopped draining (modal dialog).
                # Drop the oldest packet so the newest detection is kept.
                try:
                    self.result_queue.get_nowait()
                except Exception:
                    pass
                try:
                    self.result_queue.put_nowait(result)
                except Exception as exc:
                    self.trace.maybe("result_drop", f"result queue drop: {exc!r}", first=3, every=50)
        
        # Cleanup
        if self.cap:
            self.cap.release()
            self.cap = None
        self.trace.emit("Worker stopped.")
        self.trace.close()

    def _send_worker_event(self, payload: Dict[str, Any]) -> None:
        if self.snapshot_queue is None:
            return
        try:
            self.snapshot_queue.put_nowait(payload)
        except Exception as exc:
            self.trace.maybe("worker_event_drop", f"event queue drop: {exc!r}", first=3, every=20)

    def _handle_command(self, cmd: Optional[Dict[str, Any]]) -> None:
        if not cmd:
            return
        action = cmd.get("action")
        if action == "set_target":
            self.target_hole_id = cmd.get("hole_id")
            self.trace.emit(f"command set_target hole={self.target_hole_id}")
            return
        if action == "set_highlights":
            self.highlight_inputs = {
                _hole_key(h) for h in (cmd.get("input_holes") or []) if _hole_key(h)
            }
            self.highlight_outputs = {
                _hole_key(h) for h in (cmd.get("output_holes") or []) if _hole_key(h)
            }
            self.trace.emit(
                f"command set_highlights in={sorted(self.highlight_inputs)} "
                f"out={sorted(self.highlight_outputs)}"
            )
            return
        if action == "snapshot":
            frame = self._last_good
            if frame is None:
                self._send_worker_event({"action": "snapshot", "face": self.face, "ok": False})
                self.trace.emit("command snapshot: no last-good frame")
                return
            h, w = frame.shape[:2]
            self._send_worker_event({
                "action": "snapshot",
                "face": self.face,
                "ok": True,
                "width": int(w),
                "height": int(h),
                "frame": frame.copy(),
            })
            self.trace.emit(f"command snapshot {w}x{h}")
            return
        if action == "reload_rois":
            ok = self.load_rois()
            if self._frame_size:
                self._build_roi_masks(self._frame_size[0], self._frame_size[1])
            self._send_worker_event({
                "action": "reload_rois",
                "face": self.face,
                "ok": bool(ok),
                "count": len(self.rois),
            })
            self.trace.emit(f"command reload_rois ok={ok} n={len(self.rois)}")
            return
        if action == "set_capture_props":
            props = cmd.get("props") if isinstance(cmd.get("props"), dict) else {
                k: cmd.get(k)
                for k in ("auto_exposure", "exposure", "gain", "auto_wb", "wb_temperature")
                if k in cmd
            }
            for k, v in props.items():
                self.capture_settings[k] = v
            report = apply_capture_props(
                self.cap,
                props,
                getattr(self, "_used_backend_name", self.capture_settings.get("backend", "auto")),
            )
            self._capture_props_report = report
            self._send_worker_event({
                "action": "set_capture_props",
                "face": self.face,
                "ok": bool(report.get("applied")),
                "report": report,
            })
            self.trace.emit(
                f"command set_capture_props applied={report.get('applied')} "
                f"readback={report.get('readback')} warn={report.get('warnings')}"
            )
            return
        if action == "set_tracking":
            enabled = bool(cmd.get("enabled", True))
            self.tracker.set_enabled(enabled)
            if not enabled:
                self._active_track_offset = (0.0, 0.0, 0.0)
                if self._base_roi_specs:
                    self.roi_specs = dict(self._base_roi_specs)
                self._last_tracking_state = TrackingState(enabled=False, state="off")
            else:
                self._last_track_time = 0.0
                self._last_tracking_state = TrackingState(
                    enabled=True,
                    state="locked" if self.tracker.has_reference else "no_ref",
                    dx=self._active_track_offset[0],
                    dy=self._active_track_offset[1],
                    dtheta_deg=self._active_track_offset[2],
                )
            self._send_worker_event({
                "action": "set_tracking",
                "face": self.face,
                "ok": True,
                "enabled": enabled,
            })
            self.trace.emit(f"command set_tracking enabled={enabled}")
            return
        if action == "lock_reference":
            persist = bool(cmd.get("persist", False))
            frame = self._last_good
            if frame is None:
                self._send_worker_event({
                    "action": "lock_reference",
                    "face": self.face,
                    "ok": False,
                    "error": "no_last_good_frame",
                })
                self.trace.emit("command lock_reference: no last-good frame")
                return
            laser_now = any(
                bool(d.get("laser") or d.get("raw_detection")) for d in (self.last_detections or [])
            ) or any(bool(hist and hist[-1]) for hist in self.detection_history.values())
            if laser_now:
                self._send_worker_event({
                    "action": "lock_reference",
                    "face": self.face,
                    "ok": False,
                    "error": "laser_active",
                })
                self.trace.emit("command lock_reference blocked: laser_active")
                return
            fh, fw = frame.shape[:2]
            if not self._masks_built or self._frame_size != (fh, fw):
                self._build_roi_masks(fh, fw)
            self._ref_image_bgr = frame.copy()
            base_rois_scaled = [self._scaled_roi(r, apply_tracking=False) for r in self.rois]
            self.tracker.set_reference(self._ref_image_bgr, rois_scaled=base_rois_scaled)
            self._active_track_offset = (0.0, 0.0, 0.0)
            if self._base_roi_specs:
                self.roi_specs = dict(self._base_roi_specs)
            self._last_track_time = 0.0
            self._last_tracking_state = TrackingState(
                enabled=self.tracker.enabled,
                state="off" if not self.tracker.enabled else "locked",
                dx=0.0,
                dy=0.0,
                dtheta_deg=0.0,
                confidence=1.0 if self.tracker.enabled else 0.0,
                inliers=0,
                method="none",
            )
            saved_path = None
            persist_ok = True
            if persist:
                cfg_dir = os.path.dirname(os.path.abspath(self.config_file))
                target_path = self._ref_image_path or os.path.join(
                    cfg_dir, _face_ref_image_basename(self.face)
                )
                try:
                    os.makedirs(os.path.dirname(target_path), exist_ok=True)
                    tmp_path = target_path + ".tmp.png"
                    ok_wr = cv2.imwrite(tmp_path, self._ref_image_bgr)
                    if ok_wr:
                        os.replace(tmp_path, target_path)
                        saved_path = target_path
                        self._ref_image_path = target_path
                    else:
                        persist_ok = False
                        if os.path.exists(tmp_path):
                            os.remove(tmp_path)
                except Exception as exc:
                    persist_ok = False
                    self.trace.emit(f"command lock_reference persist error: {exc}")
            self._send_worker_event({
                "action": "lock_reference",
                "face": self.face,
                "ok": bool(persist_ok),
                "persisted": bool(saved_path is not None),
                "ref_path": saved_path,
            })
            self.trace.emit(
                f"command lock_reference ok={persist_ok} persist={persist} path={saved_path}"
            )
            return
        if action == "reset_offset":
            self.tracker.reset_offset()
            self._active_track_offset = (0.0, 0.0, 0.0)
            if self._base_roi_specs:
                self.roi_specs = dict(self._base_roi_specs)
            self._last_track_time = 0.0
            self._last_tracking_state = TrackingState(
                enabled=self.tracker.enabled,
                state=(
                    "off"
                    if not self.tracker.enabled
                    else ("locked" if self.tracker.has_reference else "no_ref")
                ),
            )
            self._send_worker_event({
                "action": "reset_offset",
                "face": self.face,
                "ok": True,
            })
            self.trace.emit("command reset_offset")
            return
        self.trace.emit(f"command ignored action={action!r}")

    def _emit_ready(self, ok: bool) -> None:
        if self._ready_emitted or self.ready_queue is None:
            return
        self._ready_emitted = True
        width = height = 0
        if self.cap is not None:
            try:
                width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            except Exception:
                pass
        try:
            self.ready_queue.put({
                "face": self.face,
                "ok": bool(ok),
                "usb_index": self.usb_index,
                "width": width,
                "height": height,
                "backend": getattr(self, "_used_backend_name", "") or "",
            })
        except Exception:
            pass


def camera_worker_process(usb_index: int, face: str, config_file: str,
                          result_queue, control_event, display_queue=None,
                          capture_settings: Optional[Dict[str, Any]] = None,
                          hub_id: Optional[int] = None,
                          open_semaphore=None,
                          command_queue=None,
                          ready_queue=None,
                          snapshot_queue=None):
    """
    Entry point for multiprocessing.Process target.
    """
    worker = CameraWorker(
        usb_index=usb_index,
        face=face,
        config_file=config_file,
        result_queue=result_queue,
        control_event=control_event,
        display_queue=display_queue,
        capture_settings=capture_settings,
        hub_id=hub_id,
        open_semaphore=open_semaphore,
        command_queue=command_queue,
        ready_queue=ready_queue,
        snapshot_queue=snapshot_queue,
    )
    worker.run()
