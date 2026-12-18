# Owner: P1 | application configuration
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from urllib.parse import quote_plus

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # Application metadata
    app_name: str = Field(default="PayLink", alias="APP_NAME")
    environment: str = Field(default="development", alias="ENVIRONMENT")
    debug: bool = Field(default=False, alias="DEBUG")

    # PostgreSQL configuration (credentials must come from env / .env, never hardcoded)
    postgres_host: str | None = Field(default=None, alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")
    postgres_db: str | None = Field(default=None, alias="POSTGRES_DB")
    postgres_user: str | None = Field(default=None, alias="POSTGRES_USER")
    postgres_password: SecretStr | None = Field(default=None, alias="POSTGRES_PASSWORD")
    database_url: SecretStr | None = Field(default=None, alias="DATABASE_URL")

    # Database pool settings
    db_echo: bool = Field(default=False, alias="DB_ECHO")
    db_pool_size: int = Field(default=10, alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=20, alias="DB_MAX_OVERFLOW")
    db_pool_timeout: int = Field(default=30, alias="DB_POOL_TIMEOUT")

    # Business-rule defaults (Student Brief Section 2.6, configurable without redeploy)
    default_currency: str = Field(default="EGP", alias="DEFAULT_CURRENCY")
    basic_daily_limit_egp: Decimal = Field(
        default=Decimal("5000.00"), alias="BASIC_DAILY_LIMIT_EGP"
    )
    verified_daily_limit_egp: Decimal = Field(
        default=Decimal("30000.00"), alias="VERIFIED_DAILY_LIMIT_EGP"
    )
    min_single_payment_egp: Decimal = Field(
        default=Decimal("5.00"), alias="MIN_SINGLE_PAYMENT_EGP"
    )
    max_single_payment_egp: Decimal = Field(
        default=Decimal("10000.00"), alias="MAX_SINGLE_PAYMENT_EGP"
    )
    agent_commission_rate: Decimal = Field(
        default=Decimal("0.4000"), alias="AGENT_COMMISSION_RATE"
    )
    velocity_max_payments: int = Field(default=5, alias="VELOCITY_MAX_PAYMENTS")
    velocity_window_seconds: int = Field(default=60, alias="VELOCITY_WINDOW_SECONDS")
    velocity_block_minutes: int = Field(default=10, alias="VELOCITY_BLOCK_MINUTES")
    biller_timeout_seconds: int = Field(default=10, alias="BILLER_TIMEOUT_SECONDS")

    # External biller integration endpoints & version/secret configuration (P3)
    electroco_base_url: str = Field(
        default="http://electroco:8001", alias="ELECTROCO_BASE_URL"
    )
    aquaco_base_url: str = Field(
        default="http://aquaco:8002", alias="AQUACO_BASE_URL"
    )
    topupnet_base_url: str = Field(
        default="http://topupnet:8003", alias="TOPUPNET_BASE_URL"
    )
    topupnet_callback_secret: SecretStr | None = Field(
        default=None, alias="TOPUPNET_CALLBACK_SECRET"
    )
    testbiller_base_url: str | None = Field(
        default=None, alias="TESTBILLER_BASE_URL"
    )
    electroco_api_version: str = Field(default="v1", alias="ELECTROCO_API_VERSION")
    electroco_v2_signing_secret: SecretStr | None = Field(
        default=None, alias="ELECTROCO_V2_SIGNING_SECRET"
    )

    @model_validator(mode="after")
    def validate_business_and_db_bounds(self) -> Settings:
        if not (1 <= self.postgres_port <= 65535):
            raise ValueError("POSTGRES_PORT must be between 1 and 65535.")
        if self.db_pool_size < 1:
            raise ValueError("DB_POOL_SIZE must be at least 1.")
        if self.db_max_overflow < 0:
            raise ValueError("DB_MAX_OVERFLOW cannot be negative.")
        if self.min_single_payment_egp <= Decimal("0.00"):
            raise ValueError("MIN_SINGLE_PAYMENT_EGP must be positive.")
        if self.min_single_payment_egp > self.max_single_payment_egp:
            raise ValueError(
                "MIN_SINGLE_PAYMENT_EGP cannot exceed MAX_SINGLE_PAYMENT_EGP."
            )
        if self.basic_daily_limit_egp > self.verified_daily_limit_egp:
            raise ValueError(
                "BASIC_DAILY_LIMIT_EGP cannot exceed VERIFIED_DAILY_LIMIT_EGP."
            )
        if not (Decimal(0) <= self.agent_commission_rate <= Decimal(1)):
            raise ValueError("AGENT_COMMISSION_RATE must be between 0 and 1.")
        return self

    def get_async_database_url(self) -> str:
        """Build or return the asyncpg PostgreSQL connection URL."""
        if self.database_url is not None:
            raw_url = self.database_url.get_secret_value().strip()
            if not raw_url:
                raise ValueError("DATABASE_URL cannot be blank.")
            if raw_url.startswith("postgresql://"):
                return raw_url.replace("postgresql://", "postgresql+asyncpg://", 1)
            if not raw_url.startswith("postgresql+asyncpg://"):
                raise ValueError(
                    "DATABASE_URL must use the 'postgresql+asyncpg://' scheme."
                )
            return raw_url

        missing: list[str] = []
        if not self.postgres_host:
            missing.append("POSTGRES_HOST")
        if not self.postgres_db:
            missing.append("POSTGRES_DB")
        if not self.postgres_user:
            missing.append("POSTGRES_USER")
        if (
            self.postgres_password is None
            or not self.postgres_password.get_secret_value()
        ):
            missing.append("POSTGRES_PASSWORD")

        if missing:
            missing_str = ", ".join(missing)
            raise ValueError(
                f"Missing required database environment variables: {missing_str}"
            )

        user = quote_plus(self.postgres_user or "")
        password = quote_plus(
            self.postgres_password.get_secret_value() if self.postgres_password else ""
        )
        host = self.postgres_host
        db_name = self.postgres_db
        return (
            f"postgresql+asyncpg://{user}:{password}"
            f"@{host}:{self.postgres_port}/{db_name}"
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
