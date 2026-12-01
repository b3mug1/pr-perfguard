"""Integration tests for request classification, open-loop CO, and CLI lifecycle."""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from perfguard.cli import EXIT_ERROR, EXIT_FAIL, EXIT_INCONCLUSIVE, EXIT_PASS, main
from perfguard.config import EndpointConfig, LoadConfig, PerfGuardConfig, ThresholdConfig
from perfguard.engine import run_benchmark
from perfguard.models import LoadModel


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_request_classification_4xx_5xx_and_latency_preserved() -> None:
    counter = {"n": 0}

    class _MixedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            counter["n"] += 1
            idx = counter["n"] % 4
            if idx == 0:
                status = 200
            elif idx == 1:
                status = 429
            elif idx == 2:
                status = 500
            else:
                status = 204  # unexpected when expected_statuses=[200]
            time.sleep(0.01)
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _MixedHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        cfg = PerfGuardConfig(
            load=LoadConfig(
                url=f"http://127.0.0.1:{port}/mix",
                concurrency=2,
                duration_seconds=0.4,
                warmup_seconds=0.0,
                expected_statuses=[200],
            )
        )
        report = run_benchmark(cfg)
        report.counts.validate_consistency()
        assert report.total_requests >= 8
        assert report.counts.http_4xx_count > 0
        assert report.counts.http_5xx_count > 0
        assert report.counts.unexpected_status_count > 0
        assert report.all_completed_latency.count == report.total_requests
        assert report.all_completed_latency.p50_ms >= 5.0
    finally:
        server.shutdown()
        server.server_close()


def test_timeouts_recorded_and_classified() -> None:
    class _SlowHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            time.sleep(0.35)
            try:
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")
            except OSError:
                pass

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _SlowHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        cfg = PerfGuardConfig(
            load=LoadConfig(
                url=f"http://127.0.0.1:{port}/slow",
                concurrency=2,
                duration_seconds=0.35,
                warmup_seconds=0.0,
                request_timeout_seconds=0.1,
            )
        )
        report = run_benchmark(cfg)
        report.counts.validate_consistency()
        assert report.counts.timeout_count > 0
        assert report.failed_requests == report.counts.timeout_count
        assert report.all_completed_latency.p95_ms >= 80.0
    finally:
        server.shutdown()
        server.server_close()


def test_connection_errors_classified() -> None:
    dead_port = _unused_port()
    cfg = PerfGuardConfig(
        load=LoadConfig(
            url=f"http://127.0.0.1:{dead_port}/down",
            concurrency=2,
            duration_seconds=0.3,
            warmup_seconds=0.0,
            request_timeout_seconds=3.0,
        )
    )
    report = run_benchmark(cfg)
    report.counts.validate_consistency()
    assert report.total_requests > 0
    assert report.counts.connection_error_count == report.total_requests


def test_open_loop_backpressure_and_co_correction() -> None:
    class _StallHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            time.sleep(0.15)
            try:
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")
            except OSError:
                pass

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _StallHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        cfg = PerfGuardConfig(
            load=LoadConfig(
                url=f"http://127.0.0.1:{port}/stall",
                concurrency=1,
                duration_seconds=0.45,
                warmup_seconds=0.0,
                target_rps=60.0,
                load_model=LoadModel.OPEN_LOOP.value,
                max_queue_size=2,
            )
        )
        report = run_benchmark(cfg)
        assert report.load_model == LoadModel.OPEN_LOOP.value
        assert report.counts.scheduled_requests > 0
        assert report.counts.dropped_requests > 0
        assert report.corrected_latency is not None
        assert report.corrected_latency.p95_ms >= report.p95_ms
    finally:
        server.shutdown()
        server.server_close()


def test_endpoint_level_metrics_collected() -> None:
    class _EpHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/slow":
                time.sleep(0.04)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _EpHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        cfg = PerfGuardConfig(
            load=LoadConfig(
                concurrency=2,
                duration_seconds=0.4,
                warmup_seconds=0.0,
                endpoints=[
                    EndpointConfig(name="fast", url=f"http://127.0.0.1:{port}/fast", weight=3.0),
                    EndpointConfig(name="slow", url=f"http://127.0.0.1:{port}/slow", weight=1.0),
                ],
            )
        )
        report = run_benchmark(cfg)
        by_id = {ep.endpoint_id: ep for ep in report.endpoints}
        assert set(by_id) == {"fast", "slow"}
        assert by_id["slow"].p95_ms > by_id["fast"].p95_ms
    finally:
        server.shutdown()
        server.server_close()


def test_cli_validate_version_and_missing_baseline_policies(tmp_path: Path) -> None:
    cfg_path = tmp_path / "perfguard.yml"
    assert main(["init", "--path", str(cfg_path)]) == EXIT_PASS
    assert main(["validate", "--config", str(cfg_path)]) == EXIT_PASS
    assert main(["version", "--json"]) == EXIT_PASS
    assert main(["run", "--config", str(tmp_path / "does_not_exist.yml")]) == EXIT_ERROR

    class _FastHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _FastHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        missing_base = tmp_path / "missing_baseline.json"
        # Default policy is fail -> exit code 1 (never silently PASS)
        rc_fail = main(
            [
                "check",
                "--url",
                f"http://127.0.0.1:{port}/health",
                "--concurrency",
                "2",
                "--duration",
                "0.2",
                "--warmup",
                "0",
                "--baseline",
                str(missing_base),
            ]
        )
        assert rc_fail == EXIT_FAIL

        rc_skip = main(
            [
                "check",
                "--url",
                f"http://127.0.0.1:{port}/health",
                "--concurrency",
                "2",
                "--duration",
                "0.2",
                "--warmup",
                "0",
                "--baseline",
                str(missing_base),
                "--on-missing-baseline",
                "skip",
            ]
        )
        assert rc_skip == EXIT_PASS

        rc_inc = main(
            [
                "check",
                "--url",
                f"http://127.0.0.1:{port}/health",
                "--concurrency",
                "2",
                "--duration",
                "0.2",
                "--warmup",
                "0",
                "--baseline",
                str(missing_base),
                "--on-missing-baseline",
                "inconclusive",
            ]
        )
        assert rc_inc == EXIT_INCONCLUSIVE

        # Full lifecycle: run baseline -> check against baseline -> json-out
        baseline_file = tmp_path / "baseline.json"
        assert (
            main(
                [
                    "run",
                    "--url",
                    f"http://127.0.0.1:{port}/health",
                    "--concurrency",
                    "2",
                    "--duration",
                    "0.4",
                    "--warmup",
                    "0.1",
                    "--load-model",
                    "open_loop",
                    "--target-rps",
                    "100",
                    "--out",
                    str(baseline_file),
                ]
            )
            == EXIT_PASS
        )
        comp_json = tmp_path / "comparison.json"
        rc_check = main(
            [
                "check",
                "--url",
                f"http://127.0.0.1:{port}/health",
                "--concurrency",
                "2",
                "--duration",
                "0.4",
                "--warmup",
                "0.1",
                "--load-model",
                "open_loop",
                "--target-rps",
                "100",
                "--baseline",
                str(baseline_file),
                "--json-out",
                str(comp_json),
            ]
        )
        assert rc_check == EXIT_PASS
        data = json.loads(comp_json.read_text(encoding="utf-8"))
        assert "verdict" in data
    finally:
        server.shutdown()
        server.server_close()


def test_threshold_config_defaults() -> None:
    t = ThresholdConfig()
    assert t.on_missing_baseline == "fail"
    assert t.confidence_level == 0.95
