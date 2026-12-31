#!/usr/bin/env python3
"""VM management, vm.toml parsing/editing, snapshots, onboarding & RAM safety (#11)."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

_GPU_CACHE: dict[str, str] = {"name": ""}
_DIR_SIZE_CACHE: dict[str, tuple[float, str]] = {}

# Reserve 3 GiB (3072 MiB) for Debian host + Sway + udmabuf/Vulkan overhead (#11)
SAFE_HOST_RESERVE_MIB = 3072
CRITICAL_HOST_RESERVE_MIB = 2048


def evaluate_ram_safety(vm_ram_gb: float | int, host_total_mib: int) -> dict[str, Any]:
    """Evaluate OOM Killer risk when assigning vm_ram_gb on a host with host_total_mib (#11)."""
    vm_mib = max(0, int(round(float(vm_ram_gb) * 1024)))
    total_mib = max(0, int(host_total_mib))
    if total_mib <= 0:
        return {
            "level": "ok",
            "vm_mib": vm_mib,
            "host_total_mib": 0,
            "remaining_mib": 0,
            "safe_max_gb": 0,
            "message": "",
        }

    remaining_mib = total_mib - vm_mib
    safe_max_gb = max(2, (total_mib - SAFE_HOST_RESERVE_MIB) // 1024)
    rem_gb_str = f"{max(0.0, remaining_mib / 1024.0):.1f}"
    tot_gb_str = f"{total_mib / 1024.0:.1f}"

    if remaining_mib < CRITICAL_HOST_RESERVE_MIB:
        return {
            "level": "danger",
            "vm_mib": vm_mib,
            "host_total_mib": total_mib,
            "remaining_mib": remaining_mib,
            "safe_max_gb": safe_max_gb,
            "message": (
                f"Risco alto de OOM Killer: {int(vm_ram_gb)} GB na VM deixa apenas {rem_gb_str} GB "
                f"de {tot_gb_str} GB para Debian + Vulkan/udmabuf. Recomendado até {safe_max_gb} GB."
            ),
        }
    if remaining_mib < SAFE_HOST_RESERVE_MIB:
        return {
            "level": "warn",
            "vm_mib": vm_mib,
            "host_total_mib": total_mib,
            "remaining_mib": remaining_mib,
            "safe_max_gb": safe_max_gb,
            "message": (
                f"Atenção de RAM: {int(vm_ram_gb)} GB na VM deixa {rem_gb_str} GB livres no host "
                f"(abaixo da reserva ideal de 3 GB). Recomendado até {safe_max_gb} GB (zram ativo ajuda em picos)."
            ),
        }
    return {
        "level": "ok",
        "vm_mib": vm_mib,
        "host_total_mib": total_mib,
        "remaining_mib": remaining_mib,
        "safe_max_gb": safe_max_gb,
        "message": "",
    }


def get_gpu_name(run_quick_fn: Callable[..., str]) -> str:
    if _GPU_CACHE["name"]:
        return _GPU_CACHE["name"]
    out = run_quick_fn(["vulkaninfo", "--summary"], timeout=5)
    for line in out.splitlines():
        if "deviceName" in line and "llvmpipe" not in line.lower():
            _GPU_CACHE["name"] = line.split("=", 1)[-1].strip()
            return _GPU_CACHE["name"]
    out = run_quick_fn(["lspci"], timeout=4)
    for line in out.splitlines():
        if any(tag in line for tag in ("VGA compatible controller", "Display controller")):
            _GPU_CACHE["name"] = line.split(":", 2)[-1].strip()
            return _GPU_CACHE["name"]
    return "GPU não detectada"


def get_hw_recommendation(ram_info: dict[str, Any], gpu_name: str) -> dict[str, Any]:
    threads = os.cpu_count() or 4
    total_gb = float(ram_info.get("total_gb", 8) or 8)
    total_mib = int(ram_info.get("total_mib") or round(total_gb * 1024))
    gpu_low = gpu_name.lower()
    rec_cpus = max(2, min(threads - 2 if threads > 4 else threads, max(4, threads // 2)))
    rec_ram = max(4, min(int(total_gb * 0.65), max(4, int(total_gb) - 3))) if total_gb >= 6 else 4
    safe_max_gb = max(2, (total_mib - SAFE_HOST_RESERVE_MIB) // 1024) if total_mib > 0 else rec_ram
    if any(k in gpu_low for k in ("nvidia", "geforce", "rtx", "gtx", "radeon", "rx ")):
        os_note = "GPU dedicada detectada — Sequoia e Tahoe funcionam muito bem!"
    else:
        os_note = "iGPU detectada — macOS Sequoia (15) entrega a melhor fluidez."
    return {"cpus": rec_cpus, "ram_gb": rec_ram, "safe_max_ram_gb": safe_max_gb, "os_note": os_note}


def _find_value(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for k in keys:
        if k in data:
            return data[k]
    for v in data.values():
        if isinstance(v, dict):
            found = _find_value(v, keys)
            if found is not None:
                return found
    return None


def _dir_size_gb(path: Path) -> str:
    now = time.time()
    key = str(path)
    cached = _DIR_SIZE_CACHE.get(key)
    if cached and (now - cached[0]) < 30.0:
        return cached[1]
    total = 0
    try:
        for item in path.rglob("*"):
            if item.is_file():
                try:
                    total += item.stat().st_size
                except OSError:
                    pass
    except OSError:
        return "N/D"
    res = f"{total / (1024**3):.1f} GB"
    _DIR_SIZE_CACHE[key] = (now, res)
    return res


def list_vms_structured(vm_list_text: str, vms_dir: Path) -> list[dict[str, Any]]:
    vms: list[dict[str, Any]] = []
    if not vms_dir.exists():
        return vms

    lower_lines = vm_list_text.lower().splitlines()
    for entry in sorted(vms_dir.iterdir()):
        if not entry.is_dir():
            continue
        name = entry.name
        cfg_path = entry / "vm.toml"
        cpus = None
        memory = None
        resolution = None
        borderless = False
        os_label = "macOS VM"

        if cfg_path.exists() and tomllib is not None:
            try:
                parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
                cpus = _find_value(parsed, ("cpus", "vcpus", "cores"))
                mem_val = _find_value(parsed, ("memory_mib", "ram_mib", "memory_mb", "memory", "ram"))
                if mem_val is not None:
                    if isinstance(mem_val, (int, float)):
                        memory = f"{mem_val / 1024:.0f} GB" if mem_val >= 256 else f"{mem_val} GB"
                    else:
                        memory = str(mem_val)
                resolution = _find_value(parsed, ("resolution",))
                borderless = bool(_find_value(parsed, ("borderless",)) or False)
                profile = _find_value(parsed, ("profile", "macos", "arch"))
                parts = [str(p) for p in (profile, resolution) if p]
                if parts:
                    os_label = " · ".join(parts)
            except Exception:
                pass

        running = any(
            name.lower() in line and ("running" in line or "rodando" in line or "active" in line)
            for line in lower_lines
        )

        vms.append(
            {
                "name": name,
                "os_label": os_label,
                "cpus": cpus,
                "memory": memory,
                "resolution": resolution,
                "borderless": borderless,
                "disk_used": _dir_size_gb(entry),
                "running": running,
            }
        )
    return vms


def update_vm_toml(
    vm: str,
    cpus: int,
    ram_gb: int,
    vms_dir: Path,
    resolution: str = "",
    borderless: bool | None = None,
) -> tuple[bool, str]:
    cfg_path = vms_dir / vm / "vm.toml"
    if not cfg_path.exists():
        return False, f"Arquivo não encontrado: {cfg_path}"

    raw = cfg_path.read_text(encoding="utf-8")
    updated = raw
    changed = False

    cpu_pat = re.compile(r"^(\s*(?:cpus|vcpus|cores)\s*=\s*)\d+", re.MULTILINE)
    if cpu_pat.search(updated):
        updated = cpu_pat.sub(lambda m: f"{m.group(1)}{cpus}", updated, count=1)
        changed = True

    mem_str_pat = re.compile(r'^(\s*(?:memory|ram)\s*=\s*)"([^"]*)"', re.MULTILINE)
    mem_int_pat = re.compile(r"^(\s*(?:memory_mib|ram_mib|memory_mb|memory|ram)\s*=\s*)(\d+)\s*$", re.MULTILINE)
    if mem_int_pat.search(updated):
        def _repl(m: re.Match[str]) -> str:
            key = m.group(1)
            old_num = int(m.group(2))
            kl = key.lower()
            new_val = ram_gb * 1024 if ("mib" in kl or "mb" in kl or old_num >= 256) else ram_gb
            return f"{key}{new_val}"

        updated = mem_int_pat.sub(_repl, updated, count=1)
        changed = True
    elif mem_str_pat.search(updated):
        updated = mem_str_pat.sub(lambda m: f'{m.group(1)}"{ram_gb}G"', updated, count=1)
        changed = True

    if resolution and re.match(r"^\d{3,5}x\d{3,5}$", resolution):
        res_pat = re.compile(r'^(\s*resolution\s*=\s*)"([^"]*)"', re.MULTILINE)
        if res_pat.search(updated):
            updated = res_pat.sub(lambda m: f'{m.group(1)}"{resolution}"', updated, count=1)
            changed = True

    if borderless is not None:
        bl_val = "true" if borderless else "false"
        bl_pat = re.compile(r"^(\s*borderless\s*=\s*)(?:true|false)", re.MULTILINE)
        if bl_pat.search(updated):
            updated = bl_pat.sub(lambda m: f"{m.group(1)}{bl_val}", updated, count=1)
            changed = True

    if not changed:
        return (
            False,
            f"Não reconheci as chaves de CPU/RAM em {cfg_path}. Edite via 'reims-ctl' (tecla e).",
        )

    backup_path = cfg_path.with_suffix(".toml.bak")
    shutil.copy2(cfg_path, backup_path)
    cfg_path.write_text(updated, encoding="utf-8")
    return True, "Atualizado com sucesso"


def list_snapshots(vm: str, vms_dir: Path, run_quick_fn: Callable[..., str]) -> list[dict[str, str]]:
    disk = vms_dir / vm / "disk.qcow2"
    if not disk.exists():
        return []
    out = run_quick_fn(["qemu-img", "snapshot", "-l", str(disk)], timeout=8)
    snaps: list[dict[str, str]] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0].isdigit():
            snaps.append({"id": parts[0], "tag": parts[1], "size": parts[2] + (f" {parts[3]}" if parts[3].endswith("B") else "")})
    return snaps


def get_macos_onboarding(
    choice_file: Path,
    state_file: Path,
    vms_dir: Path,
    path_env: str,
    which_fn: Callable[..., str | None] = shutil.which,
) -> dict[str, Any]:
    if not choice_file.is_file():
        return {"present": False}
    try:
        choice = json.loads(choice_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"present": False}
    if not isinstance(choice, dict):
        return {"present": False}
    macos = str(choice.get("macos") or "").strip().lower()
    if macos not in ("sequoia", "tahoe"):
        return {"present": False}
    vm_name = str(choice.get("vm_name") or "mac").strip() or "mac"
    local_state: dict[str, Any] = {}
    if state_file.is_file():
        try:
            loaded = json.loads(state_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                local_state = loaded
        except (OSError, ValueError):
            local_state = {}
    vm_dir = vms_dir / vm_name
    vm_exists = (vm_dir / "vm.toml").is_file()
    disk_file = vm_dir / "disk.qcow2"
    disk_bytes = disk_file.stat().st_size if disk_file.is_file() else 0
    dismissed = bool(local_state.get("dismissed", False))
    status = "dismissed" if dismissed else str(local_state.get("status") or ("created" if vm_exists else choice.get("status") or "pending"))
    if not dismissed and vm_exists and status in ("pending", "creating"):
        status = "created"
    return {
        "present": True,
        "macos": macos,
        "vm_name": vm_name,
        "cpus": int(choice.get("cpus") or 4),
        "ram_gb": int(choice.get("ram_gb") or 8),
        "disk_gb": int(choice.get("disk_gb") or 64),
        "auto_create": bool(choice.get("auto_create", False)),
        "status": status,
        "dismissed": dismissed,
        "vm_exists": vm_exists,
        "disk_used_gb": round(disk_bytes / (1024**3), 2),
        "reims_available": bool(which_fn("reims-ctl", path=path_env)),
    }


def save_macos_onboarding_state(cfg_dir: Path, state_file: Path, updates: dict[str, Any]) -> None:
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cur: dict[str, Any] = {}
    if state_file.is_file():
        try:
            loaded = json.loads(state_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cur = loaded
        except (OSError, ValueError):
            cur = {}
    cur.update(updates)
    state_file.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
