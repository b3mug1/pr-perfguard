"""HTTP load generation engine and service lifecycle management."""

from perfguard.engine.workers import resolve_targets, run_benchmark

__all__ = ["resolve_targets", "run_benchmark"]
