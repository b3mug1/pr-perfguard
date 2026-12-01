"""Backward-compatible re-exports for perfguard.reporting and perfguard.integrations.github."""

from perfguard.integrations.github import STICKY_MARKER, post_pr_comment
from perfguard.reporting.markdown import render_markdown
from perfguard.reporting.terminal import render_single_run_summary

__all__ = [
    "STICKY_MARKER",
    "post_pr_comment",
    "render_markdown",
    "render_single_run_summary",
]
