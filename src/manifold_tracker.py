"""
Real-Time Laser-Immune Rigid Manifold Offset Tracking Module (Option 2A).

Pure OpenCV + NumPy implementation (zero external dependencies) that tracks
small rigid in-plane shifts (dx, dy, dtheta) of a metal manifold relative to a
stored per-face reference image (`ref_cam{idx}.png`), keeping all ROI patch
masks aligned without compromising radiometry or zero-neighbor-bleed guarantees.

Physics & Safety Principles:
- 532 nm green laser blindness: tracking runs exclusively on the Red channel
  (BGR[:, :, 2]) enhanced with CLAHE so dark short-exposure frames (mean ~ 12)
  and bright ambient frames normalize consistently.
- Live laser & glare masking: green-dominant and white-clipped pixels are
  dilated and excluded from live feature extraction; >20% masked freezes hold.
- QA freeze pre-gates: freezes automatically when laser is active, frame is
  held/corrupt, or hand/motion enters the scene (requires 2 consecutive still
  frames before unfreezing).
- Two-tier rigid estimation:
  Tier 1: Red-channel CLAHE + ORB + BFMatcher(NORM_HAMMING) + Lowe's ratio
          (0.78) + RANSAC estimateAffinePartial2D (reproj <= 2.5 px).
  Tier 2: 6-anchor spread Shi-Tomasi Red-channel NCC template matching inside
          a bounded search window (+-45 px at 640x400) as fallback.
- Strict consensus & hard physical clamping (<= 60 px shift, <= 6 deg rotation):
  out-of-range fits are never applied and return state="out_of_range".
- Temporal EMA smoothing (alpha=0.35) for sub-pixel jitter + 2-frame bump
  confirmation before snapping to real shifts (> 6 px or > 1 deg).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

import cv2
import numpy as np

from radiometry import RoiPatchSpec


@dataclass
class TrackingState:
    """Plain state snapshot of rigid manifold offset tracking."""

    enabled: bool = True
    state: str = "no_ref"  # "off" | "no_ref" | "locked" | "frozen" | "lost" | "out_of_range"
    dx: float = 0.0        # Native frame X shift in pixels
    dy: float = 0.0        # Native frame Y shift in pixels
    dtheta_deg: float = 0.0  # Counter-clockwise rotation degrees around frame center pivot
    confidence: float = 0.0  # 0.0 .. 1.0
    inliers: int = 0
    method: str = "none"   # "orb" | "ncc" | "hold" | "none"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": bool(self.enabled),
            "state": str(self.state),
            "dx": round(float(self.dx), 2),
            "dy": round(float(self.dy), 2),
            "dtheta_deg": round(float(self.dtheta_deg), 3),
            "confidence": round(float(self.confidence), 3),
            "inliers": int(self.inliers),
            "method": str(self.method),
        }


def transform_roi_geometry(
    cx: float,
    cy: float,
    rw: int,
    rh: int,
    angle: float,
    dx: float,
    dy: float,
    dtheta_deg: float,
    pivot_x: float,
    pivot_y: float,
) -> Tuple[int, int, int, int, float]:
    """
    Apply a rigid in-plane transform to ROI geometry:
    rotates (cx, cy) counter-clockwise by `dtheta_deg` around `(pivot_x, pivot_y)`,
    adds `(dx, dy)`, and subtracts `dtheta_deg` from OpenCV's clockwise `angle`.
    """
    theta = math.radians(float(dtheta_deg))
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    rx = float(cx) - float(pivot_x)
    ry = float(cy) - float(pivot_y)
    nx = float(pivot_x) + cos_t * rx + sin_t * ry + float(dx)
    ny = float(pivot_y) - sin_t * rx + cos_t * ry + float(dy)
    # OpenCV cv2.ellipse angle is clockwise (+CW) while dtheta_deg is CCW (+CCW)
    new_angle = float(angle) - float(dtheta_deg)
    return int(round(nx)), int(round(ny)), int(rw), int(rh), new_angle


def shift_roi_patch_specs(
    base_specs: Dict[str, RoiPatchSpec],
    idx: int,
    idy: int,
    frame_h: int,
    frame_w: int,
) -> Optional[Dict[str, RoiPatchSpec]]:
    """
    Fast integer translation of precomputed RoiPatchSpec objects (< 0.05 ms).

    Reuses existing core_mask/inner_core_mask/halo_mask/bg_mask/dx_core/dy_core
    arrays without reallocation while preserving zero-neighbor-bleed invariants.
    Returns None if any shifted ROI bbox would clip the frame boundary (or if a
    base ROI was already clipped at an edge it is moving away from), signalling
    the caller to rebuild via `build_roi_patch_specs`.
    """
    if not base_specs:
        return {}
    idx = int(idx)
    idy = int(idy)
    if idx == 0 and idy == 0:
        return dict(base_specs)

    shifted: Dict[str, RoiPatchSpec] = {}
    for hole_id, sp in base_specs.items():
        # If a base ROI was clipped on an edge and is now shifting inward, full
        # rebuild is required to recover the previously clipped region.
        if (sp.x0 == 0 and idx > 0) or (sp.x1 == frame_w and idx < 0):
            return None
        if (sp.y0 == 0 and idy > 0) or (sp.y1 == frame_h and idy < 0):
            return None

        nx0 = sp.x0 + idx
        nx1 = sp.x1 + idx
        ny0 = sp.y0 + idy
        ny1 = sp.y1 + idy
        if nx0 < 0 or ny0 < 0 or nx1 > frame_w or ny1 > frame_h:
            return None

        shifted[hole_id] = RoiPatchSpec(
            hole_id=sp.hole_id,
            roi_id=sp.roi_id,
            cx=sp.cx + idx,
            cy=sp.cy + idy,
            rw=sp.rw,
            rh=sp.rh,
            angle=sp.angle,
            r_eff=sp.r_eff,
            y0=ny0,
            y1=ny1,
            x0=nx0,
            x1=nx1,
            core_mask=sp.core_mask,
            inner_core_mask=sp.inner_core_mask,
            halo_mask=sp.halo_mask,
            bg_mask=sp.bg_mask,
            area_px=sp.area_px,
            dx_core=sp.dx_core,
            dy_core=sp.dy_core,
        )
    return shifted


def _compute_laser_glare_mask(work_bgr: np.ndarray, dilate_kernel: np.ndarray) -> np.ndarray:
    """
    Return uint8 binary mask (255 = laser/white-clipped glare, 0 = clean)
    at working resolution.
    """
    b = work_bgr[:, :, 0].astype(np.int16)
    g = work_bgr[:, :, 1].astype(np.int16)
    r = work_bgr[:, :, 2].astype(np.int16)
    green_dom = (g - np.maximum(r, b)) > 25
    white_clip = (g >= 235) & (r >= 235)
    raw = np.where(green_dom | white_clip, np.uint8(255), np.uint8(0))
    return cv2.dilate(raw, dilate_kernel)


def _subpixel_peak_2d(response: np.ndarray, px: int, py: int) -> Tuple[float, float]:
    """Parabolic 1D refinement along X and Y around an integer template peak."""
    h, w = response.shape[:2]
    fx = float(px)
    fy = float(py)
    if 0 < px < w - 1:
        l_val = float(response[py, px - 1])
        c_val = float(response[py, px])
        r_val = float(response[py, px + 1])
        denom = 2.0 * (l_val - 2.0 * c_val + r_val)
        if abs(denom) > 1e-6:
            delta = (l_val - r_val) / denom
            if abs(delta) <= 0.6:
                fx += delta
    if 0 < py < h - 1:
        u_val = float(response[py - 1, px])
        c_val = float(response[py, px])
        d_val = float(response[py + 1, px])
        denom = 2.0 * (u_val - 2.0 * c_val + d_val)
        if abs(denom) > 1e-6:
            delta = (u_val - d_val) / denom
            if abs(delta) <= 0.6:
                fy += delta
    return fx, fy


class ManifoldTracker:
    """
    Laser-immune rigid manifold offset tracker operating at working resolution
    (default 640x400, scaled proportionally from native frame dimensions).
    """

    def __init__(
        self,
        work_w: int = 640,
        work_h: int = 400,
        max_shift_px: float = 60.0,
        max_rot_deg: float = 6.0,
        enabled: bool = True,
    ):
        self.work_w = int(work_w)
        self.work_h = int(work_h)
        self.max_shift_px = float(max_shift_px)
        self.max_rot_deg = float(max_rot_deg)
        self.enabled = bool(enabled)

        # OpenCV reusable primitives
        self._clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
        self._orb = cv2.ORB_create(nfeatures=450, fastThreshold=10)
        self._bf = cv2.BFMatcher(cv2.NORM_HAMMING)
        self._dilate_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))

        # Reference state
        self._has_ref: bool = False
        self._ref_h: int = 0
        self._ref_w: int = 0
        self._pivot: Tuple[float, float] = (0.0, 0.0)
        self._eff_w: int = self.work_w
        self._eff_h: int = self.work_h
        self._sx: float = 1.0
        self._sy: float = 1.0
        self._work_pivot: Tuple[float, float] = (self.work_w / 2.0, self.work_h / 2.0)

        self._ref_red_clahe: Optional[np.ndarray] = None
        self._ref_kps: List[Any] = []
        self._ref_des: Optional[np.ndarray] = None
        self._ref_anchors: List[Tuple[int, int, np.ndarray]] = []  # (ax, ay, 40x40 patch)

        # Tracking temporal state
        self._has_lock: bool = False
        self._locked_dx: float = 0.0
        self._locked_dy: float = 0.0
        self._locked_dtheta: float = 0.0
        self._last_confidence: float = 0.0
        self._last_inliers: int = 0
        self._pending_bump: Optional[Tuple[float, float, float]] = None

        # Motion / hand-entering gate state
        self._prev_thumb: Optional[np.ndarray] = None
        self._motion_frozen: bool = False
        self._still_streak: int = 0

    @property
    def has_reference(self) -> bool:
        return self._has_ref

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        if not self.enabled:
            self.reset_offset()

    def clear_reference(self) -> None:
        self._has_ref = False
        self._ref_red_clahe = None
        self._ref_kps = []
        self._ref_des = None
        self._ref_anchors = []
        self.reset_offset()

    def reset_offset(self) -> TrackingState:
        self._has_lock = False
        self._locked_dx = 0.0
        self._locked_dy = 0.0
        self._locked_dtheta = 0.0
        self._last_confidence = 0.0
        self._last_inliers = 0
        self._pending_bump = None
        self._prev_thumb = None
        self._motion_frozen = False
        self._still_streak = 0
        if not self.enabled:
            return TrackingState(enabled=False, state="off")
        if not self._has_ref:
            return TrackingState(enabled=True, state="no_ref")
        return TrackingState(enabled=True, state="locked")

    def _compute_work_dims(self, frame_h: int, frame_w: int) -> Tuple[int, int, float, float]:
        scale = min(1.0, self.work_w / float(frame_w), self.work_h / float(frame_h))
        eff_w = max(64, int(round(frame_w * scale)))
        eff_h = max(64, int(round(frame_h * scale)))
        sx = frame_w / float(eff_w)
        sy = frame_h / float(eff_h)
        return eff_w, eff_h, sx, sy

    def _resize_to_work(self, bgr: np.ndarray) -> np.ndarray:
        if bgr.shape[1] == self._eff_w and bgr.shape[0] == self._eff_h:
            return bgr
        return cv2.resize(bgr, (self._eff_w, self._eff_h), interpolation=cv2.INTER_AREA)

    def _extract_roi_tuple(self, item: Any) -> Optional[Tuple[float, float, float, float, float]]:
        if isinstance(item, RoiPatchSpec):
            return float(item.cx), float(item.cy), float(item.rw), float(item.rh), float(item.angle)
        if isinstance(item, (tuple, list)) and len(item) >= 4:
            ang = float(item[4]) if len(item) >= 5 else 0.0
            return float(item[0]), float(item[1]), float(item[2]), float(item[3]), ang
        if isinstance(item, dict):
            cx = float(item.get("cx", 0.0))
            cy = float(item.get("cy", 0.0))
            r = float(item.get("radius", 12.0))
            rw = float(item.get("w", r))
            rh = float(item.get("h", r))
            ang = float(item.get("angle", 0.0))
            return cx, cy, rw, rh, ang
        return None

    def set_reference(
        self,
        ref_bgr: np.ndarray,
        rois_scaled: Optional[Iterable[Any]] = None,
    ) -> bool:
        """
        Precompute Red-channel CLAHE reference image, static ROI/laser mask,
        ORB keypoints/descriptors, and up to 6 spread Shi-Tomasi anchor patches.
        """
        if ref_bgr is None or ref_bgr.ndim != 3 or ref_bgr.shape[0] <= 0 or ref_bgr.shape[1] <= 0:
            self.clear_reference()
            return False

        self._ref_h, self._ref_w = int(ref_bgr.shape[0]), int(ref_bgr.shape[1])
        self._pivot = (self._ref_w / 2.0, self._ref_h / 2.0)
        self._eff_w, self._eff_h, self._sx, self._sy = self._compute_work_dims(
            self._ref_h, self._ref_w
        )
        self._work_pivot = (self._eff_w / 2.0, self._eff_h / 2.0)

        work_bgr = self._resize_to_work(ref_bgr)
        ref_red = work_bgr[:, :, 2]
        ref_clahe = self._clahe.apply(ref_red)

        # Static reference mask: exclude ROI hole interiors (0.85x radius so
        # bright machined rims remain usable) plus any laser/glare pixels.
        ref_mask = np.full((self._eff_h, self._eff_w), 255, dtype=np.uint8)
        if rois_scaled is not None:
            for item in rois_scaled:
                parsed = self._extract_roi_tuple(item)
                if parsed is None:
                    continue
                cx, cy, rw, rh, angle = parsed
                wcx = int(round(cx / self._sx))
                wcy = int(round(cy / self._sy))
                wrw = max(1, int(round(rw * 0.85 / self._sx)))
                wrh = max(1, int(round(rh * 0.85 / self._sy)))
                if wrw == wrh:
                    cv2.circle(ref_mask, (wcx, wcy), wrw, 0, -1)
                else:
                    cv2.ellipse(ref_mask, (wcx, wcy), (wrw, wrh), float(angle), 0, 360, 0, -1)

        ref_laser = _compute_laser_glare_mask(work_bgr, self._dilate_kernel)
        ref_mask[ref_laser > 0] = 0

        # Tier-1 ORB features
        kps, des = self._orb.detectAndCompute(ref_clahe, ref_mask)
        self._ref_red_clahe = ref_clahe
        self._ref_kps = list(kps) if kps is not None else []
        self._ref_des = des

        # Tier-2 spread Shi-Tomasi 40x40 anchor patches for NCC fallback
        self._ref_anchors = self._extract_ncc_anchors(ref_clahe, ref_mask)

        self._has_ref = True
        self.reset_offset()
        return True

    def _extract_ncc_anchors(
        self,
        ref_clahe: np.ndarray,
        ref_mask: np.ndarray,
        patch_size: int = 40,
        max_anchors: int = 6,
        min_distance: int = 70,
    ) -> List[Tuple[int, int, np.ndarray]]:
        h, w = ref_clahe.shape[:2]
        half = patch_size // 2
        if h < patch_size + 8 or w < patch_size + 8:
            return []

        border = half + 4
        anchor_mask = ref_mask.copy()
        anchor_mask[:border, :] = 0
        anchor_mask[h - border :, :] = 0
        anchor_mask[:, :border] = 0
        anchor_mask[:, w - border :] = 0

        corners = cv2.goodFeaturesToTrack(
            ref_clahe,
            maxCorners=max_anchors * 5,
            qualityLevel=0.02,
            minDistance=min_distance,
            mask=anchor_mask,
            blockSize=7,
        )
        if corners is None or len(corners) == 0:
            return []

        anchors: List[Tuple[int, int, np.ndarray]] = []
        for pt in corners.reshape(-1, 2):
            ax = int(round(float(pt[0])))
            ay = int(round(float(pt[1])))
            if ax - half < 0 or ax + half > w or ay - half < 0 or ay + half > h:
                continue
            mask_patch = ref_mask[ay - half : ay + half, ax - half : ax + half]
            if float(np.mean(mask_patch)) < 190.0:
                continue
            patch = ref_clahe[ay - half : ay + half, ax - half : ax + half]
            if float(np.std(patch)) < 5.0:
                continue
            anchors.append((ax, ay, patch.copy()))
            if len(anchors) >= max_anchors:
                break
        return anchors

    def _frozen_state(self) -> TrackingState:
        self._pending_bump = None
        return TrackingState(
            enabled=True,
            state="frozen",
            dx=self._locked_dx,
            dy=self._locked_dy,
            dtheta_deg=self._locked_dtheta,
            confidence=self._last_confidence,
            inliers=self._last_inliers,
            method="hold",
        )

    def _validate_rigid_fit(
        self,
        M: Optional[np.ndarray],
        inlier_mask: Optional[np.ndarray],
        src_pts: np.ndarray,
        dst_pts: np.ndarray,
        min_inliers: int,
        min_inlier_ratio: Optional[float],
    ) -> Optional[Tuple[float, float, float, int, float, float]]:
        """
        Validate similarity matrix M against rigid scale, spatial spread,
        inlier count/ratio, and reprojection RMSE gates.

        Returns `(dx_native, dy_native, dtheta_deg, inliers, inlier_ratio, rmse)`
        or None if any safety gate rejects the fit.
        """
        if M is None or inlier_mask is None or M.shape != (2, 3):
            return None
        if not np.all(np.isfinite(M)):
            return None

        inl = inlier_mask.ravel().astype(bool)
        n_inl = int(np.count_nonzero(inl))
        n_total = len(src_pts)
        if n_inl < min_inliers or n_total <= 0:
            return None

        inlier_ratio = float(n_inl) / float(n_total)
        if min_inlier_ratio is not None and inlier_ratio < min_inlier_ratio:
            return None

        a = float(M[0, 0])
        b = float(M[0, 1])
        scale = math.hypot(a, b)
        if scale < 0.97 or scale > 1.03:
            return None

        # Spatial spread check on inlier source points (>= 22% width & height)
        inl_src = src_pts[inl]
        inl_dst = dst_pts[inl]
        span_x = float(np.max(inl_src[:, 0]) - np.min(inl_src[:, 0]))
        span_y = float(np.max(inl_src[:, 1]) - np.min(inl_src[:, 1]))
        if span_x < 0.22 * float(self._eff_w) or span_y < 0.22 * float(self._eff_h):
            return None

        # Reprojection RMSE at working resolution (< 2.2 px)
        pred_x = M[0, 0] * inl_src[:, 0] + M[0, 1] * inl_src[:, 1] + M[0, 2]
        pred_y = M[1, 0] * inl_src[:, 0] + M[1, 1] * inl_src[:, 1] + M[1, 2]
        err_sq = (pred_x - inl_dst[:, 0]) ** 2 + (pred_y - inl_dst[:, 1]) ** 2
        rmse = math.sqrt(float(np.mean(err_sq)))
        if rmse >= 2.2:
            return None

        dtheta_deg = math.degrees(math.atan2(b, a))
        wpx, wpy = self._work_pivot
        mapped_px = a * wpx + b * wpy + float(M[0, 2])
        mapped_py = float(M[1, 0]) * wpx + float(M[1, 1]) * wpy + float(M[1, 2])
        dx_native = (mapped_px - wpx) * self._sx
        dy_native = (mapped_py - wpy) * self._sy

        return dx_native, dy_native, dtheta_deg, n_inl, inlier_ratio, rmse

    def _estimate_tier1_orb(
        self,
        live_clahe: np.ndarray,
        live_mask: np.ndarray,
    ) -> Optional[Tuple[float, float, float, int, float, str]]:
        """Tier 1: Red-channel CLAHE + ORB + BFMatcher + Lowe's 0.78 + RANSAC."""
        if self._ref_des is None or len(self._ref_kps) < 15:
            return None

        live_kps, live_des = self._orb.detectAndCompute(live_clahe, live_mask)
        if live_des is None or live_kps is None or len(live_kps) < 15:
            return None

        raw_matches = self._bf.knnMatch(self._ref_des, live_des, k=2)
        good = []
        for pair in raw_matches:
            if len(pair) == 2:
                m, n = pair
                if m.distance < 0.78 * n.distance:
                    good.append(m)

        if len(good) < 15:
            return None

        src_pts = np.float32([self._ref_kps[m.queryIdx].pt for m in good])
        dst_pts = np.float32([live_kps[m.trainIdx].pt for m in good])

        M, inliers = cv2.estimateAffinePartial2D(
            src_pts,
            dst_pts,
            method=cv2.RANSAC,
            ransacReprojThreshold=2.5,
            maxIters=2000,
            confidence=0.995,
        )
        validated = self._validate_rigid_fit(
            M, inliers, src_pts, dst_pts, min_inliers=15, min_inlier_ratio=0.35
        )
        if validated is None:
            return None

        dx, dy, dtheta_deg, n_inl, inlier_ratio, rmse = validated
        inlier_term = min(1.0, float(n_inl) / 60.0)
        ratio_term = min(1.0, inlier_ratio / 0.70)
        err_term = max(0.0, 1.0 - rmse / 2.2)
        conf = max(0.0, min(1.0, 0.45 * inlier_term + 0.30 * ratio_term + 0.25 * err_term))
        return dx, dy, dtheta_deg, n_inl, conf, "orb"

    def _estimate_tier2_ncc(
        self,
        live_clahe: np.ndarray,
        laser_dilated: np.ndarray,
    ) -> Optional[Tuple[float, float, float, int, float, str]]:
        """Tier 2: 6-anchor Red-channel TM_CCOEFF_NORMED inside +-45 px window."""
        if len(self._ref_anchors) < 3:
            return None

        h, w = live_clahe.shape[:2]
        search_r = max(20, int(round(45.0 * float(w) / 640.0)))
        src_list: List[Tuple[float, float]] = []
        dst_list: List[Tuple[float, float]] = []
        scores: List[float] = []

        for ax, ay, patch in self._ref_anchors:
            ph, pw = patch.shape[:2]
            half_w = pw // 2
            half_h = ph // 2

            x0 = max(0, ax - half_w - search_r)
            x1 = min(w, ax + half_w + search_r)
            y0 = max(0, ay - half_h - search_r)
            y1 = min(h, ay + half_h + search_r)
            if (x1 - x0) < pw or (y1 - y0) < ph:
                continue

            search_roi = live_clahe[y0:y1, x0:x1]
            res = cv2.matchTemplate(search_roi, patch, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)
            if float(max_val) < 0.65:
                continue

            px, py = int(max_loc[0]), int(max_loc[1])
            # Reject anchors landing on laser/white-clip mask
            mx0 = x0 + px
            my0 = y0 + py
            laser_crop = laser_dilated[my0 : my0 + ph, mx0 : mx0 + pw]
            if float(np.count_nonzero(laser_crop)) / float(ph * pw) > 0.15:
                continue

            sub_x, sub_y = _subpixel_peak_2d(res, px, py)
            mx = float(x0) + sub_x + float(half_w)
            my = float(y0) + sub_y + float(half_h)
            src_list.append((float(ax), float(ay)))
            dst_list.append((mx, my))
            scores.append(float(max_val))

        if len(src_list) < 3:
            return None

        src_pts = np.float32(src_list)
        dst_pts = np.float32(dst_list)
        M, inliers = cv2.estimateAffinePartial2D(
            src_pts,
            dst_pts,
            method=cv2.RANSAC,
            ransacReprojThreshold=2.5,
            maxIters=1000,
            confidence=0.99,
        )
        validated = self._validate_rigid_fit(
            M, inliers, src_pts, dst_pts, min_inliers=3, min_inlier_ratio=None
        )
        if validated is None:
            return None

        dx, dy, dtheta_deg, n_inl, _, rmse = validated
        mean_ncc = float(np.mean(scores)) if scores else 0.65
        conf = max(0.0, min(1.0, 0.65 * mean_ncc + 0.35 * max(0.0, 1.0 - rmse / 2.2)))
        return dx, dy, dtheta_deg, n_inl, conf, "ncc"

    def update(
        self,
        live_bgr: np.ndarray,
        *,
        laser_active: bool = False,
        is_held: bool = False,
        frame_ok: bool = True,
    ) -> TrackingState:
        """
        Estimate rigid manifold offset from `live_bgr` relative to the stored
        reference image, applying QA freeze gates, laser masking, two-tier
        estimation, physical clamping, EMA smoothing, and bump confirmation.
        """
        if not self.enabled:
            return TrackingState(enabled=False, state="off")

        if not self._has_ref or self._ref_red_clahe is None:
            return TrackingState(enabled=True, state="no_ref")

        if live_bgr is None or live_bgr.ndim != 3 or live_bgr.size == 0:
            return self._frozen_state()

        # QA Freeze Pre-Gates: laser active, held frame, or bad frame quality
        if laser_active or is_held or not frame_ok:
            return self._frozen_state()

        # Motion / hand-entering gate on 80x60 Red-channel thumbnail
        thumb = cv2.resize(live_bgr[:, :, 2], (80, 60), interpolation=cv2.INTER_AREA)
        if self._prev_thumb is not None:
            diff = float(
                np.mean(np.abs(thumb.astype(np.int16) - self._prev_thumb.astype(np.int16)))
            )
            self._prev_thumb = thumb
            if diff > 14.0:
                self._motion_frozen = True
                self._still_streak = 0
                return self._frozen_state()
            if self._motion_frozen:
                self._still_streak += 1
                if self._still_streak < 2:
                    return self._frozen_state()
                self._motion_frozen = False
                self._still_streak = 0
        else:
            self._prev_thumb = thumb

        # Downscale live frame to working resolution
        work_bgr = self._resize_to_work(live_bgr)

        # Live laser & white-clipping glare masking
        laser_dilated = _compute_laser_glare_mask(work_bgr, self._dilate_kernel)
        masked_frac = float(np.count_nonzero(laser_dilated)) / float(self._eff_w * self._eff_h)
        if masked_frac > 0.20:
            return self._frozen_state()

        live_mask = cv2.bitwise_not(laser_dilated)
        live_clahe = self._clahe.apply(work_bgr[:, :, 2])

        # Tier 1: ORB + Lowe's ratio + RANSAC
        estimate = self._estimate_tier1_orb(live_clahe, live_mask)

        # Tier 2: 6-anchor Red-channel NCC fallback
        if estimate is None:
            estimate = self._estimate_tier2_ncc(live_clahe, laser_dilated)

        if estimate is None:
            self._pending_bump = None
            return TrackingState(
                enabled=True,
                state="lost",
                dx=self._locked_dx,
                dy=self._locked_dy,
                dtheta_deg=self._locked_dtheta,
                confidence=0.0,
                inliers=0,
                method="none",
            )

        dx, dy, dtheta_deg, n_inl, conf, method = estimate

        # Hard physical clamping: never apply out-of-range fits
        if math.hypot(dx, dy) > self.max_shift_px or abs(dtheta_deg) > self.max_rot_deg:
            self._pending_bump = None
            return TrackingState(
                enabled=True,
                state="out_of_range",
                dx=self._locked_dx,
                dy=self._locked_dy,
                dtheta_deg=self._locked_dtheta,
                confidence=conf,
                inliers=n_inl,
                method=method,
            )

        # Temporal smoothing & bump confirmation
        if not self._has_lock:
            self._locked_dx = dx
            self._locked_dy = dy
            self._locked_dtheta = dtheta_deg
            self._has_lock = True
            self._pending_bump = None
            self._last_confidence = conf
            self._last_inliers = n_inl
            return TrackingState(
                enabled=True,
                state="locked",
                dx=self._locked_dx,
                dy=self._locked_dy,
                dtheta_deg=self._locked_dtheta,
                confidence=conf,
                inliers=n_inl,
                method=method,
            )

        delta_pos = math.hypot(dx - self._locked_dx, dy - self._locked_dy)
        delta_rot = abs(dtheta_deg - self._locked_dtheta)

        if delta_pos <= 6.0 and delta_rot <= 1.0:
            # Small jitter: EMA smooth (alpha = 0.35)
            alpha = 0.35
            self._locked_dx = (1.0 - alpha) * self._locked_dx + alpha * dx
            self._locked_dy = (1.0 - alpha) * self._locked_dy + alpha * dy
            self._locked_dtheta = (1.0 - alpha) * self._locked_dtheta + alpha * dtheta_deg
            self._pending_bump = None
            self._last_confidence = conf
            self._last_inliers = n_inl
            return TrackingState(
                enabled=True,
                state="locked",
                dx=self._locked_dx,
                dy=self._locked_dy,
                dtheta_deg=self._locked_dtheta,
                confidence=conf,
                inliers=n_inl,
                method=method,
            )

        # Real bump (> 6 px or > 1 deg): require 2 consecutive consistent measurements
        if self._pending_bump is not None:
            pdx, pdy, pdt = self._pending_bump
            cons_pos = math.hypot(dx - pdx, dy - pdy)
            cons_rot = abs(dtheta_deg - pdt)
            if cons_pos <= 2.5 and cons_rot <= 0.6:
                self._locked_dx = 0.5 * (pdx + dx)
                self._locked_dy = 0.5 * (pdy + dy)
                self._locked_dtheta = 0.5 * (pdt + dtheta_deg)
                self._pending_bump = None
                self._last_confidence = conf
                self._last_inliers = n_inl
                return TrackingState(
                    enabled=True,
                    state="locked",
                    dx=self._locked_dx,
                    dy=self._locked_dy,
                    dtheta_deg=self._locked_dtheta,
                    confidence=conf,
                    inliers=n_inl,
                    method=method,
                )

        # First observation of a bump (or inconsistent second observation): hold previous lock
        self._pending_bump = (dx, dy, dtheta_deg)
        return TrackingState(
            enabled=True,
            state="locked",
            dx=self._locked_dx,
            dy=self._locked_dy,
            dtheta_deg=self._locked_dtheta,
            confidence=self._last_confidence,
            inliers=self._last_inliers,
            method="hold",
        )
