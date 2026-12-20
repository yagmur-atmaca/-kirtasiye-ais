"""Pure-Python Accounting Engine orchestrator (reused from v1.0.1 src/ais_builder/accounting_engine.py).

Zero YAML, zero SQLAlchemy, zero PySide6 dependencies.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable

from akademi_ais.core.money import ZERO, dec, signed_to_drcr
from akademi_ais.domain.closing_engine import SYSTEM_STAGE, run_stages
from akademi_ais.domain.inventory_engine import Movement, process_inventory
from akademi_ais.domain.ledger_engine import general_journal, general_ledger, party_subledgers, trial_balance
from akademi_ais.domain.model import DomainConfig, Posting, Voucher, VoucherLine
from akademi_ais.domain.reconciliation_engine import reconcile
from akademi_ais.domain.reporting_engine import balance_sheet, dashboard_kpis, equity_changes, income_statement
from akademi_ais.domain.validation_engine import MANUAL_PHASES, validate_inputs
from akademi_ais.domain.vat_engine import vat_report


@dataclass
class Result:
    voucher_errors: dict[str, set[str]]
    line_errors: dict[int, set[str]]
    valid_vouchers: list[str]
    invalid_vouchers: list[str]
    movements: list[Movement]
    rejected_movements: list[Movement]
    postings: list[Posting]
    system_lines: list[Posting]
    system_voucher_errors: dict[str, set[str]]
    stages: dict[str, dict[str, Decimal]]
    lock_info: dict = field(default_factory=dict)
    journal: list[dict] = field(default_factory=list)
    ledger: dict[str, dict] = field(default_factory=dict)
    trial_balances: dict[str, dict] = field(default_factory=dict)
    trial_balance: list[dict] = field(default_factory=list)
    post_closing_tb: list[dict] = field(default_factory=list)
    party_ledgers: dict[str, dict] = field(default_factory=dict)
    income_statement: list[dict] = field(default_factory=list)
    balance_sheet: dict = field(default_factory=dict)
    equity_changes: dict = field(default_factory=dict)
    vat_summary: dict = field(default_factory=dict)
    inventory: dict[str, dict] = field(default_factory=dict)
    reconciliation: list[dict] = field(default_factory=list)
    controls: dict[str, dict] = field(default_factory=dict)
    figures: dict[str, Decimal] = field(default_factory=dict)
    kpis: dict = field(default_factory=dict)

    def control_ok(self, code: str) -> bool:
        return self.controls[code]["ok"]

    def all_controls_pass(self) -> bool:
        return all(c["status"] == "PASS" for c in self.reconciliation)


class Engine:
    def __init__(
        self,
        cfg: DomainConfig,
        vouchers: list[Voucher],
        lines: list[VoucherLine],
        *,
        enforce_entry_order: bool = False,
        system_line_hook: Callable[[int, list[Posting]], list[Posting]] | None = None,
        opening_stock: dict[str, dict[str, Decimal]] | None = None,
    ) -> None:
        self.cfg = cfg
        self.vouchers = vouchers
        self.lines = lines
        self.enforce_entry_order = enforce_entry_order
        self.hook = system_line_hook
        self.opening_stock = opening_stock
        self.tol = dec(cfg.raw["controls"]["amount_tolerance"])

    def run(self) -> Result:
        cfg, lines = self.cfg, self.lines
        st = validate_inputs(
            cfg,
            self.vouchers,
            lines,
            enforce_entry_order=self.enforce_entry_order,
            tol=self.tol,
        )
        moves, rejected, stock, _ = process_inventory(
            lines,
            st,
            self.tol,
            opening_stock=self.opening_stock,
        )

        manual = [v.voucher_no for v in self.vouchers if v.voucher_type not in SYSTEM_STAGE]
        valid = [v for v in dict.fromkeys(manual) if not st.voucher_codes(v)]
        invalid = [v for v in dict.fromkeys(manual) if v not in valid]
        vset = set(valid)

        postings: list[Posting] = []
        for i in st.order:
            l = lines[i]
            if l.voucher_no in vset:
                h = st.headers[l.voucher_no]
                postings.append(
                    Posting(
                        l.voucher_no,
                        str(l.line_no),
                        l.account_code,
                        l.debit,
                        l.credit,
                        "MANUAL",
                        h.phase,
                        0,
                        l.description,
                        h.voucher_date,
                        l.party_code,
                        h.document_ref,
                    )
                )
        for m in moves:
            if m.voucher_no in vset and m.cogs != 0:
                d, c = signed_to_drcr(m.cogs)
                h = st.headers[m.voucher_no]
                for acct, dd, cc in (("621", d, c), ("153", c, d)):
                    postings.append(
                        Posting(
                            m.voucher_no,
                            f"{m.line_no}-C",
                            acct,
                            dd,
                            cc,
                            "COGS",
                            h.phase,
                            0,
                            f"COGS {m.product} ({m.kind.lower()})",
                            h.voucher_date,
                            None,
                            h.document_ref,
                        )
                    )

        B0: dict[str, Decimal] = defaultdict(Decimal)
        for p in postings:
            B0[p.account] += p.debit - p.credit
        stages, sys_lines, sys_errs = run_stages(cfg, dict(B0), st.sys_headers, st.verr, self.tol, self.hook)
        used = {h.voucher_no for h in st.sys_headers.values()}
        for v in self.vouchers:
            if v.voucher_type in SYSTEM_STAGE and v.voucher_no not in used:
                sys_errs[f"{v.voucher_no}#dup"] = set(st.verr.get(v.voucher_no, set())) | {"E23"}

        res = Result(
            dict(st.verr),
            dict(st.lerr),
            valid,
            invalid,
            moves,
            rejected,
            postings,
            sys_lines,
            sys_errs,
            stages,
            st.lock_info,
        )
        self._reports(res, st, stock)
        return res

    def _reports(self, res: Result, st, stock) -> None:
        cfg = self.cfg
        allp = res.postings + res.system_lines
        res.journal = general_journal(cfg, allp)
        res.ledger = general_ledger(cfg, res.journal)
        res.trial_balances = {
            "unadjusted": trial_balance(cfg, [p for p in res.postings if p.phase in ("OPN", "REG")]),
            "adjusted": trial_balance(cfg, [p for p in allp if p.phase in MANUAL_PHASES]),
            "post_closing": trial_balance(cfg, [p for p in allp if p.stage <= 4]),
            "after_closing_entry": trial_balance(cfg, allp),
        }
        pc = res.trial_balances["post_closing"]
        pc["rows"] = [r for r in pc["rows"] if r["net_balance"] != 0]
        pc["totals"] = {k: sum((r[k] for r in pc["rows"]), ZERO) for k in pc["totals"]}
        res.trial_balance = res.trial_balances["adjusted"]["rows"]
        res.post_closing_tb = res.trial_balances["after_closing_entry"]["rows"]
        res.party_ledgers = party_subledgers(cfg, res.postings)

        B3, B4 = res.stages["B3"], res.stages["B4"]
        res.income_statement = income_statement(cfg, B3)
        res.balance_sheet = balance_sheet(cfg, B4)
        res.equity_changes = equity_changes(allp)
        user_lines = [l for l in self.lines if l.voucher_no in set(res.valid_vouchers)]
        res.vat_summary = vat_report(
            cfg,
            st.headers,
            user_lines,
            res.postings,
            res.system_lines,
            res.stages["B0"],
            B4,
        )
        inv = {}
        for code, prod in cfg.products.items():
            s = stock.get(code, {"qty": ZERO, "value": ZERO})
            inv[code] = {
                "name_en": prod.name_en,
                "name_tr": prod.name_tr,
                "qty": s["qty"],
                "value": s["value"],
                "avg_cost": (s["value"] / s["qty"]) if s["qty"] else ZERO,
            }
        res.inventory = inv
        f = {r["key"]: r["amount"] for r in res.income_statement}
        res.figures = {
            "gross_sales": f["gross_sales"],
            "net_sales": f["net_sales"],
            "cost_of_sales": -f["cost_of_sales"],
            "gross_profit": f["gross_profit"],
            "operating_expenses": -f["operating_expenses"],
            "operating_profit": f["operating_profit"],
            "profit_before_tax": f["profit_before_tax"],
            "tax": -f["tax_expense"],
            "net_profit": f["net_profit"],
            "total_assets": res.balance_sheet["total_assets"],
            "inventory_subledger": sum((v["value"] for v in inv.values()), ZERO),
        }
        res.reconciliation, res.controls = reconcile(cfg, res, self.tol)
        res.kpis = dashboard_kpis(
            res.income_statement,
            res.balance_sheet,
            B4,
            res.figures["inventory_subledger"],
            res.vat_summary,
            len(res.valid_vouchers),
            len(res.invalid_vouchers),
        )
