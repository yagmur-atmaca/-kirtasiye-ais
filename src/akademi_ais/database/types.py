"""Exact fixed-point SQLite storage types (ADR-001: Scaled 64-bit INTEGER).

Why Scaled INTEGER instead of TEXT or REAL in SQLite:
  - SQLite INTEGER is exact 64-bit signed integer (+/- 9.22e18).
  - SQL SUM(), ORDER BY, and CHECK (debit >= 0) execute with exact integer math:
    zero IEEE-754 float conversion, zero alphabetical sort bugs ('100.00' < '20.00'),
    and zero text-vs-int CHECK bypasses ('-50.00' > 0 in SQLite TEXT!).
  - Scales:
      MoneyType    (scale=2): 1 TRY = 100 minor units (max ~92 quadrillion TRY)
      RateType     (scale=4): 0.2000 = 2000 basis points
      UnitCostType (scale=6): 12.666667 = 12666667 micro-units
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import BigInteger
from sqlalchemy.types import TypeDecorator

MAX_INT64 = (1 << 63) - 1
MIN_INT64 = -(1 << 63)


class ScaledDecimal(TypeDecorator):
    """Exact Decimal <-> SQLite 64-bit INTEGER TypeDecorator."""

    impl = BigInteger
    cache_ok = True

    def __init__(self, scale: int = 2) -> None:
        if scale < 0 or scale > 9:
            raise ValueError(f"Unsupported decimal scale: {scale}")
        self.scale = scale
        self._factor = Decimal(10) ** scale
        self._quant = Decimal(10) ** (-scale)
        super().__init__()

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("Boolean is not a valid financial Decimal value")
        if isinstance(value, Decimal):
            d = value
        else:
            try:
                d = Decimal(str(value).strip())
            except (InvalidOperation, ValueError) as exc:
                raise ValueError(f"Invalid financial value: {value!r}") from exc
        if d.is_nan() or d.is_infinite():
            raise ValueError(f"NaN/Infinity is forbidden in financial columns: {value!r}")
        scaled = int((d * self._factor).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        if not (MIN_INT64 <= scaled <= MAX_INT64):
            raise OverflowError(f"Financial value out of 64-bit integer range: {d}")
        return scaled

    def process_result_value(self, value, dialect) -> Decimal | None:
        if value is None:
            return None
        return (Decimal(int(value)) / self._factor).quantize(self._quant)


MoneyType = ScaledDecimal(scale=2)
RateType = ScaledDecimal(scale=4)
UnitCostType = ScaledDecimal(scale=6)
