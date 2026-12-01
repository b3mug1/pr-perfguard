"""Service subprocess lifecycle, healthcheck polling, and tree termination."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
import time
from collections import deque
from typing import IO, Self

import httpx

from perfguard.config import ServiceConfig, expand_env_vars
from perfguard.metrics.resources import MemorySampler


class StderrCollector:
    """Drain subprocess stderr in the background to prevent pipe deadlocks."""

    def __init__(self, stream: IO[bytes] | None, max_lines: int = 40) -> None:
        self._stream = stream
        self._lines: deque[str] = deque(maxlen=max_lines)
        self._lock = threading.Lock()
        self._thread = threading.Thread(
            target=self._run, name="perfguard-stderr", daemon=True
        )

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
                    with self._lock:
                        self._lines.append(line)
        except (OSError, ValueError):
            return

    def tail(self, wait_seconds: float = 0.2) -> str:
        if self._thread.is_alive():
            self._thread.join(timeout=wait_seconds)
        with self._lock:
            return "\n".join(self._lines)


def wait_for_healthcheck(
    url: str,
    timeout_seconds: float,
    proc: subprocess.Popen[bytes],
    stderr_collector: StderrCollector | None = None,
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


def terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    """Gracefully stop the spawned service process and all child processes."""
    if proc.poll() is not None:
        return

    if os.name == "nt":
        # Try graceful tree termination first, then force-kill if still alive.
        try:
            subprocess.run(
                ["taskkill", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            proc.wait(timeout=2.0)
            return
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5.0,
                check=False,
            )
            proc.wait(timeout=5.0)
        except (OSError, subprocess.SubprocessError):
            with contextlib.suppress(OSError):
                proc.kill()
                proc.wait(timeout=2.0)
        return

    # POSIX: terminate entire process group, then SIGKILL the group on timeout.
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        with contextlib.suppress(OSError):
            proc.kill()
        return

    try:
        os.killpg(pgid, signal.SIGTERM)
        proc.wait(timeout=5.0)
    except (OSError, subprocess.SubprocessError):
        with contextlib.suppress(OSError):
            os.killpg(pgid, signal.SIGKILL)
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            proc.wait(timeout=5.0)


class ManagedService:
    """Context manager for starting, monitoring, and tearing down a target service."""

    def __init__(self, service: ServiceConfig, fallback_health_url: str) -> None:
        self._service = service
        self._fallback_health_url = fallback_health_url
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr: StderrCollector | None = None
        self.sampler: MemorySampler | None = None

    def __enter__(self) -> Self:
        if not self._service.command:
            return self

        command = expand_env_vars(self._service.command)
        cwd = expand_env_vars(self._service.cwd) if self._service.cwd else None
        popen_kwargs: dict = {
            "shell": True,
            "cwd": cwd or None,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.PIPE,
        }
        if os.name != "nt":
            popen_kwargs["start_new_session"] = True

        self._proc = subprocess.Popen(command, **popen_kwargs)
        self._stderr = StderrCollector(self._proc.stderr)
        self._stderr.start()

        self.sampler = MemorySampler(self._proc.pid)
        self.sampler.start()

        health_url = (
            expand_env_vars(self._service.healthcheck_url)
            if self._service.healthcheck_url
            else self._fallback_health_url
        )
        try:
            wait_for_healthcheck(
                health_url,
                self._service.startup_timeout_seconds,
                self._proc,
                stderr_collector=self._stderr,
            )
        except Exception:
            self.close()
            raise
        return self

    def close(self) -> float | None:
        peak_mb: float | None = None
        if self.sampler is not None:
            peak_mb = self.sampler.stop()
            self.sampler = None
        if self._proc is not None:
            terminate_process_tree(self._proc)
            if self._proc.stderr is not None:
                with contextlib.suppress(OSError):
                    self._proc.stderr.close()
            if self._stderr is not None:
                self._stderr.tail(wait_seconds=0.2)
            self._proc = None
        return peak_mb

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()
