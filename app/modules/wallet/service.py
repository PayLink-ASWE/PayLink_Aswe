# Owner: P1 | wallet service
from __future__ import annotations

from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

from app.core.money import InvalidMoneyError, Money
from app.modules.wallet.contracts import (
    CommissionResult,
    DuplicateLedgerOperationError,
    HoldNotFoundError,
    HoldResult,
    LedgerEntryRecord,
    ReleaseResult,
    SettleResult,
    TopUpResult,
    TopUpSource,
    WalletBalances,
    WalletSummary,
)
from app.modules.wallet.domain import OperationType, WalletDomain, ensure_positive_money
from app.modules.wallet.ledger import (
    build_commission_entries,
    build_hold_entries,
    build_release_entries,
    build_settle_entries,
    build_topup_entries,
)
from app.modules.wallet.repository import WalletRepositoryProtocol

AuditRecorder = Callable[..., Awaitable[Any]]


class WalletService:
    """Application service implementing WalletPort with immutable ledger semantics."""

    def __init__(
        self,
        repository: WalletRepositoryProtocol,
        *,
        audit_recorder: AuditRecorder | None = None,
    ) -> None:
        self._repo = repository
        self._audit = audit_recorder

    async def _record_audit(
        self,
        *,
        action: str,
        entity_id: str,
        details: str,
        actor_id: int | None = None,
        actor_role: str = "SYSTEM",
    ) -> None:
        if self._audit is not None:
            await self._audit(
                actor_id=actor_id,
                actor_role=actor_role,
                action=action,
                entity_name="wallet",
                entity_id=entity_id,
                change_details=details,
            )

    async def _load_domain(
        self, wallet_id: int, *, for_update: bool = False
    ) -> WalletDomain:
        summary = await self._repo.get_by_id(wallet_id, for_update=for_update)
        available, held = await self._repo.get_balances(wallet_id)
        return WalletDomain(
            wallet_id=summary.wallet_id,
            user_id=summary.user_id,
            currency=summary.currency,
            status=summary.status,
            available=available,
            held=held,
        )

    async def create_wallet(
        self,
        user_id: int,
        currency: str = "EGP",
    ) -> WalletSummary:
        if currency != "EGP":
            raise InvalidMoneyError(f"Unsupported wallet currency: {currency!r}.")
        summary = await self._repo.create_wallet(user_id=user_id, currency=currency)
        await self._record_audit(
            action="WALLET_CREATED",
            entity_id=str(summary.wallet_id),
            details=f"Created EGP wallet for user_id={user_id}",
        )
        return summary

    async def get_wallet_by_user_id(self, user_id: int) -> WalletSummary:
        return await self._repo.get_by_user_id(user_id)

    async def get_balances(self, wallet_id: int) -> WalletBalances:
        domain = await self._load_domain(wallet_id, for_update=False)
        return WalletBalances(
            wallet_id=domain.wallet_id,
            available=domain.available,
            held=domain.held,
            currency=domain.currency,
            status=domain.status,
        )

    async def get_ledger_entries(
        self,
        wallet_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[LedgerEntryRecord]:
        await self._repo.get_by_id(wallet_id, for_update=False)
        return await self._repo.list_entries(wallet_id, limit=limit, offset=offset)

    async def top_up(
        self,
        wallet_id: int,
        amount: Money,
        reference_id: str,
        source: TopUpSource,
        *,
        agent_id: int | None = None,
        description: str | None = None,
    ) -> TopUpResult:
        ensure_positive_money(amount, label="top-up amount")
        if not reference_id.strip():
            raise InvalidMoneyError("Top-up reference_id cannot be empty.")
        if source == TopUpSource.AGENT_CASH and agent_id is None:
            raise InvalidMoneyError("agent_id is required for AGENT_CASH top-ups.")

        domain = await self._load_domain(wallet_id, for_update=True)
        domain.ensure_active()

        if await self._repo.has_operation(wallet_id, OperationType.TOPUP, reference_id):
            raise DuplicateLedgerOperationError(
                f"Top-up with reference {reference_id!r} already processed."
            )

        note = description or (
            f"Agent cash top-up via agent_id={agent_id}"
            if source == TopUpSource.AGENT_CASH
            else "Simulated card top-up"
        )
        entries = build_topup_entries(
            wallet_id=wallet_id,
            amount=amount,
            reference_id=reference_id,
            description=note,
        )
        await self._repo.insert_entries(entries)
        available_after, _ = await self._repo.get_balances(wallet_id)

        await self._record_audit(
            action="WALLET_TOPUP",
            entity_id=str(wallet_id),
            details=f"source={source.value} amount={amount.to_str()} ref={reference_id}",
            actor_id=agent_id if source == TopUpSource.AGENT_CASH else domain.user_id,
            actor_role="AGENT" if source == TopUpSource.AGENT_CASH else "CUSTOMER",
        )
        return TopUpResult(
            wallet_id=wallet_id,
            amount=amount,
            reference_id=reference_id,
            source=source,
            available_after=available_after,
        )

    async def hold(
        self,
        payment_ref: str,
        wallet_id: int,
        amount: Money,
        *,
        payment_id: int | None = None,
    ) -> HoldResult:
        if not payment_ref.strip():
            raise InvalidMoneyError("payment_ref cannot be empty.")

        domain = await self._load_domain(wallet_id, for_update=True)
        if await self._repo.has_operation(
            wallet_id, OperationType.PAYMENT_HOLD, payment_ref
        ):
            raise DuplicateLedgerOperationError(
                f"Hold already exists for payment_ref={payment_ref!r}."
            )

        domain.ensure_can_hold(amount)
        entries = build_hold_entries(
            wallet_id=wallet_id,
            amount=amount,
            reference_id=payment_ref,
            payment_id=payment_id,
        )
        await self._repo.insert_entries(entries)
        available_after, held_after = await self._repo.get_balances(wallet_id)

        await self._record_audit(
            action="WALLET_HOLD",
            entity_id=str(wallet_id),
            details=f"payment_ref={payment_ref} amount={amount.to_str()}",
        )
        return HoldResult(
            payment_ref=payment_ref,
            wallet_id=wallet_id,
            held_amount=amount,
            available_after=available_after,
            held_after=held_after,
        )

    async def _ensure_unfinalized_hold(
        self, wallet_id: int, payment_ref: str, expected_total: Money
    ) -> None:
        if await self._repo.has_operation(
            wallet_id, OperationType.PAYMENT_SETTLE, payment_ref
        ):
            raise DuplicateLedgerOperationError(
                f"Payment {payment_ref!r} has already been settled."
            )
        if await self._repo.has_operation(
            wallet_id, OperationType.HOLD_RELEASE, payment_ref
        ):
            raise DuplicateLedgerOperationError(
                f"Hold for {payment_ref!r} has already been released."
            )
        held_amount = await self._repo.get_hold_amount(wallet_id, payment_ref)
        if held_amount is None:
            raise HoldNotFoundError(
                f"No active hold found for payment_ref={payment_ref!r}."
            )
        if held_amount != expected_total:
            raise HoldNotFoundError(
                f"Held amount {held_amount.to_str()} EGP does not match "
                f"expected {expected_total.to_str()} EGP for {payment_ref!r}."
            )

    async def settle(
        self,
        payment_ref: str,
        wallet_id: int,
        bill_amount: Money,
        service_fee: Money,
        *,
        payment_id: int | None = None,
    ) -> SettleResult:
        total = bill_amount + service_fee
        domain = await self._load_domain(wallet_id, for_update=True)
        await self._ensure_unfinalized_hold(wallet_id, payment_ref, total)
        domain.ensure_can_settle_or_release(total)

        entries = build_settle_entries(
            wallet_id=wallet_id,
            bill_amount=bill_amount,
            service_fee=service_fee,
            reference_id=payment_ref,
            payment_id=payment_id,
        )
        await self._repo.insert_entries(entries)
        available_after, held_after = await self._repo.get_balances(wallet_id)

        await self._record_audit(
            action="WALLET_SETTLE",
            entity_id=str(wallet_id),
            details=(
                f"payment_ref={payment_ref} bill={bill_amount.to_str()} "
                f"fee={service_fee.to_str()}"
            ),
        )
        return SettleResult(
            payment_ref=payment_ref,
            wallet_id=wallet_id,
            bill_amount=bill_amount,
            service_fee=service_fee,
            available_after=available_after,
            held_after=held_after,
        )

    async def release(
        self,
        payment_ref: str,
        wallet_id: int,
        amount: Money,
        reason: str,
        *,
        payment_id: int | None = None,
    ) -> ReleaseResult:
        domain = await self._load_domain(wallet_id, for_update=True)
        await self._ensure_unfinalized_hold(wallet_id, payment_ref, amount)
        domain.ensure_can_settle_or_release(amount)

        entries = build_release_entries(
            wallet_id=wallet_id,
            amount=amount,
            reference_id=payment_ref,
            reason=reason,
            payment_id=payment_id,
        )
        await self._repo.insert_entries(entries)
        available_after, held_after = await self._repo.get_balances(wallet_id)

        await self._record_audit(
            action="WALLET_HOLD_RELEASE",
            entity_id=str(wallet_id),
            details=f"payment_ref={payment_ref} amount={amount.to_str()} reason={reason}",
        )
        return ReleaseResult(
            payment_ref=payment_ref,
            wallet_id=wallet_id,
            released_amount=amount,
            reason=reason,
            available_after=available_after,
            held_after=held_after,
        )

    async def credit_commission(
        self,
        payment_ref: str,
        agent_wallet_id: int,
        amount: Money,
        *,
        payment_id: int | None = None,
    ) -> CommissionResult:
        domain = await self._load_domain(agent_wallet_id, for_update=True)
        domain.ensure_active()

        if await self._repo.has_operation(
            agent_wallet_id, OperationType.COMMISSION_CREDIT, payment_ref
        ):
            raise DuplicateLedgerOperationError(
                f"Commission already credited for payment_ref={payment_ref!r}."
            )

        if amount.to_decimal() == Decimal("0.00"):
            return CommissionResult(
                payment_ref=payment_ref,
                agent_wallet_id=agent_wallet_id,
                commission_amount=amount,
                available_after=domain.available,
            )

        entries = build_commission_entries(
            agent_wallet_id=agent_wallet_id,
            amount=amount,
            reference_id=payment_ref,
            payment_id=payment_id,
        )
        await self._repo.insert_entries(entries)
        available_after, _ = await self._repo.get_balances(agent_wallet_id)

        await self._record_audit(
            action="AGENT_COMMISSION_CREDIT",
            entity_id=str(agent_wallet_id),
            details=f"payment_ref={payment_ref} commission={amount.to_str()}",
        )
        return CommissionResult(
            payment_ref=payment_ref,
            agent_wallet_id=agent_wallet_id,
            commission_amount=amount,
            available_after=available_after,
        )
