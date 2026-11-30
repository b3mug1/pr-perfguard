"""Unit tests for Markdown and terminal report formatting."""

from __future__ import annotations

from perfguard.config import ThresholdConfig
from perfguard.metrics import RunReport, compare_reports
from perfguard.reporter import STICKY_MARKER, render_markdown, render_single_run_summary


def _make_report(p95: float, rps: float) -> RunReport:
    return RunReport(
        target_url="http://127.0.0.1:8000/items",
        concurrency=15,
        duration_seconds=5.0,
        total_requests=int(rps * 5),
        failed_requests=0,
        error_rate_pct=0.0,
        rps=rps,
        p50_ms=10.0,
        p95_ms=p95,
        p99_ms=p95 * 1.5,
        min_ms=2.0,
        max_ms=p95 * 2.0,
        mean_ms=11.0,
        peak_memory_mb=60.0,
    )


def test_render_markdown_includes_marker_and_verdict() -> None:
    baseline = _make_report(p95=20.0, rps=100.0)
    current = _make_report(p95=30.0, rps=80.0)
    result = compare_reports(baseline, current, ThresholdConfig())

    md = render_markdown(result)
    assert STICKY_MARKER in md
    assert "REGRESSION DETECTED" in md
    assert "p95 Latency" in md
    assert "+50.00%" in md
    assert "❌" in md


def test_render_single_run_summary() -> None:
    report = _make_report(p95=18.5, rps=250.0)
    summary = render_single_run_summary(report)
    assert "http://127.0.0.1:8000/items" in summary
    assert "250.00 req/s" in summary
    assert "60.00 MB" in summary
