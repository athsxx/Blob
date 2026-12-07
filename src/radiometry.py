"""
Deterministic ROI Radiometry & UVC Exposure Control Module.

Shared single source of truth for both the Phase-0 feasibility bench harness
(`tools/burr_feasibility_harness.py`) and live `CameraWorker` frame processing
(`src/camera_worker.py`).

Physics & Design Principles:
- Inverse-gamma LUT (gamma=2.2) linearizes 8-bit UVC BGR pixels so additive
  workshop ambient light cancels cleanly instead of distorting attenuation.
- Strict linear green excess `max(0, G_lin - max(R_lin, B_lin))` rejects
  neutral white, warm/yellow, and cyan glare alike.
- Tight bounding-box ROI crops + neighbor-masked halo & outer background
  annulus masks avoid full-frame megapixel copies (~4-5x faster than legacy
  full-frame masks) and prevent bleed across DALIA's tightest 16.7 px gaps.
- Dual-zone photometry: uses unsaturated core flux directly when `sat_px == 0`,
  and adds neighbor-masked halo-ring flux when `G >= 250` clips the 8-bit rail.
- Scale-aware pixel threshold (`max(pixel_thresh, 0.5% * roi_area)`) fixes the
  196x ROI size span (113 px^2 vs 22,167 px^2) that caused CENTRE HOLE false
  positives.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

# Precomputed inverse-gamma LUT: uint8 [0..255] -> linear irradiance [0.0..1.0]
SRGB_GAMMA = 2.2
SRGB_LUT = np.array(
    [((i / 255.0) ** SRGB_GAMMA) for i in range(256)],
    dtype=np.float32,
)

DEFAULT_RADIOMETRY_SETTINGS: Dict[str, Any] = {
    "hue_min": 35,
    "hue_max": 85,
    "sat_min": 70,
    "val_min": 100,
    "pixel_thresh": 8,
    "min_fill_fraction": 0.0025,  # 0.25% of ROI area (8 px small, 20 px at r=50, 55 px CENTRE HOLE)
    "min_bright_green": 130.0,
    "dominance_ratio": 1.3,
    "excess_noise_floor": 0.012,  # linear [0..1] excess floor inside ROI core
    "halo_excess_floor": 0.025,   # higher floor in halo ring to suppress MJPG 8x8 ringing
    "sat_rail_dn": 250,           # 8-bit clipping threshold
    "rim_bleed_offset_max": 0.88, # edge-grazing bleed guard on medium/large holes
    "rim_bleed_min_area": 400,    # apply rim-bleed guard only on ROIs >= 400 px^2
    "scale_aware_gate": True,
}


@dataclass
class RoiPatchSpec:
    """Precomputed tight-bbox masks and geometry for a single ROI."""
    hole_id: str
    roi_id: str
    cx: int
    cy: int
    rw: int
    rh: int
    angle: float
    r_eff: float
    y0: int
    y1: int
    x0: int
    x1: int
    core_mask: np.ndarray        # (bh, bw) bool
    inner_core_mask: np.ndarray  # (bh, bw) bool (central 70% ellipse)
    halo_mask: np.ndarray        # (bh, bw) bool (dilated ring minus all ROI cores)
    bg_mask: np.ndarray          # (bh, bw) bool (outer ambient annulus minus all ROI cores)
    area_px: int
    dx_core: np.ndarray          # (area_px,) float32 offsets from ROI center
    dy_core: np.ndarray          # (area_px,) float32 offsets from ROI center


def _draw_ellipse_mask(
    shape: Tuple[int, int],
    center: Tuple[int, int],
    rw: int,
    rh: int,
    angle: float,
) -> np.ndarray:
    mask = np.zeros(shape, dtype=np.uint8)
    rw = max(1, int(rw))
    rh = max(1, int(rh))
    if rw == rh:
        cv2.circle(mask, center, rw, 255, -1)
    else:
        cv2.ellipse(mask, center, (rw, rh), float(angle), 0, 360, 255, -1)
    return mask > 0


def build_roi_patch_specs(
    rois: List[Dict[str, Any]],
    frame_h: int,
    frame_w: int,
    scale_fn: Optional[Callable[[Dict[str, Any]], Tuple[int, int, int, int, float]]] = None,
) -> Dict[str, RoiPatchSpec]:
    """
    Build tight bounding-box ROI patch specs with neighbor-excluded halo and
    ambient background annulus masks.

    Args:
        rois: List of ROI dicts (`hole_id`, `roi_id`, `cx`, `cy`, `w`, `h`, `radius`, `angle`).
        frame_h: Live frame height in pixels.
        frame_w: Live frame width in pixels.
        scale_fn: Optional callable(roi) -> (cx, cy, rw, rh, angle) in live frame pixels.
    """
    if frame_h <= 0 or frame_w <= 0 or not rois:
        return {}

    scaled_items: List[Tuple[Dict[str, Any], int, int, int, int, float]] = []
    all_cores = np.zeros((frame_h, frame_w), dtype=np.uint8)

    for roi in rois:
        if scale_fn is not None:
            cx, cy, rw, rh, angle = scale_fn(roi)
        else:
            cx = int(round(float(roi.get("cx", 0))))
            cy = int(round(float(roi.get("cy", 0))))
            r = roi.get("radius", 12)
            rw = max(1, int(round(float(roi.get("w", r)))))
            rh = max(1, int(round(float(roi.get("h", r)))))
            angle = float(roi.get("angle", 0.0))

        scaled_items.append((roi, cx, cy, rw, rh, angle))
        if rw == rh:
            cv2.circle(all_cores, (cx, cy), rw, 255, -1)
        else:
            cv2.ellipse(all_cores, (cx, cy), (rw, rh), angle, 0, 360, 255, -1)

    all_cores_bool = all_cores > 0
    specs: Dict[str, RoiPatchSpec] = {}

    for roi, cx, cy, rw, rh, angle in scaled_items:
        hole_id = str(roi.get("hole_id", ""))
        roi_id = str(roi.get("roi_id", hole_id))
        max_axis = max(rw, rh)

        # Halo pad capped at <= 8 px so neighboring ROIs (min 16.7 px gap on DALIA)
        # never overlap; outer ambient annulus sits 1..6 px beyond the halo.
        halo_pad = min(8, max(5, int(round(0.35 * max_axis))))
        bg_inner_pad = halo_pad + 1
        bg_outer_pad = halo_pad + 6

        reach = max_axis + bg_outer_pad + 2
        x0 = max(0, cx - reach)
        x1 = min(frame_w, cx + reach + 1)
        y0 = max(0, cy - reach)
        y1 = min(frame_h, cy + reach + 1)

        if x1 <= x0 or y1 <= y0:
            continue

        bh = y1 - y0
        bw = x1 - x0
        lcx = cx - x0
        lcy = cy - y0

        core_mask = _draw_ellipse_mask((bh, bw), (lcx, lcy), rw, rh, angle)
        inner_rw = max(1, int(round(rw * 0.70)))
        inner_rh = max(1, int(round(rh * 0.70)))
        inner_core_mask = _draw_ellipse_mask((bh, bw), (lcx, lcy), inner_rw, inner_rh, angle) & core_mask

        other_cores = all_cores_bool[y0:y1, x0:x1] & (~core_mask)

        halo_outer = _draw_ellipse_mask(
            (bh, bw), (lcx, lcy), rw + halo_pad, rh + halo_pad, angle
        )
        halo_mask = halo_outer & (~core_mask) & (~other_cores)

        bg_inner = _draw_ellipse_mask(
            (bh, bw), (lcx, lcy), rw + bg_inner_pad, rh + bg_inner_pad, angle
        )
        bg_outer = _draw_ellipse_mask(
            (bh, bw), (lcx, lcy), rw + bg_outer_pad, rh + bg_outer_pad, angle
        )
        bg_mask = bg_outer & (~bg_inner) & (~core_mask) & (~other_cores)

        area_px = int(core_mask.sum())
        if area_px <= 0:
            continue

        ys, xs = np.nonzero(core_mask)
        dx_core = (xs.astype(np.float32) - float(lcx))
        dy_core = (ys.astype(np.float32) - float(lcy))

        specs[hole_id] = RoiPatchSpec(
            hole_id=hole_id,
            roi_id=roi_id,
            cx=cx,
            cy=cy,
            rw=rw,
            rh=rh,
            angle=angle,
            r_eff=math.sqrt(float(rw * rh)),
            y0=y0,
            y1=y1,
            x0=x0,
            x1=x1,
            core_mask=core_mask,
            inner_core_mask=inner_core_mask,
            halo_mask=halo_mask,
            bg_mask=bg_mask,
            area_px=area_px,
            dx_core=dx_core,
            dy_core=dy_core,
        )

    return specs


def measure_roi_patch(
    frame: np.ndarray,
    spec: RoiPatchSpec,
    settings: Optional[Dict[str, Any]] = None,
    lower_green: Optional[np.ndarray] = None,
    upper_green: Optional[np.ndarray] = None,
) -> Tuple[bool, float, int, float, Dict[str, Any]]:
    """
    Evaluate green-laser presence AND quantitative radiometric/spatial telemetry
    for a single ROI using its precomputed tight bounding-box patch.

    Returns:
        (detected, confidence, green_px, g_peak, telemetry_dict)
    """
    cfg = DEFAULT_RADIOMETRY_SETTINGS if settings is None else {**DEFAULT_RADIOMETRY_SETTINGS, **settings}

    if lower_green is None:
        lower_green = np.array([cfg["hue_min"], cfg["sat_min"], cfg["val_min"]], dtype=np.uint8)
    if upper_green is None:
        upper_green = np.array([cfg["hue_max"], 255, 255], dtype=np.uint8)

    patch = frame[spec.y0:spec.y1, spec.x0:spec.x1]
    if patch.size == 0 or patch.shape[0] != spec.core_mask.shape[0] or patch.shape[1] != spec.core_mask.shape[1]:
        return False, 0.0, 0, 0.0, _empty_telemetry(spec.area_px)

    # HSV green mask computed ONLY on the tight ROI bbox patch
    hsv_p = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    gm_patch = cv2.inRange(hsv_p, lower_green, upper_green) > 0
    gm_core = gm_patch[spec.core_mask]
    green_px = int(gm_core.sum())

    # Raw uint8 BGR pixels inside ROI core: shape (area_px, 3)
    p_core = patch[spec.core_mask]
    b_dn = p_core[:, 0]
    g_dn = p_core[:, 1]
    r_dn = p_core[:, 2]

    # Linearize via inverse-gamma LUT
    b_lin = SRGB_LUT[b_dn]
    g_lin = SRGB_LUT[g_dn]
    r_lin = SRGB_LUT[r_dn]

    # Strict linear green excess: cancels neutral, warm/yellow, and cyan glare
    rb_max_lin = np.maximum(r_lin, b_lin)
    excess_core = np.maximum(0.0, g_lin - rb_max_lin)

    # Outer-annulus ambient background floor (linearized + DN median)
    if np.any(spec.bg_mask):
        p_bg = patch[spec.bg_mask]
        bg_g_median = float(np.median(p_bg[:, 1]))
        bg_b_lin = SRGB_LUT[p_bg[:, 0]]
        bg_g_lin = SRGB_LUT[p_bg[:, 1]]
        bg_r_lin = SRGB_LUT[p_bg[:, 2]]
        bg_excess_arr = np.maximum(0.0, bg_g_lin - np.maximum(bg_r_lin, bg_b_lin))
        bg_excess_median = float(np.median(bg_excess_arr))
    else:
        bg_g_median = 0.0
        bg_excess_median = 0.0

    # Ambient-subtracted linear core flux (scaled x255 to intuitive DN-pixel units)
    noise_floor = float(cfg["excess_noise_floor"])
    net_excess_core = np.maximum(0.0, excess_core - bg_excess_median - noise_floor)

    # Saturation / clipping rail detection
    sat_rail = int(cfg["sat_rail_dn"])
    sat_mask = (g_dn >= sat_rail) & (
        gm_core | ((g_dn.astype(np.int16) >= r_dn.astype(np.int16) - 5) & (g_dn.astype(np.int16) >= b_dn.astype(np.int16) - 5))
    )
    sat_px = int(sat_mask.sum())
    sat_ratio = float(sat_px) / float(max(1, spec.area_px))

    # Active optical pixels (green-excess OR saturated green/white laser core)
    active_mask = (net_excess_core > 0.0) | sat_mask
    active_px = int(active_mask.sum())
    unsat_fraction = 1.0 - (float(sat_px) / float(max(1, active_px)))

    # Neighbor-masked halo photometry — ONLY activated when core clips G >= sat_rail
    halo_ring_flux = 0.0
    halo_green_px = 0
    if sat_px > 0 and np.any(spec.halo_mask):
        p_halo = patch[spec.halo_mask]
        hb_lin = SRGB_LUT[p_halo[:, 0]]
        hg_lin = SRGB_LUT[p_halo[:, 1]]
        hr_lin = SRGB_LUT[p_halo[:, 2]]
        halo_ex = np.maximum(0.0, hg_lin - np.maximum(hr_lin, hb_lin))
        halo_floor = float(cfg["halo_excess_floor"])
        net_halo = np.maximum(0.0, halo_ex - bg_excess_median - halo_floor)
        halo_ring_flux = float(net_halo.sum()) * 255.0
        halo_green_px = int(np.sum(net_halo > 0.0))

    # Prevent white-clipping inversion: when a high-power JD-303 blows the core
    # out to pure white (255,255,255), G - max(R,B) drops to 0. Credit saturated
    # laser pixels at full rail (1.0 - bg_excess_median) ONLY when real green
    # laser presence is confirmed (green pixels in core OR green halo skirt),
    # so white metallic glare still stays 0 while brighter laser beams remain
    # strictly monotonic in effective_flux.
    base_px_thresh = max(1, int(cfg["pixel_thresh"]))
    has_green_halo_or_core = (green_px >= base_px_thresh) or (halo_green_px >= base_px_thresh and halo_ring_flux >= 150.0)
    if sat_px > 0 and has_green_halo_or_core:
        rail_val = max(0.0, 1.0 - bg_excess_median - noise_floor)
        net_excess_core = np.where(sat_mask, np.maximum(net_excess_core, rail_val), net_excess_core)

    flux_core_excess = float(net_excess_core.sum()) * 255.0
    effective_flux = flux_core_excess + halo_ring_flux

    # Legacy-compatible peak & dominance metrics evaluated on HSV-green pixels
    # (plus fallback to saturated-core + halo check if a JD-303 clips the entire
    # small ROI core to pure white while leaving a bright green halo ring).
    if green_px > 0:
        g_vals = g_dn[gm_core].astype(np.float32)
        r_vals = r_dn[gm_core].astype(np.float32)
        b_vals = b_dn[gm_core].astype(np.float32)
        g_peak = float(np.max(g_vals))
        g_p90 = float(np.percentile(g_vals, 90))
        rb_avg = np.maximum(1.0, (r_vals + b_vals) * 0.5)
        ratios = g_vals / rb_avg
        dominance_max = float(np.max(ratios))
        dom_med = float(np.median(ratios))
    else:
        g_peak = float(np.max(g_dn)) if sat_px > 0 and halo_green_px >= 4 else 0.0
        g_p90 = float(np.percentile(g_dn, 90)) if sat_px > 0 and halo_green_px >= 4 else 0.0
        dominance_max = 0.0
        dom_med = 0.0

    # Spatial centroid offset & radial spread (green-excess weighted inside ROI)
    r_offset_norm = 0.0
    sigma_r_norm = 0.0
    if green_px > 0:
        w = np.maximum(1e-3, net_excess_core[gm_core])
        wsum = float(w.sum())
        cx_off = float((spec.dx_core[gm_core] * w).sum() / wsum)
        cy_off = float((spec.dy_core[gm_core] * w).sum() / wsum)
        r_offset_norm = math.hypot(cx_off / max(1.0, float(spec.rw)), cy_off / max(1.0, float(spec.rh)))
        var_r = float((((spec.dx_core[gm_core] - cx_off) ** 2 + (spec.dy_core[gm_core] - cy_off) ** 2) * w).sum() / wsum)
        sigma_r_norm = math.sqrt(max(0.0, var_r)) / max(1.0, spec.r_eff)

    # Scale-aware detection gate (fixes 113 px^2 vs 22,167 px^2 CENTRE HOLE imbalance)
    if cfg.get("scale_aware_gate", True):
        min_px = max(base_px_thresh, int(round(float(cfg["min_fill_fraction"]) * spec.area_px)))
    else:
        min_px = base_px_thresh

    dom_thresh = float(cfg["dominance_ratio"])
    bright_thresh = float(cfg["min_bright_green"])

    # Rim-bleed guard: on medium/large holes, reject pure edge bleed when
    # centroid is pinned to the rim AND zero green pixels exist in the inner 70%.
    rim_bleed = False
    if (
        green_px >= min_px
        and spec.area_px >= int(cfg["rim_bleed_min_area"])
        and r_offset_norm > float(cfg["rim_bleed_offset_max"])
    ):
        inner_green_px = int(gm_patch[spec.inner_core_mask].sum())
        if inner_green_px == 0:
            rim_bleed = True

    # White-clipped laser-core recovery: if JD-303 blows out the entire ROI core
    # to white (G>=250) AND the adjacent halo ring has strong green excess, still detect!
    white_core_with_green_halo = (
        sat_px >= min_px
        and halo_green_px >= base_px_thresh
        and halo_ring_flux >= 200.0
    )

    has_enough_green = (green_px >= min_px) or white_core_with_green_halo
    has_bright_green = (g_peak >= bright_thresh) or white_core_with_green_halo
    has_green_dominant = (dominance_max >= dom_thresh) or white_core_with_green_halo
    detected = bool(has_enough_green and has_bright_green and has_green_dominant and not rim_bleed)

    effective_px = max(green_px, sat_px if white_core_with_green_halo else 0)
    pixel_score = min(1.0, effective_px / float(max(1, min_px * 3)))
    intensity_score = min(1.0, g_peak / 255.0)
    dom_for_score = dominance_max if not white_core_with_green_halo else max(dominance_max, dom_thresh * 1.5)
    dominance_score = min(1.0, dom_for_score / (dom_thresh * 2.0))
    confidence = pixel_score * 0.3 + intensity_score * 0.4 + dominance_score * 0.3
    if not detected:
        confidence = min(confidence, 0.49)

    fill_ratio = float(effective_px) / float(max(1, spec.area_px))

    telemetry: Dict[str, Any] = {
        "roi_area_px": int(spec.area_px),
        "green_px": int(green_px),
        "min_px_gate": int(min_px),
        "fill_ratio": round(fill_ratio, 4),
        "flux_core_excess": round(flux_core_excess, 2),
        "halo_ring_flux": round(halo_ring_flux, 2),
        "effective_flux": round(effective_flux, 2),
        "g_peak": round(g_peak, 1),
        "g_p90": round(g_p90, 1),
        "dom_med": round(dom_med, 3),
        "sat_px": int(sat_px),
        "sat_ratio": round(sat_ratio, 4),
        "unsat_fraction": round(unsat_fraction, 4),
        "r_offset_norm": round(r_offset_norm, 3),
        "sigma_r_norm": round(sigma_r_norm, 3),
        "rim_bleed": bool(rim_bleed),
        "bg_g_median": round(bg_g_median, 1),
        "bg_excess_median": round(bg_excess_median * 255.0, 2),
    }

    return detected, round(confidence, 3), int(effective_px), round(g_peak, 1), telemetry


def _empty_telemetry(area_px: int = 0) -> Dict[str, Any]:
    return {
        "roi_area_px": int(area_px),
        "green_px": 0,
        "min_px_gate": 8,
        "fill_ratio": 0.0,
        "flux_core_excess": 0.0,
        "halo_ring_flux": 0.0,
        "effective_flux": 0.0,
        "g_peak": 0.0,
        "g_p90": 0.0,
        "dom_med": 0.0,
        "sat_px": 0,
        "sat_ratio": 0.0,
        "unsat_fraction": 1.0,
        "r_offset_norm": 0.0,
        "sigma_r_norm": 0.0,
        "rim_bleed": False,
        "bg_g_median": 0.0,
        "bg_excess_median": 0.0,
    }


def apply_capture_props(
    cap: Any,
    props: Optional[Dict[str, Any]],
    backend_name: str = "auto",
) -> Dict[str, Any]:
    """
    Safely apply manual UVC exposure / gain / white-balance properties to an
    already-opened and warmed-up cv2.VideoCapture, then read back actual values.

    Platform behavior:
    - Windows DirectShow (`dshow`): CAP_PROP_AUTO_EXPOSURE uses 0.25 (manual) /
      0.75 (auto); setting CAP_PROP_EXPOSURE (log2 seconds, e.g. -8 ~ 3.9ms)
      forces CameraControl_Flags_Manual on most UVC drivers.
    - Linux V4L2 (`v4l2`): CAP_PROP_AUTO_EXPOSURE uses 1 (manual) / 3 (auto);
      CAP_PROP_EXPOSURE is in 100us units (e.g. 40 ~ 4ms).
    - macOS (`avfoundation`): OpenCV AVFoundation does not support manual UVC
      exposure/WB writes; returns structured warnings without failing.
    """
    backend = str(backend_name or "auto").lower().strip()
    requested: Dict[str, Any] = {}
    set_results: Dict[str, bool] = {}
    readback: Dict[str, Any] = {}
    warnings: List[str] = []

    if cap is None or not props:
        return {
            "backend": backend,
            "applied": False,
            "requested": requested,
            "set_results": set_results,
            "readback": readback,
            "warnings": warnings,
        }

    auto_exp = props.get("auto_exposure")
    exposure = props.get("exposure")
    gain = props.get("gain")
    auto_wb = props.get("auto_wb")
    wb_temp = props.get("wb_temperature")

    if all(v is None for v in (auto_exp, exposure, gain, auto_wb, wb_temp)):
        return {
            "backend": backend,
            "applied": False,
            "requested": requested,
            "set_results": set_results,
            "readback": readback,
            "warnings": warnings,
        }

    def _safe_set(name: str, prop_id: int, val: float) -> bool:
        try:
            ok = bool(cap.set(prop_id, float(val)))
        except Exception as exc:
            warnings.append(f"{name} set error: {exc}")
            ok = False
        set_results[name] = ok
        return ok

    def _safe_get(prop_id: int) -> Optional[float]:
        try:
            return round(float(cap.get(prop_id)), 4)
        except Exception:
            return None

    # 1. Auto-exposure mode
    if auto_exp is not None:
        requested["auto_exposure"] = bool(auto_exp)
        if backend == "v4l2":
            ae_val = 3.0 if auto_exp else 1.0
        elif backend == "dshow":
            ae_val = 0.75 if auto_exp else 0.25
        else:
            ae_val = 1.0 if auto_exp else 0.0
        ok = _safe_set("auto_exposure", cv2.CAP_PROP_AUTO_EXPOSURE, ae_val)
        if not ok and backend == "avfoundation":
            warnings.append(
                "macOS AVFoundation does not expose manual UVC exposure via OpenCV; "
                "use Windows DirectShow or Linux V4L2 (or external uvc-util) to lock exposure."
            )

    # 2. Manual exposure value (only when not explicitly auto_exposure=True)
    if exposure is not None and auto_exp is not True:
        requested["exposure"] = float(exposure)
        ok = _safe_set("exposure", cv2.CAP_PROP_EXPOSURE, float(exposure))
        if not ok:
            warnings.append(f"driver rejected CAP_PROP_EXPOSURE={exposure} on backend={backend}")

    # 3. Manual gain
    if gain is not None:
        requested["gain"] = float(gain)
        ok = _safe_set("gain", cv2.CAP_PROP_GAIN, float(gain))
        if not ok:
            warnings.append(f"driver rejected CAP_PROP_GAIN={gain} on backend={backend}")

    # 4. Auto white balance + temperature
    if auto_wb is not None:
        requested["auto_wb"] = bool(auto_wb)
        ok = _safe_set("auto_wb", cv2.CAP_PROP_AUTO_WB, 1.0 if auto_wb else 0.0)
        if not ok:
            warnings.append(f"driver rejected CAP_PROP_AUTO_WB={auto_wb} on backend={backend}")

    if wb_temp is not None and auto_wb is not True:
        requested["wb_temperature"] = float(wb_temp)
        if hasattr(cv2, "CAP_PROP_WB_TEMPERATURE"):
            ok = _safe_set("wb_temperature", cv2.CAP_PROP_WB_TEMPERATURE, float(wb_temp))
            if not ok:
                warnings.append(f"driver rejected CAP_PROP_WB_TEMPERATURE={wb_temp}")

    # Readback actual driver state
    readback["auto_exposure"] = _safe_get(cv2.CAP_PROP_AUTO_EXPOSURE)
    readback["exposure"] = _safe_get(cv2.CAP_PROP_EXPOSURE)
    readback["gain"] = _safe_get(cv2.CAP_PROP_GAIN)
    readback["auto_wb"] = _safe_get(cv2.CAP_PROP_AUTO_WB)
    if hasattr(cv2, "CAP_PROP_WB_TEMPERATURE"):
        readback["wb_temperature"] = _safe_get(cv2.CAP_PROP_WB_TEMPERATURE)

    return {
        "backend": backend,
        "applied": any(set_results.values()),
        "requested": requested,
        "set_results": set_results,
        "readback": readback,
        "warnings": warnings,
    }
