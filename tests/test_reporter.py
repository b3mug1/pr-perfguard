"""Unit tests for Markdown and terminal report formatting."""

from __future__ import annotations

import json

import httpx
import pytest

from perfguard.config import ThresholdConfig
from perfguard.metrics import RunReport, compare_reports
from perfguard.reporter import (
    STICKY_MARKER,
    post_pr_comment,
    render_markdown,
    render_single_run_summary,
)


def _make_report(p95: float, rps: float) -> RunReport:
    return RunReport(
        target_url="http://127.0.0.1:8000/items",
        concurrency=15,
        duration_seconds=5.0,
        total_requests=int(rps * 5),
        failed_requests=0,
        error_rate_pct=0.0,
        rps=rps,
        p50_ms=10.0,
        p95_ms=p95,
        p99_ms=p95 * 1.5,
        min_ms=2.0,
        max_ms=p95 * 2.0,
        mean_ms=11.0,
        peak_memory_mb=60.0,
    )


def test_render_markdown_includes_marker_and_verdict() -> None:
    baseline = _make_report(p95=20.0, rps=100.0)
    current = _make_report(p95=30.0, rps=80.0)
    result = compare_reports(baseline, current, ThresholdConfig())

    md = render_markdown(result)
    assert STICKY_MARKER in md
    assert "REGRESSION DETECTED" in md
    assert "p95 Latency" in md
    assert "+50.00%" in md
    assert "❌" in md


def test_render_single_run_summary() -> None:
    report = _make_report(p95=18.5, rps=250.0)
    summary = render_single_run_summary(report)
    assert "http://127.0.0.1:8000/items" in summary
    assert "250.00 req/s" in summary
    assert "60.00 MB" in summary


def test_post_pr_comment_skips_without_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    assert post_pr_comment("body", pr_number=42) is False


def test_post_pr_comment_creates_when_no_sticky(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        requests.append((request.method, str(request.url), body))
        if request.method == "GET":
            return httpx.Response(200, json=[{"id": 1, "body": "other comment"}])
        return httpx.Response(201, json={"id": 2})

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )

    ok = post_pr_comment(
        f"{STICKY_MARKER}\nhello",
        repo="owner/repo",
        pr_number=7,
        token="secret",
    )
    assert ok is True
    assert requests[0][0] == "GET"
    assert requests[1][0] == "POST"
    assert requests[1][2] == {"body": f"{STICKY_MARKER}\nhello"}


def test_post_pr_comment_updates_across_pagination(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, str(request.url)))
        if request.method == "GET":
            page = request.url.params.get("page")
            if page == "1":
                return httpx.Response(
                    200, json=[{"id": i, "body": "noise"} for i in range(100)]
                )
            return httpx.Response(
                200, json=[{"id": 999, "body": f"old {STICKY_MARKER}"}]
            )
        return httpx.Response(200, json={"id": 999})

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )

    ok = post_pr_comment(
        f"{STICKY_MARKER}\nupdated",
        repo="owner/repo",
        pr_number=7,
        token="secret",
    )
    assert ok is True
    assert [r[0] for r in requests] == ["GET", "GET", "PATCH"]
    assert requests[2][1].endswith("/issues/comments/999")
