"""Generic SQLAlchemy 2.0 base repository.

Repositories NEVER call session.commit() or session.rollback(); transaction
boundaries are managed exclusively by UnitOfWork.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Generic, Sequence, TypeVar

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class PageResult(Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int

    @property
    def total_pages(self) -> int:
        if self.page_size <= 0:
            return 1
        return max(1, (self.total + self.page_size - 1) // self.page_size)


class BaseRepository(Generic[T]):
    """Reusable base repository with safe CRUD, search, filter, and pagination."""

    model: type[T]

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_id(self, entity_id: int) -> T | None:
        return self.session.get(self.model, entity_id)

    def list_all(self, *, company_id: int | None = None, active_only: bool = False) -> list[T]:
        stmt = select(self.model)
        if company_id is not None and hasattr(self.model, "company_id"):
            stmt = stmt.where(getattr(self.model, "company_id") == company_id)
        if active_only and hasattr(self.model, "is_active"):
            stmt = stmt.where(getattr(self.model, "is_active").is_(True))
        if hasattr(self.model, "code"):
            stmt = stmt.order_by(getattr(self.model, "code"))
        elif hasattr(self.model, "id"):
            stmt = stmt.order_by(getattr(self.model, "id"))
        return list(self.session.scalars(stmt).all())

    def filter(self, **criteria: Any) -> list[T]:
        stmt = select(self.model)
        for field, value in criteria.items():
            if not hasattr(self.model, field):
                raise AttributeError(f"{self.model.__name__} has no column '{field}'")
            stmt = stmt.where(getattr(self.model, field) == value)
        return list(self.session.scalars(stmt).all())

    def search(
        self,
        query: str,
        fields: Sequence[str],
        *,
        company_id: int | None = None,
        limit: int = 100,
    ) -> list[T]:
        stmt = select(self.model)
        if company_id is not None and hasattr(self.model, "company_id"):
            stmt = stmt.where(getattr(self.model, "company_id") == company_id)
        cleaned = query.strip()
        if cleaned:
            pattern = f"%{cleaned}%"
            clauses = [getattr(self.model, f).ilike(pattern) for f in fields if hasattr(self.model, f)]
            if clauses:
                stmt = stmt.where(or_(*clauses))
        stmt = stmt.limit(limit)
        return list(self.session.scalars(stmt).all())

    def paginate(
        self,
        *,
        page: int = 1,
        page_size: int = 25,
        company_id: int | None = None,
        active_only: bool = False,
    ) -> PageResult[T]:
        page = max(1, page)
        page_size = max(1, min(page_size, 500))
        stmt = select(self.model)
        count_stmt = select(func.count()).select_from(self.model)
        if company_id is not None and hasattr(self.model, "company_id"):
            cond = getattr(self.model, "company_id") == company_id
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)
        if active_only and hasattr(self.model, "is_active"):
            cond = getattr(self.model, "is_active").is_(True)
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)
        if hasattr(self.model, "id"):
            stmt = stmt.order_by(getattr(self.model, "id"))
        total = int(self.session.scalar(count_stmt) or 0)
        items = list(self.session.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all())
        return PageResult(items=items, total=total, page=page, page_size=page_size)

    def exists(self, **criteria: Any) -> bool:
        stmt = select(func.count()).select_from(self.model)
        for field, value in criteria.items():
            stmt = stmt.where(getattr(self.model, field) == value)
        return int(self.session.scalar(stmt) or 0) > 0

    def add(self, entity: T) -> T:
        self.session.add(entity)
        self.session.flush()
        return entity

    def update(self, entity: T, **fields: Any) -> T:
        for key, value in fields.items():
            if not hasattr(entity, key):
                raise AttributeError(f"{self.model.__name__} has no attribute '{key}'")
            setattr(entity, key, value)
        self.session.flush()
        return entity

    def deactivate(self, entity: T) -> T:
        if not hasattr(entity, "is_active"):
            raise TypeError(f"{self.model.__name__} does not support soft deactivation (no is_active field)")
        setattr(entity, "is_active", False)
        self.session.flush()
        return entity

    def delete_if_unused(self, entity: T) -> bool:
        """Delete entity inside a savepoint; returns False if referenced by an FK."""
        try:
            with self.session.begin_nested():
                self.session.delete(entity)
                self.session.flush()
            return True
        except IntegrityError:
            return False
