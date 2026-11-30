"""Unit tests for metrics calculation and regression comparison."""

from __future__ import annotations

from pathlib import Path

import pytest

from perfguard.config import ThresholdConfig
from perfguard.metrics import (
    RunReport,
    aggregate_reports,
    build_report,
    compare_reports,
    load_report,
    percentile,
    save_report,
)


def test_percentile_interpolation() -> None:
    vals = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert percentile(vals, 0) == 10.0
    assert percentile(vals, 50) == 30.0
    assert percentile(vals, 100) == 50.0
    assert percentile([], 95) == 0.0
    assert percentile([42.0], 99) == 42.0


def test_build_and_roundtrip_report(tmp_path: Path) -> None:
    report = build_report(
        target_url="http://127.0.0.1:8000/health",
        concurrency=10,
        elapsed_seconds=2.0,
        latencies_ms=[10.0, 12.0, 15.0, 20.0, 50.0],
        failed_requests=1,
        peak_memory_mb=64.25,
    )
    assert report.total_requests == 6
    assert report.failed_requests == 1
    assert report.error_rate_pct == pytest.approx(16.667, rel=1e-3)
    assert report.rps == pytest.approx(3.0, rel=1e-3)
    assert report.p50_ms == 15.0
    assert report.peak_memory_mb == 64.25

    out = save_report(report, tmp_path / "report.json")
    loaded = load_report(out)
    assert loaded.target_url == report.target_url
    assert loaded.p95_ms == report.p95_ms
    assert loaded.peak_memory_mb == 64.25


def _sample_report(**overrides: float | str | None) -> RunReport:
    base = RunReport(
        target_url="http://127.0.0.1:8000/api",
        concurrency=10,
        duration_seconds=5.0,
        total_requests=500,
        failed_requests=0,
        error_rate_pct=0.0,
        rps=100.0,
        p50_ms=10.0,
        p95_ms=20.0,
        p99_ms=30.0,
        min_ms=5.0,
        max_ms=40.0,
        mean_ms=12.0,
        peak_memory_mb=50.0,
        timestamp="2026-11-28T00:00:00Z",
    )
    for k, v in overrides.items():
        setattr(base, k, v)
    return base


def test_compare_reports_passes_within_thresholds() -> None:
    baseline = _sample_report()
    current = _sample_report(p95_ms=22.0, p99_ms=33.0, rps=95.0, peak_memory_mb=54.0)
    result = compare_reports(baseline, current, ThresholdConfig())
    assert result.passed is True
    assert all(d.passed for d in result.deltas)


def test_compare_reports_fails_on_p95_and_rps_regression() -> None:
    baseline = _sample_report()
    current = _sample_report(p95_ms=30.0, rps=75.0, error_rate_pct=2.5)
    result = compare_reports(baseline, current, ThresholdConfig())
    assert result.passed is False
    failed_names = {d.name for d in result.deltas if not d.passed}
    assert "p95 Latency" in failed_names
    assert "Throughput (RPS)" in failed_names
    assert "Error Rate" in failed_names


def test_aggregate_reports_uses_median() -> None:
    r1 = _sample_report(p95_ms=10.0, rps=100.0, total_requests=500)
    r2 = _sample_report(p95_ms=12.0, rps=95.0, total_requests=475)
    r3 = _sample_report(p95_ms=50.0, rps=60.0, total_requests=300)  # outlier
    agg = aggregate_reports([r1, r2, r3])
    assert agg.p95_ms == 12.0
    assert agg.rps == 95.0
    assert agg.total_requests == 475


def test_compare_reports_respects_min_latency_delta_floor() -> None:
    baseline = _sample_report(p95_ms=1.0, p99_ms=2.0)
    # +30% relative increase, but only +0.3ms absolute (below 1.0ms floor)
    noisy_current = _sample_report(p95_ms=1.3, p99_ms=2.6)
    thresholds = ThresholdConfig(min_p95_delta_ms=1.0, min_p99_delta_ms=1.0)
    res_pass = compare_reports(baseline, noisy_current, thresholds)
    assert res_pass.passed is True

    # +150% relative and +1.5ms absolute (exceeds both)
    real_regression = _sample_report(p95_ms=2.5, p99_ms=2.6)
    res_fail = compare_reports(baseline, real_regression, thresholds)
    assert res_fail.passed is False
