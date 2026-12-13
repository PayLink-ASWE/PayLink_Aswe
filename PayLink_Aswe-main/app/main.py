from fastapi import FastAPI

import app.models
from app.modules.accounts.router import router as accounts_router
from app.modules.wallet.router import router as wallet_router
from app.modules.payments.router import router as payments_router

app = FastAPI(title="PayLink API")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(accounts_router)
app.include_router(wallet_router)
app.include_router(payments_router)
