# Deployment Guide (PayLink Phase 2)

This document describes PayLink's Continuous Deployment (CD) pipeline to the local Windows Docker host, manual operations, rollback procedures and limitations, and a one-page comparison between local and cloud deployment.

---

## 1. CD Workflow Trigger & Security Model

CD is defined in [`.github/workflows/cd.yml`](../.github/workflows/cd.yml) separately from [`.github/workflows/ci.yml`](../.github/workflows/ci.yml).

- **Automatic trigger (`workflow_run`):** Runs **only** after the `CI` workflow finishes with `conclusion == 'success'` for a **`push` to `main`** from the same repository (`PayLink-ASWE/PayLink_Aswe`).
- **Manual trigger (`workflow_dispatch`):** Restricted to `refs/heads/main` and gated by the `local-windows` GitHub Environment.
- **Public-repo self-hosted runner protections:**
  - `pull_request` and `pull_request_target` events never trigger CD.
  - Even if `CI` runs on a PR targeting `main`, `cd.yml` skips execution unless `workflow_run.event == 'push'`, `head_branch == 'main'`, and `head_repository.full_name == github.repository`.
  - Job permissions are minimal (`contents: read`), `persist-credentials: false` is set on checkout, and secrets/environment variables are never printed in workflow logs.
  - `concurrency` (`group: deploy-local-windows`, `cancel-in-progress: false`) queues overlapping deployments so an active `alembic upgrade head` or Compose update is never killed mid-flight.

---

## 2. How the Self-Hosted Windows Runner Works

- The job runs on `runs-on: [self-hosted, Windows, X64]` targeting runner **`Yasmeen-PayLink`**, which runs interactively via `run.cmd` on the Windows host with Docker Desktop running.
- When triggered for a trusted `main` commit, the runner checks out the exact `head_sha` that passed `CI`, connects to the local Docker Engine, and updates the local `paylink_aswe` Docker Compose stack.
- GitHub-hosted `ubuntu-latest` stays unchanged for `ci.yml` so pull requests and branches never execute untrusted code on the personal Windows machine.

---

## 3. How Docker Compose Deploys the Application

Deployment reuses [`docker-compose.yml`](../docker-compose.yml) with `COMPOSE_PROJECT_NAME=paylink_aswe`. The CD job sets `POSTGRES_HOST_PORT: "5433"` in its environment; `docker-compose.yml` defaults to `${POSTGRES_HOST_PORT:-5432}` when that variable is unset:

| Service | Container | Image / Build | Port | Purpose |
|---|---|---|---|---|
| `db` | `paylink_aswe-db-1` | `postgres:16-alpine` | `5433:5432` | Persistent PostgreSQL (`paylink_aswe_pgdata` volume) |
| `electroco` | `paylink_aswe-electroco-1` | `Dockerfile` | `8001:8001` | ElectroCo REST JSON biller mock |
| `aquaco` | `paylink_aswe-aquaco-1` | `Dockerfile` | `8002:8002` | AquaCo SOAP XML biller mock |
| `topupnet` | `paylink_aswe-topupnet-1` | `Dockerfile` | `8003:8003` | TopUpNet async callback biller mock |
| `app` | `paylink_aswe-app-1` | `Dockerfile` | `8000:8000` | PayLink API (`alembic upgrade head && uvicorn ... --workers 4`) |

Key behaviors:
- The CD workflow pins host port `5433` for PostgreSQL; running `docker compose` without that environment variable uses the Compose default host port `5432`. The local commands in this guide set `5433` to match the CD stack.
- `docker compose up -d --build --wait --wait-timeout 180` updates changed services cleanly while leaving `db` and its persistent volume `paylink_aswe_pgdata` intact (`docker compose down -v` and `docker volume rm` are never used).
- `app` runs `alembic upgrade head` automatically before Uvicorn accepts traffic and waits on `service_healthy` dependencies (`db`, `electroco`, `aquaco`, `topupnet`).

---

## 4. Health Check Verification

Every deployment verifies health at two layers:

1. **Container healthchecks (`docker compose ... --wait` + `docker inspect`):**
   - `db`: `pg_isready`
   - `app`: `http://127.0.0.1:8000/health` (defined in `docker-compose.yml`)
   - `electroco`, `aquaco`, `topupnet`: `http://127.0.0.1:8001..8003/health`
2. **Real HTTP probe from the host runner:**
   - PowerShell retries `GET http://127.0.0.1:8000/health` (and ports `8001`–`8003`) up to 10 times and requires **HTTP 200** with JSON `{"status": "ok"}`.

---

## 5. Inspecting Deployment Logs and Container Status

Run these commands locally on the Windows host (never dump environment variables or request secrets into public GitHub logs):

```powershell
$env:COMPOSE_PROJECT_NAME = "paylink_aswe"
$env:POSTGRES_HOST_PORT = "5433"

docker compose ps
docker compose logs app --tail 100
docker compose exec -T app alembic current
```

For quick endpoint inspection:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

---

## 6. Rollback Procedure & Limitations

Before each rebuild, `cd.yml` snapshots existing local images as `paylink_aswe-<service>:previous` and tags the newly deployed images as `paylink_aswe-<service>:sha-<short_sha>`.

**Why rollback is manual rather than automatic:** `app` executes `alembic upgrade head` on startup. If a deployment fails *after* applying a forward database migration (`000N`), blindly booting the `:previous` image without downgrading fails (Alembic cannot find the newer revision inside the older container), while blindly auto-downgrading risks dropping new columns/tables and losing data.

### Case A — App-Only Rollback (No New Migration or Schema Remains Backward-Compatible)

```powershell
$env:COMPOSE_PROJECT_NAME = "paylink_aswe"
$env:POSTGRES_HOST_PORT = "5433"

foreach ($svc in @("app", "electroco", "aquaco", "topupnet")) {
  docker tag "paylink_aswe-${svc}:previous" "paylink_aswe-${svc}:latest"
}
docker compose up -d --no-build --wait
```

### Case B — Migration-Aware Rollback (New Migration Already Applied)

1. Check the active DB revision while the current `app` container still holds the migration scripts:
   ```powershell
   docker compose -p paylink_aswe exec -T app alembic current
   ```
2. Verify that downgrading will not destroy required production/test data, then downgrade to `<previous_revision>`:
   ```powershell
   docker compose -p paylink_aswe exec -T app alembic downgrade <previous_revision>
   ```
3. Restore `:previous` image tags (Case A) **or** check out the previous known-good Git commit and rebuild (`git checkout <prev_sha>` then `docker compose up -d --build --wait`). Rollback drill evidence is pending: `docs/evidence/rollback-drill.txt` captures a partial clean-clone drill (deployment/health/alembic checks and a downgrade/upgrade cycle) but ends with a post-restore HTTP read-timeout during the final probe, so it is not a fully clean recorded pass.

---

## 7. Local vs. Cloud Deployment Comparison

- Full comparison (local Docker Compose vs. two managed cloud options): see [`docs/deployment-comparison.md`](./deployment-comparison.md).
- Only option (A) — local Docker Compose — is implemented and demonstrated in this repository; cloud options are paper comparisons only.
- Costs in the comparison are order-of-magnitude estimates, not quotes; verify on the provider pricing pages before any real deployment decision.

## 8. Known Limitations

- **In-process event bus only (no outbox/broker).** `PaymentService` publishes domain events via the in-process `InProcessEventBus` (`app/core/event_bus.py`, wired in `app/main.py`); there is no durable outbox or external broker. Events are lost on process crash before handler completion. See `docs/adr/adr-004-event-evolution.md` (Status: accepted for current delivery; evolution is planned, not implemented).
- **Reconciliation is admin API on demand only.** [`app/main.py`](../app/main.py) includes [`app/modules/reconciliation/router.py`](../app/modules/reconciliation/router.py) without a prefix, so the real admin-authenticated endpoints are `POST /admin/reconciliation-runs` (upload a UTF-8 `text/csv` settlement file and persist one run) and `GET /admin/reconciliation-runs/{run_id}/report` (return the persisted report as JSON, or CSV with `?format=csv`). Both depend on `require_admin` in [`app/core/security.py`](../app/core/security.py). [`app/modules/reconciliation/worker.py`](../app/modules/reconciliation/worker.py) is intentionally not implemented and states there is no scheduler, so runs start only when the API is called.
- **Migrations auto-run on app start.** `docker-compose.yml` starts the app with `alembic upgrade head && exec uvicorn ...`, so schema migration runs before the API accepts requests (no separate migration job/gate).
- **Runtime image contains test tooling.** `requirements.txt` includes `pytest==9.2.0` (and `httpx`), and `Dockerfile` installs the full `requirements.txt` into the runtime image; test dependencies are not split into a dev-only image.
- **Workers/pool sizing and measured throughput.** The app runs `uvicorn --workers 4` with per-worker DB pool `DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=5` ([`docker-compose.yml`](../docker-compose.yml): 4 × (10+5)=60 connections, below Postgres `max_connections=100`). See [`docs/load-test-report.md`](./load-test-report.md) for all official measured runs. **100 payments/s is not met on this laptop:** the highest sustained rate with >=99% success was 2 req/s scheduled (1.76 req/s achieved, p95 15.99 s), far below the target.
- **Self-hosted runner must be online with Docker running.** CD (`.github/workflows/cd.yml`) targets `runs-on: [self-hosted, Windows, X64]` and fails early if the Docker engine is unreachable.
- **CD requires a reachable Postgres host port 5433.** [`cd.yml`](../.github/workflows/cd.yml) fixes `POSTGRES_HOST_PORT: "5433"` in the deploy job environment; [`docker-compose.yml`](../docker-compose.yml) defaults to `5432` only when that variable is unset. There is no repo-variable override in the CD workflow, so host port 5433 must be free on the self-hosted runner.
- **Rollback drill evidence is pending.** `docs/evidence/rollback-drill.txt` captures a real clean-clone drill (clone of committed `35d8805`, `docker compose up -d --build`, health checks, `alembic current` at `0004_biller_callback_events (head)`, rollback to `fb6875f`, then restore to `35d8805` and `alembic downgrade -1`/`upgrade head` verified). However, the drill log ends with an HTTP read timeout during a post-restore `/health`+`/api/v1/billers` probe (container was still reported healthy and serving health checks in logs), so the evidence is not a fully clean end-to-end pass; treat as pending/partial and re-run for a clean record.
