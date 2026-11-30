"""Integration tests for CLI commands and async HTTP load runner."""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from perfguard.cli import main
from perfguard.config import LoadConfig, PerfGuardConfig, ServiceConfig, ThresholdConfig
from perfguard.metrics import load_report, save_report
from perfguard.runner import run_benchmark


class _OkHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        body = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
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

        md_out = tmp_path / "report.md"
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
