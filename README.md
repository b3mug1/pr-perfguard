# PR-PerfGuard

**Lightweight Python CLI and GitHub Action for automated HTTP performance regression testing in Pull Requests.**

PR-PerfGuard starts your Python backend service (or targets an already running URL), warms it up, runs an async HTTP benchmark (`closed_loop` or `open_loop`), classifies all request outcomes, compares service-level and endpoint-level metrics against a `main` baseline using robust statistics, and posts/updates a sticky Markdown report in your Pull Request.

---

## Installation

```bash
pip install pr-perfguard
```

For local development:

```bash
pip install -e ".[dev]"
```

Requires **Python 3.11+**.

---

## Quick Start

```bash
# 1. Create starter perfguard.yml
perfguard init

# 2. Validate configuration
perfguard validate --config perfguard.yml

# 3. Capture a baseline report (e.g. on main)
perfguard run --config perfguard.yml --out .perfguard/baseline.json

# 4. Run PR regression check against baseline
perfguard check --config perfguard.yml --baseline .perfguard/baseline.json --out .perfguard/current.json
```

You can also run ad-hoc benchmarks without a config file:

```bash
perfguard run --url http://127.0.0.1:8000/health --concurrency 20 --duration 10 --repeats 3 --out baseline.json
perfguard compare baseline.json current.json
```

---

## CLI Reference & Exit Codes

| Command | Description |
| :--- | :--- |
| `perfguard init` | Generate a starter `perfguard.yml` (`--path`, `--force`) |
| `perfguard validate` | Strictly validate `perfguard.yml` schema and bounds |
| `perfguard run` | Execute benchmark and save JSON report (`-o` / `--out`) |
| `perfguard compare` | Compare two saved JSON reports (`--markdown-out`, `--json-out`, `--pr-number`) |
| `perfguard check` | Run benchmark and compare against `--baseline` (`--on-missing-baseline`) |
| `perfguard version` | Print version (`--json` for machine-readable output) |

### Exit Codes

| Code | Verdict / Meaning |
| :---: | :--- |
| `0` | **PASS** (or `on_missing_baseline: skip`, or `init`/`run`/`validate`/`version` succeeded) |
| `1` | **FAIL** — Regression exceeded threshold(s), or baseline missing with `on_missing_baseline: fail` |
| `2` | **ERROR** — Invalid config, missing explicit `--config`, incompatible baseline, corrupted JSON, or runtime error |
| `3` | **INCONCLUSIVE** — Insufficient samples, unstable measurements, or baseline missing with `on_missing_baseline: inconclusive` |

---

## Load Generation Models

PR-PerfGuard supports two explicit load models (`load.load_model` or `--load-model`):

- **`closed_loop`** (default when `target_rps` is not set):
  `concurrency` workers issue the next request immediately after the previous request completes. Best for measuring maximum throughput and saturation latency.
- **`open_loop`** (default when `target_rps` is set):
  A dedicated scheduler emits request slots at a fixed `target_rps` arrival rate into a bounded queue (`load.max_queue_size`, default `max(concurrency * 4, 64)`) served by `concurrency` workers.
  - Server slowdowns do **not** silently reduce the intended arrival rate.
  - When the bounded queue fills (backpressure), excess scheduled requests are dropped and counted (`dropped_requests`).
  - Scheduling delay (`actual_start - scheduled_at`) is tracked separately from actual HTTP response latency, and **coordinated-omission-corrected latency** (`actual_latency + scheduling_delay`) is reported separately (`corrected_latency`) without ever replacing directly measured latency.

---

## Request Classification & Endpoint Metrics

Every request attempt is classified into one of:
- `success` (matches `expected_statuses`, default `200..399`)
- `http_4xx`
- `http_5xx`
- `unexpected_status`
- `timeout`
- `connection_error`

Failed request latencies are **never** silently discarded: `success_latency` and `all_completed_latency` distributions are maintained separately.

When `load.endpoints` is configured, each endpoint is tracked by its stable `endpoint_id` (`name` if provided, otherwise `METHOD url`). Regression thresholds are evaluated at **both** the aggregate service level and each individual endpoint so fast endpoints cannot hide slow ones.

---

## Statistical Methodology

1. **Median Aggregation**: Across `load.repeats` runs, PR-PerfGuard aggregates metrics using the median.
2. **MAD & Outlier Detection**: Variability is measured with normalized Median Absolute Deviation (`1.4826 * MAD / median * 100%`). Outliers across repeats are detected using Iglewicz & Hoaglin's modified Z-score (`|M_i| > outlier_mad_threshold`, default `3.5`).
3. **Bootstrap Confidence Intervals**: When `>= 2` repeat samples are available, a deterministic bootstrap CI (`confidence_level`, default `0.95`; `bootstrap_iterations`, default `1000`) is computed for the percentage change in medians. If a point estimate exceeds a threshold across `>= 3` repeats but the CI includes `0%`, the verdict is **`INCONCLUSIVE`** rather than a false `FAIL`.
4. **Minimum Samples & Stability**: If request count `< min_request_samples` (default `30`), repeat count `< min_repeats`, or repeat MAD-CV `> max_cv_mad_pct` (default `50%`), the comparison returns **`INCONCLUSIVE`**.

---

## Configuration Reference (`perfguard.yml`)

- `service`: `command`, `healthcheck_url`, `startup_timeout_seconds` (`30`), `cwd`.
- `load`: `url`, `method`, `headers`, `body`, `concurrency` (`10`), `duration_seconds` (`10`), `warmup_seconds` (`2`), `request_timeout_seconds` (`10`), `expected_statuses`, `repeats` (`1`), `target_rps`, `load_model` (`closed_loop` | `open_loop`), `max_queue_size`, `follow_redirects` (`false`), `endpoints`.
- `thresholds`: `max_p95_regression_pct` (`15.0`), `max_p99_regression_pct` (`25.0`), `max_rps_drop_pct` (`10.0`), `max_error_rate_pct` (`1.0`), `max_memory_growth_pct` (`20.0`), `min_p95_delta_ms` (`0.0`), `min_p99_delta_ms` (`0.0`), `confidence_level` (`0.95`), `bootstrap_iterations` (`1000`), `min_request_samples` (`30`), `min_repeats` (`1`), `max_cv_mad_pct` (`50.0`), `outlier_mad_threshold` (`3.5`), `on_missing_baseline` (`fail` | `skip` | `inconclusive`).

`${VAR_NAME}` environment variable expansion is supported in target `url`, `headers`, `body`, and `service` fields. Values from sensitive headers/variables are redacted from error messages.

---

## GitHub Actions Integration

```yaml
name: Performance Guard
on:
  push:
    branches: [main]
  pull_request:
    branches: [main]

jobs:
  baseline:
    if: github.event_name == 'push'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install pr-perfguard
      - run: perfguard run --config perfguard.yml --out .perfguard/baseline.json
      - uses: actions/cache/save@v4
        with:
          path: .perfguard/baseline.json
          key: perfguard-baseline-${{ github.sha }}

  perfguard:
    if: github.event_name == 'pull_request'
    runs-on: ubuntu-latest
    permissions:
      pull-requests: write
    steps:
      - uses: actions/checkout@v4
      - uses: actions/cache/restore@v4
        with:
          path: .perfguard/baseline.json
          key: perfguard-baseline-${{ github.event.pull_request.base.sha }}
          restore-keys: perfguard-baseline-
      - id: guard
        uses: b3mug1/pr-perfguard@v1
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        with:
          config: perfguard.yml
          baseline: .perfguard/baseline.json
          on-missing-baseline: fail
          pr-number: ${{ github.event.pull_request.number }}
```

### Action Outputs
- `passed`: `'true'` or `'false'`
- `verdict`: `'pass'`, `'fail'`, `'inconclusive'`, or `'error'`
- `report-path`: Path to the generated Markdown report (empty if not created)
- `json-report-path`: Path to the generated comparison JSON (empty if not created)

### Fork PRs & Permissions
On fork Pull Requests, `GITHUB_TOKEN` is read-only. PR-PerfGuard catches `403` permission errors when posting/updating sticky comments and logs a warning instead of failing the benchmark check.

---

## Benchmark Limitations

- Single-node async HTTP client (`httpx`); not intended as a distributed load generator.
- Shared CI runners (GitHub-hosted) have inherent CPU/network jitter; use `repeats >= 3` and `min_p95_delta_ms` / `min_p99_delta_ms` for reliable signal.
- `open_loop` scheduling accuracy at very high RPS (>2,000 req/s) is bounded by Python `asyncio` event-loop timer resolution.

---

## Development

```bash
ruff check src tests
pytest -v
```
