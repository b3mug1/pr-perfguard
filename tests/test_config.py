"""Unit tests for configuration loading and strict validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from perfguard.config import load_config


def test_load_valid_config_with_expected_statuses(tmp_path: Path) -> None:
    cfg_file = tmp_path / "perfguard.yml"
    cfg_file.write_text(
        """
service:
  startup_timeout_seconds: 15
load:
  url: "http://127.0.0.1:8000/items"
  concurrency: 5
  duration_seconds: 2.0
  warmup_seconds: 0.5
  expected_statuses: [200, 201]
thresholds:
  max_p95_regression_pct: 10.0
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_file)
    assert cfg.service.startup_timeout_seconds == 15
    assert cfg.load.expected_statuses == [200, 201]
    assert cfg.thresholds.max_p95_regression_pct == 10.0


def test_load_config_rejects_unknown_top_level_section(tmp_path: Path) -> None:
    cfg_file = tmp_path / "perfguard.yml"
    cfg_file.write_text("unknown_section:\n  foo: bar\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown top-level section"):
        load_config(cfg_file)


def test_load_config_rejects_unknown_field_in_section(tmp_path: Path) -> None:
    cfg_file = tmp_path / "perfguard.yml"
    cfg_file.write_text(
        """
thresholds:
  max_p95_regression: 15.0
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Unknown key\\(s\\) in 'thresholds'"):
        load_config(cfg_file)


@pytest.mark.parametrize(
    "yaml_body,match",
    [
        ("load:\n  concurrency: 0\n", "load.concurrency"),
        ("load:\n  duration_seconds: -1\n", "load.duration_seconds"),
        ("load:\n  url: 'ftp://example.com'\n", "load.url"),
        ("load:\n  expected_statuses: []\n", "load.expected_statuses"),
        ("load:\n  expected_statuses: [true]\n", "Invalid HTTP status code"),
        ("thresholds:\n  max_error_rate_pct: 120\n", "max_error_rate_pct"),
    ],
)
def test_load_config_validates_bounds(
    tmp_path: Path, yaml_body: str, match: str
) -> None:
    cfg_file = tmp_path / "perfguard.yml"
    cfg_file.write_text(yaml_body, encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        load_config(cfg_file)
