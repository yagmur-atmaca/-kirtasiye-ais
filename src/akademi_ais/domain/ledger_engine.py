"""Pure-Python ledger engine (reused from v1.0.1 src/ais_builder/ledger_engine.py)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from akademi_ais.core.money import ZERO
from akademi_ais.domain.model import DomainConfig, Posting

SOURCE_LABEL = {"MANUAL": "USER", "COGS": "SYSTEM_COGS", "SYSTEM": "SYSTEM_PERIOD_END"}


def _sort_key(p: Posting):
    return (p.date or date.max, p.stage, p.voucher_no, p.line_ref.split("-")[0].zfill(4), p.line_ref)


def general_journal(cfg: DomainConfig, postings: list[Posting]) -> list[dict]:
    """Merged, chronologically ordered journal of user, COGS and system lines."""
    rows = []
    for n, p in enumerate(sorted(postings, key=_sort_key), start=1):
        a = cfg.accounts[p.account]
        party = cfg.parties.get(p.party or "")
        rows.append(
            {
                "journal_entry_id": f"JE-{n:05d}",
                "voucher_id": p.voucher_no,
                "voucher_date": p.date,
                "line_id": p.line_ref,
                "account_code": p.account,
                "account_name_tr": a.name_tr,
                "account_name_en": a.name_en,
                "description": p.description,
                "debit": p.debit,
                "credit": p.credit,
                "customer_id": p.party if party and party.type == "CUSTOMER" else None,
                "supplier_id": p.party if party and party.type == "SUPPLIER" else None,
                "document_number": p.document,
                "phase": p.phase,
                "stage": p.stage,
                "entry_source": SOURCE_LABEL[p.source],
            }
        )
    return rows


def general_ledger(cfg: DomainConfig, journal: list[dict], max_stage: int = 5) -> dict[str, dict]:
    """Per-account ledger with running balance in the account's normal direction."""
    led: dict[str, dict] = {}
    for r in journal:
        if r["stage"] > max_stage:
            continue
        code = r["account_code"]
        a = cfg.accounts[code]
        sign = Decimal(-1) if a.normal == "C" else Decimal(1)
        g = led.setdefault(
            code,
            {
                "account_code": code,
                "name_tr": a.name_tr,
                "name_en": a.name_en,
                "normal": a.normal,
                "opening_balance": ZERO,
                "entries": [],
                "total_debit": ZERO,
                "total_credit": ZERO,
                "_bal": ZERO,
            },
        )
        g["_bal"] += sign * (r["debit"] - r["credit"])
        g["total_debit"] += r["debit"]
        g["total_credit"] += r["credit"]
        g["entries"].append(
            {
                "date": r["voucher_date"],
                "voucher_no": r["voucher_id"],
                "line_id": r["line_id"],
                "description": r["description"],
                "debit": r["debit"],
                "credit": r["credit"],
                "running_balance": g["_bal"],
            }
        )
    for g in led.values():
        g["closing_balance"] = g.pop("_bal")
    return dict(sorted(led.items()))


def trial_balance(cfg: DomainConfig, postings: list[Posting]) -> dict:
    """Trial balance rows + totals from a set of postings."""
    mv: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    for p in postings:
        mv[p.account][0] += p.debit
        mv[p.account][1] += p.credit
    rows = []
    for code in sorted(mv):
        d, c = mv[code]
        if d == 0 and c == 0:
            continue
        a = cfg.accounts[code]
        net = d - c
        rows.append(
            {
                "code": code,
                "name_tr": a.name_tr,
                "name_en": a.name_en,
                "debit": d,
                "credit": c,
                "debit_balance": max(net, ZERO),
                "credit_balance": max(-net, ZERO),
                "net_balance": net,
            }
        )
    tot = {k: sum((r[k] for r in rows), ZERO) for k in ("debit", "credit", "debit_balance", "credit_balance")}
    return {"rows": rows, "totals": tot}


def party_subledgers(cfg: DomainConfig, postings: list[Posting]) -> dict[str, dict]:
    """Customer (120) and supplier (320) trade receivable/payable balances and statements."""
    out: dict[str, dict] = {}
    for p in postings:
        if p.source != "MANUAL" or not p.party or p.account not in ("120", "320"):
            continue
        a = cfg.accounts[p.account]
        if not a.party:
            continue
        pt = cfg.parties[p.party]
        e = out.setdefault(
            p.party,
            {
                "party": p.party,
                "name": pt.name,
                "type": pt.type,
                "account": p.account,
                "opening_balance": ZERO,
                "debit": ZERO,
                "credit": ZERO,
                "entries": [],
            },
        )
        e["debit"] += p.debit
        e["credit"] += p.credit
        running = (e["debit"] - e["credit"]) if e["type"] == "CUSTOMER" else (e["credit"] - e["debit"])
        e["entries"].append(
            {
                "date": p.date,
                "voucher_no": p.voucher_no,
                "description": p.description,
                "debit": p.debit,
                "credit": p.credit,
                "running_balance": running,
            }
        )
    for e in out.values():
        e["balance"] = e["debit"] - e["credit"] if e["type"] == "CUSTOMER" else e["credit"] - e["debit"]
    return dict(sorted(out.items()))
