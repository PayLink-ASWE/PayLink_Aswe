# Test Coverage Evidence

## Purpose
Record the real local run of the CI test/coverage commands for PayLink.
Factual only; this is not a GitHub Actions run.

## Environment
- Date/time (local): 2026-12-20 21:37:31 +02:00
- OS: Windows (local workspace)
- Python: Python 3.12.7 (`.venv312\Scripts\python.exe`)
- DB: PostgreSQL via Docker Compose service `db` on host port 5433 (`POSTGRES_HOST=localhost`, `POSTGRES_PORT=5433`, `POSTGRES_DB=paylink`, `POSTGRES_USER=paylink`, `POSTGRES_PASSWORD=paylink`)
- Git HEAD: `b886b863b6687ddedcd706a97ad5e292742fbb38`
- Tracked files modified before run: no (only pre-existing untracked evidence/load-test files and `docs/quality-analysis.md` were present; see `git status --short` captured before run)

## Commands run (CI order; from `.github/workflows/ci.yml`)
CI also installs deps and builds Docker image; those were not rerun here (no new deps, no Docker build requested). Commands run:
1. `ruff check .`
2. `alembic upgrade head`
3. `alembic check`
4. `python -m pytest --cov=app --cov-report=term-missing`
5. Domain gate: `DOMAIN_FILES=$(python -c "import configparser; c = configparser.ConfigParser(); c.read('.coveragerc'); print(','.join(c['domain']['files'].split()))")` then `coverage report --include="$DOMAIN_FILES" --fail-under=70`

Environment for commands 2-5: `PYTHONPATH=.`, `POSTGRES_HOST=localhost`, `POSTGRES_PORT=5433`, `POSTGRES_HOST_PORT=5433`, `POSTGRES_DB=paylink`, `POSTGRES_USER=paylink`, `POSTGRES_PASSWORD=paylink`.

## Results

| Command | Result | Exit |
|---|---|---:|
| `ruff check .` | All checks passed! | 0 |
| `alembic upgrade head` | Succeeded (PostgresqlImpl; "Will assume transactional DDL"; no new upgrade output) | 0 |
| `alembic check` | No new upgrade operations detected. | 0 |
| `python -m pytest --cov=app --cov-report=term-missing` | 420 passed, 0 failed, 0 skipped, 0 errors, 2 warnings in 555.22s (0:09:15) | 0 |
| `coverage report --include="$DOMAIN_FILES" --fail-under=70` | TOTAL 1357 stmts, 70 miss, 95% (gate >=70% passed) | 0 |

Pytest totals (from coverage table): `TOTAL 11895 896 92%`.

Warnings (pytest): 2 warnings (`DeprecationWarning` from `opentelemetry._logs` via fastapi telemetry; `StarletteDeprecationWarning` about `httpx`/starlette testclient). No test failures/errors.

## Per-file domain coverage table (`.coveragerc [domain]`)

| File | Stmts | Miss | Cover | Missing |
|---|---:|---:|---:|---|
| `app\core\event_bus.py` | 88 | 3 | 97% | 19, 110, 139 |
| `app\core\money.py` | 119 | 7 | 94% | 55, 99, 167, 169, 196, 218-219 |
| `app\modules\accounts\domain.py` | 50 | 3 | 94% | 58, 94, 96 |
| `app\modules\audit\service.py` | 37 | 0 | 100% |  |
| `app\modules\catalog\domain.py` | 111 | 6 | 95% | 38, 58, 84, 87, 162, 178 |
| `app\modules\fees\strategies.py` | 98 | 2 | 98% | 184, 213 |
| `app\modules\fraud\chain.py` | 12 | 0 | 100% |  |
| `app\modules\fraud\rules.py` | 85 | 0 | 100% |  |
| `app\modules\notifications\retry.py` | 30 | 0 | 100% |  |
| `app\modules\payments\domain.py` | 129 | 10 | 92% | 38, 83, 85, 87, 89, 93, 97, 163, 172, 304 |
| `app\modules\payments\idempotency.py` | 35 | 1 | 97% | 21 |
| `app\modules\payments\retry.py` | 162 | 22 | 86% | 86, 104, 159, 162, 164, 172-173, 189, 192, 246, 269-271, 327, 329-335, 340, 351 |
| `app\modules\payments\states.py` | 112 | 0 | 100% |  |
| `app\modules\reconciliation\importer.py` | 79 | 11 | 86% | 61, 65-66, 79-81, 113-114, 160-167 |
| `app\modules\reconciliation\matcher.py` | 82 | 1 | 99% | 208 |
| `app\modules\reconciliation\report.py` | 31 | 0 | 100% |  |
| `app\modules\wallet\domain.py` | 46 | 2 | 96% | 46, 84 |
| `app\modules\wallet\ledger.py` | 51 | 2 | 96% | 33, 206 |
| **TOTAL** | **1357** | **70** | **95%** |  |

Domain gate (`--fail-under=70`): **PASS** (95%).

## Files below 70% outside the domain set
- `app\modules\accounts\repository.py` 62%
- `app\modules\biller_integration\adapters\testbiller\adapter.py` 55%
- `app\modules\biller_integration\callback_deduplication.py` 67%
- `app\modules\catalog\repository.py` 65%

## Limitations
- Measured locally on Windows, not in GitHub Actions; the CI workflow run is authoritative.
- Tests requiring PostgreSQL ran against the local Docker Compose `db` service on host port 5433.
- CI also runs dependency install and Docker image build; not rerun here.
- No command failed and no test was edited/skipped. Two pytest warnings were emitted (see Results).
- Coverage artifacts: `.coverage` (94208 bytes) was created by pytest-cov and is present in the working tree; `.coveragerc` was already present. `htmlcov/` and `coverage.xml` were not created. `.coverage` did not appear in `git status --short` 

