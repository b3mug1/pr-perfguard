"""Command-line interface entrypoint for PR-PerfGuard."""

from __future__ import annotations

import sys

from perfguard.cli.commands import (
    EXIT_ERROR,
    EXIT_FAIL,
    EXIT_INCONCLUSIVE,
    EXIT_PASS,
    cmd_check,
    cmd_compare,
    cmd_init,
    cmd_run,
    cmd_validate,
    cmd_version,
)
from perfguard.cli.parser import build_parser

_DISPATCH = {
    "init": cmd_init,
    "run": cmd_run,
    "compare": cmd_compare,
    "check": cmd_check,
    "validate": cmd_validate,
    "version": cmd_version,
}


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning standardized exit codes."""
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = _DISPATCH[args.subcommand]
    try:
        return handler(args)
    except Exception as exc:  # noqa: BLE001
        print(f"perfguard error: {exc}", file=sys.stderr)
        return EXIT_ERROR


__all__ = [
    "EXIT_ERROR",
    "EXIT_FAIL",
    "EXIT_INCONCLUSIVE",
    "EXIT_PASS",
    "build_parser",
    "main",
]
