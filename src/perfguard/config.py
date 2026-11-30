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


def _merge_dataclass(cls: type[Any], raw: dict[str, Any] | None) -> Any:
    if not raw:
        return cls()
    valid_fields = {f for f in cls.__dataclass_fields__}
    filtered = {k: v for k, v in raw.items() if k in valid_fields}
    return cls(**filtered)


def load_config(path: str | Path) -> PerfGuardConfig:
    """Load configuration from a YAML file."""
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Invalid config format in {config_path}: expected YAML mapping")

    return PerfGuardConfig(
        service=_merge_dataclass(ServiceConfig, data.get("service")),
        load=_merge_dataclass(LoadConfig, data.get("load")),
        thresholds=_merge_dataclass(ThresholdConfig, data.get("thresholds")),
    )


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
