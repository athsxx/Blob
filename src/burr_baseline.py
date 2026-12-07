"""
Golden-Manifold Burr Baseline, Session Power Reference & Deterministic Scorer.

Loads `config/<MANIFOLD>/burr_baseline.json` (when present) and evaluates
whether a rule whose connectivity passed (all mandatory outputs lit) shows
radiometric attenuation or multi-output branch skew indicative of a 20-80%
internal burr or foreign object.

Design Guarantees:
- Pure deterministic math (zero ML, zero cloud, <0.2 ms per rule evaluation).
- Graceful degradation: missing baseline file or uncalibrated rule falls back
  cleanly to normal binary PASS/FAIL with zero side effects.
- Session power normalization (`session_power_scale`) compensates for JD-303
  DPSS thermal warm-up and 18650 battery drift across a 70-hole inspection.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

BURR_BASELINE_SCHEMA_VERSION = 1

DEFAULT_BURR_POLICY: Dict[str, Any] = {
    "enabled": True,
    "window_aggregation": "p75",    # "p75" (robust against handheld dip) or "median"
    "trim_initial_s": 0.4,          # discard initial laser-insertion ramp
    "warn_flux_ratio": 0.65,        # flag WARN if obs_flux < 65% of golden
    "warn_fill_ratio": 0.55,        # fallback fill-ratio guard when core clips
    "balance_warn_delta": 0.25,     # flag WARN if multi-output branch share drops > 25 pts
    "saturation_clip_guard": 0.60,  # sat_ratio threshold activating fill-ratio guard
    "min_snr_ratio": 4.0,           # golden flux must exceed 4x ambient floor to be gradeable
}


@dataclass
class BurrAssessment:
    """Deterministic burr evaluation result for a single rule dwell."""
    is_suspect: bool = False
    burr_score: Optional[float] = None
    reason: str = ""
    output_metrics: Dict[str, Any] = field(default_factory=dict)
    graded: bool = False


def merged_policy(baseline: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    pol = dict(DEFAULT_BURR_POLICY)
    if isinstance(baseline, dict) and isinstance(baseline.get("policy"), dict):
        pol.update(baseline["policy"])
    return pol


def compute_session_power_scale(
    baseline: Optional[Dict[str, Any]],
    observed_ref_flux: float,
) -> Tuple[float, bool, str]:
    """
    Compute `session_power_scale = observed_ref_flux / golden_ref_flux` from a
    2-second session-start reference check (compensates JD-303 DPSS/18650 drift).

    Returns:
        (scale, is_valid, message)
    """
    if not isinstance(baseline, dict):
        return 1.0, True, "No baseline loaded; scale=1.0"
    ref = baseline.get("session_reference")
    if not isinstance(ref, dict) or not ref.get("enabled", False):
        return 1.0, True, "Session power reference disabled; scale=1.0"

    golden_ref = float(ref.get("golden_ref_flux") or 0.0)
    if golden_ref <= 1e-6:
        return 1.0, False, "Invalid golden_ref_flux in baseline (<=0)"

    raw_scale = float(observed_ref_flux) / golden_ref
    bounds = ref.get("valid_scale_range") or [0.40, 2.00]
    lo = float(bounds[0]) if len(bounds) >= 1 else 0.40
    hi = float(bounds[1]) if len(bounds) >= 2 else 2.00

    if raw_scale < lo or raw_scale > hi:
        clamped = max(lo, min(hi, raw_scale))
        return (
            round(clamped, 4),
            False,
            f"Probe power scale {raw_scale:.2f} outside [{lo:.2f}, {hi:.2f}] "
            f"(obs={observed_ref_flux:.0f} vs golden={golden_ref:.0f}) — check battery/optics",
        )
    return round(raw_scale, 4), True, f"Session power scale OK ({raw_scale:.2f}x)"


def _aggregate_series(values: List[float], mode: str = "p75") -> float:
    if not values:
        return 0.0
    arr = np.asarray(values, dtype=np.float64)
    if str(mode).lower() == "median":
        return float(np.median(arr))
    return float(np.percentile(arr, 75))


def _trim_samples(
    samples: List[Dict[str, Any]],
    trim_initial_s: float,
) -> List[Dict[str, Any]]:
    if not samples:
        return []
    # Filter out held/duplicated USB frames if tagged
    fresh = [s for s in samples if not s.get("is_held_frame", False)]
    if not fresh:
        fresh = samples
    if trim_initial_s <= 0.0 or len(fresh) <= 2:
        return fresh
    t0 = float(fresh[0].get("t", 0.0))
    trimmed = [s for s in fresh if (float(s.get("t", 0.0)) - t0) >= trim_initial_s]
    return trimmed if len(trimmed) >= 2 else fresh


def build_rule_baseline_entry(
    samples_by_output: Dict[str, List[Dict[str, Any]]],
    ambient_floor: Optional[Dict[str, Dict[str, Any]]] = None,
    policy: Optional[Dict[str, Any]] = None,
    repeats: int = 1,
) -> Dict[str, Any]:
    """
    Build a calibrated `rules[rule_id]` dict from golden-manifold dwell samples.

    `samples_by_output`: `{ "F_A2": [ {t, effective_flux, fill_ratio, g_p90, sat_ratio, ...}, ... ] }`
    """
    pol = {**DEFAULT_BURR_POLICY, **(policy or {})}
    trim_s = float(pol["trim_initial_s"])
    agg_mode = str(pol["window_aggregation"])
    min_snr = float(pol["min_snr_ratio"])
    sat_guard = float(pol["saturation_clip_guard"])

    raw_stats: Dict[str, Dict[str, Any]] = {}
    total_flux = 0.0

    for out_key, samples in samples_by_output.items():
        trimmed = _trim_samples(samples, trim_s)
        fluxes = [float(s.get("effective_flux", 0.0)) for s in trimmed]
        fills = [float(s.get("fill_ratio", 0.0)) for s in trimmed]
        gp90s = [float(s.get("g_p90", 0.0)) for s in trimmed]
        sats = [float(s.get("sat_ratio", 0.0)) for s in trimmed]

        flux_rep = _aggregate_series(fluxes, agg_mode)
        flux_iqr = float(np.percentile(fluxes, 75) - np.percentile(fluxes, 25)) if fluxes else 0.0
        fill_rep = _aggregate_series(fills, agg_mode)
        gp90_med = float(np.median(gp90s)) if gp90s else 0.0
        sat_med = float(np.median(sats)) if sats else 0.0

        amb = (ambient_floor or {}).get(out_key) or {}
        amb_p95 = float(amb.get("roi_excess_p95", 0.0))
        gradeable = True
        note = ""
        if flux_rep <= 1e-3:
            gradeable = False
            note = "zero golden flux"
        elif amb_p95 > 0.0 and flux_rep < (min_snr * amb_p95):
            gradeable = False
            note = f"low SNR ({flux_rep:.0f} < {min_snr:.1f}x ambient {amb_p95:.0f})"
        elif sat_med >= sat_guard:
            note = f"high clipping (sat_ratio={sat_med:.2f}); fill-ratio guard active"

        total_flux += max(0.0, flux_rep)
        raw_stats[out_key] = {
            "flux_median": round(flux_rep, 2),
            "flux_iqr": round(flux_iqr, 2),
            "fill_median": round(fill_rep, 4),
            "g_p90_median": round(gp90_med, 1),
            "sat_ratio_median": round(sat_med, 4),
            "golden_share": 0.0,
            "gradeable": gradeable,
            "gradeable_note": note,
            "warn_flux_ratio_override": None,
        }

    for out_key, st in raw_stats.items():
        if total_flux > 1e-6:
            st["golden_share"] = round(max(0.0, float(st["flux_median"])) / total_flux, 4)

    passage_type = "multi_output" if len(raw_stats) >= 2 else "single_output"
    return {
        "calibrated": bool(raw_stats),
        "calibrated_at": datetime.now().isoformat(timespec="seconds"),
        "repeats": int(repeats),
        "passage_type": passage_type,
        "outputs": raw_stats,
    }


def evaluate_rule_burr(
    rule_id: str,
    samples_by_output: Dict[str, List[Dict[str, Any]]],
    baseline: Optional[Dict[str, Any]],
    session_power_scale: float = 1.0,
) -> BurrAssessment:
    """
    Evaluate buffered dwell telemetry against a calibrated golden rule entry.

    Returns a `BurrAssessment` with `is_suspect=True` when any gradeable output
    shows partial blockage attenuation or multi-output branch skew.
    """
    if not isinstance(baseline, dict) or not rule_id:
        return BurrAssessment(graded=False)

    pol = merged_policy(baseline)
    if not pol.get("enabled", True):
        return BurrAssessment(graded=False)

    rules_map = baseline.get("rules")
    if not isinstance(rules_map, dict):
        return BurrAssessment(graded=False)

    rule_cfg = rules_map.get(rule_id)
    if not isinstance(rule_cfg, dict) or not rule_cfg.get("calibrated", False):
        return BurrAssessment(graded=False)

    outputs_cfg = rule_cfg.get("outputs")
    if not isinstance(outputs_cfg, dict) or not outputs_cfg:
        return BurrAssessment(graded=False)

    trim_s = float(pol["trim_initial_s"])
    agg_mode = str(pol["window_aggregation"])
    default_warn_flux = float(pol["warn_flux_ratio"])
    warn_fill = float(pol["warn_fill_ratio"])
    balance_delta = float(pol["balance_warn_delta"])
    sat_guard = float(pol["saturation_clip_guard"])
    power_scale = max(0.05, float(session_power_scale or 1.0))

    obs_by_out: Dict[str, Dict[str, Any]] = {}
    gradeable_keys: List[str] = []

    for out_key, gold in outputs_cfg.items():
        if not isinstance(gold, dict) or not gold.get("gradeable", True):
            continue
        samples = samples_by_output.get(out_key) or []
        if not samples:
            continue
        trimmed = _trim_samples(samples, trim_s)
        if not trimmed:
            continue

        obs_flux = _aggregate_series(
            [float(s.get("effective_flux", 0.0)) for s in trimmed],
            agg_mode,
        )
        obs_fill = _aggregate_series(
            [float(s.get("fill_ratio", 0.0)) for s in trimmed],
            agg_mode,
        )
        obs_sat = _aggregate_series(
            [float(s.get("sat_ratio", 0.0)) for s in trimmed],
            "median",
        )
        gold_flux = float(gold.get("flux_median") or 0.0)
        gold_fill = float(gold.get("fill_median") or 0.0)
        gold_sat = float(gold.get("sat_ratio_median") or 0.0)
        gold_share = float(gold.get("golden_share") or 0.0)
        expected_flux = gold_flux * power_scale

        if expected_flux <= 1e-6:
            continue

        flux_ratio = obs_flux / expected_flux
        fill_ratio = (obs_fill / gold_fill) if gold_fill > 1e-6 else 1.0

        obs_by_out[out_key] = {
            "n_frames": len(trimmed),
            "obs_flux": round(obs_flux, 2),
            "expected_flux": round(expected_flux, 2),
            "flux_ratio": round(flux_ratio, 3),
            "obs_fill": round(obs_fill, 4),
            "fill_ratio": round(fill_ratio, 3),
            "obs_sat_ratio": round(obs_sat, 4),
            "golden_sat_ratio": round(gold_sat, 4),
            "golden_share": round(gold_share, 4),
            "obs_share": 0.0,
            "share_delta": 0.0,
            "warn_flux_threshold": float(
                gold.get("warn_flux_ratio_override")
                if gold.get("warn_flux_ratio_override") is not None
                else default_warn_flux
            ),
        }
        gradeable_keys.append(out_key)

    if not gradeable_keys:
        return BurrAssessment(graded=False)

    # Multi-output branch shares (cancels common-mode laser power drift!)
    is_multi = len(gradeable_keys) >= 2
    if is_multi:
        total_obs_flux = sum(max(0.0, float(obs_by_out[k]["obs_flux"])) for k in gradeable_keys)
        for k in gradeable_keys:
            obs_share = (max(0.0, float(obs_by_out[k]["obs_flux"])) / total_obs_flux) if total_obs_flux > 1e-6 else 0.0
            gold_share = float(obs_by_out[k]["golden_share"])
            obs_by_out[k]["obs_share"] = round(obs_share, 4)
            obs_by_out[k]["share_delta"] = round(obs_share - gold_share, 4)

    reasons: List[str] = []
    flux_ratios: List[float] = []

    for k in gradeable_keys:
        m = obs_by_out[k]
        fr = float(m["flux_ratio"])
        flr = float(m["fill_ratio"])
        flux_ratios.append(fr)

        if fr < float(m["warn_flux_threshold"]):
            reasons.append(
                f"{k} flux {fr * 100:.0f}% of golden "
                f"({m['obs_flux']:.0f} vs {m['expected_flux']:.0f})"
            )
        elif float(m["golden_sat_ratio"]) >= sat_guard and flr < warn_fill:
            reasons.append(
                f"{k} fill {flr * 100:.0f}% of golden (saturated-core guard)"
            )

        if is_multi:
            sd = float(m["share_delta"])
            if sd < -balance_delta and fr < 0.85:
                reasons.append(
                    f"{k} branch share dropped {abs(sd) * 100:.0f}% "
                    f"({m['obs_share'] * 100:.0f}% vs golden {m['golden_share'] * 100:.0f}%)"
                )

    min_score = round(min(flux_ratios), 3) if flux_ratios else None
    return BurrAssessment(
        is_suspect=bool(reasons),
        burr_score=min_score,
        reason="; ".join(reasons),
        output_metrics=obs_by_out,
        graded=True,
    )
