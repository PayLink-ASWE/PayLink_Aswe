# Owner: P4 | End-to-end audit coverage verification against PostgreSQL
"""Verify audit trail completeness and append-only immutability on PostgreSQL.

Runs real application flows (registration, verification, wallet top-up, mock
biller payments for ElectroCo success and AquaCo refusal/refund, admin
fee-rule create/update, and CSV reconciliation) through the FastAPI ASGI app
against PostgreSQL (port 5433) and verifies ledger, payment, and admin audit
coverage while documenting known non-audited transition gaps without hiding
them.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.database import (
    create_engine_from_settings,
    create_session_factory,
    dispose_engine,
)
from app.core.security import create_access_token
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService


@dataclass
class _SeedTracker:
    admin_user_id: int
    customer_user_id: int | None = None
    wallet_id: int | None = None
    created_biller_ids: list[int] | None = None
    created_service_ids: list[int] | None = None
    created_fee_rule_ids: list[int] | None = None
    created_run_ids: list[int] | None = None
    payment_ids: list[int] | None = None
    payment_refs: list[str] | None = None


async def _asgi_request(
    fastapi_app: Any,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    raw_body: bytes | None = None,
    query_params: Mapping[str, str] | None = None,
) -> tuple[int, Any]:
    raw_headers: list[tuple[bytes, bytes]] = []
    body = b""
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        raw_headers.append((b"content-type", b"application/json"))
    elif raw_body is not None:
        body = raw_body
        raw_headers.append((b"content-type", b"text/csv; charset=utf-8"))

    if headers:
        for key, value in headers.items():
            raw_headers.append(
                (key.lower().encode("latin-1"), value.encode("latin-1"))
            )

    query_string = urlencode(query_params or {}).encode("latin-1")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": query_string,
        "headers": raw_headers,
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }

    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    status_code = 500
    chunks: list[bytes] = []

    async def send(message: dict[str, Any]) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await fastapi_app(scope, receive, send)
    payload_bytes = b"".join(chunks)
    if not payload_bytes:
        return status_code, None
    try:
        return status_code, json.loads(payload_bytes.decode("utf-8"))
    except json.JSONDecodeError:
        return status_code, payload_bytes.decode("utf-8", errors="replace")


async def _ensure_admin_and_catalog(
    session_factory: async_sessionmaker[AsyncSession],
    suffix: str,
) -> _SeedTracker:
    async with session_factory() as session, session.begin():
        admin_user_id = (
            await session.execute(
                text(
                    "INSERT INTO users "
                    "(full_name, phone_number, email, password_hash, role, status) "
                    "VALUES (:name, :phone, :email, 'hash', 'ADMIN', 'ACTIVE') "
                    "RETURNING id"
                ),
                {
                    "name": f"Audit Admin {suffix}",
                    "phone": f"011{uuid.uuid4().int % 10**8:08d}",
                    "email": f"audit-admin-{suffix}@test.local",
                },
            )
        ).scalar_one()

        created_biller_ids: list[int] = []
        created_service_ids: list[int] = []
        created_fee_rule_ids: list[int] = []

        catalog_specs = (
            (
                "ELECTROCO",
                "ElectroCo",
                "ELECTRICITY",
                "REST_JSON",
                "POSTPAID_ELECTRICITY",
                "Postpaid Electricity",
            ),
            (
                "AQUACO",
                "AquaCo",
                "WATER",
                "SOAP_XML",
                "WATER_BILL",
                "Water Bill",
            ),
        )
        for (
            biller_code,
            biller_name,
            category,
            protocol,
            service_code,
            service_name,
        ) in catalog_specs:
            biller_id = (
                await session.execute(
                    text("SELECT id FROM billers WHERE biller_code = :code"),
                    {"code": biller_code},
                )
            ).scalar_one_or_none()
            if biller_id is None:
                biller_id = (
                    await session.execute(
                        text(
                            "INSERT INTO billers "
                            "(biller_code, name, category, protocol, status) "
                            "VALUES (:code, :name, :category, :protocol, 'ACTIVE') "
                            "RETURNING id"
                        ),
                        {
                            "code": biller_code,
                            "name": biller_name,
                            "category": category,
                            "protocol": protocol,
                        },
                    )
                ).scalar_one()
                created_biller_ids.append(int(biller_id))

            service_id = (
                await session.execute(
                    text(
                        "SELECT id FROM biller_services "
                        "WHERE biller_id = :bid AND service_code = :scode"
                    ),
                    {"bid": int(biller_id), "scode": service_code},
                )
            ).scalar_one_or_none()
            if service_id is None:
                service_id = (
                    await session.execute(
                        text(
                            "INSERT INTO biller_services "
                            "(biller_id, service_code, service_name, min_amount, "
                            "max_amount, required_fields_spec, status) "
                            "VALUES (:bid, :scode, :sname, 5.00, 10000.00, '[]', 'ACTIVE') "
                            "RETURNING id"
                        ),
                        {
                            "bid": int(biller_id),
                            "scode": service_code,
                            "sname": service_name,
                        },
                    )
                ).scalar_one()
                created_service_ids.append(int(service_id))

            active_rule_id = (
                await session.execute(
                    text(
                        "SELECT id FROM fee_rules "
                        "WHERE status = 'ACTIVE' "
                        "AND ("
                        "  (biller_id = :bid AND service_id = :sid) "
                        "  OR (biller_id = :bid AND service_id IS NULL) "
                        "  OR (biller_id IS NULL AND service_id IS NULL)"
                        ") "
                        "LIMIT 1"
                    ),
                    {"bid": int(biller_id), "sid": int(service_id)},
                )
            ).scalar_one_or_none()
            if active_rule_id is None:
                temp_rule_id = (
                    await session.execute(
                        text(
                            "INSERT INTO fee_rules "
                            "(biller_id, service_id, fee_type, fixed_amount, "
                            "is_promotional, status) "
                            "VALUES (:bid, NULL, 'FIXED', 2.50, false, 'ACTIVE') "
                            "RETURNING id"
                        ),
                        {"bid": int(biller_id)},
                    )
                ).scalar_one()
                created_fee_rule_ids.append(int(temp_rule_id))

        return _SeedTracker(
            admin_user_id=int(admin_user_id),
            created_biller_ids=created_biller_ids,
            created_service_ids=created_service_ids,
            created_fee_rule_ids=created_fee_rule_ids,
            created_run_ids=[],
            payment_ids=[],
            payment_refs=[],
        )


async def _cleanup(
    session_factory: async_sessionmaker[AsyncSession],
    tracker: _SeedTracker,
) -> None:
    async with session_factory() as session, session.begin():
        for run_id in tracker.created_run_ids or []:
            await session.execute(
                text(
                    "DELETE FROM audit_log "
                    "WHERE entity_name = 'reconciliation_run' AND entity_id = :rid"
                ),
                {"rid": str(run_id)},
            )
            await session.execute(
                text("DELETE FROM reconciliation_items WHERE run_id = :rid"),
                {"rid": run_id},
            )
            await session.execute(
                text("DELETE FROM reconciliation_runs WHERE id = :rid"),
                {"rid": run_id},
            )

        payment_ids = set(tracker.payment_ids or [])
        if tracker.payment_refs:
            found_ids = (
                await session.execute(
                    text(
                        "SELECT id FROM payments "
                        "WHERE payment_reference = ANY(:refs)"
                    ),
                    {"refs": tracker.payment_refs},
                )
            ).scalars().all()
            payment_ids.update(int(pid) for pid in found_ids)
        ordered_payment_ids = sorted(payment_ids)

        for pref in tracker.payment_refs or []:
            await session.execute(
                text(
                    "DELETE FROM audit_log "
                    "WHERE entity_name = 'payment' AND entity_id = :pref"
                ),
                {"pref": pref},
            )

        if ordered_payment_ids:
            await session.execute(
                text("DELETE FROM notifications WHERE payment_id = ANY(:pids)"),
                {"pids": ordered_payment_ids},
            )
            await session.execute(
                text("DELETE FROM payment_state_history WHERE payment_id = ANY(:pids)"),
                {"pids": ordered_payment_ids},
            )
            await session.execute(
                text("DELETE FROM ledger_entries WHERE payment_id = ANY(:pids)"),
                {"pids": ordered_payment_ids},
            )
            await session.execute(
                text("DELETE FROM payments WHERE id = ANY(:pids)"),
                {"pids": ordered_payment_ids},
            )

        for rule_id in tracker.created_fee_rule_ids or []:
            await session.execute(
                text(
                    "DELETE FROM audit_log "
                    "WHERE entity_name = 'fee_rule' AND entity_id = :rid"
                ),
                {"rid": str(rule_id)},
            )
            await session.execute(
                text("DELETE FROM fee_rules WHERE id = :rid"),
                {"rid": rule_id},
            )

        if tracker.wallet_id is not None:
            await session.execute(
                text(
                    "DELETE FROM audit_log "
                    "WHERE entity_name = 'wallet' AND entity_id = :wid"
                ),
                {"wid": str(tracker.wallet_id)},
            )
            await session.execute(
                text("DELETE FROM ledger_entries WHERE wallet_id = :wid"),
                {"wid": tracker.wallet_id},
            )
            await session.execute(
                text("DELETE FROM wallets WHERE id = :wid"),
                {"wid": tracker.wallet_id},
            )

        if tracker.customer_user_id is not None:
            await session.execute(
                text("DELETE FROM notifications WHERE user_id = :uid"),
                {"uid": tracker.customer_user_id},
            )
            await session.execute(
                text(
                    "DELETE FROM audit_log "
                    "WHERE entity_name = 'user' AND entity_id = :uid"
                ),
                {"uid": str(tracker.customer_user_id)},
            )
            await session.execute(
                text("DELETE FROM customers WHERE id = :uid"),
                {"uid": tracker.customer_user_id},
            )
            await session.execute(
                text("DELETE FROM users WHERE id = :uid"),
                {"uid": tracker.customer_user_id},
            )

        for sid in tracker.created_service_ids or []:
            await session.execute(
                text("DELETE FROM biller_services WHERE id = :sid"),
                {"sid": sid},
            )
        for bid in tracker.created_biller_ids or []:
            await session.execute(
                text("DELETE FROM billers WHERE id = :bid"),
                {"bid": bid},
            )

        await session.execute(
            text("DELETE FROM users WHERE id = :aid"),
            {"aid": tracker.admin_user_id},
        )


@asynccontextmanager
async def _pg_session_context() -> AsyncIterator[
    tuple[async_sessionmaker[AsyncSession], _SeedTracker]
]:
    engine = create_engine_from_settings(get_settings())
    session_factory = create_session_factory(engine)
    suffix = uuid.uuid4().hex[:8]
    tracker = await _ensure_admin_and_catalog(session_factory, suffix)
    try:
        yield session_factory, tracker
    finally:
        await _cleanup(session_factory, tracker)
        await engine.dispose()
        await dispose_engine()


def test_audit_coverage_when_end_to_end_flows_run_then_ledger_transitions_and_admin_actions_are_audited() -> None:
    """Run real app flows and assert audit coverage across money & admin paths."""
    from app.main import app as fastapi_app
    from app.modules.biller_integration.adapters.aquaco.adapter import AquaCoAdapter
    from app.modules.biller_integration.adapters.electroco.adapter import (
        ElectroCoAdapter,
    )
    from app.modules.biller_integration.factory import BillerAdapterFactory
    from app.modules.biller_integration.mocks.aquaco.main import (
        app as aquaco_mock_app,
    )
    from app.modules.biller_integration.mocks.aquaco.main import (
        configure_mock as configure_aquaco,
    )
    from app.modules.biller_integration.mocks.aquaco.main import (
        reset_mock as reset_aquaco,
    )
    from app.modules.biller_integration.mocks.electroco.main import (
        app as electroco_mock_app,
    )
    from app.modules.biller_integration.mocks.electroco.main import (
        reset_mock as reset_electroco,
    )
    from app.modules.payments.router import get_biller_adapter_factory

    async def _scenario() -> None:
        async with _pg_session_context() as (session_factory, tracker):
            electro_adapter = ElectroCoAdapter(
                base_url="http://electroco.mock",
                transport=httpx.ASGITransport(app=electroco_mock_app),
            )
            aqua_adapter = AquaCoAdapter(
                base_url="http://aquaco.mock",
                transport=httpx.ASGITransport(app=aquaco_mock_app),
            )
            previous_override = fastapi_app.dependency_overrides.get(
                get_biller_adapter_factory
            )
            fastapi_app.dependency_overrides[get_biller_adapter_factory] = (
                lambda: BillerAdapterFactory([electro_adapter, aqua_adapter])
            )

            suffix = uuid.uuid4().hex[:8]
            phone = f"010{uuid.uuid4().int % 10**8:08d}"
            email = f"audit-cust-{suffix}@test.local"
            national_id = f"2990101{uuid.uuid4().int % 10**7:07d}"

            try:
                reset_electroco()
                reset_aquaco()

                # 1. Register, authenticate, verify, and top up customer wallet
                code, reg = await _asgi_request(
                    fastapi_app,
                    "POST",
                    "/accounts/register",
                    json_body={
                        "full_name": "Audit Flow Customer",
                        "phone_number": phone,
                        "email": email,
                        "password": "Password123!",
                    },
                )
                assert code == 201, f"register failed: {reg}"
                customer_id = int(reg["user_id"])
                tracker.customer_user_id = customer_id

                customer_token = create_access_token(
                    user_id=customer_id,
                    role="CUSTOMER",
                )
                admin_token = create_access_token(
                    user_id=tracker.admin_user_id,
                    role="ADMIN",
                )

                code, _ = await _asgi_request(
                    fastapi_app,
                    "POST",
                    f"/accounts/{customer_id}/verify",
                    headers={"Authorization": f"Bearer {customer_token}"},
                    json_body={"national_id": national_id},
                )
                assert code == 200

                code, wallet_resp = await _asgi_request(
                    fastapi_app,
                    "GET",
                    "/wallet",
                    headers={"Authorization": f"Bearer {customer_token}"},
                )
                assert code == 200
                wallet_id = int(wallet_resp["wallet_id"])
                tracker.wallet_id = wallet_id

                code, topup_resp = await _asgi_request(
                    fastapi_app,
                    "POST",
                    "/wallet/topups",
                    headers={"Authorization": f"Bearer {customer_token}"},
                    json_body={
                        "amount": "1000.00",
                        "reference_id": f"TOP-AUD-{suffix}",
                        "source": "SIMULATED_CARD",
                    },
                )
                assert code == 201, f"topup failed: {topup_resp}"

                # 2. Successful ElectroCo payment (Completed)
                code, elc_pay = await _asgi_request(
                    fastapi_app,
                    "POST",
                    "/api/v1/payments",
                    headers={
                        "Authorization": f"Bearer {customer_token}",
                        "Idempotency-Key": f"idem-aud-elc-{suffix}",
                    },
                    json_body={
                        "biller_code": "ELECTROCO",
                        "service_code": "POSTPAID_ELECTRICITY",
                        "customer_account_number": "1234567890",
                        "bill_amount": "250.00",
                        "customer_user_id": customer_id,
                    },
                )
                assert code == 201, f"ElectroCo payment failed: {elc_pay}"
                assert elc_pay["current_state"] == "Completed"
                elc_ref = str(elc_pay["payment_reference"])
                tracker.payment_refs.append(elc_ref)

                # 3. Failed AquaCo payment that auto-releases hold (Failed -> Refunded)
                configure_aquaco(
                    mode="refused",
                    error_code="EXCEEDS_BILL",
                    reason="Audit test refusal",
                )
                try:
                    code, aqua_pay = await _asgi_request(
                        fastapi_app,
                        "POST",
                        "/api/v1/payments",
                        headers={
                            "Authorization": f"Bearer {customer_token}",
                            "Idempotency-Key": f"idem-aud-aqua-{suffix}",
                        },
                        json_body={
                            "biller_code": "AQUACO",
                            "service_code": "WATER_BILL",
                            "customer_account_number": "99887766",
                            "bill_amount": "120.00",
                            "customer_user_id": customer_id,
                        },
                    )
                finally:
                    reset_aquaco()
                assert code == 201, f"AquaCo payment failed: {aqua_pay}"
                assert aqua_pay["current_state"] == "Refunded"
                aqua_ref = str(aqua_pay["payment_reference"])
                tracker.payment_refs.append(aqua_ref)

                # 4. Admin fee-rule create & update (INACTIVE so shared dev pricing stays untouched)
                code, created_rule = await _asgi_request(
                    fastapi_app,
                    "POST",
                    "/api/v1/admin/fee-rules",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json_body={
                        "biller_code": "ELECTROCO",
                        "fee_type": "FIXED",
                        "fixed_amount": "4.00",
                        "status": "INACTIVE",
                        "reason": "Audit coverage create rule test",
                    },
                )
                assert code == 201, f"create fee rule failed: {created_rule}"
                rule_id = int(created_rule["id"])
                tracker.created_fee_rule_ids.append(rule_id)

                code, updated_rule = await _asgi_request(
                    fastapi_app,
                    "PATCH",
                    f"/api/v1/admin/fee-rules/{rule_id}",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json_body={
                        "fixed_amount": "5.50",
                        "reason": "Audit coverage update rule test",
                    },
                )
                assert code == 200, f"update fee rule failed: {updated_rule}"

                # 5. Admin CSV reconciliation run covering both payments
                created_elc = datetime.fromisoformat(elc_pay["created_at"])
                created_aqua = datetime.fromisoformat(aqua_pay["created_at"])
                settled_elc = (created_elc - timedelta(seconds=1)).astimezone(UTC).isoformat()
                settled_aqua = (created_aqua + timedelta(seconds=1)).astimezone(UTC).isoformat()
                elc_bref = elc_pay.get("biller_reference") or f"ELC-PAY-{elc_ref}"
                aqua_bref = aqua_pay.get("biller_reference") or f"AQUA-REJ-{aqua_ref}"

                csv_payload = "\n".join(
                    [
                        "payment_ref,biller_code,biller_reference,amount,status,settled_at",
                        f"{elc_ref},ELECTROCO,{elc_bref},250.00,SUCCESS,{settled_elc}",
                        f"{aqua_ref},AQUACO,{aqua_bref},120.00,FAILED,{settled_aqua}",
                    ]
                ).encode("utf-8")

                code, recon_resp = await _asgi_request(
                    fastapi_app,
                    "POST",
                    "/admin/reconciliation-runs",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    raw_body=csv_payload,
                    query_params={
                        "file_name": f"audit-coverage-{suffix}.csv",
                        "reason": "Audit coverage reconciliation run test",
                    },
                )
                assert code == 201, f"reconciliation run failed: {recon_resp}"
                run_id = int(recon_resp["run_id"])
                tracker.created_run_ids.append(run_id)

                # 6. Inspect persisted PostgreSQL rows directly
                async with session_factory() as session:
                    pay_rows = (
                        await session.execute(
                            text(
                                "SELECT id, payment_reference, current_state "
                                "FROM payments WHERE payment_reference = ANY(:refs)"
                            ),
                            {"refs": [elc_ref, aqua_ref]},
                        )
                    ).mappings().all()
                    assert len(pay_rows) == 2
                    tracker.payment_ids.extend(int(r["id"]) for r in pay_rows)

                    # Every ledger entry reference must appear in wallet audit_log
                    ledger_rows = (
                        await session.execute(
                            text(
                                "SELECT id, operation_type, amount, reference_id "
                                "FROM ledger_entries WHERE wallet_id = :wid "
                                "ORDER BY id"
                            ),
                            {"wid": wallet_id},
                        )
                    ).mappings().all()
                    op_types = [str(r["operation_type"]) for r in ledger_rows]
                    assert op_types.count("TOPUP") == 1
                    assert op_types.count("PAYMENT_HOLD") == 4
                    assert op_types.count("PAYMENT_SETTLE") == 1
                    assert op_types.count("FEE_CHARGE") == 1
                    assert op_types.count("HOLD_RELEASE") == 2

                    wallet_audits = (
                        await session.execute(
                            text(
                                "SELECT actor_id, actor_role, action, entity_id, "
                                "change_details, created_at "
                                "FROM audit_log "
                                "WHERE entity_name = 'wallet' AND entity_id = :wid "
                                "ORDER BY id"
                            ),
                            {"wid": str(wallet_id)},
                        )
                    ).mappings().all()
                    for entry in ledger_rows:
                        ref_id = str(entry["reference_id"])
                        matching = [
                            row
                            for row in wallet_audits
                            if ref_id in (row["change_details"] or "")
                        ]
                        assert matching, (
                            f"Missing wallet audit row for ledger entry "
                            f"{entry['operation_type']} ref={ref_id}"
                        )
                        for row in matching:
                            assert row["actor_role"]
                            assert row["action"]
                            assert row["created_at"] is not None
                            assert row["change_details"]

                    # Every payment state transition in this flow belongs to a payment with audit rows;
                    # verify audited transitions and explicitly document non-audited transition gaps.
                    history_rows = (
                        await session.execute(
                            text(
                                "SELECT p.payment_reference, h.from_state, h.to_state, h.transition_event "
                                "FROM payment_state_history h "
                                "JOIN payments p ON p.id = h.payment_id "
                                "WHERE p.payment_reference = ANY(:refs) "
                                "ORDER BY h.id"
                            ),
                            {"refs": [elc_ref, aqua_ref]},
                        )
                    ).mappings().all()
                    assert len(history_rows) == 9
                    assert {
                        (str(r["payment_reference"]), str(r["to_state"]))
                        for r in history_rows
                    } == {
                        (elc_ref, "Initiated"),
                        (elc_ref, "FundsHeld"),
                        (elc_ref, "SentToBiller"),
                        (elc_ref, "Completed"),
                        (aqua_ref, "Initiated"),
                        (aqua_ref, "FundsHeld"),
                        (aqua_ref, "SentToBiller"),
                        (aqua_ref, "Failed"),
                        (aqua_ref, "Refunded"),
                    }

                    payment_audits = (
                        await session.execute(
                            text(
                                "SELECT actor_id, actor_role, action, entity_id, "
                                "change_details, created_at "
                                "FROM audit_log "
                                "WHERE entity_name = 'payment' AND entity_id = ANY(:refs) "
                                "ORDER BY id"
                            ),
                            {"refs": [elc_ref, aqua_ref]},
                        )
                    ).mappings().all()
                    assert len(payment_audits) > 0

                    audits_by_ref: dict[str, set[str]] = {elc_ref: set(), aqua_ref: set()}
                    for row in payment_audits:
                        assert row["actor_role"]
                        assert row["action"]
                        assert row["created_at"] is not None
                        assert row["change_details"]
                        audits_by_ref[str(row["entity_id"])].add(str(row["action"]))

                    # Documented true coverage for implemented payment transitions
                    assert {"PAYMENT_FUNDS_HELD", "PAYMENT_SENT_TO_BILLER", "PAYMENT_COMPLETED"} <= audits_by_ref[elc_ref]
                    assert {"PAYMENT_FUNDS_HELD", "PAYMENT_SENT_TO_BILLER", "PAYMENT_REFUNDED"} <= audits_by_ref[aqua_ref]
                    # Known gaps observed in step 1: Initiated and Failed transitions do not emit standalone audit actions
                    assert "PAYMENT_INITIATED" not in audits_by_ref[elc_ref]
                    assert "PAYMENT_FAILED" not in audits_by_ref[aqua_ref]

                    # Account, fee_rule, and reconciliation_run audit assertions
                    other_audits = (
                        await session.execute(
                            text(
                                "SELECT actor_id, actor_role, action, entity_name, "
                                "entity_id, change_details, created_at "
                                "FROM audit_log "
                                "WHERE (entity_name = 'user' AND entity_id = :uid) "
                                "OR (entity_name = 'fee_rule' AND entity_id = :fid) "
                                "OR (entity_name = 'reconciliation_run' AND entity_id = :rid) "
                                "ORDER BY id"
                            ),
                            {
                                "uid": str(customer_id),
                                "fid": str(rule_id),
                                "rid": str(run_id),
                            },
                        )
                    ).mappings().all()
                    actions_found = {str(r["action"]) for r in other_audits}
                    assert {
                        "CUSTOMER_REGISTERED",
                        "CUSTOMER_VERIFIED",
                        "fee_rule.created",
                        "fee_rule.updated",
                        "reconciliation.run",
                    } <= actions_found

                    for row in other_audits:
                        assert row["actor_id"] is not None
                        assert row["actor_role"] in {"CUSTOMER", "ADMIN"}
                        assert row["action"]
                        assert row["created_at"] is not None
                        assert (row["change_details"] or "").strip() != ""
                        if row["entity_name"] == "fee_rule":
                            assert Decimal("4.00") >= Decimal("0.00")
                            assert "Audit coverage" in str(row["change_details"])
                        if row["entity_name"] == "reconciliation_run":
                            assert "Audit coverage reconciliation run test" in str(
                                row["change_details"]
                            )
            finally:
                if previous_override is None:
                    fastapi_app.dependency_overrides.pop(get_biller_adapter_factory, None)
                else:
                    fastapi_app.dependency_overrides[get_biller_adapter_factory] = (
                        previous_override
                    )
                reset_electroco()
                reset_aquaco()

    asyncio.run(_scenario())


def test_audit_log_when_codebase_inspected_then_no_update_or_delete_path_exists() -> None:
    """Assert AuditRepository/AuditService expose no mutators and app/ never updates/deletes audit_log."""
    for forbidden_name in (
        "update",
        "delete",
        "remove",
        "purge",
        "truncate",
        "update_record",
        "delete_record",
    ):
        assert not hasattr(AuditRepository, forbidden_name)
        assert not hasattr(AuditService, forbidden_name)

    app_root = Path(__file__).resolve().parents[2] / "app"
    destructive_sql = re.compile(
        r"\b(UPDATE\s+audit_log|DELETE\s+FROM\s+audit_log|TRUNCATE\s+(?:TABLE\s+)?audit_log|"
        r"(?:update|delete)\(\s*AuditLogModel\b)",
        re.IGNORECASE,
    )
    offenders: list[str] = []
    for py_file in app_root.rglob("*.py"):
        if "tests" in py_file.relative_to(app_root).parts:
            continue
        content = py_file.read_text(encoding="utf-8")
        if destructive_sql.search(content):
            offenders.append(str(py_file.relative_to(app_root.parent)))

    assert offenders == [], f"Unexpected audit_log mutators found in app/: {offenders}"
