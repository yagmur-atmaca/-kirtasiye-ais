"""Pure-Python validation engine (reused from v1.0.1 src/ais_builder/validation_engine.py).

Enforces static voucher and line controls E01–E12, E14, E19–E23 using embedded error codes.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from akademi_ais.core.money import ZERO
from akademi_ais.domain.closing_engine import STAGE_PHASE, SYSTEM_STAGE, period_lock_status
from akademi_ais.domain.model import DomainConfig, PHASES, VOUCHER_TYPES, Voucher, VoucherLine
from akademi_ais.domain.vat_engine import check_voucher_vat

MANUAL_PHASES = {"OPN", "REG", "ADJ"}


@dataclass
class ValidationState:
    headers: dict[str, Voucher]
    verr: dict[str, set[str]]
    lerr: dict[int, set[str]]
    lines_by_v: dict[str, list[int]]
    order: list[int]
    lock_info: dict = field(default_factory=dict)
    sys_headers: dict[int, Voucher] = field(default_factory=dict)

    def voucher_codes(self, vno: str, exclude: tuple[str, ...] = ()) -> set[str]:
        codes = set(self.verr.get(vno, set()))
        for i in self.lines_by_v.get(vno, []):
            codes |= self.lerr[i]
        return codes - set(exclude)


def line_key(lines: list[VoucherLine], headers: dict[str, Voucher], i: int):
    l = lines[i]
    h = headers.get(l.voucher_no)
    d = h.voucher_date if h and isinstance(h.voucher_date, date) else date.max
    return (d, str(l.voucher_no or ""), int(l.line_no) if isinstance(l.line_no, int) else 10**9)


def validate_inputs(
    cfg: DomainConfig,
    vouchers: list[Voucher],
    lines: list[VoucherLine],
    *,
    enforce_entry_order: bool,
    tol: Decimal,
) -> ValidationState:
    acc = cfg.accounts
    p_start, p_end = cfg.raw["period"]["start"], cfg.raw["period"]["end"]
    vcount: dict[str, int] = defaultdict(int)
    for v in vouchers:
        vcount[v.voucher_no] += 1
    headers: dict[str, Voucher] = {}
    for v in vouchers:
        headers.setdefault(v.voucher_no, v)
    verr: dict[str, set[str]] = defaultdict(set)
    lerr: dict[int, set[str]] = defaultdict(set)
    lines_by_v: dict[str, list[int]] = defaultdict(list)
    for i, l in enumerate(lines):
        lines_by_v[l.voucher_no].append(i)

    # Header checks
    sys_headers: dict[int, Voucher] = {}
    for v in vouchers:
        e = verr[v.voucher_no]
        if not v.voucher_no or not v.description or v.phase not in PHASES or v.voucher_type not in VOUCHER_TYPES:
            e.add("E03")
        if not isinstance(v.voucher_date, date) or not (p_start <= v.voucher_date <= p_end):
            e.add("E07")
        if vcount[v.voucher_no] > 1:
            e.add("E08")
        if v.voucher_type in SYSTEM_STAGE:
            stage = SYSTEM_STAGE[v.voucher_type]
            if v.phase != STAGE_PHASE[stage]:
                e.add("E03")
            if lines_by_v.get(v.voucher_no):
                e.add("E10")
            if v.voucher_date != p_end:
                e.add("E23")
            if stage in sys_headers:
                e.add("E23")
            else:
                sys_headers[stage] = v
        else:
            if v.phase in ("CLP", "CLB"):
                e.add("E23")
            elif v.phase not in MANUAL_PHASES:
                e.add("E03")
            idx = lines_by_v.get(v.voucher_no, [])
            if not idx:
                e.add("E10")
            elif len(idx) < 2:
                e.add("E20")
            tdr = sum((lines[i].debit for i in idx), ZERO)
            tcr = sum((lines[i].credit for i in idx), ZERO)
            if abs(tdr - tcr) > tol:
                e.add("E04")

    # Period lock (E22)
    blocked, lock_info = period_lock_status(cfg, vouchers, {k: [lines[i] for i in ix] for k, ix in lines_by_v.items()})
    for vno in blocked:
        verr[vno].add("E22")

    # Line checks
    seen_ln: dict[tuple, int] = defaultdict(int)
    seen_prod: dict[tuple, int] = defaultdict(int)
    for l in lines:
        seen_ln[(l.voucher_no, l.line_no)] += 1
        if l.product_code:
            seen_prod[(l.voucher_no, l.product_code)] += 1

    keyed = [
        (i, line_key(lines, headers, i))
        for i, l in enumerate(lines)
        if headers.get(l.voucher_no) is not None and isinstance(headers[l.voucher_no].voucher_date, date)
    ]
    if enforce_entry_order and keyed:
        pre, mx = [], None
        for _, k in keyed:
            pre.append(mx)
            mx = k if mx is None or k > mx else mx
        suf, mn = [None] * len(keyed), None
        for n in range(len(keyed) - 1, -1, -1):
            suf[n] = mn
            k = keyed[n][1]
            mn = k if mn is None or k < mn else mn
        for n, (i, k) in enumerate(keyed):
            if (pre[n] is not None and k < pre[n]) or (suf[n] is not None and k > suf[n]):
                lerr[i].add("E14")

    for i, l in enumerate(lines):
        e = lerr[i]
        if l.voucher_no not in headers:
            e.add("E10")
        if l.voucher_no is None or l.line_no is None or not l.account_code or not str(l.description).strip():
            e.add("E03")
        a = acc.get(l.account_code or "")
        if l.account_code and a is None:
            e.add("E01")
        elif a is not None:
            hv = headers.get(l.voucher_no)
            is_opening_cf = bool(
                hv is not None
                and hv.phase == "OPN"
                and hv.voucher_no.startswith("OPN-CF-")
                and str(a.code)[:1] in ("1", "2", "3", "4", "5")
            )
            if not a.postable or (a.system_only and not is_opening_cf):
                e.add("E02")
            if not a.active:
                e.add("E19")
        if (l.debit > 0) + (l.credit > 0) != 1:
            e.add("E05")
        if l.debit < 0 or l.credit < 0 or (l.quantity is not None and l.quantity <= 0):
            e.add("E06")
        if seen_ln[(l.voucher_no, l.line_no)] > 1:
            e.add("E09")
        if a is not None and a.party:
            p = cfg.parties.get(l.party_code or "")
            if p is None or p.type != a.party:
                e.add("E11")
        elif l.party_code and l.party_code not in cfg.parties:
            e.add("E11")
        if a is not None and a.product:
            if l.product_code not in cfg.products or l.quantity is None:
                e.add("E12")
            if (a.code == "600" and l.debit > 0) or (a.code == "610" and l.credit > 0):
                e.add("E12")
            if l.product_code and seen_prod[(l.voucher_no, l.product_code)] > 1:
                e.add("E12")
        elif l.product_code or l.quantity is not None:
            e.add("E12")

    # VAT (E21)
    for vno, idx in lines_by_v.items():
        for i, codes in check_voucher_vat(cfg, [(i, lines[i]) for i in idx]).items():
            lerr[i] |= codes

    order = sorted(range(len(lines)), key=lambda i: line_key(lines, headers, i))
    return ValidationState(headers, verr, lerr, lines_by_v, order, lock_info, sys_headers)
