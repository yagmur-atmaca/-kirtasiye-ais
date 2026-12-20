"""User-writable runtime paths independent of development or PyInstaller EXE location."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_DIR_NAME = "AkademiAIS"
ENV_DATA_DIR = "AKADEMI_AIS_DATA_DIR"


def is_frozen_bundle() -> bool:
    """Return True when running inside a PyInstaller-frozen Windows executable."""
    return bool(getattr(sys, "frozen", False))


def resolve_bundle_root() -> Path:
    """Return the read-only bundle/project root for packaged resources (migrations, assets).

    - In PyInstaller frozen builds: returns ``Path(sys._MEIPASS)`` (or executable dir).
    - In source/editable development layout: returns the ``akademi-ais-desktop/`` project root.
    """
    if is_frozen_bundle():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


def resolve_resource_path(*parts: str) -> Path:
    """Resolve a read-only bundled resource path safely in both source and frozen modes."""
    candidate = resolve_bundle_root().joinpath(*parts)
    if candidate.exists():
        return candidate
    return Path.cwd().joinpath(*parts)


@dataclass(frozen=True)
class AppPaths:
    root: Path
    data_dir: Path
    db_file: Path
    backups_dir: Path
    logs_dir: Path
    exports_dir: Path
    config_dir: Path

    def ensure_all(self) -> "AppPaths":
        for d in (self.root, self.data_dir, self.backups_dir, self.logs_dir, self.exports_dir, self.config_dir):
            d.mkdir(parents=True, exist_ok=True)
        return self


def is_portable_mode() -> bool:
    """Return True when launched in portable mode (portable.mode marker or env flag)."""
    if os.environ.get("AKADEMI_AIS_PORTABLE") == "1":
        return True
    if is_frozen_bundle():
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / "portable.mode").exists():
            return True
    return False


def resolve_app_paths(override_root: Path | None = None, *, portable: bool = False) -> AppPaths:
    """Resolve %LOCALAPPDATA%\\AkademiAIS (or portable_data / explicit override / env var)."""
    if override_root is not None:
        root = Path(override_root)
    elif os.environ.get(ENV_DATA_DIR):
        root = Path(os.environ[ENV_DATA_DIR])
    elif portable or is_portable_mode():
        base = Path(sys.executable).resolve().parent if is_frozen_bundle() else Path.cwd()
        root = base / "portable_data"
    else:
        local_app = os.environ.get("LOCALAPPDATA")
        root = (Path(local_app) / APP_DIR_NAME) if local_app else (Path.home() / f".{APP_DIR_NAME.lower()}")
    data_dir = root / "data"
    return AppPaths(
        root=root,
        data_dir=data_dir,
        db_file=data_dir / "akademi_ais.db",
        backups_dir=root / "backups",
        logs_dir=root / "logs",
        exports_dir=root / "exports",
        config_dir=root / "config",
    )
