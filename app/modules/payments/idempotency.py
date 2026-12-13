# Owner: P2 | payments idempotency
"""Idempotency key validation and duplicate/conflict evaluation (FR-10, US-12)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal

from app.core.errors import DomainValidationError, IdempotencyConflictError
from app.modules.payments.contracts import PaymentDetail
from app.modules.payments.states import IN_FLIGHT_STATES

MAX_IDEMPOTENCY_KEY_LENGTH = 64


def validate_idempotency_key(idempotency_key: str) -> str:
    """Validate and normalize a client-provided Idempotency-Key."""
    if not isinstance(idempotency_key, str):
        raise DomainValidationError("Idempotency-Key must be a string.")
    cleaned = idempotency_key.strip()
    if not cleaned:
        raise DomainValidationError("Idempotency-Key must not be empty or whitespace.")
    if len(cleaned) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise DomainValidationError(
            f"Idempotency-Key must not exceed {MAX_IDEMPOTENCY_KEY_LENGTH} characters."
        )
    return cleaned


@dataclass(frozen=True, slots=True)
class IdempotencyPayload:
    """Canonical payment parameters compared when an Idempotency-Key repeats."""

    wallet_id: int
    biller_code: str
    service_code: str
    customer_account_number: str
    bill_amount: Decimal
    agent_id: int | None = None

    def fingerprint(self) -> str:
        """Compute a deterministic SHA-256 hash of canonical payment parameters."""
        canonical = {
            "wallet_id": self.wallet_id,
            "biller_code": self.biller_code.strip().upper(),
            "service_code": self.service_code.strip().upper(),
            "customer_account_number": self.customer_account_number.strip(),
            "bill_amount": f"{self.bill_amount:.2f}",
            "agent_id": self.agent_id,
        }
        encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        return hashlib.sha256(encoded).hexdigest()


def evaluate_existing_idempotent_payment(
    existing: PaymentDetail,
    expected: IdempotencyPayload,
) -> PaymentDetail:
    """Verify payload equivalence for a repeated Idempotency-Key (AC-12.1 .. AC-12.3).

    Returns the existing PaymentDetail annotated with ``is_duplicate=True`` and
    ``in_progress=True`` if still in flight, or raises ``IdempotencyConflictError``
    when any payment parameter differs from the original submission.
    """
    existing_payload = IdempotencyPayload(
        wallet_id=existing.wallet_id,
        biller_code=existing.biller_code,
        service_code=existing.service_code,
        customer_account_number=existing.customer_account_number,
        bill_amount=existing.bill_amount.to_decimal(),
        agent_id=existing.agent_id,
    )
    if existing_payload.fingerprint() != expected.fingerprint():
        raise IdempotencyConflictError(
            "Idempotency-Key was already used with different payment parameters.",
            details={
                "idempotency_key": existing.idempotency_key,
                "existing_payment_reference": existing.payment_reference,
            },
        )

    return PaymentDetail(
        id=existing.id,
        payment_reference=existing.payment_reference,
        idempotency_key=existing.idempotency_key,
        wallet_id=existing.wallet_id,
        customer_user_id=existing.customer_user_id,
        biller_code=existing.biller_code,
        service_code=existing.service_code,
        agent_id=existing.agent_id,
        biller_reference=existing.biller_reference,
        customer_account_number=existing.customer_account_number,
        bill_amount=existing.bill_amount,
        service_fee=existing.service_fee,
        agent_commission=existing.agent_commission,
        total_amount=existing.total_amount,
        currency=existing.currency,
        current_state=existing.current_state,
        retry_count=existing.retry_count,
        created_at=existing.created_at,
        updated_at=existing.updated_at,
        state_history=existing.state_history,
        is_duplicate=True,
        in_progress=existing.current_state in IN_FLIGHT_STATES,
    )
