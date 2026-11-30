"""Service lifecycle manager, memory sampler, and async HTTP load runner."""

from __future__ import annotations

import asyncio
import contextlib
import os
import random
import re
import signal
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import httpx

from perfguard.config import LoadConfig, PerfGuardConfig, validate_config
from perfguard.metrics import RunReport, aggregate_reports, build_report


def _read_process_tree_rss_mb(pid: int) -> float | None:
    """Measure RSS memory (MB) of a process and its children."""
    try:
        import psutil

        proc = psutil.Process(pid)
        total_bytes = proc.memory_info().rss
        for child in proc.children(recursive=True):
            try:
                total_bytes += child.memory_info().rss
            except psutil.NoSuchProcess:
                continue
        return total_bytes / (1024 * 1024)
    except ImportError:
        pass
    except (psutil.Error, OSError):
        return None

    # Linux /proc fallback when psutil is not installed
    status_path = Path(f"/proc/{pid}/status")
    if status_path.exists():
        for line in status_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return int(parts[1]) / 1024.0
    return None


class _MemorySampler:
    """Background thread that tracks peak RSS memory of a running PID."""

    def __init__(self, pid: int, interval_seconds: float = 0.25) -> None:
        self._pid = pid
        self._interval = interval_seconds
        self._stop_event = threading.Event()
        self.peak_mb: float | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> float | None:
        self._stop_event.set()
        self._thread.join(timeout=2.0)
        return self.peak_mb

    def _run(self) -> None:
        while not self._stop_event.is_set():
            rss = _read_process_tree_rss_mb(self._pid)
            if rss is not None and (self.peak_mb is None or rss > self.peak_mb):
                self.peak_mb = rss
            self._stop_event.wait(self._interval)


class _StderrCollector:
    """Drain subprocess stderr in the background to prevent pipe deadlocks."""

    def __init__(self, stream: IO[bytes] | None, max_lines: int = 40) -> None:
        self._stream = stream
        self._lines: deque[str] = deque(maxlen=max_lines)
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        if self._stream is not None:
            self._thread.start()

    def _run(self) -> None:
        if self._stream is None:
            return
        try:
            for raw_line in iter(self._stream.readline, b""):
                line = raw_line.decode("utf-8", errors="replace").rstrip()
                if line:
                    self._lines.append(line)
        except (OSError, ValueError):
            return

    def tail(self, wait_seconds: float = 0.2) -> str:
        if self._thread.is_alive():
            self._thread.join(timeout=wait_seconds)
        return "\n".join(self._lines)


def _wait_for_healthcheck(
    url: str,
    timeout_seconds: float,
    proc: subprocess.Popen,
    stderr_collector: _StderrCollector | None = None,
) -> None:
    """Poll healthcheck URL until a 2xx/3xx response or timeout."""
    deadline = time.monotonic() + timeout_seconds
    last_error: str | None = None

    with httpx.Client(timeout=2.0) as client:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                tail = stderr_collector.tail() if stderr_collector is not None else ""
                details = f"\nService stderr:\n{tail}" if tail else ""
                raise RuntimeError(
                    f"Target service exited prematurely with code {proc.returncode}{details}"
                )
            try:
                resp = client.get(url)
                if 200 <= resp.status_code < 400:
                    return
                last_error = f"HTTP {resp.status_code}"
            except httpx.RequestError as exc:
                last_error = str(exc)
            time.sleep(0.25)

    raise TimeoutError(
        f"Service healthcheck at {url} did not pass within {timeout_seconds}s "
        f"(last error: {last_error})"
    )


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    """Gracefully stop the spawned service process and any children."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            proc.wait(timeout=5.0)
    except (OSError, subprocess.SubprocessError):
        proc.kill()


_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_env(value: str) -> str:
    return _ENV_PATTERN.sub(lambda m: os.environ.get(m.group(1), m.group(0)), value)


@dataclass(slots=True)
class _ResolvedTarget:
    url: str
    method: str
    headers: dict[str, str]
    body_bytes: bytes | None
    weight: float
    expected_statuses: set[int] | None


def _resolve_targets(load: LoadConfig) -> list[_ResolvedTarget]:
    if load.endpoints:
        return [
            _ResolvedTarget(
                url=_expand_env(ep.url),
                method=ep.method.upper(),
                headers={k: _expand_env(str(v)) for k, v in ep.headers.items()},
                body_bytes=_expand_env(ep.body).encode("utf-8") if ep.body is not None else None,
                weight=ep.weight,
                expected_statuses=(
                    set(ep.expected_statuses) if ep.expected_statuses is not None else None
                ),
            )
            for ep in load.endpoints
        ]
    return [
        _ResolvedTarget(
            url=_expand_env(load.url),
            method=load.method.upper(),
            headers={k: _expand_env(str(v)) for k, v in load.headers.items()},
            body_bytes=_expand_env(load.body).encode("utf-8") if load.body is not None else None,
            weight=1.0,
            expected_statuses=(
                set(load.expected_statuses) if load.expected_statuses is not None else None
            ),
        )
    ]


def _is_success_status(status_code: int, expected_statuses: set[int] | None) -> bool:
    if expected_statuses is not None:
        return status_code in expected_statuses
    return 200 <= status_code < 400


class _RateLimiter:
    """Async slot pacer to enforce a target total request rate (RPS)."""

    def __init__(self, target_rps: float) -> None:
        self._interval = 1.0 / target_rps
        self._lock = asyncio.Lock()
        self._next_slot = time.monotonic()

    async def acquire(self, stop_at: float) -> bool:
        async with self._lock:
            now = time.monotonic()
            if self._next_slot <= now:
                self._next_slot = now + self._interval
                return now < stop_at
            slot = self._next_slot
            if slot >= stop_at:
                return False
            self._next_slot = slot + self._interval
        await asyncio.sleep(slot - now)
        return time.monotonic() < stop_at


async def _execute_load_phase(
    client: httpx.AsyncClient,
    *,
    targets: list[_ResolvedTarget],
    weights: list[float],
    concurrency: int,
    duration_seconds: float,
    record_metrics: bool,
    target_rps: float | None = None,
) -> tuple[list[float], int, float]:
    """Run concurrent HTTP requests for duration_seconds."""
    latencies_ms: list[float] = []
    failed_requests = 0
    stop_at = time.monotonic() + duration_seconds
    started_at = time.monotonic()
    single_target = targets[0] if len(targets) == 1 else None
    limiter = _RateLimiter(target_rps) if target_rps is not None else None

    async def worker() -> None:
        nonlocal failed_requests
        while time.monotonic() < stop_at:
            if limiter is not None and not await limiter.acquire(stop_at):
                break
            target = (
                single_target
                if single_target is not None
                else random.choices(targets, weights=weights, k=1)[0]
            )
            t0 = time.perf_counter()
            try:
                resp = await client.request(
                    method=target.method,
                    url=target.url,
                    headers=target.headers or None,
                    content=target.body_bytes,
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                if record_metrics:
                    if _is_success_status(resp.status_code, target.expected_statuses):
                        latencies_ms.append(elapsed_ms)
                    else:
                        failed_requests += 1
            except httpx.RequestError:
                if record_metrics:
                    failed_requests += 1

    await asyncio.gather(*(worker() for _ in range(max(1, concurrency))))
    total_elapsed = time.monotonic() - started_at
    return latencies_ms, failed_requests, total_elapsed


async def _run_async_load(
    config: PerfGuardConfig,
    targets: list[_ResolvedTarget],
) -> list[tuple[list[float], int, float]]:
    load = config.load
    weights = [t.weight for t in targets]
    limits = httpx.Limits(
        max_connections=max(load.concurrency * 2, 100),
        max_keepalive_connections=max(load.concurrency, 20),
    )
    timeout = httpx.Timeout(load.request_timeout_seconds)

    results: list[tuple[list[float], int, float]] = []
    async with httpx.AsyncClient(limits=limits, timeout=timeout) as client:
        if load.warmup_seconds > 0:
            await _execute_load_phase(
                client,
                targets=targets,
                weights=weights,
                concurrency=load.concurrency,
                duration_seconds=load.warmup_seconds,
                record_metrics=False,
                target_rps=load.target_rps,
            )

        for _ in range(load.repeats):
            results.append(
                await _execute_load_phase(
                    client,
                    targets=targets,
                    weights=weights,
                    concurrency=load.concurrency,
                    duration_seconds=load.duration_seconds,
                    record_metrics=True,
                    target_rps=load.target_rps,
                )
            )
    return results


def run_benchmark(config: PerfGuardConfig) -> RunReport:
    """Start service (if configured), execute load test, and return a RunReport."""
    validate_config(config)
    targets = _resolve_targets(config.load)
    proc: subprocess.Popen | None = None
    sampler: _MemorySampler | None = None
    stderr_collector: _StderrCollector | None = None
    peak_memory_mb: float | None = None

    try:
        if config.service.command:
            popen_kwargs: dict = {
                "shell": True,
                "cwd": config.service.cwd or None,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.PIPE,
            }
            if os.name != "nt":
                popen_kwargs["start_new_session"] = True

            proc = subprocess.Popen(config.service.command, **popen_kwargs)
            stderr_collector = _StderrCollector(proc.stderr)
            stderr_collector.start()

            sampler = _MemorySampler(proc.pid)
            sampler.start()

            health_url = config.service.healthcheck_url or targets[0].url
            _wait_for_healthcheck(
                health_url,
                config.service.startup_timeout_seconds,
                proc,
                stderr_collector=stderr_collector,
            )

        phase_results = asyncio.run(_run_async_load(config, targets))
    finally:
        if sampler is not None:
            peak_memory_mb = sampler.stop()
        if proc is not None:
            _terminate_process_tree(proc)
            if proc.stderr is not None:
                with contextlib.suppress(OSError):
                    proc.stderr.close()

    target_label = (
        targets[0].url
        if len(targets) == 1
        else f"{len(targets)} endpoints ({targets[0].url}, ...)"
    )
    reports = [
        build_report(
            target_url=target_label,
            concurrency=config.load.concurrency,
            elapsed_seconds=elapsed,
            latencies_ms=latencies_ms,
            failed_requests=failed_requests,
            peak_memory_mb=peak_memory_mb,
        )
        for latencies_ms, failed_requests, elapsed in phase_results
    ]
    return aggregate_reports(reports)
