"""Embedded, PyInstaller-safe central error & control catalogue (E01–E23, R01–R18, S01–S06, W01).

Single source of truth for Akademi AIS Desktop v2.0 — mirrors v1.0.1
config/data_dictionary.yaml without requiring external YAML files at runtime.
"""
from __future__ import annotations

ERROR_CATALOG: dict[str, dict[str, str]] = {
    "E01": {"scenario": "Invalid account code", "level": "LINE", "rule": "Account code does not exist in Chart of Accounts"},
    "E02": {"scenario": "Non-postable or system-only account used manually", "level": "LINE", "rule": "Account has postable=False or system_only=True"},
    "E03": {"scenario": "Missing required field", "level": "HEADER/LINE", "rule": "Voucher_No, Line_No, Account, Phase, Type, or Description missing/invalid"},
    "E04": {"scenario": "Debit-credit imbalance", "level": "HEADER", "rule": "|SUM(Debit) - SUM(Credit)| > amount_tolerance"},
    "E05": {"scenario": "Both debit and credit or both zero on one line", "level": "LINE", "rule": "(Debit > 0) + (Credit > 0) != 1"},
    "E06": {"scenario": "Negative amount or non-positive quantity", "level": "LINE", "rule": "Debit < 0, Credit < 0, Qty <= 0, or non-numeric"},
    "E07": {"scenario": "Invalid or out-of-period transaction date", "level": "HEADER", "rule": "Date invalid or outside [period.start, period.end]"},
    "E08": {"scenario": "Duplicate voucher number", "level": "HEADER", "rule": "Voucher_No already exists in company/period"},
    "E09": {"scenario": "Duplicate line number within voucher", "level": "LINE", "rule": "(Voucher_No, Line_No) not unique"},
    "E10": {"scenario": "Invalid voucher-line relationship", "level": "HEADER/LINE", "rule": "Orphan line without header, manual header with 0 lines, or manual lines on system voucher"},
    "E11": {"scenario": "Invalid or mismatched customer/supplier code", "level": "LINE", "rule": "Account requires CUSTOMER/SUPPLIER party matching master data"},
    "E12": {"scenario": "Stock vs accounting inconsistency", "level": "LINE", "rule": "153/600/610 requires valid product + qty, valid side, and <=1 line per product/voucher"},
    "E13": {"scenario": "Negative inventory stock or value", "level": "LINE", "rule": "Quantity or inventory value would fall below zero"},
    "E14": {"scenario": "Chronological entry order violation", "level": "LINE", "rule": "Out-of-order Sort_Key relative to surrounding rows"},
    "E15": {"scenario": "Inventory sub-ledger vs GL 153 mismatch", "level": "SYSTEM", "rule": "SUM(product inventory values) != GL 153 balance"},
    "E16": {"scenario": "Invalid or excess return quantity", "level": "LINE", "rule": "Missing/invalid Ref_Voucher or cumulative valid returns exceed original qty"},
    "E17": {"scenario": "Purchase return unit cost mismatch", "level": "LINE", "rule": "Purchase return credit differs from original purchase unit cost"},
    "E18": {"scenario": "System voucher validation error", "level": "SYSTEM", "rule": "System voucher unbalanced, missing header, or unpriceable return"},
    "E19": {"scenario": "Inactive account used", "level": "LINE", "rule": "Account has is_active=False"},
    "E20": {"scenario": "Fewer than 2 lines on manual voucher", "level": "HEADER", "rule": "Manual voucher has only 1 line"},
    "E21": {"scenario": "Invalid VAT rate or VAT amount mismatch", "level": "LINE", "rule": "VAT rate not in Settings list or |VAT - ROUND(Base*Rate,2)| > vat_tolerance"},
    "E22": {"scenario": "Closed period modification blocked", "level": "HEADER", "rule": "New or modified voucher in CLOSED period"},
    "E23": {"scenario": "Period-end / closing sequence violation", "level": "HEADER", "rule": "Manual entry in CLP/CLB, wrong closing date, or duplicate system stage"},
}

RECONCILIATION_CONTROLS: dict[str, str] = {
    "R01": "Every posted voucher balanced (debit = credit)",
    "R02": "General journal total debit = total credit",
    "R03": "General journal = general ledger (total debits)",
    "R04": "General ledger closing balances = adjusted trial balance (B3)",
    "R05": "Adjusted TB: debit = credit and debit balances = credit balances (S01)",
    "R06": "Balance sheet: total assets = liabilities + equity (S02)",
    "R07": "Income statement net profit = 590/591 balance (S03)",
    "R08": "Statement of changes in equity closing = balance-sheet equity (S06)",
    "R09": "Inventory sub-ledger = GL 153 Merchandise (E15)",
    "R10": "Net cost of sales from stock movements = GL 621",
    "R11": "Customer sub-ledger = GL 120",
    "R12": "Supplier sub-ledger = GL 320",
    "R13": "VAT report (by rate) = 191 / 391 balances before settlement",
    "R14": "After closing: income, expense, 7/A, VAT and 690/692 accounts zero (S05/S04)",
    "R15": "System entries consistent with user entries (7/A reflection, tax = rate x PBT)",
    "R16": "Unpaid capital (501) balance is zero",
    "R17": "All system vouchers valid and posted once (E18/E23)",
    "R18": "Period lock: no re-closing required",
}
