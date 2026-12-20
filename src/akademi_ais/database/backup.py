"""WAL-safe SQLite hot backup utility using sqlite3.Connection.backup()."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sqlite3


@dataclass(frozen=True, slots=True)
class BackupResult:
    source_path: Path
    backup_path: Path
    size_bytes: int
    sha256: str
    integrity_ok: bool
    fk_violations: int
    created_at_utc: str


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def create_hot_backup(
    source_db: Path,
    backup_dir: Path,
    *,
    filename: str | None = None,
) -> BackupResult:
    """Create a transactionally consistent hot backup of a WAL-mode SQLite DB.

    Uses Python's sqlite3.Connection.backup() API rather than raw file copy so
    active WAL frames are safely included in the backup snapshot.
    """
    if not source_db.exists():
        raise FileNotFoundError(f"Source database does not exist: {source_db}")

    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc)
    target_name = filename or f"{source_db.stem}_backup_{ts.strftime('%Y%m%dT%H%M%SZ')}.db"
    target_path = backup_dir / target_name

    src_conn = sqlite3.connect(str(source_db), timeout=10.0)
    dst_conn = sqlite3.connect(str(target_path), timeout=10.0)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    # Verify backup file integrity and foreign keys independently
    verify_conn = sqlite3.connect(str(target_path), timeout=10.0)
    try:
        verify_conn.execute("PRAGMA foreign_keys=ON")
        ic = [r[0] for r in verify_conn.execute("PRAGMA integrity_check").fetchall()]
        fk_rows = verify_conn.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        verify_conn.close()

    return BackupResult(
        source_path=source_db,
        backup_path=target_path,
        size_bytes=target_path.stat().st_size,
        sha256=_sha256_file(target_path),
        integrity_ok=(ic == ["ok"]),
        fk_violations=len(fk_rows),
        created_at_utc=ts.isoformat(),
    )
