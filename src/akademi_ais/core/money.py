"""Monetary precision & rounding policy for Akademi AIS Desktop v2.0.

Policy:
  - All accounting arithmetic uses Python decimal.Decimal (never float).
  - Posted monetary amounts: 2 decimal places, ROUND_HALF_UP.
  - VAT & tax rates: 4 decimal places.
  - Inventory unit costs / moving averages: unrounded in-memory during calculation,
    stored/persisted at 6 decimal places in SQLite via ScaledDecimal(scale=6) (ADR-001 64-bit INTEGER).
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

D = Decimal
ZERO = D("0")
MONEY_QUANT = D("0.01")
RATE_QUANT = D("0.0001")
UNIT_COST_QUANT = D("0.000001")


def dec(value: object) -> Decimal:
    """Convert numeric or string input to exact Decimal without float artefacts."""
    if value is None or value == "":
        return ZERO
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return D(str(value))
    return D(str(value).strip())


def r2(x: Decimal) -> Decimal:
    """Round posted monetary amount to 2 dp (ROUND_HALF_UP)."""
    return dec(x).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def r4(x: Decimal) -> Decimal:
    """Round rate (VAT / tax) to 4 dp (ROUND_HALF_UP)."""
    return dec(x).quantize(RATE_QUANT, rounding=ROUND_HALF_UP)


def r6(x: Decimal) -> Decimal:
    """Round inventory unit cost to 6 dp (ROUND_HALF_UP)."""
    return dec(x).quantize(UNIT_COST_QUANT, rounding=ROUND_HALF_UP)


def signed_to_drcr(amount: Decimal) -> tuple[Decimal, Decimal]:
    """Split a signed debit-positive amount into (debit, credit)."""
    a = dec(amount)
    return (a, ZERO) if a >= 0 else (ZERO, -a)


def safe_div(num: Decimal, den: Decimal) -> Decimal | None:
    """Return None on zero denominator instead of raising or misleading."""
    return None if den == 0 else num / den


def format_try(amount: Decimal) -> str:
    """Format a Decimal monetary amount for display."""
    return f"{r2(amount):,.2f} TRY"


# Semantic aliases for persistence/seeder clarity
quantize_money = r2
quantize_rate = r4
quantize_qty = r6
quantize_unit_cost = r6
