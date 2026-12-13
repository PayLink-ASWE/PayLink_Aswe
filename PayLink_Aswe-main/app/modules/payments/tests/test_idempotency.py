import pytest

from app.modules.payments.idempotency import (
    IdempotencyConflictError, ensure_same_request, request_fingerprint,
)


def test_fingerprint_is_stable_for_different_key_order():
    assert request_fingerprint({"a": 1, "b": 2}) == request_fingerprint({"b": 2, "a": 1})


def test_same_key_same_payload_is_replayable():
    fingerprint = request_fingerprint({"wallet_id": 7, "bill_amount": "50.00"})
    ensure_same_request(fingerprint, fingerprint)


def test_same_key_different_payload_conflicts():
    first = request_fingerprint({"wallet_id": 7, "bill_amount": "50.00"})
    second = request_fingerprint({"wallet_id": 7, "bill_amount": "70.00"})
    with pytest.raises(IdempotencyConflictError):
        ensure_same_request(first, second)
