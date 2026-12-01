"""Terminal summary formatter."""

from __future__ import annotations

from perfguard.models import RunReport


def render_single_run_summary(report: RunReport) -> str:
    """Render a concise terminal summary for a single benchmark run."""
    mem = f"{report.peak_memory_mb:.2f} MB" if report.peak_memory_mb is not None else "n/a"
    lines = [
        "PR-PerfGuard Run Summary",
        f"  Target:      {report.target_url}",
        f"  Model:       {report.load_model} (concurrency={report.concurrency})",
        (
            f"  Requests:    {report.total_requests} "
            f"({report.successful_requests} ok, {report.failed_requests} failed, "
            f"{report.error_rate_pct:.2f}%)"
        ),
        (
            f"  Failures:    4xx={report.counts.http_4xx_count}, "
            f"5xx={report.counts.http_5xx_count}, "
            f"timeouts={report.counts.timeout_count}, "
            f"conn={report.counts.connection_error_count}, "
            f"other={report.counts.unexpected_status_count}"
        ),
        f"  Throughput:  {report.rps:.2f} req/s",
        f"  Latency ms:  p50={report.p50_ms:.2f} | p95={report.p95_ms:.2f} | p99={report.p99_ms:.2f}",
        f"  Peak RSS:    {mem}",
    ]
    if report.corrected_latency is not None:
        lines.append(
            f"  CO-Corrected: p95={report.corrected_latency.p95_ms:.2f} ms | "
            f"p99={report.corrected_latency.p99_ms:.2f} ms "
            f"(dropped={report.counts.dropped_requests})"
        )
    if len(report.endpoints) > 1:
        lines.append("  Endpoints:")
        for ep in report.endpoints:
            lines.append(
                f"    - {ep.endpoint_id}: {ep.total_requests} reqs, "
                f"{ep.rps:.2f} req/s, p95={ep.p95_ms:.2f} ms, err={ep.error_rate_pct:.2f}%"
            )
    return "\n".join(lines)
