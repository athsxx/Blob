#!/usr/bin/env python3
"""
Phase-0 Empirical Feasibility & Capture Harness for Internal Burr Detection.

Runs controlled Clean vs. Simulated-Burr (metal shim/wire 25%/50%/75%/100%)
trials on a golden manifold using the exact same `src/radiometry.py` math used
by live `CameraWorker` processes.

Supports:
- Full multi-camera rig mode (auto-resolves cameras from config/cameras.json)
- Single-camera bench mode (`--cam 0 --face B`) for rapid testing on macOS/Windows
- Exposure sweep (`--exposures auto,-6,-8,-9`) with UVC readback verification
- Multi-probe A/B studies into the same `--out-dir` (e.g., `jd303_focused` vs
  `jd303_defocused` vs `jd303_glass_diffuser` vs `led_525nm_usb`)
- `--live-meter` mode for quick real-time ROI flux/clipping/ambient inspection
- `--analyze-only <csv>` to recompute reports from recorded trials

Safety Reminder (Class 3B JD-303):
  Wear OD4+ 532nm laser safety glasses. Simulate partial blockages using
  metal shims, steel wire, or aluminum foil — NEVER dark tape or thin plastic.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import time
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(PROJECT_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from capture_profile import load_capture_profile  # noqa: E402
from config_loader import (  # noqa: E402
    face_roi_basename,
    load_cameras,
    load_rules,
    manifold_data_subdirectory,
)
from logic_engine import parse_face_to_faces  # noqa: E402
from radiometry import (  # noqa: E402
    DEFAULT_RADIOMETRY_SETTINGS,
    RoiPatchSpec,
    apply_capture_props,
    build_roi_patch_specs,
    measure_roi_patch,
)


DEFAULT_CONDITIONS = ["clean", "burr_25", "burr_50", "burr_75", "blocked_100"]


# ---------------------------------------------------------------------------
# Pure Statistical Separability Engine (no external ML/scipy deps)
# ---------------------------------------------------------------------------

def cohens_d(clean_vals: Sequence[float], burr_vals: Sequence[float]) -> float:
    """Positive Cohen's d means clean_mean > burr_mean (expected attenuation)."""
    a = np.asarray(clean_vals, dtype=np.float64)
    b = np.asarray(burr_vals, dtype=np.float64)
    if a.size == 0 or b.size == 0:
        return 0.0
    mean_diff = float(np.mean(a) - np.mean(b))
    va = float(np.var(a, ddof=1)) if a.size > 1 else 0.0
    vb = float(np.var(b, ddof=1)) if b.size > 1 else 0.0
    denom = max(1, (a.size + b.size - 2))
    pooled_var = ((max(0, a.size - 1) * va) + (max(0, b.size - 1) * vb)) / float(denom)
    pooled_sd = math.sqrt(max(0.0, pooled_var))
    if pooled_sd < 1e-9:
        if abs(mean_diff) < 1e-9:
            return 0.0
        return 10.0 if mean_diff > 0 else -10.0
    return mean_diff / pooled_sd


def roc_auc_clean_gt_burr(clean_vals: Sequence[float], burr_vals: Sequence[float]) -> float:
    """Empirical ROC-AUC: P(clean > burr) + 0.5 * P(clean == burr)."""
    a = np.asarray(clean_vals, dtype=np.float64)
    b = np.asarray(burr_vals, dtype=np.float64)
    if a.size == 0 or b.size == 0:
        return 0.5
    wins = 0.0
    for x in a:
        wins += float(np.sum(x > b)) + 0.5 * float(np.sum(x == b))
    return wins / float(a.size * b.size)


def distribution_overlap_pct(clean_vals: Sequence[float], burr_vals: Sequence[float]) -> float:
    """Fraction (%) of combined samples falling inside the [min(clean), max(burr)] overlap band."""
    a = np.asarray(clean_vals, dtype=np.float64)
    b = np.asarray(burr_vals, dtype=np.float64)
    if a.size == 0 or b.size == 0:
        return 100.0
    clean_min = float(np.min(a))
    burr_max = float(np.max(b))
    if burr_max < clean_min:
        return 0.0
    in_overlap = int(np.sum(a <= burr_max)) + int(np.sum(b >= clean_min))
    return 100.0 * float(in_overlap) / float(a.size + b.size)


def aggregate_dwell_samples(
    samples: List[Dict[str, Any]],
    trim_initial_s: float = 0.4,
    metric_key: str = "effective_flux",
) -> Dict[str, float]:
    """Trim initial insertion ramp and compute P75, median, P90, and sat stats."""
    if not samples:
        return {
            "n_frames": 0,
            "flux_p75": 0.0,
            "flux_median": 0.0,
            "flux_p90": 0.0,
            "fill_p75": 0.0,
            "g_p90_median": 0.0,
            "sat_ratio_p75": 0.0,
            "bg_g_median": 0.0,
            "duty_cycle": 0.0,
        }
    t0 = float(samples[0].get("t_rel", 0.0))
    trimmed = [s for s in samples if (float(s.get("t_rel", 0.0)) - t0) >= trim_initial_s]
    if len(trimmed) < 2:
        trimmed = samples

    fluxes = np.array([float(s.get(metric_key, 0.0)) for s in trimmed], dtype=np.float64)
    fills = np.array([float(s.get("fill_ratio", 0.0)) for s in trimmed], dtype=np.float64)
    gp90s = np.array([float(s.get("g_p90", 0.0)) for s in trimmed], dtype=np.float64)
    sats = np.array([float(s.get("sat_ratio", 0.0)) for s in trimmed], dtype=np.float64)
    bgs = np.array([float(s.get("bg_g_median", 0.0)) for s in trimmed], dtype=np.float64)
    dets = np.array([1.0 if s.get("detected") else 0.0 for s in trimmed], dtype=np.float64)

    return {
        "n_frames": int(len(trimmed)),
        "flux_p75": round(float(np.percentile(fluxes, 75)), 2),
        "flux_median": round(float(np.median(fluxes)), 2),
        "flux_p90": round(float(np.percentile(fluxes, 90)), 2),
        "fill_p75": round(float(np.percentile(fills, 75)), 4),
        "g_p90_median": round(float(np.median(gp90s)), 1),
        "sat_ratio_p75": round(float(np.percentile(sats, 75)), 4),
        "bg_g_median": round(float(np.median(bgs)), 1),
        "duty_cycle": round(float(np.mean(dets)), 3),
    }


def compute_separability_report(trial_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Group trial-level rows by (probe, exposure, rule_id, output_key) and compute
    objective separability metrics (CV%, Cohen's d, ROC-AUC, overlap %, gate verdict).
    """
    grouped: Dict[Tuple[str, str, str, str], Dict[str, List[Dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for row in trial_rows:
        key = (
            str(row.get("probe", "unknown")),
            str(row.get("exposure", "auto")),
            str(row.get("rule_id", "")),
            str(row.get("output_key", "")),
        )
        cond = str(row.get("condition", "")).strip().lower()
        grouped[key][cond].append(row)

    entries: List[Dict[str, Any]] = []
    for (probe, exposure, rule_id, output_key), by_cond in sorted(grouped.items()):
        clean_rows = by_cond.get("clean", [])
        clean_flux = [float(r["flux_p75"]) for r in clean_rows]
        clean_fill = [float(r["fill_p75"]) for r in clean_rows]
        clean_sat = [float(r["sat_ratio_p75"]) for r in clean_rows]

        if not clean_flux:
            continue

        c_med = float(np.median(clean_flux))
        c_mean = float(np.mean(clean_flux))
        c_std = float(np.std(clean_flux, ddof=1)) if len(clean_flux) > 1 else 0.0
        c_iqr = float(np.percentile(clean_flux, 75) - np.percentile(clean_flux, 25))
        c_cv = (100.0 * c_std / c_mean) if c_mean > 1e-6 else 999.0
        c_sat_med = float(np.median(clean_sat)) if clean_sat else 0.0
        c_fill_med = float(np.median(clean_fill)) if clean_fill else 0.0

        comparisons: Dict[str, Dict[str, Any]] = {}
        for cond, rows in sorted(by_cond.items()):
            if cond == "clean":
                continue
            b_flux = [float(r["flux_p75"]) for r in rows]
            b_fill = [float(r["fill_p75"]) for r in rows]
            b_med = float(np.median(b_flux))
            ratio = (b_med / c_med) if c_med > 1e-6 else 0.0
            d_val = cohens_d(clean_flux, b_flux)
            auc_val = roc_auc_clean_gt_burr(clean_flux, b_flux)
            ov_pct = distribution_overlap_pct(clean_flux, b_flux)
            # Midpoint ratio between worst burr and worst clean
            rec_cutoff = None
            if c_med > 1e-6:
                mid = 0.5 * (float(np.max(b_flux)) + float(np.min(clean_flux)))
                rec_cutoff = round(max(0.05, min(0.95, mid / c_med)), 3)

            comparisons[cond] = {
                "n": len(b_flux),
                "flux_median": round(b_med, 2),
                "fill_median": round(float(np.median(b_fill)), 4),
                "attenuation_ratio": round(ratio, 3),
                "cohens_d": round(d_val, 2),
                "roc_auc": round(auc_val, 3),
                "overlap_pct": round(ov_pct, 1),
                "recommended_warn_ratio": rec_cutoff,
            }

        # Objective gate focused on burr_50 (or first available burr condition)
        primary_cond = (
            "burr_50"
            if "burr_50" in comparisons
            else next((k for k in comparisons if k.startswith("burr_")), None)
        )
        verdict = "INCOMPLETE"
        verdict_reason = "No simulated-burr trials recorded yet."
        if primary_cond:
            pc = comparisons[primary_cond]
            if pc["cohens_d"] >= 2.0 and pc["overlap_pct"] <= 5.0 and c_cv <= 20.0 and c_sat_med < 0.60:
                verdict = "GO"
                verdict_reason = (
                    f"{primary_cond} d={pc['cohens_d']:.2f} (>=2.0), "
                    f"overlap={pc['overlap_pct']:.1f}% (<=5%), clean CV={c_cv:.1f}% (<=20%)"
                )
            elif pc["cohens_d"] >= 1.5 and pc["overlap_pct"] <= 15.0:
                verdict = "CONDITIONAL"
                reasons = []
                if c_cv > 20.0:
                    reasons.append(f"clean CV={c_cv:.1f}% (>20% hand/power jitter)")
                if c_sat_med >= 0.60:
                    reasons.append(f"heavy clipping sat_ratio={c_sat_med:.2f} (lower exposure)")
                if pc["cohens_d"] < 2.0:
                    reasons.append(f"d={pc['cohens_d']:.2f} (<2.0)")
                verdict_reason = "; ".join(reasons) or "Borderline separation"
            else:
                verdict = "UPGRADE_PROBE"
                verdict_reason = (
                    f"{primary_cond} weak separation (d={pc['cohens_d']:.2f}, "
                    f"overlap={pc['overlap_pct']:.1f}%, clean CV={c_cv:.1f}%) — "
                    "try defocused/ground-glass-diffused JD-303 or USB 525nm LED wand"
                )

        entries.append({
            "probe": probe,
            "exposure": exposure,
            "rule_id": rule_id,
            "output_key": output_key,
            "clean_n": len(clean_flux),
            "clean_flux_median": round(c_med, 2),
            "clean_flux_iqr": round(c_iqr, 2),
            "clean_cv_pct": round(c_cv, 1),
            "clean_fill_median": round(c_fill_med, 4),
            "clean_sat_ratio_median": round(c_sat_med, 4),
            "comparisons": comparisons,
            "primary_condition": primary_cond,
            "verdict": verdict,
            "verdict_reason": verdict_reason,
        })

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "entry_count": len(entries),
        "entries": entries,
    }


def render_separability_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# Phase-0 Burr Feasibility & Separability Report",
        "",
        f"Generated: `{report.get('generated_at', '')}`",
        "",
        "| Probe | Exposure | Rule | Output | Clean Flux (CV%) | Sat% | Burr 25% (d / ov%) | Burr 50% (d / ov%) | Burr 75% (d / ov%) | Verdict |",
        "| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |",
    ]
    for e in report.get("entries", []):
        comps = e.get("comparisons", {})

        def _fmt(cond: str) -> str:
            c = comps.get(cond)
            if not c:
                return "—"
            return f"{c['attenuation_ratio']:.2f}× (d={c['cohens_d']:.2f}, {c['overlap_pct']:.0f}%)"

        lines.append(
            f"| `{e['probe']}` | `{e['exposure']}` | `{e['rule_id']}` | `{e['output_key']}` | "
            f"{e['clean_flux_median']:.0f} ({e['clean_cv_pct']:.1f}%) | "
            f"{e['clean_sat_ratio_median'] * 100:.0f}% | "
            f"{_fmt('burr_25')} | {_fmt('burr_50')} | {_fmt('burr_75')} | "
            f"**{e['verdict']}** |"
        )

    lines.append("")
    lines.append("## Verdict Notes")
    for e in report.get("entries", []):
        lines.append(
            f"- **{e['probe']} @ exp={e['exposure']} | {e['rule_id']} → {e['output_key']}**: "
            f"`{e['verdict']}` — {e['verdict_reason']}"
        )
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# ROI & Camera Helpers
# ---------------------------------------------------------------------------

def load_face_rois(config_dir: str, manifold: str, face: str) -> Tuple[List[Dict[str, Any]], Tuple[int, int]]:
    folder = manifold_data_subdirectory(manifold, config_dir)
    roi_path = os.path.join(config_dir, folder, face_roi_basename(face))
    if not os.path.isfile(roi_path):
        return [], (1280, 720)
    with open(roi_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    calib = (int(data.get("calib_width") or 1280), int(data.get("calib_height") or 720))
    rois: List[Dict[str, Any]] = []
    for i, c in enumerate(data.get("circles", [])):
        if isinstance(c, dict):
            coords = c.get("coords") or []
            if len(coords) < 2:
                continue
            name = str(c.get("name", f"H{i + 1}")).strip()
            cx, cy = coords[0], coords[1]
            r = coords[2] if len(coords) > 2 else 12
            w = c.get("w", r)
            h = c.get("h", r)
            angle = c.get("angle", 0)
        elif isinstance(c, list) and len(c) >= 3:
            name = f"H{i + 1}"
            cx, cy, r = c[0], c[1], c[2]
            w, h, angle = r, r, 0
        else:
            continue
        rois.append({
            "roi_id": f"{face}_{name}",
            "hole_id": name,
            "cx": cx,
            "cy": cy,
            "radius": r,
            "w": w,
            "h": h,
            "angle": angle,
        })
    return rois, calib


def make_roi_scaler(calib_w: int, calib_h: int, frame_w: int, frame_h: int):
    if not calib_w or not calib_h or (calib_w == frame_w and calib_h == frame_h):
        scale, ox, oy = 1.0, 0.0, 0.0
    else:
        scale = min(frame_w / float(calib_w), frame_h / float(calib_h))
        ox = (frame_w - calib_w * scale) / 2.0
        oy = (frame_h - calib_h * scale) / 2.0

    def _scale(roi: Dict[str, Any]) -> Tuple[int, int, int, int, float]:
        cx = int(round(roi["cx"] * scale + ox))
        cy = int(round(roi["cy"] * scale + oy))
        rw = max(1, int(round(roi.get("w", roi.get("radius", 12)) * scale)))
        rh = max(1, int(round(roi.get("h", roi.get("radius", 12)) * scale)))
        return cx, cy, rw, rh, float(roi.get("angle", 0))

    return _scale


def open_camera(usb_index: int, profile: Dict[str, Any]) -> Tuple[Optional[cv2.VideoCapture], str]:
    backend_name = str(profile.get("backend", "auto")).lower()
    if sys.platform == "darwin":
        candidates = [("avfoundation", cv2.CAP_AVFOUNDATION), ("any", cv2.CAP_ANY)]
    elif sys.platform == "win32":
        if backend_name == "dshow":
            candidates = [("dshow", cv2.CAP_DSHOW), ("msmf", cv2.CAP_MSMF), ("any", cv2.CAP_ANY)]
        else:
            candidates = [("dshow", cv2.CAP_DSHOW), ("any", cv2.CAP_ANY)]
    else:
        candidates = [("v4l2", cv2.CAP_V4L2), ("any", cv2.CAP_ANY)]

    for name, flag in candidates:
        cap = cv2.VideoCapture(usb_index, flag)
        if not cap.isOpened():
            cap.release()
            continue
        fourcc = profile.get("fourcc")
        if fourcc and sys.platform != "darwin":
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*str(fourcc)))
        if profile.get("width"):
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(profile["width"]))
        if profile.get("height"):
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(profile["height"]))
        if profile.get("fps"):
            cap.set(cv2.CAP_PROP_FPS, float(profile["fps"]))
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        live = False
        for _ in range(5):
            ok, frame = cap.read()
            if ok and frame is not None and float(np.max(frame)) > 1.5:
                live = True
                break
            time.sleep(0.06)
        if live:
            return cap, name
        cap.release()
    return None, "none"


def save_annotated_crop(
    frame: np.ndarray,
    spec: RoiPatchSpec,
    out_path: str,
    label: str,
    telemetry: Dict[str, Any],
) -> None:
    patch = frame[spec.y0:spec.y1, spec.x0:spec.x1].copy()
    if patch.size == 0:
        return
    # Highlight clipped pixels in magenta
    sat = (patch[:, :, 1] >= 250) & spec.core_mask
    patch[sat] = (255, 0, 255)
    # Draw core ellipse in cyan
    lcx = spec.cx - spec.x0
    lcy = spec.cy - spec.y0
    cv2.ellipse(patch, (lcx, lcy), (spec.rw, spec.rh), spec.angle, 0, 360, (255, 255, 0), 1)
    # Upscale small crops so they are easy to inspect visually
    scale = max(1, int(round(180.0 / max(1, max(patch.shape[0], patch.shape[1])))))
    vis = cv2.resize(patch, (patch.shape[1] * scale, patch.shape[0] * scale), interpolation=cv2.INTER_NEAREST)
    banner = np.zeros((44, max(vis.shape[1], 300), 3), dtype=np.uint8)
    canvas = np.zeros((vis.shape[0] + banner.shape[0], banner.shape[1], 3), dtype=np.uint8)
    canvas[:vis.shape[0], :vis.shape[1]] = vis
    canvas[vis.shape[0]:, :] = banner
    cv2.putText(canvas, label[:44], (6, vis.shape[0] + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1)
    stats_line = (
        f"flux={telemetry['effective_flux']:.0f} fill={telemetry['fill_ratio']:.2f} "
        f"sat={telemetry['sat_ratio']:.2f} gP90={telemetry['g_p90']:.0f}"
    )
    cv2.putText(canvas, stats_line, (6, vis.shape[0] + 34), cv2.FONT_HERSHEY_SIMPLEX, 0.40, (0, 255, 0), 1)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    cv2.imwrite(out_path, canvas)


def parse_exposure_token(token: str) -> Dict[str, Any]:
    tok = str(token or "auto").strip().lower()
    if tok in ("auto", "default", ""):
        return {"auto_exposure": True, "exposure": None, "gain": None, "auto_wb": True}
    val = float(tok)
    return {"auto_exposure": False, "exposure": val, "gain": 0.0, "auto_wb": False}


# ---------------------------------------------------------------------------
# Interactive Bench Execution
# ---------------------------------------------------------------------------

def run_live_meter(usb_index: int, face: str, config_dir: str, manifold: str, exposure_tok: str) -> int:
    profile = load_capture_profile(config_dir)
    cap, backend = open_camera(usb_index, profile)
    if cap is None:
        print(f"[ERROR] Could not open camera index {usb_index}")
        return 1
    try:
        props = parse_exposure_token(exposure_tok)
        report = apply_capture_props(cap, props, backend)
        print(f"[CAM] Opened USB {usb_index} backend={backend} props={report}")

        rois, (cw, ch) = load_face_rois(config_dir, manifold, face)
        ok, frame = cap.read()
        if not ok or frame is None:
            print("[ERROR] Failed initial frame read")
            return 1
        fh, fw = frame.shape[:2]
        if not rois:
            # Fallback single central ROI so live meter works even without saved ROIs
            rois = [{
                "roi_id": f"{face}_CENTER",
                "hole_id": "CENTER",
                "cx": fw // 2,
                "cy": fh // 2,
                "radius": 24,
                "w": 24,
                "h": 24,
                "angle": 0,
            }]
            cw, ch = fw, fh
        specs = build_roi_patch_specs(rois, fh, fw, make_roi_scaler(cw, ch, fw, fh))
        print(f"[METER] Watching {len(specs)} ROIs on Face {face} ({fw}x{fh}). Press Ctrl+C to stop.")
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                time.sleep(0.05)
                continue
            hits = []
            for hole_id, spec in specs.items():
                det, conf, px, g_peak, tel = measure_roi_patch(frame, spec, DEFAULT_RADIOMETRY_SETTINGS)
                if det or tel["effective_flux"] > 50.0:
                    hits.append((tel["effective_flux"], hole_id, det, tel))
            hits.sort(reverse=True)
            top = hits[:4]
            if top:
                summary = " | ".join(
                    f"{hid}:{'ON' if det else 'dim'} flux={tel['effective_flux']:.0f} "
                    f"core={tel['flux_core_excess']:.0f} halo={tel['halo_ring_flux']:.0f} "
                    f"fill={tel['fill_ratio']:.2f} sat={tel['sat_ratio']:.2f} bg={tel['bg_g_median']:.0f}"
                    for _, hid, det, tel in top
                )
            else:
                summary = f"no green signal (frame mean={float(np.mean(frame)):.1f})"
            print(f"\r{summary:<120}", end="", flush=True)
            time.sleep(0.2)
    except KeyboardInterrupt:
        print("\n[METER] Stopped.")
        return 0
    finally:
        cap.release()


def run_bench_session(args: argparse.Namespace) -> int:
    config_dir = os.path.join(PROJECT_ROOT, "config")
    profile = load_capture_profile(config_dir)
    folder = manifold_data_subdirectory(args.manifold, config_dir)
    rules_path = os.path.join(config_dir, folder, "connectivity_rules.json")
    all_rules = load_rules(rules_path)
    rule_by_id = {r.get("rule_id", ""): r for r in all_rules if r.get("rule_id")}

    # Determine target rules / outputs
    selected_targets: List[Tuple[str, str, List[Tuple[str, str]]]] = []
    if args.cam is not None and args.face and not args.rules:
        face = args.face.upper()
        rois, _ = load_face_rois(config_dir, args.manifold, face)
        if args.roi:
            chosen = [r["hole_id"] for r in rois if r["hole_id"] == args.roi] or [args.roi]
        elif rois:
            chosen = [rois[0]["hole_id"]]
        else:
            chosen = ["CENTER"]
        selected_targets.append((f"BENCH_{face}_{chosen[0]}", f"{face}_INPUT", [(face, h) for h in chosen]))
    else:
        rule_ids = args.rules or [
            "FACE_A_A1",
            "FACE_A_A7",
            "FACE_A_A20",
            "FACE_B_SEC. Z4-Z4 COUNTER",
        ]
        for rid in rule_ids:
            rule = rule_by_id.get(rid)
            if not rule:
                print(f"[WARN] Rule not found in {rules_path}: {rid}")
                continue
            in_face = rule.get("input", {}).get("face", "")
            in_hole = rule.get("input", {}).get("hole_id", "")
            outs: List[Tuple[str, str]] = []
            for o in rule.get("expected_outputs", []):
                cands = parse_face_to_faces(o.get("face", ""))
                f_use = cands[0] if cands else str(o.get("face", "")).upper()
                outs.append((f_use, str(o.get("hole_id", ""))))
            selected_targets.append((rid, f"{in_face}_{in_hole}", outs))

    if not selected_targets:
        print("[ERROR] No valid rules or ROIs selected.")
        return 1

    # Map required faces -> USB indices
    needed_faces = sorted({f for _, _, outs in selected_targets for f, _ in outs})
    face_to_usb: Dict[str, int] = {}
    if args.cam is not None and args.face:
        face_to_usb[args.face.upper()] = int(args.cam)
    else:
        for cam in load_cameras(os.path.join(config_dir, "cameras.json")):
            face_to_usb[str(cam.get("face", "")).upper()] = int(cam.get("usb_index", 0))

    caps: Dict[str, Tuple[cv2.VideoCapture, str]] = {}
    specs_by_face: Dict[str, Dict[str, RoiPatchSpec]] = {}
    for face in needed_faces:
        if face not in face_to_usb:
            print(f"[ERROR] No camera USB index configured for Face {face}. Use --cam <idx> --face {face}.")
            for c, _ in caps.values():
                c.release()
            return 1
        cap, backend = open_camera(face_to_usb[face], profile)
        if cap is None:
            print(f"[ERROR] Could not open camera for Face {face} (USB {face_to_usb[face]}).")
            for c, _ in caps.values():
                c.release()
            return 1
        caps[face] = (cap, backend)
        ok, frame = cap.read()
        fh, fw = frame.shape[:2] if (ok and frame is not None) else (800, 1280)
        rois, (cw, ch) = load_face_rois(config_dir, args.manifold, face)
        if not rois:
            rois = [{
                "roi_id": f"{face}_CENTER",
                "hole_id": "CENTER",
                "cx": fw // 2,
                "cy": fh // 2,
                "radius": 24,
                "w": 24,
                "h": 24,
                "angle": 0,
            }]
            cw, ch = fw, fh
        specs_by_face[face] = build_roi_patch_specs(rois, fh, fw, make_roi_scaler(cw, ch, fw, fh))
        print(f"[CAM] Face {face} ready (USB {face_to_usb[face]}, backend={backend}, {fw}x{fh}, {len(specs_by_face[face])} ROIs)")

    out_dir = args.out_dir or os.path.join(
        PROJECT_ROOT,
        "logs",
        "feasibility",
        f"{datetime.now().strftime('%Y-%m-%d_%H%M%S')}_{args.manifold}",
    )
    os.makedirs(out_dir, exist_ok=True)
    trials_csv_path = os.path.join(out_dir, "trials_summary.csv")
    frames_csv_path = os.path.join(out_dir, "frames_raw.csv")
    crops_dir = os.path.join(out_dir, "crops")

    exposures = [e.strip() for e in str(args.exposures).split(",") if e.strip()]
    conditions = [c.strip() for c in str(args.conditions).split(",") if c.strip()]

    trial_rows: List[Dict[str, Any]] = []
    if os.path.isfile(trials_csv_path):
        with open(trials_csv_path, "r", newline="", encoding="utf-8") as f:
            trial_rows = list(csv.DictReader(f))

    trial_fields = [
        "timestamp", "probe", "exposure", "rule_id", "output_key", "condition",
        "repeat", "n_frames", "flux_p75", "flux_median", "flux_p90",
        "fill_p75", "g_p90_median", "sat_ratio_p75", "bg_g_median", "duty_cycle",
    ]
    frame_fields = [
        "timestamp", "probe", "exposure", "rule_id", "output_key", "condition",
        "repeat", "t_rel", "detected", "effective_flux", "flux_core_excess",
        "halo_ring_flux", "fill_ratio", "g_peak", "g_p90", "sat_ratio", "bg_g_median",
    ]

    try:
        for exp_tok in exposures:
            props = parse_exposure_token(exp_tok)
            print(f"\n==================== EXPOSURE: {exp_tok} ====================")
            for face, (cap, backend) in caps.items():
                res = apply_capture_props(cap, props, backend)
                print(f"  Face {face} UVC readback: {res['readback']} warnings={res['warnings']}")
            time.sleep(0.4)

            for rule_id, input_desc, outputs in selected_targets:
                print(f"\n--- Rule {rule_id} (Insert into {input_desc} -> Outputs {outputs}) ---")
                for cond in conditions:
                    for rep in range(1, int(args.repeats) + 1):
                        prompt = (
                            f"[{args.probe} | exp={exp_tok} | {rule_id} | {cond} | rep {rep}/{args.repeats}] "
                            "Position probe/shim and press ENTER to record (or 's' + ENTER to skip): "
                        )
                        ans = input(prompt).strip().lower()
                        if ans == "s":
                            continue

                        t_start = time.time()
                        per_out_samples: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
                        best_frames: Dict[str, Tuple[float, np.ndarray, RoiPatchSpec, Dict[str, Any]]] = {}

                        while (time.time() - t_start) < float(args.dwell):
                            t_rel = time.time() - t_start
                            for out_face, out_hole in outputs:
                                cap, _ = caps[out_face]
                                ok, frame = cap.read()
                                if not ok or frame is None:
                                    continue
                                spec = specs_by_face[out_face].get(out_hole)
                                if spec is None:
                                    continue
                                det, _, _, _, tel = measure_roi_patch(frame, spec, DEFAULT_RADIOMETRY_SETTINGS)
                                out_key = f"{out_face}_{out_hole}"
                                sample = {
                                    "t_rel": round(t_rel, 3),
                                    "detected": det,
                                    **tel,
                                }
                                per_out_samples[out_key].append(sample)
                                prev = best_frames.get(out_key)
                                if prev is None or tel["effective_flux"] > prev[0]:
                                    best_frames[out_key] = (tel["effective_flux"], frame.copy(), spec, tel)
                            time.sleep(max(0.02, 1.0 / float(profile.get("fps", 5)) - 0.02))

                        # Persist frame + trial rows and save best-frame ROI crop
                        now_iso = datetime.now().isoformat(timespec="seconds")
                        write_f_hdr = not os.path.isfile(frames_csv_path)
                        with open(frames_csv_path, "a", newline="", encoding="utf-8") as ff:
                            fw_csv = csv.DictWriter(ff, fieldnames=frame_fields)
                            if write_f_hdr:
                                fw_csv.writeheader()
                            for out_key, samples in per_out_samples.items():
                                for s in samples:
                                    fw_csv.writerow({
                                        "timestamp": now_iso,
                                        "probe": args.probe,
                                        "exposure": exp_tok,
                                        "rule_id": rule_id,
                                        "output_key": out_key,
                                        "condition": cond,
                                        "repeat": rep,
                                        "t_rel": s["t_rel"],
                                        "detected": s["detected"],
                                        "effective_flux": s["effective_flux"],
                                        "flux_core_excess": s["flux_core_excess"],
                                        "halo_ring_flux": s["halo_ring_flux"],
                                        "fill_ratio": s["fill_ratio"],
                                        "g_peak": s["g_peak"],
                                        "g_p90": s["g_p90"],
                                        "sat_ratio": s["sat_ratio"],
                                        "bg_g_median": s["bg_g_median"],
                                    })

                        write_t_hdr = not os.path.isfile(trials_csv_path)
                        with open(trials_csv_path, "a", newline="", encoding="utf-8") as tf:
                            tw_csv = csv.DictWriter(tf, fieldnames=trial_fields)
                            if write_t_hdr:
                                tw_csv.writeheader()
                            for out_key, samples in per_out_samples.items():
                                agg = aggregate_dwell_samples(samples, trim_initial_s=0.4)
                                row = {
                                    "timestamp": now_iso,
                                    "probe": args.probe,
                                    "exposure": exp_tok,
                                    "rule_id": rule_id,
                                    "output_key": out_key,
                                    "condition": cond,
                                    "repeat": rep,
                                    **agg,
                                }
                                tw_csv.writerow(row)
                                trial_rows.append(row)
                                print(
                                    f"  -> {out_key}: flux_p75={agg['flux_p75']:.0f} "
                                    f"fill_p75={agg['fill_p75']:.2f} sat={agg['sat_ratio_p75']:.2f} "
                                    f"duty={agg['duty_cycle']:.2f}"
                                )
                                if out_key in best_frames:
                                    _, bframe, bspec, btel = best_frames[out_key]
                                    safe_name = f"{args.probe}_{exp_tok}_{rule_id}_{out_key}_{cond}_r{rep}.png"
                                    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in safe_name)
                                    save_annotated_crop(
                                        bframe,
                                        bspec,
                                        os.path.join(crops_dir, safe_name),
                                        f"{args.probe} {exp_tok} {cond} r{rep}",
                                        btel,
                                    )
    finally:
        for cap, _ in caps.values():
            cap.release()

    report = compute_separability_report(trial_rows)
    json_path = os.path.join(out_dir, "separability_report.json")
    md_path = os.path.join(out_dir, "separability_report.md")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(render_separability_markdown(report))

    print(f"\n[DONE] Reports saved to:\n  {json_path}\n  {md_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase-0 Internal Burr Feasibility Bench Harness")
    parser.add_argument("--manifold", default="DALIA", help="Manifold label (default: DALIA)")
    parser.add_argument("--rules", nargs="*", help="Rule IDs to test (e.g. FACE_A_A1 FACE_A_A7)")
    parser.add_argument("--cam", type=int, default=None, help="Single-camera USB index override")
    parser.add_argument("--face", type=str, default=None, help="Face letter for single-camera mode (A-F)")
    parser.add_argument("--roi", type=str, default=None, help="Specific ROI hole_id in single-camera mode")
    parser.add_argument("--probe", default="jd303_focused", help="Probe label (e.g. jd303_focused, jd303_defocused, led_525nm_usb)")
    parser.add_argument("--exposures", default="auto,-6,-8,-9", help="Comma-separated exposure tokens")
    parser.add_argument("--conditions", default=",".join(DEFAULT_CONDITIONS), help="Comma-separated test conditions")
    parser.add_argument("--repeats", type=int, default=5, help="Repeats per condition (default: 5)")
    parser.add_argument("--dwell", type=float, default=2.5, help="Seconds per trial dwell (default: 2.5)")
    parser.add_argument("--out-dir", default=None, help="Output directory (reuse to combine A/B probe runs)")
    parser.add_argument("--live-meter", action="store_true", help="Stream live ROI flux/clipping telemetry")
    parser.add_argument("--analyze-only", default=None, help="Recompute report from an existing trials_summary.csv")
    args = parser.parse_args()

    if args.analyze_only:
        with open(args.analyze_only, "r", newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        report = compute_separability_report(rows)
        out_dir = os.path.dirname(os.path.abspath(args.analyze_only))
        with open(os.path.join(out_dir, "separability_report.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        md = render_separability_markdown(report)
        with open(os.path.join(out_dir, "separability_report.md"), "w", encoding="utf-8") as f:
            f.write(md)
        print(md)
        return 0

    if args.live_meter:
        usb = 0 if args.cam is None else args.cam
        face = (args.face or "A").upper()
        exp = str(args.exposures).split(",")[0].strip()
        return run_live_meter(usb, face, os.path.join(PROJECT_ROOT, "config"), args.manifold, exp)

    return run_bench_session(args)


if __name__ == "__main__":
    raise SystemExit(main())
