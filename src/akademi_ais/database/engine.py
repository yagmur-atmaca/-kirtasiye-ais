"""Central SQLite engine factory with mandatory PRAGMA enforcement on every connection."""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.pool import StaticPool


def build_sqlite_url(db_path: Path | str | None) -> str:
    if db_path is None or str(db_path) == ":memory:":
        return "sqlite:///:memory:"
    p = Path(db_path).resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{p.as_posix()}"


def create_sqlite_engine(db_path: Path | str | None = ":memory:", *, echo: bool = False, busy_timeout_ms: int = 5000) -> Engine:
    """Create a SQLite SQLAlchemy engine enforcing FK, WAL (file DBs), busy_timeout & synchronous."""
    is_memory = db_path is None or str(db_path) == ":memory:"
    url = build_sqlite_url(db_path)
    kwargs: dict = {"echo": echo, "future": True}
    if is_memory:
        kwargs["connect_args"] = {"check_same_thread": False}
        kwargs["poolclass"] = StaticPool
    else:
        kwargs["connect_args"] = {"timeout": busy_timeout_ms / 1000.0}

    engine = create_engine(url, **kwargs)

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_conn, _connection_record):
        cur = dbapi_conn.cursor()
        try:
            cur.execute("PRAGMA foreign_keys = ON")
            cur.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
            if not is_memory:
                cur.execute("PRAGMA journal_mode = WAL")
                cur.execute("PRAGMA synchronous = NORMAL")
        finally:
            cur.close()

    return engine
