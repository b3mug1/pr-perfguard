"""Command-line interface for PR-PerfGuard."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from perfguard import __version__
from perfguard.config import (
    LoadConfig,
    PerfGuardConfig,
    ServiceConfig,
    ThresholdConfig,
    default_config_yaml,
    load_config,
    validate_config,
)
from perfguard.metrics import compare_reports, load_report, save_report
from perfguard.reporter import post_pr_comment, render_markdown, render_single_run_summary
from perfguard.runner import run_benchmark


def _build_config_from_args(args: argparse.Namespace) -> PerfGuardConfig:
    if getattr(args, "config", None) and Path(args.config).exists():
        cfg = load_config(args.config)
    else:
        cfg = PerfGuardConfig(
            service=ServiceConfig(),
            load=LoadConfig(),
            thresholds=ThresholdConfig(),
        )

    if getattr(args, "url", None):
        cfg.load.url = args.url
    if getattr(args, "cmd", None):
        cfg.service.command = args.cmd
    if getattr(args, "healthcheck_url", None):
        cfg.service.healthcheck_url = args.healthcheck_url
    if getattr(args, "concurrency", None) is not None:
        cfg.load.concurrency = args.concurrency
    if getattr(args, "duration", None) is not None:
        cfg.load.duration_seconds = args.duration
    if getattr(args, "warmup", None) is not None:
        cfg.load.warmup_seconds = args.warmup
    if getattr(args, "repeats", None) is not None:
        cfg.load.repeats = args.repeats
    if getattr(args, "target_rps", None) is not None:
        cfg.load.target_rps = args.target_rps
    validate_config(cfg)
    return cfg


def _write_text_file(path: str | Path, content: str) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(content, encoding="utf-8")
    return out


def _cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.path)
    if target.exists() and not args.force:
        print(f"Error: {target} already exists (use --force to overwrite)", file=sys.stderr)
        return 2
    _write_text_file(target, default_config_yaml())
    print(f"Created {target}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = _build_config_from_args(args)
    report = run_benchmark(cfg)
    if args.out:
        save_report(report, args.out)
        print(f"Saved report to {args.out}")
    print(render_single_run_summary(report))
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    thresholds = (
        load_config(args.config).thresholds
        if args.config and Path(args.config).exists()
        else ThresholdConfig()
    )
    baseline = load_report(args.baseline)
    current = load_report(args.current)
    result = compare_reports(baseline, current, thresholds)
    md = render_markdown(result)

    if args.markdown_out:
        _write_text_file(args.markdown_out, md)
    print(md)

    if args.pr_number:
        post_pr_comment(md, pr_number=args.pr_number)

    return 0 if result.passed else 1


def _cmd_check(args: argparse.Namespace) -> int:
    cfg = _build_config_from_args(args)
    current = run_benchmark(cfg)
    if args.out:
        save_report(current, args.out)

    baseline_path = Path(args.baseline)
    if not baseline_path.exists():
        print(f"Baseline not found at {baseline_path}; skipping regression comparison.")
        print(render_single_run_summary(current))
        return 0

    baseline = load_report(baseline_path)
    result = compare_reports(baseline, current, cfg.thresholds)
    md = render_markdown(result)

    if args.markdown_out:
        _write_text_file(args.markdown_out, md)
    print(md)

    if args.pr_number:
        post_pr_comment(md, pr_number=args.pr_number)

    return 0 if result.passed else 1


def build_parser() -> argparse.ArgumentParser:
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
    p_init.set_defaults(func=_cmd_init)

    # shared run options
    def add_run_flags(p: argparse.ArgumentParser) -> None:
        p.add_argument("-c", "--config", default="perfguard.yml", help="Path to perfguard.yml")
        p.add_argument("--url", help="Target HTTP URL to benchmark")
        p.add_argument("--cmd", help="Shell command to start the target service")
        p.add_argument("--healthcheck-url", help="Healthcheck URL for service startup")
        p.add_argument("--concurrency", type=int, help="Number of concurrent workers")
        p.add_argument("--duration", type=float, help="Load test duration in seconds")
        p.add_argument("--warmup", type=float, help="Warmup duration in seconds")
        p.add_argument("--repeats", type=int, help="Number of benchmark repeats (median aggregated)")
        p.add_argument("--target-rps", type=float, help="Optional fixed total request rate (req/s)")
        p.add_argument("-o", "--out", help="Write JSON report to this path")

    p_run = sub.add_parser("run", help="Run a load test and output metrics.")
    add_run_flags(p_run)
    p_run.set_defaults(func=_cmd_run)

    p_compare = sub.add_parser("compare", help="Compare baseline and current JSON reports.")
    p_compare.add_argument("baseline", help="Path to baseline JSON report")
    p_compare.add_argument("current", help="Path to current PR JSON report")
    p_compare.add_argument("-c", "--config", default="perfguard.yml", help="Config for thresholds")
    p_compare.add_argument("--markdown-out", help="Write Markdown diff report to file")
    p_compare.add_argument("--pr-number", type=int, help="Post/update comment on GitHub PR")
    p_compare.set_defaults(func=_cmd_compare)

    p_check = sub.add_parser("check", help="Run benchmark and compare against baseline.")
    add_run_flags(p_check)
    p_check.add_argument("--baseline", required=True, help="Path to baseline JSON report")
    p_check.add_argument("--markdown-out", help="Write Markdown diff report to file")
    p_check.add_argument("--pr-number", type=int, help="Post/update comment on GitHub PR")
    p_check.set_defaults(func=_cmd_check)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # noqa: BLE001
        print(f"perfguard error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
