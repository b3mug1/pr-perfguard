"""Configuration loader, schema validation, and environment expansion for PR-PerfGuard."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from perfguard.models import LoadModel

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_VALID_MISSING_BASELINE_ACTIONS = {"fail", "skip", "inconclusive"}
_SENSITIVE_KEY_MARKERS = ("token", "secret", "password", "auth", "api_key", "apikey", "bearer")


@dataclass(slots=True)
class ServiceConfig:
    """How to start and health-check the target service."""

    command: str | None = None
    healthcheck_url: str | None = None
    startup_timeout_seconds: float = 30.0
    cwd: str | None = None


@dataclass(slots=True)
class EndpointConfig:
    """Single weighted HTTP endpoint in a multi-endpoint load scenario."""

    url: str
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)
    body: str | None = None
    weight: float = 1.0
    expected_statuses: list[int] | None = None
    name: str | None = None

    def effective_id(self) -> str:
        """Return stable endpoint identifier across baseline and candidate runs."""
        if self.name and self.name.strip():
            return self.name.strip()
        return f"{self.method.upper()} {self.url}"


@dataclass(slots=True)
class LoadConfig:
    """HTTP load scenario parameters."""

    url: str = "http://127.0.0.1:8000/health"
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)
    body: str | None = None
    concurrency: int = 10
    duration_seconds: float = 10.0
    warmup_seconds: float = 2.0
    request_timeout_seconds: float = 10.0
    expected_statuses: list[int] | None = None
    endpoints: list[EndpointConfig] = field(default_factory=list)
    repeats: int = 1
    target_rps: float | None = None
    load_model: str | None = None
    max_queue_size: int | None = None
    follow_redirects: bool = False

    def resolved_load_model(self) -> LoadModel:
        """Resolve effective load generation model."""
        if self.load_model is not None:
            return LoadModel(self.load_model)
        if self.target_rps is not None:
            return LoadModel.OPEN_LOOP
        return LoadModel.CLOSED_LOOP


@dataclass(slots=True)
class ThresholdConfig:
    """Regression thresholds and statistical settings."""

    max_p95_regression_pct: float = 15.0
    max_p99_regression_pct: float = 25.0
    max_rps_drop_pct: float = 10.0
    max_error_rate_pct: float = 1.0
    max_memory_growth_pct: float = 20.0
    min_p95_delta_ms: float = 0.0
    min_p99_delta_ms: float = 0.0
    # Statistical regression detection settings
    confidence_level: float = 0.95
    bootstrap_iterations: int = 1000
    min_request_samples: int = 30
    min_repeats: int = 1
    max_cv_mad_pct: float = 50.0
    outlier_mad_threshold: float = 3.5
    on_missing_baseline: str = "fail"


@dataclass(slots=True)
class PerfGuardConfig:
    """Top-level PR-PerfGuard configuration."""

    service: ServiceConfig = field(default_factory=ServiceConfig)
    load: LoadConfig = field(default_factory=LoadConfig)
    thresholds: ThresholdConfig = field(default_factory=ThresholdConfig)


def expand_env_vars(value: str, *, strict: bool = False) -> str:
    """Expand ${VAR_NAME} placeholders using os.environ."""

    def _replace(match: re.Match[str]) -> str:
        var_name = match.group(1)
        if var_name in os.environ:
            return os.environ[var_name]
        if strict:
            raise ValueError(f"Environment variable '{var_name}' is not set")
        return match.group(0)

    return _ENV_PATTERN.sub(_replace, value)


def redact_secrets(text: str, env_values: list[str] | None = None) -> str:
    """Redact known sensitive values from text before logging or reporting."""
    redacted = text
    if env_values:
        for secret in env_values:
            if secret and len(secret) >= 4:
                redacted = redacted.replace(secret, "***")
    return redacted


def collect_referenced_secret_values(cfg: PerfGuardConfig) -> list[str]:
    """Collect expanded values of env vars referenced in sensitive fields."""
    secrets: list[str] = []

    def _scan_headers(headers: dict[str, str]) -> None:
        for k, v in headers.items():
            key_lower = k.lower()
            is_sensitive_key = any(marker in key_lower for marker in _SENSITIVE_KEY_MARKERS)
            for m in _ENV_PATTERN.finditer(str(v)):
                var_name = m.group(1)
                if var_name in os.environ and (
                    is_sensitive_key
                    or any(marker in var_name.lower() for marker in _SENSITIVE_KEY_MARKERS)
                ):
                    secrets.append(os.environ[var_name])

    _scan_headers(cfg.load.headers)
    for ep in cfg.load.endpoints:
        _scan_headers(ep.headers)
    return secrets


def compute_config_hash(cfg: PerfGuardConfig) -> str:
    """Compute a deterministic SHA-256 hash of benchmark-relevant configuration.

    Sensitive header values are excluded/redacted so secrets do not leak into hashes.
    """
    payload = {
        "load": {
            "url": cfg.load.url,
            "method": cfg.load.method.upper(),
            "concurrency": cfg.load.concurrency,
            "duration_seconds": cfg.load.duration_seconds,
            "warmup_seconds": cfg.load.warmup_seconds,
            "request_timeout_seconds": cfg.load.request_timeout_seconds,
            "expected_statuses": cfg.load.expected_statuses,
            "repeats": cfg.load.repeats,
            "target_rps": cfg.load.target_rps,
            "load_model": cfg.load.resolved_load_model().value,
            "follow_redirects": cfg.load.follow_redirects,
            "endpoints": [
                {
                    "id": ep.effective_id(),
                    "url": ep.url,
                    "method": ep.method.upper(),
                    "weight": ep.weight,
                    "expected_statuses": ep.expected_statuses,
                }
                for ep in cfg.load.endpoints
            ],
        },
        "thresholds": asdict(cfg.thresholds),
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]


def _merge_dataclass(cls: type[Any], raw: Any, section_name: str) -> Any:
    if raw is None:
        return cls()
    if not isinstance(raw, dict):
        raise TypeError(f"Invalid '{section_name}' section: expected mapping")
    valid_fields = set(cls.__dataclass_fields__)
    unknown = sorted(set(raw) - valid_fields)
    if unknown:
        raise ValueError(
            f"Unknown key(s) in '{section_name}' config: {', '.join(unknown)}"
        )
    return cls(**raw)


def _validate_target(
    *,
    url: str,
    method: str,
    headers: Any,
    expected_statuses: list[int] | None,
    prefix: str,
) -> None:
    if not url or not url.startswith(("http://", "https://")):
        raise ValueError(f"{prefix}.url must start with http:// or https://")
    if not method or not method.strip():
        raise ValueError(f"{prefix}.method must be a non-empty HTTP method")
    if not isinstance(headers, dict):
        raise TypeError(f"{prefix}.headers must be a mapping")
    if expected_statuses is not None:
        if not isinstance(expected_statuses, list) or not expected_statuses:
            raise ValueError(
                f"{prefix}.expected_statuses must be a non-empty list of HTTP status codes"
            )
        for code in expected_statuses:
            if isinstance(code, bool) or not isinstance(code, int) or not (100 <= code <= 599):
                raise ValueError(
                    f"Invalid HTTP status code in {prefix}.expected_statuses: {code!r}"
                )


def _parse_load_config(raw: Any) -> LoadConfig:
    if raw is None:
        return LoadConfig()
    if not isinstance(raw, dict):
        raise TypeError("Invalid 'load' section: expected mapping")

    raw_copy = dict(raw)
    raw_endpoints = raw_copy.pop("endpoints", None)
    cfg = _merge_dataclass(LoadConfig, raw_copy, "load")
    if raw_endpoints is not None:
        if not isinstance(raw_endpoints, list):
            raise TypeError("Invalid 'load.endpoints': expected list of endpoint mappings")
        cfg.endpoints = [
            _merge_dataclass(EndpointConfig, item, f"load.endpoints[{idx}]")
            for idx, item in enumerate(raw_endpoints)
        ]
    return cfg


def validate_config(cfg: PerfGuardConfig) -> None:
    """Validate configuration values and bounds."""
    if cfg.service.startup_timeout_seconds <= 0:
        raise ValueError("service.startup_timeout_seconds must be > 0")

    if not cfg.load.endpoints:
        _validate_target(
            url=cfg.load.url,
            method=cfg.load.method,
            headers=cfg.load.headers,
            expected_statuses=cfg.load.expected_statuses,
            prefix="load",
        )
    else:
        seen_ids: set[str] = set()
        for idx, ep in enumerate(cfg.load.endpoints):
            _validate_target(
                url=ep.url,
                method=ep.method,
                headers=ep.headers,
                expected_statuses=ep.expected_statuses,
                prefix=f"load.endpoints[{idx}]",
            )
            if ep.weight <= 0:
                raise ValueError(f"load.endpoints[{idx}].weight must be > 0")
            ep_id = ep.effective_id()
            if ep_id in seen_ids:
                raise ValueError(
                    f"Duplicate endpoint identifier '{ep_id}' in load.endpoints[{idx}]. "
                    "Set unique 'name' values for each endpoint."
                )
            seen_ids.add(ep_id)

    if cfg.load.concurrency < 1:
        raise ValueError("load.concurrency must be >= 1")
    if cfg.load.duration_seconds <= 0:
        raise ValueError("load.duration_seconds must be > 0")
    if cfg.load.warmup_seconds < 0:
        raise ValueError("load.warmup_seconds must be >= 0")
    if cfg.load.request_timeout_seconds <= 0:
        raise ValueError("load.request_timeout_seconds must be > 0")
    if cfg.load.repeats < 1:
        raise ValueError("load.repeats must be >= 1")
    if cfg.load.target_rps is not None and cfg.load.target_rps <= 0:
        raise ValueError("load.target_rps must be > 0")
    if cfg.load.max_queue_size is not None and cfg.load.max_queue_size < 1:
        raise ValueError("load.max_queue_size must be >= 1")

    if cfg.load.load_model is not None:
        valid_models = {m.value for m in LoadModel}
        if cfg.load.load_model not in valid_models:
            raise ValueError(
                f"load.load_model must be one of {sorted(valid_models)}, got {cfg.load.load_model!r}"
            )
        if cfg.load.load_model == LoadModel.OPEN_LOOP.value and cfg.load.target_rps is None:
            raise ValueError("load.target_rps is required when load.load_model is 'open_loop'")

    thresholds = cfg.thresholds
    for name in (
        "max_p95_regression_pct",
        "max_p99_regression_pct",
        "max_rps_drop_pct",
        "max_error_rate_pct",
        "max_memory_growth_pct",
        "min_p95_delta_ms",
        "min_p99_delta_ms",
        "max_cv_mad_pct",
        "outlier_mad_threshold",
    ):
        if getattr(thresholds, name) < 0:
            raise ValueError(f"thresholds.{name} must be >= 0")

    if thresholds.max_rps_drop_pct > 100.0:
        raise ValueError("thresholds.max_rps_drop_pct must be <= 100")
    if thresholds.max_error_rate_pct > 100.0:
        raise ValueError("thresholds.max_error_rate_pct must be <= 100")
    if not (0.5 <= thresholds.confidence_level < 1.0):
        raise ValueError("thresholds.confidence_level must be in [0.5, 1.0)")
    if thresholds.bootstrap_iterations < 100:
        raise ValueError("thresholds.bootstrap_iterations must be >= 100")
    if thresholds.min_request_samples < 1:
        raise ValueError("thresholds.min_request_samples must be >= 1")
    if thresholds.min_repeats < 1:
        raise ValueError("thresholds.min_repeats must be >= 1")
    if thresholds.on_missing_baseline not in _VALID_MISSING_BASELINE_ACTIONS:
        raise ValueError(
            "thresholds.on_missing_baseline must be one of "
            f"{sorted(_VALID_MISSING_BASELINE_ACTIONS)}"
        )


def load_config(path: str | Path) -> PerfGuardConfig:
    """Load and validate configuration from a YAML file."""
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise TypeError(f"Invalid config format in {config_path}: expected YAML mapping")

    valid_sections = {"service", "load", "thresholds"}
    unknown_sections = sorted(set(data) - valid_sections)
    if unknown_sections:
        raise ValueError(
            f"Unknown top-level section(s) in {config_path}: {', '.join(unknown_sections)}"
        )

    cfg = PerfGuardConfig(
        service=_merge_dataclass(ServiceConfig, data.get("service"), "service"),
        load=_parse_load_config(data.get("load")),
        thresholds=_merge_dataclass(ThresholdConfig, data.get("thresholds"), "thresholds"),
    )
    validate_config(cfg)
    return cfg


def default_config_yaml() -> str:
    """Return a starter perfguard.yml template."""
    return """\
service:
  command: "uvicorn app.main:app --host 127.0.0.1 --port 8000"
  healthcheck_url: "http://127.0.0.1:8000/health"
  startup_timeout_seconds: 30

load:
  url: "http://127.0.0.1:8000/items"
  method: "GET"
  concurrency: 20
  duration_seconds: 10
  warmup_seconds: 2
  request_timeout_seconds: 10
  repeats: 3
  load_model: "closed_loop"

thresholds:
  max_p95_regression_pct: 15.0
  max_p99_regression_pct: 25.0
  max_rps_drop_pct: 10.0
  max_error_rate_pct: 1.0
  max_memory_growth_pct: 20.0
  min_p95_delta_ms: 2.0
  min_p99_delta_ms: 5.0
  on_missing_baseline: "fail"
"""
