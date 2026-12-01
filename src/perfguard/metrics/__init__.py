"""Metrics collection, latency distributions, resource sampling, and statistics."""

from __future__ import annotations

from typing import Any

from perfguard.metrics.collector import (
    EndpointAccumulator,
    PhaseCollector,
    TargetSpec,
    aggregate_reports,
    build_metadata,
    build_phase_report,
    build_report,
)
from perfguard.metrics.latency import (
    build_latency_distribution,
    median_absolute_deviation,
    percentile,
)
from perfguard.metrics.resources import MemorySampler, read_process_tree_rss_mb
from perfguard.metrics.statistics import (
    assess_stability,
    bootstrap_pct_change_ci,
    detect_outliers_mad,
    mad_cv_pct,
)
from perfguard.models import RunReport

__all__ = [
    "EndpointAccumulator",
    "MemorySampler",
    "PhaseCollector",
    "RunReport",
    "TargetSpec",
    "aggregate_reports",
    "assess_stability",
    "bootstrap_pct_change_ci",
    "build_latency_distribution",
    "build_metadata",
    "build_phase_report",
    "build_report",
    "detect_outliers_mad",
    "mad_cv_pct",
    "median_absolute_deviation",
    "percentile",
    "read_process_tree_rss_mb",
]


def __getattr__(name: str) -> Any:
    if name in {"compare_reports", "load_report", "save_report"}:
        from perfguard import comparison

        return getattr(comparison, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
