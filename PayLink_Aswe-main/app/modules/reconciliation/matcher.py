# Owner: P4 | reconciliation matcher
"""Pure settlement-to-payment matcher.

Assumptions, pending confirmation with P1/P2: settlement ``SUCCESS`` matches
PayLink ``Completed``; settlement ``FAILED`` matches PayLink ``Failed`` or
``Refunded``. Settlement rows against ``Unknown``, ``Rejected``, ``Initiated``,
``FundsHeld`` or ``SentToBiller`` are status mismatches. ``Rejected`` payments
without a settlement row are not reported because they never reached the
biller. The matcher never mutates its inputs or changes payment state.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from app.modules.reconciliation.importer import SettlementRow

_FAILED_PAYMENT_STATES = frozenset({"Failed", "Refunded"})
_MISSING_AT_BILLER_STATES = frozenset(
    {"Completed", "Failed", "Unknown", "Refunded"}
)


@dataclass(frozen=True)
class PaymentSnapshot:
    """Read-only payment view used for reconciliation."""

    payment_ref: str
    amount: Decimal
    state: str
    provider_reference: str | None


class MatchCategory(StrEnum):
    """Reconciliation outcome categories."""

    MATCHED = "MATCHED"
    MISSING_AT_BILLER = "MISSING_AT_BILLER"
    MISSING_AT_PAYLINK = "MISSING_AT_PAYLINK"
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
    STATUS_MISMATCH = "STATUS_MISMATCH"


@dataclass(frozen=True)
class ReconciliationItem:
    """One reconciliation outcome for a settlement row or payment."""

    category: MatchCategory
    payment_ref: str
    settlement: SettlementRow | None
    payment: PaymentSnapshot | None
    note: str


def match(
    settlement_rows: list[SettlementRow],
    payments: list[PaymentSnapshot],
) -> list[ReconciliationItem]:
    """Match settlement rows to payment snapshots by reference.

    ``payment_ref`` is the primary key. When a settlement row has an empty
    ``payment_ref``, its ``biller_reference`` is matched against
    ``PaymentSnapshot.provider_reference``. The inputs are never mutated.
    """
    payments_by_ref = {
        payment.payment_ref: payment for payment in payments
    }
    payments_by_provider_ref: dict[str, list[PaymentSnapshot]] = {}
    for payment in payments:
        if payment.provider_reference is not None:
            payments_by_provider_ref.setdefault(
                payment.provider_reference, []
            ).append(payment)

    items: list[ReconciliationItem] = []
    referenced_payment_refs: set[str] = set()
    seen_settlement_refs: set[str] = set()

    for row in settlement_rows:
        if row.payment_ref:
            if row.payment_ref in seen_settlement_refs:
                payment = payments_by_ref.get(row.payment_ref)
                if payment is not None:
                    referenced_payment_refs.add(payment.payment_ref)
                items.append(
                    ReconciliationItem(
                        category=MatchCategory.STATUS_MISMATCH,
                        payment_ref=row.payment_ref,
                        settlement=row,
                        payment=payment,
                        note="duplicate settlement row",
                    )
                )
                continue

            seen_settlement_refs.add(row.payment_ref)
            payment = payments_by_ref.get(row.payment_ref)
            if payment is None:
                items.append(
                    ReconciliationItem(
                        category=MatchCategory.MISSING_AT_PAYLINK,
                        payment_ref=row.payment_ref,
                        settlement=row,
                        payment=None,
                        note="no PayLink payment with this payment_ref",
                    )
                )
                continue

            referenced_payment_refs.add(payment.payment_ref)
            items.append(_match_pair(row, payment))
            continue

        candidates = payments_by_provider_ref.get(row.biller_reference, [])
        if not candidates:
            items.append(
                ReconciliationItem(
                    category=MatchCategory.MISSING_AT_PAYLINK,
                    payment_ref=row.payment_ref,
                    settlement=row,
                    payment=None,
                    note="no PayLink payment with this provider_reference",
                )
            )
            continue

        if len(candidates) > 1:
            for candidate in candidates:
                referenced_payment_refs.add(candidate.payment_ref)
            items.append(
                ReconciliationItem(
                    category=MatchCategory.STATUS_MISMATCH,
                    payment_ref=row.payment_ref,
                    settlement=row,
                    payment=None,
                    note="ambiguous provider_reference",
                )
            )
            continue

        payment = candidates[0]
        referenced_payment_refs.add(payment.payment_ref)
        items.append(_match_pair(row, payment))

    for payment in payments:
        if payment.payment_ref in referenced_payment_refs:
            continue
        if payment.state in _MISSING_AT_BILLER_STATES:
            items.append(
                ReconciliationItem(
                    category=MatchCategory.MISSING_AT_BILLER,
                    payment_ref=payment.payment_ref,
                    settlement=None,
                    payment=payment,
                    note="no settlement row from biller",
                )
            )

    return items


def _match_pair(
    row: SettlementRow,
    payment: PaymentSnapshot,
) -> ReconciliationItem:
    payment_ref = row.payment_ref or payment.payment_ref

    if row.amount != payment.amount:
        return ReconciliationItem(
            category=MatchCategory.AMOUNT_MISMATCH,
            payment_ref=payment_ref,
            settlement=row,
            payment=payment,
            note=(
                f"settlement amount {row.amount} does not match "
                f"payment amount {payment.amount}"
            ),
        )

    if not _status_matches(row.status, payment.state):
        return ReconciliationItem(
            category=MatchCategory.STATUS_MISMATCH,
            payment_ref=payment_ref,
            settlement=row,
            payment=payment,
            note=(
                f"settlement status {row.status} does not match "
                f"payment state {payment.state}"
            ),
        )

    return ReconciliationItem(
        category=MatchCategory.MATCHED,
        payment_ref=payment_ref,
        settlement=row,
        payment=payment,
        note="",
    )


def _status_matches(settlement_status: str, payment_state: str) -> bool:
    if settlement_status == "SUCCESS":
        return payment_state == "Completed"
    if settlement_status == "FAILED":
        return payment_state in _FAILED_PAYMENT_STATES
    return False
