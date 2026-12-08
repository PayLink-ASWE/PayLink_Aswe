from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
import pytest

from app.core.money import (
    DEFAULT_ROUNDING,
    MAX_NUMERIC_12_2,
    FloatNotAllowedError,
    InvalidMoneyError,
    Money,
    parse_egp,
    round_egp,
)


def test_money_when_valid_decimal_input_then_preserves_two_decimal_places() -> None:
    m1 = Money(Decimal("352.50"))
    m2 = Money.from_value(Decimal("10"))
    m3 = Money.from_value(" 199.9 ")
    m4 = Money.from_value(5)

    assert m1.to_decimal() == Decimal("352.50")
    assert m1.to_str() == "352.50"
    assert m1.currency == "EGP"
    assert m2.to_decimal() == Decimal("10.00")
    assert m3.to_decimal() == Decimal("199.90")
    assert m4.to_decimal() == Decimal("5.00")


def test_money_arithmetic_and_piasters_when_valid_decimals_then_exact_results() -> None:
    bill = Money(Decimal("350.00"))
    fee = Money(Decimal("2.50"))
    total = bill + fee

    assert total.to_decimal() == Decimal("352.50")
    assert total.to_piasters() == 35250
    assert Money.from_piasters(35250) == total
    assert (total - fee) == bill
    assert total > bill
    assert fee <= bill


@pytest.mark.parametrize("bad_input", [10.5, 0.0, -1.25, float("inf"), float("nan")])
def test_money_when_float_input_then_raises_float_not_allowed(bad_input: float) -> None:
    with pytest.raises(FloatNotAllowedError):
        Money(bad_input)  # type: ignore[arg-type]

    with pytest.raises(FloatNotAllowedError):
        Money.from_value(bad_input)  # type: ignore[arg-type]

    with pytest.raises(FloatNotAllowedError):
        Money.from_calculated(bad_input)  # type: ignore[arg-type]

    with pytest.raises(FloatNotAllowedError):
        parse_egp(bad_input)  # type: ignore[arg-type]

    with pytest.raises(FloatNotAllowedError):
        round_egp(bad_input)  # type: ignore[arg-type]


@pytest.mark.parametrize("bool_input", [True, False])
def test_money_when_bool_input_then_rejected(bool_input: bool) -> None:
    with pytest.raises(FloatNotAllowedError):
        Money.from_value(bool_input)

    with pytest.raises(FloatNotAllowedError):
        Money.from_piasters(bool_input)


def test_money_multiply_when_float_factor_then_rejected() -> None:
    amount = Money(Decimal("100.00"))
    with pytest.raises(FloatNotAllowedError):
        amount.multiply(0.015)  # type: ignore[arg-type]


def test_round_egp_when_calculated_decimal_then_rounds_to_two_places() -> None:
    assert round_egp(Decimal("10.124")) == Decimal("10.12")
    assert round_egp(Decimal("10.126")) == Decimal("10.13")

    # Documented default rounding (ROUND_HALF_EVEN) on exact half-piaster ties
    assert DEFAULT_ROUNDING == "ROUND_HALF_EVEN"
    assert round_egp(Decimal("10.125")) == Decimal("10.12")
    assert round_egp(Decimal("10.135")) == Decimal("10.14")

    # Explicit rounding override works when requested (e.g., ROUND_HALF_UP)
    assert round_egp(Decimal("10.125"), rounding=ROUND_HALF_UP) == Decimal("10.13")

    fee = Money(Decimal("101.00")).multiply(Decimal("0.015"))
    assert fee.to_decimal() == Decimal("1.52")


def test_parse_egp_when_more_than_two_decimals_then_rejected_unless_rounded() -> None:
    with pytest.raises(InvalidMoneyError):
        Money(Decimal("10.125"))

    with pytest.raises(InvalidMoneyError):
        Money.from_value("1.001")

    # Trailing zeros beyond 2 decimals are exact and normalized safely
    assert Money.from_value(Decimal("10.5000")).to_decimal() == Decimal("10.50")


@pytest.mark.parametrize(
    "bad_value",
    [
        Decimal("-0.01"),
        Decimal("-100.00"),
        -1,
        "-5.00",
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        "",
        "   ",
        "abc",
        "10.12.34",
    ],
)
def test_money_when_negative_or_invalid_value_then_raises_invalid_money(
    bad_value: Decimal | int | str,
) -> None:
    with pytest.raises(InvalidMoneyError):
        Money.from_value(bad_value)


def test_money_subtraction_when_result_negative_then_raises_invalid_money() -> None:
    smaller = Money(Decimal("50.00"))
    larger = Money(Decimal("100.00"))
    with pytest.raises(InvalidMoneyError):
        _ = smaller - larger


def test_money_when_invalid_currency_then_raises_invalid_money() -> None:
    with pytest.raises(InvalidMoneyError):
        Money(Decimal("10.00"), currency="USD")


def test_money_when_numeric_12_2_boundaries_then_enforced() -> None:
    min_val = Money(Decimal("0.00"))
    smallest_unit = Money(Decimal("0.01"))
    max_val = Money(MAX_NUMERIC_12_2)

    assert min_val.to_decimal() == Decimal("0.00")
    assert smallest_unit.to_decimal() == Decimal("0.01")
    assert max_val.to_decimal() == Decimal("9999999999.99")

    with pytest.raises(InvalidMoneyError):
        Money(Decimal("10000000000.00"))

    with pytest.raises(InvalidMoneyError):
        Money(Decimal("9999999999.999"))

    with pytest.raises(InvalidMoneyError):
        Money.from_calculated(Decimal("9999999999.996"))

    with pytest.raises(InvalidMoneyError):
        _ = max_val + smallest_unit
