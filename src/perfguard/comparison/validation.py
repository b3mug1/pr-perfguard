"""Baseline compatibility validation."""

from __future__ import annotations

from perfguard.models import RunReport


class BaselineCompatibilityError(ValueError):
    """Raised when baseline and candidate reports have incompatible configurations."""


def validate_baseline_compatibility(baseline: RunReport, current: RunReport) -> None:
    """Validate that baseline and current reports are comparable.

    Rejects comparisons when critical benchmark parameters (load model,
    concurrency, target RPS, or endpoint definitions) do not match.
    """
    mismatches: list[str] = []

    if baseline.load_model != current.load_model:
        mismatches.append(
            f"load_model mismatch (baseline={baseline.load_model!r}, current={current.load_model!r})"
        )

    if baseline.concurrency != current.concurrency:
        mismatches.append(
            f"concurrency mismatch (baseline={baseline.concurrency}, current={current.concurrency})"
        )

    if (baseline.target_rps is None) != (current.target_rps is None) or (
        baseline.target_rps is not None
        and current.target_rps is not None
        and abs(baseline.target_rps - current.target_rps) > max(0.01, baseline.target_rps * 0.01)
    ):
        mismatches.append(
            f"target_rps mismatch (baseline={baseline.target_rps}, current={current.target_rps})"
        )

    base_eps = [ep.endpoint_id for ep in baseline.endpoints]
    cur_eps = [ep.endpoint_id for ep in current.endpoints]
    if base_eps and cur_eps:
        if set(base_eps) != set(cur_eps):
            mismatches.append(
                f"endpoint definitions mismatch (baseline={base_eps}, current={cur_eps})"
            )
    elif baseline.target_url != current.target_url:
        mismatches.append(
            f"target_url mismatch (baseline={baseline.target_url!r}, current={current.target_url!r})"
        )

    if mismatches:
        raise BaselineCompatibilityError(
            "Baseline and current reports are incompatible: " + "; ".join(mismatches)
        )
