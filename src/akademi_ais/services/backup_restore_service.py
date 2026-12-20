"""Phase D8 BackupRestoreService — WAL-Safe SQLite ZIP Backups, Manifest Verification & Atomic Disaster Recovery."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from typing import Callable, Literal
import zipfile

from akademi_ais.database.backup import create_hot_backup
from akademi_ais.database.engine import create_sqlite_engine
from akademi_ais.database.health import DatabaseHealthService, EXPECTED_SCHEMA_REVISION, HealthReport
from akademi_ais.services.exceptions import ValidationServiceError

SUPPORTED_SCHEMA_REVISIONS = frozenset({
    "0001_initial",
    "0002_master_data_fields",
    "0003_d6_commercial_fields",
})
BACKUP_FORMAT_VERSION = "1.0"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True, slots=True)
class BackupManifestDTO:
    format_version: str
    app_version: str
    schema_revision: str
    created_at_utc: str
    db_filename: str
    db_size_bytes: int
    db_sha256: str
    company_count: int
    period_count: int
    transaction_count: int
    voucher_count: int
    integrity_ok: bool
    fk_violations: int
    backup_type: Literal["MANUAL", "AUTO", "PRE_RESTORE_SAFETY"]
    zip_path: Path | None = None


@dataclass(frozen=True, slots=True)
class BackupVerificationDTO:
    zip_path: Path
    is_valid: bool
    errors: list[str]
    manifest: BackupManifestDTO | None
    schema_compatible: bool
    integrity_ok: bool
    fk_violations: int


@dataclass(frozen=True, slots=True)
class RestoreResultDTO:
    restored_from: Path
    safety_backup_path: Path
    active_db_path: Path
    schema_revision: str
    integrity_ok: bool
    fk_violations: int


@dataclass(frozen=True, slots=True)
class DatabaseHealthSummaryDTO:
    db_path: Path
    db_size_bytes: int
    sqlite_version: str
    health_report: HealthReport
    backup_count: int
    last_backup_at: str | None


class BackupRestoreService:
    """Provides WAL-safe SQLite backups with JSON manifests, strict verification, and rollback-safe restore."""

    def create_backup(
        self,
        db_path: Path,
        backups_dir: Path,
        *,
        backup_type: Literal["MANUAL", "AUTO", "PRE_RESTORE_SAFETY"] = "MANUAL",
        app_version: str = "2.0.0",
    ) -> BackupManifestDTO:
        db_path = Path(db_path)
        backups_dir = Path(backups_dir)
        backups_dir.mkdir(parents=True, exist_ok=True)
        if not db_path.exists():
            raise ValidationServiceError(f"Active database not found: {db_path}", error_code="E03")

        ts = datetime.now(timezone.utc)
        prefix = "AkademiAIS_SafetyBackup" if backup_type == "PRE_RESTORE_SAFETY" else (
            "AkademiAIS_AutoBackup" if backup_type == "AUTO" else "AkademiAIS_Backup"
        )
        zip_name = f"{prefix}_{ts.strftime('%Y%m%d_%H%M%S_%f')[:19]}.zip"
        final_zip = backups_dir / zip_name

        with tempfile.TemporaryDirectory(prefix="akademi_bk_stage_") as td:
            stage = Path(td)
            hot = create_hot_backup(db_path, stage, filename="database.sqlite")
            if not hot.integrity_ok or hot.fk_violations > 0:
                raise ValidationServiceError(
                    f"Backup aborted: integrity_ok={hot.integrity_ok}, fk_violations={hot.fk_violations}.",
                    error_code="E18",
                )
            con = sqlite3.connect(str(hot.backup_path))
            try:
                rev = con.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
                schema_rev = rev[0] if rev else "UNKNOWN"
                c_cnt = int(con.execute("SELECT COUNT(*) FROM companies").fetchone()[0])
                p_cnt = int(con.execute("SELECT COUNT(*) FROM accounting_periods").fetchone()[0])
                t_cnt = int(con.execute("SELECT COUNT(*) FROM transactions").fetchone()[0])
                v_cnt = int(con.execute("SELECT COUNT(*) FROM vouchers").fetchone()[0])
            finally:
                con.close()

            manifest = BackupManifestDTO(
                format_version=BACKUP_FORMAT_VERSION,
                app_version=app_version,
                schema_revision=schema_rev,
                created_at_utc=ts.isoformat(),
                db_filename="database.sqlite",
                db_size_bytes=hot.size_bytes,
                db_sha256=hot.sha256,
                company_count=c_cnt,
                period_count=p_cnt,
                transaction_count=t_cnt,
                voucher_count=v_cnt,
                integrity_ok=hot.integrity_ok,
                fk_violations=hot.fk_violations,
                backup_type=backup_type,
                zip_path=final_zip,
            )
            manifest_dict = {
                "format_version": manifest.format_version,
                "app_version": manifest.app_version,
                "schema_revision": manifest.schema_revision,
                "created_at_utc": manifest.created_at_utc,
                "db_filename": manifest.db_filename,
                "db_size_bytes": manifest.db_size_bytes,
                "db_sha256": manifest.db_sha256,
                "company_count": manifest.company_count,
                "period_count": manifest.period_count,
                "transaction_count": manifest.transaction_count,
                "voucher_count": manifest.voucher_count,
                "integrity_ok": manifest.integrity_ok,
                "fk_violations": manifest.fk_violations,
                "backup_type": manifest.backup_type,
                "encrypted": False,
            }
            tmp_zip = stage / "bundle.zip"
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(hot.backup_path, arcname="database.sqlite")
                zf.writestr("backup_manifest.json", json.dumps(manifest_dict, indent=2, ensure_ascii=False))
            shutil.move(str(tmp_zip), str(final_zip))
            return manifest

    def verify_backup(self, zip_path: Path) -> BackupVerificationDTO:
        zip_path = Path(zip_path)
        errors: list[str] = []
        if not zip_path.exists():
            return BackupVerificationDTO(zip_path, False, ["Backup file does not exist."], None, False, False, -1)
        if not zipfile.is_zipfile(zip_path):
            return BackupVerificationDTO(zip_path, False, ["File is not a valid ZIP archive."], None, False, False, -1)

        with tempfile.TemporaryDirectory(prefix="akademi_bk_verify_") as td:
            stage = Path(td).resolve()
            try:
                with zipfile.ZipFile(zip_path, "r") as zf:
                    names = zf.namelist()
                    # Zip-slip path traversal protection
                    for member in names:
                        dest = (stage / member).resolve()
                        if not str(dest).startswith(str(stage)):
                            return BackupVerificationDTO(
                                zip_path, False, [f"Unsafe archive path detected (zip-slip): {member}"], None, False, False, -1
                            )
                    if "backup_manifest.json" not in names or "database.sqlite" not in names:
                        return BackupVerificationDTO(
                            zip_path, False, ["Backup archive missing required 'backup_manifest.json' or 'database.sqlite'."], None, False, False, -1
                        )
                    zf.extract("backup_manifest.json", stage)
                    zf.extract("database.sqlite", stage)
            except Exception as exc:
                return BackupVerificationDTO(zip_path, False, [f"Failed to read archive: {exc}"], None, False, False, -1)

            try:
                mraw = json.loads((stage / "backup_manifest.json").read_text(encoding="utf-8"))
                manifest = BackupManifestDTO(
                    format_version=str(mraw["format_version"]),
                    app_version=str(mraw["app_version"]),
                    schema_revision=str(mraw["schema_revision"]),
                    created_at_utc=str(mraw["created_at_utc"]),
                    db_filename=str(mraw["db_filename"]),
                    db_size_bytes=int(mraw["db_size_bytes"]),
                    db_sha256=str(mraw["db_sha256"]),
                    company_count=int(mraw["company_count"]),
                    period_count=int(mraw["period_count"]),
                    transaction_count=int(mraw["transaction_count"]),
                    voucher_count=int(mraw["voucher_count"]),
                    integrity_ok=bool(mraw["integrity_ok"]),
                    fk_violations=int(mraw["fk_violations"]),
                    backup_type=mraw.get("backup_type", "MANUAL"),
                    zip_path=zip_path,
                )
            except Exception as exc:
                return BackupVerificationDTO(zip_path, False, [f"Malformed backup_manifest.json: {exc}"], None, False, False, -1)

            db_file = stage / "database.sqlite"
            actual_sha = _sha256_file(db_file)
            if actual_sha.lower() != manifest.db_sha256.lower():
                errors.append(f"SHA-256 mismatch: expected {manifest.db_sha256[:12]}..., got {actual_sha[:12]}...")

            if not db_file.read_bytes()[:16].startswith(b"SQLite format 3\x00"):
                errors.append("Extracted database.sqlite does not have a valid SQLite header.")
                return BackupVerificationDTO(zip_path, False, errors, manifest, False, False, -1)

            integrity_ok = False
            fk_count = -1
            schema_compat = False
            try:
                con = sqlite3.connect(str(db_file))
                con.execute("PRAGMA foreign_keys = ON")
                ic = [r[0] for r in con.execute("PRAGMA integrity_check").fetchall()]
                integrity_ok = (ic == ["ok"])
                fk_count = len(con.execute("PRAGMA foreign_key_check").fetchall())
                rev_row = con.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
                actual_rev = rev_row[0] if rev_row else ""
                con.close()
                schema_compat = actual_rev in SUPPORTED_SCHEMA_REVISIONS
                if not integrity_ok:
                    errors.append(f"SQLite integrity check failed: {ic[:3]}")
                if fk_count > 0:
                    errors.append(f"SQLite foreign_key_check detected {fk_count} violation(s).")
                if not schema_compat:
                    errors.append(f"Unsupported or newer schema revision: '{actual_rev}'.")
            except Exception as exc:
                errors.append(f"SQLite verification error: {exc}")

            return BackupVerificationDTO(
                zip_path=zip_path,
                is_valid=(len(errors) == 0),
                errors=errors,
                manifest=manifest,
                schema_compatible=schema_compat,
                integrity_ok=integrity_ok,
                fk_violations=fk_count,
            )

    def restore_backup(
        self,
        zip_path: Path,
        active_db_path: Path,
        backups_dir: Path,
        *,
        dispose_engine_cb: Callable[[], None] | None = None,
    ) -> RestoreResultDTO:
        zip_path = Path(zip_path)
        active_db_path = Path(active_db_path)
        backups_dir = Path(backups_dir)

        ver = self.verify_backup(zip_path)
        if not ver.is_valid or ver.manifest is None:
            raise ValidationServiceError(
                f"Restore blocked — backup failed verification: {'; '.join(ver.errors)}",
                error_code="E18",
            )

        # Mandatory Step 4: Pre-restore safety backup of current DB
        safety_manifest = self.create_backup(active_db_path, backups_dir, backup_type="PRE_RESTORE_SAFETY")
        assert safety_manifest.zip_path is not None

        if dispose_engine_cb is not None:
            dispose_engine_cb()

        with tempfile.TemporaryDirectory(prefix="akademi_restore_") as td:
            stage = Path(td)
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extract("database.sqlite", stage)
            candidate_db = stage / "database.sqlite"
            rollback_copy = stage / "pre_restore_active.sqlite"
            shutil.copy2(active_db_path, rollback_copy)

            try:
                # Remove stale WAL/SHM files so old WAL frames never corrupt restored DB
                for suffix in ("-wal", "-shm"):
                    stale = Path(f"{active_db_path}{suffix}")
                    if stale.exists():
                        stale.unlink()
                shutil.copy2(candidate_db, active_db_path)

                # Post-restore verification
                con = sqlite3.connect(str(active_db_path))
                con.execute("PRAGMA foreign_keys = ON")
                ic = [r[0] for r in con.execute("PRAGMA integrity_check").fetchall()]
                fk = len(con.execute("PRAGMA foreign_key_check").fetchall())
                rev_row = con.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
                con.close()
                if ic != ["ok"] or fk > 0:
                    raise RuntimeError(f"Post-restore check failed: ic={ic}, fk={fk}")
                return RestoreResultDTO(
                    restored_from=zip_path,
                    safety_backup_path=safety_manifest.zip_path,
                    active_db_path=active_db_path,
                    schema_revision=rev_row[0] if rev_row else EXPECTED_SCHEMA_REVISION,
                    integrity_ok=True,
                    fk_violations=0,
                )
            except Exception as exc:
                # Roll back to pre-restore active DB copy
                shutil.copy2(rollback_copy, active_db_path)
                raise ValidationServiceError(
                    f"Restore failed and rolled back to previous database: {exc}",
                    error_code="E18",
                ) from exc

    def list_backups(self, backups_dir: Path) -> list[BackupVerificationDTO]:
        backups_dir = Path(backups_dir)
        if not backups_dir.exists():
            return []
        zips = sorted(backups_dir.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [self.verify_backup(z) for z in zips]

    def get_health_summary(self, db_path: Path, backups_dir: Path) -> DatabaseHealthSummaryDTO:
        db_path = Path(db_path)
        eng = create_sqlite_engine(db_path)
        try:
            hr = DatabaseHealthService(eng).run_all_checks()
        finally:
            eng.dispose()
        backups = self.list_backups(backups_dir)
        valid_bks = [b for b in backups if b.is_valid and b.manifest is not None]
        last_at = valid_bks[0].manifest.created_at_utc if valid_bks and valid_bks[0].manifest else None
        return DatabaseHealthSummaryDTO(
            db_path=db_path,
            db_size_bytes=db_path.stat().st_size if db_path.exists() else 0,
            sqlite_version=sqlite3.sqlite_version,
            health_report=hr,
            backup_count=len(backups),
            last_backup_at=last_at,
        )
