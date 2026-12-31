#!/usr/bin/env python3
"""Standardized reims-box paths with transparent migration/fallback from legacy reims-book (#6)."""

from __future__ import annotations

import shutil
from pathlib import Path


def migrate_or_resolve_dir(new_dir: Path, legacy_dir: Path) -> Path:
    """Ensure new_dir exists, migrating contents from legacy_dir and leaving a compat symlink."""
    try:
        if legacy_dir.is_symlink():
            new_dir.mkdir(parents=True, exist_ok=True)
            return new_dir
        if not new_dir.exists() and legacy_dir.is_dir():
            new_dir.mkdir(parents=True, exist_ok=True)
            shutil.copytree(legacy_dir, new_dir, dirs_exist_ok=True, copy_function=shutil.copy2)
            bak = legacy_dir.with_name(f"{legacy_dir.name}.migrated")
            try:
                if bak.exists():
                    shutil.rmtree(bak, ignore_errors=True)
                legacy_dir.rename(bak)
                legacy_dir.symlink_to(new_dir)
                shutil.rmtree(bak, ignore_errors=True)
            except OSError:
                if bak.exists() and not legacy_dir.exists():
                    try:
                        bak.rename(legacy_dir)
                    except OSError:
                        pass
            return new_dir
        # If both exist as real directories, copy any missing legacy files once without overwriting newer files
        new_dir.mkdir(parents=True, exist_ok=True)
        if legacy_dir.is_dir() and not legacy_dir.is_symlink():
            for item in legacy_dir.iterdir():
                dest = new_dir / item.name
                if not dest.exists():
                    try:
                        if item.is_dir():
                            shutil.copytree(item, dest, copy_function=shutil.copy2)
                        elif item.is_file():
                            shutil.copy2(item, dest)
                    except OSError:
                        pass
    except OSError:
        if legacy_dir.is_dir():
            return legacy_dir
    return new_dir


def resolve_cfg_dir(home: Path | None = None) -> Path:
    h = home or Path.home()
    return migrate_or_resolve_dir(h / ".config" / "reims-box", h / ".config" / "reims-book")


def resolve_state_dir(home: Path | None = None) -> Path:
    h = home or Path.home()
    return migrate_or_resolve_dir(h / ".local" / "state" / "reims-box", h / ".local" / "state" / "reims-book")


def resolve_existing_system_file(primary: Path, legacy: Path) -> Path:
    """Return primary if it exists (or neither exists), else legacy."""
    if primary.exists() or not legacy.exists():
        return primary
    return legacy
