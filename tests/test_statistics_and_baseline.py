"""Unit tests for statistical analysis, endpoint regression, and baseline compatibility."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from perfguard.comparison import (
    BaselineCompatibilityError,
    BaselineLoadError,
    compare_reports,
    load_report,
    save_report,
    validate_baseline_compatibility,
)
from perfguard.config import ThresholdConfig
from perfguard.metrics.statistics import (
    assess_stability,
    bootstrap_pct_change_ci,
    detect_outliers_mad,
    mad_cv_pct,
)
from perfguard.models import (
    EndpointReport,
    LoadModel,
    RepeatSample,
    RequestCounts,
    RunReport,
    Verdict,
)


def _make_report(
    *,
    p95_ms: float = 20.0,
    p99_ms: float = 30.0,
    rps: float = 100.0,
    total_requests: int = 500,
    failed_requests: int = 0,
    concurrency: int = 10,
    load_model: str = LoadModel.CLOSED_LOOP.value,
    target_rps: float | None = None,
    repeat_p95s: list[float] | None = None,
    endpoints: list[EndpointReport] | None = None,
) -> RunReport:
    samples = []
    if repeat_p95s:
        for val in repeat_p95s:
            samples.append(
                RepeatSample(
                    duration_seconds=5.0,
                    total_requests=total_requests,
                    successful_requests=total_requests - failed_requests,
                    failed_requests=failed_requests,
                    error_rate_pct=0.0,
                    rps=rps,
                    p50_ms=10.0,
                    p95_ms=val,
                    p99_ms=val * 1.5,
                    mean_ms=12.0,
                )
            )
    return RunReport(
        target_url="http://127.0.0.1:8000/api",
        concurrency=concurrency,
        duration_seconds=5.0,
        total_requests=total_requests,
        successful_requests=total_requests - failed_requests,
        failed_requests=failed_requests,
        error_rate_pct=round(failed_requests / total_requests * 100.0, 3) if total_requests else 0.0,
        rps=rps,
        p50_ms=10.0,
        p95_ms=p95_ms,
        p99_ms=p99_ms,
        min_ms=5.0,
        max_ms=40.0,
        mean_ms=12.0,
        load_model=load_model,
        target_rps=target_rps,
        repeat_samples=samples,
        endpoints=endpoints or [],
    )


def test_mad_cv_and_outlier_detection() -> None:
    vals = [10.0, 10.5, 10.2, 9.8, 100.0]
    inliers, outliers = detect_outliers_mad(vals, threshold=3.5)
    assert outliers == [4]
    assert 100.0 not in inliers
    assert mad_cv_pct(inliers) < 10.0


def test_bootstrap_ci_detects_clear_shift() -> None:
    base = [10.0, 10.2, 9.9, 10.1, 10.0]
    cur = [15.0, 15.2, 14.9, 15.1, 15.0]
    ci = bootstrap_pct_change_ci(base, cur, confidence_level=0.95, iterations=500)
    assert ci is not None
    assert ci[0] > 40.0
    assert ci[1] < 60.0


def test_insufficient_samples_yields_inconclusive() -> None:
    base = _make_report(total_requests=10)
    cur = _make_report(total_requests=10)
    res = compare_reports(base, cur, ThresholdConfig(min_request_samples=30))
    assert res.verdict is Verdict.INCONCLUSIVE
    assert res.passed is False


def test_unstable_repeats_yields_inconclusive() -> None:
    base = _make_report(repeat_p95s=[10.0, 10.5, 10.2])
    cur = _make_report(p95_ms=12.0, repeat_p95s=[5.0, 12.0, 40.0])
    stability = assess_stability(base, cur, ThresholdConfig(max_cv_mad_pct=25.0))
    assert stability.stable is False
    res = compare_reports(base, cur, ThresholdConfig(max_cv_mad_pct=25.0))
    assert res.verdict is Verdict.INCONCLUSIVE


def test_endpoint_regression_not_hidden_by_fast_endpoint() -> None:
    fast_base = EndpointReport(
        endpoint_id="fast",
        name="fast",
        method="GET",
        url="http://127.0.0.1:8000/fast",
        weight=9.0,
        total_requests=900,
        successful_requests=900,
        failed_requests=0,
        rps=180.0,
        p50_ms=5.0,
        p95_ms=8.0,
        p99_ms=10.0,
        min_ms=2.0,
        max_ms=12.0,
        mean_ms=5.5,
        error_rate_pct=0.0,
        timeout_rate_pct=0.0,
        counts=RequestCounts(total_requests=900, successful_requests=900),
    )
    slow_base = EndpointReport(
        endpoint_id="checkout",
        name="checkout",
        method="POST",
        url="http://127.0.0.1:8000/checkout",
        weight=1.0,
        total_requests=100,
        successful_requests=100,
        failed_requests=0,
        rps=20.0,
        p50_ms=15.0,
        p95_ms=20.0,
        p99_ms=25.0,
        min_ms=10.0,
        max_ms=30.0,
        mean_ms=16.0,
        error_rate_pct=0.0,
        timeout_rate_pct=0.0,
        counts=RequestCounts(total_requests=100, successful_requests=100),
    )
    slow_cur = EndpointReport(
        endpoint_id="checkout",
        name="checkout",
        method="POST",
        url="http://127.0.0.1:8000/checkout",
        weight=1.0,
        total_requests=100,
        successful_requests=100,
        failed_requests=0,
        rps=20.0,
        p50_ms=40.0,
        p95_ms=80.0,  # +300% regression on checkout!
        p99_ms=95.0,
        min_ms=20.0,
        max_ms=100.0,
        mean_ms=45.0,
        error_rate_pct=0.0,
        timeout_rate_pct=0.0,
        counts=RequestCounts(total_requests=100, successful_requests=100),
    )

    # Aggregate looks completely fine
    base = _make_report(p95_ms=10.0, endpoints=[fast_base, slow_base])
    cur = _make_report(p95_ms=10.5, endpoints=[fast_base, slow_cur])

    res = compare_reports(base, cur, ThresholdConfig())
    assert res.verdict is Verdict.FAIL
    assert res.passed is False
    assert "checkout" in res.endpoint_deltas
    assert any(not d.passed for d in res.endpoint_deltas["checkout"])


def test_baseline_compatibility_rejects_mismatches() -> None:
    base = _make_report(concurrency=10, load_model=LoadModel.CLOSED_LOOP.value)
    cur = _make_report(concurrency=20, load_model=LoadModel.CLOSED_LOOP.value)
    with pytest.raises(BaselineCompatibilityError, match="concurrency mismatch"):
        validate_baseline_compatibility(base, cur)

    cur_open = _make_report(
        concurrency=10, load_model=LoadModel.OPEN_LOOP.value, target_rps=50.0
    )
    with pytest.raises(BaselineCompatibilityError, match="load_model mismatch"):
        validate_baseline_compatibility(base, cur_open)


def test_load_report_rejects_corrupted_and_unsupported_schema(tmp_path: Path) -> None:
    bad_json = tmp_path / "corrupt.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(BaselineLoadError, match="Corrupted"):
        load_report(bad_json)

    future_schema = tmp_path / "future.json"
    future_schema.write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
    with pytest.raises(BaselineLoadError, match="Unsupported report schema version"):
        load_report(future_schema)

    missing_fields = tmp_path / "incomplete.json"
    missing_fields.write_text(json.dumps({"schema_version": 2, "target_url": "x"}), encoding="utf-8")
    with pytest.raises(BaselineLoadError, match="missing required metric"):
        load_report(missing_fields)

    valid = _make_report()
    saved = save_report(valid, tmp_path / "valid.json")
    loaded = load_report(saved)
    assert loaded.schema_version == 2
    assert loaded.total_requests == 500
