"""CLI command handlers and exit code mapping."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from perfguard import __version__
from perfguard.comparison import compare_reports, load_report, save_report
from perfguard.config import (
    LoadConfig,
    PerfGuardConfig,
    ServiceConfig,
    ThresholdConfig,
    collect_referenced_secret_values,
    default_config_yaml,
    load_config,
    redact_secrets,
    validate_config,
)
from perfguard.engine import run_benchmark
from perfguard.integrations.github import post_pr_comment
from perfguard.models import ComparisonResult, Verdict
from perfguard.reporting import (
    render_comparison_json,
    render_markdown,
    render_single_run_summary,
)

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_ERROR = 2
EXIT_INCONCLUSIVE = 3


def _verdict_exit_code(verdict: Verdict) -> int:
    if verdict is Verdict.PASS:
        return EXIT_PASS
    if verdict is Verdict.INCONCLUSIVE:
        return EXIT_INCONCLUSIVE
    return EXIT_FAIL


def _load_optional_config(config_arg: str | None) -> PerfGuardConfig:
    if config_arg is not None:
        return load_config(config_arg)
    default_path = Path("perfguard.yml")
    if default_path.exists():
        return load_config(default_path)
    return PerfGuardConfig(
        service=ServiceConfig(),
        load=LoadConfig(),
        thresholds=ThresholdConfig(),
    )


def _build_config_from_args(args: argparse.Namespace) -> PerfGuardConfig:
    cfg = _load_optional_config(getattr(args, "config", None))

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
    if getattr(args, "load_model", None) is not None:
        cfg.load.load_model = args.load_model
    validate_config(cfg)
    return cfg


def _write_text_file(path: str | Path, content: str) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(content, encoding="utf-8")
    return out


def _emit_comparison_outputs(
    result: ComparisonResult,
    args: argparse.Namespace,
) -> None:
    md = render_markdown(result)
    if getattr(args, "markdown_out", None):
        _write_text_file(args.markdown_out, md)
    if getattr(args, "json_out", None):
        _write_text_file(args.json_out, render_comparison_json(result))
    print(md)

    if getattr(args, "pr_number", None):
        post_pr_comment(md, pr_number=args.pr_number)


def cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.path)
    if target.exists() and not args.force:
        print(f"Error: {target} already exists (use --force to overwrite)", file=sys.stderr)
        return EXIT_ERROR
    _write_text_file(target, default_config_yaml())
    print(f"Created {target}")
    return EXIT_PASS


def cmd_run(args: argparse.Namespace) -> int:
    cfg = _build_config_from_args(args)
    secrets = collect_referenced_secret_values(cfg)
    try:
        report = run_benchmark(cfg)
    except Exception as exc:
        raise RuntimeError(redact_secrets(str(exc), secrets)) from exc

    if args.out:
        save_report(report, args.out)
        print(f"Saved report to {args.out}")
    print(render_single_run_summary(report))
    return EXIT_PASS


def cmd_compare(args: argparse.Namespace) -> int:
    cfg = _load_optional_config(getattr(args, "config", None))
    baseline = load_report(args.baseline)
    current = load_report(args.current)
    result = compare_reports(baseline, current, cfg.thresholds)
    _emit_comparison_outputs(result, args)
    return _verdict_exit_code(result.verdict)


def cmd_check(args: argparse.Namespace) -> int:
    cfg = _build_config_from_args(args)
    secrets = collect_referenced_secret_values(cfg)
    try:
        current = run_benchmark(cfg)
    except Exception as exc:
        raise RuntimeError(redact_secrets(str(exc), secrets)) from exc

    if args.out:
        save_report(current, args.out)

    baseline_path = Path(args.baseline)
    if not baseline_path.exists():
        policy = args.on_missing_baseline or cfg.thresholds.on_missing_baseline
        msg = (
            f"Baseline not found at {baseline_path} "
            f"(on_missing_baseline={policy})."
        )
        print(msg, file=sys.stderr if policy != "skip" else sys.stdout)
        print(render_single_run_summary(current))
        if getattr(args, "markdown_out", None):
            _write_text_file(
                args.markdown_out,
                f"## 🛡️ PR-PerfGuard Report — ⚠️ **MISSING BASELINE ({policy.upper()})**\n\n{msg}\n",
            )
        if policy == "skip":
            return EXIT_PASS
        if policy == "inconclusive":
            return EXIT_INCONCLUSIVE
        return EXIT_FAIL

    baseline = load_report(baseline_path)
    result = compare_reports(baseline, current, cfg.thresholds)
    _emit_comparison_outputs(result, args)
    return _verdict_exit_code(result.verdict)


def cmd_validate(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    print(
        f"Configuration valid: {args.config} "
        f"(model={cfg.load.resolved_load_model().value}, "
        f"concurrency={cfg.load.concurrency}, repeats={cfg.load.repeats})"
    )
    return EXIT_PASS


def cmd_version(args: argparse.Namespace) -> int:
    if getattr(args, "json", False):
        print(json.dumps({"name": "pr-perfguard", "version": __version__}))
    else:
        print(f"perfguard {__version__}")
    return EXIT_PASS
