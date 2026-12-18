# Owner: P4 | pure load-test statistics (no network)
"""Unit tests for the pure helpers in scripts/load_test.py."""

from __future__ import annotations

import itertools

import pytest

from scripts.load_test import (
    RequestOutcome,
    _markdown,
    _parse_args,
    aggregate_outcomes,
    body_class,
    group_errors,
    percentile,
    schedule_start_times,
)


def test_timeout_option_default_and_markdown_record() -> None:
    assert _parse_args([]).timeout == 15.0
    assert _parse_args(["--timeout", "45"]).timeout == 45.0
    with pytest.raises(SystemExit):
        _parse_args(["--timeout", "0"])

    report: dict[str, object] = {
        "started_at": "2026-01-01T00:00:00+00:00",
        "ended_at": "2026-01-01T00:01:00+00:00",
        "command": "load_test.py --timeout 45",
        "git_commit": "abc1234",
        "client_timeout_seconds": 45.0,
        "target": {"biller_code": "ELECTROCO", "service_code": "ELECTRICITY"},
        "planned_requests": 1,
        "counts": {
            "sent": 1,
            "skipped_due_to_cap": 0,
            "2xx": 1,
            "4xx": 0,
            "5xx": 0,
            "timeouts": 0,
            "errors": 0,
        },
        "success_rate_percent": 100.0,
        "achieved_rate_per_second": 1.0,
        "latency_seconds": {"p50": 0.1, "p95": 0.1, "p99": 0.1, "max": 0.1},
        "error_groups": [],
        "notes": [],
    }
    assert "- Client timeout (s): 45.0" in _markdown(report)


def test_percentiles_use_nearest_rank() -> None:
    assert percentile([], 50) is None
    assert percentile([1, 2, 3, 4, 5], 50) == 3
    assert percentile([1, 2, 3, 4, 5], 95) == 5
    assert percentile([1, 2, 3, 4, 5], 99) == 5
    assert percentile([1, 2, 3, 4, 5], 0) == 1
    assert percentile([1, 2, 3, 4, 5], 100) == 5
    assert percentile([10, 20, 30, 40], 25) == 10
    assert percentile([10, 20, 30, 40], 50) == 20
    assert percentile([10, 20, 30, 40], 75) == 30
    assert percentile([10, 20, 30, 40], 95) == 40
    with pytest.raises(ValueError):
        percentile([1], 101)


def test_schedule_math_is_open_loop() -> None:
    offsets = schedule_start_times(10, 10)
    assert len(offsets) == 100
    assert offsets[0] == pytest.approx(0.0)
    assert offsets[-1] == pytest.approx(9.9)
    assert all(later > earlier for earlier, later in itertools.pairwise(offsets))
    assert schedule_start_times(2.5, 1) == pytest.approx([0.0, 0.4, 0.8])
    assert schedule_start_times(0, 10) == []
    assert schedule_start_times(10, 0) == []


def test_summary_aggregation() -> None:
    outcomes = [
        RequestOutcome(200, "2xx", 0.1),
        RequestOutcome(201, "2xx", 0.3),
        RequestOutcome(422, "4xx", 0.2, '{"detail":"blocked"}'),
        RequestOutcome(500, "5xx", 0.4, "boom"),
        RequestOutcome(None, "timeout", 1.0),
        RequestOutcome(None, "error", 0.5, "oops"),
    ]
    summary = aggregate_outcomes(
        outcomes, skipped_due_to_cap=2, elapsed_seconds=2.0
    )

    assert summary["counts"] == {
        "sent": 6,
        "2xx": 2,
        "4xx": 1,
        "5xx": 1,
        "timeouts": 1,
        "errors": 1,
        "skipped_due_to_cap": 2,
    }
    assert summary["success_rate_percent"] == pytest.approx(33.33)
    assert summary["achieved_rate_per_second"] == pytest.approx(3.0)
    assert summary["latency_seconds"]["p50"] == pytest.approx(0.3)
    assert summary["latency_seconds"]["p95"] == pytest.approx(1.0)
    assert summary["latency_seconds"]["p99"] == pytest.approx(1.0)
    assert summary["latency_seconds"]["max"] == pytest.approx(1.0)

    empty = aggregate_outcomes([], elapsed_seconds=1.0)
    assert empty["success_rate_percent"] == 0.0
    assert empty["latency_seconds"]["max"] is None


def test_body_class_masks_digits_and_validation_errors() -> None:
    assert (
        body_class('{"error":{"code":"rate_limit_exceeded","message":"user 42"}}')
        == "error:rate_limit_exceeded"
    )
    assert (
        body_class('{"detail":[{"type":"missing","loc":["body","x"]}]}')
        == "validation:missing"
    )
    assert body_class(None) == "empty"
    assert body_class("Internal Server Error 500") == "text:Internal Server Error #"


def test_error_grouping_by_status_and_short_body_class() -> None:
    outcomes = [
        RequestOutcome(
            422, "4xx", 0.1, '{"detail":"Velocity limit exceeded for user 123."}'
        ),
        RequestOutcome(
            422, "4xx", 0.1, '{"detail":"Velocity limit exceeded for user 456."}'
        ),
        RequestOutcome(
            500,
            "5xx",
            0.2,
            '{"error":{"code":"internal_error","message":"boom"}}',
        ),
        RequestOutcome(None, "timeout", 1.0),
        RequestOutcome(200, "2xx", 0.1),
    ]
    groups = group_errors(outcomes)

    assert [(group["status"], group["body_class"]) for group in groups] == [
        (422, "detail:Velocity limit exceeded for user #."),
        (500, "error:internal_error"),
        (None, "empty"),
    ]
    assert groups[0]["count"] == 2
    assert "123" in str(groups[0]["sample_body"])
    assert group_errors(outcomes, limit=1)[0]["status"] == 422
