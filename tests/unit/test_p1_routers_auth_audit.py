from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI

from app.core.database import get_db_session
from app.core.errors import register_exception_handlers
from app.core.money import Money
from app.core.security import create_access_token
from app.modules.accounts.contracts import (
    CustomerProfile,
    UserStatus,
    VerificationLevel,
)
from app.modules.accounts.router import _build_accounts_service
from app.modules.accounts.router import router as accounts_router
from app.modules.wallet.contracts import (
    TopUpResult,
    TopUpSource,
    WalletBalances,
    WalletStatus,
    WalletSummary,
)
from app.modules.wallet.router import _build_wallet_service
from app.modules.wallet.router import router as wallet_router


class _FakeSession:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.flushed = 0
        self.committed = False

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    async def refresh(self, obj: Any, attribute_names: list[str] | None = None) -> None:
        if getattr(obj, "created_at", None) is None:
            obj.created_at = datetime.now(UTC)

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[_FakeSession]:
        yield self
        self.committed = True


def _build_test_app(fake_session: _FakeSession) -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(accounts_router)
    app.include_router(wallet_router)

    async def _override_db() -> AsyncIterator[_FakeSession]:
        yield fake_session

    app.dependency_overrides[get_db_session] = _override_db
    return app


async def _asgi_request(
    app: FastAPI,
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

    sent = False
    status_code = 500
    chunks: list[bytes] = []

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body_bytes, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await app(scope, receive, send)
    raw_body = b"".join(chunks).decode("utf-8")
    return status_code, json.loads(raw_body) if raw_body else {}


def test_builders_wire_audit_recorder() -> None:
    session = _FakeSession()
    wallet_svc = _build_wallet_service(session)  # type: ignore[arg-type]
    accounts_svc = _build_accounts_service(session)  # type: ignore[arg-type]
    assert wallet_svc._audit is not None
    assert accounts_svc._audit is not None
    assert accounts_svc._wallet_port._audit is not None  # type: ignore[attr-defined]


def test_wallet_router_requires_jwt_and_rejects_x_user_id() -> None:
    async def _run() -> None:
        session = _FakeSession()
        app = _build_test_app(session)

        code, _ = await _asgi_request(app, "GET", "/wallet", headers={"X-User-Id": "7"})
        assert code == 401

        code, _ = await _asgi_request(
            app, "GET", "/wallet/ledger", headers={"X-User-Id": "7"}
        )
        assert code == 401

        code, _ = await _asgi_request(
            app,
            "POST",
            "/wallet/topups",
            headers={"X-User-Id": "7"},
            json_body={
                "amount": "10.00",
                "reference_id": "REF-1",
                "source": "SIMULATED_CARD",
            },
        )
        assert code == 401

        support_token = create_access_token(user_id=99, role="SUPPORT")
        code, _ = await _asgi_request(
            app,
            "GET",
            "/wallet",
            headers={"Authorization": f"Bearer {support_token}"},
        )
        assert code == 403

        customer_token = create_access_token(user_id=7, role="CUSTOMER")
        wallet_svc = _build_wallet_service(session)  # type: ignore[arg-type]
        wallet_svc.get_wallet_by_user_id = AsyncMock(  # type: ignore[method-assign]
            return_value=WalletSummary(
                wallet_id=77,
                user_id=7,
                currency="EGP",
                status=WalletStatus.ACTIVE,
            )
        )
        wallet_svc.get_balances = AsyncMock(  # type: ignore[method-assign]
            return_value=WalletBalances(
                wallet_id=77,
                available=Money(Decimal("50.00")),
                held=Money(Decimal("0.00")),
                currency="EGP",
                status=WalletStatus.ACTIVE,
            )
        )
        wallet_svc.top_up = AsyncMock(  # type: ignore[method-assign]
            return_value=TopUpResult(
                wallet_id=77,
                amount=Money(Decimal("25.00")),
                reference_id="REF-2",
                source=TopUpSource.SIMULATED_CARD,
                available_after=Money(Decimal("75.00")),
            )
        )

        with patch(
            "app.modules.wallet.router._build_wallet_service",
            return_value=wallet_svc,
        ):
            code, body = await _asgi_request(
                app,
                "GET",
                "/wallet",
                headers={"Authorization": f"Bearer {customer_token}"},
            )
            assert code == 200
            assert body["wallet_id"] == 77
            wallet_svc.get_wallet_by_user_id.assert_awaited_with(7)

            code, body = await _asgi_request(
                app,
                "POST",
                "/wallet/topups",
                headers={"Authorization": f"Bearer {customer_token}"},
                json_body={
                    "amount": "25.00",
                    "reference_id": "REF-2",
                    "source": "SIMULATED_CARD",
                },
            )
            assert code == 201
            assert body["available_balance"] == "75.00"
            assert session.committed is True

    asyncio.run(_run())


def test_verify_customer_requires_jwt_and_enforces_rbac_and_audit() -> None:
    async def _run() -> None:
        session = _FakeSession()
        app = _build_test_app(session)

        code, _ = await _asgi_request(
            app,
            "POST",
            "/accounts/15/verify",
            json_body={"national_id": "29901012345678"},
        )
        assert code == 401

        other_customer_token = create_access_token(user_id=999, role="CUSTOMER")
        code, _ = await _asgi_request(
            app,
            "POST",
            "/accounts/15/verify",
            headers={"Authorization": f"Bearer {other_customer_token}"},
            json_body={"national_id": "29901012345678"},
        )
        assert code == 403

        support_token = create_access_token(user_id=501, role="SUPPORT")
        accounts_svc = _build_accounts_service(session)  # type: ignore[arg-type]
        accounts_svc._repo.get_customer = AsyncMock(  # type: ignore[method-assign]
            return_value=CustomerProfile(
                user_id=15,
                verification_level=VerificationLevel.BASIC,
                national_id=None,
                daily_payment_limit=Money(Decimal("5000.00")),
                kyc_verified_at=None,
                status=UserStatus.ACTIVE,
                blocked_until=None,
            )
        )
        accounts_svc._repo.upgrade_customer = AsyncMock(  # type: ignore[method-assign]
            return_value=CustomerProfile(
                user_id=15,
                verification_level=VerificationLevel.VERIFIED,
                national_id="29901012345678",
                daily_payment_limit=Money(Decimal("30000.00")),
                kyc_verified_at=datetime.now(UTC),
                status=UserStatus.ACTIVE,
                blocked_until=None,
            )
        )

        with patch(
            "app.modules.accounts.router._build_accounts_service",
            return_value=accounts_svc,
        ):
            code, body = await _asgi_request(
                app,
                "POST",
                "/accounts/15/verify",
                headers={"Authorization": f"Bearer {support_token}"},
                json_body={"national_id": "29901012345678"},
            )
            assert code == 200
            assert body["verification_level"] == "VERIFIED"
            assert session.committed is True
            assert len(session.added) == 1
            assert session.added[0].action == "CUSTOMER_VERIFIED"
            assert session.added[0].actor_id == 501
            assert session.added[0].actor_role == "SUPPORT"

    asyncio.run(_run())
