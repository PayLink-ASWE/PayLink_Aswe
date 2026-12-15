# Owner: P4 | reconciliation worker
"""Reconciliation worker (intentionally not implemented).

Reconciliation runs are triggered on demand by an ADMIN through
POST /admin/reconciliation-runs. There is no scheduler in this project, so a
daily automatic run is out of scope for this delivery (see ADR-004).
"""