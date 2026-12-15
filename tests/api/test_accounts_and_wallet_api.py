from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import (
    create_engine_from_settings,
    create_session_factory,
    dispose_engine,
)
from app.core.security import create_access_token
from app.main import app


async def _asgi_request(
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    body_bytes = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    raw_headers: list[tuple[bytes, bytes]] = [
        (b"host", b"testserver"),
        (b"content-type", b"application/json"),
    ]
    if headers:
        for k, v in headers.items():
            raw_headers.append((k.lower().encode("latin-1"), v.encode("latin-1")))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": raw_headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }

    sent_request = False
    status_code = 500
    response_chunks: list[bytes] = []

    async def receive() -> dict[str, Any]:
        nonlocal sent_request
        if not sent_request:
            sent_request = True
            return {"type": "http.request", "body": body_bytes, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
        elif message["type"] == "http.response.body":
            response_chunks.append(message.get("body", b""))

    await app(scope, receive, send)
    raw_body = b"".join(response_chunks).decode("utf-8")
    return status_code, json.loads(raw_body) if raw_body else {}


def test_accounts_and_wallet_api_end_to_end_on_postgresql() -> None:
    async def _run() -> None:
        digits = str(uuid.uuid4().int)[:8]
        suffix = uuid.uuid4().hex[:8]
        phone = f"010{digits}"
        email = f"api_{suffix}@example.com"
        nid = f"299010{digits}"
        user_id: int | None = None
        wallet_id: int | None = None

        try:
            # 1. GET /health
            code, body = await _asgi_request("GET", "/health")
            assert code == 200
            assert body == {"status": "ok"}

            # 2. POST /accounts/register
            code, reg_body = await _asgi_request(
                "POST",
                "/accounts/register",
                json_body={
                    "full_name": "API Customer",
                    "phone_number": phone,
                    "email": email,
                    "password": "Password123!",
                },
            )
            assert code == 201
            user_id = reg_body["user_id"]
            assert reg_body["verification_level"] == "BASIC"
            assert reg_body["daily_payment_limit"] == "5000.00"

            # 2b. Unauthenticated / X-User-Id only requests are rejected (401)
            code, _ = await _asgi_request(
                "GET",
                "/wallet",
                headers={"X-User-Id": str(user_id)},
            )
            assert code == 401

            code, _ = await _asgi_request(
                "POST",
                f"/accounts/{user_id}/verify",
                json_body={"national_id": nid},
            )
            assert code == 401

            customer_token = create_access_token(user_id=user_id, role="CUSTOMER")
            other_customer_token = create_access_token(
                user_id=user_id + 999999,
                role="CUSTOMER",
            )
            support_token = create_access_token(user_id=999001, role="SUPPORT")

            # 2c. RBAC checks: other customer cannot verify (403); SUPPORT cannot access /wallet (403)
            code, _ = await _asgi_request(
                "POST",
                f"/accounts/{user_id}/verify",
                headers={"Authorization": f"Bearer {other_customer_token}"},
                json_body={"national_id": nid},
            )
            assert code == 403

            code, _ = await _asgi_request(
                "GET",
                "/wallet",
                headers={"Authorization": f"Bearer {support_token}"},
            )
            assert code == 403

            # 3. POST /accounts/{id}/verify (authenticated owner)
            code, ver_body = await _asgi_request(
                "POST",
                f"/accounts/{user_id}/verify",
                headers={"Authorization": f"Bearer {customer_token}"},
                json_body={"national_id": nid},
            )
            assert code == 200
            assert ver_body["verification_level"] == "VERIFIED"
            assert ver_body["daily_payment_limit"] == "30000.00"

            # 4. GET /wallet (JWT Bearer auth)
            code, wallet_body = await _asgi_request(
                "GET",
                "/wallet",
                headers={"Authorization": f"Bearer {customer_token}"},
            )
            assert code == 200
            wallet_id = wallet_body["wallet_id"]
            assert wallet_body["available_balance"] == "0.00"
            assert wallet_body["held_balance"] == "0.00"

            # 5. POST /wallet/topups (reject float JSON input)
            code, _ = await _asgi_request(
                "POST",
                "/wallet/topups",
                headers={"Authorization": f"Bearer {customer_token}"},
                json_body={
                    "amount": 100.5,
                    "reference_id": f"API-FLT-{suffix}",
                    "source": "SIMULATED_CARD",
                },
            )
            assert code == 422

            # 6. POST /wallet/topups (valid Decimal string)
            code, topup_body = await _asgi_request(
                "POST",
                "/wallet/topups",
                headers={"Authorization": f"Bearer {customer_token}"},
                json_body={
                    "amount": "250.50",
                    "reference_id": f"API-TOP-{suffix}",
                    "source": "SIMULATED_CARD",
                },
            )
            assert code == 201
            assert topup_body["available_balance"] == "250.50"

            # 7. GET /wallet/ledger
            code, ledger_body = await _asgi_request(
                "GET",
                "/wallet/ledger",
                headers={"Authorization": f"Bearer {customer_token}"},
            )
            assert code == 200
            assert len(ledger_body["entries"]) == 1
            assert ledger_body["entries"][0]["amount"] == "250.50"
            assert ledger_body["entries"][0]["operation_type"] == "TOPUP"

            # 8. Verify audit_log entries were recorded in PostgreSQL
            engine = create_engine_from_settings(get_settings())
            session_factory = create_session_factory(engine)
            async with session_factory() as session:
                rows = (
                    await session.execute(
                        text(
                            "SELECT action, actor_id, actor_role "
                            "FROM audit_log "
                            "WHERE (entity_name = 'user' AND entity_id = :uid) "
                            "OR (entity_name = 'wallet' AND entity_id = :wid)"
                        ),
                        {"uid": str(user_id), "wid": str(wallet_id)},
                    )
                ).all()
            await engine.dispose()
            recorded_actions = {row[0] for row in rows}
            assert {
                "CUSTOMER_REGISTERED",
                "WALLET_CREATED",
                "CUSTOMER_VERIFIED",
                "WALLET_TOPUP",
            }.issubset(recorded_actions)
        finally:
            await dispose_engine()
            if user_id is not None:
                engine = create_engine_from_settings(get_settings())
                session_factory = create_session_factory(engine)
                async with session_factory() as session: # noqa: SIM117
                    async with session.begin():
                        if wallet_id is not None:
                            await session.execute(
                                text(
                                    "DELETE FROM audit_log "
                                    "WHERE (entity_name = 'user' AND entity_id = :uid) "
                                    "OR (entity_name = 'wallet' AND entity_id = :wid)"
                                ),
                                {"uid": str(user_id), "wid": str(wallet_id)},
                            )
                            await session.execute(
                                text("DELETE FROM ledger_entries WHERE wallet_id = :wid"),
                                {"wid": wallet_id},
                            )
                        await session.execute(
                            text("DELETE FROM wallets WHERE user_id = :uid"),
                            {"uid": user_id},
                        )
                        await session.execute(
                            text("DELETE FROM users WHERE id = :uid"),
                            {"uid": user_id},
                        )
                await engine.dispose()

    asyncio.run(_run())
