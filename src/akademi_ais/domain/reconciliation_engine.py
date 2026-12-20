"""Pure-Python reconciliation engine R01–R18 (reused from v1.0.1 src/ais_builder/reconciliation_engine.py)."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from akademi_ais.core.money import ZERO, r2
from akademi_ais.domain.ledger_engine import general_ledger
from akademi_ais.domain.model import DomainConfig


def _ctl(cid, name, expected, actual, tol, evidence, legacy=None):
    diff = (actual - expected) if isinstance(actual, Decimal) else None
    ok = abs(diff) <= tol if diff is not None else expected == actual
    return {
        "control_id": cid,
        "control_name": name,
        "expected": expected,
        "actual": actual,
        "difference": diff if diff is not None else ("" if ok else "mismatch"),
        "status": "PASS" if ok else "FAIL",
        "evidence": evidence,
        "legacy": legacy,
    }


def reconcile(cfg: DomainConfig, res, tol: Decimal) -> tuple[list[dict], dict[str, dict]]:
    acc = cfg.accounts
    B0, B3, B4, B5 = (res.stages[k] for k in ("B0", "B3", "B4", "B5"))
    allp = res.postings + res.system_lines
    c: list[dict] = []

    by_v = defaultdict(Decimal)
    for p in allp:
        by_v[p.voucher_no] += p.debit - p.credit
    worst = max((abs(v) for v in by_v.values()), default=ZERO)
    c.append(_ctl("R01", "Every posted voucher balanced (debit = credit)", ZERO, worst, tol, f"{len(by_v)} vouchers checked; max |D-C| = {worst}"))

    jd = sum((r["debit"] for r in res.journal), ZERO)
    jc = sum((r["credit"] for r in res.journal), ZERO)
    c.append(_ctl("R02", "General journal total debit = total credit", jd, jc, tol, f"{len(res.journal)} journal lines; D {jd} / C {jc}"))

    gd = sum((g["total_debit"] for g in res.ledger.values()), ZERO)
    c.append(_ctl("R03", "General journal = general ledger (total debits)", jd, gd, tol, f"{len(res.ledger)} ledger accounts"))

    led3 = general_ledger(cfg, res.journal, max_stage=3)
    diffs = []
    for code, g in led3.items():
        signed = g["closing_balance"] * (-1 if g["normal"] == "C" else 1)
        if abs(signed - B3.get(code, ZERO)) > tol:
            diffs.append(code)
    c.append(_ctl("R04", "General ledger closing balances = adjusted trial balance (B3)", 0, len(diffs), 0, f"accounts differing: {diffs or 'none'}"))

    t = res.trial_balances["adjusted"]["totals"]
    r05_err = max(abs(t["debit"] - t["credit"]), abs(t["debit_balance"] - t["credit_balance"]))
    c.append(_ctl("R05", "Adjusted TB: debit = credit and debit balances = credit balances", ZERO, r05_err, tol, f"movements {t['debit']}/{t['credit']}; balances {t['debit_balance']}/{t['credit_balance']}", "S01"))
    for name in ("unadjusted", "post_closing"):
        tt = res.trial_balances[name]["totals"]
        c.append(_ctl(f"R05{name[0].upper()}", f"{name.replace('_', '-').title()} TB balanced", tt["debit_balance"], tt["credit_balance"], tol, f"balances {tt['debit_balance']}/{tt['credit_balance']}"))

    bs = res.balance_sheet
    c.append(_ctl("R06", "Balance sheet: total assets = liabilities + equity", bs["total_assets"], bs["total_liabilities_equity"], tol, f"assets {bs['total_assets']}", "S02"))

    np_ = res.figures["net_profit"]
    eq_np = -(B4.get("590", ZERO) + B4.get("591", ZERO))
    c.append(_ctl("R07", "Income statement net profit = 590/591 balance", np_, eq_np, tol, f"590 {-B4.get('590', ZERO)}, 591 {B4.get('591', ZERO)}", "S03"))

    c.append(_ctl("R08", "Statement of changes in equity closing = balance-sheet equity", bs["total_equity"], res.equity_changes["closing_balance"]["total"], tol, "SOCE vs BS.V", "S06"))

    sub = sum((v["value"] for v in res.inventory.values()), ZERO)
    c.append(_ctl("R09", "Inventory sub-ledger = GL 153 Merchandise", B4.get("153", ZERO), sub, tol, f"{len(res.movements)} accepted stock movements", "E15"))

    mv_cogs = sum((m.cogs for m in res.movements), ZERO)
    c.append(_ctl("R10", "Net cost of sales from stock movements = GL 621", B0.get("621", ZERO), mv_cogs, tol, "sales out-costs - sales-return costs + residue adjustments"))

    for cid, code, typ in (("R11", "120", "CUSTOMER"), ("R12", "320", "SUPPLIER")):
        subl = sum((e["balance"] for e in res.party_ledgers.values() if e["type"] == typ), ZERO)
        gl = B4.get(code, ZERO) * (1 if typ == "CUSTOMER" else -1)
        c.append(_ctl(cid, f"{typ.title()} sub-ledger = GL {code}", gl, subl, tol, ", ".join(f"{k} {v['balance']}" for k, v in res.party_ledgers.items() if v["type"] == typ) or "no open items"))

    vr = res.vat_summary
    rin = sum((v.get("input_vat", ZERO) for v in vr["by_rate"].values()), ZERO)
    rout = sum((v.get("output_vat", ZERO) for v in vr["by_rate"].values()), ZERO)
    r13_err = max(abs(rin - B0.get("191", ZERO)), abs(rout - (-B0.get("391", ZERO))))
    c.append(_ctl("R13", "VAT report (by rate) = 191 / 391 balances before settlement", ZERO, r13_err, tol, f"input {rin} vs 191 {B0.get('191', ZERO)}; output {rout} vs 391 {-B0.get('391', ZERO)}"))

    settle = vr["net_input_vat"] - vr["net_output_vat"]
    c.append(_ctl("R13B", "VAT settlement: carried forward - payable = net input - net output", settle, vr["vat_carried_forward_190"] - vr["vat_payable_360"], tol, "stage-2 lines"))

    clearing = ["191", "391", "690", "692"] + [k for k, a in acc.items() if a.type in ("COST_7A", "REFLECTION_7A") or a.statement == "IS"]
    nz = [k for k in clearing if abs(B4.get(k, ZERO)) > tol]
    c.append(_ctl("R14", "After closing: income, expense, 7/A, VAT and 690/692 accounts are zero (B4)", 0, len(nz), 0, f"non-zero: {nz or 'none'}", "S05"))

    nz5 = [k for k, v in B5.items() if abs(v) > tol]
    c.append(_ctl("R14B", "After balance-sheet closing entry every account is zero (B5)", 0, len(nz5), 0, f"non-zero: {nz5 or 'none'}", "S04"))

    refl_ok = all(
        abs(B3.get(acc[acc[k].reflects_to].reflects_to, ZERO) - B0.get(k, ZERO) - (B0.get(acc[acc[k].reflects_to].reflects_to, ZERO))) <= tol
        for k, a in acc.items()
        if a.type == "COST_7A" and a.reflects_to in acc and acc[a.reflects_to].reflects_to
    )
    rate = Decimal(str(cfg.raw["tax"]["corporate_tax_rate"]))
    exp_tax = max(ZERO, r2(res.figures["profit_before_tax"] * rate))
    c.append(
        _ctl("R15", "System entries consistent with user entries (7/A reflection, tax = rate x PBT)", exp_tax, res.figures["tax"], tol, f"reflection consistent: {refl_ok}; rate {rate}")
        | ({} if refl_ok else {"status": "FAIL"})
    )

    c.append(_ctl("R16", "Unpaid capital (501) balance is zero", ZERO, B4.get("501", ZERO), tol, f"500 = {-B4.get('500', ZERO)}"))

    bad = [k for k, e in res.system_voucher_errors.items() if e]
    c.append(_ctl("R17", "All system vouchers valid and posted once (E18/E23)", 0, len(bad), 0, f"rejected: {bad or 'none'}", "SYS"))

    li = res.lock_info
    c.append(_ctl("R18", "Period lock: no re-closing required", False, bool(li.get("reclose_required")), 0, f"status {li.get('status')}; changed {li.get('changed_or_new')}; removed {li.get('removed')}"))

    legacy = {x["legacy"]: {"desc": x["control_name"], "ok": x["status"] == "PASS"} for x in c if x["legacy"]}
    if "E15" in legacy:
        legacy["E15"].update(subledger=sub, gl_153=B4.get("153", ZERO))
    return c, legacy
