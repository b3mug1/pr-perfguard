"""Markdown PR comment formatter."""

from __future__ import annotations

from perfguard.integrations.github import STICKY_MARKER
from perfguard.models import ComparisonResult, MetricDelta, Verdict


def _fmt_value(val: float | None, unit: str) -> str:
    if val is None:
        return "—"
    if unit == "%":
        return f"{val:.2f}%"
    return f"{val:.2f} {unit}"


def _fmt_delta(delta: MetricDelta) -> str:
    if delta.delta_pct is None:
        return "—"
    sign = "+" if delta.delta_pct > 0 else ""
    if delta.name == "Error Rate":
        return f"{sign}{delta.delta_pct:.2f} pp"
    base = f"{sign}{delta.delta_pct:.2f}%"
    if delta.ci_low_pct is not None and delta.ci_high_pct is not None:
        return f"{base} (CI [{delta.ci_low_pct:+.1f}%, {delta.ci_high_pct:+.1f}%])"
    return base


def _status_icon(verdict: Verdict) -> str:
    if verdict is Verdict.PASS:
        return "✅"
    if verdict is Verdict.INCONCLUSIVE:
        return "⚠️"
    return "❌"


def render_markdown(result: ComparisonResult) -> str:
    """Render a GitHub Pull Request Markdown diff report."""
    if result.verdict is Verdict.PASS:
        verdict_label = "✅ **PASS**"
    elif result.verdict is Verdict.INCONCLUSIVE:
        verdict_label = "⚠️ **INCONCLUSIVE**"
    else:
        verdict_label = "❌ **REGRESSION DETECTED**"

    lines = [
        STICKY_MARKER,
        f"## 🛡️ PR-PerfGuard Report — {verdict_label}",
        "",
        f"- **Target:** `{result.current.target_url}`",
        (
            f"- **Load:** `{result.current.load_model}` · `{result.current.concurrency}` workers × "
            f"`{result.current.duration_seconds}s` (`{result.current.total_requests}` requests, "
            f"`{result.current.failed_requests}` failed)"
        ),
    ]

    if result.current.counts.dropped_requests > 0:
        lines.append(
            f"- **Open-Loop Backpressure:** `{result.current.counts.dropped_requests}` "
            f"of `{result.current.counts.scheduled_requests}` scheduled requests dropped"
        )
    if result.current.corrected_latency is not None:
        lines.append(
            f"- **CO-Corrected Latency (est.):** `p95={result.current.corrected_latency.p95_ms:.2f} ms` "
            f"| `p99={result.current.corrected_latency.p99_ms:.2f} ms`"
        )

    lines.extend(
        [
            "",
            "| Metric | Baseline (`main`) | PR | Delta | Threshold | Status |",
            "| :--- | ---: | ---: | ---: | :--- | :---: |",
        ]
    )

    for d in result.deltas:
        lines.append(
            f"| {d.name} | {_fmt_value(d.baseline, d.unit)} | {_fmt_value(d.current, d.unit)} "
            f"| {_fmt_delta(d)} | `{d.threshold_label}` | {_status_icon(d.verdict)} |"
        )

    if result.endpoint_deltas:
        lines.extend(
            [
                "",
                "### Endpoint Breakdown",
                "",
                "| Endpoint | Metric | Baseline | PR | Delta | Threshold | Status |",
                "| :--- | :--- | ---: | ---: | ---: | :--- | :---: |",
            ]
        )
        for ep_id, ep_deltas in result.endpoint_deltas.items():
            for d in ep_deltas:
                lines.append(
                    f"| `{ep_id}` | {d.name} | {_fmt_value(d.baseline, d.unit)} "
                    f"| {_fmt_value(d.current, d.unit)} | {_fmt_delta(d)} "
                    f"| `{d.threshold_label}` | {_status_icon(d.verdict)} |"
                )

    if result.reasons:
        lines.extend(["", "### Notes", ""])
        for reason in result.reasons:
            lines.append(f"- {reason}")

    lines.append("")
    return "\n".join(lines)
