# Owner: P1 | money value helpers
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
from typing import Union

CURRENCY_EGP = "EGP"
DECIMAL_PLACES = Decimal("0.01")
MIN_MONEY = Decimal("0.00")
MAX_NUMERIC_12_2 = Decimal("9999999999.99")

# Standard Python Decimal rounding (round-half-to-even).
# Kept configurable pending formal team/SRS confirmation vs ROUND_HALF_UP.
DEFAULT_ROUNDING = ROUND_HALF_EVEN

MoneyInput = Union[Decimal, int, str]


class FloatNotAllowedError(TypeError):
    """Raised when a floating-point (or bool) value is supplied for money."""


class InvalidMoneyError(ValueError):
    """Raised when a monetary value violates format, sign, or range rules."""


def _ensure_not_float_or_bool(value: object) -> None:
    """Explicitly reject float and bool inputs for monetary operations."""
    if isinstance(value, bool):
        raise FloatNotAllowedError("Boolean values cannot be used as monetary amounts.")
    if isinstance(value, float):
        raise FloatNotAllowedError(
            "Floating-point values are forbidden for monetary amounts; "
            "use Decimal or str."
        )


def _to_raw_decimal(value: MoneyInput) -> Decimal:
    """Convert an accepted non-float input into a finite Decimal."""
    _ensure_not_float_or_bool(value)

    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise InvalidMoneyError("Monetary string cannot be empty.")
        try:
            dec = Decimal(stripped)
        except InvalidOperation as exc:
            raise InvalidMoneyError(f"Invalid monetary value: {value!r}") from exc
    else:
        raise TypeError(
            f"Unsupported type for money: {type(value).__name__}. "
            "Use Decimal, int, or str."
        )

    if not dec.is_finite():
        raise InvalidMoneyError(f"Monetary value must be finite, got {value!r}.")

    return dec


def _validate_numeric_12_2_bounds(amount: Decimal) -> None:
    """Enforce non-negative NUMERIC(12,2) bounds."""
    if amount < MIN_MONEY:
        raise InvalidMoneyError(f"Monetary amount cannot be negative: {amount}.")
    if amount > MAX_NUMERIC_12_2:
        raise InvalidMoneyError(
            f"Monetary amount {amount} exceeds NUMERIC(12,2) "
            f"maximum ({MAX_NUMERIC_12_2})."
        )


def parse_egp(value: MoneyInput) -> Decimal:
    """Parse an exact EGP Decimal (max 2 decimals) into NUMERIC(12,2) format."""
    dec = _to_raw_decimal(value)
    _validate_numeric_12_2_bounds(dec)

    normalized = dec.normalize()
    exponent = normalized.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise InvalidMoneyError(
            f"Monetary amount {dec} has more than 2 decimal places; "
            "use round_egp() explicitly for calculated values."
        )

    quantized = dec.quantize(DECIMAL_PLACES)
    _validate_numeric_12_2_bounds(quantized)
    return quantized


def round_egp(value: MoneyInput, *, rounding: str = DEFAULT_ROUNDING) -> Decimal:
    """Round a calculated value to 2 decimal places within NUMERIC(12,2)."""
    dec = _to_raw_decimal(value)
    if dec < MIN_MONEY:
        raise InvalidMoneyError(f"Monetary amount cannot be negative: {dec}.")

    quantized = dec.quantize(DECIMAL_PLACES, rounding=rounding)
    _validate_numeric_12_2_bounds(quantized)
    return quantized


@dataclass(frozen=True, slots=True)
class Money:
    """Immutable exact-decimal EGP monetary value compatible with SQL NUMERIC(12,2)."""

    amount: Decimal
    currency: str = CURRENCY_EGP

    def __post_init__(self) -> None:
        if self.currency != CURRENCY_EGP:
            raise InvalidMoneyError(
                f"Unsupported currency {self.currency!r}; "
                f"only {CURRENCY_EGP!r} is supported."
            )
        validated = parse_egp(self.amount)
        object.__setattr__(self, "amount", validated)

    @classmethod
    def zero(cls, currency: str = CURRENCY_EGP) -> Money:
        """Return 0.00 EGP."""
        return cls(amount=MIN_MONEY, currency=currency)

    @classmethod
    def from_value(cls, value: MoneyInput, currency: str = CURRENCY_EGP) -> Money:
        """Create Money from an exact Decimal, int, or numeric string."""
        return cls(amount=parse_egp(value), currency=currency)

    @classmethod
    def from_calculated(
        cls,
        value: MoneyInput,
        *,
        rounding: str = DEFAULT_ROUNDING,
        currency: str = CURRENCY_EGP,
    ) -> Money:
        """Create Money by rounding a calculated value to 2 decimal places."""
        return cls(amount=round_egp(value, rounding=rounding), currency=currency)

    @classmethod
    def from_piasters(cls, piasters: int, currency: str = CURRENCY_EGP) -> Money:
        """Convert integer piasters to Money in EGP."""
        _ensure_not_float_or_bool(piasters)
        if not isinstance(piasters, int):
            raise TypeError(f"Piasters must be int, got {type(piasters).__name__}.")
        if piasters < 0:
            raise InvalidMoneyError(f"Piasters cannot be negative: {piasters}.")
        return cls(amount=Decimal(piasters) / Decimal(100), currency=currency)

    def to_decimal(self) -> Decimal:
        """Return the underlying 2-decimal-place Decimal."""
        return self.amount

    def to_str(self) -> str:
        """Serialize as an exact 2-decimal-place string."""
        return f"{self.amount:.2f}"

    def to_piasters(self) -> int:
        """Convert EGP amount to exact integer piasters."""
        return int(self.amount * Decimal(100))

    def _check_same_currency(self, other: Money) -> None:
        if not isinstance(other, Money):
            raise TypeError(f"Expected Money instance, got {type(other).__name__}.")
        if self.currency != other.currency:
            raise InvalidMoneyError(
                f"Currency mismatch: {self.currency!r} vs {other.currency!r}."
            )

    def __add__(self, other: Money) -> Money:
        self._check_same_currency(other)
        return Money(amount=self.amount + other.amount, currency=self.currency)

    def __sub__(self, other: Money) -> Money:
        self._check_same_currency(other)
        result = self.amount - other.amount
        if result < MIN_MONEY:
            raise InvalidMoneyError(
                "Subtraction would produce negative balance: "
                f"{self.amount} - {other.amount}."
            )
        return Money(amount=result, currency=self.currency)

    def multiply(
        self,
        factor: Decimal | int | str,
        *,
        rounding: str = DEFAULT_ROUNDING,
    ) -> Money:
        """Multiply money by an exact Decimal/int/str factor and round to 2 decimals."""
        dec_factor = _to_raw_decimal(factor)
        if dec_factor < Decimal("0"):
            raise InvalidMoneyError(
                f"Multiplication factor cannot be negative: {dec_factor}."
            )
        return Money.from_calculated(
            self.amount * dec_factor,
            rounding=rounding,
            currency=self.currency,
        )

    def __lt__(self, other: Money) -> bool:
        self._check_same_currency(other)
        return self.amount < other.amount

    def __le__(self, other: Money) -> bool:
        self._check_same_currency(other)
        return self.amount <= other.amount

    def __gt__(self, other: Money) -> bool:
        self._check_same_currency(other)
        return self.amount > other.amount

    def __ge__(self, other: Money) -> bool:
        self._check_same_currency(other)
        return self.amount >= other.amount
