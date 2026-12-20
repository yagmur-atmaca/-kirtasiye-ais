"""Pure-Python reporting engine (reused from v1.0.1 src/ais_builder/reporting_engine.py)."""
from __future__ import annotations

from decimal import Decimal

from akademi_ais.core.money import ZERO, safe_div
from akademi_ais.domain.model import DomainConfig, Posting

BS_GROUPS = {
    "BS.I": "Current Assets",
    "BS.II": "Non-Current Assets",
    "BS.III": "Current Liabilities",
    "BS.IV": "Non-Current Liabilities",
    "BS.V": "Equity",
}


def income_statement(cfg: DomainConfig, B3: dict[str, Decimal]) -> list[dict]:
    """MSUGT income statement from ADJUSTED, pre-closing balances (B3)."""
    acc = cfg.accounts

    def line(fs: str) -> Decimal:
        return -sum((B3.get(c, ZERO) for c, a in acc.items() if a.fs_line == fs), ZERO)

    A, Bd, Dc, E, F, G, H, K = (line(x) for x in ("IS.A", "IS.B", "IS.D", "IS.E", "IS.F", "IS.G", "IS.H", "IS.K"))
    C = A + Bd
    GP = C + Dc
    OP = GP + E
    ORD = OP + F + G + H
    PBT = ORD
    NP = PBT + K
    return [
        {"line": "A", "key": "gross_sales", "name": "Gross Sales", "amount": A},
        {"line": "B", "key": "sales_deductions", "name": "Sales Returns and Deductions (-)", "amount": Bd},
        {"line": "C", "key": "net_sales", "name": "Net Sales", "amount": C},
        {"line": "D", "key": "cost_of_sales", "name": "Cost of Goods Sold (-)", "amount": Dc},
        {"line": "", "key": "gross_profit", "name": "Gross Profit", "amount": GP},
        {"line": "E", "key": "operating_expenses", "name": "Operating Expenses (-)", "amount": E},
        {"line": "", "key": "operating_profit", "name": "Operating Profit", "amount": OP},
        {"line": "F", "key": "other_income", "name": "Other Ordinary Income and Gains", "amount": F},
        {"line": "G", "key": "other_expenses", "name": "Other Ordinary Expenses and Losses (-)", "amount": G},
        {"line": "H", "key": "financing_expenses", "name": "Financing Expenses (-)", "amount": H},
        {"line": "", "key": "ordinary_profit", "name": "Ordinary Profit", "amount": ORD},
        {"line": "I/J", "key": "extraordinary", "name": "Extraordinary Income / Expenses", "amount": ZERO},
        {"line": "", "key": "profit_before_tax", "name": "Profit Before Tax", "amount": PBT},
        {"line": "K", "key": "tax_expense", "name": "Tax Expense (-)", "amount": K},
        {"line": "", "key": "net_profit", "name": "Net Profit or Loss for the Period", "amount": NP},
    ]


def balance_sheet(cfg: DomainConfig, B4: dict[str, Decimal]) -> dict:
    """Balance sheet from B4 (after P&L closing). Contra accounts net within their line."""
    acc = cfg.accounts
    lines: dict[str, dict] = {}
    for fs in sorted(cfg.fs_lines.values(), key=lambda f: f.order):
        if fs.side not in ("ASSET", "LIAB_EQ"):
            continue
        sign = 1 if fs.side == "ASSET" else -1
        detail = {
            c: sign * B4.get(c, ZERO)
            for c, a in sorted(acc.items())
            if a.fs_line == fs.code and B4.get(c, ZERO) != 0
        }
        lines[fs.code] = {
            "side": fs.side,
            "name_en": fs.name_en,
            "name_tr": fs.name_tr,
            "amount": sum(detail.values(), ZERO),
            "accounts": detail,
        }
    groups = {
        name: sum((v["amount"] for k, v in lines.items() if k.rsplit(".", 1)[0] == g), ZERO)
        for g, name in BS_GROUPS.items()
    }
    tot_a = groups["Current Assets"] + groups["Non-Current Assets"]
    equity = groups["Equity"]
    liab = groups["Current Liabilities"] + groups["Non-Current Liabilities"]
    return {
        "lines": lines,
        "groups": groups,
        "total_assets": tot_a,
        "total_liabilities": liab,
        "total_equity": equity,
        "total_liabilities_equity": liab + equity,
        "difference": tot_a - (liab + equity),
    }


def equity_changes(postings: list[Posting]) -> dict:
    """Statement of changes in equity (columns: 500, 501, 590/591)."""
    cols = {"share_capital": {"500"}, "unpaid_capital": {"501"}, "net_profit": {"590", "591"}}

    def mv(codes, pred) -> Decimal:
        return -sum((p.debit - p.credit for p in postings if p.account in codes and pred(p)), ZERO)

    rows = {
        "opening_balance": {k: ZERO for k in cols},
        "capital_commitment": {
            k: mv(c, lambda p: p.phase == "OPN" and (p.account == "500" or (p.account == "501" and p.debit > 0)))
            for k, c in cols.items()
        },
        "capital_paid_in": {
            k: mv(c, lambda p: p.phase == "OPN" and p.account == "501" and p.credit > 0)
            for k, c in cols.items()
        },
        "capital_reductions": {
            k: mv(c, lambda p: p.phase in ("REG", "ADJ") and p.account in ("500", "501"))
            for k, c in cols.items()
        },
        "net_profit_for_period": {k: mv(c, lambda p: p.stage == 4) for k, c in cols.items()},
        "profit_distributions": {k: ZERO for k in cols},
        "other_movements": {k: ZERO for k in cols},
    }
    rows["closing_balance"] = {k: sum((rows[r][k] for r in rows), ZERO) for k in cols}
    for r in rows.values():
        r["total"] = sum(r.values(), ZERO)
    rows["capital_contributions"] = {"total": rows["capital_commitment"]["total"] + rows["capital_paid_in"]["total"]}
    return rows


def dashboard_kpis(
    is_rows: list[dict],
    bs: dict,
    B4: dict[str, Decimal],
    inventory_value: Decimal,
    vat: dict,
    valid: int,
    invalid: int,
) -> dict:
    """23 dashboard indicators for Desktop UI & parity checks."""
    f = {r["key"]: r["amount"] for r in is_rows}
    g = bs["groups"]
    cogs = -f["cost_of_sales"]
    avg_inv = (ZERO + inventory_value) / 2
    cash, bank = B4.get("100", ZERO), B4.get("102", ZERO)
    return {
        "gross_sales": f["gross_sales"],
        "net_sales": f["net_sales"],
        "gross_profit": f["gross_profit"],
        "net_profit": f["net_profit"],
        "gross_profit_margin": safe_div(f["gross_profit"], f["net_sales"]),
        "net_profit_margin": safe_div(f["net_profit"], f["net_sales"]),
        "cash_balance": cash,
        "bank_balance": bank,
        "cash_and_bank_total": cash + bank,
        "inventory_value": inventory_value,
        "accounts_receivable": B4.get("120", ZERO),
        "accounts_payable": -B4.get("320", ZERO),
        "current_assets": g["Current Assets"],
        "current_liabilities": g["Current Liabilities"],
        "total_assets": bs["total_assets"],
        "total_liabilities": bs["total_liabilities"],
        "total_equity": bs["total_equity"],
        "current_ratio": safe_div(g["Current Assets"], g["Current Liabilities"]),
        "inventory_turnover": safe_div(cogs, avg_inv),
        "vat_payable": vat["vat_payable_360"],
        "vat_carried_forward": vat["vat_carried_forward_190"],
        "valid_voucher_count": valid,
        "invalid_voucher_count": invalid,
    }
