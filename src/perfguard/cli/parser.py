"""Argument parser definition for PR-PerfGuard CLI."""

from __future__ import annotations

import argparse

from perfguard import __version__


def add_run_flags(parser: argparse.ArgumentParser) -> None:
    """Attach shared benchmark execution flags to a subcommand parser."""
    parser.add_argument("-c", "--config", default=None, help="Path to perfguard.yml")
    parser.add_argument("--url", help="Target HTTP URL to benchmark")
    parser.add_argument("--cmd", help="Shell command to start the target service")
    parser.add_argument("--healthcheck-url", help="Healthcheck URL for service startup")
    parser.add_argument("--concurrency", type=int, help="Number of concurrent workers")
    parser.add_argument("--duration", type=float, help="Load test duration in seconds")
    parser.add_argument("--warmup", type=float, help="Warmup duration in seconds")
    parser.add_argument(
        "--repeats", type=int, help="Number of benchmark repeats (median aggregated)"
    )
    parser.add_argument(
        "--target-rps", type=float, help="Target total request rate (req/s)"
    )
    parser.add_argument(
        "--load-model",
        choices=["closed_loop", "open_loop"],
        help="Load generation model ('closed_loop' or 'open_loop')",
    )
    parser.add_argument("-o", "--out", help="Write JSON report to this path")


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level perfguard CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="perfguard",
        description="Automated API performance regression testing for Pull Requests.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    # init
    p_init = sub.add_parser("init", help="Create a starter perfguard.yml file.")
    p_init.add_argument("--path", default="perfguard.yml")
    p_init.add_argument("--force", action="store_true")

    # run
    p_run = sub.add_parser("run", help="Run a load test and output metrics.")
    add_run_flags(p_run)

    # compare
    p_compare = sub.add_parser("compare", help="Compare baseline and current JSON reports.")
    p_compare.add_argument("baseline", help="Path to baseline JSON report")
    p_compare.add_argument("current", help="Path to current PR JSON report")
    p_compare.add_argument("-c", "--config", default=None, help="Config for thresholds")
    p_compare.add_argument("--markdown-out", help="Write Markdown diff report to file")
    p_compare.add_argument("--json-out", help="Write comparison JSON result to file")
    p_compare.add_argument("--pr-number", type=int, help="Post/update comment on GitHub PR")

    # check
    p_check = sub.add_parser("check", help="Run benchmark and compare against baseline.")
    add_run_flags(p_check)
    p_check.add_argument("--baseline", required=True, help="Path to baseline JSON report")
    p_check.add_argument(
        "--on-missing-baseline",
        choices=["fail", "skip", "inconclusive"],
        default=None,
        help="Behavior when baseline file is missing (default: from config or 'fail')",
    )
    p_check.add_argument("--markdown-out", help="Write Markdown diff report to file")
    p_check.add_argument("--json-out", help="Write comparison JSON result to file")
    p_check.add_argument("--pr-number", type=int, help="Post/update comment on GitHub PR")

    # validate
    p_validate = sub.add_parser("validate", help="Validate perfguard.yml configuration.")
    p_validate.add_argument("-c", "--config", default="perfguard.yml", help="Path to perfguard.yml")

    # version
    p_version = sub.add_parser("version", help="Print PR-PerfGuard version.")
    p_version.add_argument("--json", action="store_true", help="Output version as JSON")

    return parser
