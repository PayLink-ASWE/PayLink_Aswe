from fastapi import FastAPI

import app.models  # noqa: F401 - register all 14 ORM models in Base.metadata
from app.modules.accounts.router import router as accounts_router
from app.modules.wallet.router import router as wallet_router

app = FastAPI(title="PayLink API")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(accounts_router)
app.include_router(wallet_router)
