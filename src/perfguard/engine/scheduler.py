"""Open-loop and closed-loop request scheduling utilities."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass

from perfguard.metrics.collector import PhaseCollector, TargetSpec


@dataclass(slots=True)
class ScheduledRequest:
    """A scheduled open-loop request slot."""

    scheduled_at: float
    target: TargetSpec


def pick_target(
    targets: list[TargetSpec],
    weights: list[float],
    single_target: TargetSpec | None,
) -> TargetSpec:
    """Select a target endpoint according to configured weights."""
    if single_target is not None:
        return single_target
    return random.choices(targets, weights=weights, k=1)[0]


class ClosedLoopRatePacer:
    """Optional rate cap for closed-loop workers."""

    def __init__(self, target_rps: float) -> None:
        self._interval = 1.0 / target_rps
        self._lock = asyncio.Lock()
        self._next_slot = time.perf_counter()

    async def acquire(self, stop_at: float) -> bool:
        async with self._lock:
            now = time.perf_counter()
            if self._next_slot <= now:
                self._next_slot = now + self._interval
                return now < stop_at
            slot = self._next_slot
            if slot >= stop_at:
                return False
            self._next_slot = slot + self._interval
        await asyncio.sleep(slot - now)
        return time.perf_counter() < stop_at


async def run_open_loop_scheduler(
    *,
    queue: asyncio.Queue[ScheduledRequest | None],
    targets: list[TargetSpec],
    weights: list[float],
    target_rps: float,
    started_at: float,
    stop_at: float,
    collector: PhaseCollector,
    record_metrics: bool,
    worker_count: int,
) -> None:
    """Schedule requests at a fixed arrival rate into a bounded queue.

    When the bounded queue is full due to server slowdown (backpressure),
    the scheduled request is dropped and counted rather than blocking the
    arrival schedule or spawning unbounded tasks.
    """
    interval = 1.0 / target_rps
    single_target = targets[0] if len(targets) == 1 else None
    slot_idx = 0

    try:
        while True:
            slot_at = started_at + slot_idx * interval
            if slot_at >= stop_at:
                break
            now = time.perf_counter()
            if slot_at > now:
                await asyncio.sleep(slot_at - now)
                if time.perf_counter() >= stop_at:
                    break

            target = pick_target(targets, weights, single_target)
            if record_metrics:
                collector.record_scheduled(target.endpoint_id)

            try:
                queue.put_nowait(ScheduledRequest(scheduled_at=slot_at, target=target))
            except asyncio.QueueFull:
                if record_metrics:
                    collector.record_dropped(target.endpoint_id)

            slot_idx += 1
    finally:
        # Signal workers to exit once queued items are processed or stop_at is reached.
        for _ in range(worker_count):
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(None)


import contextlib
