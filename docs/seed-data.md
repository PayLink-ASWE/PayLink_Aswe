# PayLink Default Catalog & Fee Seed Data (P3 Task 02)

This document describes the repeatable seed mechanism for the biller catalog and
default fee rate card.

## 1. Why a seed command instead of an Alembic data migration?

The project keeps Alembic migrations schema-only. Default billers, services, and
fee rules are environment/configuration data, not schema:

- A fresh database needs reference data, but a production database may already
  have admin-managed rows.
- A data migration would run automatically during `alembic upgrade head` and
  could insert or alter business configuration without an explicit operator
  action.
- An idempotent command can be re-run after a restore, a new environment, or a
  failed partial seed, and it can be run independently of schema upgrades.

The command is `python -m scripts.seed_catalog`. It only inserts missing rows;
it never updates, re-activates, or deletes existing rows.

## 2. Seeded billers and services

| Biller | Category | Protocol | Service code | Service name | Min | Max |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: |
| `ELECTROCO` | `ELECTRICITY` | `REST_JSON` | `POSTPAID_ELECTRICITY` | Postpaid Electricity | 5.00 EGP | 10,000.00 EGP |
| `AQUACO` | `WATER` | `SOAP_XML` | `WATER_BILL` | Water Bill | 5.00 EGP | 10,000.00 EGP |
| `TOPUPNET` | `MOBILE` | `REST_ASYNC` | `PREPAID_TOPUP` | Prepaid Mobile Top-Up | 5.00 EGP | 10,000.00 EGP |

Each service has exactly one required identifier field, so the existing
`customer_account_number` input is validated against that field:

| Service | Field key | Label | Input type | Regex |
| :--- | :--- | :--- | :--- | :--- |
| `POSTPAID_ELECTRICITY` | `meter_number` | Electricity Meter Number | `NUMERIC` | `^\d{8,12}$` |
| `WATER_BILL` | `water_account_number` | Water Account Number | `NUMERIC` | `^\d{8,12}$` |
| `PREPAID_TOPUP` | `mobile_number` | Mobile Number | `TEXT` | `^01[0125]\d{8}$` |

All amount values are `Decimal`, never `float`.

## 3. Seeded fee rules

Fee rules are attached at biller level (one active biller-wide rule per biller):

| Biller / category | Strategy | Configuration |
| :--- | :--- | :--- |
| `ELECTROCO` / Electricity | `FIXED` | 2.50 EGP |
| `AQUACO` / Water | `FIXED` | 2.50 EGP |
| `TOPUPNET` / Mobile | `PERCENTAGE` | 1.5% (`0.0150`), minimum 1.00 EGP |
| Internet (when an Internet biller exists) | `TIERED` | 2.00 EGP at or below 200.00 EGP; 4.00 EGP above 200.00 EGP |

## 4. Internet representation

The current `fee_rules` schema scopes a rule by `biller_id` and/or `service_id`.
It has no `category` column. Therefore an Internet-only rule cannot be stored
safely as a global rule: the repository's fallback chain would apply it to any
biller that has no biller-specific rule.

Internet is not represented by a seeded biller today. The seeder therefore:

1. Looks for an existing biller whose `category` is `INTERNET`.
2. If one exists, attaches the tiered Internet rule to it (biller level).
3. If none exists, skips the rule and prints an explanatory note instead of
   inserting a global tiered rule that would charge unrelated categories an
   Internet fee.

To add Internet support, create an Internet biller (for example `NETCO` with
`category=INTERNET` and a protocol supported by the catalog) and its service(s),
then re-run `python -m scripts.seed_catalog`. The tiered rule will be added once.

## 5. Demo promotion decision

The `fee_rules` model and `PromotionFeeStrategy` support promotional waivers,
including promotional windows. No demo promotion is seeded by default:

- An active promotion would change a default category fee (for example, zero the
  water fee) and make the required default-fee verification non-deterministic.
- The brief does not designate which biller/category/window the demo promotion
  should use, so guessing would invent business configuration.

An operator can add a promotional rule through the same model later; the seeder's
non-overwrite rule means it will not replace it.

## 6. Idempotency and admin-managed configuration

- A biller is created only when its normalized `biller_code` is absent.
- A service is created only when `(biller_id, service_code)` is absent.
- A fee rule is created only when the exact scope `(biller_id, service_id)` has
  no rule, regardless of the existing rule's status.
- Existing billers, services, and rules are never updated. If an admin renames a
  biller, disables a service, or changes a fee, re-running the seed leaves those
  changes intact.
- Re-running the command prints `Total rows created: 0` when nothing is missing.

## 7. Running and verifying

```powershell
# Requires POSTGRES_HOST / POSTGRES_DB / POSTGRES_USER / POSTGRES_PASSWORD
# (or DATABASE_URL) after `alembic upgrade head`.
python -m scripts.seed_catalog
```

Verify with SQL:

```sql
SELECT biller_code, name, category, protocol, status FROM billers ORDER BY biller_code;
SELECT b.biller_code, s.service_code, s.min_amount, s.max_amount, s.required_fields_spec
FROM biller_services s JOIN billers b ON b.id = s.biller_id ORDER BY b.biller_code;
SELECT b.biller_code, f.fee_type, f.fixed_amount, f.percentage_rate, f.min_fee,
       f.tier_threshold, f.tier_below_fee, f.tier_above_fee
FROM fee_rules f LEFT JOIN billers b ON b.id = f.biller_id ORDER BY f.id;
```

The automated coverage is split deliberately:

- `app/modules/catalog/tests/test_seed.py`, `app/modules/fees/tests/test_default_fee_configuration.py`, and
  `tests/api/test_catalog_inquiry_e2e.py` use deterministic in-memory doubles and
  the in-process mock billers.
- `tests/integration/test_catalog_seed_pg.py` runs the seed and inquiry against
  real PostgreSQL when `POSTGRES_*` or `DATABASE_URL` is configured, and is
  skipped otherwise.
