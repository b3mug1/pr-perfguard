"""Metrics calculation, serialization, and baseline-vs-PR comparison."""

from __future__ import annotations

import json
import math
import statistics
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from perfguard.config import ThresholdConfig


@dataclass(slots=True)
class RunReport:
    """Aggregated performance metrics from a single benchmark run."""

    target_url: str
    concurrency: int
    duration_seconds: float
    total_requests: int
    failed_requests: int
    error_rate_pct: float
    rps: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    min_ms: float
    max_ms: float
    mean_ms: float
    peak_memory_mb: float | None = None
    timestamp: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> RunReport:
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)


@dataclass(slots=True)
class MetricDelta:
    """Comparison outcome for a single metric against a threshold."""

    name: str
    unit: str
    baseline: float | None
    current: float | None
    delta_pct: float | None
    threshold_label: str
    passed: bool


@dataclass(slots=True)
class ComparisonResult:
    """Overall comparison between a baseline report and a current PR report."""

    baseline: RunReport
    current: RunReport
    deltas: list[MetricDelta]
    passed: bool


def percentile(sorted_values: list[float], p: float) -> float:
    """Compute linear-interpolated percentile p in [0, 100] from sorted values."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (p / 100.0) * (len(sorted_values) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return sorted_values[low]
    weight = rank - low
    return sorted_values[low] * (1.0 - weight) + sorted_values[high] * weight


def build_report(
    *,
    target_url: str,
    concurrency: int,
    elapsed_seconds: float,
    latencies_ms: list[float],
    failed_requests: int,
    peak_memory_mb: float | None = None,
) -> RunReport:
    """Build a RunReport from raw latency samples and request counts."""
    total = len(latencies_ms) + failed_requests
    safe_elapsed = max(elapsed_seconds, 1e-6)
    sorted_lat = sorted(latencies_ms)

    error_rate = (failed_requests / total * 100.0) if total > 0 else 0.0
    rps = total / safe_elapsed

    return RunReport(
        target_url=target_url,
        concurrency=concurrency,
        duration_seconds=round(elapsed_seconds, 3),
        total_requests=total,
        failed_requests=failed_requests,
        error_rate_pct=round(error_rate, 3),
        rps=round(rps, 2),
        p50_ms=round(percentile(sorted_lat, 50.0), 3),
        p95_ms=round(percentile(sorted_lat, 95.0), 3),
        p99_ms=round(percentile(sorted_lat, 99.0), 3),
        min_ms=round(sorted_lat[0], 3) if sorted_lat else 0.0,
        max_ms=round(sorted_lat[-1], 3) if sorted_lat else 0.0,
        mean_ms=round(sum(sorted_lat) / len(sorted_lat), 3) if sorted_lat else 0.0,
        peak_memory_mb=round(peak_memory_mb, 2) if peak_memory_mb is not None else None,
        timestamp=datetime.now(UTC).isoformat(),
    )


def save_report(report: RunReport, path: str | Path) -> Path:
    """Serialize a RunReport to JSON."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    return out


def load_report(path: str | Path) -> RunReport:
    """Load a RunReport from JSON."""
    in_path = Path(path)
    data = json.loads(in_path.read_text(encoding="utf-8"))
    return RunReport.from_dict(data)


def _pct_change(baseline: float, current: float) -> float:
    if baseline <= 0:
        return 0.0 if current <= 0 else 100.0
    return ((current - baseline) / baseline) * 100.0


def aggregate_reports(reports: list[RunReport]) -> RunReport:
    """Aggregate multiple repeated benchmark runs using per-metric median."""
    if not reports:
        raise ValueError("Cannot aggregate empty report list")
    if len(reports) == 1:
        return reports[0]

    mem_values = [r.peak_memory_mb for r in reports if r.peak_memory_mb is not None]
    peak_mem = round(statistics.median(mem_values), 2) if mem_values else None
    first = reports[0]

    return RunReport(
        target_url=first.target_url,
        concurrency=first.concurrency,
        duration_seconds=round(statistics.median(r.duration_seconds for r in reports), 3),
        total_requests=round(statistics.median(r.total_requests for r in reports)),
        failed_requests=round(statistics.median(r.failed_requests for r in reports)),
        error_rate_pct=round(statistics.median(r.error_rate_pct for r in reports), 3),
        rps=round(statistics.median(r.rps for r in reports), 2),
        p50_ms=round(statistics.median(r.p50_ms for r in reports), 3),
        p95_ms=round(statistics.median(r.p95_ms for r in reports), 3),
        p99_ms=round(statistics.median(r.p99_ms for r in reports), 3),
        min_ms=round(statistics.median(r.min_ms for r in reports), 3),
        max_ms=round(statistics.median(r.max_ms for r in reports), 3),
        mean_ms=round(statistics.median(r.mean_ms for r in reports), 3),
        peak_memory_mb=peak_mem,
        timestamp=reports[-1].timestamp,
    )


def _latency_delta(
    name: str,
    baseline_val: float,
    current_val: float,
    max_regression_pct: float,
    min_delta_ms: float,
) -> MetricDelta:
    pct_delta = _pct_change(baseline_val, current_val)
    abs_delta = current_val - baseline_val
    passed = pct_delta <= max_regression_pct or (
        min_delta_ms > 0 and abs_delta <= min_delta_ms
    )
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
    )


def compare_reports(
    baseline: RunReport,
    current: RunReport,
    thresholds: ThresholdConfig,
) -> ComparisonResult:
    """Compare current PR metrics against baseline and evaluate thresholds."""
    deltas: list[MetricDelta] = []

    p50_delta = _pct_change(baseline.p50_ms, current.p50_ms)
    deltas.append(
        MetricDelta(
            name="p50 Latency",
            unit="ms",
            baseline=baseline.p50_ms,
            current=current.p50_ms,
            delta_pct=round(p50_delta, 2),
            threshold_label="info",
            passed=True,
        )
    )

    deltas.append(
        _latency_delta(
            "p95 Latency",
            baseline.p95_ms,
            current.p95_ms,
            thresholds.max_p95_regression_pct,
            thresholds.min_p95_delta_ms,
        )
    )
    deltas.append(
        _latency_delta(
            "p99 Latency",
            baseline.p99_ms,
            current.p99_ms,
            thresholds.max_p99_regression_pct,
            thresholds.min_p99_delta_ms,
        )
    )

    rps_delta = _pct_change(baseline.rps, current.rps)
    rps_drop = -rps_delta
    deltas.append(
        MetricDelta(
            name="Throughput (RPS)",
            unit="req/s",
            baseline=baseline.rps,
            current=current.rps,
            delta_pct=round(rps_delta, 2),
            threshold_label=f"drop <= {thresholds.max_rps_drop_pct:.1f}%",
            passed=rps_drop <= thresholds.max_rps_drop_pct,
        )
    )

    deltas.append(
        MetricDelta(
            name="Error Rate",
            unit="%",
            baseline=baseline.error_rate_pct,
            current=current.error_rate_pct,
            delta_pct=round(current.error_rate_pct - baseline.error_rate_pct, 2),
            threshold_label=f"<= {thresholds.max_error_rate_pct:.1f}%",
            passed=current.error_rate_pct <= thresholds.max_error_rate_pct,
        )
    )

    if baseline.peak_memory_mb is not None and current.peak_memory_mb is not None:
        mem_delta = _pct_change(baseline.peak_memory_mb, current.peak_memory_mb)
        deltas.append(
            MetricDelta(
                name="Peak RSS Memory",
                unit="MB",
                baseline=baseline.peak_memory_mb,
                current=current.peak_memory_mb,
                delta_pct=round(mem_delta, 2),
                threshold_label=f"<= +{thresholds.max_memory_growth_pct:.1f}%",
                passed=mem_delta <= thresholds.max_memory_growth_pct,
            )
        )

    overall_passed = all(d.passed for d in deltas)
    return ComparisonResult(
        baseline=baseline,
        current=current,
        deltas=deltas,
        passed=overall_passed,
    )
