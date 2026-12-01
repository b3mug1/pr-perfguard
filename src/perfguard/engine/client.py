"""Async HTTP client factory and request outcome classifier."""

from __future__ import annotations

import time

import httpx

from perfguard.config import LoadConfig
from perfguard.metrics.collector import TargetSpec
from perfguard.models import RequestOutcome


def classify_status(status_code: int, expected_statuses: set[int] | None) -> RequestOutcome:
    """Classify an HTTP response status code into a RequestOutcome."""
    if expected_statuses is not None:
        if status_code in expected_statuses:
            return RequestOutcome.SUCCESS
    elif 200 <= status_code < 400:
        return RequestOutcome.SUCCESS

    if 400 <= status_code < 500:
        return RequestOutcome.HTTP_4XX
    if 500 <= status_code < 600:
        return RequestOutcome.HTTP_5XX
    return RequestOutcome.UNEXPECTED_STATUS


def create_async_client(load: LoadConfig) -> httpx.AsyncClient:
    """Create a configured httpx.AsyncClient for load generation."""
    limits = httpx.Limits(
        max_connections=max(load.concurrency * 2, 100),
        max_keepalive_connections=max(load.concurrency, 20),
    )
    timeout = httpx.Timeout(load.request_timeout_seconds)
    return httpx.AsyncClient(
        limits=limits,
        timeout=timeout,
        follow_redirects=load.follow_redirects,
    )


async def execute_request(
    client: httpx.AsyncClient,
    target: TargetSpec,
) -> tuple[RequestOutcome, float]:
    """Execute a single HTTP request and return (outcome, measured_latency_ms)."""
    t0 = time.perf_counter()
    try:
        resp = await client.request(
            method=target.method,
            url=target.url,
            headers=target.headers or None,
            content=target.body_bytes,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        outcome = classify_status(resp.status_code, target.expected_statuses)
        return outcome, elapsed_ms
    except httpx.TimeoutException:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return RequestOutcome.TIMEOUT, elapsed_ms
    except httpx.RequestError:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return RequestOutcome.CONNECTION_ERROR, elapsed_ms
