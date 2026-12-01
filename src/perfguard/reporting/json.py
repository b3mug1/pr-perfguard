"""Machine-readable JSON reporting helpers."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from perfguard.models import ComparisonResult


def comparison_to_dict(result: ComparisonResult) -> dict[str, Any]:
    """Convert ComparisonResult to a JSON-serializable dictionary."""
    return {
        "verdict": result.verdict.value,
        "passed": result.passed,
        "reasons": result.reasons,
        "stability": asdict(result.stability) if result.stability else None,
        "deltas": [
            {**asdict(d), "verdict": d.verdict.value} for d in result.deltas
        ],
        "endpoint_deltas": {
            ep_id: [{**asdict(d), "verdict": d.verdict.value} for d in ep_list]
            for ep_id, ep_list in result.endpoint_deltas.items()
        },
        "baseline": result.baseline.to_dict(),
        "current": result.current.to_dict(),
    }


def render_comparison_json(result: ComparisonResult) -> str:
    """Render ComparisonResult as formatted JSON."""
    return json.dumps(comparison_to_dict(result), indent=2)
