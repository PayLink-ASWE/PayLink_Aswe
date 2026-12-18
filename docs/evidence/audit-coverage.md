# PayLink Audit Coverage Evidence

**Requirement (Student Brief):** "100% of money movements and admin actions have an audit record with who/when/why", proven by a database query plus a test assertion.

## Capture Metadata

- **Measured At (UTC):** `2026-12-18 13:32:05.415063` (PostgreSQL `now() AT TIME ZONE 'UTC'`)
- **Git HEAD:** `94a1026c1b67325e1c0d9b94762b5df07b33c375`
- **Database Service:** `paylink_aswe-db-1` (`paylink`, PostgreSQL via `docker compose exec -T db psql -U paylink -d paylink`)
- **Automated Integration Test:** `tests/integration/test_audit_coverage_pg.py` (`2 passed`)

## Read-Only Database Queries Executed

```sql
SELECT now() AT TIME ZONE 'UTC' AS measured_at_utc;

SELECT action, entity_name, count(*) AS audit_rows, min(created_at) AS first_seen_utc, max(created_at) AS last_seen_utc
FROM audit_log
GROUP BY action, entity_name
ORDER BY audit_rows DESC, action;

SELECT count(*) AS total_ledger_entries,
       count(*) FILTER (
         WHERE NOT EXISTS (
           SELECT 1 FROM audit_log a
           WHERE a.entity_name = 'wallet'
             AND a.entity_id = l.wallet_id::text
             AND position(l.reference_id in coalesce(a.change_details, '')) > 0
         )
       ) AS ledger_entries_without_audit
FROM ledger_entries l;

SELECT l.operation_type,
       count(*) AS total_entries,
       count(*) FILTER (
         WHERE NOT EXISTS (
           SELECT 1 FROM audit_log a
           WHERE a.entity_name = 'wallet'
             AND a.entity_id = l.wallet_id::text
             AND position(l.reference_id in coalesce(a.change_details, '')) > 0
         )
       ) AS without_matching_audit
FROM ledger_entries l
GROUP BY l.operation_type
ORDER BY l.operation_type;

SELECT count(*) AS total_payments,
       count(*) FILTER (
         WHERE NOT EXISTS (
           SELECT 1 FROM audit_log a
           WHERE a.entity_name = 'payment'
             AND a.entity_id = p.payment_reference
         )
       ) AS payments_without_any_audit
FROM payments p;

SELECT count(*) AS total_state_transitions,
       count(*) FILTER (
         WHERE NOT EXISTS (
           SELECT 1 FROM audit_log a
           WHERE a.entity_name = 'payment'
             AND a.entity_id = p.payment_reference
         )
       ) AS transitions_on_payments_without_any_audit
FROM payment_state_history h
JOIN payments p ON p.id = h.payment_id;

SELECT h.to_state,
       h.transition_event,
       count(*) AS transition_rows,
       count(*) FILTER (
         WHERE EXISTS (
           SELECT 1 FROM audit_log a
           WHERE a.entity_name = 'payment'
             AND a.entity_id = p.payment_reference
             AND a.action = CASE h.to_state
               WHEN 'FundsHeld' THEN 'PAYMENT_FUNDS_HELD'
               WHEN 'SentToBiller' THEN 'PAYMENT_SENT_TO_BILLER'
               WHEN 'Completed' THEN 'PAYMENT_COMPLETED'
               WHEN 'Rejected' THEN 'PAYMENT_REJECTED'
               WHEN 'Refunded' THEN CASE WHEN h.transition_event = 'HOLD_RELEASED' THEN 'PAYMENT_REFUNDED' ELSE 'PAYMENT_RECOVERY_REFUNDED' END
               WHEN 'Unknown' THEN 'PAYMENT_UNKNOWN'
               ELSE '__NONE__'
             END
         )
       ) AS transitions_with_state_specific_audit,
       count(*) FILTER (
         WHERE NOT EXISTS (
           SELECT 1 FROM audit_log a
           WHERE a.entity_name = 'payment'
             AND a.entity_id = p.payment_reference
             AND a.action = CASE h.to_state
               WHEN 'FundsHeld' THEN 'PAYMENT_FUNDS_HELD'
               WHEN 'SentToBiller' THEN 'PAYMENT_SENT_TO_BILLER'
               WHEN 'Completed' THEN 'PAYMENT_COMPLETED'
               WHEN 'Rejected' THEN 'PAYMENT_REJECTED'
               WHEN 'Refunded' THEN CASE WHEN h.transition_event = 'HOLD_RELEASED' THEN 'PAYMENT_REFUNDED' ELSE 'PAYMENT_RECOVERY_REFUNDED' END
               WHEN 'Unknown' THEN 'PAYMENT_UNKNOWN'
               ELSE '__NONE__'
             END
         )
       ) AS transitions_without_state_specific_audit
FROM payment_state_history h
JOIN payments p ON p.id = h.payment_id
GROUP BY h.to_state, h.transition_event
ORDER BY transition_rows DESC, h.to_state;

SELECT status, count(*) AS notification_rows
FROM notifications
GROUP BY status
ORDER BY status;
```

## Measured PostgreSQL Output (Verbatim)

```text
      measured_at_utc       
----------------------------
 2026-12-18 13:32:05.415063
(1 row)

         action          | entity_name | audit_rows |        first_seen_utc         |         last_seen_utc         
-------------------------+-------------+------------+-------------------------------+-------------------------------
 WALLET_HOLD             | wallet      |       2217 | 2026-12-17 01:37:43.259515+00 | 2026-12-18 08:29:32.216113+00
 PAYMENT_FUNDS_HELD      | payment     |       2190 | 2026-12-17 01:44:32.880824+00 | 2026-12-18 08:29:32.216113+00
 WALLET_SETTLE           | wallet      |       2187 | 2026-12-17 01:37:43.259515+00 | 2026-12-18 08:29:34.486385+00
 PAYMENT_COMPLETED       | payment     |       2169 | 2026-12-17 01:44:32.880824+00 | 2026-12-18 08:29:34.486385+00
 WALLET_CREATED          | wallet      |       1411 | 2026-12-15 09:56:45.754007+00 | 2026-12-18 08:28:27.637774+00
 CUSTOMER_REGISTERED     | user        |       1401 | 2026-12-15 09:56:45.754007+00 | 2026-12-18 08:28:27.637774+00
 WALLET_TOPUP            | wallet      |       1398 | 2026-12-15 09:56:50.333718+00 | 2026-12-18 08:28:27.946113+00
 CUSTOMER_VERIFIED       | user        |       1128 | 2026-12-15 09:56:50.034499+00 | 2026-12-18 08:28:27.760087+00
 PAYMENT_SENT_TO_BILLER  | payment     |        662 | 2026-12-17 15:51:15.899508+00 | 2026-12-18 08:29:32.216113+00
 PAYMENT_REJECTED        | payment     |        190 | 2026-12-17 11:28:33.032558+00 | 2026-12-17 17:33:27.110791+00
 AGENT_COMMISSION_CREDIT | wallet      |         60 | 2026-12-17 12:32:30.431404+00 | 2026-12-18 01:31:28.788878+00
 ACCOUNT_BLOCKED         | user        |         31 | 2026-12-17 11:28:33.032558+00 | 2026-12-17 12:02:18.680067+00
 PAYMENT_UNKNOWN         | payment     |         18 | 2026-12-17 15:51:40.383044+00 | 2026-12-18 01:31:18.151233+00
 WALLET_HOLD_RELEASE     | wallet      |         12 | 2026-12-17 01:37:44.287187+00 | 2026-12-18 07:25:20.107078+00
 PAYMENT_REFUNDED        | payment     |          3 | 2026-12-17 17:39:03.650868+00 | 2026-12-18 07:25:20.107078+00
(15 rows)

 total_ledger_entries | ledger_entries_without_audit 
----------------------+------------------------------
                10182 |                            0
(1 row)

  operation_type   | total_entries | without_matching_audit 
-------------------+---------------+------------------------
 COMMISSION_CREDIT |            60 |                      0
 FEE_CHARGE        |          2169 |                      0
 HOLD_RELEASE      |             6 |                      0
 PAYMENT_HOLD      |          4380 |                      0
 PAYMENT_SETTLE    |          2169 |                      0
 TOPUP             |          1398 |                      0
(6 rows)

 total_payments | payments_without_any_audit 
----------------+----------------------------
           2380 |                          0
(1 row)

 total_state_transitions | transitions_on_payments_without_any_audit 
-------------------------+-------------------------------------------
                    9137 |                                         0
(1 row)

   to_state   |  transition_event  | transition_rows | transitions_with_state_specific_audit | transitions_without_state_specific_audit 
--------------+--------------------+-----------------+---------------------------------------+------------------------------------------
 Initiated    | PAYMENT_INITIATED  |            2380 |                                     0 |                                     2380
 FundsHeld    | HOLD_FUNDS         |            2190 |                                  2190 |                                        0
 SentToBiller | DISPATCH_TO_BILLER |            2184 |                                   662 |                                     1522
 Completed    | BILLER_CONFIRMED   |            2169 |                                  2169 |                                        0
 Rejected     | PAYMENT_REJECTED   |             190 |                                   190 |                                        0
 Unknown      | BILLER_TIMEOUT     |              18 |                                    18 |                                        0
 Failed       | BILLER_FAILED      |               3 |                                     0 |                                        3
 Refunded     | HOLD_RELEASED      |               3 |                                     3 |                                        0
(8 rows)

 status  | notification_rows 
---------+-------------------
 PENDING |                14
 SENT    |              3484
(2 rows)
```

## Summary & Documented Gaps

1. **Ledger Coverage:** `10,182 / 10,182` `ledger_entries` rows (`0` missing) have a matching `wallet` audit row referencing their `reference_id` (`WALLET_TOPUP`, `WALLET_HOLD`, `WALLET_SETTLE`, `WALLET_HOLD_RELEASE`, `AGENT_COMMISSION_CREDIT`).
   - *Design detail:* `FEE_CHARGE` (`2,169` entries) shares the single `WALLET_SETTLE` audit row (`details="payment_ref=... bill=... fee=..."`) rather than writing a separate fee-specific audit action.
2. **Payment Entity Coverage:** `2,380 / 2,380` `payments` rows (`0` missing) and `9,137 / 9,137` `payment_state_history` transitions (`0` on unaudited payments) belong to payments with `audit_log` records.
3. **Identified State-Transition & Functional Gaps (Not Hidden):**
   - `Initiated` (`2,380` transitions): `PaymentAggregate.create_new` records `payment_state_history`, but does not emit a dedicated `PAYMENT_INITIATED` audit row.
   - `Failed` (`3` transitions): when a biller rejects a payment, the immediate subsequent release emits `PAYMENT_REFUNDED` + `WALLET_HOLD_RELEASE`, while `Failed` itself does not emit a dedicated `PAYMENT_FAILED` audit row.
   - Historical `SentToBiller` (`1,522` earlier transitions vs `662` audited since `2026-12-17 15:51:15+00`): pre-fix load runs occurred before `PAYMENT_SENT_TO_BILLER` auditing was added; current code audits every `SentToBiller` transition (`662` rows).
   - Code paths verified as missing audit calls during code inspection: wallet-error `Rejected` branch in `app/modules/payments/service.py` (L660-668), `biller_reference` update on `BillerOutcome.ACCEPTED`, intermediate failed `Unknown` retry increments in `app/modules/payments/retry.py`, `POST /accounts/login` (`authenticate`), invalid callback `401`/`400` rejections, `ReconciliationRepository.set_review_status`, and `NotificationConsumer` delivery failures (`UNDELIVERED`).
   - Admin endpoints (`fee_rule.created`, `fee_rule.updated`, `reconciliation.run`, `biller.*`, `biller_service.*`) and `support` endpoints (`support.payment_viewed`, `ACCOUNT_BLOCKED`, `ACCOUNT_UNBLOCKED`) audit with `actor_id`, `actor_role`, `created_at`, and non-blank `change_details`, though those admin actions were exercised in the automated PG/API tests (whose synthetic rows are cleaned up after test execution) rather than left in the shared dev database snapshot.
4. **Append-Only Immutability:** `AuditRepository` and `AuditService` expose no update/delete methods, and no non-test module under `app/` executes `UPDATE`, `DELETE`, or `TRUNCATE` on `audit_log`.
