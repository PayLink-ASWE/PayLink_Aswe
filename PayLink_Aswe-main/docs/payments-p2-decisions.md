# P2 Payments — Implementation Decisions

These are implementation assumptions used to proceed where the Phase 1/Phase 2 materials leave a team decision open. They are not presented as verbatim Student Brief requirements and should be confirmed by the team.

| Topic | Implemented choice | Basis / impact |
|---|---|---|
| Idempotency scope | Globally unique `Idempotency-Key` | Preserves the existing unique constraint on `payments.idempotency_key`; a SHA-256 request fingerprint distinguishes replay from key reuse with a different payload. |
| Biller timeout | 10 seconds | Matches the configured timeout and lifecycle description. HC-2's 12-second mock response is treated as the test case that exceeds that timeout. |
| Unknown retry | Query status after 1, 5, and 15 minutes; never repeat payment POST | Matches the roadmap; funds remain held after all three unresolved checks and `next_retry_at` becomes null for reconciliation. |
| Daily limit amount | `bill_amount` | The existing Fraud contract exposes `bill_amount` as the daily-limit amount. This remains a team assumption until confirmed. |
| Velocity attempts | Count all persisted payment attempts, including rejected attempts | Conservative abuse-prevention interpretation; the brief/roadmap flags the exact counting basis as unresolved. |
| Rounding | Keep `ROUND_HALF_EVEN` | Reuses the existing `app.core.money.DEFAULT_ROUNDING`; no competing rule was confirmed in the inspected source. |
| Completion atomicity | Wallet settlement, agent commission credit, and payment transition share the same SQLAlchemy session transaction | Prevents commission without successful settlement or payment completion without settlement. The biller network call remains outside DB transactions. |
| Failed biller result | Release the hold, then transition `Failed` → `Refunded` | Matches the payment lifecycle: Refunded records the returned hold; it is not a second completed-payment refund workflow. |
| Payment amount confirmation | Re-inquire with the biller before creating/holding the payment and reject if the confirmed amount differs | Prevents a client-supplied amount from silently replacing the current biller amount. |

## Not included in P2

- Callback signature verification and callback-event deduplication remain P3 responsibilities. P2 implements `PaymentResultPort.apply_provider_result` for the verified result handoff.
- Wallet locking/concurrency and Fraud Chain rules remain P1 responsibilities; P2 calls their public services/contracts.
- Manual refund requests for an already Completed payment remain outside this automatic failed-payment hold-release flow.
- Durable transactional outbox and notification delivery/retry remain P4 integration work.
- Startup/periodic recovery releases a `FundsHeld` payment only when it is older than 60 seconds and still has no dispatch timestamp; this is distinct from `Unknown`, which is never auto-refunded.

## Remaining integration requirements

- Configure `ELECTROCO_BASE_URL`, `AQUACO_BASE_URL`, and/or `TOPUPNET_BASE_URL` for adapters in the application environment.
- P3 must wire its callback adapter and persistent deduplicator before the TopUpNet callback route can operate end-to-end.
- The current API layer does not add authentication because the repository's existing account/wallet APIs do not yet expose an authenticated-principal dependency. Before production/demo use, bind `wallet_id` and optional `agent_id` to the authenticated actor rather than trusting request-body identity fields.
