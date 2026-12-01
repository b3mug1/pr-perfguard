"""Unit tests for resilient GitHub PR comment integration."""

from __future__ import annotations

import httpx
import pytest

from perfguard.integrations.github import (
    STICKY_MARKER,
    GitHubIntegrationError,
    post_pr_comment,
)


def test_post_pr_comment_retries_on_rate_limit_and_5xx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = {"get": 0, "post": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            attempts["get"] += 1
            if attempts["get"] == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            return httpx.Response(200, json=[])
        attempts["post"] += 1
        if attempts["post"] == 1:
            return httpx.Response(502)
        return httpx.Response(201, json={"id": 10})

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )

    ok = post_pr_comment(
        f"{STICKY_MARKER}\nok",
        repo="owner/repo",
        pr_number=5,
        token="secret",
        max_retries=2,
        backoff_base=0.0,
    )
    assert ok is True
    assert attempts["get"] == 2
    assert attempts["post"] == 2


def test_post_pr_comment_handles_fork_pr_403_gracefully(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(403, json={"message": "Resource not accessible by integration"})

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )

    ok = post_pr_comment(
        f"{STICKY_MARKER}\nfork",
        repo="owner/repo",
        pr_number=5,
        token="secret",
        max_retries=1,
        backoff_base=0.0,
    )
    assert ok is False


def test_post_pr_comment_raises_on_401_and_invalid_repo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError, match="Invalid GitHub repository"):
        post_pr_comment("body", repo="bad repo", pr_number=1, token="secret")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Bad credentials"})

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )

    with pytest.raises(GitHubIntegrationError, match="401"):
        post_pr_comment("body", repo="owner/repo", pr_number=1, token="secret")
