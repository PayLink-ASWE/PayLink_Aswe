# PayLink Load Test Report (Official, delivered code)

## Purpose

Produce measured, reproducible load-test evidence for the delivered PayLink code on the local Windows Docker Desktop stack. This report records what was actually observed; it does not claim the NFR target is met. The Student Brief PDF is the source of truth: **100 payments/s is an NFR target to measure and report honestly**, not a result to claim.

## Environment (measured)

- Date: 2026-12-18 (local +02:00); evidence timestamps in UTC.
- Git HEAD at all runs: `6467f5e` (`git --no-pager rev-parse --short HEAD`; also recorded by the load-test script as `git_commit: 6467f5e`).
- Container state: `docker compose ps` showed `app`, `db`, `electroco`, `aquaco`, `topupnet` all Up/healthy, with `POSTGRES_HOST_PORT=5433` and `COMPOSE_PROJECT_NAME=paylink_aswe`. `git --no-pager status --short app/` was empty before these runs, so the stack was built from the committed tree; no container rebuild/restart was performed for the 45 s runs.
- Machine: Windows 11 Pro (10.0.26300, Build 26300), Intel(R) Core(TM) i7-7820HQ CPU @ 2.90GHz (4 cores / 8 logical processors), total physical RAM 17,023,725,568 bytes (16,235 MB reported by `systeminfo`).
- Docker Desktop (`docker info`): Server Version `29.7.2`, OSType `linux`, Kernel `6.18.33.2-microsoft-standard-WSL2`, Name `docker-desktop`, CPUs `8`, Total Memory `7.681GiB`.
- Compose/runtime settings that matter (`docker-compose.yml` / `docker compose config`): app command `alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4`; `DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=5`, `DB_POOL_TIMEOUT=30` (per worker; 4 * (10+5)=60 connections < Postgres max_connections 100). Postgres `postgres:16-alpine`, host port 5433 (dev default in compose is `${POSTGRES_HOST_PORT:-5432}`); DB/user `paylink`/`paylink` (dev defaults).
- No new dependencies. Venv `.venv312`, `PYTHONPATH=.`. No real secrets added; DB env vars for the script's seeder were local dev defaults (`POSTGRES_HOST=localhost`, `POSTGRES_PORT=5433`, `POSTGRES_DB=paylink`, `POSTGRES_USER=paylink`, `POSTGRES_PASSWORD=paylink`).

## Tool change for this report

- `scripts/load_test.py` now has `--timeout` (float seconds, default `15.0`, validated `> 0`) to configure the httpx client timeout; this is passed to `httpx.Timeout(args.timeout)` and recorded in JSON (`client_timeout_seconds`) and Markdown (`Client timeout (s)`). Existing default behaviour is unchanged.
- Minimal test coverage added in `tests/unit/test_load_test_stats.py` for the default, explicit 45 s, invalid timeout, and Markdown recording.
- `ruff check .` passed; `python -m pytest tests/unit/test_load_test_stats.py -q` passed (6 tests).

## Method

- Open-loop fixed-schedule HTTP load test (`scripts/load_test.py`): default catalog/fee rows are seeded via the repository seeder (no public fee-rule API), synthetic customers are registered/verified/topped up through the public HTTP API, then `POST /api/v1/payments` requests start at fixed intervals independent of response times (avoids coordinated omission).
- Target for all official runs: `AQUACO/WATER_BILL` (mock-backed); bill amount `5.00` (decimal money in script).
- Token source: minted locally by the script (`create_access_token`) because the public API has no login endpoint; secret read from environment, not hardcoded.
- `--max-in-flight 200` used for every official run; distinct users per run met `ceil(rate*60/4)+10` so the >5 payments/60 s velocity rule cannot by itself cause 429s.
- Runs were sequential; before each run `pg_stat_activity` for `paylink` showed no `idle in transaction` sessions and only idle/active bookkeeping sessions (no active load requests). After each run, `pg_stat_activity` again showed no `idle in transaction`; no `docker compose down -v`, `docker system prune`, rebuild, or restart was used.
- For each run: `pg_stat_database.deadlocks` for `paylink` was read before and after; `docker compose logs app --since <start>` was inspected; payments created in the run window were counted by `payments.current_state` (schema checked first via `\d payments`; valid states include `Initiated`, `FundsHeld`, `SentToBiller`, `Completed`, `Failed`, `Unknown`, `Rejected`, `Refunded`).

## Results (all official runs)

| Run (evidence) | Rate (req/s) | Timeout (s) | Duration (s) | Users | Scheduled | Sent | 2xx | 4xx | 5xx | Timeouts | Errors | Skipped | Success % | Achieved req/s | p50 (s) | p95 (s) | max (s) | Deadlocks delta | Payment states (created) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Run 1: `load-test-20261218T063402324175Z` (`.json`/`.md`) | 1 | 15 | 60 | 25 | 60 | 60 | 10 | 0 | 0 | 50 | 0 | 0 | 16.67% | 0.80 | 18.814 | 25.129 | 25.909 | 0 (0 -> 0) | 60 created: 60 Completed; 0 Unknown; 0 FundsHeld |
| Run 2: `load-test-20261218T082001230079Z` (`.json`/`.md`) | 0.5 | 45 | 60 | 18 | 30 | 30 | 30 | 0 | 0 | 0 | 0 | 0 | 100.00% | 0.51 | 1.389 | 3.504 | 5.201 | 0 (0 -> 0) | 30 created: 30 Completed; 0 Unknown; 0 FundsHeld |
| Run 3: `load-test-20261218T082201511297Z` (`.json`/`.md`) | 1 | 45 | 60 | 25 | 60 | 60 | 60 | 0 | 0 | 0 | 0 | 0 | 100.00% | 0.99 | 1.731 | 2.943 | 3.385 | 0 (0 -> 0) | 60 created: 60 Completed; 0 Unknown; 0 FundsHeld |
| Run 4: `load-test-20261218T082423030478Z` (`.json`/`.md`) | 1.5 | 45 | 60 | 33 | 90 | 90 | 90 | 0 | 0 | 0 | 0 | 0 | 100.00% | 1.44 | 2.204 | 7.102 | 8.830 | 0 (0 -> 0) | 90 created: 90 Completed; 0 Unknown; 0 FundsHeld |
| Run 5: `load-test-20261218T082727056297Z` (`.json`/`.md`) | 2 | 45 | 60 | 40 | 120 | 120 | 120 | 0 | 0 | 0 | 0 | 0 | 100.00% | 1.76 | 6.591 | 15.991 | 19.192 | 0 (0 -> 0) | 120 created: 120 Completed; 0 Unknown; 0 FundsHeld |

Run 1 is the earlier official run kept for comparison: with the original hard-coded 15 s client timeout, 50/60 requests were classified as client timeouts (`status=None`, empty body), while all 60 payment rows for that run are now `Completed` in `payments` (no `Unknown`, no remaining `FundsHeld`).

Commands for the 45 s runs (executed in order; stop-on-first-failure rule applied; none failed):

```text
scripts/load_test.py --base-url http://localhost:8000 --rate 0.5 --duration 60 --timeout 45 --users 18 --max-in-flight 200 --output-dir docs/evidence
scripts/load_test.py --base-url http://localhost:8000 --rate 1 --duration 60 --timeout 45 --users 25 --max-in-flight 200 --output-dir docs/evidence
scripts/load_test.py --base-url http://localhost:8000 --rate 1.5 --duration 60 --timeout 45 --users 33 --max-in-flight 200 --output-dir docs/evidence
scripts/load_test.py --base-url http://localhost:8000 --rate 2 --duration 60 --timeout 45 --users 40 --max-in-flight 200 --output-dir docs/evidence
```

## Log observations (measured per run)

Source for each run: `docker compose logs app --since <start>` (start timestamp captured immediately before the run).

- Run 1 (15 s, 1 req/s): 10 x `POST /api/v1/payments HTTP/1.1" 201 Created`; no 4xx/5xx payment responses; no `ERROR`, `Traceback`, `QueuePool`, `deadlock`, `429`, or `TimeoutError` lines matched in the filtered scan. (A health-check line contained `42960` as a client port, not an HTTP 429.) All 60 payment rows ended `Completed`.
- Run 2 (45 s, 0.5 req/s): `POST /api/v1/payments` status codes: `201=30`; error-line matches (`ERROR|Traceback|QueuePool|deadlock|429|TimeoutError`): 0.
- Run 3 (45 s, 1 req/s): `201=60`; error-line matches: 0.
- Run 4 (45 s, 1.5 req/s): `201=90`; error-line matches: 0.
- Run 5 (45 s, 2 req/s): `201=120`; error-line matches: 0.
- No QueuePool limit, 429, 5xx, deadlock, cancellation, or exception signature was present in any run's app logs. Latency rose with rate (see table); these are the measured symptoms.

## Honest analysis / conclusion

- **Did the larger timeout change the verdict?** Yes, for the tested rates: with a 45 s client timeout, 0.5/1/1.5/2 req/s all achieved 100% success (0 timeouts), whereas Run 1 at 1 req/s with 15 s had 16.67% success and 50 client timeouts. The hypothesis that the 15 s timeout misclassified slow-but-working requests is **supported, not proven as the sole cause**: Run 1's 60 payment rows all reached `Completed`, and no server-side error/QueuePool/deadlock signature was logged; the earlier p50=18.8 s / p95=25.1 s from the client's completed outcomes is above 15 s, while later 45 s runs had much lower p50/p95 (e.g., 1 req/s: 1.73 s / 2.94 s). Differences between runs over time are measured; attributing them to a specific mechanism beyond the timeout effect is a hypothesis.
- **Highest sustained rate with >=99% success:** **2 req/s** (Run 5, 120/120 2xx, achieved 1.76 req/s, p50 6.591 s, p95 15.991 s, max 19.192 s, 0 deadlocks).
- **First failing rate:** none in the 45 s escalation sequence (0.5, 1, 1.5, 2 all passed); escalation stopped after the last planned 2 req/s run. Run 1 (15 s, 1 req/s) is the only failing official run; its measured symptoms are 50/60 client timeouts, 10 201s, p50 18.814 s, no 4xx/5xx, no deadlock delta, no `idle in transaction`, all 60 payments later `Completed`.
- **Per-payment latency observed:** p50 rose from 1.389 s (0.5 req/s) to 6.591 s (2 req/s); p95 rose from 3.504 s to 15.991 s; max from 5.201 s to 19.192 s. Achieved request rate stayed below scheduled rate (0.51, 0.99, 1.44, 1.76 req/s respectively).
- **Payment-state integrity:** every created payment in all five official runs ended `Completed` (total 360 rows: 60+30+60+90+120); 0 `Unknown`, 0 remaining `FundsHeld`, 0 `Failed`/`Rejected`/`Refunded`. `payment_state_history` shows the expected `Initiated`, `FundsHeld`, `SentToBiller`, `Completed` transitions for these runs. No holds remain.

## Explicit statement against the 100 payments/s NFR target

**Not met on this laptop.** The highest measured sustained rate with >=99% success is **2 req/s scheduled (1.76 req/s achieved)** with p95 **15.99 s**, far below the 100 payments/s target. Nothing in these measurements supports 100 payments/s on this host.

## What would be needed to go higher (NOT implemented)

These are possible directions only; none are implemented or claimed as fixes in this report:

- More CPU / more hosts, or a larger Docker Desktop/WSL2 allocation, plus horizontal scaling of app instances.
- More Uvicorn workers / tuned worker model, matched to CPU and DB capacity and validated by measurement.
- A stronger database (CPU/IO/memory), tuned Postgres settings, and connection-pool sizing validated under load.
- Fewer queries / less work per payment (profile and optimize the hot path; reduce round-trips/locks).
- Caching / precomputation where correctness allows (e.g., catalog/rule lookups), with invalidation.
- Better timeout/pool/queue observability and explicit load-shedding/backpressure so slow requests fail fast rather than accumulate.
- A production-like environment and a load generator on a separate host from the SUT.

## Official evidence files

- Run 1 (15 s timeout): `docs/evidence/load-test-20261218T063402324175Z.json`, `docs/evidence/load-test-20261218T063402324175Z.md`
- Run 2 (0.5 req/s, 45 s): `docs/evidence/load-test-20261218T082001230079Z.json`, `docs/evidence/load-test-20261218T082001230079Z.md`
- Run 3 (1 req/s, 45 s): `docs/evidence/load-test-20261218T082201511297Z.json`, `docs/evidence/load-test-20261218T082201511297Z.md`
- Run 4 (1.5 req/s, 45 s): `docs/evidence/load-test-20261218T082423030478Z.json`, `docs/evidence/load-test-20261218T082423030478Z.md`
- Run 5 (2 req/s, 45 s): `docs/evidence/load-test-20261218T082727056297Z.json`, `docs/evidence/load-test-20261218T082727056297Z.md`
- This report: `docs/load-test-report.md`

Older untracked evidence files from 2026-12-15/17 and `docs/evidence/rollback-drill.txt` are not part of these official runs and were left untouched.

## Notes / limits

- Only 0.5, 1, 1.5 and 2 req/s were measured with the new `--timeout 45`; no higher rate was attempted because the task's planned sequence ended at 2 req/s (all runs passed, so the stop-on-failure rule never triggered).
- Root cause of Run 1's slowness is not fully proven; the timeout effect is supported by measurements (all payments completed, no server error signatures, 45 s runs clean at the same 1 req/s), but exact server-side mechanism is a hypothesis.
- No existing evidence file was deleted. No code outside `scripts/load_test.py` and `tests/unit/test_load_test_stats.py` was edited for the tool change; no app/container changes were made.
