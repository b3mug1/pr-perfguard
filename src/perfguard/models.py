"""Core domain models for PR-PerfGuard."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class LoadModel(str, Enum):
    """Supported HTTP load generation models."""

    CLOSED_LOOP = "closed_loop"
    OPEN_LOOP = "open_loop"


class RequestOutcome(str, Enum):
    """Classification of a single HTTP request attempt."""

    SUCCESS = "success"
    UNEXPECTED_STATUS = "unexpected_status"
    HTTP_4XX = "http_4xx"
    HTTP_5XX = "http_5xx"
    TIMEOUT = "timeout"
    CONNECTION_ERROR = "connection_error"


class Verdict(str, Enum):
    """Regression check verdict."""

    PASS = "PASS"
    FAIL = "FAIL"
    INCONCLUSIVE = "INCONCLUSIVE"


@dataclass(slots=True)
class LatencyDistribution:
    """Summary statistics for a latency sample distribution (milliseconds)."""

    count: int = 0
    p50_ms: float = 0.0
    p95_ms: float = 0.0
    p99_ms: float = 0.0
    min_ms: float = 0.0
    max_ms: float = 0.0
    mean_ms: float = 0.0
    mad_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LatencyDistribution:
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)


@dataclass(slots=True)
class RequestCounts:
    """Internally consistent request outcome counters."""

    total_requests: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    unexpected_status_count: int = 0
    http_4xx_count: int = 0
    http_5xx_count: int = 0
    timeout_count: int = 0
    connection_error_count: int = 0
    scheduled_requests: int = 0
    dropped_requests: int = 0

    def validate_consistency(self) -> None:
        """Verify that outcome counters sum cleanly."""
        expected_failed = (
            self.unexpected_status_count
            + self.http_4xx_count
            + self.http_5xx_count
            + self.timeout_count
            + self.connection_error_count
        )
        if self.failed_requests != expected_failed:
            raise ValueError(
                f"Inconsistent failed_requests ({self.failed_requests}) != "
                f"sum of failure categories ({expected_failed})"
            )
        if self.total_requests != self.successful_requests + self.failed_requests:
            raise ValueError(
                f"Inconsistent total_requests ({self.total_requests}) != "
                f"successful ({self.successful_requests}) + failed ({self.failed_requests})"
            )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RequestCounts:
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)


@dataclass(slots=True)
class EndpointReport:
    """Performance metrics for a single logical endpoint."""

    endpoint_id: str
    name: str
    method: str
    url: str
    weight: float
    total_requests: int
    successful_requests: int
    failed_requests: int
    rps: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    min_ms: float
    max_ms: float
    mean_ms: float
    error_rate_pct: float
    timeout_rate_pct: float
    counts: RequestCounts = field(default_factory=RequestCounts)
    success_latency: LatencyDistribution = field(default_factory=LatencyDistribution)
    all_completed_latency: LatencyDistribution = field(default_factory=LatencyDistribution)
    corrected_latency: LatencyDistribution | None = None
    scheduling_delay_p95_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EndpointReport:
        raw = dict(data)
        counts_raw = raw.pop("counts", None)
        succ_raw = raw.pop("success_latency", None)
        all_raw = raw.pop("all_completed_latency", None)
        corr_raw = raw.pop("corrected_latency", None)
        valid = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
        return cls(
            **valid,
            counts=RequestCounts.from_dict(counts_raw) if isinstance(counts_raw, dict) else RequestCounts(),
            success_latency=(
                LatencyDistribution.from_dict(succ_raw)
                if isinstance(succ_raw, dict)
                else LatencyDistribution()
            ),
            all_completed_latency=(
                LatencyDistribution.from_dict(all_raw)
                if isinstance(all_raw, dict)
                else LatencyDistribution()
            ),
            corrected_latency=(
                LatencyDistribution.from_dict(corr_raw) if isinstance(corr_raw, dict) else None
            ),
        )


@dataclass(slots=True)
class RepeatSample:
    """Metrics captured for a single repeat iteration."""

    duration_seconds: float
    total_requests: int
    successful_requests: int
    failed_requests: int
    error_rate_pct: float
    rps: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    mean_ms: float
    peak_memory_mb: float | None = None
    endpoints: dict[str, dict[str, float]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RepeatSample:
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)


@dataclass(slots=True)
class ReportMetadata:
    """Environment and configuration metadata for baseline compatibility."""

    schema_version: int = 2
    perfguard_version: str = ""
    commit_sha: str = ""
    python_version: str = ""
    os_name: str = ""
    architecture: str = ""
    config_hash: str = ""
    timestamp: str = ""
    load_model: str = LoadModel.CLOSED_LOOP.value
    concurrency: int = 1
    duration_seconds: float = 0.0
    warmup_seconds: float = 0.0
    repeats: int = 1
    target_rps: float | None = None
    endpoint_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReportMetadata:
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)


@dataclass(slots=True)
class RunReport:
    """Aggregated performance metrics from a benchmark run."""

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
    # v2 fields (with backward-compatible defaults)
    schema_version: int = 2
    successful_requests: int = 0
    load_model: str = LoadModel.CLOSED_LOOP.value
    target_rps: float | None = None
    counts: RequestCounts = field(default_factory=RequestCounts)
    success_latency: LatencyDistribution = field(default_factory=LatencyDistribution)
    all_completed_latency: LatencyDistribution = field(default_factory=LatencyDistribution)
    corrected_latency: LatencyDistribution | None = None
    scheduling_delay_p95_ms: float | None = None
    endpoints: list[EndpointReport] = field(default_factory=list)
    repeat_samples: list[RepeatSample] = field(default_factory=list)
    metadata: ReportMetadata = field(default_factory=ReportMetadata)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunReport:
        raw = dict(data)
        counts_raw = raw.pop("counts", None)
        succ_raw = raw.pop("success_latency", None)
        all_raw = raw.pop("all_completed_latency", None)
        corr_raw = raw.pop("corrected_latency", None)
        eps_raw = raw.pop("endpoints", None)
        samples_raw = raw.pop("repeat_samples", None)
        meta_raw = raw.pop("metadata", None)

        valid = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
        report = cls(
            **valid,
            counts=(
                RequestCounts.from_dict(counts_raw)
                if isinstance(counts_raw, dict)
                else RequestCounts()
            ),
            success_latency=(
                LatencyDistribution.from_dict(succ_raw)
                if isinstance(succ_raw, dict)
                else LatencyDistribution()
            ),
            all_completed_latency=(
                LatencyDistribution.from_dict(all_raw)
                if isinstance(all_raw, dict)
                else LatencyDistribution()
            ),
            corrected_latency=(
                LatencyDistribution.from_dict(corr_raw) if isinstance(corr_raw, dict) else None
            ),
            endpoints=[
                EndpointReport.from_dict(ep) for ep in eps_raw if isinstance(ep, dict)
            ]
            if isinstance(eps_raw, list)
            else [],
            repeat_samples=[
                RepeatSample.from_dict(s) for s in samples_raw if isinstance(s, dict)
            ]
            if isinstance(samples_raw, list)
            else [],
            metadata=(
                ReportMetadata.from_dict(meta_raw)
                if isinstance(meta_raw, dict)
                else ReportMetadata()
            ),
        )
        # Backfill successful_requests for v1 reports
        if report.successful_requests == 0 and report.total_requests > report.failed_requests:
            report.successful_requests = report.total_requests - report.failed_requests
        return report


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
    verdict: Verdict = Verdict.PASS
    abs_delta: float | None = None
    ci_low_pct: float | None = None
    ci_high_pct: float | None = None
    reason: str = ""
    scope: str = "service"


@dataclass(slots=True)
class StabilityAssessment:
    """Stability and statistical validity assessment of a comparison."""

    stable: bool
    sufficient_samples: bool
    baseline_samples: int
    current_samples: int
    min_required_samples: int
    baseline_mad_pct: float | None = None
    current_mad_pct: float | None = None
    outliers_detected: int = 0
    reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ComparisonResult:
    """Overall comparison between a baseline report and a current PR report."""

    baseline: RunReport
    current: RunReport
    deltas: list[MetricDelta]
    passed: bool
    verdict: Verdict = Verdict.PASS
    endpoint_deltas: dict[str, list[MetricDelta]] = field(default_factory=dict)
    stability: StabilityAssessment | None = None
    reasons: list[str] = field(default_factory=list)
