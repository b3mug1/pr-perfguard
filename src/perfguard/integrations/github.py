"""GitHub Pull Request sticky comment integration with retries and fork-PR safety."""

from __future__ import annotations

import os
import re
import sys
import time

import httpx

STICKY_MARKER = "<!-- pr-perfguard-report -->"
_REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class GitHubIntegrationError(RuntimeError):
    """Raised on non-recoverable GitHub API failures."""


def _retry_delay(resp: httpx.Response, attempt: int, backoff_base: float) -> float:
    retry_after = resp.headers.get("Retry-After")
    if retry_after and retry_after.isdigit():
        return min(float(retry_after), 15.0)
    return min(backoff_base * (2**attempt), 15.0)


def _is_rate_limited(resp: httpx.Response) -> bool:
    if resp.status_code == 429:
        return True
    if resp.status_code == 403:
        if resp.headers.get("X-RateLimit-Remaining") == "0":
            return True
        if "Retry-After" in resp.headers:
            return True
        body_lower = resp.text.lower()
        if "rate limit" in body_lower:
            return True
    return False


def _request_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    max_retries: int = 3,
    backoff_base: float = 0.5,
    **kwargs: object,
) -> httpx.Response:
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = client.request(method, url, **kwargs)
        except httpx.TransportError as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(backoff_base * (2**attempt))
                continue
            raise GitHubIntegrationError(
                f"GitHub API network error after {max_retries + 1} attempts: {type(exc).__name__}"
            ) from exc

        if resp.status_code == 401:
            raise GitHubIntegrationError("GitHub API authentication failed (HTTP 401)")

        if _is_rate_limited(resp) or 500 <= resp.status_code < 600:
            if attempt < max_retries:
                time.sleep(_retry_delay(resp, attempt, backoff_base))
                continue
            raise GitHubIntegrationError(
                f"GitHub API error HTTP {resp.status_code} after {max_retries + 1} attempts"
            )

        return resp

    raise GitHubIntegrationError(f"GitHub API request failed: {last_exc}")


def post_pr_comment(
    markdown_body: str,
    *,
    repo: str | None = None,
    pr_number: int | None = None,
    token: str | None = None,
    max_retries: int = 3,
    backoff_base: float = 0.5,
) -> bool:
    """Create or update a sticky PR comment via GitHub REST API.

    Returns True if a comment was posted/updated, False if PR context is missing
    or if fork-PR token permissions prevent writing comments.
    """
    gh_token = token or os.environ.get("GITHUB_TOKEN")
    gh_repo = repo or os.environ.get("GITHUB_REPOSITORY")
    if not gh_token or not gh_repo or not pr_number or pr_number <= 0:
        return False

    if not _REPO_PATTERN.match(gh_repo):
        raise ValueError(f"Invalid GitHub repository format: {gh_repo!r}")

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
            resp = _request_with_retry(
                client,
                "GET",
                comments_url,
                max_retries=max_retries,
                backoff_base=backoff_base,
                params={"per_page": 100, "page": page},
            )
            if resp.status_code == 403:
                print(
                    "Warning: insufficient GitHub token permissions to read PR comments; skipping comment.",
                    file=sys.stderr,
                )
                return False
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
            write_url = f"{api_base}/repos/{gh_repo}/issues/comments/{existing_id}"
            write_resp = _request_with_retry(
                client,
                "PATCH",
                write_url,
                max_retries=max_retries,
                backoff_base=backoff_base,
                json={"body": markdown_body},
            )
        else:
            write_resp = _request_with_retry(
                client,
                "POST",
                comments_url,
                max_retries=max_retries,
                backoff_base=backoff_base,
                json={"body": markdown_body},
            )

        if write_resp.status_code == 403:
            print(
                "Warning: insufficient GitHub token permissions to post PR comment (likely a fork PR); skipping comment.",
                file=sys.stderr,
            )
            return False
        write_resp.raise_for_status()

    return True
