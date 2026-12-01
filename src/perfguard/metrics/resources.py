"""Process tree memory sampling utilities."""

from __future__ import annotations

import threading
from pathlib import Path


def read_process_tree_rss_mb(pid: int) -> float | None:
    """Measure RSS memory (MB) of a process and all its descendants."""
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

    status_path = Path(f"/proc/{pid}/status")
    if status_path.exists():
        for line in status_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return int(parts[1]) / 1024.0
    return None


class MemorySampler:
    """Thread-safe background sampler tracking peak RSS memory of a process tree."""

    def __init__(self, pid: int, interval_seconds: float = 0.2) -> None:
        self._pid = pid
        self._interval = interval_seconds
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._peak_mb: float | None = None
        self._phase_peak_mb: float | None = None
        self._thread = threading.Thread(
            target=self._run, name=f"perfguard-mem-{pid}", daemon=True
        )

    def start(self) -> None:
        self._thread.start()

    def reset_phase_peak(self) -> None:
        """Reset per-phase peak RSS while retaining overall peak."""
        rss = read_process_tree_rss_mb(self._pid)
        with self._lock:
            self._phase_peak_mb = rss
            if rss is not None and (self._peak_mb is None or rss > self._peak_mb):
                self._peak_mb = rss

    def phase_peak_mb(self) -> float | None:
        with self._lock:
            return self._phase_peak_mb

    @property
    def peak_mb(self) -> float | None:
        with self._lock:
            return self._peak_mb

    def stop(self) -> float | None:
        self._stop_event.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)
        return self.peak_mb

    def _run(self) -> None:
        while not self._stop_event.is_set():
            rss = read_process_tree_rss_mb(self._pid)
            if rss is not None:
                with self._lock:
                    if self._peak_mb is None or rss > self._peak_mb:
                        self._peak_mb = rss
                    if self._phase_peak_mb is None or rss > self._phase_peak_mb:
                        self._phase_peak_mb = rss
            self._stop_event.wait(self._interval)
