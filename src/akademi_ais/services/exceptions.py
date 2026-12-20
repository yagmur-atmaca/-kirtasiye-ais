"""Structured exception hierarchy for Application Services (mapped to E01–E23)."""
from __future__ import annotations

from typing import Any

from akademi_ais.core.error_catalog import ERROR_CATALOG


class AccountingServiceError(Exception):
    """Base service-layer exception carrying a central error code."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "E03",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.details = details or {}
        meta = ERROR_CATALOG.get(error_code)
        self.error_title = meta.get("title", error_code) if isinstance(meta, dict) else error_code


class ValidationServiceError(AccountingServiceError):
    """Raised when a voucher or transaction fails domain validation controls."""


class PeriodClosedError(AccountingServiceError):
    """Raised when attempting to post into a CLOSED accounting period (E22)."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, error_code="E22", details=details)


class InsufficientStockError(AccountingServiceError):
    """Raised when a sale or purchase return would cause negative inventory (E13)."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, error_code="E13", details=details)


class DuplicateEntityError(AccountingServiceError):
    """Raised on duplicate business key or voucher number (E08/E09)."""

    def __init__(self, message: str, *, error_code: str = "E08", details: dict[str, Any] | None = None) -> None:
        super().__init__(message, error_code=error_code, details=details)


class CrossCompanyError(AccountingServiceError):
    """Raised when entities from different companies are linked illegally."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, error_code="E11", details=details)
