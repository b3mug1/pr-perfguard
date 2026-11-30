"""Markdown PR comment and terminal report formatters."""

from __future__ import annotations

import os

import httpx

from perfguard.metrics import ComparisonResult, MetricDelta, RunReport

STICKY_MARKER = "<!-- pr-perfguard-report -->"


def _fmt_value(val: float | None, unit: str) -> str:
    if val is None:
        return "—"
    if unit == "%":
        return f"{val:.2f}%"
    return f"{val:.2f} {unit}"


def _fmt_delta(delta: MetricDelta) -> str:
    if delta.delta_pct is None:
        return "—"
    if delta.name == "Error Rate":
        sign = "+" if delta.delta_pct > 0 else ""
        return f"{sign}{delta.delta_pct:.2f} pp"
    sign = "+" if delta.delta_pct > 0 else ""
    return f"{sign}{delta.delta_pct:.2f}%"


def render_markdown(result: ComparisonResult) -> str:
    """Render a GitHub Pull Request Markdown diff report."""
    verdict = "✅ **PASS**" if result.passed else "❌ **REGRESSION DETECTED**"
    lines = [
        STICKY_MARKER,
        f"## 🛡️ PR-PerfGuard Report — {verdict}",
        "",
        f"- **Target:** `{result.current.target_url}`",
        (
            f"- **Load:** `{result.current.concurrency}` concurrent workers × "
            f"`{result.current.duration_seconds}s` (`{result.current.total_requests}` requests)"
        ),
        "",
        "| Metric | Baseline (`main`) | PR | Delta | Threshold | Status |",
        "| :--- | ---: | ---: | ---: | :--- | :---: |",
    ]

    for d in result.deltas:
        status = "✅" if d.passed else "❌"
        lines.append(
            f"| {d.name} | {_fmt_value(d.baseline, d.unit)} | {_fmt_value(d.current, d.unit)} "
            f"| {_fmt_delta(d)} | `{d.threshold_label}` | {status} |"
        )

    lines.append("")
    return "\n".join(lines)


def render_single_run_summary(report: RunReport) -> str:
    """Render a concise terminal summary for a single benchmark run."""
    mem = f"{report.peak_memory_mb:.2f} MB" if report.peak_memory_mb is not None else "n/a"
    return (
        f"PR-PerfGuard Run Summary\n"
        f"  Target:      {report.target_url}\n"
        f"  Requests:    {report.total_requests} ({report.failed_requests} failed, {report.error_rate_pct:.2f}%)\n"
        f"  Throughput:  {report.rps:.2f} req/s\n"
        f"  Latency ms:  p50={report.p50_ms:.2f} | p95={report.p95_ms:.2f} | p99={report.p99_ms:.2f}\n"
        f"  Peak RSS:    {mem}"
    )


def post_pr_comment(
    markdown_body: str,
    *,
    repo: str | None = None,
    pr_number: int | None = None,
    token: str | None = None,
) -> bool:
    """Create or update a sticky PR comment via GitHub REST API.

    Returns True if a comment was posted/updated, False if PR context is missing.
    """
    gh_token = token or os.environ.get("GITHUB_TOKEN")
    gh_repo = repo or os.environ.get("GITHUB_REPOSITORY")
    if not gh_token or not gh_repo or not pr_number:
        return False

    api_base = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    headers = {
        "Authorization": f"Bearer {gh_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    comments_url = f"{api_base}/repos/{gh_repo}/issues/{pr_number}/comments"
    with httpx.Client(timeout=10.0, headers=headers) as client:
        existing_id: int | None = None
        page = 1
        while True:
            resp = client.get(comments_url, params={"per_page": 100, "page": page})
            resp.raise_for_status()
            comments = resp.json()
            if not comments:
                break
            for comment in comments:
                if STICKY_MARKER in (comment.get("body") or ""):
                    existing_id = comment["id"]
                    break
            if existing_id is not None or len(comments) < 100:
                break
            page += 1

        if existing_id is not None:
            patch_url = f"{api_base}/repos/{gh_repo}/issues/comments/{existing_id}"
            client.patch(patch_url, json={"body": markdown_body}).raise_for_status()
        else:
            client.post(comments_url, json={"body": markdown_body}).raise_for_status()

    return True
