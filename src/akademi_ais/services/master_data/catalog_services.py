"""Master Data Services: CompanyService, ProductCategoryService, ProductService, VATRateService, CompanySettingsService."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.core.money import ZERO, dec, r4
from akademi_ais.database.unit_of_work import UnitOfWork
from akademi_ais.import_export.yaml_seeder import SeedConflictError, YamlDemoSeeder
from akademi_ais.models import (
    AccountingPeriod,
    Product,
    ProductCategory,
    StockMovement,
    TransactionItem,
    VATRate,
    VoucherLine,
)
from akademi_ais.services.audit_service import AuditService
from akademi_ais.services.exceptions import (
    CrossCompanyError,
    DuplicateEntityError,
    PeriodClosedError,
    ValidationServiceError,
)
from akademi_ais.services.inventory_service import InventoryService
from akademi_ais.services.master_data.dtos import (
    CompanyCardDTO,
    CompanyUpdateDTO,
    CompanyWizardCreateDTO,
    ProductCategoryCreateDTO,
    ProductCategoryDTO,
    ProductCategoryUpdateDTO,
    ProductCreateDTO,
    ProductDTO,
    ProductSearchItemDTO,
    ProductUpdateDTO,
    VATRateDTO,
    clean_code,
    clean_text,
    validate_email,
    validate_money,
    validate_nonneg_qty,
    validate_tax_id,
)


class CompanyService:
    """Manages company profile updates and clean 4-step New Company creation."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._audit = AuditService(session_factory)

    def list_companies(self) -> list[CompanyCardDTO]:
        with UnitOfWork(self._sf) as uow:
            return [self._to_dto(c) for c in uow.companies.list_all()]

    def get_company(self, company_id: int) -> CompanyCardDTO:
        with UnitOfWork(self._sf) as uow:
            c = uow.companies.get_by_id(company_id)
            if c is None:
                raise ValidationServiceError(f"Company {company_id} not found.", error_code="E03")
            return self._to_dto(c)

    def update_company(self, company_id: int, dto: CompanyUpdateDTO) -> CompanyCardDTO:
        legal_name = clean_text(dto.legal_name, "Legal Name", required=True, max_len=200)
        email = validate_email(dto.email)
        tax_id = validate_tax_id(dto.tax_id or "") or None
        with UnitOfWork(self._sf) as uow:
            c = uow.companies.get_by_id(company_id)
            if c is None:
                raise ValidationServiceError(f"Company {company_id} not found.", error_code="E03")
            uow.companies.update(
                c,
                legal_name=legal_name,
                legal_name_en=clean_text(dto.legal_name_en, "English Name", max_len=200),
                company_type=clean_text(dto.company_type, "Company Type", max_len=80),
                sector=clean_text(dto.sector, "Sector", max_len=120),
                tax_office=clean_text(dto.tax_office, "Tax Office", max_len=100),
                tax_id=tax_id,
                address=clean_text(dto.address, "Address", max_len=300),
                phone=clean_text(dto.phone, "Phone", max_len=40),
                email=email,
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="COMPANY_UPDATED",
                entity_type="Company",
                entity_id=company_id,
                summary=f"Updated company profile '{legal_name}'.",
            )
            try:
                uow.commit()
            except IntegrityError as exc:
                raise DuplicateEntityError("Duplicate tax ID or company key.", error_code="E08") from exc
            return self._to_dto(c)

    def create_company_with_wizard(self, dto: CompanyWizardCreateDTO) -> tuple[CompanyCardDTO, int]:
        """Atomically create a clean non-demo company + first period + 44 TDHP accounts + VAT rates."""
        legal_name = clean_text(dto.legal_name, "Legal Name", required=True, max_len=200)
        email = validate_email(dto.email)
        tax_id = validate_tax_id(dto.tax_id or "") or None
        if dto.period_start >= dto.period_end:
            raise ValidationServiceError("Period start date must precede end date.", error_code="E07")
        tax_rate = r4(dec(dto.corporate_tax_rate))
        if not (ZERO <= tax_rate <= Decimal("1.0000")):
            raise ValidationServiceError("Corporate tax rate must be between 0% and 100%.", error_code="E06")

        try:
            with UnitOfWork(self._sf) as uow:
                rep = YamlDemoSeeder().seed_empty_company(
                    uow,
                    legal_name=legal_name,
                    legal_name_en=clean_text(dto.legal_name_en, "English Name", max_len=200) or legal_name,
                    period_code=clean_code(dto.period_code, "Period Code"),
                    fiscal_year=int(dto.fiscal_year),
                    start_date=dto.period_start,
                    end_date=dto.period_end,
                )
                c = uow.companies.get_by_id(rep.company_id)
                uow.companies.update(
                    c,
                    company_type=clean_text(dto.company_type, "Company Type", max_len=80),
                    sector=clean_text(dto.sector, "Sector", max_len=120),
                    tax_office=clean_text(dto.tax_office, "Tax Office", max_len=100),
                    tax_id=tax_id,
                    address=clean_text(dto.address, "Address", max_len=300),
                    phone=clean_text(dto.phone, "Phone", max_len=40),
                    email=email,
                )
                uow.settings.upsert(c.id, "corporate_tax_rate", str(tax_rate), "decimal")
                uow.settings.upsert(c.id, "default_vat_rate", str(r4(dec(dto.default_vat_rate))), "decimal")
                self._audit.log_in_uow(
                    uow,
                    company_id=c.id,
                    period_id=rep.period_id,
                    action="COMPANY_CREATED",
                    entity_type="Company",
                    entity_id=c.id,
                    summary=f"Created clean company '{legal_name}' via wizard (period {dto.period_code}).",
                )
                uow.commit()
                return self._to_dto(c), rep.period_id
        except SeedConflictError as exc:
            raise DuplicateEntityError(str(exc), error_code="E08") from exc
        except IntegrityError as exc:
            raise DuplicateEntityError("Duplicate company tax ID or name.", error_code="E08") from exc

    @staticmethod
    def _to_dto(c) -> CompanyCardDTO:
        return CompanyCardDTO(
            id=c.id,
            legal_name=c.legal_name,
            legal_name_en=c.legal_name_en,
            company_type=c.company_type,
            sector=c.sector,
            tax_office=c.tax_office,
            tax_id=c.tax_id,
            address=c.address,
            phone=c.phone,
            email=c.email,
            currency=c.currency,
            expense_option=c.expense_option,
            inventory_method=c.inventory_method,
            is_demo=bool(c.is_demo),
            is_active=bool(c.is_active),
        )


class ProductCategoryService:
    """CRUD & safe lifecycle management for Product Categories."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._audit = AuditService(session_factory)

    def list_categories(self, company_id: int, *, active_only: bool = False, search: str = "") -> list[ProductCategoryDTO]:
        with UnitOfWork(self._sf) as uow:
            cats = uow.product_categories.list_all(company_id=company_id, active_only=active_only)
            counts_rows = uow.session.execute(
                select(Product.category_id, func.count(Product.id))
                .where(Product.company_id == company_id)
                .group_by(Product.category_id)
            ).all()
            counts = {cid: int(cnt) for cid, cnt in counts_rows if cid is not None}
            q = search.strip().lower()
            out = []
            for c in cats:
                if q and q not in c.code.lower() and q not in c.name.lower():
                    continue
                out.append(
                    ProductCategoryDTO(
                        id=c.id,
                        company_id=c.company_id,
                        code=c.code,
                        name=c.name,
                        description=c.description,
                        is_active=c.is_active,
                        product_count=counts.get(c.id, 0),
                    )
                )
            return out

    def create_category(self, company_id: int, dto: ProductCategoryCreateDTO) -> ProductCategoryDTO:
        code = clean_code(dto.code, "Category Code")
        name = clean_text(dto.name, "Category Name", required=True, max_len=120)
        desc = clean_text(dto.description, "Description", max_len=300)
        with UnitOfWork(self._sf) as uow:
            if uow.product_categories.get_by_code(company_id, code) is not None:
                raise DuplicateEntityError(f"Category code '{code}' already exists.", error_code="E08")
            cat = uow.product_categories.add(
                ProductCategory(company_id=company_id, code=code, name=name, description=desc, is_active=True)
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="CATEGORY_CREATED",
                entity_type="ProductCategory",
                entity_id=cat.id,
                summary=f"Created product category '{code}' ({name}).",
            )
            uow.commit()
            return ProductCategoryDTO(cat.id, cat.company_id, cat.code, cat.name, cat.description, cat.is_active, 0)

    def update_category(self, company_id: int, category_id: int, dto: ProductCategoryUpdateDTO) -> ProductCategoryDTO:
        name = clean_text(dto.name, "Category Name", required=True, max_len=120)
        desc = clean_text(dto.description, "Description", max_len=300)
        with UnitOfWork(self._sf) as uow:
            cat = uow.product_categories.get_by_id(category_id)
            if cat is None or cat.company_id != company_id:
                raise CrossCompanyError("Category not found in active company.")
            uow.product_categories.update(cat, name=name, description=desc)
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="CATEGORY_UPDATED",
                entity_type="ProductCategory",
                entity_id=cat.id,
                summary=f"Updated product category '{cat.code}' -> '{name}'.",
            )
            uow.commit()
            cnt = int(
                uow.session.scalar(select(func.count(Product.id)).where(Product.category_id == cat.id)) or 0
            )
            return ProductCategoryDTO(cat.id, cat.company_id, cat.code, cat.name, cat.description, cat.is_active, cnt)

    def set_active(self, company_id: int, category_id: int, *, active: bool) -> None:
        with UnitOfWork(self._sf) as uow:
            cat = uow.product_categories.get_by_id(category_id)
            if cat is None or cat.company_id != company_id:
                raise CrossCompanyError("Category not found in active company.")
            uow.product_categories.update(cat, is_active=active)
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="CATEGORY_ACTIVATED" if active else "CATEGORY_DEACTIVATED",
                entity_type="ProductCategory",
                entity_id=cat.id,
                summary=f"{'Activated' if active else 'Deactivated'} category '{cat.code}'.",
            )
            uow.commit()

    def delete_if_unused(self, company_id: int, category_id: int) -> None:
        with UnitOfWork(self._sf) as uow:
            cat = uow.product_categories.get_by_id(category_id)
            if cat is None or cat.company_id != company_id:
                raise CrossCompanyError("Category not found in active company.")
            linked = int(uow.session.scalar(select(func.count(Product.id)).where(Product.category_id == cat.id)) or 0)
            if linked > 0:
                raise ValidationServiceError(
                    f"Cannot delete category '{cat.code}': {linked} product(s) are linked. Deactivate or reassign first.",
                    error_code="E12",
                )
            if not uow.product_categories.delete_if_unused(cat):
                raise ValidationServiceError(f"Category '{cat.code}' is referenced and cannot be deleted.", error_code="E12")
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="CATEGORY_DELETED",
                entity_type="ProductCategory",
                entity_id=category_id,
                summary=f"Deleted unused category '{cat.code}'.",
            )
            uow.commit()


class ProductService:
    """Product CRUD enriched with live read-only stock metrics from InventoryService."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._audit = AuditService(session_factory)
        self._inv = InventoryService(session_factory)

    def _product_usage_ids(self, uow: UnitOfWork, company_id: int) -> set[int]:
        v_ids = set(
            uow.session.scalars(
                select(VoucherLine.product_id).where(VoucherLine.product_id.is_not(None))
            ).all()
        )
        t_ids = set(uow.session.scalars(select(TransactionItem.product_id)).all())
        s_ids = set(
            uow.session.scalars(select(StockMovement.product_id).where(StockMovement.company_id == company_id)).all()
        )
        return v_ids | t_ids | s_ids

    def list_products(
        self,
        company_id: int,
        period_id: int | None = None,
        *,
        search: str = "",
        category_id: int | None = None,
        active_filter: str = "ALL",  # ALL | ACTIVE | INACTIVE
        low_stock_only: bool = False,
        include_inventory: bool = True,
    ) -> list[ProductDTO]:
        inv_map = {}
        if include_inventory and period_id is not None:
            inv_rep = self._inv.get_inventory_report(company_id, period_id)
            inv_map = {p.product_code: p for p in inv_rep.products}

        with UnitOfWork(self._sf) as uow:
            prods = uow.products.list_all(company_id=company_id)
            cats = {c.id: c.name for c in uow.product_categories.list_all(company_id=company_id)}
            vats = {v.id: v.rate for v in uow.vat_rates.list_all(company_id=company_id)}
            used_ids = self._product_usage_ids(uow, company_id)

            q = search.strip().lower()
            out: list[ProductDTO] = []
            for p in prods:
                if active_filter == "ACTIVE" and not p.is_active:
                    continue
                if active_filter == "INACTIVE" and p.is_active:
                    continue
                if category_id is not None and p.category_id != category_id:
                    continue
                if q:
                    hay = f"{p.code} {p.barcode or ''} {p.name_tr} {p.name_en}".lower()
                    if q not in hay:
                        continue
                im = inv_map.get(p.code)
                qty = im.on_hand_qty if im is not None else ZERO
                avg = im.moving_avg_cost if im is not None else ZERO
                val = im.total_value if im is not None else ZERO
                if low_stock_only and not (p.min_stock_level > ZERO and qty <= p.min_stock_level):
                    continue
                out.append(
                    ProductDTO(
                        id=p.id,
                        company_id=p.company_id,
                        code=p.code,
                        barcode=p.barcode,
                        name_tr=p.name_tr,
                        name_en=p.name_en,
                        description=p.description,
                        category_id=p.category_id,
                        category_name=cats.get(p.category_id, "-") if p.category_id else "-",
                        unit=p.unit,
                        vat_rate_id=p.vat_rate_id,
                        vat_rate=vats.get(p.vat_rate_id, ZERO),
                        list_price=p.list_price,
                        min_stock_level=p.min_stock_level,
                        on_hand_qty=qty,
                        moving_avg_cost=avg,
                        stock_value=val,
                        is_active=p.is_active,
                        is_used=(p.id in used_ids),
                    )
                )
            return out

    def create_product(self, company_id: int, dto: ProductCreateDTO) -> ProductDTO:
        code = clean_code(dto.code, "Product Code")
        name_tr = clean_text(dto.name_tr, "Turkish Name", required=True, max_len=160)
        name_en = clean_text(dto.name_en, "English Name", max_len=160) or name_tr
        unit = clean_text(dto.unit, "Unit", required=True, max_len=24)
        price = validate_money(dto.list_price, "List Price", allow_zero=False)
        min_stock = validate_nonneg_qty(dto.min_stock_level, "Minimum Stock Level")
        barcode = (dto.barcode or "").strip() or None
        desc = clean_text(dto.description, "Description", max_len=300)

        with UnitOfWork(self._sf) as uow:
            if uow.products.get_by_code(company_id, code) is not None:
                raise DuplicateEntityError(f"Product code '{code}' already exists.", error_code="E08")
            if barcode is not None and uow.products.exists(company_id=company_id, barcode=barcode):
                raise DuplicateEntityError(f"Barcode '{barcode}' already exists in this company.", error_code="E08")

            vr = uow.vat_rates.get_by_id(dto.vat_rate_id)
            if vr is None or vr.company_id != company_id or not vr.is_active:
                raise CrossCompanyError("Selected VAT rate is invalid, inactive, or belongs to another company.")

            cat_name = "-"
            if dto.category_id is not None:
                cat = uow.product_categories.get_by_id(dto.category_id)
                if cat is None or cat.company_id != company_id:
                    raise CrossCompanyError("Selected category does not belong to active company.")
                if not cat.is_active:
                    raise ValidationServiceError("Cannot assign an inactive category.", error_code="E12")
                cat_name = cat.name

            p = uow.products.add(
                Product(
                    company_id=company_id,
                    category_id=dto.category_id,
                    vat_rate_id=vr.id,
                    code=code,
                    barcode=barcode,
                    name_en=name_en,
                    name_tr=name_tr,
                    description=desc,
                    unit=unit,
                    list_price=price,
                    min_stock_level=min_stock,
                    is_active=True,
                )
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="PRODUCT_CREATED",
                entity_type="Product",
                entity_id=p.id,
                summary=f"Created product '{code}' ({name_tr}) @ {price} TRY.",
            )
            uow.commit()
            return ProductDTO(
                p.id, p.company_id, p.code, p.barcode, p.name_tr, p.name_en, p.description,
                p.category_id, cat_name, p.unit, p.vat_rate_id, vr.rate, p.list_price,
                p.min_stock_level, ZERO, ZERO, ZERO, p.is_active, False,
            )

    def update_product(self, company_id: int, product_id: int, dto: ProductUpdateDTO) -> ProductDTO:
        """Update allowed catalog fields only. Stock qty & MWA cost are NEVER editable here."""
        name_tr = clean_text(dto.name_tr, "Turkish Name", required=True, max_len=160)
        name_en = clean_text(dto.name_en, "English Name", max_len=160) or name_tr
        unit = clean_text(dto.unit, "Unit", required=True, max_len=24)
        price = validate_money(dto.list_price, "List Price", allow_zero=False)
        min_stock = validate_nonneg_qty(dto.min_stock_level, "Minimum Stock Level")
        barcode = (dto.barcode or "").strip() or None
        desc = clean_text(dto.description, "Description", max_len=300)

        with UnitOfWork(self._sf) as uow:
            p = uow.products.get_by_id(product_id)
            if p is None or p.company_id != company_id:
                raise CrossCompanyError("Product not found in active company.")
            if barcode is not None and barcode != p.barcode:
                if uow.products.exists(company_id=company_id, barcode=barcode):
                    raise DuplicateEntityError(f"Barcode '{barcode}' already exists.", error_code="E08")
            vr = uow.vat_rates.get_by_id(dto.vat_rate_id)
            if vr is None or vr.company_id != company_id:
                raise CrossCompanyError("Selected VAT rate does not belong to active company.")
            cat_name = "-"
            if dto.category_id is not None:
                cat = uow.product_categories.get_by_id(dto.category_id)
                if cat is None or cat.company_id != company_id:
                    raise CrossCompanyError("Selected category does not belong to active company.")
                cat_name = cat.name

            uow.products.update(
                p,
                category_id=dto.category_id,
                vat_rate_id=vr.id,
                barcode=barcode,
                name_tr=name_tr,
                name_en=name_en,
                description=desc,
                unit=unit,
                list_price=price,
                min_stock_level=min_stock,
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="PRODUCT_UPDATED",
                entity_type="Product",
                entity_id=p.id,
                summary=f"Updated product '{p.code}' ({name_tr}) @ {price} TRY.",
            )
            uow.commit()
            return ProductDTO(
                p.id, p.company_id, p.code, p.barcode, p.name_tr, p.name_en, p.description,
                p.category_id, cat_name, p.unit, p.vat_rate_id, vr.rate, p.list_price,
                p.min_stock_level, ZERO, ZERO, ZERO, p.is_active, False,
            )

    def set_active(self, company_id: int, product_id: int, *, active: bool) -> None:
        with UnitOfWork(self._sf) as uow:
            p = uow.products.get_by_id(product_id)
            if p is None or p.company_id != company_id:
                raise CrossCompanyError("Product not found in active company.")
            uow.products.update(p, is_active=active)
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="PRODUCT_ACTIVATED" if active else "PRODUCT_DEACTIVATED",
                entity_type="Product",
                entity_id=p.id,
                summary=f"{'Activated' if active else 'Deactivated'} product '{p.code}'.",
            )
            uow.commit()

    def delete_if_unused(self, company_id: int, product_id: int) -> None:
        with UnitOfWork(self._sf) as uow:
            p = uow.products.get_by_id(product_id)
            if p is None or p.company_id != company_id:
                raise CrossCompanyError("Product not found in active company.")
            if p.id in self._product_usage_ids(uow, company_id):
                raise ValidationServiceError(
                    f"Cannot delete product '{p.code}': accounting/stock history exists. Deactivate instead.",
                    error_code="E12",
                )
            if not uow.products.delete_if_unused(p):
                raise ValidationServiceError(f"Product '{p.code}' is referenced and cannot be deleted.", error_code="E12")
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="PRODUCT_DELETED",
                entity_type="Product",
                entity_id=product_id,
                summary=f"Deleted unused product '{p.code}'.",
            )
            uow.commit()

    def search_products_fast(
        self,
        company_id: int,
        period_id: int | None = None,
        *,
        query: str = "",
        category_id: int | None = None,
        active_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ProductSearchItemDTO], int]:
        """Ultra-fast SQL-level product & barcode search (never runs full accounting engine).

        Returns (items, total_matching_count). Exact barcode matches are prioritized first.
        """
        q = (query or "").strip()
        with UnitOfWork(self._sf) as uow:
            stmt = select(Product).where(Product.company_id == company_id)
            if active_only:
                stmt = stmt.where(Product.is_active.is_(True))
            if category_id is not None:
                stmt = stmt.where(Product.category_id == category_id)
            if q:
                like = f"%{q}%"
                stmt = stmt.where(
                    or_(
                        Product.barcode == q,
                        Product.code.ilike(like),
                        Product.barcode.ilike(like),
                        Product.name_tr.ilike(like),
                        Product.name_en.ilike(like),
                    )
                )

            total = int(uow.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
            rows = list(
                uow.session.scalars(
                    stmt.order_by(Product.code).limit(max(1, min(limit, 200))).offset(max(0, offset))
                ).all()
            )
            if not rows:
                return [], total

            # Prioritize exact barcode or exact code match at index 0 for barcode scanner workflows
            if q:
                q_low = q.lower()
                rows.sort(
                    key=lambda p: (
                        0 if (p.barcode and p.barcode == q) else (1 if p.code.lower() == q_low else 2),
                        p.code,
                    )
                )

            pids = [p.id for p in rows]
            cats = {c.id: c.name for c in uow.product_categories.list_all(company_id=company_id)}
            vats = {v.id: v.rate for v in uow.vat_rates.list_all(company_id=company_id)}

            # Fast single-query SQL aggregation of current on-hand quantity from stock_movements
            sm_stmt = (
                select(
                    StockMovement.product_id,
                    func.coalesce(func.sum(StockMovement.qty_in - StockMovement.qty_out), 0),
                )
                .where(StockMovement.company_id == company_id, StockMovement.product_id.in_(pids))
                .group_by(StockMovement.product_id)
            )
            if period_id is not None:
                sm_stmt = sm_stmt.where(StockMovement.period_id == period_id)
            qty_raw = dict(uow.session.execute(sm_stmt).all())

            def _as_qty(val) -> Decimal:
                if val is None:
                    return ZERO
                if isinstance(val, Decimal):
                    return val
                return Decimal(val) / Decimal("1000000")

            out = [
                ProductSearchItemDTO(
                    id=p.id,
                    code=p.code,
                    barcode=p.barcode,
                    name_tr=p.name_tr,
                    name_en=p.name_en,
                    category_id=p.category_id,
                    category_name=cats.get(p.category_id, "-") if p.category_id else "-",
                    unit=p.unit,
                    vat_rate_id=p.vat_rate_id,
                    vat_rate=vats.get(p.vat_rate_id, ZERO),
                    list_price=p.list_price,
                    on_hand_qty=_as_qty(qty_raw.get(p.id, 0)),
                    is_active=p.is_active,
                )
                for p in rows
            ]
            return out, total


class VATRateService:
    """Manages company VAT rates without mutating historical posted VAT percentages."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._audit = AuditService(session_factory)

    def list_rates(self, company_id: int, *, active_only: bool = False) -> list[VATRateDTO]:
        with UnitOfWork(self._sf) as uow:
            rows = uow.vat_rates.list_all(company_id=company_id, active_only=active_only)
            used_ids = set(uow.session.scalars(select(Product.vat_rate_id).where(Product.company_id == company_id)).all())
            return [
                VATRateDTO(
                    r.id, r.company_id, r.code, r.rate, r.description, r.valid_from, r.valid_until,
                    r.is_default, r.is_active, (r.id in used_ids),
                )
                for r in sorted(rows, key=lambda x: x.rate)
            ]

    def create_rate(
        self,
        company_id: int,
        *,
        code: str,
        rate: Decimal,
        description: str = "",
        valid_from: date | None = None,
        valid_until: date | None = None,
    ) -> VATRateDTO:
        c = clean_code(code, "VAT Rate Code")
        r = r4(dec(rate))
        if not r.is_finite() or r < ZERO or r > Decimal("1.0000"):
            raise ValidationServiceError("VAT rate must be between 0.0000 (0%) and 1.0000 (100%).", error_code="E21")
        with UnitOfWork(self._sf) as uow:
            if uow.vat_rates.get_by_code(company_id, c) is not None or uow.vat_rates.get_by_rate(company_id, r) is not None:
                raise DuplicateEntityError(f"VAT rate '{c}' ({r}) already exists.", error_code="E08")
            vr = uow.vat_rates.add(
                VATRate(
                    company_id=company_id,
                    code=c,
                    rate=r,
                    description=clean_text(description, "Description", max_len=200),
                    valid_from=valid_from,
                    valid_until=valid_until,
                    is_default=False,
                    is_active=True,
                )
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="VAT_RATE_CREATED",
                entity_type="VATRate",
                entity_id=vr.id,
                summary=f"Created VAT rate '{c}' ({r * 100:.2f}%).",
            )
            uow.commit()
            return VATRateDTO(vr.id, vr.company_id, vr.code, vr.rate, vr.description, vr.valid_from, vr.valid_until, vr.is_default, vr.is_active, False)

    def set_active(self, company_id: int, vat_rate_id: int, *, active: bool) -> None:
        with UnitOfWork(self._sf) as uow:
            vr = uow.vat_rates.get_by_id(vat_rate_id)
            if vr is None or vr.company_id != company_id:
                raise CrossCompanyError("VAT rate not found in active company.")
            uow.vat_rates.update(vr, is_active=active)
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="VAT_RATE_UPDATED",
                entity_type="VATRate",
                entity_id=vr.id,
                summary=f"{'Activated' if active else 'Deactivated'} VAT rate '{vr.code}'.",
            )
            uow.commit()


class CompanySettingsService:
    """Manages configurable accounting parameters (e.g., corporate_tax_rate) with closed-period guard."""

    PROTECTED_CLOSED_KEYS = frozenset({"corporate_tax_rate", "depreciation_full_year"})

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._audit = AuditService(session_factory)

    def get_all(self, company_id: int) -> dict[str, str]:
        with UnitOfWork(self._sf) as uow:
            return {s.key: s.value for s in uow.settings.list_all(company_id=company_id)}

    def update_setting(self, company_id: int, key: str, value: str, *, value_type: str = "str") -> None:
        k = clean_code(key, "Setting Key")
        if k == "corporate_tax_rate":
            r = r4(dec(value))
            if not r.is_finite() or r < ZERO or r > Decimal("1.0000"):
                raise ValidationServiceError("Corporate tax rate must be between 0 and 1.", error_code="E06")
            value = str(r)
            value_type = "decimal"

        with UnitOfWork(self._sf) as uow:
            if k in self.PROTECTED_CLOSED_KEYS:
                closed = [p for p in uow.periods.list_all(company_id=company_id) if p.status == "CLOSED"]
                if closed:
                    raise PeriodClosedError(
                        f"Cannot change '{k}' while closed period(s) exist ({', '.join(p.code for p in closed)}); "
                        "reopen period first to preserve historical financial integrity."
                    )
            old = uow.settings.get_by_key(company_id, k)
            old_val = old.value if old is not None else None
            uow.settings.upsert(company_id, k, value, value_type)
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="PARAM_CHANGED",
                entity_type="Setting",
                entity_id=k,
                summary=f"Updated setting '{k}' from '{old_val}' to '{value}'.",
                changes={"old": old_val, "new": value},
            )
            uow.commit()
