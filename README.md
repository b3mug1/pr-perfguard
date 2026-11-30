# PR-PerfGuard

**CLI и GitHub Action для автоматического регрессионного нагрузочного тестирования в Pull Requests.**

PR-PerfGuard поднимает ваш сервис прямо в CI, прогревает его, прогоняет асинхронный нагрузочный сценарий (`RPS`, `p50 / p95 / p99` latency, `error rate`, `peak RSS memory`), сравнивает результаты с baseline-отчётом из `main` и публикует в PR наглядный Markdown-отчёт (sticky comment) со статусом **PASS / FAIL** по заданным порогам.

---

## Пример отчёта в Pull Request

> ## 🛡️ PR-PerfGuard Report — ❌ **REGRESSION DETECTED**
>
> - **Target:** `http://127.0.0.1:8000/api/items`
> - **Load:** `25` concurrent workers × `15.0s` (`18420` requests)
>
> | Metric | Baseline (`main`) | PR | Delta | Threshold | Status |
> | :--- | ---: | ---: | ---: | :--- | :---: |
> | p50 Latency | 12.40 ms | 13.10 ms | +5.65% | `info` | ✅ |
> | p95 Latency | 24.80 ms | 32.50 ms | +31.05% | `<= +15.0%` | ❌ |
> | p99 Latency | 41.20 ms | 48.00 ms | +16.50% | `<= +25.0%` | ✅ |
> | Throughput (RPS) | 1280.00 req/s | 1228.00 req/s | -4.06% | `drop <= 10.0%` | ✅ |
> | Error Rate | 0.00% | 0.00% | +0.00 pp | `<= 1.0%` | ✅ |
> | Peak RSS Memory | 84.50 MB | 88.20 MB | +4.38% | `<= +20.0%` | ✅ |

---

## Установка и быстрый старт

```bash
pip install -e ".[dev]"
```

### 1. Создайте конфиг `perfguard.yml`
```bash
perfguard init
```

### 2. Снимите baseline (например, на ветке `main`)
```bash
perfguard run --config perfguard.yml --out .perfguard/baseline.json
```

### 3. Проверьте изменения в PR
```bash
perfguard check --config perfguard.yml --baseline .perfguard/baseline.json --out .perfguard/current.json
```

Команда вернёт exit code `1`, если хотя бы одна метрика превысила допустимый порог регрессии.

Также можно запускать без `perfguard.yml` — напрямую через флаги:
```bash
perfguard run --url http://127.0.0.1:8000/health --concurrency 20 --duration 10 --out baseline.json
perfguard compare baseline.json current.json
```

---

## Использование как GitHub Action

```yaml
name: Performance Guard
on:
  pull_request:
    branches: [main]

jobs:
  perfguard:
    runs-on: ubuntu-latest
    permissions:
      pull-requests: write
    steps:
      - uses: actions/checkout@v4

      # Загрузите baseline.json из артефакта main (или сохранённого кэша)
      - uses: b3mug1/pr-perfguard@v1
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        with:
          config: perfguard.yml
          baseline: .perfguard/baseline.json
          pr-number: ${{ github.event.pull_request.number }}
```

---

## Разработка и тесты

```bash
pytest -v
```
