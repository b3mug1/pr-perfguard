"""Closed-loop and open-loop async HTTP worker execution."""

from __future__ import annotations

import asyncio
import time

import httpx

from perfguard.config import LoadConfig, PerfGuardConfig, expand_env_vars, validate_config
from perfguard.engine.client import create_async_client, execute_request
from perfguard.engine.lifecycle import ManagedService
from perfguard.engine.scheduler import (
    ClosedLoopRatePacer,
    ScheduledRequest,
    pick_target,
    run_open_loop_scheduler,
)
from perfguard.metrics.collector import (
    PhaseCollector,
    TargetSpec,
    aggregate_reports,
    build_metadata,
    build_phase_report,
)
from perfguard.models import LoadModel, RunReport


def resolve_targets(load: LoadConfig) -> list[TargetSpec]:
    """Resolve LoadConfig into TargetSpec instances with env expansion."""
    if load.endpoints:
        return [
            TargetSpec(
                endpoint_id=ep.effective_id(),
                name=ep.name or ep.effective_id(),
                url=expand_env_vars(ep.url),
                method=ep.method.upper(),
                headers={k: expand_env_vars(str(v)) for k, v in ep.headers.items()},
                body_bytes=(
                    expand_env_vars(ep.body).encode("utf-8") if ep.body is not None else None
                ),
                weight=ep.weight,
                expected_statuses=(
                    set(ep.expected_statuses) if ep.expected_statuses is not None else None
                ),
            )
            for ep in load.endpoints
        ]
    ep_id = f"{load.method.upper()} {load.url}"
    return [
        TargetSpec(
            endpoint_id=ep_id,
            name=ep_id,
            url=expand_env_vars(load.url),
            method=load.method.upper(),
            headers={k: expand_env_vars(str(v)) for k, v in load.headers.items()},
            body_bytes=(
                expand_env_vars(load.body).encode("utf-8") if load.body is not None else None
            ),
            weight=1.0,
            expected_statuses=(
                set(load.expected_statuses) if load.expected_statuses is not None else None
            ),
        )
    ]


async def _cancel_tasks(tasks: list[asyncio.Task[None]]) -> None:
    for task in tasks:
        if not task.done():
            task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


async def execute_closed_loop_phase(
    client: httpx.AsyncClient,
    *,
    targets: list[TargetSpec],
    concurrency: int,
    duration_seconds: float,
    record_metrics: bool,
    target_rps: float | None = None,
) -> tuple[PhaseCollector, float]:
    """Execute closed-loop load where each worker issues the next request on completion."""
    collector = PhaseCollector(targets)
    weights = [t.weight for t in targets]
    single_target = targets[0] if len(targets) == 1 else None
    pacer = ClosedLoopRatePacer(target_rps) if target_rps is not None else None

    started_at = time.perf_counter()
    stop_at = started_at + duration_seconds

    async def worker() -> None:
        while time.perf_counter() < stop_at:
            if pacer is not None and not await pacer.acquire(stop_at):
                break
            target = pick_target(targets, weights, single_target)
            outcome, elapsed_ms = await execute_request(client, target)
            if record_metrics:
                collector.record(target.endpoint_id, outcome=outcome, latency_ms=elapsed_ms)

    tasks = [asyncio.create_task(worker()) for _ in range(max(1, concurrency))]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        await _cancel_tasks(tasks)
        raise

    return collector, time.perf_counter() - started_at


async def execute_open_loop_phase(
    client: httpx.AsyncClient,
    *,
    targets: list[TargetSpec],
    concurrency: int,
    duration_seconds: float,
    target_rps: float,
    record_metrics: bool,
    max_queue_size: int | None = None,
) -> tuple[PhaseCollector, float]:
    """Execute open-loop load with fixed arrival rate, bounded queue, and CO tracking."""
    collector = PhaseCollector(targets)
    weights = [t.weight for t in targets]
    worker_count = max(1, concurrency)
    qsize = max_queue_size if max_queue_size is not None else max(worker_count * 4, 64)
    queue: asyncio.Queue[ScheduledRequest | None] = asyncio.Queue(maxsize=qsize)

    started_at = time.perf_counter()
    stop_at = started_at + duration_seconds
    stop_event = asyncio.Event()

    async def worker() -> None:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=0.05)
            except TimeoutError:
                if stop_event.is_set() and queue.empty():
                    break
                continue
            try:
                if item is None:
                    break
                if time.perf_counter() >= stop_at:
                    continue
                actual_start = time.perf_counter()
                scheduling_delay_ms = max(0.0, (actual_start - item.scheduled_at) * 1000.0)
                outcome, elapsed_ms = await execute_request(client, item.target)
                if record_metrics:
                    collector.record(
                        item.target.endpoint_id,
                        outcome=outcome,
                        latency_ms=elapsed_ms,
                        scheduling_delay_ms=scheduling_delay_ms,
                    )
            finally:
                queue.task_done()

    scheduler_task = asyncio.create_task(
        run_open_loop_scheduler(
            queue=queue,
            targets=targets,
            weights=weights,
            target_rps=target_rps,
            started_at=started_at,
            stop_at=stop_at,
            collector=collector,
            record_metrics=record_metrics,
            worker_count=worker_count,
        )
    )
    worker_tasks = [asyncio.create_task(worker()) for _ in range(worker_count)]

    try:
        await scheduler_task
        stop_event.set()
        await asyncio.gather(*worker_tasks)
    except BaseException:
        await _cancel_tasks([scheduler_task, *worker_tasks])
        raise

    return collector, time.perf_counter() - started_at


async def _run_async_phases(
    config: PerfGuardConfig,
    targets: list[TargetSpec],
    service: ManagedService,
) -> list[tuple[PhaseCollector, float, float | None]]:
    load = config.load
    load_model = load.resolved_load_model()
    results: list[tuple[PhaseCollector, float, float | None]] = []

    async with create_async_client(load) as client:
        if load.warmup_seconds > 0:
            if load_model is LoadModel.OPEN_LOOP:
                assert load.target_rps is not None
                await execute_open_loop_phase(
                    client,
                    targets=targets,
                    concurrency=load.concurrency,
                    duration_seconds=load.warmup_seconds,
                    target_rps=load.target_rps,
                    record_metrics=False,
                    max_queue_size=load.max_queue_size,
                )
            else:
                await execute_closed_loop_phase(
                    client,
                    targets=targets,
                    concurrency=load.concurrency,
                    duration_seconds=load.warmup_seconds,
                    record_metrics=False,
                    target_rps=load.target_rps,
                )

        for _ in range(load.repeats):
            if service.sampler is not None:
                service.sampler.reset_phase_peak()
            if load_model is LoadModel.OPEN_LOOP:
                assert load.target_rps is not None
                collector, elapsed = await execute_open_loop_phase(
                    client,
                    targets=targets,
                    concurrency=load.concurrency,
                    duration_seconds=load.duration_seconds,
                    target_rps=load.target_rps,
                    record_metrics=True,
                    max_queue_size=load.max_queue_size,
                )
            else:
                collector, elapsed = await execute_closed_loop_phase(
                    client,
                    targets=targets,
                    concurrency=load.concurrency,
                    duration_seconds=load.duration_seconds,
                    record_metrics=True,
                    target_rps=load.target_rps,
                )
            phase_mem = service.sampler.phase_peak_mb() if service.sampler is not None else None
            results.append((collector, elapsed, phase_mem))

    return results


def run_benchmark(config: PerfGuardConfig) -> RunReport:
    """Start service (if configured), execute load test, and return a RunReport."""
    validate_config(config)
    targets = resolve_targets(config.load)
    load_model = config.load.resolved_load_model()
    metadata = build_metadata(config, targets)

    with ManagedService(config.service, fallback_health_url=targets[0].url) as service:
        phase_results = asyncio.run(_run_async_phases(config, targets, service))
        overall_peak_mem = service.sampler.peak_mb if service.sampler is not None else None

    target_label = (
        targets[0].url
        if len(targets) == 1
        else f"{len(targets)} endpoints ({targets[0].url}, ...)"
    )

    reports = [
        build_phase_report(
            collector=collector,
            target_label=target_label,
            concurrency=config.load.concurrency,
            elapsed_seconds=elapsed,
            load_model=load_model,
            target_rps=config.load.target_rps,
            peak_memory_mb=phase_mem if phase_mem is not None else overall_peak_mem,
            metadata=metadata,
        )
        for collector, elapsed, phase_mem in phase_results
    ]
    return aggregate_reports(reports)
