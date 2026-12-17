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


def test_accounts_login_success_and_token_works_for_wallet_endpoints() -> None:
    async def _run() -> None:
        digits = str(uuid.uuid4().int)[:8]
        suffix = uuid.uuid4().hex[:8]
        phone = f"011{digits}"
        email = f"login_{suffix}@example.com"
        password = "Password123!"
        user_id: int | None = None
        wallet_id: int | None = None

        try:
            code, reg_body = await _asgi_request(
                "POST",
                "/accounts/register",
                json_body={
                    "full_name": "Login Customer",
                    "phone_number": phone,
                    "email": email,
                    "password": password,
                },
            )
            assert code == 201
            user_id = reg_body["user_id"]

            code, login_body = await _asgi_request(
                "POST",
                "/accounts/login",
                json_body={"identifier": email, "password": password},
            )
            assert code == 200
            assert login_body["token_type"] == "Bearer"
            assert isinstance(login_body["access_token"], str)
            assert login_body["access_token"]
            assert login_body["user"] == {
                "user_id": user_id,
                "full_name": "Login Customer",
                "role": "CUSTOMER",
                "status": "ACTIVE",
            }
            assert "password" not in json.dumps(login_body).lower() or "password_hash" not in json.dumps(login_body).lower()

            auth = {"Authorization": f"Bearer {login_body['access_token']}"}
            code, wallet_body = await _asgi_request("GET", "/wallet", headers=auth)
            assert code == 200
            wallet_id = wallet_body["wallet_id"]
            assert wallet_body["available_balance"] == "0.00"

            code, ledger_body = await _asgi_request("GET", "/wallet/ledger", headers=auth)
            assert code == 200
            assert ledger_body["wallet_id"] == wallet_id
            assert ledger_body["entries"] == []
        finally:
            await dispose_engine()
            if user_id is not None:
                engine = create_engine_from_settings(get_settings())
                session_factory = create_session_factory(engine)
                async with session_factory() as session, session.begin():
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
                            text("DELETE FROM wallets WHERE id = :wid"),
                            {"wid": wallet_id},
                        )
                    await session.execute(
                        text("DELETE FROM audit_log WHERE entity_name = 'user' AND entity_id = :uid"),
                        {"uid": str(user_id)},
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


def test_accounts_login_rejects_invalid_unknown_and_inactive_accounts() -> None:
    async def _run() -> None:
        digits = str(uuid.uuid4().int)[:8]
        suffix = uuid.uuid4().hex[:8]
        phone = f"012{digits}"
        email = f"login_bad_{suffix}@example.com"
        password = "Password123!"
        user_id: int | None = None

        try:
            code, reg_body = await _asgi_request(
                "POST",
                "/accounts/register",
                json_body={
                    "full_name": "Blocked Customer",
                    "phone_number": phone,
                    "email": email,
                    "password": password,
                },
            )
            assert code == 201
            user_id = reg_body["user_id"]

            # Wrong password
            code, body = await _asgi_request(
                "POST",
                "/accounts/login",
                json_body={"identifier": email, "password": "wrong-password"},
            )
            assert code == 401
            assert body["error"]["code"] == "authentication_failed"
            assert body["error"]["message"] == "Invalid credentials."

            # Unknown identifier (same generic error)
            code, body = await _asgi_request(
                "POST",
                "/accounts/login",
                json_body={"identifier": "missing@example.com", "password": password},
            )
            assert code == 401
            assert body["error"]["message"] == "Invalid credentials."

            # Login by phone works
            code, body = await _asgi_request(
                "POST",
                "/accounts/login",
                json_body={"identifier": phone, "password": password},
            )
            assert code == 200
            assert body["user"]["user_id"] == user_id

            # Blocked/inactive account cannot authenticate
            engine = create_engine_from_settings(get_settings())
            session_factory = create_session_factory(engine)
            async with session_factory() as session, session.begin():
                await session.execute(
                    text("UPDATE users SET status = 'BLOCKED' WHERE id = :uid"),
                    {"uid": user_id},
                )
            await engine.dispose()

            code, body = await _asgi_request(
                "POST",
                "/accounts/login",
                json_body={"identifier": email, "password": password},
            )
            assert code == 401
            assert body["error"]["code"] == "authentication_failed"
            assert body["error"]["message"] == "Invalid credentials."

            # Unknown phone number (same generic error)
            code, body = await _asgi_request(
                "POST",
                "/accounts/login",
                json_body={"identifier": "01000000000", "password": password},
            )
            assert code == 401
            assert body["error"]["message"] == "Invalid credentials."
        finally:
            await dispose_engine()
            if user_id is not None:
                engine = create_engine_from_settings(get_settings())
                session_factory = create_session_factory(engine)
                async with session_factory() as session, session.begin():
                    await session.execute(
                        text(
                            "DELETE FROM audit_log "
                            "WHERE (entity_name = 'user' AND entity_id = :uid_str) "
                            "OR (entity_name = 'wallet' AND entity_id IN (SELECT CAST(id AS TEXT) FROM wallets WHERE user_id = :uid))"
                        ),
                        {"uid_str": str(user_id), "uid": user_id},
                    )
                    await session.execute(
                        text("DELETE FROM ledger_entries WHERE wallet_id IN (SELECT id FROM wallets WHERE user_id = :uid)"),
                        {"uid": user_id},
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
