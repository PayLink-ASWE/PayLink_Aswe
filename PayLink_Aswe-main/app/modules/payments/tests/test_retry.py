from datetime import UTC, datetime, timedelta

from app.modules.payments.retry import next_retry_at


def test_unknown_payment_retry_schedule_is_one_five_fifteen_minutes():
    now = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
    assert next_retry_at(now, 0) == now + timedelta(minutes=1)
    assert next_retry_at(now, 1) == now + timedelta(minutes=5)
    assert next_retry_at(now, 2) == now + timedelta(minutes=15)
    assert next_retry_at(now, 3) is None
