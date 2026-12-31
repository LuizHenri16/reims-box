#!/usr/bin/env python3
"""Host system info, terminal, battery/thermal, Apps catalog (#12/#13) & updates/rollback."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.error import URLError
from urllib.request import Request, urlopen

_TEMPS_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_UPDATE_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_UPDATE_LOCK = threading.Lock()
_REIMS_ENGINE_CACHE: dict[str, Any] = {"ts": 0.0, "remote": None}
_REIMS_ENGINE_LOCK = threading.Lock()


def exec_terminal_command(
    cmd: str,
    home: Path,
    env: dict[str, str],
    term_state: dict[str, Any],
    term_lock: threading.Lock,
    timeout: int = 30,
) -> dict[str, Any]:
    raw = (cmd or "").strip()
    if not raw:
        return {"ok": False, "error": "Comando vazio."}
    if len(raw) > 2000:
        return {"ok": False, "error": "Comando muito longo (máx. 2000 chars)."}

    with term_lock:
        cwd = Path(term_state["cwd"])
        if not cwd.is_dir():
            cwd = home
            term_state["cwd"] = str(cwd)

    if raw == "clear":
        return {
            "ok": True,
            "cmd": raw,
            "cwd": str(cwd),
            "output": "",
            "clear": True,
            "exit_code": 0,
            "duration_ms": 0,
        }

    cd_match = re.match(r"^cd(?:\s+(.+))?$", raw)
    if cd_match and not any(op in raw for op in ("&&", "||", ";", "|")):
        target_s = (cd_match.group(1) or "~").strip().strip("\"'")
        target = Path(os.path.expanduser(target_s))
        if not target.is_absolute():
            target = (cwd / target).resolve()
        else:
            target = target.resolve()
        if target.is_dir():
            with term_lock:
                term_state["cwd"] = str(target)
                term_state["history"] = (term_state["history"] + [raw])[-30:]
            return {
                "ok": True,
                "cmd": raw,
                "cwd": str(target),
                "output": "",
                "exit_code": 0,
                "duration_ms": 1,
            }
        return {
            "ok": True,
            "cmd": raw,
            "cwd": str(cwd),
            "output": f"cd: {target_s}: Diretório não encontrado",
            "exit_code": 1,
            "duration_ms": 1,
        }

    t_env = env.copy()
    t_env["TERM"] = "xterm-256color"
    t_env["PAGER"] = "cat"
    t_env["SYSTEMD_PAGER"] = "cat"
    t_env["GIT_PAGER"] = "cat"
    run_cmd_str = raw
    if re.match(r"^sudo\s+", raw) and not re.match(r"^sudo\s+-[nS]", raw):
        run_cmd_str = re.sub(r"^sudo\s+", "sudo -n ", raw, count=1)

    t0 = time.monotonic()
    try:
        res = subprocess.run(
            ["bash", "-lc", run_cmd_str],
            cwd=str(cwd),
            env=t_env,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        output = (res.stdout or "") + (res.stderr or "")
        rc = res.returncode
    except subprocess.TimeoutExpired:
        output = f"(tempo esgotado após {timeout}s)"
        rc = 124
    except OSError as exc:
        output = str(exc)
        rc = 127

    dur_ms = int(round((time.monotonic() - t0) * 1000))
    if len(output) > 32768:
        output = output[:32768] + "\n... (saída truncada em 32 KB)"
    if rc == 1 and "a password is required" in output.lower():
        output += "\nDica: sudo exige senha sem TTY; use SSH/console local ou configure NOPASSWD para o comando."

    with term_lock:
        term_state["history"] = (term_state["history"] + [raw])[-30:]
        cur_cwd = term_state["cwd"]

    return {
        "ok": True,
        "cmd": raw,
        "cwd": cur_cwd,
        "output": output.rstrip("\n"),
        "exit_code": rc,
        "duration_ms": dur_ms,
    }


def get_ram_info() -> dict[str, Any]:
    try:
        info: dict[str, int] = {}
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2:
                    info[parts[0].rstrip(":")] = int(parts[1])
        total_kib = info.get("MemTotal", 0)
        avail_kib = info.get("MemAvailable", 0)
        total_mib = total_kib // 1024
        total = total_kib / (1024 * 1024)
        avail = avail_kib / (1024 * 1024)
        used = max(0.0, total - avail)
        pct = int(round((used / total) * 100)) if total > 0 else 0
        return {
            "total_mib": total_mib,
            "total_gb": round(total, 1),
            "used_gb": round(used, 1),
            "free_gb": round(avail, 1),
            "pct": pct,
        }
    except OSError:
        return {"total_mib": 0, "total_gb": 0, "used_gb": 0, "free_gb": 0, "pct": 0}


def get_disk_info(home: Path) -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(home)
        total = usage.total / (1024**3)
        used = usage.used / (1024**3)
        free = usage.free / (1024**3)
        pct = int(round((used / total) * 100)) if total > 0 else 0
        return {
            "total_gb": round(total, 1),
            "used_gb": round(used, 1),
            "free_gb": round(free, 1),
            "pct": pct,
        }
    except OSError:
        return {"total_gb": 0, "used_gb": 0, "free_gb": 0, "pct": 0}


def build_apps_catalog(
    host_hdr: str,
    bat_present: bool,
    host_ip: str = "",
    forwards_map: dict[str, bool] | None = None,
) -> list[dict[str, Any]]:
    fw = forwards_map or {}
    eff_ip = host_ip or host_hdr.split(":", 1)[0] or "IP_DO_HOST"
    df_on = bool(fw.get("deskflow", False))
    ls_on = bool(fw.get("localsend", False))
    return [
        {
            "id": "reimsbox-quick-control",
            "kind": "native",
            "name": "ReimsBox Quick Control / Áudio",
            "version": "1.0.0",
            "platform": "macOS 13+",
            "badge": "Desktop & Notebook",
            "available_for_host": True,
            "desc": (
                "Controle rápido nativo na barra de menus do macOS (Swift + SF Symbols): volume PipeWire (0–150%), "
                "mudo, troca de saída de áudio, presets de EQ 5 bandas em tempo real (zero corte), brilho e perfil térmico."
            ),
            "install_cmd": f"curl -fsSL http://{host_hdr}/api/apps/quickcontrol/install.sh | bash",
            "download_url": "/api/apps/quickcontrol/install.sh",
        },
        {
            "id": "reimsbox-battery",
            "kind": "native",
            "name": "ReimsBox Battery",
            "version": "1.2.0",
            "platform": "macOS 13+",
            "badge": "Notebook" if bat_present else "Oculta em desktop",
            "available_for_host": bat_present,
            "desc": (
                "Indicador nativo na barra de menus do macOS (Swift + SF Symbols) com %, consumo instantâneo (W), "
                "saúde, limite de carga (80/85/100%), perfil térmico e slider de brilho físico do notebook."
            ),
            "install_cmd": f"curl -fsSL http://{host_hdr}/api/apps/battery/install.sh | bash",
            "download_url": "/api/apps/battery/install.sh",
        },
        {
            "id": "deskflow-guide",
            "kind": "guide",
            "name": "Deskflow (Controle Universal)",
            "version": "Guia + 1 clique",
            "platform": "macOS · Windows · Linux",
            "badge": "Porta 24800 ativa" if df_on else "Liberar porta 24800",
            "available_for_host": True,
            "forward_preset": "deskflow",
            "forward_enabled": df_on,
            "connect_addr": f"{eff_ip}:24800",
            "external_url": "https://deskflow.org",
            "desc": (
                "Use um único teclado e mouse entre vários Macs/PCs na rede (substituto aberto do Controle Universal). "
                "Dica: dê nomes diferentes a cada Mac em Ajustes → Geral → Compartilhamento."
            ),
            "steps": [
                "Instale o Deskflow nos dois computadores (site oficial ou Homebrew abaixo).",
                f"Libere a porta 24800 da VM com 1 clique aqui no card e conecte usando {eff_ip}:24800.",
                "Em Ajustes → Geral → Compartilhamento, garanta que cada Mac tenha um Nome Local único.",
            ],
            "install_cmd": "brew install --cask deskflow",
            "download_url": "https://deskflow.org",
        },
        {
            "id": "localsend-guide",
            "kind": "guide",
            "name": "LocalSend (AirDrop na LAN)",
            "version": "Guia + 1 clique",
            "platform": "macOS · iOS · Android · PC",
            "badge": "Porta 53317 ativa" if ls_on else "Liberar porta 53317",
            "available_for_host": True,
            "forward_preset": "localsend",
            "forward_enabled": ls_on,
            "connect_addr": f"{eff_ip}:53317",
            "external_url": "https://localsend.org",
            "desc": (
                "Envie fotos, vídeos e pastas na velocidade máxima do Wi-Fi local entre sua VM macOS, iPhone, "
                "Android, Windows e outros Macs — funciona sem cabo e sem depender do AirDrop."
            ),
            "steps": [
                "Instale o LocalSend no macOS e no celular/outro computador.",
                "Ative o encaminhamento da porta 53317 (TCP/UDP) com 1 clique abaixo (com a VM desligada) ou use Wireless ativo.",
                f"Se o dispositivo não aparecer automaticamente, adicione o IP {eff_ip} (porta 53317) em Favoritos no LocalSend.",
            ],
            "install_cmd": "brew install --cask localsend",
            "download_url": "https://localsend.org",
        },
        {
            "id": "reimsbox-deskflow-bridge",
            "kind": "native",
            "name": "ReimsBox Deskflow Bridge (SSH)",
            "version": "1.0.0",
            "platform": "macOS 13+",
            "badge": "Alternativa SSH",
            "available_for_host": True,
            "desc": (
                "Túnel reverso SSH opcional para expor a porta 24800 sem desligar a VM. "
                "Para uso permanente sem SSH, prefira o botão 'Liberar porta 24800' no card do Deskflow acima."
            ),
            "install_cmd": f"curl -fsSL http://{host_hdr}/api/apps/deskflow/install.sh | bash",
            "download_url": "/api/apps/deskflow/install.sh",
        },
    ]


def get_setup_state(
    setup_state_file: Path,
    setup_stages_dir: Path,
    firstboot_done_marker: Path,
    firstboot_failed_marker: Path,
    firstboot_log_file: Path,
    legacy_done_marker: Path | None = None,
    legacy_log_file: Path | None = None,
) -> dict[str, Any]:
    known_stages = [
        ("00-network", "Conectividade de rede"),
        ("01-install", "Sistema base, kernel 7.3+, GPU e reims-ctl"),
        ("02-setup-all", "Áudio, monitor/Hz, Wi-Fi (NM), rEFInd e Plymouth"),
    ]
    raw_state: dict[str, Any] = {}
    if setup_state_file.is_file():
        try:
            loaded = json.loads(setup_state_file.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(loaded, dict):
                raw_state = loaded
        except (OSError, ValueError):
            pass

    done_flag = firstboot_done_marker.is_file() or bool(legacy_done_marker and legacy_done_marker.is_file())
    failed_reason = ""
    if firstboot_failed_marker.is_file():
        try:
            failed_reason = firstboot_failed_marker.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            failed_reason = "failed"

    stage_map: dict[str, dict[str, Any]] = {}
    for s in raw_state.get("stages", []) if isinstance(raw_state.get("stages"), list) else []:
        if isinstance(s, dict) and s.get("key"):
            stage_map[str(s["key"])] = s

    stages: list[dict[str, Any]] = []
    for key, label in known_stages:
        item = dict(stage_map.get(key, {}))
        status = str(item.get("status") or "")
        if not status:
            if (setup_stages_dir / f"{key}.done").is_file() or done_flag:
                status = "ok"
            elif raw_state.get("failed_stage") == key:
                status = "failed"
            else:
                status = "pending"
        stages.append(
            {
                "key": key,
                "label": str(item.get("label") or label),
                "status": status,
                "seconds": item.get("seconds"),
                "exit_code": item.get("exit_code"),
            }
        )

    overall = str(raw_state.get("status") or "")
    if not overall:
        if done_flag:
            overall = "done"
        elif failed_reason:
            overall = "failed"
        else:
            overall = "manual"

    eff_log = firstboot_log_file
    if not eff_log.is_file() and legacy_log_file and legacy_log_file.is_file():
        eff_log = legacy_log_file

    log_tail = ""
    if eff_log.is_file():
        try:
            lines = eff_log.read_text(encoding="utf-8", errors="replace").splitlines()
            log_tail = "\n".join(lines[-25:])
        except OSError:
            pass

    return {
        "status": overall,
        "phase": raw_state.get("phase") or ("online-done" if done_flag else "unknown"),
        "failed_stage": raw_state.get("failed_stage") or (failed_reason or None),
        "updated_at": raw_state.get("updated_at"),
        "log_path": str(eff_log),
        "log_tail": log_tail,
        "stages": stages,
    }


def get_host_health(run_dir: Path, run_quick_fn: Callable[..., str]) -> list[dict[str, Any]]:
    rel = platform.release()
    m = re.match(r"^(\d+)\.(\d+)", rel)
    k_ok = bool(m and (int(m.group(1)), int(m.group(2))) >= (7, 2))
    kvm_ok = Path("/dev/kvm").exists()
    udma_ok = Path("/dev/udmabuf").exists()
    vk_ok = bool(list(Path("/usr/share/vulkan/icd.d").glob("*.json"))) if Path("/usr/share/vulkan/icd.d").exists() else False
    pw_ok = (run_dir / "pipewire-0").exists() or (run_dir / "pulse" / "native").exists()
    zram_ok = False
    try:
        zram_ok = "zram" in Path("/proc/swaps").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        pass
    nm_ok = run_quick_fn(["systemctl", "is-active", "NetworkManager"], timeout=3).strip() == "active"
    return [
        {"label": f"Kernel {rel.split('-')[0]}", "ok": k_ok},
        {"label": "KVM", "ok": kvm_ok},
        {"label": "udmabuf", "ok": udma_ok},
        {"label": "Vulkan", "ok": vk_ok},
        {"label": "PipeWire", "ok": pw_ok},
        {"label": "zram", "ok": zram_ok},
        {"label": "NM", "ok": nm_ok},
    ]


def get_load_avg() -> str:
    try:
        one, five, fifteen = os.getloadavg()
        return f"{one:.2f} / {five:.2f} / {fifteen:.2f}"
    except OSError:
        return "N/D"


def get_host_model() -> str:
    dmi = Path("/sys/class/dmi/id")
    bad = {"to be filled by o.e.m.", "default string", "system product name", "system manufacturer", "none", "unknown"}
    parts: list[str] = []
    for fname in ("sys_vendor", "product_name"):
        p = dmi / fname
        if not p.is_file():
            continue
        try:
            val = p.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            continue
        if val and val.lower() not in bad and val not in parts:
            parts.append(val)
    return " ".join(parts)


def get_battery_info(ps_dir: Path) -> dict[str, Any]:
    if not ps_dir.exists():
        return {"present": False}

    ac_online = False
    for ac in list(ps_dir.glob("AC*")) + list(ps_dir.glob("ADP*")):
        online_f = ac / "online"
        if online_f.exists():
            try:
                if online_f.read_text(encoding="utf-8").strip() == "1":
                    ac_online = True
            except OSError:
                pass

    bats = sorted(ps_dir.glob("BAT*"))
    if not bats:
        return {"present": False}

    bat = bats[0]

    def _read_str(name: str) -> str:
        f = bat / name
        if f.exists():
            try:
                return f.read_text(encoding="utf-8").strip()
            except OSError:
                pass
        return ""

    def _read_int(name: str) -> int | None:
        s = _read_str(name)
        try:
            return int(s) if s else None
        except ValueError:
            return None

    pct = _read_int("capacity")
    if pct is None:
        return {"present": False}

    full = _read_int("energy_full") or _read_int("charge_full")
    design = _read_int("energy_full_design") or _read_int("charge_full_design")
    health_pct = min(100, int(round((full / design) * 100))) if full and design else None
    charge_limit = _read_int("charge_control_end_threshold")
    cycles = _read_int("cycle_count")

    power_watts: float | None = None
    p_now = _read_int("power_now")
    if p_now is not None:
        w = abs(p_now) / 1_000_000.0
        if 0.0 <= w <= 300.0:
            power_watts = round(w, 1)
    else:
        v_now = _read_int("voltage_now")
        c_now = _read_int("current_now")
        if v_now is not None and c_now is not None:
            w = (abs(v_now) / 1_000_000.0) * (abs(c_now) / 1_000_000.0)
            if 0.0 <= w <= 300.0:
                power_watts = round(w, 1)

    return {
        "present": True,
        "name": bat.name,
        "pct": pct,
        "status": _read_str("status"),
        "ac_online": ac_online,
        "health_pct": health_pct,
        "charge_limit": charge_limit,
        "cycles": cycles,
        "power_watts": power_watts,
    }


def sync_cpu_epp_for_profile(profile: str, cpu_policy_dir: Path) -> str | None:
    epp_map = {
        "quiet": ("balance_power", "power"),
        "low-power": ("power", "balance_power"),
        "balanced": ("balance_performance", "default"),
        "balanced-performance": ("balance_performance", "performance"),
        "performance": ("performance", "balance_performance"),
    }
    prefs = epp_map.get(profile.strip().lower())
    if not prefs or not cpu_policy_dir.is_dir():
        return None
    applied: str | None = None
    for epp_file in sorted(cpu_policy_dir.glob("cpu*/cpufreq/energy_performance_preference")):
        avail_file = epp_file.parent / "energy_performance_available_preferences"
        choices: set[str] = set()
        if avail_file.is_file():
            try:
                choices = set(avail_file.read_text(encoding="utf-8", errors="ignore").split())
            except OSError:
                pass
        chosen = next((c for c in prefs if not choices or c in choices), None)
        if not chosen:
            continue
        try:
            epp_file.write_text(chosen + "\n", encoding="utf-8")
            applied = chosen
        except OSError:
            pass
    return applied


def get_thermal_info() -> dict[str, Any]:
    fan_rpm: int | None = None
    try:
        for f in sorted(Path("/sys/class/hwmon").glob("hwmon*/fan*_input")):
            try:
                val = int(f.read_text(encoding="utf-8").strip())
                if val >= 0:
                    fan_rpm = val
                    if val > 0:
                        break
            except (OSError, ValueError):
                pass
    except OSError:
        pass

    prof_file = Path("/sys/firmware/acpi/platform_profile")
    choices_file = Path("/sys/firmware/acpi/platform_profile_choices")
    profile = ""
    choices: list[str] = []
    if prof_file.exists():
        try:
            profile = prof_file.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    if choices_file.exists():
        try:
            choices = choices_file.read_text(encoding="utf-8").strip().split()
        except OSError:
            pass
    return {"fan_rpm": fan_rpm, "profile": profile, "choices": choices}


def get_temps(path_env: str, run_quick_fn: Callable[..., str], which_fn: Callable[..., str | None] = shutil.which) -> dict[str, Any]:
    now = time.time()
    if _TEMPS_CACHE["data"] is not None and (now - _TEMPS_CACHE["ts"]) < 5.0:
        return dict(_TEMPS_CACHE["data"])
    cpu_c: int | None = None
    gpu_c: int | None = None
    try:
        for z in sorted(Path("/sys/class/thermal").glob("thermal_zone*")):
            tfile = z / "temp"
            type_file = z / "type"
            if tfile.exists():
                tname = type_file.read_text(encoding="utf-8", errors="ignore").strip().lower() if type_file.exists() else ""
                val = int(tfile.read_text(encoding="utf-8").strip()) // 1000
                if 15 <= val <= 115:
                    if any(k in tname for k in ("x86_pkg", "cpu", "acpitz", "k10temp")):
                        cpu_c = val
                        break
                    if cpu_c is None:
                        cpu_c = val
    except Exception:
        pass
    if which_fn("nvidia-smi", path=path_env):
        out = run_quick_fn(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"], timeout=3)
        m = re.search(r"(\d+)", out)
        if m:
            gpu_c = int(m.group(1))
    parts = []
    if cpu_c is not None:
        parts.append(f"{cpu_c}°C")
    if gpu_c is not None:
        parts.append(f"GPU {gpu_c}°C")
    data = {"cpu_c": cpu_c, "gpu_c": gpu_c, "summary": " · ".join(parts) if parts else "N/D"}
    _TEMPS_CACHE["ts"] = now
    _TEMPS_CACHE["data"] = data
    return dict(data)


def list_vulkan_icds(vk_icd_file: Path) -> dict[str, Any]:
    icd_dir = Path("/usr/share/vulkan/icd.d")
    icds = [{"path": str(p), "label": p.name} for p in sorted(icd_dir.glob("*.json"))] if icd_dir.exists() else []
    selected = vk_icd_file.read_text(encoding="utf-8").strip() if vk_icd_file.exists() else "auto"
    return {"selected": selected or "auto", "icds": icds}


def get_boot_mode(boot_mode_file: Path, auto_cli_flag: Path) -> str:
    if boot_mode_file.exists():
        val = boot_mode_file.read_text(encoding="utf-8").strip().lower()
        if val in ("panel", "cli", "bash"):
            return val
    return "cli" if auto_cli_flag.exists() else "bash"


def _fetch_github_json(url: str, timeout: int = 4) -> Any:
    req = Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "ReimsBox-Panel"})
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def get_reims_engine_info(
    prebuilt_dir: Path,
    src_dir: Path,
    path_env: str,
    run_quick_fn: Callable[..., str],
    which_fn: Callable[..., str | None] = shutil.which,
    check_remote: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    prebuilt_bin = prebuilt_dir / "bin" / "reims-ctl"
    prebuilt_ver = prebuilt_dir / "VERSION"
    prebuilt_installed = prebuilt_bin.is_file() and prebuilt_ver.is_file()
    channel = "stable"
    if prebuilt_installed:
        ch_file = prebuilt_dir / "update-channel"
        if ch_file.is_file():
            try:
                raw_ch = ch_file.read_text(encoding="utf-8", errors="ignore").strip().lower()
                if raw_ch in ("stable", "nightly"):
                    channel = raw_ch
            except OSError:
                pass

    source_installed = (src_dir / ".git").exists()
    source_commit = ""
    if source_installed:
        source_commit = run_quick_fn(["git", "-C", str(src_dir), "rev-parse", "--short", "HEAD"], timeout=4).strip()
        if source_commit.startswith("("):
            source_commit = ""

    reims_bin = which_fn("reims-ctl", path=path_env)
    version = ""
    if prebuilt_installed:
        try:
            version = prebuilt_ver.read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
        except (OSError, IndexError):
            version = ""
    if not version and reims_bin:
        out = run_quick_fn([reims_bin, "--version"], timeout=4).strip()
        if out and not out.startswith("("):
            version = out.splitlines()[0].strip()
    if not version and source_commit:
        version = source_commit

    if prebuilt_installed:
        active_mode = "prebuilt"
    elif source_installed:
        active_mode = "source"
    elif reims_bin:
        active_mode = "external"
    else:
        active_mode = "missing"

    remote: dict[str, str] | None = None
    now = time.time()
    with _REIMS_ENGINE_LOCK:
        cached = _REIMS_ENGINE_CACHE["remote"]
        cache_fresh = cached is not None and (now - _REIMS_ENGINE_CACHE["ts"]) < 600
        if cache_fresh and not force:
            remote = dict(cached)

    if (check_remote or force) and remote is None:
        fetched: dict[str, str] = {"stable": "", "nightly": "", "master": ""}
        try:
            rel_latest = _fetch_github_json("https://api.github.com/repos/steelbrain/reims-vgpu/releases/latest")
            if isinstance(rel_latest, dict):
                fetched["stable"] = str(rel_latest.get("tag_name") or "")
        except (URLError, OSError, ValueError):
            pass
        try:
            rels = _fetch_github_json("https://api.github.com/repos/steelbrain/reims-vgpu/releases?per_page=8")
            if isinstance(rels, list):
                for item in rels:
                    tag = str(item.get("tag_name") or "") if isinstance(item, dict) else ""
                    if tag.startswith("nightly-"):
                        fetched["nightly"] = tag
                        break
        except (URLError, OSError, ValueError):
            pass
        try:
            head = _fetch_github_json("https://api.github.com/repos/steelbrain/reims-vgpu/commits/master")
            if isinstance(head, dict) and head.get("sha"):
                fetched["master"] = str(head["sha"])[:7]
        except (URLError, OSError, ValueError):
            pass
        if any(fetched.values()):
            with _REIMS_ENGINE_LOCK:
                _REIMS_ENGINE_CACHE["ts"] = now
                _REIMS_ENGINE_CACHE["remote"] = dict(fetched)
        remote = fetched

    return {
        "installed": bool(reims_bin or prebuilt_installed or source_installed),
        "active_mode": active_mode,
        "version": version or "não detectada",
        "channel": channel,
        "prebuilt_installed": prebuilt_installed,
        "prebuilt_dir": str(prebuilt_dir),
        "source_installed": source_installed,
        "source_dir": str(src_dir),
        "source_commit": source_commit,
        "remote": remote or {"stable": "", "nightly": "", "master": ""},
    }


def read_rollback_info(state_dir: Path) -> dict[str, Any]:
    rb_file = state_dir / "rollback.json"
    if not rb_file.is_file():
        return {"available": False, "commit": "", "short": "", "subject": ""}
    try:
        raw = json.loads(rb_file.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and raw.get("commit"):
            commit = str(raw["commit"]).strip()
            return {
                "available": True,
                "commit": commit,
                "short": str(raw.get("short") or commit[:7]),
                "subject": str(raw.get("subject") or ""),
                "saved_at": raw.get("saved_at"),
            }
    except (OSError, ValueError):
        pass
    return {"available": False, "commit": "", "short": "", "subject": ""}


def check_reimsbox_update(
    proj: Path,
    state_dir: Path,
    run_quick_fn: Callable[..., str],
    force: bool = False,
) -> dict[str, Any]:
    rb = read_rollback_info(state_dir)
    if not (proj / ".git").exists():
        return {
            "is_git": False,
            "current": "manual",
            "behind": 0,
            "available": False,
            "latest_msg": "",
            "rollback": rb,
        }
    now = time.time()
    with _UPDATE_LOCK:
        if not force and _UPDATE_CACHE["data"] is not None and (now - _UPDATE_CACHE["ts"]) < 300:
            cached = dict(_UPDATE_CACHE["data"])
            cached["rollback"] = rb
            return cached
    cur = run_quick_fn(["git", "-C", str(proj), "rev-parse", "--short", "HEAD"], timeout=5).strip()
    if force or (now - _UPDATE_CACHE["ts"]) >= 300:
        run_quick_fn(["git", "-C", str(proj), "fetch", "--quiet"], timeout=12)
    behind_str = run_quick_fn(["git", "-C", str(proj), "rev-list", "--count", "HEAD..@{u}"], timeout=5).strip()
    try:
        behind = int(behind_str)
    except ValueError:
        behind = 0
    latest_msg = ""
    if behind > 0:
        latest_msg = run_quick_fn(["git", "-C", str(proj), "log", "-1", "--format=%s", "@{u}"], timeout=5).strip()
    data: dict[str, Any] = {
        "is_git": True,
        "current": cur or "?",
        "behind": behind,
        "available": behind > 0,
        "latest_msg": latest_msg,
        "rollback": rb,
    }
    with _UPDATE_LOCK:
        _UPDATE_CACHE["ts"] = now
        _UPDATE_CACHE["data"] = dict(data)
    return data


def invalidate_update_cache() -> None:
    with _UPDATE_LOCK:
        _UPDATE_CACHE["ts"] = 0.0
        _UPDATE_CACHE["data"] = None


def invalidate_engine_cache() -> None:
    with _REIMS_ENGINE_LOCK:
        _REIMS_ENGINE_CACHE["ts"] = 0.0
        _REIMS_ENGINE_CACHE["remote"] = None
