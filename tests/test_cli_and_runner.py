"""Integration tests for CLI commands and async HTTP load runner."""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from perfguard.cli import main
from perfguard.config import (
    EndpointConfig,
    LoadConfig,
    PerfGuardConfig,
    ServiceConfig,
    ThresholdConfig,
)
from perfguard.metrics import load_report, save_report
from perfguard.runner import run_benchmark


class _OkHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


def test_runner_against_local_http_server() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        cfg = PerfGuardConfig(
            service=ServiceConfig(),
            load=LoadConfig(
                url=f"http://127.0.0.1:{port}/health",
                concurrency=4,
                duration_seconds=0.6,
                warmup_seconds=0.1,
            ),
            thresholds=ThresholdConfig(),
        )
        report = run_benchmark(cfg)
        assert report.total_requests > 0
        assert report.failed_requests == 0
        assert report.rps > 0
        assert report.p50_ms >= 0
        assert report.p95_ms >= report.p50_ms
    finally:
        server.shutdown()
        server.server_close()


def test_runner_spawns_and_stops_subprocess_service() -> None:
    # Spawn a tiny inline Python HTTP server as a managed service subprocess
    inline_server = (
        f'"{sys.executable}" -c "'
        "import http.server, socketserver; "
        "H = type('H', (http.server.BaseHTTPRequestHandler,), "
        "{'do_GET': lambda s: (s.send_response(200), s.end_headers(), s.wfile.write(b'ok')), "
        "'log_message': lambda *a: None}); "
        "socketserver.ThreadingTCPServer(('127.0.0.1', 18923), H).serve_forever()\""
    )
    cfg = PerfGuardConfig(
        service=ServiceConfig(
            command=inline_server,
            healthcheck_url="http://127.0.0.1:18923/",
            startup_timeout_seconds=10.0,
        ),
        load=LoadConfig(
            url="http://127.0.0.1:18923/",
            concurrency=2,
            duration_seconds=0.4,
            warmup_seconds=0.1,
        ),
    )
    report = run_benchmark(cfg)
    assert report.total_requests > 0
    assert report.failed_requests == 0


def test_cli_init_and_compare_exit_codes(tmp_path: Path) -> None:
    cfg_path = tmp_path / "perfguard.yml"
    assert main(["init", "--path", str(cfg_path)]) == 0
    assert cfg_path.exists()

    server = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        baseline_json = tmp_path / "baseline.json"
        rc = main(
            [
                "run",
                "--config",
                str(tmp_path / "nonexistent.yml"),
                "--url",
                f"http://127.0.0.1:{port}/health",
                "--concurrency",
                "2",
                "--duration",
                "0.4",
                "--warmup",
                "0",
                "--out",
                str(baseline_json),
            ]
        )
        assert rc == 0
        assert json.loads(baseline_json.read_text(encoding="utf-8"))["total_requests"] > 0

        # Simulate a severe p95 regression in current.json
        bad_report = load_report(baseline_json)
        bad_report.p95_ms = max(bad_report.p95_ms * 5.0, 100.0)
        bad_json = tmp_path / "current_bad.json"
        save_report(bad_report, bad_json)

        md_out = tmp_path / "nested" / "dir" / "report.md"
        rc_fail = main(
            [
                "compare",
                str(baseline_json),
                str(bad_json),
                "--config",
                str(cfg_path),
                "--markdown-out",
                str(md_out),
            ]
        )
        assert rc_fail == 1
        assert "REGRESSION DETECTED" in md_out.read_text(encoding="utf-8")
    finally:
        server.shutdown()
        server.server_close()


class _NotFoundHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        return


def test_runner_treats_4xx_as_failure_unless_expected() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _NotFoundHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        default_cfg = PerfGuardConfig(
            load=LoadConfig(
                url=f"http://127.0.0.1:{port}/missing",
                concurrency=2,
                duration_seconds=0.3,
                warmup_seconds=0.0,
            ),
        )
        report_fail = run_benchmark(default_cfg)
        assert report_fail.total_requests > 0
        assert report_fail.failed_requests == report_fail.total_requests

        allowed_cfg = PerfGuardConfig(
            load=LoadConfig(
                url=f"http://127.0.0.1:{port}/missing",
                concurrency=2,
                duration_seconds=0.3,
                warmup_seconds=0.0,
                expected_statuses=[404],
            ),
        )
        report_ok = run_benchmark(allowed_cfg)
        assert report_ok.total_requests > 0
        assert report_ok.failed_requests == 0
    finally:
        server.shutdown()
        server.server_close()


def test_runner_reports_stderr_on_premature_service_exit() -> None:
    crash_cmd = f'"{sys.executable}" -c "import sys; sys.stderr.write(\'boom on startup\\n\'); sys.exit(3)"'
    cfg = PerfGuardConfig(
        service=ServiceConfig(
            command=crash_cmd,
            healthcheck_url="http://127.0.0.1:18999/health",
            startup_timeout_seconds=5.0,
        ),
        load=LoadConfig(
            url="http://127.0.0.1:18999/health",
            concurrency=1,
            duration_seconds=0.2,
            warmup_seconds=0.0,
        ),
    )
    with pytest.raises(RuntimeError, match="boom on startup"):
        run_benchmark(cfg)


def test_runner_multi_endpoint_with_env_and_repeats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_paths: list[str] = []
    seen_auth: list[str | None] = []

    class _MultiHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen_paths.append(f"GET {self.path}")
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def do_POST(self) -> None:
            seen_paths.append(f"POST {self.path}")
            seen_auth.append(self.headers.get("Authorization"))
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            self.send_response(201)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    monkeypatch.setenv("TEST_PERF_TOKEN", "secret-123")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MultiHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        cfg = PerfGuardConfig(
            load=LoadConfig(
                concurrency=2,
                duration_seconds=0.25,
                warmup_seconds=0.0,
                repeats=2,
                endpoints=[
                    EndpointConfig(
                        url=f"http://127.0.0.1:{port}/a",
                        method="GET",
                        weight=1.0,
                    ),
                    EndpointConfig(
                        url=f"http://127.0.0.1:{port}/b",
                        method="POST",
                        headers={"Authorization": "Bearer ${TEST_PERF_TOKEN}"},
                        body='{"ok":true}',
                        weight=1.0,
                        expected_statuses=[201],
                    ),
                ],
            )
        )
        report = run_benchmark(cfg)
        assert report.total_requests > 0
        assert report.failed_requests == 0
        assert "2 endpoints" in report.target_url
        assert "GET /a" in seen_paths
        assert "POST /b" in seen_paths
        assert "Bearer secret-123" in seen_auth
    finally:
        server.shutdown()
        server.server_close()


def test_runner_respects_target_rps() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        cfg = PerfGuardConfig(
            load=LoadConfig(
                url=f"http://127.0.0.1:{port}/health",
                concurrency=4,
                duration_seconds=0.5,
                warmup_seconds=0.0,
                target_rps=20.0,
            ),
        )
        report = run_benchmark(cfg)
        # At 20 req/s over 0.5s we expect ~10 requests (well below saturation)
        assert 5 <= report.total_requests <= 15
        assert report.failed_requests == 0
    finally:
        server.shutdown()
        server.server_close()
