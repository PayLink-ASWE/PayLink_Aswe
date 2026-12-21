# PayLink Quality Analysis (Phase 2)

Evidence only; sources cited inline.

## 1. Performance (trade-offs)
One Windows 11 Pro laptop (i7-7820HQ, 4 cores/8 logical, about 16 GB RAM), Docker Desktop 29.7.2/WSL2 (8 CPUs, 7.681GiB), mock billers, open-loop fixed schedule, `AQUACO/WATER_BILL`, 5.00, `--max-in-flight 200`, 60 s, git `6467f5e` (`docs/load-test-report.md`).

| Run | Rate/timeout | 2xx/sent | Success | Achieved req/s | p50 s | p95 s | max s |
|---|---:|---:|---:|---:|---:|---:|---:|
| Run 1 | 1 / 15 s | 10/60 | 16.67% | 0.80 | 18.814 | 25.129 | 25.909 |
| Run 5 | 2 / 45 s | 120/120 | 100.00% | 1.76 | 6.591 | 15.991 | 19.192 |

Runs 2-4 (0.5/1/1.5 req/s, 45 s): 100.00% (30/30, 60/60, 90/90; p95 3.504/2.943/7.102 s; achieved 0.51/0.99/1.44). Highest rate tested with >=99% success: 2 req/s scheduled (1.76 achieved, p95 15.991 s); higher rates were not tested, so the ceiling above 2 req/s is not measured. 100 payments/s NFR target **not met** (best 1.76 achieved vs 100) (`docs/load-test-report.md`).

Run 1 used a 15 s client timeout and 50/60 requests timed out client-side because observed latency (p50 18.814 s) exceeded it; all 60 payments completed server-side (0 Unknown, no deadlock, no QueuePool errors). Run 1 latency was far higher than Run 3 at the same 1 req/s with a 45 s timeout (Run 3 p50 1.731 s, p95 2.943 s; Run 1 10.9x p50, 8.5x p95, computed from report values), so timeout alone does not explain it. Cause not established; hypotheses (unproven): cold start after rebuild, machine contention (`docs/load-test-report.md`).
4 uvicorn workers, per-worker DB pool `DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=5`, `DB_POOL_TIMEOUT=30` (4x(10+5)=60 < Postgres max_connections 100) (`docker-compose.yml`, `docs/load-test-report.md`). Commit 848d0d8 (fix) commits hold+dispatch before the biller call, orders wallet locks and retries deadlocks before dispatch; its tests were committed first in 3b66c0a (tests only) (`git log --oneline`). Trade-off: lower deadlock/lost-hold risk, more transaction/state complexity.

## 2. Availability (trade-offs)
Exists: Compose healthchecks, `alembic upgrade head` before uvicorn, `docker compose up -d --build --wait --wait-timeout 180`; CD probes require 200 `{"status":"ok"}` on ports 8000/8001/8002/8003 (10 retries); manual rollback keeps `:previous` tags, CD preserves `paylink_aswe_pgdata` (`docker-compose.yml`, `.github/workflows/cd.yml`, `docs/deployment.md`).
Limits: single Windows host/runner + one DB, no HA/auto-failover/auto-rollback (`docs/deployment.md`, `docs/deployment-comparison.md`). Rollback drill partial: clean-clone deploy/health/alembic checks and downgrade/upgrade ran, but post-restore `/health`+`/api/v1/billers` probe ended with read timeout while container was healthy (`docs/evidence/rollback-drill.txt`, `docs/deployment.md`). In-process event bus (no outbox/broker); crash before handler completion can lose events; notifications at-most-once (`docs/adr/adr-004-event-evolution.md`). Hard crash after commit but before biller call can leave `SentToBiller` (mitigated where possible by post-dispatch move to `Unknown`; risk window remains; no Unknowns observed in measured runs) (`docs/load-test-report.md`, `848d0d8`).

## 3. Modifiability (trade-offs)
Hexagonal/modular boundaries (ports/adapters, strategy/observer/state) localize changes but add layers (`docs/adr/*`, `docs/patterns/`).
Whole commits are mixed: `8876200` 21 files, 1495+/88- (TopUpNet callbacks/migration/docker); `b36d7fa` 16 files, 1452+/31-. Counts below are scoped.
ElectroCo v2 (`8876200`): scoped to 6 files, 394+/4-, 2 new (`app/modules/biller_integration/adapters/electroco/v2.py`, `.../tests/test_electroco_v2.py`), 4 existing modified (`app/core/config.py`, `app/modules/biller_integration/__init__.py`, `.../electroco/__init__.py`, `app/modules/payments/router.py`) (`git show --stat 8876200 -- <paths>`). Real changes: `config.py` added ElectroCo/AquaCo/TopUpNet base URLs + ElectroCo v2 version/signing settings; `payments/router.py` replaced hardcoded biller base URLs with `settings.*_base_url` (`git show 8876200 -- ...router.py app/core/config.py`).
HC-8 extension mechanism (`b36d7fa`, not ElectroCo v2): within these paths 4 files, 631+/1- (`.../testbiller/__init__.py` new, `.../adapter.py` new, `app/modules/biller_integration/registry.py` new, `tests/hard_cases/test_hc8.py` modified) (`git show --stat b36d7fa -- <paths>`); proves the registry/adapter extension path. No change-request ticket artifact found.
Trade-off: new v2 adapter/test isolated, but `config.py` and `payments/router.py` also changed for URL/config wiring.

## 4. Decisions to revisit
- In-process bus vs outbox/broker: simple, but crash-loss/no cross-process fan-out; next outbox+relay then broker (`docs/adr/adr-004-event-evolution.md`).
- Pytest in runtime image: `requirements.txt` has `pytest==9.2.0`, Dockerfile installs them (`docs/deployment.md`); split dev/runtime deps.
- Manual rollback: avoids unsafe auto-downgrade, but slow/error-prone; add backward-compatible migration checks and rollback runbook verification (`docs/deployment.md`).
- Single-node DB/host: cheap/reproducible demo, no HA; managed Postgres + multi-instance app after outbox (`docs/deployment-comparison.md`).
- Reconciliation on demand only (admin API, no scheduler) (`docs/deployment.md`); add scheduled job with audit/alerting.

Test/coverage (local 2026-12-20, Python 3.12.7, DB 5433, git `b886b863b6687ddedcd706a97ad5e292742fbb38`, CI-order commands): domain 95% (1357 stmts, 70 miss), gate `--fail-under=70` PASS; total 92% (11895 stmts, 896 miss). 420 passed, 0 failed, 0 skipped, 0 errors, 2 warnings, 555.22s. Total includes test files located under `app/`; the gate metric is the domain figure (`.coveragerc`, `coverage report`, `docs/evidence/test-coverage.md`).
