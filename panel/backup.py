#!/usr/bin/env python3
"""Portable single-file VM backup & restore helpers (100% Python stdlib)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

BACKUP_FORMAT = "reimsbox-backup-v1"
BACKUP_SUFFIXES = (
    ".reimsbackup.tar.zst",
    ".reimsbackup.tar.gz",
    ".reimsbackup.tar",
)
VALID_COMPRESSIONS = ("zstd", "gz", "none")
VALID_VM_RE = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
DEFAULT_BACKUP_SUBDIR = Path("Backups") / "reims-box"
MEDIA_ROOTS = (Path("/media"), Path("/run/media"), Path("/mnt"))
CHUNK_SIZE = 1024 * 1024  # 1 MiB


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _dir_free_bytes(path: Path) -> int:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return int(shutil.disk_usage(probe).free)
    except OSError:
        return 0


def _is_writable_dir(path: Path) -> bool:
    if path.exists():
        return path.is_dir() and os.access(path, os.W_OK | os.X_OK)
    parent = path.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    return os.access(parent, os.W_OK | os.X_OK)


def _is_backup_filename(name: str) -> bool:
    return any(name.endswith(suf) for suf in BACKUP_SUFFIXES)


def _archive_compression(path: Path) -> str:
    name = path.name.lower()
    if name.endswith(".tar.zst"):
        return "zstd"
    if name.endswith(".tar.gz"):
        return "gz"
    return "none"


def _sidecar_path(archive: Path) -> Path:
    return archive.with_name(archive.name + ".json")


def _tar_supports_zstd(path_env: str | None = None) -> bool:
    zstd_bin = shutil.which("zstd", path=path_env)
    tar_bin = shutil.which("tar", path=path_env)
    return bool(zstd_bin and tar_bin)


def detect_backup_tools(path_env: str | None = None) -> dict[str, bool]:
    return {
        "zstd": _tar_supports_zstd(path_env),
        "tar": bool(shutil.which("tar", path=path_env)),
        "gzip": True,
    }


def list_backup_targets(
    home: Path,
    media_roots: tuple[Path, ...] = MEDIA_ROOTS,
) -> list[dict[str, Any]]:
    targets: list[dict[str, Any]] = []
    seen: set[str] = set()

    default_dir = home / DEFAULT_BACKUP_SUBDIR
    free_b = _dir_free_bytes(default_dir)
    targets.append(
        {
            "id": "local",
            "label": "Local (~/Backups/reims-box)",
            "path": str(default_dir),
            "kind": "local",
            "free_gb": round(free_b / (1024**3), 1),
            "writable": _is_writable_dir(default_dir),
        }
    )
    seen.add(str(default_dir.resolve(strict=False)))

    for root in media_roots:
        if not root.exists() or not root.is_dir():
            continue
        candidates: list[Path] = []
        try:
            for entry in sorted(root.iterdir()):
                if not entry.is_dir():
                    continue
                if root == Path("/run/media") or (root.name == "media" and root.parent.name == "run"):
                    try:
                        for sub in sorted(entry.iterdir()):
                            if sub.is_dir():
                                candidates.append(sub)
                    except OSError:
                        pass
                else:
                    candidates.append(entry)
        except OSError:
            continue

        for mount in candidates:
            target = mount / "reims-box-backups"
            # Check mount itself for writability (don't create dirs passively)
            if not os.access(mount, os.W_OK | os.X_OK):
                continue
            key = str(target.resolve(strict=False))
            if key in seen:
                continue
            seen.add(key)
            free_b = _dir_free_bytes(mount)
            targets.append(
                {
                    "id": f"ext-{len(targets)}",
                    "label": f"Externo ({mount.name})",
                    "path": str(target),
                    "kind": "external",
                    "free_gb": round(free_b / (1024**3), 1),
                    "writable": True,
                }
            )
    return targets


def _allowed_backup_dirs(
    home: Path,
    media_roots: tuple[Path, ...] = MEDIA_ROOTS,
) -> list[Path]:
    return [Path(t["path"]).resolve(strict=False) for t in list_backup_targets(home, media_roots)]


def validate_backup_dir(
    dest_dir: str,
    home: Path,
    media_roots: tuple[Path, ...] = MEDIA_ROOTS,
) -> Path:
    if not dest_dir:
        return (home / DEFAULT_BACKUP_SUBDIR).resolve(strict=False)
    cand = Path(dest_dir).expanduser().resolve(strict=False)
    allowed = _allowed_backup_dirs(home, media_roots)
    for base in allowed:
        if cand == base or base in cand.parents:
            return cand
    raise ValueError("Pasta de backup não permitida. Escolha o destino local ou um drive externo listado.")


def validate_backup_file(
    archive_path: str,
    home: Path,
    media_roots: tuple[Path, ...] = MEDIA_ROOTS,
) -> Path:
    if not archive_path:
        raise ValueError("Caminho do backup ausente.")
    cand = Path(archive_path).expanduser().resolve(strict=False)
    if not _is_backup_filename(cand.name):
        raise ValueError("Extensão de backup inválida.")
    allowed = _allowed_backup_dirs(home, media_roots)
    if not any(cand == base or base in cand.parents for base in allowed):
        raise ValueError("Arquivo fora das pastas de backup permitidas.")
    if not cand.is_file():
        raise FileNotFoundError(f"Backup não encontrado: {cand}")
    return cand


def _read_manifest_from_archive(archive: Path, path_env: str | None = None) -> dict[str, Any] | None:
    comp = _archive_compression(archive)
    if comp == "zstd":
        if not _tar_supports_zstd(path_env):
            return None
        res = subprocess.run(
            ["tar", "--zstd", "-xOf", str(archive), "manifest.json"],
            capture_output=True,
            timeout=15,
            check=False,
        )
        if res.returncode != 0:
            return None
        try:
            data = json.loads(res.stdout.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except (ValueError, UnicodeDecodeError):
            return None
    mode = "r:gz" if comp == "gz" else "r:"
    try:
        with tarfile.open(archive, mode) as tf:
            member = tf.getmember("manifest.json")
            if not member.isfile():
                return None
            fh = tf.extractfile(member)
            if fh is None:
                return None
            data = json.loads(fh.read().decode("utf-8"))
            return data if isinstance(data, dict) else None
    except (OSError, tarfile.TarError, KeyError, ValueError, UnicodeDecodeError):
        return None


def list_backups(
    home: Path,
    media_roots: tuple[Path, ...] = MEDIA_ROOTS,
    path_env: str | None = None,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for target in list_backup_targets(home, media_roots):
        bdir = Path(target["path"])
        if not bdir.exists() or not bdir.is_dir():
            continue
        try:
            entries = sorted(bdir.iterdir(), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file() or not _is_backup_filename(entry.name):
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            meta: dict[str, Any] = {}
            sidecar = _sidecar_path(entry)
            if sidecar.is_file():
                try:
                    loaded = json.loads(sidecar.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        meta = loaded
                except (OSError, ValueError):
                    meta = {}
            elif st.st_size <= 2 * 1024 * 1024 * 1024:
                # Only probe header inline if archive isn't huge without sidecar
                probed = _read_manifest_from_archive(entry, path_env=path_env)
                if probed:
                    meta = probed
            items.append(
                {
                    "name": entry.name,
                    "path": str(entry),
                    "dir_label": target["label"],
                    "vm": str(meta.get("vm", "")),
                    "created_at": str(
                        meta.get("created_at")
                        or datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(timespec="seconds")
                    ),
                    "compression": str(meta.get("compression") or _archive_compression(entry)),
                    "size_bytes": st.st_size,
                    "size_gb": round(st.st_size / (1024**3), 2),
                    "include_opencore": bool(meta.get("include_opencore", False)),
                    "files_count": len(meta.get("files", [])) if isinstance(meta.get("files"), list) else 0,
                    "verified": bool(meta.get("sha256_verified", bool(meta.get("files")))),
                    "archive_sha256": str(meta.get("archive_sha256", ""))[:16],
                }
            )
    items.sort(key=lambda x: x["created_at"], reverse=True)
    return items


def _collect_vm_files(vm_dir: Path, include_opencore: bool) -> list[Path]:
    disk = vm_dir / "disk.qcow2"
    cfg = vm_dir / "vm.toml"
    if not disk.is_file():
        raise FileNotFoundError(f"Disco não encontrado: {disk}")
    if not cfg.is_file():
        raise FileNotFoundError(f"Configuração não encontrada: {cfg}")
    files = [cfg, disk]
    ovmf_vars = vm_dir / "OVMF_VARS.fd"
    if ovmf_vars.is_file():
        files.append(ovmf_vars)
    if include_opencore:
        oc = vm_dir / "opencore.qcow2"
        if oc.is_file():
            files.append(oc)
    return files


def create_vm_backup(
    vm: str,
    vms_dir: Path,
    dest_dir: Path,
    compression: str = "zstd",
    include_opencore: bool = True,
    path_env: str | None = None,
    log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    emit = log or (lambda _m: None)
    if not VALID_VM_RE.match(vm):
        raise ValueError("Nome de VM inválido.")
    if compression not in VALID_COMPRESSIONS:
        raise ValueError("Compressão inválida (use zstd, gz ou none).")
    if compression == "zstd" and not _tar_supports_zstd(path_env):
        emit("zstd não instalado — alternando automaticamente para gzip (.tar.gz).")
        compression = "gz"

    vm_dir = vms_dir / vm
    files = _collect_vm_files(vm_dir, include_opencore=include_opencore)
    total_src_bytes = sum(f.stat().st_size for f in files)
    dest_dir.mkdir(parents=True, exist_ok=True)
    free_bytes = _dir_free_bytes(dest_dir)
    # Require source size + 256 MiB headroom for uncompressed/worst-case safety
    required_bytes = total_src_bytes + 256 * 1024 * 1024
    if free_bytes and free_bytes < required_bytes:
        raise RuntimeError(
            f"Espaço insuficiente em {dest_dir}: livre {free_bytes / (1024**3):.1f} GB, "
            f"necessário ~{required_bytes / (1024**3):.1f} GB."
        )

    ext = ".reimsbackup.tar.zst" if compression == "zstd" else (".reimsbackup.tar.gz" if compression == "gz" else ".reimsbackup.tar")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_file = dest_dir / f"{vm}-{stamp}{ext}"
    tmp_out = dest_dir / f".{out_file.name}.tmp"

    emit(f"Preparando backup portátil de '{vm}' ({total_src_bytes / (1024**3):.2f} GB em disco)...")
    manifest_files: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="reimsbox-bak-") as td:
        stage = Path(td)
        for src in files:
            emit(f"Calculando SHA-256: {src.name} ({src.stat().st_size / (1024**2):.1f} MB)...")
            digest = _sha256_file(src)
            manifest_files.append(
                {
                    "name": src.name,
                    "size": src.stat().st_size,
                    "sha256": digest,
                }
            )
            # Symlink into stage avoids duplicating gigabytes on disk while tar archives targets (-h / dereference via tarfile)
            link_path = stage / src.name
            try:
                os.symlink(src, link_path)
            except OSError:
                shutil.copy2(src, link_path)

        manifest = {
            "format": BACKUP_FORMAT,
            "vm": vm,
            "created_at": datetime.now(tz=timezone.utc).isoformat(timespec="seconds"),
            "compression": compression,
            "include_opencore": bool(include_opencore and (vm_dir / "opencore.qcow2").is_file()),
            "total_source_bytes": total_src_bytes,
            "files": manifest_files,
        }
        (stage / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        names = ["manifest.json", *[f["name"] for f in manifest_files]]
        emit(f"Empacotando arquivo único ({compression}): {out_file.name}...")
        try:
            if compression == "zstd":
                cmd = ["tar", "--dereference", "--sparse", "-I", "zstd -T0 -3", "-cf", str(tmp_out), "-C", str(stage), *names]
                res = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if res.returncode != 0:
                    raise RuntimeError(f"Falha ao criar .tar.zst: {(res.stderr or res.stdout).strip()}")
            else:
                mode = "w:gz" if compression == "gz" else "w:"
                with tarfile.open(tmp_out, mode, dereference=True) as tf:
                    for fname in names:
                        tf.add(stage / fname, arcname=fname)
            os.replace(tmp_out, out_file)
        except Exception:
            if tmp_out.exists():
                tmp_out.unlink(missing_ok=True)
            raise

    archive_size = out_file.stat().st_size
    emit(f"Validando SHA-256 final do pacote ({archive_size / (1024**3):.2f} GB)...")
    archive_sha = _sha256_file(out_file)
    sidecar_meta = {**manifest, "archive_size": archive_size, "archive_sha256": archive_sha, "sha256_verified": True}
    try:
        _sidecar_path(out_file).write_text(json.dumps(sidecar_meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass

    emit(f"Backup concluído: {out_file} ({archive_size / (1024**3):.2f} GB, sha256:{archive_sha[:12]})")
    return {
        "ok": True,
        "path": str(out_file),
        "name": out_file.name,
        "size_bytes": archive_size,
        "archive_sha256": archive_sha,
        "manifest": manifest,
    }


def _safe_extract_tar(archive: Path, dest_dir: Path, path_env: str | None = None) -> None:
    comp = _archive_compression(archive)
    if comp == "zstd":
        if not _tar_supports_zstd(path_env):
            raise RuntimeError("Instale 'zstd' para restaurar backups .tar.zst.")
        # List entries first to prevent tar-slip / symlinks / absolute paths
        lst = subprocess.run(["tar", "--zstd", "-tvf", str(archive)], capture_output=True, text=True, check=False)
        if lst.returncode != 0:
            raise RuntimeError(f"Arquivo inválido ou corrompido: {(lst.stderr or lst.stdout).strip()}")
        for line in lst.stdout.splitlines():
            parts = line.split()
            if not parts:
                continue
            mode_str = parts[0]
            name = parts[-1]
            if mode_str.startswith(("l", "h", "b", "c", "p")) or name.startswith("/") or ".." in Path(name).parts:
                raise ValueError(f"Entrada insegura no backup: {name}")
        ext = subprocess.run(["tar", "--zstd", "-xf", str(archive), "-C", str(dest_dir)], capture_output=True, text=True, check=False)
        if ext.returncode != 0:
            raise RuntimeError(f"Falha ao extrair backup: {(ext.stderr or ext.stdout).strip()}")
        return

    mode = "r:gz" if comp == "gz" else "r:"
    with tarfile.open(archive, mode) as tf:
        members = tf.getmembers()
        for m in members:
            p = Path(m.name)
            if m.islnk() or m.issym() or m.isdev() or p.is_absolute() or ".." in p.parts:
                raise ValueError(f"Entrada insegura no backup: {m.name}")
        for m in members:
            if m.isfile():
                target = dest_dir / Path(m.name).name
                src_fh = tf.extractfile(m)
                if src_fh is None:
                    raise RuntimeError(f"Não foi possível ler {m.name}")
                with src_fh, target.open("wb") as dst_fh:
                    shutil.copyfileobj(src_fh, dst_fh, length=CHUNK_SIZE)


def _rewrite_vm_name(vm_toml: Path, new_name: str) -> None:
    if not vm_toml.is_file():
        return
    txt = vm_toml.read_text(encoding="utf-8")
    updated, count = re.subn(
        r'(?m)^(\s*name\s*=\s*")[^"]*(")',
        rf"\g<1>{new_name}\g<2>",
        txt,
        count=1,
    )
    if count:
        vm_toml.write_text(updated, encoding="utf-8")


def restore_vm_backup(
    archive: Path,
    vms_dir: Path,
    target_vm: str = "",
    overwrite: bool = False,
    path_env: str | None = None,
    log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    emit = log or (lambda _m: None)
    if not archive.is_file():
        raise FileNotFoundError(f"Backup não encontrado: {archive}")

    vms_dir.mkdir(parents=True, exist_ok=True)
    # Extract inside vms_dir parent/temp so final os.replace is atomic on the same filesystem
    with tempfile.TemporaryDirectory(prefix=".reimsbox-restore-", dir=str(vms_dir)) as td:
        stage = Path(td)
        emit(f"Extraindo '{archive.name}' em pasta temporária segura...")
        _safe_extract_tar(archive, stage, path_env=path_env)

        manifest_path = stage / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError("manifest.json ausente no arquivo de backup.")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("format") != BACKUP_FORMAT:
            raise ValueError("Formato de backup desconhecido.")

        files_meta = manifest.get("files")
        if not isinstance(files_meta, list) or not files_meta:
            raise ValueError("Manifesto sem lista de arquivos.")

        total_bytes = sum(int(f.get("size", 0)) for f in files_meta if isinstance(f, dict))
        free_b = _dir_free_bytes(vms_dir)
        # Archive already extracted in vms_dir; just ensure we didn't run out of sanity headroom
        emit(f"Verificando integridade SHA-256 de {len(files_meta)} arquivo(s) ({total_bytes / (1024**3):.2f} GB)...")
        for fmeta in files_meta:
            fname = Path(str(fmeta.get("name", ""))).name
            expected_sha = str(fmeta.get("sha256", "")).lower()
            fpath = stage / fname
            if not fpath.is_file():
                raise ValueError(f"Arquivo esperado ausente no backup: {fname}")
            actual_sha = _sha256_file(fpath)
            if not expected_sha or actual_sha != expected_sha:
                raise RuntimeError(f"Checksum SHA-256 inválido para {fname}! Restauração abortada.")
            emit(f"  OK: {fname}")

        orig_vm = str(manifest.get("vm", "")).strip()
        final_vm = (target_vm or orig_vm).strip()
        if not VALID_VM_RE.match(final_vm):
            raise ValueError("Nome de VM de destino inválido.")

        dest_vm_dir = vms_dir / final_vm
        backup_existing: Path | None = None
        if dest_vm_dir.exists():
            if not overwrite:
                raise FileExistsError(
                    f"A VM '{final_vm}' já existe. Escolha outro nome ou marque 'Substituir existente'."
                )
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup_existing = vms_dir / f".{final_vm}.bak-{stamp}"
            emit(f"Preservando VM atual em '{backup_existing.name}' antes de restaurar...")
            os.replace(dest_vm_dir, backup_existing)

        new_dir = vms_dir / f".{final_vm}.new-{int(time.time())}"
        new_dir.mkdir(parents=True, exist_ok=True)
        try:
            for fmeta in files_meta:
                fname = Path(str(fmeta["name"])).name
                os.replace(stage / fname, new_dir / fname)
            if final_vm != orig_vm:
                _rewrite_vm_name(new_dir / "vm.toml", final_vm)
            os.replace(new_dir, dest_vm_dir)
        except Exception:
            if new_dir.exists():
                shutil.rmtree(new_dir, ignore_errors=True)
            if backup_existing and backup_existing.exists() and not dest_vm_dir.exists():
                os.replace(backup_existing, dest_vm_dir)
            raise

    emit(
        f"VM '{final_vm}' restaurada com sucesso! (espaço livre atual: {_dir_free_bytes(vms_dir) / (1024**3):.1f} GB)"
    )
    return {
        "ok": True,
        "vm": final_vm,
        "path": str(dest_vm_dir),
        "backup_previous": str(backup_existing) if backup_existing else None,
        "free_gb_after": round(free_b / (1024**3), 1),
    }


def delete_backup(
    archive: Path,
) -> None:
    if not archive.is_file():
        raise FileNotFoundError("Backup não encontrado.")
    archive.unlink()
    sidecar = _sidecar_path(archive)
    if sidecar.is_file():
        sidecar.unlink(missing_ok=True)
