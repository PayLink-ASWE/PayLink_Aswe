# Strategy Pattern �?" Service Fee Calculation

**Owner:** P3 (Fees)
**Implementation:**
[`app/modules/fees/strategies.py`](../../app/modules/fees/strategies.py),
[`app/modules/fees/service.py`](../../app/modules/fees/service.py),
[`app/modules/fees/contracts.py`](../../app/modules/fees/contracts.py)
**Requirements:** FR-15, FR-16, FR-24, US-08, US-18

---

## 1. Pattern and why it is used here

PayLink charges different service fees per category and biller: a flat 2.50 EGP
for electricity/water, a percentage with a floor for mobile top-ups, two tiers
for internet, and time-boxed promotional waivers. Encoding that as one
`if fee_type == ...` block inside `FeeService` would make every new pricing
model a change to shared orchestration code.

The Strategy pattern moves each calculation into its own class behind a common
interface. `FeeService` resolves the applicable rule, picks the strategy, and
returns a normalized `FeeQuoteResult`; `PaymentService` sees only `FeePort`.
Adding a pricing model means adding one strategy class, not editing payments.

---

## 2. The strategy interface

```python
@runtime_checkable
class FeeStrategy(Protocol):
    @property
    def strategy_type(self) -> FeeStrategyType: ...

    def calculate(
        self, bill_amount: Money, rule: FeeRuleSpec, *,
        quoted_at: datetime | None = None,
    ) -> Money: ...
```

`Money` (P1, `app/core/money.py`) is an immutable exact EGP value with at most
two decimals. Calculated multiplication is rounded using
`Money.multiply`/`from_calculated` (ROUND_HALF_EVEN by default); floats and
booleans are rejected at the boundary.

`FeeRuleSpec` is a frozen, ORM-independent snapshot of an active fee rule
(strategy type, fixed/percentage/min/tier fields, promo window, status).

---

## 3. Concrete strategies

| `FeeStrategyType` | Class | Calculation | Validation |
|---|---|---|---|
| `FIXED` | `FixedFeeStrategy` | `fixed_amount` | `fixed_amount` required, `>= 0` |
| `PERCENTAGE` | `PercentageFeeStrategy` | `bill * percentage_rate`, floored at `min_fee` | `0 <= rate <= 1`, `min_fee >= 0` |
| `TIERED` | `TieredFeeStrategy` | `tier_below_fee` when `bill <= tier_threshold`, else `tier_above_fee` | all three fields required; threshold `> 0`; fees `>= 0` |
| `PROMOTION` | `PromotionFeeStrategy` | `0.00 EGP` while the promo window is active | raises if the window is not active at `quoted_at` |

Missing or invalid configuration raises `FeeConfigurationError`; it is never
silently treated as a zero fee.

### Promotion handling

`is_promotion_active(rule, quoted_at)`:

- normalizes naive datetimes to UTC and converts aware values to UTC;
- raises `FeeConfigurationError` if `promo_start_date > promo_end_date`;
- treats both window boundaries as inclusive;
- returns `False` when the rule is not promotional.

`FeeRepository._select_rule_for_scope` gives an active promotional rule priority
over a standard rule at the same scope, but ignores promotional rules outside
their window so an expired promo never shadows a valid standard rule.

---

## 4. Service and registry

`FeeService.quote(FeeQuoteRequest)`:

1. calls `FeeRepositoryProtocol.get_active_rule(biller_code, service_code,
   quoted_at)`;
2. raises `FeeRuleNotFoundError` when no active rule applies;
3. computes `promo_active`; selects `PROMOTION` when active, otherwise the
   rule's own strategy;
4. calls `strategy.calculate(bill, rule, quoted_at=...)`;
5. returns `FeeQuoteResult(bill_amount, fee_amount, total_amount, currency,
   applied_strategy, applied_rule_id, is_promotional)`.

`FeeQuoteResult` re-validates `total_amount == bill_amount + fee_amount` and
rejects non-positive bills or negative fees.

`FeeStrategyRegistry` maps `FeeStrategyType -> FeeStrategy` and supports
`register`, `get` (raises `NotImplementedError` when unregistered) and
`registered_types`. `build_default_strategy_registry()` installs all four
strategies.

### Rule precedence

`SqlAlchemyFeeRepository.get_active_rule` resolves, in order:

1. **service-specific** rules (`service_id` matches),
2. **biller-specific** rules (`biller_id` matches, no `service_id`),
3. **global** rules (no `biller_id`, no `service_id`).

Only `status == "ACTIVE"` rules are considered; newer rows win at equal scope.

---

## 5. Seeded rate card

See [`docs/seed-data.md`](../seed-data.md) for the authoritative table. In
short: ElectroCo and AquaCo are `FIXED 2.50 EGP`; TopUpNet is
`PERCENTAGE 1.5%` with a `1.00 EGP` floor; a future Internet biller receives
`TIERED 2.00 / 4.00 EGP` around a `200.00 EGP` threshold. No promotion is seeded,
so default-fee assertions stay deterministic.

---

## 6. Tests that prove it

| Evidence | Location |
|---|---|
| All four strategies satisfy the protocol | `app/modules/fees/tests/test_fee_strategies.py` |
| Fixed/percentage/tiered/promotion boundaries, invalid config | same file |
| `FeeService` rejects invalid input and missing rules | same file |
| Public contract/DTO invariants | `app/modules/fees/tests/test_fee_contracts.py` |
| Seeded rate card through the real service | `app/modules/fees/tests/test_default_fee_configuration.py` |
| PostgreSQL rule precedence | `app/modules/fees/tests/test_fee_repository_db.py` |
| End-to-end catalog + fee + inquiry | `tests/api/test_catalog_inquiry_e2e.py` |

---

## 7. Extending the pattern

**Add a pricing model (e.g. "first N free, then percentage"):**

1. Add the identifier to `FeeStrategyType`.
2. Add the configuration fields to `FeeRuleSpec` and the `fee_rules` table
   (schema migration) plus admin DTOs.
3. Implement a class with `strategy_type` and `calculate`, raising
   `FeeConfigurationError` for incomplete configuration.
4. Register it in `build_default_strategy_registry()`.
5. Add boundary tests (zero, floor, threshold, rounding) and a seed rule only if
   the business rate card actually calls for it.

**Change a rate without redeploy:** update the `fee_rules` row. `FeeService`
reads the rule per quote, so no code changes and no restart are required
(FR-24).

---

## 8. Limitations

- Percentage rounding uses the project-wide `ROUND_HALF_EVEN`; the brief does
  not mandate a different mode.
- A promotion with `is_promotional=True` but no window is treated as a permanent
  waiver by `is_promotion_active` (no dates means always active). Only seed a
  promotion when that is intended.
- The fee rate card is biller/service scoped; there is no category column in
  `fee_rules`, so category-only pricing is expressed by attaching the rule to a
  representative biller (see `docs/seed-data.md` §4).
