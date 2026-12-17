from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

import app.models
from app.core.config import get_settings
from app.core.database import dispose_engine, get_session_factory
from app.core.errors import register_exception_handlers
from app.core.event_bus import get_shared_event_bus
from app.modules.accounts.contracts import AccountsPort
from app.modules.accounts.repository import SqlAlchemyAccountsRepository
from app.modules.accounts.router import router as accounts_router
from app.modules.accounts.service import AccountsService
from app.modules.biller_integration.callbacks_router import router as callbacks_router
from app.modules.catalog.inquiry_router import router as catalog_inquiry_router
from app.modules.catalog.router import admin_router as catalog_admin_router
from app.modules.catalog.router import router as catalog_router
from app.modules.notifications.consumer import NotificationConsumer
from app.modules.notifications.providers.push import FakePushProvider
from app.modules.notifications.providers.sms import FakeSmsProvider
from app.modules.notifications.worker import NotificationWorker
from app.modules.payments.retry import UnknownPaymentRetryRunner
from app.modules.payments.router import (
    build_payment_service,
    get_biller_adapter_factory,
    get_event_bus,
)
from app.modules.payments.router import router as payments_router
from app.modules.reconciliation.router import router as reconciliation_router
from app.modules.support.router import router as support_router
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.router import router as wallet_router
from app.modules.wallet.service import WalletService


def _build_accounts_port(session: AsyncSession) -> AccountsPort:
    settings = get_settings()
    wallet_service = WalletService(SqlAlchemyWalletRepository(session))
    return AccountsService(
        SqlAlchemyAccountsRepository(session),
        wallet_port=wallet_service,
        basic_daily_limit=settings.basic_daily_limit_egp,
        verified_daily_limit=settings.verified_daily_limit_egp,
        agent_commission_rate=settings.agent_commission_rate,
    )


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
    """Wire shared Observer event bus and drain background notification tasks."""
    bus = get_shared_event_bus()
    sms_provider = FakeSmsProvider()
    push_provider = FakePushProvider()
    worker = NotificationWorker(
        sms_provider=sms_provider,
        push_provider=push_provider,
    )
    session_factory = get_session_factory()
    consumer = NotificationConsumer(
        worker,
        session_factory=session_factory,
        accounts_port_factory=_build_accounts_port,
    )
    consumer.register(bus)
    fastapi_app.dependency_overrides[get_event_bus] = get_shared_event_bus

    retry_runner = UnknownPaymentRetryRunner(
        session_factory=session_factory,
        biller_factory=get_biller_adapter_factory(),
        event_bus=bus,
        payment_service_factory=build_payment_service,
    )
    retry_runner.start()

    fastapi_app.state.event_bus = bus
    fastapi_app.state.sms_provider = sms_provider
    fastapi_app.state.push_provider = push_provider
    fastapi_app.state.notification_worker = worker
    fastapi_app.state.notification_consumer = consumer
    fastapi_app.state.unknown_retry_runner = retry_runner

    try:
        yield
    finally:
        await retry_runner.stop()
        await consumer.drain()
        consumer.unregister(bus)
        if fastapi_app.dependency_overrides.get(get_event_bus) is get_shared_event_bus:
            fastapi_app.dependency_overrides.pop(get_event_bus, None)
        await dispose_engine()


app = FastAPI(title="PayLink API", lifespan=lifespan)
register_exception_handlers(app)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(accounts_router)
app.include_router(wallet_router)
app.include_router(payments_router)
app.include_router(catalog_router)
app.include_router(catalog_inquiry_router)
app.include_router(catalog_admin_router)
app.include_router(support_router)
app.include_router(callbacks_router)
app.include_router(reconciliation_router)
