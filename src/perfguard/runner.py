"""Backward-compatible re-exports for perfguard.engine."""

from perfguard.engine.workers import resolve_targets, run_benchmark

__all__ = ["resolve_targets", "run_benchmark"]
