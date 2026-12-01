# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] - Unreleased

### Added
- **Benchmark Engine (`perfguard.engine`)**:
  - Request outcome classification (`success`, `http_4xx`, `http_5xx`, `unexpected_status`, `timeout`, `connection_error`) with internally consistent `RequestCounts`.
  - Separate `success_latency` and `all_completed_latency` distributions (failed request latencies are no longer discarded).
  - Explicit `closed_loop` and `open_loop` load generation models with bounded queue backpressure (`max_queue_size`), dropped-request accounting, scheduling-delay tracking, and separate coordinated-omission-corrected latency estimates (`corrected_latency`).
  - Improved process-tree termination (POSIX `SIGTERM` -> `SIGKILL` on process group; Windows `taskkill /T` -> `/F /T` + `wait()`) and thread-safe per-phase `MemorySampler`.
- **Statistical Regression Detection (`perfguard.metrics.statistics`, `perfguard.comparison`)**:
  - Median Absolute Deviation (MAD), modified Z-score outlier detection, deterministic bootstrap confidence intervals, minimum sample requirements, and stability assessment.
  - Three-state verdict (`PASS`, `FAIL`, `INCONCLUSIVE`) with exit code `3` for `INCONCLUSIVE`.
- **Endpoint-Level Metrics**:
  - Per-endpoint metrics keyed by stable `endpoint_id` (`name` or `METHOD url`) and endpoint-level regression detection.
- **Versioned Baseline Schema & Compatibility Validation**:
  - Schema v2 reports with environment/config metadata (`schema_version`, `perfguard_version`, `commit_sha`, `python_version`, `os_name`, `architecture`, `config_hash`, `load_model`).
  - Strict validation against corrupted JSON, unsupported schema versions, missing metrics, and incompatible baseline parameters.
- **CLI & GitHub Actions**:
  - `perfguard validate` and `perfguard version` subcommands, `--load-model`, `--json-out`, and `--on-missing-baseline {fail,skip,inconclusive}`.
  - Hardened `action.yml` using `env:`-bound inputs, input validation, `verdict` / `json-report-path` outputs, and fork-PR `403` graceful handling + rate-limit/5xx retries.
  - Cross-platform CI matrix (`ubuntu-latest` + `windows-latest`, Python 3.11–3.13).

### Changed
- `perfguard check` no longer silently returns `PASS` (`0`) when the baseline file is missing; default `on_missing_baseline` is `fail` (`1`).
- Passing an explicit `--config <path>` that does not exist now raises an error (exit code `2`) instead of silently falling back to defaults.

## [0.2.0] - Initial Public Release
- Async HTTP load runner, YAML config validation, median repeat aggregation, Markdown sticky PR comments, and GitHub Action.
