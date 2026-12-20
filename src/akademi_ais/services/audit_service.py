"""AuditService — structured application-level audit trail for accounting events.

Note: Single-user local desktop prototype without user authentication; actor_ref
defaults to 'local_user' (or 'system_engine' for automated closing/recomputation).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.database.unit_of_work import UnitOfWork


@dataclass(frozen=True, slots=True)
class AuditEventDTO:
    id: int
    company_id: int
    timestamp: datetime
    action: str
    entity_type: str
    entity_id: str
    actor_ref: str
    summary: str
    payload: dict[str, Any]


class AuditService:
    """Writes and queries structured audit events through UnitOfWork."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    def log_in_uow(
        self,
        uow: UnitOfWork,
        *,
        company_id: int,
        action: str,
        entity_type: str,
        entity_id: str | int,
        summary: str,
        actor_ref: str = "local_user",
        period_id: int | None = None,
        outcome: str = "SUCCESS",
        error_code: str | None = None,
        changes: dict[str, Any] | None = None,
    ) -> int:
        payload = {
            "period_id": period_id,
            "outcome": outcome,
            "error_code": error_code,
            "changes": changes or {},
        }
        row = uow.audit_logs.record(
            company_id=company_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            actor_ref=actor_ref,
            summary=summary,
            payload_json=json.dumps(payload, default=str, ensure_ascii=False),
        )
        return row.id

    def log_event(
        self,
        *,
        company_id: int,
        action: str,
        entity_type: str,
        entity_id: str | int,
        summary: str,
        actor_ref: str = "local_user",
        period_id: int | None = None,
        outcome: str = "SUCCESS",
        error_code: str | None = None,
        changes: dict[str, Any] | None = None,
    ) -> int:
        with UnitOfWork(self._sf) as uow:
            log_id = self.log_in_uow(
                uow,
                company_id=company_id,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                summary=summary,
                actor_ref=actor_ref,
                period_id=period_id,
                outcome=outcome,
                error_code=error_code,
                changes=changes,
            )
            uow.commit()
            return log_id

    def list_events(self, company_id: int, *, limit: int = 200) -> list[AuditEventDTO]:
        with UnitOfWork(self._sf) as uow:
            rows = uow.audit_logs.list_all(company_id=company_id)
            rows = sorted(rows, key=lambda r: (r.timestamp, r.id), reverse=True)[:limit]
            return [
                AuditEventDTO(
                    id=r.id,
                    company_id=r.company_id,
                    timestamp=r.timestamp,
                    action=r.action,
                    entity_type=r.entity_type,
                    entity_id=r.entity_id,
                    actor_ref=r.actor_ref,
                    summary=r.summary,
                    payload=json.loads(r.payload_json) if r.payload_json else {},
                )
                for r in rows
            ]
