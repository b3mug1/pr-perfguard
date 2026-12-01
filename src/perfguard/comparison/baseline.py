"""Baseline report serialization, loading, and schema validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from perfguard.models import RunReport

SUPPORTED_SCHEMA_VERSIONS = {1, 2}
CURRENT_SCHEMA_VERSION = 2

_REQUIRED_REPORT_FIELDS = (
    "target_url",
    "concurrency",
    "duration_seconds",
    "total_requests",
    "failed_requests",
    "error_rate_pct",
    "rps",
    "p50_ms",
    "p95_ms",
    "p99_ms",
)


class BaselineLoadError(ValueError):
    """Raised when a baseline or report JSON cannot be loaded or validated."""


def save_report(report: RunReport, path: str | Path) -> Path:
    """Serialize a RunReport to JSON."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    return out


def _validate_raw_report_dict(data: Any, path: Path) -> None:
    if not isinstance(data, dict):
        raise BaselineLoadError(f"Invalid report format in {path}: expected JSON object")

    schema_version = data.get("schema_version", 1)
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        raise BaselineLoadError(
            f"Invalid schema_version in {path}: {schema_version!r}"
        )
    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        raise BaselineLoadError(
            f"Unsupported report schema version {schema_version} in {path}. "
            f"Supported versions: {sorted(SUPPORTED_SCHEMA_VERSIONS)}"
        )

    missing = [f for f in _REQUIRED_REPORT_FIELDS if f not in data]
    if missing:
        raise BaselineLoadError(
            f"Report {path} is missing required metric field(s): {', '.join(missing)}"
        )


def load_report(path: str | Path) -> RunReport:
    """Load and validate a RunReport from JSON."""
    in_path = Path(path)
    if not in_path.exists():
        raise FileNotFoundError(f"Report file not found: {in_path}")

    try:
        raw_text = in_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise BaselineLoadError(f"Corrupted or unreadable JSON in {in_path}: {exc}") from exc

    _validate_raw_report_dict(data, in_path)
    return RunReport.from_dict(data)
