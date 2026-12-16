# Owner: P4 | reconciliation consumer
"""Reconciliation event consumer (intentionally not implemented).

Reconciliation compares a settlement file against stored payments; it does
not react to domain events. Only the notifications module subscribes to the
event bus (see docs/patterns/observer.md).
"""