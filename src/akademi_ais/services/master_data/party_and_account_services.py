"""Master Data Services: CustomerService, SupplierService, and ChartOfAccountsService."""
from __future__ import annotations

from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.core.money import ZERO
from akademi_ais.database.unit_of_work import UnitOfWork
from akademi_ais.domain.model import ACCOUNT_TYPES, DEFAULT_FS_LINES, STATEMENTS
from akademi_ais.models import Account, Customer, FixedAsset, Supplier, Transaction, VoucherLine
from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.audit_service import AuditService
from akademi_ais.services.exceptions import CrossCompanyError, DuplicateEntityError, ValidationServiceError
from akademi_ais.services.ledger_service import LedgerService
from akademi_ais.services.master_data.dtos import (
    AccountCardDTO,
    AccountCreateDTO,
    AccountUpdateDTO,
    CustomerCreateDTO,
    CustomerUpdateDTO,
    PartyCardDTO,
    SupplierCreateDTO,
    SupplierUpdateDTO,
    clean_code,
    clean_text,
    validate_email,
    validate_tax_id,
)


class CustomerService:
    """Customer CRUD enriched with live read-only 120 AR balances from LedgerService."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._audit = AuditService(session_factory)
        self._ledger = LedgerService(session_factory)

    def _used_customer_ids(self, uow: UnitOfWork, company_id: int) -> set[int]:
        v_ids = set(uow.session.scalars(select(VoucherLine.customer_id).where(VoucherLine.customer_id.is_not(None))).all())
        t_ids = set(uow.session.scalars(select(Transaction.customer_id).where(Transaction.company_id == company_id, Transaction.customer_id.is_not(None))).all())
        return v_ids | t_ids

    def list_customers(
        self,
        company_id: int,
        period_id: int | None = None,
        *,
        search: str = "",
        active_filter: str = "ALL",
        include_balances: bool = True,
    ) -> list[PartyCardDTO]:
        bal_map = {}
        if include_balances and period_id is not None:
            bal_map = self._ledger.get_party_ledgers(company_id, period_id).customers

        with UnitOfWork(self._sf) as uow:
            rows = uow.customers.list_all(company_id=company_id)
            used_ids = self._used_customer_ids(uow, company_id)
            q = search.strip().lower()
            out: list[PartyCardDTO] = []
            for c in rows:
                if active_filter == "ACTIVE" and not c.is_active:
                    continue
                if active_filter == "INACTIVE" and c.is_active:
                    continue
                if q and q not in f"{c.code} {c.name} {c.tax_id} {c.phone} {c.email}".lower():
                    continue
                b = bal_map.get(c.code)
                out.append(
                    PartyCardDTO(
                        id=c.id,
                        company_id=c.company_id,
                        party_type="CUSTOMER",
                        code=c.code,
                        name=c.name,
                        contact_person="",
                        tax_id=c.tax_id,
                        city=c.city,
                        phone=c.phone,
                        email=c.email,
                        address=c.address,
                        notes=c.notes,
                        is_active=c.is_active,
                        balance=b["balance"] if b else ZERO,
                        total_debit=b["debit"] if b else ZERO,
                        total_credit=b["credit"] if b else ZERO,
                        recent_entries=tuple(b.get("entries", [])[-10:]) if b else (),
                        is_used=(c.id in used_ids),
                    )
                )
            return out

    def create_customer(self, company_id: int, dto: CustomerCreateDTO) -> PartyCardDTO:
        code = clean_code(dto.code, "Customer Code")
        name = clean_text(dto.name, "Customer Name", required=True, max_len=200)
        email = validate_email(dto.email)
        tax_id = validate_tax_id(dto.tax_id)
        with UnitOfWork(self._sf) as uow:
            if uow.customers.get_by_code(company_id, code) is not None:
                raise DuplicateEntityError(f"Customer code '{code}' already exists.", error_code="E08")
            c = uow.customers.add(
                Customer(
                    company_id=company_id,
                    code=code,
                    name=name,
                    tax_id=tax_id,
                    city=clean_text(dto.city, "City", max_len=80),
                    phone=clean_text(dto.phone, "Phone", max_len=40),
                    email=email,
                    address=clean_text(dto.address, "Address", max_len=300),
                    notes=clean_text(dto.notes, "Notes", max_len=300),
                    is_active=True,
                )
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="CUSTOMER_CREATED",
                entity_type="Customer",
                entity_id=c.id,
                summary=f"Created customer '{code}' ({name}).",
            )
            uow.commit()
            return PartyCardDTO(c.id, c.company_id, "CUSTOMER", c.code, c.name, "", c.tax_id, c.city, c.phone, c.email, c.address, c.notes, c.is_active)

    def update_customer(self, company_id: int, customer_id: int, dto: CustomerUpdateDTO) -> PartyCardDTO:
        name = clean_text(dto.name, "Customer Name", required=True, max_len=200)
        email = validate_email(dto.email)
        tax_id = validate_tax_id(dto.tax_id)
        with UnitOfWork(self._sf) as uow:
            c = uow.customers.get_by_id(customer_id)
            if c is None or c.company_id != company_id:
                raise CrossCompanyError("Customer not found in active company.")
            uow.customers.update(
                c,
                name=name,
                tax_id=tax_id,
                city=clean_text(dto.city, "City", max_len=80),
                phone=clean_text(dto.phone, "Phone", max_len=40),
                email=email,
                address=clean_text(dto.address, "Address", max_len=300),
                notes=clean_text(dto.notes, "Notes", max_len=300),
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="CUSTOMER_UPDATED",
                entity_type="Customer",
                entity_id=c.id,
                summary=f"Updated customer '{c.code}' ({name}).",
            )
            uow.commit()
            return PartyCardDTO(c.id, c.company_id, "CUSTOMER", c.code, c.name, "", c.tax_id, c.city, c.phone, c.email, c.address, c.notes, c.is_active)

    def set_active(self, company_id: int, customer_id: int, *, active: bool) -> None:
        with UnitOfWork(self._sf) as uow:
            c = uow.customers.get_by_id(customer_id)
            if c is None or c.company_id != company_id:
                raise CrossCompanyError("Customer not found in active company.")
            uow.customers.update(c, is_active=active)
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="CUSTOMER_ACTIVATED" if active else "CUSTOMER_DEACTIVATED",
                entity_type="Customer",
                entity_id=c.id,
                summary=f"{'Activated' if active else 'Deactivated'} customer '{c.code}'.",
            )
            uow.commit()

    def delete_if_unused(self, company_id: int, customer_id: int) -> None:
        with UnitOfWork(self._sf) as uow:
            c = uow.customers.get_by_id(customer_id)
            if c is None or c.company_id != company_id:
                raise CrossCompanyError("Customer not found in active company.")
            if c.id in self._used_customer_ids(uow, company_id):
                raise ValidationServiceError(
                    f"Cannot delete customer '{c.code}': accounting history exists. Deactivate instead.",
                    error_code="E11",
                )
            uow.customers.delete_if_unused(c)
            self._audit.log_in_uow(uow, company_id=company_id, action="CUSTOMER_DELETED", entity_type="Customer", entity_id=customer_id, summary=f"Deleted unused customer '{c.code}'.")
            uow.commit()


class SupplierService:
    """Supplier CRUD enriched with live read-only 320 AP balances from LedgerService."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._audit = AuditService(session_factory)
        self._ledger = LedgerService(session_factory)

    def _used_supplier_ids(self, uow: UnitOfWork, company_id: int) -> set[int]:
        v_ids = set(uow.session.scalars(select(VoucherLine.supplier_id).where(VoucherLine.supplier_id.is_not(None))).all())
        t_ids = set(uow.session.scalars(select(Transaction.supplier_id).where(Transaction.company_id == company_id, Transaction.supplier_id.is_not(None))).all())
        return v_ids | t_ids

    def list_suppliers(
        self,
        company_id: int,
        period_id: int | None = None,
        *,
        search: str = "",
        active_filter: str = "ALL",
        include_balances: bool = True,
    ) -> list[PartyCardDTO]:
        bal_map = {}
        if include_balances and period_id is not None:
            bal_map = self._ledger.get_party_ledgers(company_id, period_id).suppliers

        with UnitOfWork(self._sf) as uow:
            rows = uow.suppliers.list_all(company_id=company_id)
            used_ids = self._used_supplier_ids(uow, company_id)
            q = search.strip().lower()
            out: list[PartyCardDTO] = []
            for s in rows:
                if active_filter == "ACTIVE" and not s.is_active:
                    continue
                if active_filter == "INACTIVE" and s.is_active:
                    continue
                if q and q not in f"{s.code} {s.name} {s.contact_person} {s.tax_id} {s.phone} {s.email}".lower():
                    continue
                b = bal_map.get(s.code)
                out.append(
                    PartyCardDTO(
                        id=s.id,
                        company_id=s.company_id,
                        party_type="SUPPLIER",
                        code=s.code,
                        name=s.name,
                        contact_person=s.contact_person,
                        tax_id=s.tax_id,
                        city=s.city,
                        phone=s.phone,
                        email=s.email,
                        address=s.address,
                        notes=s.notes,
                        is_active=s.is_active,
                        balance=b["balance"] if b else ZERO,
                        total_debit=b["debit"] if b else ZERO,
                        total_credit=b["credit"] if b else ZERO,
                        recent_entries=tuple(b.get("entries", [])[-10:]) if b else (),
                        is_used=(s.id in used_ids),
                    )
                )
            return out

    def create_supplier(self, company_id: int, dto: SupplierCreateDTO) -> PartyCardDTO:
        code = clean_code(dto.code, "Supplier Code")
        name = clean_text(dto.name, "Supplier Name", required=True, max_len=200)
        email = validate_email(dto.email)
        tax_id = validate_tax_id(dto.tax_id)
        with UnitOfWork(self._sf) as uow:
            if uow.suppliers.get_by_code(company_id, code) is not None:
                raise DuplicateEntityError(f"Supplier code '{code}' already exists.", error_code="E08")
            s = uow.suppliers.add(
                Supplier(
                    company_id=company_id,
                    code=code,
                    name=name,
                    contact_person=clean_text(dto.contact_person, "Contact Person", max_len=120),
                    tax_id=tax_id,
                    city=clean_text(dto.city, "City", max_len=80),
                    phone=clean_text(dto.phone, "Phone", max_len=40),
                    email=email,
                    address=clean_text(dto.address, "Address", max_len=300),
                    notes=clean_text(dto.notes, "Notes", max_len=300),
                    is_active=True,
                )
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="SUPPLIER_CREATED",
                entity_type="Supplier",
                entity_id=s.id,
                summary=f"Created supplier '{code}' ({name}).",
            )
            uow.commit()
            return PartyCardDTO(s.id, s.company_id, "SUPPLIER", s.code, s.name, s.contact_person, s.tax_id, s.city, s.phone, s.email, s.address, s.notes, s.is_active)

    def update_supplier(self, company_id: int, supplier_id: int, dto: SupplierUpdateDTO) -> PartyCardDTO:
        name = clean_text(dto.name, "Supplier Name", required=True, max_len=200)
        email = validate_email(dto.email)
        tax_id = validate_tax_id(dto.tax_id)
        with UnitOfWork(self._sf) as uow:
            s = uow.suppliers.get_by_id(supplier_id)
            if s is None or s.company_id != company_id:
                raise CrossCompanyError("Supplier not found in active company.")
            uow.suppliers.update(
                s,
                name=name,
                contact_person=clean_text(dto.contact_person, "Contact Person", max_len=120),
                tax_id=tax_id,
                city=clean_text(dto.city, "City", max_len=80),
                phone=clean_text(dto.phone, "Phone", max_len=40),
                email=email,
                address=clean_text(dto.address, "Address", max_len=300),
                notes=clean_text(dto.notes, "Notes", max_len=300),
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="SUPPLIER_UPDATED",
                entity_type="Supplier",
                entity_id=s.id,
                summary=f"Updated supplier '{s.code}' ({name}).",
            )
            uow.commit()
            return PartyCardDTO(s.id, s.company_id, "SUPPLIER", s.code, s.name, s.contact_person, s.tax_id, s.city, s.phone, s.email, s.address, s.notes, s.is_active)

    def set_active(self, company_id: int, supplier_id: int, *, active: bool) -> None:
        with UnitOfWork(self._sf) as uow:
            s = uow.suppliers.get_by_id(supplier_id)
            if s is None or s.company_id != company_id:
                raise CrossCompanyError("Supplier not found in active company.")
            uow.suppliers.update(s, is_active=active)
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="SUPPLIER_ACTIVATED" if active else "SUPPLIER_DEACTIVATED",
                entity_type="Supplier",
                entity_id=s.id,
                summary=f"{'Activated' if active else 'Deactivated'} supplier '{s.code}'.",
            )
            uow.commit()

    def delete_if_unused(self, company_id: int, supplier_id: int) -> None:
        with UnitOfWork(self._sf) as uow:
            s = uow.suppliers.get_by_id(supplier_id)
            if s is None or s.company_id != company_id:
                raise CrossCompanyError("Supplier not found in active company.")
            if s.id in self._used_supplier_ids(uow, company_id):
                raise ValidationServiceError(
                    f"Cannot delete supplier '{s.code}': accounting history exists. Deactivate instead.",
                    error_code="E11",
                )
            uow.suppliers.delete_if_unused(s)
            self._audit.log_in_uow(uow, company_id=company_id, action="SUPPLIER_DELETED", entity_type="Supplier", entity_id=supplier_id, summary=f"Deleted unused supplier '{s.code}'.")
            uow.commit()


class ChartOfAccountsService:
    """TDHP Chart of Accounts management preserving 7/A links, text codes, and historical integrity."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._audit = AuditService(session_factory)
        self._accounting = AccountingService(session_factory)

    def _used_account_ids(self, uow: UnitOfWork) -> set[int]:
        vl_ids = set(uow.session.scalars(select(VoucherLine.account_id)).all())
        fa_a = set(uow.session.scalars(select(FixedAsset.asset_account_id)).all())
        fa_c = set(uow.session.scalars(select(FixedAsset.contra_account_id)).all())
        fa_e = set(uow.session.scalars(select(FixedAsset.expense_account_id)).all())
        return vl_ids | fa_a | fa_c | fa_e

    def list_accounts(
        self,
        company_id: int,
        period_id: int | None = None,
        *,
        search: str = "",
        account_class: int | None = None,
        active_filter: str = "ALL",
        include_balances: bool = True,
    ) -> list[AccountCardDTO]:
        bal_b4: dict[str, Decimal] = {}
        if include_balances and period_id is not None:
            bal_b4 = self._accounting.compute_period(company_id, period_id).result.stages["B4"]

        with UnitOfWork(self._sf) as uow:
            accs = uow.accounts.list_all(company_id=company_id)
            code_by_id = {a.id: a.code for a in accs}
            used_ids = self._used_account_ids(uow)
            q = search.strip().lower()
            out: list[AccountCardDTO] = []
            for a in accs:
                if account_class is not None and a.account_class != account_class:
                    continue
                if active_filter == "ACTIVE" and not a.is_active:
                    continue
                if active_filter == "INACTIVE" and a.is_active:
                    continue
                if q and q not in f"{a.code} {a.name_tr} {a.name_en} {a.fs_line}".lower():
                    continue
                raw_bal = bal_b4.get(a.code, ZERO)
                disp_bal = -raw_bal if a.normal_balance == "C" else raw_bal
                out.append(
                    AccountCardDTO(
                        id=a.id,
                        company_id=a.company_id,
                        code=a.code,
                        name_tr=a.name_tr,
                        name_en=a.name_en,
                        account_class=a.account_class,
                        account_type=a.account_type,
                        normal_balance=a.normal_balance,
                        statement=a.statement,
                        fs_line=a.fs_line,
                        party_required=a.party_required,
                        product_required=a.product_required,
                        postable=a.postable,
                        system_only=a.system_only,
                        parent_account_id=a.parent_account_id,
                        parent_code=code_by_id.get(a.parent_account_id) if a.parent_account_id else None,
                        reflects_to_code=code_by_id.get(a.reflects_to_id) if a.reflects_to_id else None,
                        is_active=a.is_active,
                        balance=disp_bal,
                        is_used=(a.id in used_ids),
                    )
                )
            return out

    def create_account(self, company_id: int, dto: AccountCreateDTO) -> AccountCardDTO:
        code = clean_code(dto.code, "Account Code")
        name_tr = clean_text(dto.name_tr, "Turkish Account Name", required=True, max_len=160)
        name_en = clean_text(dto.name_en, "English Account Name", max_len=160) or name_tr
        if not (1 <= int(dto.account_class) <= 7):
            raise ValidationServiceError("TDHP account class must be between 1 and 7.", error_code="E01")
        if dto.account_type not in ACCOUNT_TYPES:
            raise ValidationServiceError(f"Unsupported account type '{dto.account_type}'.", error_code="E01")
        if dto.normal_balance not in ("D", "C", "-"):
            raise ValidationServiceError("Normal balance must be D, C, or '-'.", error_code="E01")
        if dto.statement not in STATEMENTS:
            raise ValidationServiceError(f"Unsupported statement '{dto.statement}'.", error_code="E01")
        if dto.fs_line not in DEFAULT_FS_LINES:
            raise ValidationServiceError(f"Unknown financial statement line '{dto.fs_line}'.", error_code="E01")

        with UnitOfWork(self._sf) as uow:
            if uow.accounts.get_by_code(company_id, code) is not None:
                raise DuplicateEntityError(f"Account code '{code}' already exists.", error_code="E08")
            parent_code = None
            if dto.parent_account_id is not None:
                par = uow.accounts.get_by_id(dto.parent_account_id)
                if par is None or par.company_id != company_id:
                    raise CrossCompanyError("Parent account does not belong to active company.")
                parent_code = par.code

            a = uow.accounts.add(
                Account(
                    company_id=company_id,
                    code=code,
                    name_tr=name_tr,
                    name_en=name_en,
                    account_class=int(dto.account_class),
                    account_type=dto.account_type,
                    normal_balance=dto.normal_balance,
                    statement=dto.statement,
                    fs_line=dto.fs_line,
                    party_required=dto.party_required,
                    product_required=dto.product_required,
                    postable=dto.postable,
                    system_only=False,
                    parent_account_id=dto.parent_account_id,
                    is_active=True,
                )
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="ACCOUNT_CREATED",
                entity_type="Account",
                entity_id=a.id,
                summary=f"Created account '{code}' ({name_tr}).",
            )
            uow.commit()
            return AccountCardDTO(
                a.id, a.company_id, a.code, a.name_tr, a.name_en, a.account_class, a.account_type,
                a.normal_balance, a.statement, a.fs_line, a.party_required, a.product_required,
                a.postable, a.system_only, a.parent_account_id, parent_code, None, a.is_active, ZERO, False,
            )

    def _has_cycle(self, uow: UnitOfWork, account_id: int, candidate_parent_id: int | None) -> bool:
        cur = candidate_parent_id
        visited = {account_id}
        while cur is not None:
            if cur in visited:
                return True
            visited.add(cur)
            p = uow.accounts.get_by_id(cur)
            cur = p.parent_account_id if p is not None else None
        return False

    def update_account(self, company_id: int, account_id: int, dto: AccountUpdateDTO) -> AccountCardDTO:
        """Update permitted fields only; code, class, normal_balance, and 7/A reflection remain locked."""
        name_tr = clean_text(dto.name_tr, "Turkish Account Name", required=True, max_len=160)
        name_en = clean_text(dto.name_en, "English Account Name", max_len=160) or name_tr
        with UnitOfWork(self._sf) as uow:
            a = uow.accounts.get_by_id(account_id)
            if a is None or a.company_id != company_id:
                raise CrossCompanyError("Account not found in active company.")
            parent_code = None
            if dto.parent_account_id is not None:
                par = uow.accounts.get_by_id(dto.parent_account_id)
                if par is None or par.company_id != company_id:
                    raise CrossCompanyError("Parent account does not belong to active company.")
                if self._has_cycle(uow, a.id, dto.parent_account_id):
                    raise ValidationServiceError("Circular parent account hierarchy is forbidden.", error_code="E01")
                parent_code = par.code

            uow.accounts.update(a, name_tr=name_tr, name_en=name_en, parent_account_id=dto.parent_account_id, postable=dto.postable)
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="ACCOUNT_UPDATED",
                entity_type="Account",
                entity_id=a.id,
                summary=f"Updated account '{a.code}' ({name_tr}).",
            )
            uow.commit()
            return AccountCardDTO(
                a.id, a.company_id, a.code, a.name_tr, a.name_en, a.account_class, a.account_type,
                a.normal_balance, a.statement, a.fs_line, a.party_required, a.product_required,
                a.postable, a.system_only, a.parent_account_id, parent_code, None, a.is_active, ZERO, False,
            )

    def set_active(self, company_id: int, account_id: int, *, active: bool) -> None:
        with UnitOfWork(self._sf) as uow:
            a = uow.accounts.get_by_id(account_id)
            if a is None or a.company_id != company_id:
                raise CrossCompanyError("Account not found in active company.")
            if not active and (a.system_only or a.reflects_to_id is not None):
                raise ValidationServiceError(
                    f"Cannot deactivate mandatory system or 7/A reflection account '{a.code}'.",
                    error_code="E02",
                )
            uow.accounts.update(a, is_active=active)
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="ACCOUNT_ACTIVATED" if active else "ACCOUNT_DEACTIVATED",
                entity_type="Account",
                entity_id=a.id,
                summary=f"{'Activated' if active else 'Deactivated'} account '{a.code}'.",
            )
            uow.commit()
