"""Per-visitor isolated SQLite session manager for Akademi AIS Web Presentation Edition."""
from __future__ import annotations

import atexit
import shutil
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parent
SRC_DIR = WEB_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.database.engine import create_sqlite_engine
from akademi_ais.database.session import create_session_factory
from akademi_ais.models import AccountingPeriod, Company
from akademi_ais.services.accounting_service import clear_period_computation_cache

DEMO_TEMPLATE_DB = WEB_ROOT / "data" / "akademi_ais_demo.db"
_TEMP_DIRS: list[Path] = []


def _cleanup_all_temp_dirs() -> None:
    for d in _TEMP_DIRS:
        shutil.rmtree(d, ignore_errors=True)


atexit.register(_cleanup_all_temp_dirs)


@dataclass
class VisitorSession:
    session_id: str
    temp_dir: Path
    db_path: Path
    engine: Engine
    session_factory: sessionmaker[Session]
    company_id: int
    company_name: str
    period_id: int
    period_code: str

    def dispose_and_reset(self) -> "VisitorSession":
        """Dispose current SQLite engine and recreate a clean demo copy for this visitor ONLY."""
        self.engine.dispose()
        shutil.rmtree(self.temp_dir, ignore_errors=True)
        clear_period_computation_cache()
        return create_isolated_visitor_session(session_id=self.session_id)


def create_isolated_visitor_session(session_id: str | None = None) -> VisitorSession:
    """Create a brand-new, visitor-isolated SQLite copy of Akademi Kırtasiye demo data."""
    sid = session_id or uuid.uuid4().hex[:8].upper()
    tdir = Path(tempfile.mkdtemp(prefix=f"akademi_ais_web_{sid}_"))
    _TEMP_DIRS.append(tdir)
    db_file = tdir / "session_demo.db"
    if not DEMO_TEMPLATE_DB.is_file():
        raise FileNotFoundError(f"Demo template database not found: {DEMO_TEMPLATE_DB}")
    shutil.copy2(DEMO_TEMPLATE_DB, db_file)

    eng = create_sqlite_engine(db_file)
    sf = create_session_factory(eng)
    with sf() as s:
        comp = s.scalar(select(Company).order_by(Company.id).limit(1))
        per = s.scalar(
            select(AccountingPeriod)
            .where(AccountingPeriod.company_id == comp.id)
            .order_by(AccountingPeriod.start_date.desc())
            .limit(1)
        )
        cid, cname = comp.id, comp.legal_name
        pid, pcode = per.id, per.code

    return VisitorSession(
        session_id=sid,
        temp_dir=tdir,
        db_path=db_file,
        engine=eng,
        session_factory=sf,
        company_id=cid,
        company_name=cname,
        period_id=pid,
        period_code=pcode,
    )
