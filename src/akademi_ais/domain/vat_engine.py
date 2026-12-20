"""Pure-Python VAT engine (reused from v1.0.1 src/ais_builder/vat_engine.py).

Supports VAT-exclusive & VAT-inclusive arithmetic, per-voucher E21 validation,
Stage-2 VAT settlement (191/391 -> 360 or 190), and pre-settlement VAT reporting.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from akademi_ais.core.money import ZERO, dec, r2
from akademi_ais.domain.model import DomainConfig, Posting, Voucher, VoucherLine


def vat_accounts(cfg: DomainConfig) -> dict[str, str]:
    return cfg.raw["tax"].get(
        "vat_accounts",
        {"input": "191", "output": "391", "payable": "360", "carried_forward": "190"},
    )


def allowed_rates(cfg: DomainConfig) -> set[Decimal]:
    return {dec(x) for x in cfg.raw["tax"]["vat_rates"]}


def vat_amount(base: Decimal, rate: Decimal) -> Decimal:
    """VAT on a VAT-exclusive base."""
    return r2(dec(base) * dec(rate))


def gross_from_net(net: Decimal, rate: Decimal) -> Decimal:
    """VAT-inclusive amount from a VAT-exclusive amount."""
    n = r2(dec(net))
    return n + vat_amount(n, rate)


def net_from_gross(gross: Decimal, rate: Decimal) -> tuple[Decimal, Decimal]:
    """Split a VAT-inclusive amount into (base, VAT); base + VAT == gross exactly."""
    g = r2(dec(gross))
    base = r2(g / (Decimal("1") + dec(rate)))
    return base, g - base


def check_voucher_vat(cfg: DomainConfig, lines: list[tuple[int, VoucherLine]]) -> dict[int, set[str]]:
    """E21 checks for one voucher (per-rate invoice tolerance check)."""
    va = vat_accounts(cfg)
    vat_codes = {va["input"], va["output"]}
    rates = allowed_rates(cfg)
    tol = dec(cfg.raw["controls"].get("vat_tolerance", "0.01"))
    errs: dict[int, set[str]] = defaultdict(set)
    vat_sum: dict[Decimal, Decimal] = defaultdict(Decimal)
    base_sum: dict[Decimal, Decimal] = defaultdict(Decimal)
    vat_idx: dict[Decimal, list[int]] = defaultdict(list)

    for i, l in lines:
        is_vat = l.account_code in vat_codes
        if is_vat and l.vat_rate is None:
            errs[i].add("E21")
            continue
        if l.vat_rate is not None and dec(l.vat_rate) not in rates:
            errs[i].add("E21")
            continue
        if l.vat_rate is None:
            continue
        r_norm = dec(l.vat_rate)
        signed = l.debit - l.credit
        if is_vat:
            vat_sum[r_norm] += signed
            vat_idx[r_norm].append(i)
        else:
            base_sum[r_norm] += signed

    if base_sum:
        for r in set(vat_sum) | set(base_sum):
            if r == 0:
                continue
            if abs(vat_sum.get(r, ZERO) - r2(base_sum.get(r, ZERO) * r)) > tol:
                for i in vat_idx.get(r) or [i for i, l in lines if l.vat_rate is not None and dec(l.vat_rate) == r]:
                    errs[i].add("E21")
    return errs


def settlement_rows(cfg: DomainConfig, B: dict[str, Decimal]) -> list[tuple[str, Decimal, str]]:
    """Stage-2 VAT clearing rows from balances B (debit-positive)."""
    va = vat_accounts(cfg)
    out_vat = -B.get(va["output"], ZERO)
    in_vat = B.get(va["input"], ZERO)
    return [
        (va["output"], out_vat, "Close output VAT"),
        (va["input"], -in_vat, "Close input VAT"),
        (va["payable"], -max(out_vat - in_vat, ZERO), "VAT payable"),
        (va["carried_forward"], max(in_vat - out_vat, ZERO), "VAT carried forward"),
    ]


def vat_report(
    cfg: DomainConfig,
    headers: dict[str, Voucher],
    user_lines: list[VoucherLine],
    postings: list[Posting],
    system_lines: list[Posting],
    B0: dict[str, Decimal],
    B4: dict[str, Decimal],
) -> dict:
    """Period VAT report built from pre-settlement data (never zeroed by stage 2)."""
    va = vat_accounts(cfg)
    by_rate: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    sret_adj = pret_adj = ZERO
    for l in user_lines:
        if l.account_code not in (va["input"], va["output"]):
            continue
        h = headers[l.voucher_no]
        rate = f"{(l.vat_rate or ZERO):.2f}"
        if l.account_code == va["input"]:
            by_rate[rate]["input_vat"] += l.debit - l.credit
        else:
            by_rate[rate]["output_vat"] += l.credit - l.debit
        if h.voucher_type == "SALES_RETURN" and l.account_code == va["output"]:
            sret_adj += l.debit - l.credit
        if h.voucher_type == "PURCHASE_RETURN" and l.account_code == va["input"]:
            pret_adj += l.credit - l.debit

    def tot(code: str, side: str) -> Decimal:
        return sum((getattr(p, side) for p in postings if p.account == code), ZERO)

    net_in = B0.get(va["input"], ZERO)
    net_out = -B0.get(va["output"], ZERO)
    payable = -sum((p.debit - p.credit for p in system_lines if p.stage == 2 and p.account == va["payable"]), ZERO)
    carried = sum((p.debit - p.credit for p in system_lines if p.stage == 2 and p.account == va["carried_forward"]), ZERO)
    return {
        "by_rate": {k: dict(v) for k, v in sorted(by_rate.items())},
        "input_vat_191_debit": tot(va["input"], "debit"),
        "input_vat_191_credit": tot(va["input"], "credit"),
        "output_vat_391_credit": tot(va["output"], "credit"),
        "output_vat_391_debit": tot(va["output"], "debit"),
        "sales_return_vat_adjustment": sret_adj,
        "purchase_return_vat_adjustment": pret_adj,
        "net_input_vat": net_in,
        "net_output_vat": net_out,
        "vat_payable_360": payable,
        "vat_carried_forward_190": carried,
        "balance_190_after_settlement": B4.get(va["carried_forward"], ZERO),
    }
