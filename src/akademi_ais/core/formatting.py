"""Locale-aware financial display formatters (TR and EN).

Display-only utilities: formatted strings must NEVER be parsed back into
accounting calculations.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from akademi_ais.core.money import dec, r2


def format_currency(amount: Decimal | int | str, lang: str = "tr", currency: str = "TRY") -> str:
    val = r2(dec(amount))
    sign = "-" if val < 0 else ""
    abs_val = abs(val)
    en_formatted = f"{abs_val:,.2f}"
    if lang == "tr":
        tr_formatted = en_formatted.replace(",", "_").replace(".", ",").replace("_", ".")
        unit = "TL" if currency == "TRY" else currency
        return f"{sign}{tr_formatted} {unit}"
    return f"{sign}{en_formatted} {currency}"


def format_date(value: date | datetime | None, lang: str = "tr") -> str:
    if value is None:
        return "-"
    if isinstance(value, datetime):
        return value.strftime("%d.%m.%Y %H:%M") if lang == "tr" else value.strftime("%Y-%m-%d %H:%M")
    return value.strftime("%d.%m.%Y") if lang == "tr" else value.strftime("%Y-%m-%d")


def format_percent(ratio: Decimal | None, lang: str = "tr") -> str:
    if ratio is None:
        return "-"
    pct = r2(dec(ratio) * Decimal("100"))
    if lang == "tr":
        s = f"{pct:.2f}".replace(".", ",")
        if s.endswith(",00"):
            s = s[:-3]
        return f"%{s}"
    s = f"{pct:.2f}"
    if s.endswith(".00"):
        s = s[:-3]
    return f"{s}%"


def format_quantity(qty: Decimal | int | str, lang: str = "tr") -> str:
    val = dec(qty).normalize()
    s = format(val, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s.replace(".", ",") if lang == "tr" else s
