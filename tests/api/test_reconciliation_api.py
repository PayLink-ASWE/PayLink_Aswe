# Owner: P4 | reconciliation admin API tests
"""End-to-end reconciliation admin API tests against real PostgreSQL.

There is no login endpoint in this application, so these tests mint bearer
tokens with ``create_access_token`` -- the same helper ``app/core/security.py``
uses internally -- instead of calling an authentication route. All seeded
people, accounts, and payment references are synthetic test data.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.database import (
    create_engine_from_settings,
    create_session_factory,
    dispose_engine,
)
from app.core.security import create_access_token
from app.main import app

_FIXTURE_PATH = (
    Path(__file__).resolve().parents[2]
    / "scripts"
    / "fixtures"
    / "settlement"
    / "sample_settlement.csv"
)
_SETTLED_AT = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)


@dataclass(frozen=True)
class _Seed:
    admin_id: int
    customer_id: int
    wallet_id: int
    biller_id: int


@dataclass(frozen=True)
class _RowCounts:
    runs: int
    items: int
    audit_rows: int


@asynccontextmanager
async def _seeded_db() -> AsyncIterator[
    tuple[_Seed, async_sessionmaker[AsyncSession]]
]:
    """Provide one DB engine and seed data inside a single event loop."""

    engine = create_engine_from_settings(get_settings())
    session_factory = create_session_factory(engine)
    seed = await _seed(session_factory)
    try:
        yield seed, session_factory
    finally:
        await _cleanup(session_factory, seed)
        await engine.dispose()
        await dispose_engine()


async def _asgi_request(
    method: str,
    path: str,
    *,
    query: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    """Call the real ASGI app directly, in the style of the accounts/wallet API test."""

    raw_headers: list[tuple[bytes, bytes]] = [(b"host", b"testserver")]
    if body:
        raw_headers.append((b"content-length", str(len(body)).encode("latin-1")))
    for name, value in (headers or {}).items():
        raw_headers.append(
            (name.lower().encode("latin-1"), value.encode("latin-1"))
        )

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "root_path": "",
        "query_string": urlencode(query or {}).encode("utf-8"),
        "headers": raw_headers,
        "client": ("testclient", 12345),
        "server": ("testserver", 80),
    }

    request_messages = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive() -> dict[str, Any]:
        if request_messages:
            return request_messages.pop(0)
        return {"type": "http.disconnect"}

    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)

    start = next(message for message in sent if message["type"] == "http.response.start")
    response_headers = {
        name.decode("latin-1").lower(): value.decode("latin-1")
        for name, value in start["headers"]
    }
    response_body = b"".join(
        message.get("body", b"")
        for message in sent
        if message["type"] == "http.response.body"
    )
    return int(start["status"]), response_headers, response_body


def _auth_headers(role: str, user_id: int) -> dict[str, str]:
    token = create_access_token(user_id=user_id, role=role)
    return {"Authorization": f"Bearer {token}"}


def _json(body: bytes) -> dict[str, Any]:
    payload = json.loads(body.decode("utf-8"))
    assert isinstance(payload, dict)
    return payload


def _fixture_text() -> str:
    return _FIXTURE_PATH.read_text(encoding="utf-8")


async def _post_run(
    seed: _Seed,
    csv_text: str,
    *,
    headers: dict[str, str] | None = None,
    file_name: str = "sample_settlement.csv",
    reason: str = "P4 API verification",
) -> tuple[int, dict[str, str], bytes]:
    return await _asgi_request(
        "POST",
        "/admin/reconciliation-runs",
        query={"file_name": file_name, "reason": reason},
        headers={"content-type": "text/csv; charset=utf-8", **(headers or {})},
        body=csv_text.encode("utf-8"),
    )


async def _seed(session_factory: async_sessionmaker[AsyncSession]) -> _Seed:
    suffix = uuid.uuid4().hex[:12]
    async with session_factory() as session, session.begin():
        admin_id = int(
            (
                await session.execute(
                    text(
                        """
                        INSERT INTO users (
                            phone_number, email, password_hash, full_name, role, status
                        )
                        VALUES (
                            :phone, :email, 'test-hash', 'Synthetic Recon Admin',
                            'ADMIN', 'ACTIVE'
                        )
                        RETURNING id
                        """
                    ),
                    {
                        "phone": f"+1000000{suffix}",
                        "email": f"recon-admin-{suffix}@example.invalid",
                    },
                )
            ).scalar_one()
        )
        customer_id = int(
            (
                await session.execute(
                    text(
                        """
                        INSERT INTO users (
                            phone_number, email, password_hash, full_name, role, status
                        )
                        VALUES (
                            :phone, :email, 'test-hash', 'Synthetic Recon Customer',
                            'CUSTOMER', 'ACTIVE'
                        )
                        RETURNING id
                        """
                    ),
                    {
                        "phone": f"+2000000{suffix}",
                        "email": f"recon-customer-{suffix}@example.invalid",
                    },
                )
            ).scalar_one()
        )
        wallet_id = int(
            (
                await session.execute(
                    text(
                        """
                        INSERT INTO wallets (user_id, currency, status)
                        VALUES (:user_id, 'EGP', 'ACTIVE')
                        RETURNING id
                        """
                    ),
                    {"user_id": customer_id},
                )
            ).scalar_one()
        )
        biller_id = int(
            (
                await session.execute(
                    text(
                        """
                        INSERT INTO billers (
                            biller_code, name, category, protocol, status
                        )
                        VALUES (
                            :code, 'Synthetic Utility', 'ELECTRICITY', 'REST_JSON',
                            'ACTIVE'
                        )
                        RETURNING id
                        """
                    ),
                    {"code": f"RECON-{suffix}"},
                )
            ).scalar_one()
        )
        service_id = int(
            (
                await session.execute(
                    text(
                        """
                        INSERT INTO biller_services (
                            biller_id, service_code, service_name, min_amount,
                            max_amount, required_fields_spec, status
                        )
                        VALUES (
                            :biller_id, 'POSTPAID', 'Synthetic Postpaid', 5.00,
                            10000.00, '{}', 'ACTIVE'
                        )
                        RETURNING id
                        """
                    ),
                    {"biller_id": biller_id},
                )
            ).scalar_one()
        )

        payments = [
            ("pay-matched", "BR-001", "100.00", "Completed"),
            ("pay-hc7", "BR-002", "50.00", "FundsHeld"),
            ("pay-refunded", "BR-003", "75.50", "Refunded"),
            ("pay-amount", "BR-004", "190.00", "Completed"),
            ("pay-provider", "PROV-123", "30.00", "Completed"),
            ("pay-extra", "BR-EXTRA", "10.00", "Completed"),
        ]
        for index, (reference, provider_ref, amount, state) in enumerate(payments):
            await session.execute(
                text(
                    """
                    INSERT INTO payments (
                        payment_reference, idempotency_key, wallet_id, biller_id,
                        service_id, biller_reference, customer_account_number,
                        bill_amount, service_fee, agent_commission, total_amount,
                        currency, current_state, retry_count, created_at, updated_at
                    )
                    VALUES (
                        :reference, :idempotency_key, :wallet_id, :biller_id,
                        :service_id, :provider_ref, :account_number,
                        :amount, 0.00, 0.00, :amount,
                        'EGP', :state, 0, :created_at, :created_at
                    )
                    """
                ),
                {
                    "reference": reference,
                    "idempotency_key": f"recon-idem-{suffix}-{index}",
                    "wallet_id": wallet_id,
                    "biller_id": biller_id,
                    "service_id": service_id,
                    "provider_ref": provider_ref,
                    "account_number": f"TESTACCT-{suffix}-{index}",
                    "amount": Decimal(amount),
                    "state": state,
                    "created_at": _SETTLED_AT,
                },
            )

    return _Seed(
        admin_id=admin_id,
        customer_id=customer_id,
        wallet_id=wallet_id,
        biller_id=biller_id,
    )


async def _cleanup(
    session_factory: async_sessionmaker[AsyncSession],
    seed: _Seed,
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            text("DELETE FROM audit_log WHERE actor_id = :admin_id"),
            {"admin_id": seed.admin_id},
        )
        await session.execute(
            text(
                """
                DELETE FROM reconciliation_items
                WHERE run_id IN (
                    SELECT id FROM reconciliation_runs WHERE uploaded_by = :admin_id
                )
                """
            ),
            {"admin_id": seed.admin_id},
        )
        await session.execute(
            text("DELETE FROM reconciliation_runs WHERE uploaded_by = :admin_id"),
            {"admin_id": seed.admin_id},
        )
        await session.execute(
            text(
                """
                DELETE FROM payment_state_history
                WHERE payment_id IN (
                    SELECT id FROM payments WHERE wallet_id = :wallet_id
                )
                """
            ),
            {"wallet_id": seed.wallet_id},
        )
        await session.execute(
            text("DELETE FROM payments WHERE wallet_id = :wallet_id"),
            {"wallet_id": seed.wallet_id},
        )
        await session.execute(
            text("DELETE FROM wallets WHERE user_id = :customer_id"),
            {"customer_id": seed.customer_id},
        )
        await session.execute(
            text("DELETE FROM biller_services WHERE biller_id = :biller_id"),
            {"biller_id": seed.biller_id},
        )
        await session.execute(
            text("DELETE FROM billers WHERE id = :biller_id"),
            {"biller_id": seed.biller_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id IN (:admin_id, :customer_id)"),
            {"admin_id": seed.admin_id, "customer_id": seed.customer_id},
        )


async def _row_counts(
    session_factory: async_sessionmaker[AsyncSession],
    admin_id: int,
) -> _RowCounts:
    async with session_factory() as session:
        runs = int(
            (
                await session.execute(
                    text(
                        "SELECT count(*) FROM reconciliation_runs "
                        "WHERE uploaded_by = :admin_id"
                    ),
                    {"admin_id": admin_id},
                )
            ).scalar_one()
        )
        items = int(
            (
                await session.execute(
                    text(
                        """
                        SELECT count(*) FROM reconciliation_items AS i
                        JOIN reconciliation_runs AS r ON r.id = i.run_id
                        WHERE r.uploaded_by = :admin_id
                        """
                    ),
                    {"admin_id": admin_id},
                )
            ).scalar_one()
        )
        audit_rows = int(
            (
                await session.execute(
                    text(
                        """
                        SELECT count(*) FROM audit_log
                        WHERE actor_id = :admin_id
                          AND action = 'reconciliation.run'
                        """
                    ),
                    {"admin_id": admin_id},
                )
            ).scalar_one()
        )
    return _RowCounts(runs=runs, items=items, audit_rows=audit_rows)


async def _run_audit_count(
    session_factory: async_sessionmaker[AsyncSession],
    run_id: int,
) -> int:
    async with session_factory() as session:
        return int(
            (
                await session.execute(
                    text(
                        """
                        SELECT count(*) FROM audit_log
                        WHERE entity_name = 'reconciliation_run'
                          AND entity_id = :run_id
                        """
                    ),
                    {"run_id": str(run_id)},
                )
            ).scalar_one()
        )


def test_reconciliation_routes_are_mounted() -> None:
    paths = app.openapi()["paths"]

    assert "post" in paths["/admin/reconciliation-runs"]
    assert "get" in paths["/admin/reconciliation-runs/{run_id}/report"]


def test_create_run_without_token_returns_401() -> None:
    async def _run() -> None:
        async with _seeded_db() as (seed, _):
            status_code, _, body = await _post_run(
                seed,
                _fixture_text(),
                headers={},
            )

            assert status_code == 401
            assert _json(body)["error"]["code"] == "authentication_failed"

    asyncio.run(_run())


def test_create_run_with_customer_token_returns_403() -> None:
    async def _run() -> None:
        async with _seeded_db() as (seed, _):
            status_code, _, body = await _post_run(
                seed,
                _fixture_text(),
                headers=_auth_headers("CUSTOMER", seed.customer_id),
            )

            assert status_code == 403
            assert _json(body)["error"]["code"] == "forbidden"

    asyncio.run(_run())


def test_admin_run_stores_items_without_changing_payment_states() -> None:
    async def _run() -> None:
        async with _seeded_db() as (seed, session_factory):
            status_code, _, body = await _post_run(
                seed,
                _fixture_text(),
                headers=_auth_headers("ADMIN", seed.admin_id),
            )

            assert status_code == 201
            response = _json(body)
            run_id = int(response["run_id"])
            assert response["period"] == {
                "start": "2026-01-10T10:00:00Z",
                "end": "2026-01-10T16:00:00Z",
            }
            assert response["counts"] == {
                "MATCHED": 3,
                "MISSING_AT_BILLER": 1,
                "MISSING_AT_PAYLINK": 1,
                "AMOUNT_MISMATCH": 1,
                "STATUS_MISMATCH": 2,
            }
            assert response["row_error_count"] == 4

            async with session_factory() as session:
                item_count = int(
                    (
                        await session.execute(
                            text(
                                "SELECT count(*) FROM reconciliation_items "
                                "WHERE run_id = :run_id"
                            ),
                            {"run_id": run_id},
                        )
                    ).scalar_one()
                )
                review_statuses = list(
                    (
                        await session.execute(
                            text(
                                "SELECT review_status FROM reconciliation_items "
                                "WHERE run_id = :run_id"
                            ),
                            {"run_id": run_id},
                        )
                    ).scalars().all()
                )
                payment_states = list(
                    (
                        await session.execute(
                            text(
                                """
                                SELECT current_state FROM payments
                                WHERE wallet_id = :wallet_id
                                ORDER BY payment_reference
                                """
                            ),
                            {"wallet_id": seed.wallet_id},
                        )
                    ).scalars().all()
                )

            assert item_count == 8
            assert set(review_statuses) == {"OPEN"}
            assert payment_states == [
                "Completed",
                "Completed",
                "FundsHeld",
                "Completed",
                "Completed",
                "Refunded",
            ]

    asyncio.run(_run())


def test_bad_header_returns_400_and_creates_no_rows() -> None:
    async def _run() -> None:
        async with _seeded_db() as (seed, session_factory):
            before = await _row_counts(session_factory, seed.admin_id)

            status_code, _, body = await _post_run(
                seed,
                "amount,status\n10.00,SUCCESS\n",
                headers=_auth_headers("ADMIN", seed.admin_id),
            )

            assert status_code == 400
            error_body = _json(body)
            message = error_body.get("detail") or error_body["error"]["message"]
            assert "Invalid settlement file" in message
            after = await _row_counts(session_factory, seed.admin_id)
            assert after == before

    asyncio.run(_run())


def test_report_json_csv_and_unknown_run() -> None:
    async def _run() -> None:
        async with _seeded_db() as (seed, _):
            status_code, _, body = await _post_run(
                seed,
                _fixture_text(),
                headers=_auth_headers("ADMIN", seed.admin_id),
            )
            assert status_code == 201
            run_id = int(_json(body)["run_id"])

            status_code, headers, body = await _asgi_request(
                "GET",
                f"/admin/reconciliation-runs/{run_id}/report",
                query={"format": "json"},
                headers=_auth_headers("ADMIN", seed.admin_id),
            )
            assert status_code == 200
            assert headers["content-type"].startswith("application/json")
            report = _json(body)
            assert report["run_id"] == run_id
            assert report["file_name"] == "sample_settlement.csv"
            assert report["error_count"] == 4
            assert report["counts"]["MATCHED"] == 3
            assert len(report["items"]) == 8
            assert len(report["row_errors"]) == 4

            status_code, headers, body = await _asgi_request(
                "GET",
                f"/admin/reconciliation-runs/{run_id}/report",
                query={"format": "csv"},
                headers=_auth_headers("ADMIN", seed.admin_id),
            )
            assert status_code == 200
            assert headers["content-type"].startswith("text/csv")
            csv_lines = body.decode("utf-8").splitlines()
            assert csv_lines[0] == (
                "category,payment_ref,settlement_amount,paylink_amount,"
                "settlement_status,paylink_state,note"
            )
            assert len(csv_lines) == 9

            status_code, _, body = await _asgi_request(
                "GET",
                "/admin/reconciliation-runs/999999999/report",
                headers=_auth_headers("ADMIN", seed.admin_id),
            )
            assert status_code == 404
            assert "not found" in body.decode("utf-8").lower()

    asyncio.run(_run())


def test_each_successful_run_records_exactly_one_audit_row() -> None:
    async def _run() -> None:
        async with _seeded_db() as (seed, session_factory):
            before = await _row_counts(session_factory, seed.admin_id)
            run_ids: list[int] = []

            for index in range(2):
                status_code, _, body = await _post_run(
                    seed,
                    _fixture_text(),
                    headers=_auth_headers("ADMIN", seed.admin_id),
                    file_name=f"sample_settlement_{index}.csv",
                    reason=f"Audit verification {index}",
                )
                assert status_code == 201
                run_ids.append(int(_json(body)["run_id"]))

            after = await _row_counts(session_factory, seed.admin_id)
            assert after.runs == before.runs + 2
            assert after.items == before.items + 16
            assert after.audit_rows == before.audit_rows + 2
            for run_id in run_ids:
                assert await _run_audit_count(session_factory, run_id) == 1

    asyncio.run(_run())
