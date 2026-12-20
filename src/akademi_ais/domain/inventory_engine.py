"""Pure-Python perpetual inventory & Moving Weighted Average engine (reused from v1.0.1)."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from akademi_ais.core.money import ZERO, r2
from akademi_ais.domain.model import VoucherLine
from akademi_ais.domain.validation_engine import ValidationState, line_key


@dataclass
class Movement:
    voucher_no: str
    line_no: int
    date: date
    product: str
    kind: str                    # PURCHASE | PURCHASE_RETURN | SALE | SALES_RETURN
    ref_voucher_no: str | None
    prev_qty: Decimal
    prev_value: Decimal
    prev_avg: Decimal
    qty_in: Decimal
    qty_out: Decimal
    unit_cost: Decimal
    sales_unit_price: Decimal | None
    in_value: Decimal
    out_cost: Decimal
    cogs: Decimal                # signed: + => Dr 621 / Cr 153
    qty_after: Decimal
    value_after: Decimal
    avg_after: Decimal
    residue_adj: Decimal = ZERO

    @property
    def qty(self) -> Decimal:
        return self.qty_in - self.qty_out

    @property
    def avg_before(self) -> Decimal:
        return self.prev_avg


def movement_kind(l: VoucherLine) -> str | None:
    if not l.product_code:
        return None
    if l.account_code == "153":
        return "PURCHASE" if l.debit > 0 else "PURCHASE_RETURN"
    if l.account_code == "600" and l.credit > 0:
        return "SALE"
    if l.account_code == "610" and l.debit > 0:
        return "SALES_RETURN"
    return None


def process_inventory(
    lines: list[VoucherLine],
    st: ValidationState,
    tol: Decimal,
    *,
    opening_stock: dict[str, dict[str, Decimal]] | None = None,
):
    """Run return checks (E16/E17) and stock costing (E13/E18) voucher by voucher."""
    stock: dict[str, dict[str, Decimal]] = defaultdict(lambda: {"qty": ZERO, "value": ZERO, "last_avg": ZERO})
    if opening_stock:
        for pcode, s in opening_stock.items():
            q = s.get("qty", ZERO)
            v = s.get("value", ZERO)
            stock[pcode] = {"qty": q, "value": v, "last_avg": (v / q) if q > 0 else ZERO}

    sale_cost: dict[tuple, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    returned: dict[tuple, Decimal] = defaultdict(Decimal)
    accepted: set[str] = set()
    moves: list[Movement] = []
    rejected: list[Movement] = []

    seen, voucher_order = set(), []
    ordered_by_v: dict[str, list[int]] = defaultdict(list)
    for i in st.order:
        vno = lines[i].voucher_no
        ordered_by_v[vno].append(i)
        if vno not in seen:
            seen.add(vno)
            voucher_order.append(vno)

    def key(i):
        return line_key(lines, st.headers, i)

    for vno in voucher_order:
        idx = ordered_by_v[vno]
        v_ret: dict[tuple, Decimal] = defaultdict(Decimal)
        for i in idx:
            l = lines[i]
            kind = movement_kind(l)
            if kind not in ("SALES_RETURN", "PURCHASE_RETURN"):
                continue
            want = "SALE" if kind == "SALES_RETURN" else "PURCHASE"
            ref = l.ref_voucher_no
            orig = (
                [
                    j
                    for j in st.lines_by_v.get(ref, [])
                    if movement_kind(lines[j]) == want and lines[j].product_code == l.product_code
                ]
                if ref
                else []
            )
            q = l.quantity or ZERO
            bad = not ref or ref not in st.headers or not orig or key(orig[0]) >= key(i) or ref not in accepted
            if not bad:
                orig_qty = sum((lines[j].quantity for j in orig), ZERO)
                if returned[(ref, l.product_code)] + v_ret[(ref, l.product_code)] + q > orig_qty:
                    bad = True
                elif kind == "PURCHASE_RETURN":
                    orig_val = sum((lines[j].debit for j in orig), ZERO)
                    if abs(l.credit - r2(q * orig_val / orig_qty)) > tol:
                        st.lerr[i].add("E17")
            if bad:
                st.lerr[i].add("E16")
            else:
                v_ret[(ref, l.product_code)] += q

        if vno not in st.headers or st.voucher_codes(vno):
            continue

        sim = {}
        vmoves: list[Movement] = []
        failed = False
        for i in idx:
            l = lines[i]
            kind = movement_kind(l)
            if kind is None:
                continue
            s = sim.setdefault(l.product_code, dict(stock[l.product_code]))
            q = l.quantity
            pq, pv = s["qty"], s["value"]
            pavg = pv / pq if pq > 0 else s["last_avg"]
            q_in = q_out = in_v = out_c = cogs = resid = ZERO
            price = None
            if kind == "PURCHASE":
                in_v, q_in = l.debit, q
                unit = l.debit / q
                s["qty"] += q
                s["value"] += in_v
            elif kind == "PURCHASE_RETURN":
                out_c, q_out = l.credit, q
                unit = l.credit / q
                s["qty"] -= q
                s["value"] -= out_c
                if s["qty"] == 0 and s["value"] != 0:
                    resid = s["value"]
                    cogs = resid
                    s["value"] = ZERO
            elif kind == "SALE":
                q_out = q
                price = l.credit / q
                new_q = pq - q
                out_c = pv if new_q == 0 else r2(q * pavg)
                unit = out_c / q
                s["qty"] = new_q
                s["value"] -= out_c
                cogs = out_c
            else:  # SALES_RETURN at original sale unit cost
                oq, oc = sale_cost.get((l.ref_voucher_no, l.product_code), (ZERO, ZERO))
                if oq == 0:
                    st.lerr[i].add("E18")
                    failed = True
                    continue
                q_in = q
                price = l.debit / q
                in_v = r2(q * oc / oq)
                unit = oc / oq
                s["qty"] += q
                s["value"] += in_v
                cogs = -in_v
            if s["qty"] > 0:
                s["last_avg"] = s["value"] / s["qty"]
            if s["qty"] < 0 or s["value"] < -tol:
                st.lerr[i].add("E13")
                failed = True
            vmoves.append(
                Movement(
                    vno,
                    l.line_no,
                    st.headers[vno].voucher_date,
                    l.product_code,
                    kind,
                    l.ref_voucher_no,
                    pq,
                    pv,
                    pavg,
                    q_in,
                    q_out,
                    unit,
                    price,
                    in_v,
                    out_c,
                    cogs,
                    s["qty"],
                    s["value"],
                    s["value"] / s["qty"] if s["qty"] > 0 else ZERO,
                    resid,
                )
            )
        if failed:
            rejected += vmoves
            continue
        for p, s in sim.items():
            stock[p] = s
        for m in vmoves:
            if m.kind == "SALE":
                sale_cost[(vno, m.product)][0] += m.qty_out
                sale_cost[(vno, m.product)][1] += m.out_cost
            elif m.kind in ("SALES_RETURN", "PURCHASE_RETURN") and m.ref_voucher_no:
                returned[(m.ref_voucher_no, m.product)] += m.qty_in + m.qty_out
        moves += vmoves
        accepted.add(vno)
    return moves, rejected, stock, accepted
