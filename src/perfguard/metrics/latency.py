"""Latency percentile and distribution utilities."""

from __future__ import annotations

import math
import statistics

from perfguard.models import LatencyDistribution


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


def median_absolute_deviation(values: list[float]) -> float:
    """Compute unscaled Median Absolute Deviation (MAD) around the median."""
    if len(values) < 2:
        return 0.0
    med = statistics.median(values)
    deviations = [abs(v - med) for v in values]
    return statistics.median(deviations)


def build_latency_distribution(latencies_ms: list[float]) -> LatencyDistribution:
    """Compute a LatencyDistribution summary from raw latency samples."""
    if not latencies_ms:
        return LatencyDistribution()
    sorted_lat = sorted(latencies_ms)
    return LatencyDistribution(
        count=len(sorted_lat),
        p50_ms=round(percentile(sorted_lat, 50.0), 3),
        p95_ms=round(percentile(sorted_lat, 95.0), 3),
        p99_ms=round(percentile(sorted_lat, 99.0), 3),
        min_ms=round(sorted_lat[0], 3),
        max_ms=round(sorted_lat[-1], 3),
        mean_ms=round(sum(sorted_lat) / len(sorted_lat), 3),
        mad_ms=round(median_absolute_deviation(sorted_lat), 3),
    )
