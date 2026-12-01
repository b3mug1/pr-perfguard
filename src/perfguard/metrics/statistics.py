"""Statistical analysis utilities: MAD, outlier detection, bootstrap CI, and stability."""

from __future__ import annotations

import random
import statistics

from perfguard.config import ThresholdConfig
from perfguard.metrics.latency import median_absolute_deviation, percentile
from perfguard.models import RunReport, StabilityAssessment

_MAD_NORMAL_CONSISTENCY = 1.4826
_MODIFIED_Z_FACTOR = 0.6745


def mad_cv_pct(values: list[float]) -> float:
    """Compute robust relative variability (1.4826 * MAD / median * 100%)."""
    if len(values) < 2:
        return 0.0
    med = statistics.median(values)
    if med <= 0:
        return 0.0
    mad = median_absolute_deviation(values)
    return (_MAD_NORMAL_CONSISTENCY * mad / med) * 100.0


def detect_outliers_mad(
    values: list[float],
    threshold: float = 3.5,
) -> tuple[list[float], list[int]]:
    """Detect outliers using Iglewicz & Hoaglin's modified Z-score.

    Returns (inlier_values, outlier_indices).
    """
    if len(values) < 3:
        return list(values), []

    med = statistics.median(values)
    mad = median_absolute_deviation(values)
    if mad <= 0:
        return list(values), []

    inliers: list[float] = []
    outlier_indices: list[int] = []
    for idx, val in enumerate(values):
        mod_z = abs(_MODIFIED_Z_FACTOR * (val - med) / mad)
        if mod_z > threshold:
            outlier_indices.append(idx)
        else:
            inliers.append(val)

    if not inliers:
        return list(values), []
    return inliers, outlier_indices


def bootstrap_pct_change_ci(
    baseline_samples: list[float],
    current_samples: list[float],
    *,
    confidence_level: float = 0.95,
    iterations: int = 1000,
    seed: int = 42,
) -> tuple[float, float] | None:
    """Compute a deterministic bootstrap confidence interval for % change in median.

    Returns (ci_low_pct, ci_high_pct) or None if samples are insufficient (< 2).
    """
    if len(baseline_samples) < 2 or len(current_samples) < 2:
        return None

    rng = random.Random(seed)
    n_base = len(baseline_samples)
    n_cur = len(current_samples)
    deltas: list[float] = []

    for _ in range(iterations):
        base_boot = rng.choices(baseline_samples, k=n_base)
        cur_boot = rng.choices(current_samples, k=n_cur)
        base_med = statistics.median(base_boot)
        cur_med = statistics.median(cur_boot)
        if base_med <= 0:
            deltas.append(0.0 if cur_med <= 0 else 100.0)
        else:
            deltas.append(((cur_med - base_med) / base_med) * 100.0)

    deltas.sort()
    alpha = 1.0 - confidence_level
    low_p = (alpha / 2.0) * 100.0
    high_p = (1.0 - alpha / 2.0) * 100.0
    return round(percentile(deltas, low_p), 2), round(percentile(deltas, high_p), 2)


def assess_stability(
    baseline: RunReport,
    current: RunReport,
    thresholds: ThresholdConfig,
) -> StabilityAssessment:
    """Assess whether baseline and current measurements are sufficient and stable."""
    reasons: list[str] = []
    sufficient = True

    if baseline.total_requests < thresholds.min_request_samples:
        sufficient = False
        reasons.append(
            f"Baseline request count ({baseline.total_requests}) is below minimum "
            f"required ({thresholds.min_request_samples})"
        )
    if current.total_requests < thresholds.min_request_samples:
        sufficient = False
        reasons.append(
            f"Current request count ({current.total_requests}) is below minimum "
            f"required ({thresholds.min_request_samples})"
        )

    base_repeats = [s.p95_ms for s in baseline.repeat_samples]
    cur_repeats = [s.p95_ms for s in current.repeat_samples]
    base_sample_count = len(base_repeats) if base_repeats else 1
    cur_sample_count = len(cur_repeats) if cur_repeats else 1

    if base_sample_count < thresholds.min_repeats:
        sufficient = False
        reasons.append(
            f"Baseline repeat count ({base_sample_count}) is below minimum "
            f"required ({thresholds.min_repeats})"
        )
    if cur_sample_count < thresholds.min_repeats:
        sufficient = False
        reasons.append(
            f"Current repeat count ({cur_sample_count}) is below minimum "
            f"required ({thresholds.min_repeats})"
        )

    stable = True
    outliers_detected = 0
    base_mad_pct: float | None = None
    cur_mad_pct: float | None = None

    if len(base_repeats) >= 3:
        clean_base, base_outliers = detect_outliers_mad(
            base_repeats, threshold=thresholds.outlier_mad_threshold
        )
        outliers_detected += len(base_outliers)
        base_mad_pct = round(mad_cv_pct(clean_base), 2)
        if base_mad_pct > thresholds.max_cv_mad_pct:
            stable = False
            reasons.append(
                f"Baseline p95 variability ({base_mad_pct:.1f}% MAD-CV) exceeds "
                f"stability limit ({thresholds.max_cv_mad_pct:.1f}%)"
            )

    if len(cur_repeats) >= 3:
        clean_cur, cur_outliers = detect_outliers_mad(
            cur_repeats, threshold=thresholds.outlier_mad_threshold
        )
        outliers_detected += len(cur_outliers)
        cur_mad_pct = round(mad_cv_pct(clean_cur), 2)
        if cur_mad_pct > thresholds.max_cv_mad_pct:
            stable = False
            reasons.append(
                f"Current p95 variability ({cur_mad_pct:.1f}% MAD-CV) exceeds "
                f"stability limit ({thresholds.max_cv_mad_pct:.1f}%)"
            )

    return StabilityAssessment(
        stable=stable,
        sufficient_samples=sufficient,
        baseline_samples=base_sample_count,
        current_samples=cur_sample_count,
        min_required_samples=thresholds.min_repeats,
        baseline_mad_pct=base_mad_pct,
        current_mad_pct=cur_mad_pct,
        outliers_detected=outliers_detected,
        reasons=reasons,
    )
