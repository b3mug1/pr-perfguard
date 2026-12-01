"""Statistical regression detection at service and endpoint levels."""

from __future__ import annotations

from perfguard.comparison.validation import validate_baseline_compatibility
from perfguard.config import ThresholdConfig
from perfguard.metrics.statistics import assess_stability, bootstrap_pct_change_ci
from perfguard.models import (
    ComparisonResult,
    EndpointReport,
    MetricDelta,
    RunReport,
    Verdict,
)


def pct_change(baseline: float, current: float) -> float:
    """Compute percentage change from baseline to current."""
    if baseline <= 0:
        return 0.0 if current <= 0 else 100.0
    return ((current - baseline) / baseline) * 100.0


def _evaluate_latency_delta(
    *,
    name: str,
    baseline_val: float,
    current_val: float,
    max_regression_pct: float,
    min_delta_ms: float,
    baseline_samples: list[float] | None = None,
    current_samples: list[float] | None = None,
    thresholds: ThresholdConfig,
    scope: str = "service",
) -> MetricDelta:
    pct_delta = pct_change(baseline_val, current_val)
    abs_delta = current_val - baseline_val
    ci = (
        bootstrap_pct_change_ci(
            baseline_samples,
            current_samples,
            confidence_level=thresholds.confidence_level,
            iterations=thresholds.bootstrap_iterations,
        )
        if baseline_samples and current_samples
        else None
    )

    exceeds_pct = pct_delta > max_regression_pct
    exceeds_floor = min_delta_ms <= 0 or abs_delta > min_delta_ms
    regressed = exceeds_pct and exceeds_floor

    reason = ""
    if not regressed:
        verdict = Verdict.PASS
        passed = True
    elif (
        ci is not None
        and baseline_samples is not None
        and current_samples is not None
        and len(baseline_samples) >= 3
        and len(current_samples) >= 3
        and ci[0] <= 0.0
    ):
        # Point estimate exceeded threshold, but bootstrap CI includes 0% change.
        verdict = Verdict.INCONCLUSIVE
        passed = False
        reason = (
            f"Observed +{pct_delta:.1f}% change, but {int(thresholds.confidence_level * 100)}% CI "
            f"[{ci[0]:+.1f}%, {ci[1]:+.1f}%] includes 0%"
        )
    else:
        verdict = Verdict.FAIL
        passed = False
        reason = f"Exceeded +{max_regression_pct:.1f}% threshold"

    label = f"<= +{max_regression_pct:.1f}%"
    if min_delta_ms > 0:
        label = f"{label} (>{min_delta_ms:.1f}ms)"

    return MetricDelta(
        name=name,
        unit="ms",
        baseline=baseline_val,
        current=current_val,
        delta_pct=round(pct_delta, 2),
        threshold_label=label,
        passed=passed,
        verdict=verdict,
        abs_delta=round(abs_delta, 3),
        ci_low_pct=ci[0] if ci else None,
        ci_high_pct=ci[1] if ci else None,
        reason=reason,
        scope=scope,
    )


def _evaluate_rps_delta(
    *,
    name: str,
    baseline_val: float,
    current_val: float,
    max_drop_pct: float,
    baseline_samples: list[float] | None = None,
    current_samples: list[float] | None = None,
    thresholds: ThresholdConfig,
    scope: str = "service",
) -> MetricDelta:
    rps_delta = pct_change(baseline_val, current_val)
    rps_drop = -rps_delta
    ci = (
        bootstrap_pct_change_ci(
            baseline_samples,
            current_samples,
            confidence_level=thresholds.confidence_level,
            iterations=thresholds.bootstrap_iterations,
        )
        if baseline_samples and current_samples
        else None
    )

    if rps_drop <= max_drop_pct:
        verdict = Verdict.PASS
        passed = True
        reason = ""
    elif (
        ci is not None
        and baseline_samples is not None
        and current_samples is not None
        and len(baseline_samples) >= 3
        and len(current_samples) >= 3
        and ci[1] >= 0.0
    ):
        verdict = Verdict.INCONCLUSIVE
        passed = False
        reason = (
            f"Observed {rps_delta:+.1f}% RPS change, but {int(thresholds.confidence_level * 100)}% CI "
            f"[{ci[0]:+.1f}%, {ci[1]:+.1f}%] includes 0%"
        )
    else:
        verdict = Verdict.FAIL
        passed = False
        reason = f"RPS drop {rps_drop:.1f}% exceeded {max_drop_pct:.1f}% limit"

    return MetricDelta(
        name=name,
        unit="req/s",
        baseline=baseline_val,
        current=current_val,
        delta_pct=round(rps_delta, 2),
        threshold_label=f"drop <= {max_drop_pct:.1f}%",
        passed=passed,
        verdict=verdict,
        abs_delta=round(current_val - baseline_val, 2),
        ci_low_pct=ci[0] if ci else None,
        ci_high_pct=ci[1] if ci else None,
        reason=reason,
        scope=scope,
    )


def _compare_endpoint(
    base_ep: EndpointReport,
    cur_ep: EndpointReport,
    baseline: RunReport,
    current: RunReport,
    thresholds: ThresholdConfig,
) -> list[MetricDelta]:
    ep_id = cur_ep.endpoint_id
    base_p95_samples = [
        s.endpoints[ep_id]["p95_ms"]
        for s in baseline.repeat_samples
        if ep_id in s.endpoints and "p95_ms" in s.endpoints[ep_id]
    ]
    cur_p95_samples = [
        s.endpoints[ep_id]["p95_ms"]
        for s in current.repeat_samples
        if ep_id in s.endpoints and "p95_ms" in s.endpoints[ep_id]
    ]
    base_p99_samples = [
        s.endpoints[ep_id]["p99_ms"]
        for s in baseline.repeat_samples
        if ep_id in s.endpoints and "p99_ms" in s.endpoints[ep_id]
    ]
    cur_p99_samples = [
        s.endpoints[ep_id]["p99_ms"]
        for s in current.repeat_samples
        if ep_id in s.endpoints and "p99_ms" in s.endpoints[ep_id]
    ]
    base_rps_samples = [
        s.endpoints[ep_id]["rps"]
        for s in baseline.repeat_samples
        if ep_id in s.endpoints and "rps" in s.endpoints[ep_id]
    ]
    cur_rps_samples = [
        s.endpoints[ep_id]["rps"]
        for s in current.repeat_samples
        if ep_id in s.endpoints and "rps" in s.endpoints[ep_id]
    ]

    err_pp = round(cur_ep.error_rate_pct - base_ep.error_rate_pct, 2)
    err_passed = cur_ep.error_rate_pct <= thresholds.max_error_rate_pct

    return [
        _evaluate_latency_delta(
            name="p95 Latency",
            baseline_val=base_ep.p95_ms,
            current_val=cur_ep.p95_ms,
            max_regression_pct=thresholds.max_p95_regression_pct,
            min_delta_ms=thresholds.min_p95_delta_ms,
            baseline_samples=base_p95_samples,
            current_samples=cur_p95_samples,
            thresholds=thresholds,
            scope=ep_id,
        ),
        _evaluate_latency_delta(
            name="p99 Latency",
            baseline_val=base_ep.p99_ms,
            current_val=cur_ep.p99_ms,
            max_regression_pct=thresholds.max_p99_regression_pct,
            min_delta_ms=thresholds.min_p99_delta_ms,
            baseline_samples=base_p99_samples,
            current_samples=cur_p99_samples,
            thresholds=thresholds,
            scope=ep_id,
        ),
        _evaluate_rps_delta(
            name="Throughput (RPS)",
            baseline_val=base_ep.rps,
            current_val=cur_ep.rps,
            max_drop_pct=thresholds.max_rps_drop_pct,
            baseline_samples=base_rps_samples,
            current_samples=cur_rps_samples,
            thresholds=thresholds,
            scope=ep_id,
        ),
        MetricDelta(
            name="Error Rate",
            unit="%",
            baseline=base_ep.error_rate_pct,
            current=cur_ep.error_rate_pct,
            delta_pct=err_pp,
            threshold_label=f"<= {thresholds.max_error_rate_pct:.1f}%",
            passed=err_passed,
            verdict=Verdict.PASS if err_passed else Verdict.FAIL,
            abs_delta=err_pp,
            reason="" if err_passed else f"Error rate {cur_ep.error_rate_pct:.2f}% > {thresholds.max_error_rate_pct:.1f}%",
            scope=ep_id,
        ),
    ]


def compare_reports(
    baseline: RunReport,
    current: RunReport,
    thresholds: ThresholdConfig,
    *,
    check_compatibility: bool = True,
) -> ComparisonResult:
    """Compare current PR metrics against baseline and evaluate thresholds."""
    if check_compatibility:
        validate_baseline_compatibility(baseline, current)

    stability = assess_stability(baseline, current, thresholds)

    base_p95 = [s.p95_ms for s in baseline.repeat_samples]
    cur_p95 = [s.p95_ms for s in current.repeat_samples]
    base_p99 = [s.p99_ms for s in baseline.repeat_samples]
    cur_p99 = [s.p99_ms for s in current.repeat_samples]
    base_rps = [s.rps for s in baseline.repeat_samples]
    cur_rps = [s.rps for s in current.repeat_samples]

    deltas: list[MetricDelta] = [
        MetricDelta(
            name="p50 Latency",
            unit="ms",
            baseline=baseline.p50_ms,
            current=current.p50_ms,
            delta_pct=round(pct_change(baseline.p50_ms, current.p50_ms), 2),
            threshold_label="info",
            passed=True,
            verdict=Verdict.PASS,
            abs_delta=round(current.p50_ms - baseline.p50_ms, 3),
        ),
        _evaluate_latency_delta(
            name="p95 Latency",
            baseline_val=baseline.p95_ms,
            current_val=current.p95_ms,
            max_regression_pct=thresholds.max_p95_regression_pct,
            min_delta_ms=thresholds.min_p95_delta_ms,
            baseline_samples=base_p95,
            current_samples=cur_p95,
            thresholds=thresholds,
        ),
        _evaluate_latency_delta(
            name="p99 Latency",
            baseline_val=baseline.p99_ms,
            current_val=current.p99_ms,
            max_regression_pct=thresholds.max_p99_regression_pct,
            min_delta_ms=thresholds.min_p99_delta_ms,
            baseline_samples=base_p99,
            current_samples=cur_p99,
            thresholds=thresholds,
        ),
        _evaluate_rps_delta(
            name="Throughput (RPS)",
            baseline_val=baseline.rps,
            current_val=current.rps,
            max_drop_pct=thresholds.max_rps_drop_pct,
            baseline_samples=base_rps,
            current_samples=cur_rps,
            thresholds=thresholds,
        ),
    ]

    err_pp = round(current.error_rate_pct - baseline.error_rate_pct, 2)
    err_passed = current.error_rate_pct <= thresholds.max_error_rate_pct
    deltas.append(
        MetricDelta(
            name="Error Rate",
            unit="%",
            baseline=baseline.error_rate_pct,
            current=current.error_rate_pct,
            delta_pct=err_pp,
            threshold_label=f"<= {thresholds.max_error_rate_pct:.1f}%",
            passed=err_passed,
            verdict=Verdict.PASS if err_passed else Verdict.FAIL,
            abs_delta=err_pp,
            reason="" if err_passed else f"Error rate {current.error_rate_pct:.2f}% > {thresholds.max_error_rate_pct:.1f}%",
        )
    )

    if baseline.peak_memory_mb is not None and current.peak_memory_mb is not None:
        mem_delta = pct_change(baseline.peak_memory_mb, current.peak_memory_mb)
        mem_passed = mem_delta <= thresholds.max_memory_growth_pct
        deltas.append(
            MetricDelta(
                name="Peak RSS Memory",
                unit="MB",
                baseline=baseline.peak_memory_mb,
                current=current.peak_memory_mb,
                delta_pct=round(mem_delta, 2),
                threshold_label=f"<= +{thresholds.max_memory_growth_pct:.1f}%",
                passed=mem_passed,
                verdict=Verdict.PASS if mem_passed else Verdict.FAIL,
                abs_delta=round(current.peak_memory_mb - baseline.peak_memory_mb, 2),
                reason="" if mem_passed else f"Memory growth {mem_delta:.1f}% > {thresholds.max_memory_growth_pct:.1f}%",
            )
        )

    endpoint_deltas: dict[str, list[MetricDelta]] = {}
    if baseline.endpoints and current.endpoints:
        base_by_id = {ep.endpoint_id: ep for ep in baseline.endpoints}
        for cur_ep in current.endpoints:
            base_ep = base_by_id.get(cur_ep.endpoint_id)
            if base_ep is not None:
                endpoint_deltas[cur_ep.endpoint_id] = _compare_endpoint(
                    base_ep, cur_ep, baseline, current, thresholds
                )

    all_deltas = [*deltas, *(d for ep_list in endpoint_deltas.values() for d in ep_list)]
    has_fail = any(d.verdict is Verdict.FAIL for d in all_deltas)
    has_inconclusive = (
        not stability.sufficient_samples
        or not stability.stable
        or any(d.verdict is Verdict.INCONCLUSIVE for d in all_deltas)
    )

    reasons: list[str] = list(stability.reasons)
    for d in all_deltas:
        if d.verdict is not Verdict.PASS and d.reason:
            prefix = f"[{d.scope}] " if d.scope != "service" else ""
            reasons.append(f"{prefix}{d.name}: {d.reason}")

    if has_fail:
        overall_verdict = Verdict.FAIL
    elif has_inconclusive:
        overall_verdict = Verdict.INCONCLUSIVE
    else:
        overall_verdict = Verdict.PASS

    return ComparisonResult(
        baseline=baseline,
        current=current,
        deltas=deltas,
        passed=overall_verdict is Verdict.PASS,
        verdict=overall_verdict,
        endpoint_deltas=endpoint_deltas,
        stability=stability,
        reasons=reasons,
    )
