"""Baseline I/O, compatibility validation, and statistical regression comparison."""

from perfguard.comparison.baseline import (
    CURRENT_SCHEMA_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
    BaselineLoadError,
    load_report,
    save_report,
)
from perfguard.comparison.regression import compare_reports, pct_change
from perfguard.comparison.validation import (
    BaselineCompatibilityError,
    validate_baseline_compatibility,
)

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "SUPPORTED_SCHEMA_VERSIONS",
    "BaselineCompatibilityError",
    "BaselineLoadError",
    "compare_reports",
    "load_report",
    "pct_change",
    "save_report",
    "validate_baseline_compatibility",
]
