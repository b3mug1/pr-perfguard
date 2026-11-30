"""Configuration loader and schema for PR-PerfGuard."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(slots=True)
class ServiceConfig:
    """How to start and health-check the target service."""

    command: str | None = None
    healthcheck_url: str | None = None
    startup_timeout_seconds: float = 30.0
    cwd: str | None = None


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


@dataclass(slots=True)
class ThresholdConfig:
    """Regression thresholds that fail a PR check when exceeded."""

    max_p95_regression_pct: float = 15.0
    max_p99_regression_pct: float = 25.0
    max_rps_drop_pct: float = 10.0
    max_error_rate_pct: float = 1.0
    max_memory_growth_pct: float = 20.0


@dataclass(slots=True)
class PerfGuardConfig:
    """Top-level PR-PerfGuard configuration."""

    service: ServiceConfig = field(default_factory=ServiceConfig)
    load: LoadConfig = field(default_factory=LoadConfig)
    thresholds: ThresholdConfig = field(default_factory=ThresholdConfig)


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


def validate_config(cfg: PerfGuardConfig) -> None:
    """Validate configuration values and bounds."""
    if cfg.service.startup_timeout_seconds <= 0:
        raise ValueError("service.startup_timeout_seconds must be > 0")

    if not cfg.load.url or not cfg.load.url.startswith(("http://", "https://")):
        raise ValueError("load.url must start with http:// or https://")
    if not cfg.load.method or not cfg.load.method.strip():
        raise ValueError("load.method must be a non-empty HTTP method")
    if not isinstance(cfg.load.headers, dict):
        raise TypeError("load.headers must be a mapping")
    if cfg.load.concurrency < 1:
        raise ValueError("load.concurrency must be >= 1")
    if cfg.load.duration_seconds <= 0:
        raise ValueError("load.duration_seconds must be > 0")
    if cfg.load.warmup_seconds < 0:
        raise ValueError("load.warmup_seconds must be >= 0")
    if cfg.load.request_timeout_seconds <= 0:
        raise ValueError("load.request_timeout_seconds must be > 0")

    if cfg.load.expected_statuses is not None:
        if not isinstance(cfg.load.expected_statuses, list) or not cfg.load.expected_statuses:
            raise ValueError("load.expected_statuses must be a non-empty list of HTTP status codes")
        for code in cfg.load.expected_statuses:
            if isinstance(code, bool) or not isinstance(code, int) or not (100 <= code <= 599):
                raise ValueError(f"Invalid HTTP status code in load.expected_statuses: {code!r}")

    thresholds = cfg.thresholds
    for name in (
        "max_p95_regression_pct",
        "max_p99_regression_pct",
        "max_rps_drop_pct",
        "max_error_rate_pct",
        "max_memory_growth_pct",
    ):
        if getattr(thresholds, name) < 0:
            raise ValueError(f"thresholds.{name} must be >= 0")

    if thresholds.max_rps_drop_pct > 100.0:
        raise ValueError("thresholds.max_rps_drop_pct must be <= 100")
    if thresholds.max_error_rate_pct > 100.0:
        raise ValueError("thresholds.max_error_rate_pct must be <= 100")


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
        load=_merge_dataclass(LoadConfig, data.get("load"), "load"),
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

thresholds:
  max_p95_regression_pct: 15.0
  max_p99_regression_pct: 25.0
  max_rps_drop_pct: 10.0
  max_error_rate_pct: 1.0
  max_memory_growth_pct: 20.0
"""
