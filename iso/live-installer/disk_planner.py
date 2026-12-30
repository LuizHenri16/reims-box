#!/usr/bin/env python3
"""Disk scanner, free-space detector, and safe install planner (Python stdlib)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

MIB = 1024 * 1024
GIB = 1024 * 1024 * 1024
MIN_ROOT_BYTES = 30 * GIB
EFI_SIZE_BYTES = 512 * MIB
ESP_GUID = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
WINDOWS_RESERVED_GUID = "e3c9e316-0b5c-4db8-817d-f92df00215ae"


def _align_up(val: int, align: int = MIB) -> int:
    return ((val + align - 1) // align) * align


def _align_down(val: int, align: int = MIB) -> int:
    return (val // align) * align


def parse_parted_free_bytes(text: str) -> list[dict[str, int]]:
    """Parse `parted -sm <dev> unit B print free` and return unallocated gaps >= 100 MiB."""
    gaps: list[dict[str, int]] = []
    for raw in (text or "").splitlines():
        line = raw.strip().rstrip(";")
        if not line or line in ("BYT", "CHS", "CYL"):
            continue
        parts = line.split(":")
        if len(parts) < 5:
            continue
        if parts[4].strip().lower() != "free":
            continue
        try:
            start_b = int(parts[1].rstrip("B"))
            end_b = int(parts[2].rstrip("B"))
            size_b = int(parts[3].rstrip("B"))
        except ValueError:
            continue
        # Leave 1 MiB alignment guard so parted never overlaps adjacent sectors
        a_start = _align_up(max(MIB, start_b), MIB)
        a_end = _align_down(end_b, MIB)
        usable = max(0, a_end - a_start)
        if usable >= 100 * MIB and size_b >= 100 * MIB:
            gaps.append(
                {
                    "start_bytes": a_start,
                    "end_bytes": a_end,
                    "size_bytes": usable,
                    "size_gb": round(usable / GIB, 1),
                }
            )
    gaps.sort(key=lambda g: g["size_bytes"], reverse=True)
    return gaps


def _classify_partition(part: dict[str, Any]) -> str:
    fstype = str(part.get("fstype") or "").lower()
    parttype = str(part.get("parttype") or "").lower()
    partlabel = str(part.get("partlabel") or "").lower()
    label = str(part.get("label") or "").lower()
    if parttype == ESP_GUID or (fstype == "vfat" and ("efi" in partlabel or "efi" in label)):
        return "efi"
    if fstype in ("ntfs", "refs") or parttype == WINDOWS_RESERVED_GUID or "windows" in label or "microsoft" in partlabel:
        return "windows"
    if fstype in ("ext4", "ext3", "btrfs", "xfs", "f2fs"):
        return "linux"
    if fstype == "swap":
        return "swap"
    if fstype in ("apfs", "hfsplus"):
        return "macos"
    return "other"


def parse_lsblk_disks(
    lsblk_json: str,
    parted_free_by_dev: dict[str, str] | None = None,
    min_root_bytes: int = MIN_ROOT_BYTES,
    exclude_paths: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Convert `lsblk -J -b` (+ optional parted free output) into annotated disk records."""
    parted_map = parted_free_by_dev or {}
    excluded = exclude_paths or set()
    try:
        data = json.loads(lsblk_json or "{}")
    except ValueError:
        return []
    devices = data.get("blockdevices")
    if not isinstance(devices, list):
        return []

    disks: list[dict[str, Any]] = []
    for dev in devices:
        if str(dev.get("type") or "") != "disk":
            continue
        name = str(dev.get("name") or "")
        path = str(dev.get("path") or f"/dev/{name}")
        if not name or name.startswith(("loop", "zram", "ram", "sr", "fd")):
            continue
        if path in excluded:
            continue
        try:
            size_b = int(dev.get("size") or 0)
        except (TypeError, ValueError):
            size_b = 0
        if size_b < 8 * GIB:
            continue

        raw_children = dev.get("children") or []
        parts: list[dict[str, Any]] = []
        has_windows = False
        efi_parts: list[dict[str, Any]] = []
        used_bytes = 0

        for ch in raw_children:
            if str(ch.get("type") or "") != "part":
                continue
            cname = str(ch.get("name") or "")
            cpath = str(ch.get("path") or f"/dev/{cname}")
            try:
                csize = int(ch.get("size") or 0)
            except (TypeError, ValueError):
                csize = 0
            used_bytes += csize
            kind = _classify_partition(ch)
            rec = {
                "name": cname,
                "path": cpath,
                "size_bytes": csize,
                "size_gb": round(csize / GIB, 1),
                "fstype": str(ch.get("fstype") or ""),
                "label": str(ch.get("label") or ch.get("partlabel") or ""),
                "mountpoint": str(ch.get("mountpoint") or ""),
                "kind": kind,
                "is_efi": kind == "efi",
            }
            if kind == "windows":
                has_windows = True
            if kind == "efi":
                efi_parts.append(rec)
            parts.append(rec)

        is_empty = len(parts) == 0 and not str(dev.get("fstype") or "").strip()
        gaps = parse_parted_free_bytes(parted_map.get(path, ""))
        if not gaps and is_empty:
            usable = max(0, size_b - 2 * MIB)
            gaps = [{"start_bytes": MIB, "end_bytes": _align_down(size_b - MIB, MIB), "size_bytes": usable, "size_gb": round(usable / GIB, 1)}]

        big_gaps = [g for g in gaps if g["size_bytes"] >= min_root_bytes]
        tran = str(dev.get("tran") or "").lower()
        removable = bool(dev.get("rm") in (True, 1, "1", "true")) or tran == "usb"
        disks.append(
            {
                "name": name,
                "path": path,
                "model": str(dev.get("model") or name).strip(),
                "tran": tran or "unknown",
                "removable": removable,
                "size_bytes": size_b,
                "size_gb": round(size_b / GIB, 1),
                "used_bytes": used_bytes,
                "is_empty": is_empty,
                "has_windows": has_windows,
                "partitions": parts,
                "efi_partitions": efi_parts,
                "free_gaps": gaps,
                "eligible_free_gaps": big_gaps,
                "can_free_space": bool(big_gaps),
                "can_whole_disk": size_b >= min_root_bytes,
            }
        )
    # Sort internal disks before USB; empty / free-space eligible first
    disks.sort(key=lambda d: (1 if d["removable"] else 0, 0 if d["is_empty"] else (1 if d["can_free_space"] else 2), d["name"]))
    return disks


def recommend_macos_vm(
    cpu_count: int,
    ram_gb: float,
    root_disk_gb: float,
    gpu_name: str = "",
) -> dict[str, Any]:
    """Auto-suggest macOS version and VM sizing for the new ReimsBox installation."""
    gpu_low = (gpu_name or "").lower()
    is_dgpu = any(k in gpu_low for k in ("nvidia", "geforce", "rtx", "gtx", "radeon", "rx "))
    rec_os = "tahoe" if (is_dgpu and ram_gb >= 12) else "sequoia"
    rec_cpus = max(2, min(cpu_count - 2 if cpu_count > 4 else cpu_count, max(4, cpu_count // 2)))
    if ram_gb >= 24:
        rec_ram = 16
    elif ram_gb >= 14:
        rec_ram = 10
    elif ram_gb >= 10:
        rec_ram = 8
    else:
        rec_ram = max(4, int(ram_gb) - 2)
    # Keep comfortable host headroom on smaller partitions
    max_disk = max(36, int(root_disk_gb * 0.65)) if root_disk_gb > 0 else 80
    rec_disk = min(120, max(40, min(80, max_disk)))
    return {
        "macos": rec_os,
        "cpus": rec_cpus,
        "ram_gb": rec_ram,
        "disk_gb": rec_disk,
        "max_cpus": max(2, cpu_count),
        "max_ram_gb": max(4, int(ram_gb)),
        "max_disk_gb": max(40, max_disk),
        "reason": (
            "GPU dedicada detectada — macOS Tahoe 26 e Sequoia 15 rodam com ótima fluidez."
            if is_dgpu
            else "iGPU detectada — macOS Sequoia 15 oferece a melhor resposta e menor uso térmico."
        ),
    }


def _find_best_efi(disks: list[dict[str, Any]], preferred_disk: dict[str, Any]) -> dict[str, Any] | None:
    if preferred_disk.get("efi_partitions"):
        return preferred_disk["efi_partitions"][0]
    for d in disks:
        if not d.get("removable") and d.get("efi_partitions"):
            return d["efi_partitions"][0]
    return None


def _used_partition_numbers(disk: dict[str, Any]) -> set[int]:
    used: set[int] = set()
    for p in disk.get("partitions", []):
        m = re.search(r"(\d+)$", str(p.get("name", "")))
        if m:
            used.add(int(m.group(1)))
    return used


def _next_partition_numbers(disk: dict[str, Any], count: int) -> list[int]:
    used = _used_partition_numbers(disk)
    nums: list[int] = []
    n = 1
    while len(nums) < count:
        if n not in used:
            nums.append(n)
        n += 1
    return nums


def _part_device_path(disk_path: str, part_num: int) -> str:
    if disk_path and disk_path[-1].isdigit():
        return f"{disk_path}p{part_num}"
    return f"{disk_path}{part_num}"


def validate_account_spec(account: dict[str, Any]) -> dict[str, str]:
    username = str(account.get("username") or "reims").strip().lower()
    if not re.match(r"^[a-z_][a-z0-9_-]{1,31}$", username):
        raise ValueError("Usuário inválido (use 2-32 letras minúsculas, números, _ ou -).")
    password = str(account.get("password") or "")
    password_confirm = str(account.get("password_confirm") if "password_confirm" in account else password)
    if len(password) < 4:
        raise ValueError("A senha precisa ter pelo menos 4 caracteres.")
    if password != password_confirm:
        raise ValueError("As senhas não conferem.")
    hostname = str(account.get("hostname") or "reimsbox").strip().lower()
    if not re.match(r"^[a-z0-9][a-z0-9-]{1,30}$", hostname):
        raise ValueError("Hostname inválido (use letras, números ou hífen).")
    keymap = str(account.get("keymap") or "br").strip().lower()
    if keymap not in ("br", "us", "pt"):
        keymap = "br"
    fullname = str(account.get("fullname") or "ReimsBox").strip()[:48] or "ReimsBox"
    timezone = str(account.get("timezone") or "America/Sao_Paulo").strip()
    return {
        "username": username,
        "password": password,
        "hostname": hostname,
        "keymap": keymap,
        "fullname": fullname,
        "timezone": timezone,
    }


def validate_macos_choice(choice: dict[str, Any] | None) -> dict[str, Any]:
    raw = choice or {}
    macos = str(raw.get("macos") or "later").strip().lower()
    if macos not in ("sequoia", "tahoe", "later"):
        raise ValueError("Escolha de macOS inválida.")
    vm_name = str(raw.get("vm_name") or "mac").strip()
    if not re.match(r"^[A-Za-z0-9_-]{1,32}$", vm_name):
        raise ValueError("Nome da VM inválido.")
    cpus = max(1, min(64, int(raw.get("cpus") or 4)))
    ram_gb = max(2, min(256, int(raw.get("ram_gb") or 8)))
    disk_gb = max(32, min(1000, int(raw.get("disk_gb") or 64)))
    auto_create = bool(raw.get("auto_create", macos in ("sequoia", "tahoe")))
    return {
        "macos": macos,
        "vm_name": vm_name,
        "cpus": cpus,
        "ram_gb": ram_gb,
        "disk_gb": disk_gb,
        "auto_create": auto_create and macos in ("sequoia", "tahoe"),
        "status": "pending" if (auto_create and macos in ("sequoia", "tahoe")) else "skipped",
    }


def build_install_plan(
    disks: list[dict[str, Any]],
    spec: dict[str, Any],
    is_uefi: bool = True,
) -> dict[str, Any]:
    """Validate installer choices and produce an explicit, auditable installation plan."""
    mode = str(spec.get("mode") or "").strip().lower()
    if mode not in ("free_space", "whole_disk", "manual"):
        raise ValueError("Modo de instalação inválido (use free_space, whole_disk ou manual).")

    account = validate_account_spec(spec.get("account") or {})
    macos = validate_macos_choice(spec.get("macos_choice"))
    actions: list[str] = []
    warnings: list[str] = []
    plan_disk: dict[str, Any] = {"mode": mode}

    disk_by_path = {d["path"]: d for d in disks}

    if mode == "free_space":
        disk_path = str(spec.get("disk_path") or "").strip()
        disk = disk_by_path.get(disk_path)
        if not disk:
            raise ValueError("Selecione um disco válido com espaço livre não alocado.")
        gaps = disk.get("eligible_free_gaps") or []
        if not gaps:
            raise ValueError(f"O disco {disk['name']} não tem espaço livre >= 30 GB.")
        req_start = spec.get("gap_start_bytes")
        gap = None
        if req_start is not None:
            for g in gaps:
                if int(g["start_bytes"]) == int(req_start):
                    gap = g
                    break
        gap = gap or gaps[0]
        # Respect optional partition size cap (default: whole gap, min 30 GiB)
        req_gb = spec.get("root_size_gb")
        end_b = int(gap["end_bytes"])
        if req_gb is not None:
            wanted_b = int(float(req_gb) * GIB)
            if wanted_b < MIN_ROOT_BYTES:
                raise ValueError("A partição do ReimsBox precisa ter pelo menos 30 GB.")
            if wanted_b < int(gap["size_bytes"]):
                end_b = _align_down(int(gap["start_bytes"]) + wanted_b, MIB)
        final_bytes = end_b - int(gap["start_bytes"])
        existing_partitions = sorted(str(p.get("path") or "") for p in disk.get("partitions", []) if p.get("path"))
        existing_set = set(existing_partitions)

        efi_part: str | None = None
        efi_part_num: int | None = None
        root_part_num: int
        create_efi = False
        if is_uefi:
            existing_efi = _find_best_efi(disks, disk)
            if existing_efi:
                efi_part = existing_efi["path"]
                root_part_num = _next_partition_numbers(disk, 1)[0]
                root_part = _part_device_path(disk["path"], root_part_num)
                actions.append(f"Reutilizar partição EFI existente {efi_part} (/boot/efi) SEM formatar")
            else:
                # Carve 512 MiB EFI inside the free gap if none exists, skipping ALL used numbers
                if final_bytes < MIN_ROOT_BYTES + EFI_SIZE_BYTES:
                    raise ValueError("Espaço insuficiente para criar EFI (512 MB) + raiz (>= 30 GB).")
                efi_part_num, root_part_num = _next_partition_numbers(disk, 2)
                efi_end = int(gap["start_bytes"]) + EFI_SIZE_BYTES
                efi_part = _part_device_path(disk["path"], efi_part_num)
                root_part = _part_device_path(disk["path"], root_part_num)
                create_efi = True
                actions.append(f"Criar nova partição EFI FAT32 de 512 MB em {efi_part}")
                gap_root_start = efi_end
                final_bytes = end_b - gap_root_start
            if not create_efi:
                gap_root_start = int(gap["start_bytes"])
        else:
            root_part_num = _next_partition_numbers(disk, 1)[0]
            root_part = _part_device_path(disk["path"], root_part_num)
            gap_root_start = int(gap["start_bytes"])

        if root_part in existing_set:
            raise ValueError(f"Colisão detectada: partição raiz '{root_part}' já existe em {disk['path']}.")
        if create_efi and efi_part in existing_set:
            raise ValueError(f"Colisão detectada: partição EFI '{efi_part}' já existe em {disk['path']}.")

        if disk.get("has_windows"):
            warnings.append("Windows detectado neste disco — nenhuma partição existente será apagada ou formatada.")
        actions.append(f"Criar partição ext4 de {final_bytes / GIB:.1f} GB no espaço livre de {disk['path']} ({root_part})")
        actions.append("Instalar GRUB + os-prober e configurar rEFInd preservando outros sistemas")
        plan_disk.update(
            {
                "disk_path": disk["path"],
                "create_gpt": bool(disk.get("is_empty")),
                "existing_partitions": existing_partitions,
                "root_part": root_part,
                "root_part_num": root_part_num,
                "root_start_bytes": gap_root_start,
                "root_end_bytes": end_b,
                "root_size_gb": round(final_bytes / GIB, 1),
                "format_root": True,
                "efi_part": efi_part,
                "efi_part_num": efi_part_num,
                "efi_start_bytes": int(gap["start_bytes"]) if create_efi else None,
                "efi_end_bytes": int(gap["start_bytes"]) + EFI_SIZE_BYTES if create_efi else None,
                "create_efi": create_efi,
                "format_efi": create_efi,
                "part_num": efi_part_num if create_efi else root_part_num,
                "has_windows": bool(disk.get("has_windows")),
            }
        )

    elif mode == "whole_disk":
        disk_path = str(spec.get("disk_path") or "").strip()
        disk = disk_by_path.get(disk_path)
        if not disk:
            raise ValueError("Selecione um disco válido.")
        if not disk.get("can_whole_disk"):
            raise ValueError(f"O disco {disk['name']} é menor que 30 GB.")
        if not disk.get("is_empty"):
            confirm_wipe = bool(spec.get("confirm_wipe", False))
            confirm_name = str(spec.get("confirm_disk_name") or "").strip()
            if not confirm_wipe or confirm_name != disk["name"]:
                raise ValueError(
                    f"O disco {disk['name']} já possui partições. Confirme marcando a caixa e digitando '{disk['name']}'."
                )
            warnings.append(f"ATENÇÃO: TODOS os dados em {disk['path']} ({disk['model']}) serão APAGADOS!")
        efi_part = _part_device_path(disk["path"], 1) if is_uefi else None
        root_part = _part_device_path(disk["path"], 2 if is_uefi else 1)
        actions.append(f"Criar tabela de partições GPT limpa em {disk['path']}")
        if is_uefi:
            actions.append(f"Criar partição EFI FAT32 de 512 MB ({efi_part})")
        actions.append(f"Criar partição ext4 ocupando o restante do disco ({root_part}, ~{disk['size_gb'] - (0.5 if is_uefi else 0):.1f} GB)")
        plan_disk.update(
            {
                "disk_path": disk["path"],
                "wipe_disk": True,
                "efi_part": efi_part,
                "root_part": root_part,
                "root_size_gb": round(max(0.0, disk["size_gb"] - (0.5 if is_uefi else 0.0)), 1),
                "format_efi": bool(is_uefi),
                "format_root": True,
                "create_efi": bool(is_uefi),
            }
        )

    else:  # manual
        root_part = str(spec.get("root_part") or "").strip()
        efi_part = str(spec.get("efi_part") or "").strip() or None
        format_root = bool(spec.get("format_root", True))
        format_efi = bool(spec.get("format_efi", False))
        if not root_part or not re.match(r"^/dev/[A-Za-z0-9/_-]+$", root_part):
            raise ValueError("Selecione uma partição raiz (/) válida.")
        if is_uefi and not efi_part:
            raise ValueError("Em modo UEFI, selecione a partição EFI (/boot/efi).")
        if efi_part and not re.match(r"^/dev/[A-Za-z0-9/_-]+$", efi_part):
            raise ValueError("Selecione uma partição EFI (/boot/efi) válida.")
        if efi_part and efi_part == root_part:
            raise ValueError("A partição raiz (/) e a EFI (/boot/efi) devem ser diferentes.")
        root_size_gb = 0.0
        protected_mounts = {"/", "/run/live/medium", "/cdrom", "/lib/live/mount/medium"}
        for d in disks:
            for p in d.get("partitions", []):
                mp = str(p.get("mountpoint") or "").strip()
                if p["path"] == root_part:
                    if format_root and mp in protected_mounts:
                        raise ValueError(f"A partição {root_part} está montada em {mp} e não pode ser formatada.")
                    root_size_gb = float(p["size_gb"])
                    if p["size_bytes"] < MIN_ROOT_BYTES:
                        raise ValueError(f"A partição {root_part} ({p['size_gb']} GB) é menor que 30 GB.")
                if efi_part and p["path"] == efi_part:
                    if format_efi and mp in protected_mounts:
                        raise ValueError(f"A partição EFI {efi_part} está montada em {mp} e não pode ser formatada.")
                    if format_efi and d.get("has_windows"):
                        warnings.append(f"PERIGO: formatar {efi_part} pode apagar o gerenciador de boot do Windows!")
        actions.append(f"{'Formatar em ext4 e usar' if format_root else 'Usar sem formatar'} {root_part} como /")
        if efi_part:
            actions.append(f"{'Formatar em FAT32 e montar' if format_efi else 'Reutilizar SEM formatar'} {efi_part} em /boot/efi")
        plan_disk.update(
            {
                "root_part": root_part,
                "root_size_gb": root_size_gb,
                "format_root": format_root,
                "efi_part": efi_part,
                "format_efi": format_efi,
                "create_efi": False,
            }
        )

    if macos["auto_create"]:
        actions.append(
            f"Agendar preparação automática da VM '{macos['vm_name']}' ({macos['macos'].title()}, "
            f"{macos['cpus']} CPUs, {macos['ram_gb']} GB RAM, disco {macos['disk_gb']} GB) no primeiro boot"
        )
    else:
        actions.append("Configuração da VM macOS será feita depois pelo painel ReimsBox")

    return {
        "ok": True,
        "is_uefi": is_uefi,
        "disk": plan_disk,
        "account": {k: v for k, v in account.items() if k != "password"},
        "account_secret": account,
        "macos_choice": macos,
        "actions": actions,
        "warnings": warnings,
    }
