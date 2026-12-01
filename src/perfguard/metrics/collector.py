"""Request outcome collector and report builder."""

from __future__ import annotations

import platform
import statistics
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime

from perfguard import __version__
from perfguard.config import PerfGuardConfig, compute_config_hash
from perfguard.metrics.latency import build_latency_distribution, percentile
from perfguard.models import (
    EndpointReport,
    LoadModel,
    RepeatSample,
    ReportMetadata,
    RequestCounts,
    RequestOutcome,
    RunReport,
)


@dataclass(slots=True)
class TargetSpec:
    """Resolved HTTP target definition with stable endpoint identity."""

    endpoint_id: str
    name: str
    url: str
    method: str
    headers: dict[str, str]
    body_bytes: bytes | None
    weight: float
    expected_statuses: set[int] | None


@dataclass(slots=True)
class EndpointAccumulator:
    """Mutable per-endpoint sample accumulator for a single benchmark phase."""

    spec: TargetSpec
    counts: RequestCounts = field(default_factory=RequestCounts)
    success_latencies_ms: list[float] = field(default_factory=list)
    all_completed_latencies_ms: list[float] = field(default_factory=list)
    corrected_latencies_ms: list[float] = field(default_factory=list)
    scheduling_delays_ms: list[float] = field(default_factory=list)

    def record(
        self,
        *,
        outcome: RequestOutcome,
        latency_ms: float,
        scheduling_delay_ms: float | None = None,
    ) -> None:
        self.counts.total_requests += 1
        self.all_completed_latencies_ms.append(latency_ms)

        if outcome is RequestOutcome.SUCCESS:
            self.counts.successful_requests += 1
            self.success_latencies_ms.append(latency_ms)
        else:
            self.counts.failed_requests += 1
            if outcome is RequestOutcome.UNEXPECTED_STATUS:
                self.counts.unexpected_status_count += 1
            elif outcome is RequestOutcome.HTTP_4XX:
                self.counts.http_4xx_count += 1
            elif outcome is RequestOutcome.HTTP_5XX:
                self.counts.http_5xx_count += 1
            elif outcome is RequestOutcome.TIMEOUT:
                self.counts.timeout_count += 1
            elif outcome is RequestOutcome.CONNECTION_ERROR:
                self.counts.connection_error_count += 1

        if scheduling_delay_ms is not None:
            self.scheduling_delays_ms.append(scheduling_delay_ms)
            self.corrected_latencies_ms.append(latency_ms + scheduling_delay_ms)

    def record_scheduled(self) -> None:
        self.counts.scheduled_requests += 1

    def record_dropped(self) -> None:
        self.counts.dropped_requests += 1


class PhaseCollector:
    """Collects request outcomes and latencies for a single benchmark phase."""

    def __init__(self, targets: list[TargetSpec]) -> None:
        self._targets = targets
        self._by_id: dict[str, EndpointAccumulator] = {
            t.endpoint_id: EndpointAccumulator(spec=t) for t in targets
        }

    def record(
        self,
        endpoint_id: str,
        *,
        outcome: RequestOutcome,
        latency_ms: float,
        scheduling_delay_ms: float | None = None,
    ) -> None:
        self._by_id[endpoint_id].record(
            outcome=outcome,
            latency_ms=latency_ms,
            scheduling_delay_ms=scheduling_delay_ms,
        )

    def record_scheduled(self, endpoint_id: str) -> None:
        self._by_id[endpoint_id].record_scheduled()

    def record_dropped(self, endpoint_id: str) -> None:
        self._by_id[endpoint_id].record_dropped()

    @property
    def accumulators(self) -> list[EndpointAccumulator]:
        return [self._by_id[t.endpoint_id] for t in self._targets]


def _detect_git_sha() -> str:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def build_metadata(config: PerfGuardConfig, targets: list[TargetSpec]) -> ReportMetadata:
    """Capture environment and configuration metadata for a benchmark report."""
    return ReportMetadata(
        schema_version=2,
        perfguard_version=__version__,
        commit_sha=_detect_git_sha(),
        python_version=platform.python_version(),
        os_name=platform.system(),
        architecture=platform.machine(),
        config_hash=compute_config_hash(config),
        timestamp=datetime.now(UTC).isoformat(),
        load_model=config.load.resolved_load_model().value,
        concurrency=config.load.concurrency,
        duration_seconds=config.load.duration_seconds,
        warmup_seconds=config.load.warmup_seconds,
        repeats=config.load.repeats,
        target_rps=config.load.target_rps,
        endpoint_ids=[t.endpoint_id for t in targets],
    )


def _merge_counts(items: list[RequestCounts]) -> RequestCounts:
    merged = RequestCounts(
        total_requests=sum(c.total_requests for c in items),
        successful_requests=sum(c.successful_requests for c in items),
        failed_requests=sum(c.failed_requests for c in items),
        unexpected_status_count=sum(c.unexpected_status_count for c in items),
        http_4xx_count=sum(c.http_4xx_count for c in items),
        http_5xx_count=sum(c.http_5xx_count for c in items),
        timeout_count=sum(c.timeout_count for c in items),
        connection_error_count=sum(c.connection_error_count for c in items),
        scheduled_requests=sum(c.scheduled_requests for c in items),
        dropped_requests=sum(c.dropped_requests for c in items),
    )
    merged.validate_consistency()
    return merged


def _build_endpoint_report(
    acc: EndpointAccumulator,
    *,
    safe_elapsed: float,
    load_model: LoadModel,
) -> EndpointReport:
    acc.counts.validate_consistency()
    total = acc.counts.total_requests
    # Primary latency distribution uses all completed requests when any exist,
    # while preserving separate success-only and all-completed distributions.
    succ_dist = build_latency_distribution(acc.success_latencies_ms)
    all_dist = build_latency_distribution(acc.all_completed_latencies_ms)
    primary = succ_dist if succ_dist.count > 0 else all_dist

    corr_dist = (
        build_latency_distribution(acc.corrected_latencies_ms)
        if load_model is LoadModel.OPEN_LOOP and acc.corrected_latencies_ms
        else None
    )
    sched_p95 = (
        round(percentile(sorted(acc.scheduling_delays_ms), 95.0), 3)
        if load_model is LoadModel.OPEN_LOOP and acc.scheduling_delays_ms
        else None
    )

    error_rate = (acc.counts.failed_requests / total * 100.0) if total > 0 else 0.0
    timeout_rate = (acc.counts.timeout_count / total * 100.0) if total > 0 else 0.0

    return EndpointReport(
        endpoint_id=acc.spec.endpoint_id,
        name=acc.spec.name,
        method=acc.spec.method,
        url=acc.spec.url,
        weight=acc.spec.weight,
        total_requests=total,
        successful_requests=acc.counts.successful_requests,
        failed_requests=acc.counts.failed_requests,
        rps=round(total / safe_elapsed, 2),
        p50_ms=primary.p50_ms,
        p95_ms=primary.p95_ms,
        p99_ms=primary.p99_ms,
        min_ms=primary.min_ms,
        max_ms=primary.max_ms,
        mean_ms=primary.mean_ms,
        error_rate_pct=round(error_rate, 3),
        timeout_rate_pct=round(timeout_rate, 3),
        counts=acc.counts,
        success_latency=succ_dist,
        all_completed_latency=all_dist,
        corrected_latency=corr_dist,
        scheduling_delay_p95_ms=sched_p95,
    )


def build_phase_report(
    *,
    collector: PhaseCollector,
    target_label: str,
    concurrency: int,
    elapsed_seconds: float,
    load_model: LoadModel,
    target_rps: float | None = None,
    peak_memory_mb: float | None = None,
    metadata: ReportMetadata | None = None,
) -> RunReport:
    """Build a RunReport from a PhaseCollector."""
    safe_elapsed = max(elapsed_seconds, 1e-6)
    accumulators = collector.accumulators

    endpoint_reports = [
        _build_endpoint_report(acc, safe_elapsed=safe_elapsed, load_model=load_model)
        for acc in accumulators
    ]
    merged_counts = _merge_counts([acc.counts for acc in accumulators])

    all_success_lat: list[float] = []
    all_completed_lat: list[float] = []
    all_corrected_lat: list[float] = []
    all_sched_delays: list[float] = []
    for acc in accumulators:
        all_success_lat.extend(acc.success_latencies_ms)
        all_completed_lat.extend(acc.all_completed_latencies_ms)
        all_corrected_lat.extend(acc.corrected_latencies_ms)
        all_sched_delays.extend(acc.scheduling_delays_ms)

    succ_dist = build_latency_distribution(all_success_lat)
    all_dist = build_latency_distribution(all_completed_lat)
    primary = succ_dist if succ_dist.count > 0 else all_dist

    corr_dist = (
        build_latency_distribution(all_corrected_lat)
        if load_model is LoadModel.OPEN_LOOP and all_corrected_lat
        else None
    )
    sched_p95 = (
        round(percentile(sorted(all_sched_delays), 95.0), 3)
        if load_model is LoadModel.OPEN_LOOP and all_sched_delays
        else None
    )

    total = merged_counts.total_requests
    error_rate = (merged_counts.failed_requests / total * 100.0) if total > 0 else 0.0
    rps = total / safe_elapsed

    return RunReport(
        target_url=target_label,
        concurrency=concurrency,
        duration_seconds=round(elapsed_seconds, 3),
        total_requests=total,
        failed_requests=merged_counts.failed_requests,
        error_rate_pct=round(error_rate, 3),
        rps=round(rps, 2),
        p50_ms=primary.p50_ms,
        p95_ms=primary.p95_ms,
        p99_ms=primary.p99_ms,
        min_ms=primary.min_ms,
        max_ms=primary.max_ms,
        mean_ms=primary.mean_ms,
        peak_memory_mb=round(peak_memory_mb, 2) if peak_memory_mb is not None else None,
        timestamp=datetime.now(UTC).isoformat(),
        schema_version=2,
        successful_requests=merged_counts.successful_requests,
        load_model=load_model.value,
        target_rps=target_rps,
        counts=merged_counts,
        success_latency=succ_dist,
        all_completed_latency=all_dist,
        corrected_latency=corr_dist,
        scheduling_delay_p95_ms=sched_p95,
        endpoints=endpoint_reports,
        metadata=metadata or ReportMetadata(python_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"),
    )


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
    spec = TargetSpec(
        endpoint_id=f"GET {target_url}",
        name=target_url,
        url=target_url,
        method="GET",
        headers={},
        body_bytes=None,
        weight=1.0,
        expected_statuses=None,
    )
    collector = PhaseCollector([spec])
    for lat in latencies_ms:
        collector.record(spec.endpoint_id, outcome=RequestOutcome.SUCCESS, latency_ms=lat)
    for _ in range(failed_requests):
        collector.record(spec.endpoint_id, outcome=RequestOutcome.UNEXPECTED_STATUS, latency_ms=0.0)
    return build_phase_report(
        collector=collector,
        target_label=target_url,
        concurrency=concurrency,
        elapsed_seconds=elapsed_seconds,
        load_model=LoadModel.CLOSED_LOOP,
        peak_memory_mb=peak_memory_mb,
    )


def _to_repeat_sample(report: RunReport) -> RepeatSample:
    ep_samples = {
        ep.endpoint_id: {
            "p50_ms": ep.p50_ms,
            "p95_ms": ep.p95_ms,
            "p99_ms": ep.p99_ms,
            "rps": ep.rps,
            "error_rate_pct": ep.error_rate_pct,
            "total_requests": float(ep.total_requests),
        }
        for ep in report.endpoints
    }
    return RepeatSample(
        duration_seconds=report.duration_seconds,
        total_requests=report.total_requests,
        successful_requests=report.successful_requests,
        failed_requests=report.failed_requests,
        error_rate_pct=report.error_rate_pct,
        rps=report.rps,
        p50_ms=report.p50_ms,
        p95_ms=report.p95_ms,
        p99_ms=report.p99_ms,
        mean_ms=report.mean_ms,
        peak_memory_mb=report.peak_memory_mb,
        endpoints=ep_samples,
    )


def _aggregate_endpoint_reports(reports: list[RunReport]) -> list[EndpointReport]:
    if not reports or not reports[0].endpoints:
        return []
    ep_ids = [ep.endpoint_id for ep in reports[0].endpoints]
    aggregated: list[EndpointReport] = []
    for ep_id in ep_ids:
        ep_runs = [
            next((ep for ep in r.endpoints if ep.endpoint_id == ep_id), None)
            for r in reports
        ]
        valid_runs = [ep for ep in ep_runs if ep is not None]
        if not valid_runs:
            continue
        first = valid_runs[0]
        total = round(statistics.median(e.total_requests for e in valid_runs))
        failed = round(statistics.median(e.failed_requests for e in valid_runs))
        succ = max(0, total - failed)
        err_rate = round((failed / total * 100.0) if total > 0 else 0.0, 3)

        # Keep failure breakdown consistent with median failed count
        timeout_c = round(statistics.median(e.counts.timeout_count for e in valid_runs))
        conn_c = round(statistics.median(e.counts.connection_error_count for e in valid_runs))
        c4xx = round(statistics.median(e.counts.http_4xx_count for e in valid_runs))
        c5xx = round(statistics.median(e.counts.http_5xx_count for e in valid_runs))
        unexp_c = max(0, failed - (timeout_c + conn_c + c4xx + c5xx))
        counts = RequestCounts(
            total_requests=total,
            successful_requests=succ,
            failed_requests=timeout_c + conn_c + c4xx + c5xx + unexp_c,
            unexpected_status_count=unexp_c,
            http_4xx_count=c4xx,
            http_5xx_count=c5xx,
            timeout_count=timeout_c,
            connection_error_count=conn_c,
            scheduled_requests=round(
                statistics.median(e.counts.scheduled_requests for e in valid_runs)
            ),
            dropped_requests=round(
                statistics.median(e.counts.dropped_requests for e in valid_runs)
            ),
        )
        # Reconcile total_requests if unexp_c clamping changed failed_requests
        counts.total_requests = counts.successful_requests + counts.failed_requests
        timeout_rate = round(
            (counts.timeout_count / counts.total_requests * 100.0)
            if counts.total_requests > 0
            else 0.0,
            3,
        )

        corr_runs = [e.corrected_latency for e in valid_runs if e.corrected_latency is not None]
        corr_agg = (
            build_latency_distribution([])
            if not corr_runs
            else first.corrected_latency.__class__(
                count=round(statistics.median(c.count for c in corr_runs)),
                p50_ms=round(statistics.median(c.p50_ms for c in corr_runs), 3),
                p95_ms=round(statistics.median(c.p95_ms for c in corr_runs), 3),
                p99_ms=round(statistics.median(c.p99_ms for c in corr_runs), 3),
                min_ms=round(statistics.median(c.min_ms for c in corr_runs), 3),
                max_ms=round(statistics.median(c.max_ms for c in corr_runs), 3),
                mean_ms=round(statistics.median(c.mean_ms for c in corr_runs), 3),
                mad_ms=round(statistics.median(c.mad_ms for c in corr_runs), 3),
            )
        )
        sched_vals = [
            e.scheduling_delay_p95_ms
            for e in valid_runs
            if e.scheduling_delay_p95_ms is not None
        ]

        aggregated.append(
            EndpointReport(
                endpoint_id=first.endpoint_id,
                name=first.name,
                method=first.method,
                url=first.url,
                weight=first.weight,
                total_requests=counts.total_requests,
                successful_requests=counts.successful_requests,
                failed_requests=counts.failed_requests,
                rps=round(statistics.median(e.rps for e in valid_runs), 2),
                p50_ms=round(statistics.median(e.p50_ms for e in valid_runs), 3),
                p95_ms=round(statistics.median(e.p95_ms for e in valid_runs), 3),
                p99_ms=round(statistics.median(e.p99_ms for e in valid_runs), 3),
                min_ms=round(statistics.median(e.min_ms for e in valid_runs), 3),
                max_ms=round(statistics.median(e.max_ms for e in valid_runs), 3),
                mean_ms=round(statistics.median(e.mean_ms for e in valid_runs), 3),
                error_rate_pct=err_rate,
                timeout_rate_pct=timeout_rate,
                counts=counts,
                success_latency=first.success_latency,
                all_completed_latency=first.all_completed_latency,
                corrected_latency=corr_agg if corr_runs else None,
                scheduling_delay_p95_ms=(
                    round(statistics.median(sched_vals), 3) if sched_vals else None
                ),
            )
        )
    return aggregated


def aggregate_reports(reports: list[RunReport]) -> RunReport:
    """Aggregate multiple repeated benchmark runs using per-metric median."""
    if not reports:
        raise ValueError("Cannot aggregate empty report list")
    samples = [_to_repeat_sample(r) for r in reports]
    if len(reports) == 1:
        r0 = reports[0]
        r0.repeat_samples = samples
        return r0

    mem_values = [r.peak_memory_mb for r in reports if r.peak_memory_mb is not None]
    peak_mem = round(statistics.median(mem_values), 2) if mem_values else None
    first = reports[0]

    total = round(statistics.median(r.total_requests for r in reports))
    failed = round(statistics.median(r.failed_requests for r in reports))
    succ = max(0, total - failed)
    error_rate = round((failed / total * 100.0) if total > 0 else 0.0, 3)

    timeout_c = round(statistics.median(r.counts.timeout_count for r in reports))
    conn_c = round(statistics.median(r.counts.connection_error_count for r in reports))
    c4xx = round(statistics.median(r.counts.http_4xx_count for r in reports))
    c5xx = round(statistics.median(r.counts.http_5xx_count for r in reports))
    unexp_c = max(0, failed - (timeout_c + conn_c + c4xx + c5xx))
    agg_counts = RequestCounts(
        total_requests=succ + timeout_c + conn_c + c4xx + c5xx + unexp_c,
        successful_requests=succ,
        failed_requests=timeout_c + conn_c + c4xx + c5xx + unexp_c,
        unexpected_status_count=unexp_c,
        http_4xx_count=c4xx,
        http_5xx_count=c5xx,
        timeout_count=timeout_c,
        connection_error_count=conn_c,
        scheduled_requests=round(statistics.median(r.counts.scheduled_requests for r in reports)),
        dropped_requests=round(statistics.median(r.counts.dropped_requests for r in reports)),
    )

    corr_runs = [r.corrected_latency for r in reports if r.corrected_latency is not None]
    corr_agg = (
        None
        if not corr_runs
        else first.corrected_latency.__class__(
            count=round(statistics.median(c.count for c in corr_runs)),
            p50_ms=round(statistics.median(c.p50_ms for c in corr_runs), 3),
            p95_ms=round(statistics.median(c.p95_ms for c in corr_runs), 3),
            p99_ms=round(statistics.median(c.p99_ms for c in corr_runs), 3),
            min_ms=round(statistics.median(c.min_ms for c in corr_runs), 3),
            max_ms=round(statistics.median(c.max_ms for c in corr_runs), 3),
            mean_ms=round(statistics.median(c.mean_ms for c in corr_runs), 3),
            mad_ms=round(statistics.median(c.mad_ms for c in corr_runs), 3),
        )
    )
    sched_vals = [
        r.scheduling_delay_p95_ms for r in reports if r.scheduling_delay_p95_ms is not None
    ]

    return RunReport(
        target_url=first.target_url,
        concurrency=first.concurrency,
        duration_seconds=round(statistics.median(r.duration_seconds for r in reports), 3),
        total_requests=agg_counts.total_requests,
        failed_requests=agg_counts.failed_requests,
        error_rate_pct=error_rate,
        rps=round(statistics.median(r.rps for r in reports), 2),
        p50_ms=round(statistics.median(r.p50_ms for r in reports), 3),
        p95_ms=round(statistics.median(r.p95_ms for r in reports), 3),
        p99_ms=round(statistics.median(r.p99_ms for r in reports), 3),
        min_ms=round(statistics.median(r.min_ms for r in reports), 3),
        max_ms=round(statistics.median(r.max_ms for r in reports), 3),
        mean_ms=round(statistics.median(r.mean_ms for r in reports), 3),
        peak_memory_mb=peak_mem,
        timestamp=reports[-1].timestamp,
        schema_version=2,
        successful_requests=agg_counts.successful_requests,
        load_model=first.load_model,
        target_rps=first.target_rps,
        counts=agg_counts,
        success_latency=first.success_latency,
        all_completed_latency=first.all_completed_latency,
        corrected_latency=corr_agg,
        scheduling_delay_p95_ms=(
            round(statistics.median(sched_vals), 3) if sched_vals else None
        ),
        endpoints=_aggregate_endpoint_reports(reports),
        repeat_samples=samples,
        metadata=first.metadata,
    )
