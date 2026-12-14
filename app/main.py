from fastapi import FastAPI

import app.models
from app.core.errors import register_exception_handlers
from app.modules.accounts.router import router as accounts_router
from app.modules.biller_integration.callbacks_router import router as callbacks_router
from app.modules.catalog.router import admin_router as catalog_admin_router
from app.modules.catalog.router import router as catalog_router
from app.modules.payments.router import router as payments_router
from app.modules.support.router import router as support_router
from app.modules.wallet.router import router as wallet_router

app = FastAPI(title="PayLink API")
register_exception_handlers(app)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(accounts_router)
app.include_router(wallet_router)
app.include_router(payments_router)
app.include_router(catalog_router)
app.include_router(catalog_admin_router)
app.include_router(support_router)
app.include_router(callbacks_router)
