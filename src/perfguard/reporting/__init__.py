"""Report formatters (Markdown, terminal, JSON)."""

from perfguard.reporting.json import comparison_to_dict, render_comparison_json
from perfguard.reporting.markdown import render_markdown
from perfguard.reporting.terminal import render_single_run_summary

__all__ = [
    "comparison_to_dict",
    "render_comparison_json",
    "render_markdown",
    "render_single_run_summary",
]
