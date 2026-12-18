# Owner: P4 | open-loop HTTP load test
"""Open-loop HTTP load test for the PayLink public API.

The script registers synthetic customers, verifies them, tops up their wallets,
then starts payment requests at fixed intervals independently of response times.
It uses httpx only and writes JSON + Markdown evidence under docs/evidence.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.core.security import create_access_token
from app.modules.catalog.seed import SqlAlchemyCatalogSeedStore, seed_default_catalog

_DEFAULT_BASE_URL = "http://localhost:8000"
_DEFAULT_OUTPUT_DIR = "docs/evidence"
_BILL_AMOUNT = "5.00"
_TOP_UP_AMOUNT = "100000.00"
_TOKEN_SOURCE = (
    "Tokens were minted locally with app.core.security.create_access_token "
    "because the public API has no login endpoint; the secret is read from "
    "JWT_SECRET_KEY (or SECRET_KEY) in the environment, never hardcoded."
)
_DIGIT_RE = re.compile(r"\d+")

_EXTRA_FIELDS: dict[str, tuple[str, str]] = {
    "ELECTROCO": ("meter_number", "12345678"),
    "AQUACO": ("water_account_number", "87654321"),
    "TOPUPNET": ("mobile_number", "01012345678"),
}


@dataclass(frozen=True, slots=True)
class RequestOutcome:
    """Result of one payment attempt, grouped later by status and body class."""

    status_code: int | None
    category: str
    latency_seconds: float
    body: str | None = None


def percentile(values: Sequence[float], rank: float) -> float | None:
    """Return the nearest-rank percentile of ``values`` (rank in 0..100)."""
    if not values:
        return None
    if not 0 <= rank <= 100:
        raise ValueError("percentile rank must be between 0 and 100")
    ordered = sorted(values)
    index = math.ceil(rank / 100 * len(ordered))
    index = min(max(index, 1), len(ordered))
    return ordered[index - 1]


def schedule_start_times(rate: float, duration: float) -> list[float]:
    """Return fixed request start offsets for an open-loop run.

    Starts are ``0, 1/R, 2/R, ...`` while strictly before ``duration``. Response
    times never shift later starts, which avoids coordinated omission.
    """
    if rate <= 0 or duration <= 0:
        return []
    count = math.ceil(rate * duration)
    return [index / rate for index in range(count) if index / rate < duration]


def _shorten_body(text: str, limit: int = 80) -> str:
    cleaned = " ".join(text.split())
    cleaned = _DIGIT_RE.sub("#", cleaned)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3] + "..."


def body_class(body: str | None) -> str:
    """Return a short stable class for an error body, with digits masked."""
    if not body or not body.strip():
        return "empty"
    text = body.strip()
    try:
        payload = json.loads(text)
    except ValueError:
        return f"text:{_shorten_body(text)}"
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and error.get("code"):
            return f"error:{_shorten_body(str(error['code']))}"
        detail = payload.get("detail")
        if isinstance(detail, str):
            return f"detail:{_shorten_body(detail)}"
        if isinstance(detail, list):
            types = sorted(
                {
                    str(item.get("type"))
                    for item in detail
                    if isinstance(item, dict) and item.get("type")
                }
            )
            if types:
                return "validation:" + ",".join(types[:3])
    return f"json:{_shorten_body(text)}"


def aggregate_outcomes(
    outcomes: Sequence[RequestOutcome],
    *,
    skipped_due_to_cap: int = 0,
    elapsed_seconds: float = 0.0,
) -> dict[str, Any]:
    """Pure aggregation of request outcomes into the reported counters."""
    latencies = [outcome.latency_seconds for outcome in outcomes]
    sent = len(outcomes)
    counts = {
        "sent": sent,
        "2xx": sum(o.category == "2xx" for o in outcomes),
        "4xx": sum(o.category == "4xx" for o in outcomes),
        "5xx": sum(o.category == "5xx" for o in outcomes),
        "timeouts": sum(o.category == "timeout" for o in outcomes),
        "errors": sum(o.category == "error" for o in outcomes),
        "skipped_due_to_cap": skipped_due_to_cap,
    }
    success_rate = round(100 * counts["2xx"] / sent, 2) if sent else 0.0
    achieved_rate = round(sent / elapsed_seconds, 2) if elapsed_seconds > 0 else 0.0
    return {
        "counts": counts,
        "success_rate_percent": success_rate,
        "achieved_rate_per_second": achieved_rate,
        "latency_seconds": {
            "p50": percentile(latencies, 50),
            "p95": percentile(latencies, 95),
            "p99": percentile(latencies, 99),
            "max": max(latencies) if latencies else None,
        },
    }


def group_errors(
    outcomes: Sequence[RequestOutcome], *, limit: int = 5
) -> list[dict[str, Any]]:
    """Group every non-2xx outcome by status code plus short body class."""
    groups: dict[tuple[int | None, str], dict[str, Any]] = {}
    for outcome in outcomes:
        if outcome.category == "2xx":
            continue
        key = (outcome.status_code, body_class(outcome.body))
        entry = groups.setdefault(
            key,
            {
                "status": outcome.status_code,
                "body_class": key[1],
                "count": 0,
                "sample_body": outcome.body,
            },
        )
        entry["count"] += 1
    return sorted(
        groups.values(), key=lambda item: (-item["count"], str(item["status"]))
    )[:limit]


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _git_commit() -> str | None:
    root = Path(__file__).resolve().parent.parent
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


async def _ensure_catalog_seed() -> dict[str, Any]:
    """Ensure default billers, services, and fee rules exist.

    There is no public fee-rule API, so the repository's idempotent seeder is
    used here. Account and wallet setup below still uses the public HTTP API.
    """
    engine = create_engine_from_settings(get_settings())
    try:
        session_factory = create_session_factory(engine)
        async with session_factory() as session, session.begin():
            outcome = await seed_default_catalog(
                SqlAlchemyCatalogSeedStore(session)
            )
    finally:
        await engine.dispose()
    return {
        "created_billers": outcome.created_billers,
        "existing_billers": outcome.existing_billers,
        "created_services": outcome.created_services,
        "existing_services": outcome.existing_services,
        "created_fee_rules": outcome.created_fee_rules,
        "existing_fee_rules": outcome.existing_fee_rules,
        "notes": outcome.notes,
    }


async def _pick_target(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.get("/api/v1/billers")
    response.raise_for_status()
    billers = response.json()
    preferred = {"ELECTROCO": "POSTPAID_ELECTRICITY"}
    for entry in billers:
        biller = entry.get("biller") or {}
        code = str(biller.get("biller_code") or "").upper()
        if biller.get("status") != "ACTIVE" or code not in _EXTRA_FIELDS:
            continue
        for service in entry.get("services") or []:
            if service.get("status") != "ACTIVE":
                continue
            if code in preferred and service.get("service_code") != preferred[code]:
                continue
            field_key, value = _EXTRA_FIELDS[code]
            return {
                "biller_code": code,
                "service_code": str(service["service_code"]),
                "category": str(biller.get("category") or ""),
                "customer_account_number": value,
                "extra_fields": {field_key: value},
            }
    raise RuntimeError("No active mock-backed catalog service is available.")


async def _register_users(
    client: httpx.AsyncClient, *, users: int, run_id: str, phone_tag: int
) -> tuple[list[str], list[int]]:
    tokens: list[str] = []
    user_ids: list[int] = []
    for index in range(users):
        user_id = 0
        try:
            registration = await client.post(
                "/accounts/register",
                json={
                    "full_name": f"Load Test User {index}",
                    "phone_number": f"010{(phone_tag + index) % 100_000_000:08d}",
                    "email": f"loadtest+{run_id}+{index}@example.invalid",
                    "password": f"LoadTest!{run_id}",
                },
            )
            registration.raise_for_status()
            user_id = int(registration.json()["user_id"])

            token = create_access_token(user_id, "CUSTOMER")
            verification = await client.post(
                f"/accounts/{user_id}/verify",
                headers=_auth_headers(token),
                json={"national_id": f"{phone_tag:08d}{index:06d}"},
            )
            verification.raise_for_status()

            top_up = await client.post(
                "/wallet/topups",
                headers=_auth_headers(token),
                json={
                    "amount": _TOP_UP_AMOUNT,
                    "reference_id": f"lt-{run_id}-topup-{index}",
                    "source": "SIMULATED_CARD",
                    "description": "Synthetic load-test wallet funding",
                },
            )
            top_up.raise_for_status()
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(
                f"Public-API setup failed for load-test user {index}: {exc}"
            ) from exc
        tokens.append(token)
        user_ids.append(user_id)
    return tokens, user_ids


async def _send_payment(
    client: httpx.AsyncClient,
    *,
    index: int,
    token: str,
    target: dict[str, Any],
    run_id: str,
) -> RequestOutcome:
    payload = {
        "biller_code": target["biller_code"],
        "service_code": target["service_code"],
        "customer_account_number": target["customer_account_number"],
        "bill_amount": _BILL_AMOUNT,
        "extra_fields": target["extra_fields"],
    }
    headers = {
        **_auth_headers(token),
        "Idempotency-Key": f"lt-{run_id}-{index:06d}",
    }
    started = time.perf_counter()
    try:
        response = await client.post("/api/v1/payments", json=payload, headers=headers)
        latency = time.perf_counter() - started
        status = response.status_code
        if 200 <= status < 300:
            category = "2xx"
        elif 400 <= status < 500:
            category = "4xx"
        elif status >= 500:
            category = "5xx"
        else:
            category = "error"
        body = response.text[:2000] or None
        return RequestOutcome(status, category, latency, None if category == "2xx" else body)
    except httpx.TimeoutException:
        return RequestOutcome(None, "timeout", time.perf_counter() - started, None)
    except Exception as exc:  # noqa: BLE001 - load test must never hide failures
        detail = f"{type(exc).__name__}: {exc}"
        return RequestOutcome(
            None, "error", time.perf_counter() - started, detail[:2000]
        )


def _markdown(report: dict[str, Any]) -> str:
    lines = [
        "# PayLink open-loop load test",
        "",
        f"- Started: `{report['started_at']}`",
        f"- Ended: `{report['ended_at']}`",
        f"- Command: `{report['command']}`",
        f"- Git commit: `{report['git_commit'] or 'unavailable'}`",
        f"- Client timeout (s): {report['client_timeout_seconds']}",
        (
            f"- Target: `{report['target']['biller_code']}/"
            f"{report['target']['service_code']}` (mock-backed)"
        ),
        f"- Authentication: {_TOKEN_SOURCE}",
        "- Catalog/fee setup: idempotent repository seeder (no public fee-rule API).",
        "",
        "## Summary",
        "",
        f"- Scheduled starts: {report['planned_requests']}",
        f"- Sent: {report['counts']['sent']}",
        f"- Skipped (in-flight cap): {report['counts']['skipped_due_to_cap']}",
        f"- 2xx: {report['counts']['2xx']}",
        f"- 4xx: {report['counts']['4xx']}",
        f"- 5xx: {report['counts']['5xx']}",
        f"- Timeouts: {report['counts']['timeouts']}",
        f"- Errors: {report['counts']['errors']}",
        f"- Success rate: {report['success_rate_percent']:.2f}%",
        f"- Achieved rate: {report['achieved_rate_per_second']:.2f} req/s",
        (
            "- Latency (s): "
            f"p50={report['latency_seconds']['p50']} "
            f"p95={report['latency_seconds']['p95']} "
            f"p99={report['latency_seconds']['p99']} "
            f"max={report['latency_seconds']['max']}"
        ),
        "",
        "## Distinct error bodies (first few)",
        "",
    ]
    groups = report["error_groups"]
    if groups:
        for group in groups:
            lines.append(
                f"- status={group['status']} class=`{group['body_class']}` "
                f"count={group['count']} body=`{group['sample_body']}`"
            )
    else:
        lines.append("- No non-2xx responses observed.")
    lines.extend(["", "## Notes", ""])
    for note in report["notes"]:
        lines.append(f"- {note}")
    return "\n".join(lines) + "\n"


def _write_outputs(
    output_dir: Path, run_id: str, report: dict[str, Any]
) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"load-test-{run_id}.json"
    markdown_path = output_dir / f"load-test-{run_id}.md"
    json_path.write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )
    markdown_path.write_text(_markdown(report), encoding="utf-8")
    return json_path, markdown_path


async def run(args: argparse.Namespace) -> dict[str, Any]:
    rate = args.rate
    duration = args.duration
    max_in_flight = args.max_in_flight or max(1, int(rate))
    started_at = datetime.now(UTC)
    run_id = started_at.strftime("%Y%m%dT%H%M%S%fZ")
    phone_tag = int(started_at.timestamp()) % 100_000_000

    seed_info = await _ensure_catalog_seed()
    async with httpx.AsyncClient(
        base_url=args.base_url, timeout=httpx.Timeout(args.timeout)
    ) as client:
        target = await _pick_target(client)
        tokens, user_ids = await _register_users(
            client, users=args.users, run_id=run_id, phone_tag=phone_tag
        )

        offsets = schedule_start_times(rate, duration)
        loop = asyncio.get_running_loop()
        zero_time = loop.time()
        load_started = time.perf_counter()
        pending: set[asyncio.Task[RequestOutcome]] = set()
        all_tasks: list[asyncio.Task[RequestOutcome]] = []
        skipped = 0
        for index, offset in enumerate(offsets):
            delay = zero_time + offset - loop.time()
            if delay > 0:
                await asyncio.sleep(delay)
            if len(pending) >= max_in_flight:
                skipped += 1
                continue
            task = asyncio.create_task(
                _send_payment(
                    client,
                    index=index,
                    token=tokens[index % len(tokens)],
                    target=target,
                    run_id=run_id,
                )
            )
            all_tasks.append(task)
            pending.add(task)
            task.add_done_callback(pending.discard)
        if pending:
            await asyncio.gather(*pending)
        load_elapsed = max(time.perf_counter() - load_started, 1e-9)
        outcomes = [task.result() for task in all_tasks]

    ended_at = datetime.now(UTC)
    summary = aggregate_outcomes(
        outcomes, skipped_due_to_cap=skipped, elapsed_seconds=load_elapsed
    )
    groups = group_errors(outcomes)
    notes = [
        _TOKEN_SOURCE,
        (
            "Catalog and fee rows were ensured with the idempotent seeder because "
            "the public API exposes no fee-rule endpoint; user registration, KYC "
            "verification, and wallet top-ups used public HTTP endpoints only."
        ),
    ]
    if summary["counts"]["5xx"]:
        notes.append(
            f"Observed {summary['counts']['5xx']} HTTP 5xx responses. Known issue: "
            "POST /api/v1/payments can raise sqlalchemy MissingGreenlet in "
            "SqlAlchemyPaymentRepository.save_updates() on real Postgres; this "
            "script does not modify payments."
        )
    if any("MissingGreenlet" in (o.body or "") for o in outcomes):
        notes.append("MissingGreenlet text appeared in at least one response body.")
    else:
        notes.append(
            "MissingGreenlet text was not visible in response bodies in this run."
        )
    if summary["counts"]["4xx"]:
        notes.append(
            "4xx responses include application fraud/limit checks; defaults allow "
            "5 payments per customer per 60 seconds and block violators for 10 minutes."
        )

    report: dict[str, Any] = {
        "schema_version": 1,
        "command": shlex.join(sys.argv),
        "git_commit": _git_commit(),
        "started_at": started_at.isoformat(),
        "ended_at": ended_at.isoformat(),
        "base_url": args.base_url,
        "rate_per_second": rate,
        "duration_seconds": duration,
        "client_timeout_seconds": args.timeout,
        "load_window_seconds": round(load_elapsed, 4),
        "users": args.users,
        "max_in_flight": max_in_flight,
        "registered_user_ids": user_ids,
        "token_source": _TOKEN_SOURCE,
        "catalog_seed": seed_info,
        "target": target,
        "bill_amount": _BILL_AMOUNT,
        "planned_requests": len(offsets),
        **summary,
        "error_groups": groups,
        "notes": notes,
    }
    json_path, markdown_path = _write_outputs(
        Path(args.output_dir), run_id, report
    )

    counts = summary["counts"]
    print(f"scheduled={len(offsets)} sent={counts['sent']} "
          f"skipped_due_to_cap={counts['skipped_due_to_cap']}")
    print(f"2xx={counts['2xx']} 4xx={counts['4xx']} 5xx={counts['5xx']} "
          f"timeouts={counts['timeouts']} errors={counts['errors']}")
    print(f"success_rate={summary['success_rate_percent']:.2f}% "
          f"achieved_rate={summary['achieved_rate_per_second']:.2f} req/s")
    print(f"latency_seconds p50={summary['latency_seconds']['p50']} "
          f"p95={summary['latency_seconds']['p95']} "
          f"p99={summary['latency_seconds']['p99']} "
          f"max={summary['latency_seconds']['max']}")
    if summary["success_rate_percent"] < 100:
        print("WARNING: success rate below 100%; distinct error bodies:")
        for group in groups:
            print(f"  status={group['status']} class={group['body_class']} "
                  f"n={group['count']} body={group['sample_body']}")
    print(f"wrote {json_path}")
    print(f"wrote {markdown_path}")
    return report


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=_DEFAULT_BASE_URL)
    parser.add_argument("--rate", type=float, default=100)
    parser.add_argument("--duration", type=float, default=60)
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--max-in-flight", type=int, default=None)
    parser.add_argument("--output-dir", default=_DEFAULT_OUTPUT_DIR)
    args = parser.parse_args(argv)
    if args.rate <= 0 or args.duration <= 0 or args.users <= 0:
        parser.error("--rate, --duration and --users must be positive")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.max_in_flight is not None and args.max_in_flight <= 0:
        parser.error("--max-in-flight must be positive")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    asyncio.run(run(_parse_args(argv)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
