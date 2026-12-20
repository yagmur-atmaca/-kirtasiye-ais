"""Pure-Python closing engine (reused from v1.0.1 src/ais_builder/closing_engine.py).

Implements acyclic B0..B5 staged closing, depreciation policy, and period lock verification.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
import hashlib
from typing import Callable

from akademi_ais.core.money import ZERO, r2, signed_to_drcr
from akademi_ais.domain.model import DomainConfig, FixedAsset, Posting, Voucher, VoucherLine
from akademi_ais.domain.vat_engine import settlement_rows

SYSTEM_STAGE = {"REFLECTION": 1, "VAT_CLEARING": 2, "TAX_PROVISION": 3, "CLOSING_PL": 4, "CLOSING_BS": 5}
STAGE_PHASE = {1: "ADJ", 2: "ADJ", 3: "ADJ", 4: "CLP", 5: "CLB"}
STAGE_NAME = {
    1: "7/A expense reflection",
    2: "VAT settlement",
    3: "Corporate tax provision",
    4: "Income statement closing",
    5: "Balance sheet closing",
}


def annual_depreciation(asset: FixedAsset) -> Decimal:
    """Straight-line annual charge = cost / useful life (rounded to cents)."""
    if asset.method != "STRAIGHT_LINE":
        raise ValueError(f"{asset.code}: unsupported depreciation method {asset.method}")
    return r2(asset.cost / Decimal(asset.useful_life_years))


def period_depreciation(asset: FixedAsset, cfg: DomainConfig) -> Decimal:
    """Depreciation to book at fiscal year-end inside the accounting period."""
    p_end: date = cfg.raw["period"]["end"]
    if asset.acquisition_date > p_end:
        return ZERO
    annual = annual_depreciation(asset)
    if cfg.raw.get("depreciation", {}).get("full_year_in_acquisition_year", True):
        return annual
    months = (p_end.year - asset.acquisition_date.year) * 12 + p_end.month - asset.acquisition_date.month + 1
    return r2(annual * Decimal(min(months, 12)) / Decimal(12))


def profit_before_tax(cfg: DomainConfig, B: dict[str, Decimal]) -> Decimal:
    """PBT = -(sum of class-6 IS balances excluding 691) from balances B."""
    return -sum((B.get(c, ZERO) for c, a in cfg.accounts.items() if a.statement == "IS" and c != "691"), ZERO)


def stage_rows(cfg: DomainConfig, stage: int, B: dict[str, Decimal]) -> list[tuple[str, Decimal, str]]:
    """Signed (debit-positive) rows of one system voucher computed from balances B."""
    acc = cfg.accounts
    rows: list[tuple[str, Decimal, str]] = []
    if stage == 1:
        for code in sorted(c for c, a in acc.items() if a.type == "COST_7A"):
            bal = B.get(code, ZERO)
            refl = acc[code].reflects_to
            if not refl or refl not in acc or not acc[refl].reflects_to:
                continue
            target = acc[refl].reflects_to
            rows += [
                (target, bal, f"Reflection {code}->{target}"),
                (refl, -bal, f"Reflection account {refl}"),
                (refl, bal, f"Close {refl}"),
                (code, -bal, f"Close {code}"),
            ]
    elif stage == 2:
        rows += settlement_rows(cfg, B)
    elif stage == 3:
        pbt = profit_before_tax(cfg, B)
        rate = Decimal(str(cfg.raw["tax"]["corporate_tax_rate"]))
        tax = max(ZERO, r2(pbt * rate))
        rows += [("691", tax, f"Tax provision {rate:%}"), ("370", -tax, "Corporate tax payable")]
    elif stage == 4:
        is_codes = sorted(c for c, a in acc.items() if a.statement == "IS")
        closing = [(c, -B.get(c, ZERO)) for c in is_codes]
        rows += [(c, s, f"Close {c} to 690") for c, s in closing]
        rows += [
            ("690", sum((max(-s, ZERO) for _, s in closing), ZERO), "690 counterpart (credit-balance accounts)"),
            ("690", -sum((max(s, ZERO) for _, s in closing), ZERO), "690 counterpart (debit-balance accounts)"),
        ]
        profit = -sum((B.get(c, ZERO) for c in is_codes), ZERO)
        rows += [
            ("690", profit, "Transfer 690 to 692"),
            ("692", -profit, "Transfer 690 to 692"),
            ("692", max(profit, ZERO), "Net profit to 590"),
            ("590", -max(profit, ZERO), "Net profit"),
            ("591", max(-profit, ZERO), "Net loss"),
            ("692", -max(-profit, ZERO), "Net loss to 591"),
        ]
    elif stage == 5:
        for c in sorted(c for c, a in acc.items() if a.statement == "BS"):
            rows.append((c, -B.get(c, ZERO), f"Closing {c}"))
    return rows


def validate_system_voucher(
    cfg: DomainConfig,
    header_errors: set[str] | None,
    vno: str | None,
    lines: list[Posting],
    tol: Decimal,
) -> set[str]:
    """E18: a system voucher is accepted as a whole or not at all."""
    if vno is None:
        return {"E18"}
    errs: set[str] = set()
    if header_errors:
        errs.add("E18")
    dr = cr = ZERO
    for p in lines:
        if p.account not in cfg.accounts or p.debit < 0 or p.credit < 0 or (p.debit > 0 and p.credit > 0):
            errs.add("E18")
        dr += p.debit
        cr += p.credit
    if abs(dr - cr) > tol:
        errs.add("E18")
    return errs


def run_stages(
    cfg: DomainConfig,
    B0: dict[str, Decimal],
    sys_headers: dict[int, Voucher],
    header_errors: dict[str, set[str]],
    tol: Decimal,
    hook: Callable[[int, list[Posting]], list[Posting]] | None = None,
):
    """Compute stages B1..B5. Returns (stages, system_lines, system_voucher_errors)."""
    stages = {"B0": dict(B0)}
    B = defaultdict(Decimal, B0)
    system_lines: list[Posting] = []
    sys_errs: dict[str, set[str]] = {}
    for stage in range(1, 6):
        h = sys_headers.get(stage)
        vno = h.voucher_no if h else None
        key = vno or f"<missing stage {stage}>"
        rows = stage_rows(cfg, stage, B)
        plines = [
            Posting(
                key,
                str(n + 1),
                a,
                *signed_to_drcr(amt),
                "SYSTEM",
                STAGE_PHASE[stage],
                stage,
                desc,
                h.voucher_date if h else None,
                None,
                "SYS",
            )
            for n, (a, amt, desc) in enumerate(rows)
        ]
        if hook:
            plines = hook(stage, plines)
        errs = validate_system_voucher(cfg, header_errors.get(vno, set()) if vno else None, vno, plines, tol)
        sys_errs[key] = errs
        if not errs:
            system_lines += plines
            for p in plines:
                B[p.account] += p.debit - p.credit
        stages[f"B{stage}"] = dict(B)
    return stages, system_lines, sys_errs


def voucher_fingerprint(v: Voucher, lines: list[VoucherLine]) -> str:
    """Stable SHA-256 fingerprint of a voucher's header and lines (for closing register)."""
    parts = [f"{v.voucher_no}|{v.voucher_date}|{v.phase}|{v.voucher_type}"]
    for l in sorted(lines, key=lambda x: str(x.line_no)):
        parts.append(
            f"{l.line_no}|{l.account_code}|{l.debit}|{l.credit}|{l.party_code}|{l.product_code}|"
            f"{l.quantity}|{l.vat_rate}|{l.ref_voucher_no}"
        )
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def build_closing_register(
    vouchers: list[Voucher],
    lines_by_v: dict[str, list[VoucherLine]],
    valid: list[str],
) -> list[dict[str, str]]:
    """Snapshot to persist in period_closings.voucher_register_json when closing."""
    hdr = {v.voucher_no: v for v in vouchers}
    return [{"vno": vno, "fingerprint": voucher_fingerprint(hdr[vno], lines_by_v.get(vno, []))} for vno in valid]


def period_lock_status(
    cfg: DomainConfig,
    vouchers: list[Voucher],
    lines_by_v: dict[str, list[VoucherLine]],
) -> tuple[set[str], dict]:
    """Return (vouchers blocked with E22, status info)."""
    lock = cfg.raw.get("period_lock") or {}
    status = lock.get("status", "OPEN")
    reg = {r["vno"]: r["fingerprint"] for r in lock.get("register") or []}
    changed: set[str] = set()
    current = set()
    for v in vouchers:
        if v.voucher_type in SYSTEM_STAGE:
            continue
        current.add(v.voucher_no)
        if reg.get(v.voucher_no) != voucher_fingerprint(v, lines_by_v.get(v.voucher_no, [])):
            changed.add(v.voucher_no)
    removed = set(reg) - current
    info = {
        "status": status,
        "changed_or_new": sorted(changed) if status != "OPEN" else [],
        "removed": sorted(removed) if status != "OPEN" else [],
        "reclose_required": status == "REOPENED" and bool(changed or removed),
    }
    blocked = changed if status == "CLOSED" else set()
    return blocked, info
