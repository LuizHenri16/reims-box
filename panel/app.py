#!/usr/bin/env python3
"""ReimsBox Web — painel mobile-first e ultraleve (100% Python stdlib, offline)."""

from __future__ import annotations

import gzip
import hashlib
import hmac
import io
import json
import math
import os
import platform
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

_PANEL_DIR = str(Path(__file__).resolve().parent)
if _PANEL_DIR not in sys.path:
    sys.path.insert(0, _PANEL_DIR)

import backup as vm_backup  # noqa: E402
import security as panel_security  # noqa: E402
import telemetry as host_telemetry  # noqa: E402

try:
    import tomllib  # Python 3.11+ (Debian 13 traz Python 3.13)
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

HOME = Path.home()
STATE_DIR = HOME / ".local" / "state" / "reims-book"
STATE_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = STATE_DIR / "last-task.log"
VMS_DIR = HOME / ".local" / "share" / "reims-ctl" / "vms"
REIMS_PREBUILT_DIR = HOME / "reims-ctl"
REIMS_SRC_DIR = HOME / ".local" / "src" / "reims-vgpu"
CFG_DIR = HOME / ".config" / "reims-book"
AUTOSTART_FLAG = CFG_DIR / "autostart"
AUTOSTART_VM_FILE = CFG_DIR / "autostart-vm"
AUTO_CLI_FLAG = CFG_DIR / "auto-cli"
BOOT_MODE_FILE = CFG_DIR / "boot-mode"
EQ_STATE_FILE = CFG_DIR / "audio-eq.json"
EQ_CUSTOM_PRESETS_FILE = CFG_DIR / "audio-eq-presets.json"
MIC_STATE_FILE = CFG_DIR / "audio-mic.json"
AUTH_FILE = CFG_DIR / "panel-auth.json"
SECURITY_CFG_FILE = CFG_DIR / "panel-security.json"
TLS_DIR = CFG_DIR / "tls"
VK_ICD_FILE = CFG_DIR / "vulkan-icd"
DISPLAY_CFG_FILE = CFG_DIR / "display.json"
SETUP_STATE_FILE = Path("/var/lib/reimsbox/state.json")
SETUP_STAGES_DIR = Path("/var/lib/reimsbox/stages")
MACOS_CHOICE_FILE = Path("/var/lib/reimsbox/macos-choice.json")
MACOS_ONBOARD_STATE_FILE = CFG_DIR / "macos-onboarding-state.json"
BACKLIGHT_DIR = Path("/sys/class/backlight")
FIRSTBOOT_DONE_MARKER = Path("/var/lib/reims-book-firstboot.done")
FIRSTBOOT_FAILED_MARKER = Path("/var/lib/reims-book-firstboot.failed")
FIRSTBOOT_LOG_FILE = Path("/var/log/reims-book-firstboot.log")
PIPEWIRE_EQ_CONF = HOME / ".config" / "pipewire" / "pipewire.conf.d" / "99-reimsbox-eq.conf"
PIPEWIRE_MIC_CONF = HOME / ".config" / "pipewire" / "pipewire.conf.d" / "98-reimsbox-mic.conf"
PIPEWIRE_LATENCY_CONF = HOME / ".config" / "pipewire" / "pipewire.conf.d" / "10-reimsbox-lowlatency.conf"
HIST_LOCK = threading.Lock()
METRICS_HISTORY: dict[str, list[int]] = {"cpu": [], "ram": [], "temp": []}
AUTH_STORE = panel_security.AuthStore(AUTH_FILE)
RATE_LIMITER = panel_security.LoginRateLimiter()
HTTPS_CTRL: panel_security.HttpsListenerController | None = None
EQ_BANDS = [60, 250, 1000, 4000, 12000]
EQ_PRESETS: dict[str, list[float]] = {
    "flat": [0, 0, 0, 0, 0],
    "notebook": [5, 3, 1, 3, 4],
    "bass": [7, 4, 0, 1, 2],
    "voice": [-2, 1, 5, 4, 0],
    "cinema": [6, 2, -1, 3, 5],
}

BIND = os.environ.get("REIMS_PANEL_BIND", "0.0.0.0")
PORT = int(os.environ.get("REIMS_PANEL_PORT", "8088"))

ENV = os.environ.copy()
ENV["PATH"] = f"{HOME / '.cargo' / 'bin'}:{ENV.get('PATH', '/usr/bin:/bin')}"
_UID = os.getuid() if hasattr(os, "getuid") else 1000
_RUN_DIR = Path(f"/run/user/{_UID}")
ENV.setdefault("XDG_RUNTIME_DIR", str(_RUN_DIR))
ENV.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={_RUN_DIR}/bus")

TASK_LOCK = threading.Lock()
TASK_STATE: dict[str, Any] = {
    "running": False,
    "name": "",
    "exit_code": None,
    "started_at": None,
    "finished_at": None,
}

TERM_LOCK = threading.Lock()
TERM_STATE: dict[str, Any] = {
    "cwd": str(HOME),
    "history": [],
}


def exec_terminal_command(cmd: str, timeout: int = 30) -> dict[str, Any]:
    raw = (cmd or "").strip()
    if not raw:
        return {"ok": False, "error": "Comando vazio."}
    if len(raw) > 2000:
        return {"ok": False, "error": "Comando muito longo (máx. 2000 chars)."}

    with TERM_LOCK:
        cwd = Path(TERM_STATE["cwd"])
        if not cwd.is_dir():
            cwd = HOME
            TERM_STATE["cwd"] = str(cwd)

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

    # Navegacao persistente de diretorio (ex.: "cd", "cd ~", "cd ~/reims-book")
    cd_match = re.match(r"^cd(?:\s+(.+))?$", raw)
    if cd_match and not any(op in raw for op in ("&&", "||", ";", "|")):
        target_s = (cd_match.group(1) or "~").strip().strip("\"'")
        target = Path(os.path.expanduser(target_s))
        if not target.is_absolute():
            target = (cwd / target).resolve()
        else:
            target = target.resolve()
        if target.is_dir():
            with TERM_LOCK:
                TERM_STATE["cwd"] = str(target)
                TERM_STATE["history"] = (TERM_STATE["history"] + [raw])[-30:]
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

    # Evita bloqueio esperando senha de sudo no terminal web sem TTY
    t_env = ENV.copy()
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

    with TERM_LOCK:
        TERM_STATE["history"] = (TERM_STATE["history"] + [raw])[-30:]
        cur_cwd = TERM_STATE["cwd"]

    return {
        "ok": True,
        "cmd": raw,
        "cwd": cur_cwd,
        "output": output.rstrip("\n"),
        "exit_code": rc,
        "duration_ms": dur_ms,
    }

STATIC_DIR = Path(__file__).resolve().parent / "static"

_STATIC_FILES: dict[str, tuple[str, Path]] = {
    "/": ("text/html; charset=utf-8", STATIC_DIR / "index.html"),
    "/index.html": ("text/html; charset=utf-8", STATIC_DIR / "index.html"),
    "/static/style.css": ("text/css; charset=utf-8", STATIC_DIR / "style.css"),
    "/static/app.js": ("application/javascript; charset=utf-8", STATIC_DIR / "app.js"),
}
_STATIC_CACHE: dict[str, tuple[str, bytes, bytes]] = {}


def _load_static_cache() -> None:
    for route, (ctype, fpath) in _STATIC_FILES.items():
        raw = fpath.read_bytes()
        _STATIC_CACHE[route] = (ctype, raw, gzip.compress(raw, compresslevel=6))


def run_quick(cmd: list[str], timeout: int = 8) -> str:
    try:
        res = subprocess.run(
            cmd,
            env=ENV,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return (res.stdout + res.stderr).strip()
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return f"({exc})"


def get_ram_info() -> dict[str, Any]:
    try:
        info: dict[str, int] = {}
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2:
                    info[parts[0].rstrip(":")] = int(parts[1])
        total = info.get("MemTotal", 0) / (1024 * 1024)
        avail = info.get("MemAvailable", 0) / (1024 * 1024)
        used = max(0.0, total - avail)
        pct = int(round((used / total) * 100)) if total > 0 else 0
        return {
            "total_gb": round(total, 1),
            "used_gb": round(used, 1),
            "free_gb": round(avail, 1),
            "pct": pct,
        }
    except OSError:
        return {"total_gb": 0, "used_gb": 0, "free_gb": 0, "pct": 0}


def get_disk_info() -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(HOME)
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


def build_apps_catalog(host_hdr: str, bat_present: bool) -> list[dict[str, Any]]:
    mdns_name = f"{platform.node().split('.')[0]}.local"
    return [
        {
            "id": "reimsbox-battery",
            "name": "ReimsBox Battery",
            "version": "1.2.0",
            "platform": "macOS 13+",
            "badge": "Notebook" if bat_present else "Oculta em desktop",
            "available_for_host": bat_present,
            "desc": "Indicador nativo na barra de menus do macOS (Swift + SF Symbols) com %, consumo instantâneo (W), saúde, limite de carga (80/85/100%), perfil térmico e slider de brilho físico do notebook. Se oculta automaticamente em desktops sem bateria.",
            "install_cmd": f"curl -fsSL http://{host_hdr}/api/apps/battery/install.sh | bash",
            "download_url": "/api/apps/battery/install.sh",
        },
        {
            "id": "reimsbox-deskflow-bridge",
            "name": "ReimsBox Deskflow Bridge",
            "version": "1.0.0",
            "platform": "macOS 13+",
            "badge": "LAN / NAT",
            "available_for_host": True,
            "desc": f"Opcional (túnel reverso SSH para expor a porta 24800). Dica: mais simples ainda é ativar 'Deskflow' em Sistema → Acesso Rápido na Rede (Port-Forward), sem túnel SSH.",
            "install_cmd": f"curl -fsSL http://{host_hdr}/api/apps/deskflow/install.sh | bash",
            "download_url": "/api/apps/deskflow/install.sh",
        },
    ]


def get_macos_onboarding() -> dict[str, Any]:
    if not MACOS_CHOICE_FILE.is_file():
        return {"present": False}
    try:
        choice = json.loads(MACOS_CHOICE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"present": False}
    if not isinstance(choice, dict):
        return {"present": False}
    macos = str(choice.get("macos") or "").strip().lower()
    if macos not in ("sequoia", "tahoe"):
        return {"present": False}
    vm_name = str(choice.get("vm_name") or "mac").strip() or "mac"
    local_state: dict[str, Any] = {}
    if MACOS_ONBOARD_STATE_FILE.is_file():
        try:
            loaded = json.loads(MACOS_ONBOARD_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                local_state = loaded
        except (OSError, ValueError):
            local_state = {}
    vm_dir = VMS_DIR / vm_name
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
        "reims_available": bool(shutil.which("reims-ctl", path=ENV["PATH"])),
    }


def _save_macos_onboarding_state(updates: dict[str, Any]) -> None:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    cur: dict[str, Any] = {}
    if MACOS_ONBOARD_STATE_FILE.is_file():
        try:
            loaded = json.loads(MACOS_ONBOARD_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cur = loaded
        except (OSError, ValueError):
            cur = {}
    cur.update(updates)
    MACOS_ONBOARD_STATE_FILE.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")


def get_setup_state() -> dict[str, Any]:
    known_stages = [
        ("00-network", "Conectividade de rede"),
        ("01-install", "Sistema base, kernel 7.3+, GPU e reims-ctl"),
        ("02-setup-all", "Áudio, monitor/Hz, Wi-Fi (NM), rEFInd e Plymouth"),
    ]
    raw_state: dict[str, Any] = {}
    if SETUP_STATE_FILE.is_file():
        try:
            loaded = json.loads(SETUP_STATE_FILE.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(loaded, dict):
                raw_state = loaded
        except (OSError, ValueError):
            pass

    done_flag = FIRSTBOOT_DONE_MARKER.is_file()
    failed_reason = ""
    if FIRSTBOOT_FAILED_MARKER.is_file():
        try:
            failed_reason = FIRSTBOOT_FAILED_MARKER.read_text(encoding="utf-8", errors="ignore").strip()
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
            if (SETUP_STAGES_DIR / f"{key}.done").is_file() or done_flag:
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

    log_tail = ""
    if FIRSTBOOT_LOG_FILE.is_file():
        try:
            lines = FIRSTBOOT_LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
            log_tail = "\n".join(lines[-25:])
        except OSError:
            pass

    return {
        "status": overall,
        "phase": raw_state.get("phase") or ("online-done" if done_flag else "unknown"),
        "failed_stage": raw_state.get("failed_stage") or (failed_reason or None),
        "updated_at": raw_state.get("updated_at"),
        "log_path": str(FIRSTBOOT_LOG_FILE),
        "log_tail": log_tail,
        "stages": stages,
    }


def _find_backlight_device() -> tuple[str, Path, Path] | None:
    if not BACKLIGHT_DIR.is_dir():
        return None
    candidates: list[tuple[int, str, Path, Path]] = []
    for d in sorted(BACKLIGHT_DIR.iterdir()):
        br = d / "brightness"
        mx = d / "max_brightness"
        if not (br.is_file() and mx.is_file()):
            continue
        try:
            kind = (d / "type").read_text(encoding="utf-8", errors="ignore").strip().lower() if (d / "type").is_file() else ""
        except OSError:
            kind = ""
        prio = 0 if kind == "raw" else (1 if kind == "firmware" else 2)
        candidates.append((prio, d.name, br, mx))
    if not candidates:
        return None
    candidates.sort(key=lambda t: (t[0], t[1]))
    _, name, br, mx = candidates[0]
    return name, br, mx


def get_brightness_info() -> dict[str, Any]:
    dev = _find_backlight_device()
    if not dev:
        return {"present": False}
    name, br, mx = dev
    try:
        max_b = int(mx.read_text(encoding="utf-8").strip())
        cur_b = int(br.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return {"present": False}
    if max_b <= 0:
        return {"present": False}
    pct = max(0, min(100, int(round((cur_b / max_b) * 100))))
    return {"present": True, "device": name, "pct": pct}


def set_brightness_pct(pct: int) -> tuple[bool, int, str]:
    dev = _find_backlight_device()
    if not dev:
        return False, 400, "Controle de brilho físico não exposto por este hardware."
    _, br, mx = dev
    clamped = max(5, min(100, int(pct)))
    try:
        max_b = int(mx.read_text(encoding="utf-8").strip())
        if max_b <= 0:
            return False, 400, "max_brightness inválido."
        target = max(1, min(max_b, int(round(max_b * (clamped / 100.0)))))
        br.write_text(f"{target}\n", encoding="utf-8")
        return True, 200, str(int(round((target / max_b) * 100)))
    except PermissionError:
        script = Path(__file__).resolve().parent.parent / "scripts" / "brightness-control.sh"
        if script.is_file():
            res = subprocess.run(["bash", str(script), "set", str(clamped)], env=ENV, capture_output=True, text=True, timeout=4, check=False)
            if res.returncode == 0:
                return True, 200, (res.stdout.strip() or str(clamped))
        return False, 403, "Sem permissão de brilho. Rode reimsbox repair no host."
    except OSError as exc:
        return False, 500, str(exc)


def get_host_health() -> list[dict[str, Any]]:
    rel = platform.release()
    m = re.match(r"^(\d+)\.(\d+)", rel)
    k_ok = bool(m and (int(m.group(1)), int(m.group(2))) >= (7, 2))
    kvm_ok = Path("/dev/kvm").exists()
    udma_ok = Path("/dev/udmabuf").exists()
    vk_ok = bool(list(Path("/usr/share/vulkan/icd.d").glob("*.json"))) if Path("/usr/share/vulkan/icd.d").exists() else False
    pw_ok = (_RUN_DIR / "pipewire-0").exists() or (_RUN_DIR / "pulse" / "native").exists()
    zram_ok = False
    try:
        zram_ok = "zram" in Path("/proc/swaps").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        pass
    nm_ok = run_quick(["systemctl", "is-active", "NetworkManager"], timeout=3).strip() == "active"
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


_GPU_CACHE: dict[str, str] = {"name": ""}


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


def _detect_connected_drm_connectors() -> list[dict[str, Any]]:
    drm = Path("/sys/class/drm")
    if not drm.is_dir():
        return []
    edp: list[dict[str, Any]] = []
    ext: list[dict[str, Any]] = []
    for status_file in sorted(drm.glob("card*-*/status")):
        try:
            st = status_file.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            continue
        if st != "connected":
            continue
        conn_dir = status_file.parent
        name = re.sub(r"^card\d+-", "", conn_dir.name)
        res = "1920x1080"
        modes_file = conn_dir / "modes"
        if modes_file.is_file():
            try:
                for line in modes_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                    m = line.strip()
                    if re.match(r"^\d+x\d+$", m):
                        res = m
                        break
            except OSError:
                pass
        entry = {"name": name, "dir": conn_dir, "resolution": res}
        if name.startswith("eDP-"):
            edp.append(entry)
        else:
            ext.append(entry)
    return (edp + ext)[:4]


def _find_connected_drm_connector() -> tuple[str, Path | None]:
    conns = _detect_connected_drm_connectors()
    if conns:
        return str(conns[0]["name"]), conns[0]["dir"]
    return "", None


def _load_display_cfg() -> dict[str, Any]:
    if not DISPLAY_CFG_FILE.is_file():
        return {}
    try:
        data = json.loads(DISPLAY_CFG_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _parse_dtd(block: bytes) -> tuple[str, float] | None:
    if len(block) < 18:
        return None
    pclk_10khz = block[0] | (block[1] << 8)
    if pclk_10khz == 0:
        return None
    h_active = block[2] | ((block[4] & 0xF0) << 4)
    h_blank = block[3] | ((block[4] & 0x0F) << 8)
    v_active = block[5] | ((block[7] & 0xF0) << 4)
    v_blank = block[6] | ((block[7] & 0x0F) << 8)
    if h_active < 640 or v_active < 480:
        return None
    total = (h_active + h_blank) * (v_active + v_blank)
    if total <= 0:
        return None
    hz = (pclk_10khz * 10000.0) / total
    if not (24.0 <= hz <= 500.0):
        return None
    return f"{h_active}x{v_active}", round(hz, 2)


def _parse_edid_modes(edid_path: Path) -> tuple[dict[str, list[float]], int | None]:
    """Extrai taxas de atualizacao (Hz) do EDID binario (base + CTA-861 + DisplayID) sem deps externas."""
    hz_by_res: dict[str, list[float]] = {}
    max_vfreq: int | None = None
    try:
        data = edid_path.read_bytes()
    except OSError:
        return hz_by_res, max_vfreq
    if len(data) < 128 or data[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return hz_by_res, max_vfreq

    def _add(res: str, hz: float) -> None:
        if abs(hz - round(hz)) <= 0.15:
            hz = float(round(hz))
        lst = hz_by_res.setdefault(res, [])
        if all(abs(existing - hz) > 0.25 for existing in lst):
            lst.append(hz)

    for off in (54, 72, 90, 108):
        desc = data[off : off + 18]
        if desc[:3] == b"\x00\x00\x00" and desc[3] == 0xFD:
            max_v = desc[6]
            if desc[4] & 0x02:
                max_v += 255
            if 30 <= max_v <= 500:
                max_vfreq = max(max_vfreq or 0, int(max_v))
            continue
        parsed = _parse_dtd(desc)
        if parsed:
            _add(*parsed)

    num_ext = data[126]
    for i in range(1, num_ext + 1):
        base = i * 128
        if base + 128 > len(data):
            break
        ext = data[base : base + 128]
        if ext[0] == 0x02:
            dtd_start = ext[2]
            if 4 <= dtd_start <= 110:
                pos = dtd_start
                while pos + 18 <= 127:
                    parsed = _parse_dtd(ext[pos : pos + 18])
                    if parsed:
                        _add(*parsed)
                    pos += 18
        elif ext[0] == 0x70:
            pos = 5
            end = min(127, 5 + ext[2])
            while pos + 3 <= end:
                tag = ext[pos]
                blen = ext[pos + 2]
                if tag == 0x03 and blen >= 20:
                    for d_off in range(pos + 3, pos + 3 + blen - 19, 20):
                        t = ext[d_off : d_off + 20]
                        pclk = (t[0] | (t[1] << 8) | (t[2] << 16)) + 1
                        h_act = (t[4] | (t[5] << 8)) + 1
                        h_blk = (t[6] | (t[7] << 8)) + 1
                        v_act = (t[12] | (t[13] << 8)) + 1
                        v_blk = (t[14] | (t[15] << 8)) + 1
                        total = (h_act + h_blk) * (v_act + v_blk)
                        if h_act >= 640 and v_act >= 480 and total > 0:
                            hz = (pclk * 10000.0) / total
                            if 24.0 <= hz <= 500.0:
                                _add(f"{h_act}x{v_act}", round(hz, 2))
                pos += 3 + blen

    return hz_by_res, max_vfreq


def _detect_sway_env() -> dict[str, str]:
    env = ENV.copy()
    sock = env.get("SWAYSOCK", "")
    if sock and Path(sock).exists():
        return env
    if _RUN_DIR.is_dir():
        for cand in sorted(_RUN_DIR.glob("sway-ipc.*.sock")):
            if cand.exists():
                env["SWAYSOCK"] = str(cand)
                return env
    return env


def _parse_sway_outputs(outputs_json: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Converte saida JSON de `swaymsg -t get_outputs` para o mesmo formato de `_parse_wlr_randr_outputs`."""
    outputs: dict[str, dict[str, Any]] = {}
    for o in outputs_json:
        if not isinstance(o, dict) or not o.get("name"):
            continue
        name = str(o["name"]).strip()
        rect = o.get("rect") if isinstance(o.get("rect"), dict) else {}
        cur_mode = o.get("current_mode") if isinstance(o.get("current_mode"), dict) else {}
        cur_res = f"{cur_mode['width']}x{cur_mode['height']}" if cur_mode.get("width") and cur_mode.get("height") else None
        cur_hz = round(float(cur_mode["refresh"]) / 1000.0, 2) if cur_mode.get("refresh") else None
        try:
            scale_val = round(float(o.get("scale") or 1.0), 2)
        except (TypeError, ValueError):
            scale_val = 1.0
        resolutions: list[str] = []
        hz_by_res: dict[str, list[float]] = {}
        raw_hz_by_res: dict[str, list[tuple[float, str]]] = {}
        for md in o.get("modes") or []:
            if not isinstance(md, dict) or not md.get("width") or not md.get("height"):
                continue
            r_str = f"{int(md['width'])}x{int(md['height'])}"
            if r_str not in resolutions:
                resolutions.append(r_str)
            ref = md.get("refresh")
            if ref:
                hz_f = float(ref) / 1000.0
                hz_val = round(hz_f, 2)
                raw_hz = f"{hz_f:.6f}".rstrip("0").rstrip(".")
                hz_by_res.setdefault(r_str, [])
                if hz_val not in hz_by_res[r_str]:
                    hz_by_res[r_str].append(hz_val)
                raw_list = raw_hz_by_res.setdefault(r_str, [])
                if all(er != raw_hz for _, er in raw_list):
                    raw_list.append((hz_val, raw_hz))
        outputs[name] = {
            "enabled": bool(o.get("active", False)),
            "resolutions": resolutions,
            "hz_by_res": hz_by_res,
            "raw_hz_by_res": raw_hz_by_res,
            "current_res": cur_res,
            "current_hz": cur_hz,
            "scale": scale_val,
            "x": int(rect.get("x", 0)),
            "y": int(rect.get("y", 0)),
            "vrr": str(o.get("adaptive_sync_status") or "disabled").lower() == "enabled",
        }
    return outputs


def _collect_sway_window_ids(tree: dict[str, Any]) -> list[int]:
    ids: list[int] = []
    def _walk(node: dict[str, Any]) -> None:
        if node.get("type") == "con" and (node.get("app_id") or node.get("window")) and node.get("id"):
            ids.append(int(node["id"]))
        for child in (node.get("nodes") or []) + (node.get("floating_nodes") or []):
            if isinstance(child, dict):
                _walk(child)
    if isinstance(tree, dict):
        _walk(tree)
    return ids


def focus_primary_vm_window() -> tuple[bool, str]:
    sway_bin = shutil.which("swaymsg", path=ENV["PATH"])
    senv = _detect_sway_env()
    if not sway_bin or not senv.get("SWAYSOCK"):
        return False, "Sessão Sway (swaymsg) não está ativa; no labwc use Ctrl+Alt+Tab."
    try:
        proc = subprocess.run([sway_bin, "-t", "get_tree"], env=senv, capture_output=True, text=True, timeout=4, check=False)
        if proc.returncode != 0:
            return False, (proc.stderr or proc.stdout or "Falha ao consultar janelas do Sway.").strip()
        ids = _collect_sway_window_ids(json.loads(proc.stdout))
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return False, f"Erro ao consultar Sway: {exc}"
    if not ids:
        return False, "Nenhuma janela aberta na sessão Sway."
    res = subprocess.run([sway_bin, f"[con_id={ids[0]}] focus"], env=senv, capture_output=True, text=True, timeout=4, check=False)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout or "Falha ao focar tela principal.").strip()
    return True, "Foco movido para a janela principal (Display 0)."


def _detect_wayland_env() -> dict[str, str]:
    env = ENV.copy()
    if env.get("WAYLAND_DISPLAY"):
        return env
    if _RUN_DIR.is_dir():
        for sock in sorted(_RUN_DIR.glob("wayland-*")):
            if sock.name.endswith(".lock"):
                continue
            env["WAYLAND_DISPLAY"] = sock.name
            break
    return env


def _parse_wlr_randr_outputs(wlr_text: str) -> dict[str, dict[str, Any]]:
    outputs: dict[str, dict[str, Any]] = {}
    cur_name = ""
    for raw_line in wlr_text.splitlines():
        if raw_line and not raw_line[0].isspace():
            cur_name = raw_line.split()[0].strip()
            outputs[cur_name] = {
                "enabled": True,
                "resolutions": [],
                "hz_by_res": {},
                "raw_hz_by_res": {},
                "current_res": None,
                "current_hz": None,
                "scale": 1.0,
                "x": 0,
                "y": 0,
            }
            continue
        if not cur_name:
            continue
        item = outputs[cur_name]
        st = raw_line.strip()
        if st.startswith("Enabled:"):
            item["enabled"] = st.split(":", 1)[1].strip().lower() == "yes"
            continue
        if st.startswith("Scale:"):
            try:
                item["scale"] = round(float(st.split(":", 1)[1].strip()), 2)
            except ValueError:
                pass
            continue
        if st.startswith("Position:"):
            pm = re.match(r"Position:\s*(-?\d+)\s*,\s*(-?\d+)", st)
            if pm:
                item["x"] = int(pm.group(1))
                item["y"] = int(pm.group(2))
            continue
        mm = re.search(r"(\d+x\d+)\s*px,\s*([0-9]+(?:\.[0-9]+)?)\s*Hz", raw_line)
        if mm:
            r_str = mm.group(1)
            raw_hz = mm.group(2)
            hz_val = round(float(raw_hz), 2)
            item["hz_by_res"].setdefault(r_str, [])
            if hz_val not in item["hz_by_res"][r_str]:
                item["hz_by_res"][r_str].append(hz_val)
            raw_list = item["raw_hz_by_res"].setdefault(r_str, [])
            if all(existing_raw != raw_hz for _, existing_raw in raw_list):
                raw_list.append((hz_val, raw_hz))
            if r_str not in item["resolutions"]:
                item["resolutions"].append(r_str)
            if "current" in raw_line:
                item["current_res"] = r_str
                item["current_hz"] = hz_val
    return outputs


def _merge_edid_rates(
    conn_dir: Path | None,
    resolutions: list[str],
    hz_by_res: dict[str, list[float]],
    target_res: str,
    native_res: str,
) -> tuple[list[float], str, int | None]:
    rates = sorted(hz_by_res.get(target_res) or hz_by_res.get(native_res) or [], reverse=True)
    source = "wlr-randr" if rates else ""
    edid_max_vfreq: int | None = None
    if conn_dir and (conn_dir / "edid").is_file():
        edid_rates, edid_max_vfreq = _parse_edid_modes(conn_dir / "edid")
        for r_key in edid_rates:
            if r_key not in resolutions:
                resolutions.append(r_key)
        cand = edid_rates.get(target_res) or edid_rates.get(native_res) or []
        for hz in cand:
            if all(abs(existing - hz) > 0.25 for existing in rates):
                rates.append(hz)
        if edid_max_vfreq:
            for step in (60.0, 75.0, 100.0, 120.0, 144.0, 165.0, 180.0, 200.0, 240.0, 360.0):
                if step <= edid_max_vfreq + 0.5 and all(abs(existing - step) > 0.5 for existing in rates):
                    rates.append(step)
            if all(abs(existing - float(edid_max_vfreq)) > 0.5 for existing in rates):
                rates.append(float(edid_max_vfreq))
        if rates and not source:
            source = "edid"
    return sorted(rates, reverse=True), source or "none", edid_max_vfreq


def _read_drm_modes(conn_dir: Path | None) -> list[str]:
    out: list[str] = []
    if conn_dir and (conn_dir / "modes").is_file():
        try:
            for line in (conn_dir / "modes").read_text(encoding="utf-8", errors="ignore").splitlines():
                m = line.strip()
                if re.match(r"^\d+x\d+$", m) and m not in out:
                    out.append(m)
        except OSError:
            pass
    return out


def _order_monitors_with_primary(monitors: list[dict[str, Any]], primary: str) -> list[dict[str, Any]]:
    if not primary:
        return list(monitors)
    prim = [m for m in monitors if m.get("name") == primary]
    rest = [m for m in monitors if m.get("name") != primary]
    return prim + rest if prim else list(monitors)


def _filter_monitors_for_mode(monitors: list[dict[str, Any]], mode: str) -> tuple[list[dict[str, Any]], list[str]]:
    if mode == "internal":
        internal = [m for m in monitors if str(m.get("name", "")).startswith("eDP-")]
        if internal:
            active_names = {str(m["name"]) for m in internal}
            return internal, [str(m["name"]) for m in monitors if str(m["name"]) not in active_names]
    elif mode == "external":
        external = [m for m in monitors if not str(m.get("name", "")).startswith("eDP-")]
        if external:
            active_names = {str(m["name"]) for m in external}
            return external, [str(m["name"]) for m in monitors if str(m["name"]) not in active_names]
    return list(monitors), []


def get_display_info() -> dict[str, Any]:
    drm_conns = _detect_connected_drm_connectors()
    cfg = _load_display_cfg()
    saved_layout = str(cfg.get("layout") or "right").strip().lower()
    if saved_layout not in ("above", "below", "left", "right"):
        saved_layout = "right"
    saved_mode = str(cfg.get("mode") or "extend").strip().lower()
    if saved_mode not in ("extend", "mirror", "internal", "external"):
        saved_mode = "extend"
    saved_outputs = cfg.get("outputs") if isinstance(cfg.get("outputs"), dict) else {}
    saved_primary = str(cfg.get("primary") or "").strip()

    sway_bin = shutil.which("swaymsg", path=ENV["PATH"])
    senv = _detect_sway_env()
    sway_active = False
    wlr_bin = shutil.which("wlr-randr", path=ENV["PATH"])
    wlr_available = bool(wlr_bin or sway_bin)
    wlr_active = False
    wlr_outputs: dict[str, dict[str, Any]] = {}
    if sway_bin and senv.get("SWAYSOCK"):
        try:
            proc = subprocess.run(
                [sway_bin, "-t", "get_outputs"],
                env=senv,
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parsed_sway = _parse_sway_outputs(json.loads(proc.stdout))
                if parsed_sway:
                    sway_active = True
                    wlr_active = True
                    wlr_outputs = parsed_sway
        except (FileNotFoundError, subprocess.TimeoutExpired, ValueError):
            pass
    if not sway_active and wlr_bin:
        wenv = _detect_wayland_env()
        if wenv.get("WAYLAND_DISPLAY"):
            try:
                proc = subprocess.run(
                    [wlr_bin],
                    env=wenv,
                    capture_output=True,
                    text=True,
                    timeout=4,
                    check=False,
                )
                out = proc.stdout if proc.returncode == 0 else ""
            except (FileNotFoundError, subprocess.TimeoutExpired):
                out = ""
            if out:
                wlr_active = True
                wlr_outputs = _parse_wlr_randr_outputs(out)

    drm_by_name: dict[str, dict[str, Any]] = {str(c["name"]): c for c in drm_conns}
    ordered_names = [str(c["name"]) for c in drm_conns]
    for wn in wlr_outputs:
        if wn not in ordered_names:
            ordered_names.append(wn)
    if not ordered_names:
        ordered_names = []

    if saved_primary not in ordered_names:
        saved_primary = ordered_names[0] if ordered_names else ""

    monitors: list[dict[str, Any]] = []
    for name in ordered_names:
        c_dir = drm_by_name.get(name, {}).get("dir")
        resolutions = _read_drm_modes(c_dir)
        wlr_m = wlr_outputs.get(name, {})
        for r_wlr in wlr_m.get("resolutions", []):
            if r_wlr not in resolutions:
                resolutions.append(r_wlr)
        native_res = resolutions[0] if resolutions else str(drm_by_name.get(name, {}).get("resolution") or "1920x1080")
        out_cfg = saved_outputs.get(name) if isinstance(saved_outputs.get(name), dict) else {}
        cfg_top_res = str(cfg.get("resolution") or "").strip() if name == saved_primary else ""
        if cfg_top_res and resolutions and cfg_top_res not in resolutions:
            cfg_top_res = ""
        s_res = str(out_cfg.get("resolution") or cfg_top_res or "").strip()
        if s_res and resolutions and s_res not in resolutions:
            s_res = ""
        s_hz = out_cfg.get("refresh_hz") if out_cfg.get("refresh_hz") not in (None, "") else (cfg.get("refresh_hz") if name == saved_primary else None)
        s_scale = out_cfg.get("scale") if out_cfg.get("scale") not in (None, "") else wlr_m.get("scale", 1.0)
        try:
            scale_val = round(float(s_scale), 2)
        except (TypeError, ValueError):
            scale_val = 1.0
        target_res = str(wlr_m.get("current_res") or (s_res if re.match(r"^\d+x\d+$", s_res) else native_res))
        hz_by_res = wlr_m.get("hz_by_res") or {}
        raw_hz_by_res = wlr_m.get("raw_hz_by_res") or {}
        rates, src, max_vfreq = _merge_edid_rates(c_dir, resolutions, hz_by_res, target_res, native_res)
        mm = re.match(r"^(\d+)x(\d+)$", target_res)
        mw, mh = (int(mm.group(1)), int(mm.group(2))) if mm else (1920, 1080)
        monitors.append(
            {
                "name": name,
                "is_internal": name.startswith("eDP-"),
                "is_primary": name == saved_primary,
                "enabled": bool(wlr_m.get("enabled", True)),
                "resolution": target_res,
                "native_resolution": native_res,
                "resolutions": resolutions[:16],
                "current_hz": wlr_m.get("current_hz"),
                "refresh_rates": rates,
                "hz_by_res": hz_by_res,
                "raw_hz_by_res": raw_hz_by_res,
                "max_hz": max_vfreq or (rates[0] if rates else None),
                "rates_source": src,
                "saved_hz": s_hz,
                "saved_resolution": s_res or None,
                "scale": scale_val,
                "vrr": bool(out_cfg.get("vrr", wlr_m.get("vrr", False))),
                "w": mw,
                "h": mh,
                "x": int(wlr_m.get("x", 0)),
                "y": int(wlr_m.get("y", 0)),
            }
        )

    # Calcula posicoes logicas para o preview visual proporcional
    active_mons, disabled_names = _filter_monitors_for_mode(
        _order_monitors_with_primary(monitors, saved_primary), saved_mode
    )
    pos_map = {n: (px, py) for n, px, py in compute_monitor_layout_positions(active_mons, saved_layout, saved_mode, saved_primary)}
    for m in monitors:
        if m["name"] in disabled_names:
            m["enabled_in_mode"] = False
        else:
            m["enabled_in_mode"] = True
        if not wlr_active and m["name"] in pos_map:
            m["x"], m["y"] = pos_map[m["name"]]
        elif m["name"] in pos_map:
            m["preview_x"], m["preview_y"] = pos_map[m["name"]]
        if "preview_x" not in m:
            m["preview_x"], m["preview_y"] = m["x"], m["y"]

    primary_info = next((m for m in monitors if m["name"] == saved_primary), monitors[0] if monitors else None)
    return {
        "connector": primary_info["name"] if primary_info else "N/D",
        "primary": saved_primary or (primary_info["name"] if primary_info else ""),
        "mode": saved_mode,
        "layout": saved_layout,
        "monitors": monitors,
        "display_count": len(active_mons) or 1,
        "resolution": primary_info["resolution"] if primary_info else "1920x1080",
        "native_resolution": primary_info["native_resolution"] if primary_info else "1920x1080",
        "resolutions": primary_info["resolutions"] if primary_info else [],
        "current_hz": primary_info["current_hz"] if primary_info else None,
        "refresh_rates": primary_info["refresh_rates"] if primary_info else [],
        "max_hz": primary_info["max_hz"] if primary_info else None,
        "rates_source": primary_info["rates_source"] if primary_info else "none",
        "saved_hz": primary_info["saved_hz"] if primary_info else cfg.get("refresh_hz"),
        "saved_resolution": primary_info["saved_resolution"] if primary_info else cfg.get("resolution"),
        "scale": primary_info["scale"] if primary_info else 1.0,
        "compositor": "sway" if sway_active else ("labwc" if wlr_active else "none"),
        "sway_active": sway_active,
        "wlr_randr": wlr_available,
        "wayland_active": wlr_active,
        "host_model": get_host_model(),
    }


def compute_monitor_layout_positions(
    monitors: list[dict[str, Any]],
    layout: str = "right",
    mode: str = "extend",
    primary: str = "",
) -> list[tuple[str, int, int]]:
    """Calcula coordenadas (x, y) centralizadas e nao-negativas para wlr-randr --pos."""
    if not monitors:
        return []
    ordered = _order_monitors_with_primary(monitors, primary)
    if mode == "mirror":
        return [(str(m["name"]), 0, 0) for m in ordered]
    active, _ = _filter_monitors_for_mode(ordered, mode)
    dims: list[tuple[str, int, int]] = []
    for m in active:
        res_s = str(m.get("resolution") or "1920x1080")
        mm = re.match(r"^(\d+)x(\d+)$", res_s)
        pw_raw, ph_raw = (int(mm.group(1)), int(mm.group(2))) if mm else (1920, 1080)
        try:
            sc = float(m.get("scale") or 1.0)
        except (TypeError, ValueError):
            sc = 1.0
        if sc <= 0:
            sc = 1.0
        dims.append((str(m["name"]), max(1, int(round(pw_raw / sc))), max(1, int(round(ph_raw / sc)))))
    if len(dims) == 1:
        return [(dims[0][0], 0, 0)]

    prim_name, pw, ph = dims[0]
    ext = dims[1:]
    raw: list[tuple[str, int, int]] = [(prim_name, 0, 0)]
    if layout == "above":
        y_cursor = 0
        for name, w, h in ext:
            y_cursor -= h
            raw.append((name, (pw - w) // 2, y_cursor))
    elif layout == "below":
        y_cursor = ph
        for name, w, h in ext:
            raw.append((name, (pw - w) // 2, y_cursor))
            y_cursor += h
    elif layout == "left":
        x_cursor = 0
        for name, w, h in ext:
            x_cursor -= w
            raw.append((name, x_cursor, (ph - h) // 2))
    else:  # right (default)
        x_cursor = pw
        for name, w, h in ext:
            raw.append((name, x_cursor, (ph - h) // 2))
            x_cursor += w

    min_x = min(x for _, x, _ in raw)
    min_y = min(y for _, _, y in raw)
    return [(name, x - min_x, y - min_y) for name, x, y in raw]


def _pick_exact_mode_str(mon: dict[str, Any], target_res: str, target_hz: float | None) -> str | None:
    """Retorna string exata compativel com wlr-randr --mode preservando decimais (ex.: 59.999001Hz)."""
    raw_map = mon.get("raw_hz_by_res") or {}
    hz_map = mon.get("hz_by_res") or {}
    res_list = mon.get("resolutions") or []
    known_res = set(raw_map.keys()) | set(hz_map.keys()) | set(res_list)
    if known_res and target_res not in known_res:
        return None
    if target_hz is None:
        return target_res
    raw_cands = raw_map.get(target_res) or []
    if raw_cands:
        best_val, best_raw = min(raw_cands, key=lambda pair: abs(float(pair[0]) - target_hz))
        if abs(float(best_val) - target_hz) <= 2.5:
            return f"{target_res}@{best_raw}Hz"
    cand_rates = hz_map.get(target_res) or mon.get("refresh_rates") or []
    if cand_rates:
        best = min(cand_rates, key=lambda v: abs(float(v) - target_hz))
        if abs(float(best) - target_hz) <= 2.5:
            return f"{target_res}@{float(best):g}Hz"
    return f"{target_res}@{target_hz:g}Hz"


def _build_wlr_randr_args(
    wlr_bin: str,
    monitors: list[dict[str, Any]],
    outputs_cfg: dict[str, dict[str, Any]],
    target_primary: str,
    target_layout: str,
    target_mode: str,
    target_out: str,
    explicit_res: str | None,
    explicit_hz: float | None,
    explicit_scale: float | None,
) -> list[str]:
    ordered = _order_monitors_with_primary(monitors, target_primary)
    active_mons, disabled_names = _filter_monitors_for_mode(ordered, target_mode)
    pos_input: list[dict[str, Any]] = []
    for m in ordered:
        oc = outputs_cfg.get(m["name"], {})
        cand_res = str(oc.get("resolution") or m["resolution"])
        known = set((m.get("hz_by_res") or {}).keys()) | set(m.get("resolutions") or [])
        eff_res = cand_res if (not known or cand_res in known) else str(m["resolution"])
        eff_scale = oc.get("scale") if oc.get("scale") not in (None, "") else m.get("scale", 1.0)
        pos_input.append({"name": m["name"], "resolution": eff_res, "scale": eff_scale})
    pos_map = {n: (px, py) for n, px, py in compute_monitor_layout_positions(pos_input, target_layout, target_mode, target_primary)}

    cmd_args: list[str] = [wlr_bin]
    for m in ordered:
        m_name = str(m["name"])
        if m_name in disabled_names:
            if m.get("enabled", True):
                cmd_args += ["--output", m_name, "--off"]
            continue
        oc = outputs_cfg.get(m_name, {})
        cur_res = str(m.get("resolution") or "1920x1080")
        cur_hz = m.get("current_hz")
        cur_scale = float(m.get("scale") or 1.0)
        was_enabled = bool(m.get("enabled", True))
        is_edited = bool(target_out and m_name == target_out)

        desired_res = str(oc.get("resolution") or cur_res)
        known_res = set((m.get("hz_by_res") or {}).keys()) | set(m.get("resolutions") or [])
        if known_res and desired_res not in known_res:
            desired_res = cur_res
        desired_hz_raw = oc.get("refresh_hz")
        desired_hz = float(desired_hz_raw) if desired_hz_raw not in (None, "") else None
        desired_scale = float(oc.get("scale")) if oc.get("scale") not in (None, "") else cur_scale

        cmd_args += ["--output", m_name, "--on"]

        # So envia --mode para o monitor editado, reativado ou cujo modo atual diverge do salvo
        mode_differs = desired_res != cur_res or (
            desired_hz is not None and (cur_hz is None or abs(float(cur_hz) - desired_hz) > 0.5)
        )
        if (is_edited and (explicit_res is not None or explicit_hz is not None)) or not was_enabled or mode_differs:
            mode_str = _pick_exact_mode_str(m, desired_res, desired_hz)
            if mode_str:
                cmd_args += ["--mode", mode_str]

        if (is_edited and explicit_scale is not None) or not was_enabled or abs(cur_scale - desired_scale) > 0.02:
            cmd_args += ["--scale", f"{desired_scale:g}"]

        if m_name in pos_map:
            px, py = pos_map[m_name]
            cmd_args += ["--pos", f"{px},{py}"]
    return cmd_args


def _build_sway_output_cmds(
    monitors: list[dict[str, Any]],
    outputs_cfg: dict[str, dict[str, Any]],
    target_primary: str,
    target_layout: str,
    target_mode: str,
    target_out: str,
    explicit_res: str | None,
    explicit_hz: float | None,
    explicit_scale: float | None,
    explicit_vrr: bool | None = None,
) -> list[str]:
    ordered = _order_monitors_with_primary(monitors, target_primary)
    _, disabled_names = _filter_monitors_for_mode(ordered, target_mode)
    pos_input: list[dict[str, Any]] = []
    for m in ordered:
        oc = outputs_cfg.get(m["name"], {})
        cand_res = str(oc.get("resolution") or m["resolution"])
        known = set((m.get("hz_by_res") or {}).keys()) | set(m.get("resolutions") or [])
        eff_res = cand_res if (not known or cand_res in known) else str(m["resolution"])
        eff_scale = oc.get("scale") if oc.get("scale") not in (None, "") else m.get("scale", 1.0)
        pos_input.append({"name": m["name"], "resolution": eff_res, "scale": eff_scale})
    pos_map = {n: (px, py) for n, px, py in compute_monitor_layout_positions(pos_input, target_layout, target_mode, target_primary)}

    cmds: list[str] = []
    for m in ordered:
        m_name = str(m["name"])
        if m_name in disabled_names:
            if m.get("enabled", True):
                cmds.append(f'output "{m_name}" disable')
            continue
        oc = outputs_cfg.get(m_name, {})
        cur_res = str(m.get("resolution") or "1920x1080")
        cur_hz = m.get("current_hz")
        cur_scale = float(m.get("scale") or 1.0)
        cur_vrr = bool(m.get("vrr", False))
        was_enabled = bool(m.get("enabled", True))
        is_edited = bool(target_out and m_name == target_out)

        desired_res = str(oc.get("resolution") or cur_res)
        known_res = set((m.get("hz_by_res") or {}).keys()) | set(m.get("resolutions") or [])
        if known_res and desired_res not in known_res:
            desired_res = cur_res
        desired_hz_raw = oc.get("refresh_hz")
        desired_hz = float(desired_hz_raw) if desired_hz_raw not in (None, "") else None
        desired_scale = float(oc.get("scale")) if oc.get("scale") not in (None, "") else cur_scale
        desired_vrr = bool(oc.get("vrr", cur_vrr))

        parts = [f'output "{m_name}"', "enable"]
        mode_differs = desired_res != cur_res or (
            desired_hz is not None and (cur_hz is None or abs(float(cur_hz) - desired_hz) > 0.5)
        )
        if (is_edited and (explicit_res is not None or explicit_hz is not None)) or not was_enabled or mode_differs:
            mode_str = _pick_exact_mode_str(m, desired_res, desired_hz)
            if mode_str:
                parts.append(f"mode {mode_str}")
        if (is_edited and explicit_scale is not None) or not was_enabled or abs(cur_scale - desired_scale) > 0.02:
            parts.append(f"scale {desired_scale:g}")
        if m_name in pos_map:
            px, py = pos_map[m_name]
            parts.append(f"pos {px} {py}")
        if (is_edited and explicit_vrr is not None) or cur_vrr != desired_vrr:
            parts.append("adaptive_sync on" if desired_vrr else "adaptive_sync off")
        cmds.append(" ".join(parts))
    return cmds


def apply_display_cfg(
    resolution: str | None,
    refresh_hz: float | None,
    layout: str | None = None,
    output: str | None = None,
    scale: float | None = None,
    mode: str | None = None,
    primary: str | None = None,
    vrr: bool | None = None,
) -> tuple[bool, str]:
    info = get_display_info()
    monitors = info.get("monitors") or []
    existing_cfg = _load_display_cfg()
    outputs_cfg: dict[str, dict[str, Any]] = {}
    if isinstance(existing_cfg.get("outputs"), dict):
        for k, v in existing_cfg["outputs"].items():
            if isinstance(v, dict):
                outputs_cfg[str(k)] = dict(v)

    valid_names = {str(m["name"]) for m in monitors}
    target_out = (output or info.get("primary") or info.get("connector") or "").strip()
    if target_out and target_out == "N/D":
        target_out = ""
    if valid_names and target_out and target_out not in valid_names:
        return False, f"Monitor desconhecido: {target_out}"

    target_primary = (primary or str(existing_cfg.get("primary") or info.get("primary") or target_out)).strip()
    if valid_names and target_primary not in valid_names:
        target_primary = info.get("primary") or target_out

    target_layout = (layout or str(existing_cfg.get("layout") or "right")).strip().lower()
    if target_layout not in ("above", "below", "left", "right"):
        return False, "Posição inválida (use above, below, left ou right)."

    target_mode = (mode or str(existing_cfg.get("mode") or "extend")).strip().lower()
    if target_mode not in ("extend", "mirror", "internal", "external"):
        return False, "Modo inválido (use extend, mirror, internal ou external)."

    target_res = (resolution or "").strip() or None
    if target_res and not re.match(r"^\d+x\d+$", target_res):
        return False, "Resolução inválida (use ex.: 1920x1080)."

    hz_num: float | None = None
    if refresh_hz is not None:
        try:
            hz_num = round(float(refresh_hz), 2)
        except (TypeError, ValueError):
            return False, "Taxa de atualização (Hz) inválida."
        if not (24 <= hz_num <= 500):
            return False, "Taxa de atualização fora da faixa suportada (24–500 Hz)."

    scale_num: float | None = None
    if scale is not None:
        try:
            scale_num = round(float(scale), 2)
        except (TypeError, ValueError):
            return False, "Escala inválida."
        if not (0.5 <= scale_num <= 3.0):
            return False, "Use uma escala entre 0.5 e 3.0."

    # Evita armadilha: se editar explicitamente um monitor desativado pelo modo atual, volta para extend
    mode_auto_switched = False
    if mode is None and target_out and monitors:
        edited_any = target_res is not None or hz_num is not None or scale_num is not None or vrr is not None
        if edited_any:
            _, cur_disabled = _filter_monitors_for_mode(_order_monitors_with_primary(monitors, target_primary), target_mode)
            if target_out in cur_disabled:
                target_mode = "extend"
                mode_auto_switched = True

    if target_out:
        out_entry = dict(outputs_cfg.get(target_out, {}))
        if target_res:
            out_entry["resolution"] = target_res
        if hz_num is not None:
            out_entry["refresh_hz"] = hz_num
        if scale_num is not None:
            out_entry["scale"] = scale_num
        if vrr is not None:
            out_entry["vrr"] = bool(vrr)
        if out_entry:
            outputs_cfg[target_out] = out_entry

    # Nunca vaza resolucao/Hz de monitor secundario para as chaves globais do monitor principal
    prim_info = next((m for m in monitors if m["name"] == target_primary), {})
    prim_cfg = outputs_cfg.get(target_primary, {})
    top_res = prim_cfg.get("resolution") or prim_info.get("resolution") or existing_cfg.get("resolution") or "1920x1080"
    top_hz = prim_cfg.get("refresh_hz") if prim_cfg.get("refresh_hz") not in (None, "") else existing_cfg.get("refresh_hz")
    if target_out == target_primary and hz_num is not None:
        top_hz = hz_num

    CFG_DIR.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "resolution": top_res,
        "layout": target_layout,
        "mode": target_mode,
        "primary": target_primary,
        "outputs": outputs_cfg,
    }
    if top_hz is not None:
        payload["refresh_hz"] = top_hz
    DISPLAY_CFG_FILE.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    cfg_script = Path(__file__).resolve().parent.parent / "scripts" / "configure-display.sh"
    if cfg_script.is_file():
        boot_vm = AUTOSTART_VM_FILE.read_text(encoding="utf-8").strip() if AUTOSTART_VM_FILE.exists() else "mac"
        args = ["bash", str(cfg_script), "--write-rc"]
        if boot_vm and all(c.isalnum() or c in "-_" for c in boot_vm):
            args += ["--sync-vm", boot_vm]
        subprocess.run(args, env=ENV, check=False, timeout=8)

    applied_live = False
    live_error = ""
    sway_bin = shutil.which("swaymsg", path=ENV["PATH"])
    senv = _detect_sway_env()
    if sway_bin and senv.get("SWAYSOCK") and monitors:
        sway_cmds = _build_sway_output_cmds(
            monitors=monitors,
            outputs_cfg=outputs_cfg,
            target_primary=target_primary,
            target_layout=target_layout,
            target_mode=target_mode,
            target_out=target_out,
            explicit_res=target_res,
            explicit_hz=hz_num,
            explicit_scale=scale_num,
            explicit_vrr=vrr,
        )
        all_ok = True
        errs: list[str] = []
        for scmd in sway_cmds:
            res = subprocess.run([sway_bin, scmd], env=senv, capture_output=True, text=True, timeout=6, check=False)
            if res.returncode != 0:
                all_ok = False
                errs.append((res.stderr or res.stdout or f"exit {res.returncode}").strip())
        if sway_cmds and all_ok:
            applied_live = True
        elif errs:
            live_error = "; ".join(errs)
    else:
        wlr_bin = shutil.which("wlr-randr", path=ENV["PATH"])
        wenv = _detect_wayland_env()
        if wlr_bin and wenv.get("WAYLAND_DISPLAY") and monitors:
            cmd_args = _build_wlr_randr_args(
                wlr_bin=wlr_bin,
                monitors=monitors,
                outputs_cfg=outputs_cfg,
                target_primary=target_primary,
                target_layout=target_layout,
                target_mode=target_mode,
                target_out=target_out,
                explicit_res=target_res,
                explicit_hz=hz_num,
                explicit_scale=scale_num,
            )
            if len(cmd_args) > 1:
                res = subprocess.run(
                    cmd_args,
                    env=wenv,
                    capture_output=True,
                    text=True,
                    timeout=6,
                    check=False,
                )
                if res.returncode == 0:
                    applied_live = True
                else:
                    live_error = (res.stderr or res.stdout or f"exit {res.returncode}").strip()

    parts = []
    if target_out:
        parts.append(target_out)
    if target_res:
        parts.append(target_res)
    if hz_num is not None:
        parts.append(f"{hz_num:g} Hz")
    if scale_num is not None:
        parts.append(f"{scale_num:g}x")
    if vrr is not None:
        parts.append("VRR ligado" if vrr else "VRR desligado")
    if mode or mode_auto_switched:
        mode_lbl = {"extend": "Estender", "mirror": "Espelhar", "internal": "Só interna", "external": "Só externa"}
        parts.append(f"modo: {mode_lbl.get(target_mode, target_mode)}" if mode_auto_switched else mode_lbl.get(target_mode, target_mode))
    if layout:
        lay_lbl = {"above": "acima", "below": "abaixo", "left": "à esquerda", "right": "à direita"}
        parts.append(f"externa {lay_lbl.get(target_layout, target_layout)}")
    if primary:
        parts.append(f"principal: {target_primary}")
    summary = " · ".join(parts) or "Configuração de monitores atualizada"
    if live_error:
        tool_name = "swaymsg" if (sway_bin and senv.get("SWAYSOCK")) else "wlr-randr"
        return False, f"Salvo ({summary}), mas o {tool_name} recusou aplicar ao vivo: {live_error}"
    if applied_live:
        return True, f"Aplicado ao vivo: {summary}."
    return True, f"Salvo ({summary}). Será aplicado ao abrir o painel ou a VM."


FORWARD_PRESETS: dict[str, dict[str, Any]] = {
    "deskflow": {
        "id": "deskflow",
        "label": "Deskflow (mouse/teclado)",
        "desc": "Compartilhe mouse e teclado entre PCs/Macs sem túnel SSH.",
        "specs": ["tcp:0.0.0.0:24800-:24800"],
        "addr_tpl": "{ip}:24800",
    },
    "localsend": {
        "id": "localsend",
        "label": "LocalSend (arquivos)",
        "desc": "Envio rápido de arquivos na rede local (alternativa ao AirDrop).",
        "specs": ["tcp:0.0.0.0:53317-:53317", "udp:0.0.0.0:53317-:53317"],
        "addr_tpl": "{ip}:53317",
    },
    "smb": {
        "id": "smb",
        "label": "SMB (pastas compartilhadas)",
        "desc": "Acesso a arquivos do macOS na rede (porta sem root 1445 → 445).",
        "specs": ["tcp:0.0.0.0:1445-:445"],
        "addr_tpl": "smb://{ip}:1445",
    },
}


def _get_host_lan_ip() -> str:
    out = run_quick(["hostname", "-I"], timeout=3)
    for tok in out.split():
        if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", tok) and not tok.startswith("127."):
            return tok
    return "IP_DO_HOST"


def _format_forward_spec(entry: dict[str, Any]) -> str | None:
    try:
        hp = int(entry["host_port"])
        gp = int(entry["guest_port"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (1 <= hp <= 65535 and 1 <= gp <= 65535):
        return None
    proto = str(entry.get("protocol") or "tcp").strip().lower()
    if proto not in ("tcp", "udp"):
        proto = "tcp"
    bind_raw = str(entry.get("bind") or "loopback").strip().lower()
    bind = "0.0.0.0" if bind_raw in ("all", "0.0.0.0") else "127.0.0.1"
    ga = str(entry.get("guest_addr") or "").strip()
    return f"{proto}:{bind}:{hp}-{ga}:{gp}"


def _read_vm_forward_specs(vm: str) -> list[str]:
    cfg_path = VMS_DIR / vm / "vm.toml"
    if not cfg_path.is_file():
        return []
    raw_cfg = cfg_path.read_text(encoding="utf-8", errors="replace")
    specs: list[str] = []
    if tomllib is not None:
        try:
            parsed = tomllib.loads(raw_cfg)
            net = parsed.get("network") if isinstance(parsed.get("network"), dict) else {}
            fwds = net.get("forwards")
            if isinstance(fwds, list):
                for item in fwds:
                    if isinstance(item, dict):
                        s = _format_forward_spec(item)
                        if s and s not in specs:
                            specs.append(s)
                    elif isinstance(item, str) and item.strip():
                        if item.strip() not in specs:
                            specs.append(item.strip())
        except Exception:
            pass
    else:
        for block in re.findall(r"\[\[network\.forwards\]\](.*?)(?=\n\[|\Z)", raw_cfg, flags=re.DOTALL):
            d: dict[str, str] = {}
            for line in block.splitlines():
                m = re.match(r'\s*([a-z_]+)\s*=\s*"?([^"\s#]+)"?', line)
                if m:
                    d[m.group(1)] = m.group(2)
            s = _format_forward_spec(d)
            if s and s not in specs:
                specs.append(s)
    return specs


def compute_updated_forwards(current_specs: list[str], preset_id: str, enabled: bool) -> list[str]:
    preset = FORWARD_PRESETS.get(preset_id)
    if not preset:
        return list(current_specs)
    target_specs = list(preset["specs"])
    result = [s for s in current_specs if s not in target_specs]
    if enabled:
        for ts in target_specs:
            if ts not in result:
                result.append(ts)
    return result


def get_vm_forwards_info(vm: str) -> dict[str, Any]:
    host_ip = _get_host_lan_ip()
    cur_specs = _read_vm_forward_specs(vm)
    cur_set = set(cur_specs)
    known_all: set[str] = set()
    presets_out: list[dict[str, Any]] = []
    for p in FORWARD_PRESETS.values():
        p_specs = list(p["specs"])
        known_all.update(p_specs)
        presets_out.append(
            {
                "id": p["id"],
                "label": p["label"],
                "desc": p["desc"],
                "specs": p_specs,
                "enabled": all(s in cur_set for s in p_specs),
                "connect_addr": p["addr_tpl"].format(ip=host_ip),
            }
        )
    custom = [s for s in cur_specs if s not in known_all]
    return {
        "vm": vm,
        "host_ip": host_ip,
        "presets": presets_out,
        "custom_forwards": custom,
        "raw_forwards": cur_specs,
    }


def parse_bt_sharing_status(raw: str) -> tuple[bool | None, str]:
    txt = " ".join((raw or "").split())
    if not txt:
        return None, ""
    airdrop = ""
    if "AirDrop:" in txt:
        bt_part, airdrop = txt.split("AirDrop:", 1)
        airdrop = airdrop.strip()
    else:
        bt_part = txt
    low = bt_part.lower()
    if "not installed" in low or "isn't installed" in low or "nao instalado" in low:
        bt_installed: bool | None = False
    elif "installed" in low or "running" in low or "active" in low:
        bt_installed = True
    else:
        bt_installed = None
    return bt_installed, airdrop


def get_vm_wireless_info(vm: str) -> dict[str, Any]:
    cfg_path = VMS_DIR / vm / "vm.toml"
    enabled = False
    if cfg_path.is_file():
        raw_cfg = cfg_path.read_text(encoding="utf-8", errors="replace")
        if tomllib is not None:
            try:
                parsed = tomllib.loads(raw_cfg)
                # No reims-ctl (vm.rs), `wireless = true` fica na raiz do vm.toml
                if "wireless" in parsed:
                    enabled = bool(parsed.get("wireless", False))
                else:
                    net = parsed.get("network") if isinstance(parsed.get("network"), dict) else {}
                    enabled = bool(net.get("wireless", False))
            except Exception:
                pass
        else:
            m = re.search(r"^\s*wireless\s*=\s*(true|false)\b", raw_cfg, flags=re.IGNORECASE | re.MULTILINE)
            if m:
                enabled = m.group(1).lower() == "true"
    bt_status = ""
    bt_installed: bool | None = None
    airdrop_status = ""
    reims_bin = shutil.which("reims-ctl", path=ENV["PATH"])
    if reims_bin:
        bt_status = run_quick([reims_bin, "bluetooth-sharing"], timeout=5)
        bt_installed, airdrop_status = parse_bt_sharing_status(bt_status)
    return {
        "vm": vm,
        "enabled": enabled,
        "bt_installed": bt_installed,
        "bt_sharing_status": bt_status,
        "airdrop_status": airdrop_status,
        "supported_macos": "macOS 15.7.9–15.8.5 e 26.6.1–26.7.5 (Wi-Fi/BT/AirDrop em x86-64)",
    }


def get_gpu_name() -> str:
    if _GPU_CACHE["name"]:
        return _GPU_CACHE["name"]
    out = run_quick(["vulkaninfo", "--summary"], timeout=5)
    for line in out.splitlines():
        if "deviceName" in line and "llvmpipe" not in line.lower():
            _GPU_CACHE["name"] = line.split("=", 1)[-1].strip()
            return _GPU_CACHE["name"]
    out = run_quick(["lspci"], timeout=4)
    for line in out.splitlines():
        if any(tag in line for tag in ("VGA compatible controller", "Display controller")):
            _GPU_CACHE["name"] = line.split(":", 2)[-1].strip()
            return _GPU_CACHE["name"]
    return "GPU não detectada"


def get_hw_recommendation() -> dict[str, Any]:
    threads = os.cpu_count() or 4
    ram = get_ram_info()
    total_gb = float(ram.get("total_gb", 8) or 8)
    gpu_low = get_gpu_name().lower()
    rec_cpus = max(2, min(threads - 2 if threads > 4 else threads, max(4, threads // 2)))
    rec_ram = max(4, min(int(total_gb * 0.65), max(4, int(total_gb) - 3))) if total_gb >= 6 else 4
    if any(k in gpu_low for k in ("nvidia", "geforce", "rtx", "gtx", "radeon", "rx ")):
        os_note = "GPU dedicada detectada — Sequoia e Tahoe funcionam muito bem!"
    else:
        os_note = "iGPU detectada — macOS Sequoia (15) entrega a melhor fluidez."
    return {"cpus": rec_cpus, "ram_gb": rec_ram, "os_note": os_note}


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


_DIR_SIZE_CACHE: dict[str, tuple[float, str]] = {}
_TEMPS_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_VM_LIST_CACHE: dict[str, Any] = {"ts": 0.0, "text": ""}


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


def list_vms_structured(vm_list_text: str) -> list[dict[str, Any]]:
    vms: list[dict[str, Any]] = []
    if not VMS_DIR.exists():
        return vms

    lower_lines = vm_list_text.lower().splitlines()
    for entry in sorted(VMS_DIR.iterdir()):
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
    vm: str, cpus: int, ram_gb: int, resolution: str = "", borderless: bool | None = None
) -> tuple[bool, str]:
    cfg_path = VMS_DIR / vm / "vm.toml"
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


POWER_SUPPLY_DIR = Path("/sys/class/power_supply")


def get_battery_info() -> dict[str, Any]:
    ps_dir = POWER_SUPPLY_DIR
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


CPU_POLICY_DIR = Path("/sys/devices/system/cpu")


def sync_cpu_epp_for_profile(profile: str) -> str | None:
    """Sincroniza energy_performance_preference (Intel/AMD pstate) com platform_profile."""
    epp_map = {
        "quiet": ("balance_power", "power"),
        "low-power": ("power", "balance_power"),
        "balanced": ("balance_performance", "default"),
        "balanced-performance": ("balance_performance", "performance"),
        "performance": ("performance", "balance_performance"),
    }
    prefs = epp_map.get(profile.strip().lower())
    if not prefs or not CPU_POLICY_DIR.is_dir():
        return None
    applied: str | None = None
    for epp_file in sorted(CPU_POLICY_DIR.glob("cpu*/cpufreq/energy_performance_preference")):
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


def get_temps() -> dict[str, Any]:
    now = time.time()
    if _TEMPS_CACHE["data"] is not None and (now - _TEMPS_CACHE["ts"]) < 5.0:
        return dict(_TEMPS_CACHE["data"])
    cpu_c: int | None = None
    gpu_c: int | None = None
    # CPU via thermal_zone / hwmon (coretemp / k10temp / x86_pkg_temp)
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
    if shutil.which("nvidia-smi", path=ENV["PATH"]):
        out = run_quick(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"], timeout=3)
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


def list_vulkan_icds() -> dict[str, Any]:
    icd_dir = Path("/usr/share/vulkan/icd.d")
    icds = [{"path": str(p), "label": p.name} for p in sorted(icd_dir.glob("*.json"))] if icd_dir.exists() else []
    selected = VK_ICD_FILE.read_text(encoding="utf-8").strip() if VK_ICD_FILE.exists() else "auto"
    return {"selected": selected or "auto", "icds": icds}


def play_test_chime() -> tuple[bool, str]:
    """Gera um chime estereo suave (0.45s, C5 -> E5 -> G5) e toca via paplay/aplay."""
    player = shutil.which("paplay", path=ENV["PATH"]) or shutil.which("aplay", path=ENV["PATH"])
    if not player:
        return False, "Instale pulseaudio-utils (paplay) ou alsa-utils (aplay)."
    sr = 48000
    dur = 0.45
    n_frames = int(sr * dur)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n_frames):
            t = i / sr
            freq = 523.25 if t < 0.14 else (659.25 if t < 0.28 else 783.99)
            env = min(1.0, (t % 0.14) / 0.012) * math.exp(-7.0 * (t % 0.14 if t < 0.28 else max(0.0, t - 0.28)))
            val = int(max(-1.0, min(1.0, math.sin(2.0 * math.pi * freq * t) * 0.28 * env)) * 32767)
            frames.extend(struct.pack("<hh", val, val))
        wf.writeframes(bytes(frames))
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tf.write(buf.getvalue())
            tmp_path = tf.name
        res = subprocess.run([player, tmp_path], env=ENV, capture_output=True, text=True, timeout=6, check=False)
        if res.returncode != 0:
            return False, f"Falha ao reproduzir: {(res.stderr or res.stdout).strip()}"
        return True, "Chime de teste reproduzido!"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    finally:
        if tmp_path and Path(tmp_path).exists():
            try:
                Path(tmp_path).unlink()
            except OSError:
                pass


def get_quantum() -> int:
    if PIPEWIRE_LATENCY_CONF.exists():
        try:
            m = re.search(r"default\.clock\.quantum\s*=\s*(\d+)", PIPEWIRE_LATENCY_CONF.read_text(encoding="utf-8"))
            if m:
                return int(m.group(1))
        except OSError:
            pass
    return 256


def _pin_pipewire_quantum(quantum: int) -> None:
    pw_meta = shutil.which("pw-metadata", path=ENV["PATH"])
    if pw_meta:
        run_quick([pw_meta, "-n", "settings", "0", "clock.force-quantum", str(quantum)], timeout=4)
        run_quick([pw_meta, "-n", "settings", "0", "clock.force-rate", "48000"], timeout=4)


def _move_active_streams_to_sink(sink_name: str) -> None:
    pactl = shutil.which("pactl", path=ENV["PATH"])
    if not pactl:
        return
    run_quick([pactl, "set-default-sink", sink_name], timeout=4)
    out = run_quick([pactl, "list", "short", "sink-inputs"], timeout=4)
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0].isdigit():
            run_quick([pactl, "move-sink-input", parts[0], sink_name], timeout=4)


def set_quantum(quantum: int) -> tuple[bool, str]:
    if quantum not in (128, 256, 512, 1024):
        return False, "Quantum invalido (use 128, 256, 512 ou 1024)."
    min_q = max(64, quantum // 2)
    max_q = quantum
    PIPEWIRE_LATENCY_CONF.parent.mkdir(parents=True, exist_ok=True)
    PIPEWIRE_LATENCY_CONF.write_text(
        f"""context.properties = {{
  default.clock.rate          = 48000
  default.clock.allowed-rates = [ 44100 48000 ]
  default.clock.quantum       = {quantum}
  default.clock.min-quantum   = {min_q}
  default.clock.max-quantum   = {max_q}
}}
""",
        encoding="utf-8",
    )
    # Mantem o filtro EQ sincronizado com o mesmo quantum (evita delay extra)
    eq = load_eq_state()
    if eq["enabled"] and any(g != 0 for g in eq["gains"]):
        return write_pipewire_eq(True, eq["gains"])
    res = subprocess.run(
        ["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"],
        env=ENV, capture_output=True, text=True, timeout=15, check=False,
    )
    if res.returncode != 0:
        return False, f"Salvo, mas falhou ao reiniciar PipeWire: {(res.stderr or res.stdout).strip()}"
    time.sleep(0.5)
    _pin_pipewire_quantum(quantum)
    return True, f"Latência ajustada para quantum {quantum}!"


def record_history(cpu_pct: int, ram_pct: int, temp_c: int | None) -> dict[str, list[int]]:
    with HIST_LOCK:
        for k, v in (("cpu", cpu_pct), ("ram", ram_pct), ("temp", temp_c if temp_c is not None else 0)):
            arr = METRICS_HISTORY[k]
            arr.append(int(v))
            if len(arr) > 30:
                del arr[:-30]
        return {k: list(v) for k, v in METRICS_HISTORY.items()}


def load_custom_presets() -> dict[str, list[int]]:
    if EQ_CUSTOM_PRESETS_FILE.exists():
        try:
            raw = json.loads(EQ_CUSTOM_PRESETS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                out: dict[str, list[int]] = {}
                for k, v in raw.items():
                    if isinstance(v, list) and len(v) == 5:
                        out[str(k)[:24]] = [max(-12, min(12, int(x))) for x in v]
                return out
        except Exception:
            pass
    return {}


def save_custom_presets(presets: dict[str, list[int]]) -> None:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    EQ_CUSTOM_PRESETS_FILE.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")


def list_snapshots(vm: str) -> list[dict[str, str]]:
    disk = VMS_DIR / vm / "disk.qcow2"
    if not disk.exists():
        return []
    out = run_quick(["qemu-img", "snapshot", "-l", str(disk)], timeout=8)
    snaps: list[dict[str, str]] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0].isdigit():
            snaps.append({"id": parts[0], "tag": parts[1], "size": parts[2] + (f" {parts[3]}" if parts[3].endswith("B") else "")})
    return snaps


def is_pin_enabled() -> bool:
    return AUTH_STORE.is_enabled()


def verify_pin(pin: str, username: str = "") -> bool:
    return AUTH_STORE.verify(pin, username=username)


def set_pin_value(pin: str, username: str = "") -> None:
    AUTH_STORE.set_credentials(pin, username=username)


def get_boot_mode() -> str:
    if BOOT_MODE_FILE.exists():
        val = BOOT_MODE_FILE.read_text(encoding="utf-8").strip().lower()
        if val in ("panel", "cli", "bash"):
            return val
    return "cli" if AUTO_CLI_FLAG.exists() else "bash"


def _run_nmcli(nmcli: str, args: list[str], timeout: int = 12) -> tuple[int, str, str]:
    nm_env = ENV.copy()
    nm_env["LC_ALL"] = "C"
    nm_env["LANG"] = "C"
    try:
        res = subprocess.run(
            [nmcli, *args],
            env=nm_env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def get_wifi_info(rescan: bool = False) -> dict[str, Any]:
    nmcli = shutil.which("nmcli", path=ENV["PATH"])
    if not nmcli:
        return {"available": False, "error": "Instale network-manager (nmcli)", "active_ssid": "", "networks": []}

    # Verifica se existe placa Wi-Fi e se ela está gerenciada pelo NetworkManager
    d_rc, d_out, d_err = _run_nmcli(nmcli, ["-t", "-f", "DEVICE,TYPE,STATE", "dev"], timeout=6)
    wifi_devs: list[tuple[str, str]] = []
    if d_rc == 0:
        for line in d_out.splitlines():
            parts = re.split(r"(?<!\\):", line)
            if len(parts) >= 3 and parts[1].strip() == "wifi":
                wifi_devs.append((parts[0].strip(), parts[2].strip()))
    if d_rc != 0 and ("not running" in d_err.lower() or "could not" in d_err.lower()):
        return {"available": False, "error": f"NetworkManager inativo: {d_err}", "active_ssid": "", "networks": []}
    if d_rc == 0 and not wifi_devs:
        return {"available": True, "active_ssid": "", "networks": [], "error": "Nenhuma interface Wi-Fi detectada neste host."}
    if wifi_devs and all("unmanaged" in st.lower() for _, st in wifi_devs):
        return {
            "available": True,
            "active_ssid": "",
            "networks": [],
            "error": "Wi-Fi não gerenciado pelo NetworkManager (em uso por /etc/network/interfaces). Rode: bash ~/reims-book/scripts/enable-wifi-nm.sh --yes",
        }
    if wifi_devs and all("unavailable" in st.lower() or "indispon" in st.lower() or "não disponível" in st.lower() for _, st in wifi_devs):
        return {
            "available": True,
            "active_ssid": "",
            "networks": [],
            "error": "Wi-Fi indisponível no NetworkManager (provável conflito com wpa_supplicant do ifupdown ou rfkill). Rode: bash ~/reims-book/scripts/enable-wifi-nm.sh --yes",
        }

    scan_err = ""
    raw = ""
    rc = 0
    if rescan:
        rc, raw, scan_err = _run_nmcli(
            nmcli,
            ["-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "yes"],
            timeout=15,
        )
        # Alguns drivers/serviços systemd falham no rescan ativo; cai para o cache existente
        if rc != 0 or not raw:
            rc2, raw2, err2 = _run_nmcli(
                nmcli,
                ["-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "no"],
                timeout=8,
            )
            if raw2:
                raw = raw2
                rc = rc2
            elif err2 and not scan_err:
                scan_err = err2
    else:
        rc, raw, scan_err = _run_nmcli(
            nmcli,
            ["-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "no"],
            timeout=8,
        )
        if rc == 0 and not raw:
            rc, raw, scan_err = _run_nmcli(
                nmcli,
                ["-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "yes"],
                timeout=15,
            )

    best: dict[str, dict[str, Any]] = {}
    active_ssid = ""
    for line in raw.splitlines():
        parts = [p.replace(r"\:", ":").replace(r"\\", "\\") for p in re.split(r"(?<!\\):", line)]
        if len(parts) < 4:
            continue
        is_active = parts[0].strip().lower() in ("yes", "sim")
        ssid = parts[1].strip()
        if not ssid:
            continue
        try:
            sig = int(parts[2].strip())
        except ValueError:
            sig = 0
        sec = ":".join(parts[3:]).strip()
        if sec == "--":
            sec = ""
        if is_active:
            active_ssid = ssid
        prev = best.get(ssid)
        if not prev or is_active or (not prev["active"] and sig > prev["signal"]):
            best[ssid] = {"ssid": ssid, "signal": sig, "security": sec, "active": is_active}

    nets = sorted(best.values(), key=lambda x: (not x["active"], -x["signal"]))
    resp: dict[str, Any] = {"available": True, "active_ssid": active_ssid, "networks": nets[:30]}
    if not nets and scan_err:
        resp["error"] = scan_err
    return resp


def connect_wifi_network(ssid: str, password: str) -> tuple[bool, str]:
    nmcli = shutil.which("nmcli", path=ENV["PATH"])
    if not nmcli:
        return False, "nmcli não encontrado (network-manager)"

    args = ["dev", "wifi", "connect", ssid]
    if password:
        args += ["password", password]
    rc, out, err = _run_nmcli(nmcli, args, timeout=25)
    msg = (out + (" " + err if err else "")).strip()
    if rc == 0:
        return True, f"Conectado em '{ssid}'!"

    # Fallback para erro '802-11-wireless-security.key-mgmt: property is missing'
    low = msg.lower()
    if password and ("key-mgmt" in low or "keymgmt" in low or "missing" in low or "faltando" in low):
        wifi_if = ""
        d_rc, d_out, _ = _run_nmcli(nmcli, ["-t", "-f", "DEVICE,TYPE", "dev"], timeout=6)
        if d_rc == 0:
            for line in d_out.splitlines():
                parts = re.split(r"(?<!\\):", line)
                if len(parts) >= 2 and parts[1].strip() == "wifi":
                    wifi_if = parts[0].strip()
                    break
        if wifi_if:
            _run_nmcli(nmcli, ["con", "delete", ssid], timeout=8)
            add_rc, add_out, add_err = _run_nmcli(
                nmcli,
                [
                    "con", "add", "type", "wifi",
                    "ifname", wifi_if,
                    "con-name", ssid,
                    "ssid", ssid,
                    "wifi-sec.key-mgmt", "wpa-psk",
                    "wifi-sec.psk", password,
                ],
                timeout=12,
            )
            if add_rc == 0:
                up_rc, up_out, up_err = _run_nmcli(nmcli, ["con", "up", ssid], timeout=25)
                if up_rc == 0:
                    return True, f"Conectado em '{ssid}'!"
                msg = (up_out + (" " + up_err if up_err else "")).strip() or msg
            else:
                msg = (add_out + (" " + add_err if add_err else "")).strip() or msg

    return False, msg or "Falha ao conectar no Wi-Fi"


def load_eq_state() -> dict[str, Any]:
    if EQ_STATE_FILE.exists():
        try:
            data = json.loads(EQ_STATE_FILE.read_text(encoding="utf-8"))
            gains = [max(-12, min(12, int(x))) for x in data.get("gains", [0, 0, 0, 0, 0])][:5]
            while len(gains) < 5:
                gains.append(0)
            return {"enabled": bool(data.get("enabled", False)), "gains": gains}
        except Exception:
            pass
    return {"enabled": False, "gains": [0, 0, 0, 0, 0]}


def write_pipewire_eq(enabled: bool, gains: list[int]) -> tuple[bool, str]:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    EQ_STATE_FILE.write_text(
        json.dumps({"enabled": enabled, "gains": gains}, indent=2),
        encoding="utf-8",
    )
    PIPEWIRE_EQ_CONF.parent.mkdir(parents=True, exist_ok=True)
    if not enabled or all(g == 0 for g in gains):
        if PIPEWIRE_EQ_CONF.exists():
            PIPEWIRE_EQ_CONF.unlink()
    else:
        q = get_quantum()
        conf = f"""context.modules = [
  {{
    name = libpipewire-module-filter-chain
    args = {{
      node.description = "ReimsBox Equalizer"
      media.name = "ReimsBox Equalizer"
      node.latency = "{q}/48000"
      filter.graph = {{
        nodes = [
          {{ type = builtin name = eq_b1 label = bq_lowshelf  control = {{ "Freq" = 60.0    "Q" = 0.7 "Gain" = {gains[0]:.1f} }} }}
          {{ type = builtin name = eq_b2 label = bq_peaking   control = {{ "Freq" = 250.0   "Q" = 1.0 "Gain" = {gains[1]:.1f} }} }}
          {{ type = builtin name = eq_b3 label = bq_peaking   control = {{ "Freq" = 1000.0  "Q" = 1.0 "Gain" = {gains[2]:.1f} }} }}
          {{ type = builtin name = eq_b4 label = bq_peaking   control = {{ "Freq" = 4000.0  "Q" = 1.0 "Gain" = {gains[3]:.1f} }} }}
          {{ type = builtin name = eq_b5 label = bq_highshelf control = {{ "Freq" = 12000.0 "Q" = 0.7 "Gain" = {gains[4]:.1f} }} }}
        ]
        links = [
          {{ output = "eq_b1:Out" input = "eq_b2:In" }}
          {{ output = "eq_b2:Out" input = "eq_b3:In" }}
          {{ output = "eq_b3:Out" input = "eq_b4:In" }}
          {{ output = "eq_b4:Out" input = "eq_b5:In" }}
        ]
      }}
      audio.rate = 48000
      audio.channels = 2
      audio.position = [ FL FR ]
      capture.props = {{
        node.name = "effect_input.reimsbox_eq"
        media.class = Audio/Sink
        node.latency = "{q}/48000"
      }}
      playback.props = {{
        node.name = "effect_output.reimsbox_eq"
        node.passive = true
        node.latency = "{q}/48000"
      }}
    }}
  }}
]
"""
        PIPEWIRE_EQ_CONF.write_text(conf, encoding="utf-8")

    res = subprocess.run(
        ["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"],
        env=ENV,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0:
        return False, f"Config salva, mas falhou ao reiniciar PipeWire: {(res.stderr or res.stdout).strip()}"
    q = get_quantum()
    time.sleep(0.8)
    _pin_pipewire_quantum(q)
    if enabled and any(g != 0 for g in gains):
        _move_active_streams_to_sink("effect_input.reimsbox_eq")
    return True, f"Equalização aplicada (quantum {q} travado)!"


def scan_audio_plugins() -> dict[str, Any]:
    results: dict[str, Any] = {"ladspa": [], "lv2": [], "vst": [], "vst3": [], "rnnoise_path": ""}
    seen: set[str] = set()

    def _scan(key: str, dirs: list[Path], suffix: str, want_dir: bool) -> None:
        for d in dirs:
            if not d.exists() or not d.is_dir():
                continue
            try:
                for entry in sorted(d.iterdir()):
                    if want_dir and not entry.is_dir():
                        continue
                    if not want_dir and not entry.is_file():
                        continue
                    if not entry.name.lower().endswith(suffix):
                        continue
                    rp = str(entry.resolve())
                    if rp in seen:
                        continue
                    seen.add(rp)
                    item = {"name": entry.name, "path": str(entry)}
                    results[key].append(item)
                    if key == "ladspa" and "rnnoise" in entry.name.lower() and not results["rnnoise_path"]:
                        results["rnnoise_path"] = str(entry)
            except OSError:
                continue

    _scan("ladspa", [Path("/usr/lib/ladspa"), Path("/usr/lib/x86_64-linux-gnu/ladspa"), Path("/usr/local/lib/ladspa"), HOME / ".ladspa"], ".so", False)
    _scan("lv2", [Path("/usr/lib/lv2"), Path("/usr/local/lib/lv2"), HOME / ".lv2"], ".lv2", True)
    _scan("vst", [Path("/usr/lib/vst"), Path("/usr/local/lib/vst"), HOME / ".vst"], ".so", False)
    _scan("vst3", [Path("/usr/lib/vst3"), Path("/usr/local/lib/vst3"), HOME / ".vst3"], ".vst3", True)
    return results


def load_mic_state() -> dict[str, Any]:
    default = {
        "enabled": False,
        "engine": "webrtc",
        "noise": True,
        "aec": False,
        "agc": False,
        "ladspa_path": "",
    }
    if MIC_STATE_FILE.exists():
        try:
            data = json.loads(MIC_STATE_FILE.read_text(encoding="utf-8"))
            eng = str(data.get("engine", "webrtc"))
            if eng not in ("webrtc", "rnnoise"):
                eng = "webrtc"
            return {
                "enabled": bool(data.get("enabled", False)),
                "engine": eng,
                "noise": bool(data.get("noise", True)),
                "aec": bool(data.get("aec", False)),
                "agc": bool(data.get("agc", False)),
                "ladspa_path": str(data.get("ladspa_path", "")),
            }
        except Exception:
            pass
    return default


def write_pipewire_mic_config(
    enabled: bool,
    engine: str,
    noise: bool,
    aec: bool,
    agc: bool,
    ladspa_path: str,
) -> tuple[bool, str]:
    eng = engine if engine in ("webrtc", "rnnoise") else "webrtc"
    if enabled and eng == "rnnoise":
        lp = Path(ladspa_path) if ladspa_path else Path("")
        if not ladspa_path or not lp.exists() or not lp.is_file():
            return False, "Plugin LADSPA (RNNoise) não encontrado. Instale librnnoise_ladspa.so ou use WebRTC nativo."
    if enabled and eng == "webrtc" and not (noise or aec or agc):
        return False, "Ative pelo menos uma opção (ruído, eco ou AGC) ou desligue o filtro."

    CFG_DIR.mkdir(parents=True, exist_ok=True)
    MIC_STATE_FILE.write_text(
        json.dumps(
            {
                "enabled": enabled,
                "engine": eng,
                "noise": noise,
                "aec": aec,
                "agc": agc,
                "ladspa_path": ladspa_path,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    PIPEWIRE_MIC_CONF.parent.mkdir(parents=True, exist_ok=True)

    target_source = ""
    if not enabled:
        if PIPEWIRE_MIC_CONF.exists():
            PIPEWIRE_MIC_CONF.unlink()
    elif eng == "rnnoise":
        safe_path = ladspa_path.replace("\\", "\\\\").replace('"', '\\"')
        conf = f"""context.modules = [
  {{
    name = libpipewire-module-filter-chain
    args = {{
      node.description = "ReimsBox Mic (RNNoise)"
      media.name = "ReimsBox Mic (RNNoise)"
      filter.graph = {{
        nodes = [
          {{
            type = ladspa
            name = rnnoise
            plugin = "{safe_path}"
            label = noise_suppressor_mono
            control = {{
              "VAD Threshold (%)" = 50.0
              "VAD Grace Period (ms)" = 200
              "Retroactive VAD Grace (ms)" = 0
            }}
          }}
        ]
      }}
      audio.position = [ MONO ]
      audio.rate = 48000
      capture.props = {{
        node.name = "effect_input.reimsbox_mic"
        node.passive = true
      }}
      playback.props = {{
        node.name = "effect_output.reimsbox_mic"
        media.class = Audio/Source
      }}
    }}
  }}
]
"""
        PIPEWIRE_MIC_CONF.write_text(conf, encoding="utf-8")
        target_source = "effect_output.reimsbox_mic"
    else:
        b = lambda v: "true" if v else "false"
        conf = f"""context.modules = [
  {{
    name = libpipewire-module-echo-cancel
    args = {{
      library.name = aec/libspa-aec-webrtc
      node.latency = 480/48000
      monitor.mode = {b(aec)}
      aec.args = {{
        webrtc.noise_suppression = {b(noise)}
        webrtc.echo_cancellation = {b(aec)}
        webrtc.gain_control = {b(agc)}
        webrtc.voice_detection = {b(noise)}
      }}
      source.props = {{
        node.name = "reimsbox_mic_clean"
        node.description = "ReimsBox Mic (Sem Ruído)"
      }}
      sink.props = {{
        node.name = "reimsbox_aec_sink"
        node.description = "ReimsBox AEC Monitor"
      }}
    }}
  }}
]
"""
        PIPEWIRE_MIC_CONF.write_text(conf, encoding="utf-8")
        target_source = "reimsbox_mic_clean"

    res = subprocess.run(
        ["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"],
        env=ENV,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0:
        return False, f"Config salva, mas falhou ao reiniciar PipeWire: {(res.stderr or res.stdout).strip()}"
    if target_source:
        pactl = shutil.which("pactl", path=ENV["PATH"])
        if pactl:
            time.sleep(0.8)
            run_quick([pactl, "set-default-source", target_source], timeout=4)
        return True, f"Filtro de microfone ({eng.upper()}) aplicado e definido como padrão!"
    return True, "Filtro de microfone desativado e PipeWire reiniciado."


def get_audio_info() -> dict[str, Any]:
    pactl = shutil.which("pactl", path=ENV["PATH"])
    if not pactl:
        return {
            "available": False,
            "error": "Instale pulseaudio-utils",
            "sinks": [],
            "sources": [],
            "profiles": [],
            "volume": 100,
            "muted": False,
            "mic_volume": 100,
            "mic_muted": False,
            "eq": load_eq_state(),
            "mic": load_mic_state(),
            "plugins": scan_audio_plugins(),
        }

    default_sink = run_quick([pactl, "get-default-sink"], timeout=4).strip()
    vol_out = run_quick([pactl, "get-sink-volume", "@DEFAULT_SINK@"], timeout=4)
    vol_m = re.search(r"(\d+)%", vol_out)
    volume = int(vol_m.group(1)) if vol_m else 100
    mute_out = run_quick([pactl, "get-sink-mute", "@DEFAULT_SINK@"], timeout=4).lower()
    muted = "yes" in mute_out

    default_source = run_quick([pactl, "get-default-source"], timeout=4).strip()
    mvol_out = run_quick([pactl, "get-source-volume", "@DEFAULT_SOURCE@"], timeout=4)
    mvol_m = re.search(r"(\d+)%", mvol_out)
    mic_volume = int(mvol_m.group(1)) if mvol_m else 100
    mmute_out = run_quick([pactl, "get-source-mute", "@DEFAULT_SOURCE@"], timeout=4).lower()
    mic_muted = "yes" in mmute_out

    sinks: list[dict[str, Any]] = []
    sinks_raw = run_quick([pactl, "list", "sinks"], timeout=5)
    cur_name = ""
    cur_desc = ""
    for line in sinks_raw.splitlines():
        st = line.strip()
        if st.startswith("Sink #"):
            if cur_name:
                sinks.append({"name": cur_name, "label": cur_desc or cur_name, "default": cur_name == default_sink})
            cur_name, cur_desc = "", ""
        elif st.startswith("Name:"):
            cur_name = st.split(":", 1)[1].strip()
        elif st.startswith("Description:"):
            cur_desc = st.split(":", 1)[1].strip()
    if cur_name:
        sinks.append({"name": cur_name, "label": cur_desc or cur_name, "default": cur_name == default_sink})

    sources: list[dict[str, Any]] = []
    sources_raw = run_quick([pactl, "list", "sources"], timeout=5)
    cur_name = ""
    cur_desc = ""
    for line in sources_raw.splitlines():
        st = line.strip()
        if st.startswith("Source #"):
            if cur_name and not cur_name.endswith(".monitor"):
                sources.append({"name": cur_name, "label": cur_desc or cur_name, "default": cur_name == default_source})
            cur_name, cur_desc = "", ""
        elif st.startswith("Name:"):
            cur_name = st.split(":", 1)[1].strip()
        elif st.startswith("Description:"):
            cur_desc = st.split(":", 1)[1].strip()
    if cur_name and not cur_name.endswith(".monitor"):
        sources.append({"name": cur_name, "label": cur_desc or cur_name, "default": cur_name == default_source})

    profiles: list[dict[str, Any]] = []
    cards_raw = run_quick([pactl, "list", "cards"], timeout=5)
    cur_card = ""
    active_prof = ""
    in_profiles = False
    card_profs: list[tuple[str, str]] = []

    def _flush_card() -> None:
        for pn, pd in card_profs:
            profiles.append({
                "card": cur_card,
                "name": pn,
                "label": pd,
                "active": pn == active_prof,
            })

    for line in cards_raw.splitlines():
        st = line.strip()
        if st.startswith("Card #"):
            if cur_card:
                _flush_card()
            cur_card, active_prof, in_profiles, card_profs = "", "", False, []
        elif st.startswith("Name:"):
            cur_card = st.split(":", 1)[1].strip()
        elif st == "Profiles:":
            in_profiles = True
        elif st.startswith("Active Profile:"):
            in_profiles = False
            active_prof = st.split(":", 1)[1].strip()
        elif in_profiles and ": " in st and "(sinks:" in st:
            pname, rest = st.split(": ", 1)
            pdesc = rest.split(" (sinks:", 1)[0].strip()
            card_profs.append((pname.strip(), pdesc))
    if cur_card:
        _flush_card()

    return {
        "available": True,
        "volume": volume,
        "muted": muted,
        "mic_volume": mic_volume,
        "mic_muted": mic_muted,
        "sinks": sinks,
        "sources": sources,
        "profiles": profiles,
        "eq": load_eq_state(),
        "mic": load_mic_state(),
        "plugins": scan_audio_plugins(),
        "custom_presets": load_custom_presets(),
        "quantum": get_quantum(),
    }


_UPDATE_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_UPDATE_LOCK = threading.Lock()
_REIMS_ENGINE_CACHE: dict[str, Any] = {"ts": 0.0, "remote": None}
_REIMS_ENGINE_LOCK = threading.Lock()


def _fetch_github_json(url: str, timeout: int = 4) -> Any:
    req = Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "ReimsBox-Panel"})
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310 (URL fixa da API do GitHub)
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def get_reims_engine_info(check_remote: bool = False, force: bool = False) -> dict[str, Any]:
    prebuilt_bin = REIMS_PREBUILT_DIR / "bin" / "reims-ctl"
    prebuilt_ver = REIMS_PREBUILT_DIR / "VERSION"
    prebuilt_installed = prebuilt_bin.is_file() and prebuilt_ver.is_file()
    channel = "stable"
    if prebuilt_installed:
        ch_file = REIMS_PREBUILT_DIR / "update-channel"
        if ch_file.is_file():
            try:
                raw_ch = ch_file.read_text(encoding="utf-8", errors="ignore").strip().lower()
                if raw_ch in ("stable", "nightly"):
                    channel = raw_ch
            except OSError:
                pass

    source_installed = (REIMS_SRC_DIR / ".git").exists()
    source_commit = ""
    if source_installed:
        source_commit = run_quick(["git", "-C", str(REIMS_SRC_DIR), "rev-parse", "--short", "HEAD"], timeout=4).strip()
        if source_commit.startswith("("):
            source_commit = ""

    reims_bin = shutil.which("reims-ctl", path=ENV["PATH"])
    version = ""
    if prebuilt_installed:
        try:
            first_line = prebuilt_ver.read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
            version = first_line
        except (OSError, IndexError):
            version = ""
    if not version and reims_bin:
        out = run_quick([reims_bin, "--version"], timeout=4).strip()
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
        "prebuilt_dir": str(REIMS_PREBUILT_DIR),
        "source_installed": source_installed,
        "source_dir": str(REIMS_SRC_DIR),
        "source_commit": source_commit,
        "remote": remote or {"stable": "", "nightly": "", "master": ""},
    }


def check_reimsbox_update(force: bool = False) -> dict[str, Any]:
    proj = Path(__file__).resolve().parent.parent
    if not (proj / ".git").exists():
        return {"is_git": False, "current": "manual", "behind": 0, "available": False, "latest_msg": ""}
    now = time.time()
    with _UPDATE_LOCK:
        if not force and _UPDATE_CACHE["data"] is not None and (now - _UPDATE_CACHE["ts"]) < 300:
            return dict(_UPDATE_CACHE["data"])
    cur = run_quick(["git", "-C", str(proj), "rev-parse", "--short", "HEAD"], timeout=5).strip()
    if force or (now - _UPDATE_CACHE["ts"]) >= 300:
        run_quick(["git", "-C", str(proj), "fetch", "--quiet"], timeout=12)
    behind_str = run_quick(["git", "-C", str(proj), "rev-list", "--count", "HEAD..@{u}"], timeout=5).strip()
    try:
        behind = int(behind_str)
    except ValueError:
        behind = 0
    latest_msg = ""
    if behind > 0:
        latest_msg = run_quick(["git", "-C", str(proj), "log", "-1", "--format=%s", "@{u}"], timeout=5).strip()
    data = {
        "is_git": True,
        "current": cur or "?",
        "behind": behind,
        "available": behind > 0,
        "latest_msg": latest_msg,
    }
    with _UPDATE_LOCK:
        _UPDATE_CACHE["ts"] = now
        _UPDATE_CACHE["data"] = data
    return dict(data)


def read_log_tail(max_chars: int = 14000) -> str:
    if not LOG_FILE.exists():
        return ""
    try:
        return LOG_FILE.read_text(encoding="utf-8", errors="replace")[-max_chars:]
    except OSError:
        return ""


def start_background_task(
    name: str,
    cmd: list[str],
    extra_env: dict[str, str] | None = None,
    restart_panel_on_ok: bool = False,
) -> tuple[bool, str]:
    with TASK_LOCK:
        if TASK_STATE["running"]:
            return False, f"Já existe uma tarefa em execução: {TASK_STATE['name']}"
        TASK_STATE.update(
            {
                "running": True,
                "name": name,
                "exit_code": None,
                "started_at": int(time.time()),
                "finished_at": None,
            }
        )

    def worker() -> None:
        code = 1
        try:
            proc_env = ENV.copy()
            if extra_env:
                proc_env.update(extra_env)
            with LOG_FILE.open("w", encoding="utf-8") as log:
                log.write(f"$ {' '.join(cmd)}\n\n")
                log.flush()
                proc = subprocess.Popen(
                    cmd,
                    env=proc_env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                code = proc.wait()
        except OSError as exc:
            with LOG_FILE.open("a", encoding="utf-8") as log:
                log.write(f"\nErro ao executar comando: {exc}\n")
        finally:
            with TASK_LOCK:
                TASK_STATE["running"] = False
                TASK_STATE["exit_code"] = code
                TASK_STATE["finished_at"] = int(time.time())
            if restart_panel_on_ok and code == 0:
                time.sleep(0.4)
                # Exit non-zero so systemd Restart=on-failure reloads updated app.py cleanly without sudo
                os._exit(1)

    threading.Thread(target=worker, daemon=True).start()
    return True, "Iniciado"


def start_background_callable(
    name: str,
    fn: Callable[[Callable[[str], None]], Any],
) -> tuple[bool, str]:
    with TASK_LOCK:
        if TASK_STATE["running"]:
            return False, f"Já existe uma tarefa em execução: {TASK_STATE['name']}"
        TASK_STATE.update(
            {
                "running": True,
                "name": name,
                "exit_code": None,
                "started_at": int(time.time()),
                "finished_at": None,
            }
        )

    def worker() -> None:
        code = 1
        log_lock = threading.Lock()

        def emit(msg: str) -> None:
            ts = time.strftime("%H:%M:%S")
            with log_lock:
                try:
                    with LOG_FILE.open("a", encoding="utf-8") as fh:
                        fh.write(f"[{ts}] {msg}\n")
                        fh.flush()
                except OSError:
                    pass

        try:
            with LOG_FILE.open("w", encoding="utf-8") as fh:
                fh.write(f"=== {name} ===\n\n")
            fn(emit)
            code = 0
        except Exception as exc:
            emit(f"ERRO: {exc}")
        finally:
            with TASK_LOCK:
                TASK_STATE["running"] = False
                TASK_STATE["exit_code"] = code
                TASK_STATE["finished_at"] = int(time.time())

    threading.Thread(target=worker, daemon=True).start()
    return True, "Iniciado"


def get_security_status() -> dict[str, Any]:
    cfg = panel_security.load_security_cfg(SECURITY_CFG_FILE)
    listener = HTTPS_CTRL.status() if HTTPS_CTRL is not None else {"running": False, "port": cfg["https_port"], "error": ""}
    cert_path = TLS_DIR / "panel.crt"
    lan_ip = _get_host_lan_ip()
    return {
        "auth": AUTH_STORE.info(),
        "https_enabled": cfg["https_enabled"],
        "https_port": cfg["https_port"],
        "http_local_only": cfg["http_local_only"],
        "https_running": bool(listener["running"]),
        "https_error": str(listener.get("error", "")),
        "cert_exists": cert_path.is_file(),
        "openssl_available": bool(shutil.which("openssl", path=ENV["PATH"])),
        "lan_https_url": f"https://{lan_ip}:{cfg['https_port']}" if lan_ip else f"https://localhost:{cfg['https_port']}",
        "http_port": PORT,
    }


def _host_without_port(host_hdr: str) -> str:
    raw = (host_hdr or "").strip()
    if raw.startswith("[") and "]" in raw:
        return raw.split("]", 1)[0] + "]"
    return raw.split(":", 1)[0] if ":" in raw else (raw or _get_host_lan_ip() or "localhost")


class PanelHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        super().end_headers()

    def _is_https_req(self) -> bool:
        return bool(getattr(self.server, "is_https", False))

    def _client_ip(self) -> str:
        return str(self.client_address[0]) if self.client_address else ""

    def _session_cookie_id(self) -> str:
        cookie_hdr = self.headers.get("Cookie", "")
        if not cookie_hdr:
            return ""
        c = SimpleCookie()
        try:
            c.load(cookie_hdr)
        except Exception:
            return ""
        morsel = c.get("reimsbox_sid")
        return morsel.value if morsel else ""

    def _cookie_header(self, sid: str, max_age: int | None = None) -> str:
        parts = [f"reimsbox_sid={sid}", "Path=/", "HttpOnly", "SameSite=Lax"]
        if self._is_https_req():
            parts.append("Secure")
        if max_age is not None:
            parts.append(f"Max-Age={max_age}")
        return "; ".join(parts)

    def _maybe_redirect_to_https(self) -> bool:
        if self._is_https_req():
            return False
        cfg = panel_security.load_security_cfg(SECURITY_CFG_FILE)
        if not cfg.get("https_enabled") or not cfg.get("http_local_only"):
            return False
        if HTTPS_CTRL is None or not HTTPS_CTRL.is_running():
            return False
        if panel_security.is_local_or_vm_ip(self._client_ip()):
            return False
        host = _host_without_port(self.headers.get("Host", ""))
        target = f"https://{host}:{cfg['https_port']}{self.path}"
        self.send_response(HTTPStatus.FOUND)
        self.send_header("Location", target)
        self.send_header("Content-Length", "0")
        self.end_headers()
        return True

    def send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _is_authed(self) -> bool:
        return AUTH_STORE.is_valid_session(self._session_cookie_id())

    def _read_json(self) -> dict[str, Any] | None:
        length = int(self.headers.get("Content-Length", "0"))
        try:
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return None

    def do_GET(self) -> None:  # noqa: N802
        if self._maybe_redirect_to_https():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/manifest.json":
            manifest = {
                "name": "ReimsBox",
                "short_name": "ReimsBox",
                "description": "Painel leve para VMs macOS (Debian 13 + KVM + Vulkan)",
                "start_url": "/",
                "display": "standalone",
                "background_color": "#141517",
                "theme_color": "#141517",
                "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
            }
            raw = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/manifest+json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/icon.svg":
            logo_file = Path(__file__).resolve().parent.parent / "assets" / "logo.svg"
            if logo_file.is_file():
                svg = logo_file.read_bytes()
            else:
                svg = (
                    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'
                    '<rect x="2" y="2" width="124" height="124" rx="28" fill="#111927"/>'
                    '<path d="M64 68 L102 86 L64 104 L26 86 Z" fill="#30d158" opacity="0.6"/>'
                    '<path d="M64 48 L102 66 L64 84 L26 66 Z" fill="#0a84ff" opacity="0.8"/>'
                    '<path d="M64 22 L102 40 L64 58 L26 40 Z" fill="#64d2ff"/>'
                    '</svg>'
                ).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(svg)))
            self.end_headers()
            self.wfile.write(svg)
            return

        if path in _STATIC_CACHE:
            ctype, raw_body, gz_body = _STATIC_CACHE[path]
            accept_enc = self.headers.get("Accept-Encoding", "")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            if "gzip" in accept_enc:
                body = gz_body
                self.send_header("Content-Encoding", "gzip")
            else:
                body = raw_body
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/auth/info":
            self.send_json(AUTH_STORE.info())
            return

        if path == "/api/security/cert":
            cert_path = TLS_DIR / "panel.crt"
            if not cert_path.is_file():
                self.send_json({"error": "Certificado TLS ainda não gerado."}, status=HTTPStatus.NOT_FOUND)
                return
            raw = cert_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/x-x509-ca-cert")
            self.send_header("Content-Disposition", 'attachment; filename="reimsbox-panel.crt"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if not self._is_authed():
            self.send_json({"error": "Autenticação obrigatória"}, status=HTTPStatus.UNAUTHORIZED)
            return

        if path == "/api/security/status":
            self.send_json(get_security_status())
            return

        if path == "/api/onboarding/macos":
            self.send_json(get_macos_onboarding())
            return

        if path == "/api/telemetry":
            self.send_json(host_telemetry.get_full_telemetry(path_env=ENV["PATH"], gpu_fallback_name=get_gpu_name()))
            return

        if path == "/api/vm/backups":
            self.send_json(
                {
                    "targets": vm_backup.list_backup_targets(HOME),
                    "backups": vm_backup.list_backups(HOME, path_env=ENV["PATH"]),
                    "tools": vm_backup.detect_backup_tools(path_env=ENV["PATH"]),
                }
            )
            return

        if path == "/api/vm/backup/download":
            qs = parse_qs(parsed.query)
            raw_path = str(qs.get("path", [""])[0]).strip()
            try:
                archive = vm_backup.validate_backup_file(raw_path, HOME)
            except (ValueError, FileNotFoundError) as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            size = archive.stat().st_size
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", f'attachment; filename="{archive.name}"')
            self.send_header("Content-Length", str(size))
            self.end_headers()
            try:
                with archive.open("rb") as fh:
                    while True:
                        chunk = fh.read(vm_backup.CHUNK_SIZE)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
            except OSError:
                pass
            return

        if path == "/api/system/update-check":
            force = "force=1" in parsed.query
            self.send_json(check_reimsbox_update(force=force))
            return

        if path == "/api/system/reims-engine":
            force = "force=1" in parsed.query
            check_remote = force or ("check=1" in parsed.query)
            self.send_json(get_reims_engine_info(check_remote=check_remote, force=force))
            return

        if path == "/api/gpu-icd":
            self.send_json(list_vulkan_icds())
            return

        if path == "/api/display":
            self.send_json(get_display_info())
            return

        if path == "/api/vm/wireless":
            qs = parse_qs(parsed.query)
            vm = str(qs.get("vm", ["mac"])[0]).strip()
            if not vm or not all(c.isalnum() or c in "-_" for c in vm):
                self.send_json({"error": "VM inválida"}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json(get_vm_wireless_info(vm))
            return

        if path == "/api/vm/forwards":
            qs = parse_qs(parsed.query)
            vm = str(qs.get("vm", ["mac"])[0]).strip()
            if not vm or not all(c.isalnum() or c in "-_" for c in vm):
                self.send_json({"error": "VM inválida"}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json(get_vm_forwards_info(vm))
            return

        if path == "/api/brightness":
            self.send_json(get_brightness_info())
            return

        if path == "/api/battery":
            self.send_json(
                {
                    "battery": get_battery_info(),
                    "thermal": get_thermal_info(),
                    "brightness": get_brightness_info(),
                    "host_model": get_host_model(),
                }
            )
            return

        if path == "/api/system/state":
            self.send_json(get_setup_state())
            return

        if path == "/api/terminal/info":
            with TERM_LOCK:
                cwd = TERM_STATE["cwd"]
                hist = list(TERM_STATE["history"])
            self.send_json(
                {
                    "user": ENV.get("USER") or "reims",
                    "hostname": platform.node().split(".")[0],
                    "mdns_host": f"{platform.node().split('.')[0]}.local",
                    "cwd": cwd,
                    "history": hist,
                }
            )
            return

        if path == "/api/apps":
            host_hdr = self.headers.get("Host") or f"127.0.0.1:{PORT}"
            bat_present = bool(get_battery_info().get("present"))
            apps = build_apps_catalog(host_hdr, bat_present)
            self.send_json({"apps": apps, "host_url": f"http://{host_hdr}"})
            return

        if path == "/api/apps/deskflow/install.sh":
            host_hdr = self.headers.get("Host") or f"127.0.0.1:{PORT}"
            mdns_name = f"{platform.node().split('.')[0]}.local"
            host_user = ENV.get("USER") or "reims"
            script = f"""#!/usr/bin/env bash
set -euo pipefail
# Instala o ReimsBox Deskflow Bridge (tunel reverso SSH da porta 24800 para o host Debian)
if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Erro: execute este comando dentro da VM macOS do servidor Deskflow."
  exit 1
fi
PORT="${{DESKFLOW_PORT:-24800}}"
GW="$(route -n get default 2>/dev/null | awk '/gateway:/{{print $2}}' || true)"
HOST_GW="${{GW:-10.0.2.2}}"
HOST_USER="{host_user}"
BIN_PATH="${{HOME}}/.local/bin/reimsbox-deskflow-bridge"
AGENT_PLIST="${{HOME}}/Library/LaunchAgents/local.reimsbox.deskflow-bridge.plist"
mkdir -p "${{HOME}}/.local/bin" "${{HOME}}/.ssh" "${{HOME}}/Library/LaunchAgents"

if [[ ! -f "${{HOME}}/.ssh/id_ed25519" ]]; then
  echo "==> Gerando chave SSH para o tunel automatico..."
  ssh-keygen -t ed25519 -N "" -f "${{HOME}}/.ssh/id_ed25519" -C "reimsbox-deskflow-bridge"
fi

echo "==> Copiando chave publica para ${{HOST_USER}}@${{HOST_GW}} (pode pedir senha uma unica vez)..."
ssh-copy-id -o StrictHostKeyChecking=accept-new "${{HOST_USER}}@${{HOST_GW}}" || true

cat > "${{BIN_PATH}}" <<WRAP
#!/usr/bin/env bash
set -euo pipefail
exec /usr/bin/ssh -N \\
  -o ExitOnForwardFailure=yes \\
  -o ServerAliveInterval=30 \\
  -o ServerAliveCountMax=3 \\
  -o StrictHostKeyChecking=accept-new \\
  -R 0.0.0.0:${{PORT}}:127.0.0.1:${{PORT}} \\
  "${{HOST_USER}}@${{HOST_GW}}"
WRAP
chmod +x "${{BIN_PATH}}"

cat > "${{AGENT_PLIST}}" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.reimsbox.deskflow-bridge</string>
  <key>ProgramArguments</key><array><string>${{BIN_PATH}}</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
</dict>
</plist>
PLIST

launchctl bootout "gui/$(id -u)" "${{AGENT_PLIST}}" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "${{AGENT_PLIST}}" >/dev/null 2>&1 || true

echo ""
echo "================================================================"
echo " ReimsBox Deskflow Bridge instalado e ativo!"
echo " No cliente Deskflow (outro Mac), conecte em:"
echo "   {mdns_name}:${{PORT}}   (ou IP do host Debian)"
echo "================================================================"
"""
            raw = script.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/x-shellscript; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="install-reimsbox-deskflow-bridge.sh"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/apps/battery/ReimsBattery.swift":
            src = Path(__file__).resolve().parent.parent / "macos" / "ReimsBattery.swift"
            if not src.is_file():
                self.send_json({"error": "ReimsBattery.swift não encontrado"}, status=HTTPStatus.NOT_FOUND)
                return
            raw = src.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/apps/battery/install.sh":
            host_hdr = self.headers.get("Host") or f"127.0.0.1:{PORT}"
            script = f"""#!/usr/bin/env bash
set -euo pipefail
BASE_URL="http://{host_hdr}"
if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Erro: execute este comando dentro da VM macOS."
  exit 1
fi
if ! command -v swiftc >/dev/null 2>&1; then
  echo "Erro: Command Line Tools ausentes. Rode: xcode-select --install"
  exit 1
fi
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${{TMP_DIR}}"' EXIT
echo "==> Baixando ReimsBattery.swift de ${{BASE_URL}}..."
curl -fsSL "${{BASE_URL}}/api/apps/battery/ReimsBattery.swift" -o "${{TMP_DIR}}/ReimsBattery.swift"
APP_DIR="${{HOME}}/Applications/ReimsBoxBattery.app"
BIN_PATH="${{APP_DIR}}/Contents/MacOS/ReimsBoxBattery"
AGENT_PLIST="${{HOME}}/Library/LaunchAgents/local.reimsbox.battery.plist"
mkdir -p "${{HOME}}/.config" "${{APP_DIR}}/Contents/MacOS" "${{HOME}}/Library/LaunchAgents"
echo "${{BASE_URL}}" > "${{HOME}}/.config/reimsbox-host"
echo "==> Compilando ReimsBoxBattery.app..."
swiftc -O -framework Cocoa "${{TMP_DIR}}/ReimsBattery.swift" -o "${{BIN_PATH}}"
cat > "${{APP_DIR}}/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key><string>ReimsBoxBattery</string>
  <key>CFBundleIdentifier</key><string>local.reimsbox.battery</string>
  <key>CFBundleName</key><string>ReimsBox Battery</string>
  <key>CFBundleShortVersionString</key><string>1.2</string>
  <key>LSUIElement</key><true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsArbitraryLoads</key><true/>
    <key>NSAllowsLocalNetworking</key><true/>
  </dict>
</dict>
</plist>
PLIST
codesign --force --deep --sign - "${{APP_DIR}}" >/dev/null 2>&1 || true
cat > "${{AGENT_PLIST}}" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.reimsbox.battery</string>
  <key>ProgramArguments</key><array><string>${{BIN_PATH}}</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><false/>
</dict>
</plist>
PLIST
launchctl bootout "gui/$(id -u)" "${{AGENT_PLIST}}" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "${{AGENT_PLIST}}" >/dev/null 2>&1 || open "${{APP_DIR}}"
echo "ReimsBox Battery instalado/atualizado na barra de menus!"
"""
            raw = script.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/x-shellscript; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="install-reimsbox-battery.sh"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/vm/snapshots":
            qs = parse_qs(parsed.query)
            vm = str(qs.get("vm", [""])[0]).strip()
            if not vm or not all(c.isalnum() or c in "-_" for c in vm):
                self.send_json({"error": "VM inválida"}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"snapshots": list_snapshots(vm)})
            return

        if path == "/api/vm/export":
            qs = parse_qs(parsed.query)
            vm = str(qs.get("vm", [""])[0]).strip()
            if not vm or not all(c.isalnum() or c in "-_" for c in vm):
                self.send_json({"error": "VM inválida"}, status=HTTPStatus.BAD_REQUEST)
                return
            cfg = VMS_DIR / vm / "vm.toml"
            if not cfg.exists():
                self.send_json({"error": "vm.toml não encontrado"}, status=HTTPStatus.NOT_FOUND)
                return
            raw = cfg.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/toml; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{vm}-vm.toml"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/audio/eq/export":
            payload = {"current": load_eq_state(), "custom_presets": load_custom_presets()}
            raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="reimsbox-eq-backup.json"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/wifi":
            qs = parse_qs(parsed.query)
            rescan = qs.get("rescan", ["0"])[0] == "1"
            self.send_json(get_wifi_info(rescan=rescan))
            return

        if path == "/api/audio":
            self.send_json(get_audio_info())
            return

        if path == "/api/status":
            reims_bin = shutil.which("reims-ctl", path=ENV["PATH"])
            now = time.time()
            if reims_bin:
                if (now - _VM_LIST_CACHE["ts"]) < 2.0 and _VM_LIST_CACHE["text"]:
                    vm_list = _VM_LIST_CACHE["text"]
                else:
                    vm_list = run_quick([reims_bin, "list"])
                    _VM_LIST_CACHE["ts"] = now
                    _VM_LIST_CACHE["text"] = vm_list
            else:
                vm_list = "reims-ctl não encontrado."
            with TASK_LOCK:
                task_copy = dict(TASK_STATE)
            boot_vm = AUTOSTART_VM_FILE.read_text(encoding="utf-8").strip() if AUTOSTART_VM_FILE.exists() else "mac"
            temps_info = get_temps()
            ram_info = get_ram_info()
            load_str = get_load_avg()
            try:
                load1 = float(load_str.split("/")[0].strip())
            except ValueError:
                load1 = 0.0
            cpu_cnt = os.cpu_count() or 1
            cpu_pct = min(100, int(round((load1 / max(1, cpu_cnt)) * 100)))
            hist = record_history(cpu_pct, int(ram_info.get("pct", 0)), temps_info.get("cpu_c"))
            self.send_json(
                {
                    "hostname": platform.node(),
                    "mdns_host": f"{platform.node().split('.')[0]}.local",
                    "host_model": get_host_model(),
                    "kernel": platform.release(),
                    "cpu_count": cpu_cnt,
                    "load_avg": load_str,
                    "temps": temps_info,
                    "health": get_host_health(),
                    "history": hist,
                    "battery": get_battery_info(),
                    "thermal": get_thermal_info(),
                    "gpu_name": get_gpu_name(),
                    "ram": ram_info,
                    "disk": get_disk_info(),
                    "reims_available": bool(reims_bin),
                    "autostart": AUTOSTART_FLAG.exists(),
                    "auto_cli": AUTO_CLI_FLAG.exists(),
                    "boot_mode": get_boot_mode(),
                    "boot_vm": boot_vm,
                    "pin_enabled": is_pin_enabled(),
                    "auth": AUTH_STORE.info(),
                    "security": get_security_status(),
                    "telemetry": host_telemetry.get_full_telemetry(path_env=ENV["PATH"], gpu_fallback_name=get_gpu_name()),
                    "recommendation": get_hw_recommendation(),
                    "vms": list_vms_structured(vm_list),
                    "vm_list": vm_list,
                    "task": task_copy,
                    "log": read_log_tail(),
                }
            )
            return

        self.send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        if self._maybe_redirect_to_https():
            return
        path = urlparse(self.path).path
        body = self._read_json()
        if body is None:
            self.send_json({"error": "JSON inválido"}, status=HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/auth/login":
            client_ip = self._client_ip()
            blocked_s = RATE_LIMITER.check_blocked(client_ip)
            if blocked_s > 0:
                self.send_json(
                    {"error": f"Muitas tentativas inválidas. Aguarde {blocked_s}s.", "retry_after": blocked_s},
                    status=HTTPStatus.TOO_MANY_REQUESTS,
                )
                return
            username = str(body.get("username", "")).strip()
            secret = str(body.get("password") or body.get("pin") or body.get("secret") or "")
            if not verify_pin(secret, username=username):
                lock_s = RATE_LIMITER.record_failure(client_ip)
                if lock_s > 0:
                    self.send_json(
                        {"error": f"Bloqueado por {lock_s}s após várias tentativas.", "retry_after": lock_s},
                        status=HTTPStatus.TOO_MANY_REQUESTS,
                    )
                    return
                self.send_json({"error": "Credenciais incorretas"}, status=HTTPStatus.UNAUTHORIZED)
                return
            RATE_LIMITER.reset(client_ip)
            sid = AUTH_STORE.create_session(username=username, client_ip=client_ip)
            raw = json.dumps({"ok": True, "auth": AUTH_STORE.info()}).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Set-Cookie", self._cookie_header(sid))
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/auth/logout":
            AUTH_STORE.revoke_session(self._session_cookie_id())
            raw = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Set-Cookie", self._cookie_header("", max_age=0))
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if not self._is_authed():
            self.send_json({"error": "Autenticação obrigatória"}, status=HTTPStatus.UNAUTHORIZED)
            return

        if path == "/api/auth/logout-all":
            keep = bool(body.get("keep_current", True))
            cur_sid = self._session_cookie_id() if keep else ""
            removed = AUTH_STORE.revoke_all(keep_sid=cur_sid)
            self.send_json({"ok": True, "removed": removed, "auth": AUTH_STORE.info()})
            return

        if path == "/api/auth/set":
            username = str(body.get("username", "")).strip()
            secret = str(body.get("password") if "password" in body else body.get("pin", "")).strip()
            if username and not re.match(r"^[A-Za-z0-9._-]{2,32}$", username):
                self.send_json({"error": "Usuário inválido (2-32 chars: letras, números, ._-)."}, status=HTTPStatus.BAD_REQUEST)
                return
            if secret and len(secret) < (6 if username else 4):
                min_len = 6 if username else 4
                self.send_json({"error": f"Use pelo menos {min_len} caracteres."}, status=HTTPStatus.BAD_REQUEST)
                return
            set_pin_value(secret, username=username)
            if secret:
                sid = AUTH_STORE.create_session(username=username, client_ip=self._client_ip())
                raw = json.dumps({"ok": True, "pin_enabled": True, "auth": AUTH_STORE.info()}).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Set-Cookie", self._cookie_header(sid))
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_json({"ok": True, "pin_enabled": False, "auth": AUTH_STORE.info()})
            return

        if path == "/api/security/https":
            cfg = panel_security.load_security_cfg(SECURITY_CFG_FILE)
            enabled = bool(body.get("enabled", cfg["https_enabled"]))
            local_only = bool(body.get("http_local_only", cfg["http_local_only"]))
            regen = bool(body.get("regenerate_cert", False))
            try:
                https_port = int(body.get("https_port", cfg["https_port"]))
            except (TypeError, ValueError):
                self.send_json({"error": "Porta HTTPS inválida"}, status=HTTPStatus.BAD_REQUEST)
                return
            if not (1024 <= https_port <= 65535) or https_port == PORT:
                self.send_json({"error": f"Escolha uma porta entre 1024 e 65535 (diferente de {PORT})."}, status=HTTPStatus.BAD_REQUEST)
                return
            new_cfg = {
                "https_enabled": enabled,
                "https_port": https_port,
                "http_local_only": local_only,
            }
            if enabled or regen:
                try:
                    cert_p, key_p = panel_security.ensure_self_signed_cert(
                        TLS_DIR,
                        lan_ip=_get_host_lan_ip(),
                        hostname=platform.node(),
                        force=regen,
                    )
                except RuntimeError as exc:
                    self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                    return
                if enabled and HTTPS_CTRL is not None:
                    ok, msg = HTTPS_CTRL.start(https_port, cert_p, key_p)
                    if not ok:
                        self.send_json({"error": msg}, status=HTTPStatus.BAD_REQUEST)
                        return
                    panel_security.save_security_cfg(SECURITY_CFG_FILE, new_cfg)
                    self.send_json({"ok": True, "message": f"{msg} — baixe o certificado .crt para confiar no navegador.", "security": get_security_status()})
                    return
            if not enabled and HTTPS_CTRL is not None:
                HTTPS_CTRL.stop()
            panel_security.save_security_cfg(SECURITY_CFG_FILE, new_cfg)
            self.send_json(
                {
                    "ok": True,
                    "message": "Certificado regenerado!" if regen and not enabled else "Configuração HTTPS salva.",
                    "security": get_security_status(),
                }
            )
            return

        if path == "/api/vm/backup":
            vm = str(body.get("vm", "")).strip()
            if not vm or not vm_backup.VALID_VM_RE.match(vm):
                self.send_json({"error": "Nome de VM inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            reims_bin = shutil.which("reims-ctl", path=ENV["PATH"])
            vm_list = run_quick([reims_bin, "list"]) if reims_bin else ""
            for info_vm in list_vms_structured(vm_list):
                if info_vm["name"] == vm and info_vm["running"]:
                    self.send_json({"error": "Desligue a VM antes de gerar um backup portátil."}, status=HTTPStatus.CONFLICT)
                    return
            raw_dest = str(body.get("dest_dir", "")).strip()
            try:
                dest_dir = vm_backup.validate_backup_dir(raw_dest, HOME)
            except ValueError as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            compression = str(body.get("compression", "zstd")).strip().lower()
            if compression not in vm_backup.VALID_COMPRESSIONS:
                self.send_json({"error": "Compressão inválida (zstd, gz ou none)."}, status=HTTPStatus.BAD_REQUEST)
                return
            include_oc = bool(body.get("include_opencore", True))
            ok, msg = start_background_callable(
                f"Backup portátil ({vm})",
                lambda emit: vm_backup.create_vm_backup(
                    vm=vm,
                    vms_dir=VMS_DIR,
                    dest_dir=dest_dir,
                    compression=compression,
                    include_opencore=include_oc,
                    path_env=ENV["PATH"],
                    log=emit,
                ),
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            self.send_json({"ok": True, "message": f"Backup portátil de '{vm}' iniciado! Acompanhe na aba Logs."})
            return

        if path == "/api/vm/backup/restore":
            raw_path = str(body.get("path", "")).strip()
            target_vm = str(body.get("target_vm", "")).strip()
            overwrite = bool(body.get("overwrite", False))
            if target_vm and not vm_backup.VALID_VM_RE.match(target_vm):
                self.send_json({"error": "Nome de VM de destino inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                archive = vm_backup.validate_backup_file(raw_path, HOME)
            except (ValueError, FileNotFoundError) as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            if not target_vm:
                sidecar = archive.with_name(archive.name + ".json")
                if sidecar.is_file():
                    try:
                        target_vm = str(json.loads(sidecar.read_text(encoding="utf-8")).get("vm", "")).strip()
                    except (OSError, ValueError):
                        target_vm = ""
                if not target_vm:
                    probed = vm_backup._read_manifest_from_archive(archive, path_env=ENV["PATH"])
                    if probed:
                        target_vm = str(probed.get("vm", "")).strip()
            if target_vm:
                reims_bin = shutil.which("reims-ctl", path=ENV["PATH"])
                vm_list = run_quick([reims_bin, "list"]) if reims_bin else ""
                for info_vm in list_vms_structured(vm_list):
                    if info_vm["name"] == target_vm and info_vm["running"]:
                        self.send_json({"error": f"Desligue a VM '{target_vm}' antes de restaurar."}, status=HTTPStatus.CONFLICT)
                        return
            ok, msg = start_background_callable(
                f"Restaurar backup ({archive.name})",
                lambda emit: vm_backup.restore_vm_backup(
                    archive=archive,
                    vms_dir=VMS_DIR,
                    target_vm=target_vm,
                    overwrite=overwrite,
                    path_env=ENV["PATH"],
                    log=emit,
                ),
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            self.send_json({"ok": True, "message": "Restauração iniciada com validação SHA-256! Acompanhe na aba Logs."})
            return

        if path == "/api/vm/backup/delete":
            raw_path = str(body.get("path", "")).strip()
            try:
                archive = vm_backup.validate_backup_file(raw_path, HOME)
                vm_backup.delete_backup(archive)
            except (ValueError, FileNotFoundError) as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"ok": True, "message": f"Backup removido: {archive.name}"})
            return

        if path == "/api/onboarding/macos/start":
            info = get_macos_onboarding()
            if not info.get("present"):
                self.send_json({"error": "Nenhuma escolha de macOS pendente."}, status=HTTPStatus.NOT_FOUND)
                return
            if info["vm_exists"]:
                _save_macos_onboarding_state({"status": "created"})
                self.send_json({"ok": True, "message": f"VM '{info['vm_name']}' já existe!", "onboarding": get_macos_onboarding()})
                return
            reims_bin = shutil.which("reims-ctl", path=ENV["PATH"])
            if not reims_bin:
                self.send_json({"error": "reims-ctl ainda não está instalado."}, status=HTTPStatus.BAD_REQUEST)
                return
            ok, msg = start_background_task(
                f"Auto-macOS: criar {info['vm_name']} ({info['macos']})",
                [
                    reims_bin,
                    "create",
                    info["vm_name"],
                    "--macos",
                    info["macos"],
                    "--cpus",
                    str(info["cpus"]),
                    "--memory",
                    f"{info['ram_gb']}G",
                    "--disk-size",
                    f"{info['disk_gb']}G",
                ],
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            _save_macos_onboarding_state({"status": "creating", "started_at": int(time.time())})
            self.send_json({"ok": True, "message": f"Criando VM '{info['vm_name']}' ({info['macos']}) automaticamente...", "onboarding": get_macos_onboarding()})
            return

        if path == "/api/onboarding/macos/launch":
            info = get_macos_onboarding()
            if not info.get("present") or not info.get("vm_exists"):
                self.send_json({"error": "VM ainda não criada."}, status=HTTPStatus.BAD_REQUEST)
                return
            launch_script = str(Path(__file__).resolve().parent.parent / "scripts" / "launch-vm.sh")
            ok, msg = start_background_task(f"Iniciar {info['vm_name']} (Recovery)", ["bash", launch_script, info["vm_name"]])
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            _save_macos_onboarding_state({"status": "launched"})
            self.send_json({"ok": True, "message": f"Iniciando '{info['vm_name']}' no macOS Recovery!"})
            return

        if path == "/api/onboarding/macos/dismiss":
            _save_macos_onboarding_state({"dismissed": True, "status": "dismissed"})
            self.send_json({"ok": True})
            return

        if path == "/api/brightness":
            try:
                pct = int(body.get("pct", 50))
            except (TypeError, ValueError):
                self.send_json({"error": "Valor de brilho inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            ok, code, info = set_brightness_pct(pct)
            if not ok:
                self.send_json({"error": info}, status=HTTPStatus(code))
                return
            self.send_json({"ok": True, "pct": int(info) if info.isdigit() else max(5, min(100, pct))})
            return

        if path == "/api/power/profile":
            profile = str(body.get("profile", "")).strip()
            th = get_thermal_info()
            if not th["choices"] or profile not in th["choices"]:
                self.send_json({"error": "Perfil térmico não suportado neste hardware."}, status=HTTPStatus.BAD_REQUEST)
                return
            prof_file = Path("/sys/firmware/acpi/platform_profile")
            try:
                prof_file.write_text(profile + "\n", encoding="utf-8")
            except PermissionError:
                self.send_json(
                    {"error": "Sem permissão. Rode ~/reims-book/scripts/enable-laptop-controls.sh no SSH."},
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            except OSError as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            epp = sync_cpu_epp_for_profile(profile)
            self.send_json({"ok": True, "profile": profile, "epp": epp})
            return

        if path == "/api/battery/limit":
            try:
                limit = int(body.get("limit", 100))
            except (TypeError, ValueError):
                self.send_json({"error": "Limite inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            if not (50 <= limit <= 100):
                self.send_json({"error": "Use um valor entre 50 e 100%"}, status=HTTPStatus.BAD_REQUEST)
                return
            targets = sorted(Path("/sys/class/power_supply").glob("BAT*/charge_control_end_threshold"))
            if not targets:
                self.send_json({"error": "Limite de carga não exposto por este hardware."}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                targets[0].write_text(f"{limit}\n", encoding="utf-8")
            except PermissionError:
                self.send_json(
                    {"error": "Sem permissão. Rode ~/reims-book/scripts/enable-laptop-controls.sh no SSH."},
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            except OSError as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            self.send_json({"ok": True, "limit": limit})
            return

        if path == "/api/gpu-icd":
            icd = str(body.get("icd", "auto")).strip()
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            if icd != "auto" and not Path(icd).is_file():
                self.send_json({"error": "Arquivo ICD Vulkan não encontrado"}, status=HTTPStatus.BAD_REQUEST)
                return
            VK_ICD_FILE.write_text(icd + "\n", encoding="utf-8")
            self.send_json({"ok": True, "message": f"GPU Vulkan salva: {icd}. Vale no próximo start da VM."})
            return

        if path == "/api/display":
            res_val = str(body.get("resolution") or "").strip() or None
            layout_val = str(body.get("layout") or "").strip() or None
            out_val = str(body.get("output") or "").strip() or None
            mode_val = str(body.get("mode") or "").strip() or None
            primary_val = str(body.get("primary") or "").strip() or None
            raw_hz = body.get("refresh_hz")
            raw_scale = body.get("scale")
            hz_val: float | None = None
            scale_val: float | None = None
            if raw_hz not in (None, ""):
                try:
                    hz_val = float(raw_hz)
                except (TypeError, ValueError):
                    self.send_json({"error": "Valor de Hz inválido"}, status=HTTPStatus.BAD_REQUEST)
                    return
            if raw_scale not in (None, ""):
                try:
                    scale_val = float(raw_scale)
                except (TypeError, ValueError):
                    self.send_json({"error": "Escala inválida"}, status=HTTPStatus.BAD_REQUEST)
                    return
            raw_vrr = body.get("vrr")
            vrr_val: bool | None = None
            if raw_vrr is not None:
                vrr_val = bool(raw_vrr)
            ok, msg = apply_display_cfg(
                res_val,
                hz_val,
                layout=layout_val,
                output=out_val,
                scale=scale_val,
                mode=mode_val,
                primary=primary_val,
                vrr=vrr_val,
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"ok": True, "message": msg, "display": get_display_info()})
            return

        if path == "/api/display/focus-primary":
            ok, msg = focus_primary_vm_window()
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"ok": True, "message": msg})
            return

        if path == "/api/vm/forwards":
            vm = str(body.get("vm", "")).strip()
            preset_id = str(body.get("preset", "")).strip().lower()
            if not vm or not all(c.isalnum() or c in "-_" for c in vm):
                self.send_json({"error": "VM inválida"}, status=HTTPStatus.BAD_REQUEST)
                return
            if preset_id not in FORWARD_PRESETS:
                self.send_json({"error": "Preset desconhecido"}, status=HTTPStatus.BAD_REQUEST)
                return
            reims_bin = shutil.which("reims-ctl", path=ENV["PATH"])
            if not reims_bin:
                self.send_json({"error": "reims-ctl não encontrado"}, status=HTTPStatus.BAD_REQUEST)
                return
            vm_list = run_quick([reims_bin, "list"])
            for info_vm in list_vms_structured(vm_list):
                if info_vm["name"] == vm and info_vm["running"]:
                    self.send_json(
                        {"error": "Desligue a VM antes de alterar port-forwards."},
                        status=HTTPStatus.CONFLICT,
                    )
                    return
            enabled = bool(body.get("enabled", False))
            next_specs = compute_updated_forwards(_read_vm_forward_specs(vm), preset_id, enabled)
            cmd = [reims_bin, "set", vm]
            if next_specs:
                for spec in next_specs:
                    cmd += ["--forward", spec]
            else:
                cmd += ["--forward", "none"]
            res = subprocess.run(cmd, env=ENV, capture_output=True, text=True, timeout=12, check=False)
            if res.returncode != 0:
                self.send_json(
                    {"error": (res.stderr or res.stdout).strip() or "Falha ao atualizar --forward"},
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            fwd_info = get_vm_forwards_info(vm)
            label = FORWARD_PRESETS[preset_id]["label"]
            addr = FORWARD_PRESETS[preset_id]["addr_tpl"].format(ip=fwd_info["host_ip"])
            msg = (
                f"{label} ativado! Conecte em {addr} após iniciar '{vm}'."
                if enabled
                else f"{label} desativado em '{vm}'."
            )
            self.send_json({"ok": True, "message": msg, "forwards": fwd_info})
            return

        if path == "/api/vm/wireless":
            vm = str(body.get("vm", "")).strip()
            if not vm or not all(c.isalnum() or c in "-_" for c in vm):
                self.send_json({"error": "VM inválida"}, status=HTTPStatus.BAD_REQUEST)
                return
            reims_bin = shutil.which("reims-ctl", path=ENV["PATH"])
            if not reims_bin:
                self.send_json({"error": "reims-ctl não encontrado"}, status=HTTPStatus.BAD_REQUEST)
                return
            if body.get("install_bt_service"):
                if subprocess.run(["sudo", "-n", "true"], env=ENV, capture_output=True, timeout=3, check=False).returncode != 0:
                    self.send_json(
                        {
                            "error": "O serviço bluetooth-sharing exige senha sudo (sem TTY no painel). Rode no SSH/terminal do host: reims-ctl bluetooth-sharing install"
                        },
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                ok, msg = start_background_task(
                    "Instalar bluetooth-sharing",
                    [reims_bin, "bluetooth-sharing", "install"],
                )
                if not ok:
                    self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                    return
                self.send_json({"ok": True, "message": "Instalação do serviço Bluetooth/AirDrop iniciada! Acompanhe na aba Logs."})
                return
            vm_list = run_quick([reims_bin, "list"])
            for info_vm in list_vms_structured(vm_list):
                if info_vm["name"] == vm and info_vm["running"]:
                    self.send_json(
                        {"error": "Desligue a VM antes de alterar Wireless/Bluetooth."},
                        status=HTTPStatus.CONFLICT,
                    )
                    return
            enabled = bool(body.get("enabled", False))
            res = subprocess.run(
                [reims_bin, "set", vm, "--wireless", "true" if enabled else "false"],
                env=ENV,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if res.returncode != 0:
                self.send_json(
                    {"error": (res.stderr or res.stdout).strip() or "Falha ao alterar --wireless"},
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            self.send_json(
                {
                    "ok": True,
                    "message": f"Wireless/Bluetooth {'ativado' if enabled else 'desativado'} em '{vm}'. Vale no próximo start!",
                    "wireless": get_vm_wireless_info(vm),
                }
            )
            return

        if path == "/api/vm/snapshot":
            vm = str(body.get("vm", "")).strip()
            op = str(body.get("op", "")).strip()
            tag = str(body.get("tag", "")).strip()
            if not vm or not all(c.isalnum() or c in "-_" for c in vm):
                self.send_json({"error": "VM inválida"}, status=HTTPStatus.BAD_REQUEST)
                return
            if not tag or not all(c.isalnum() or c in "-_." for c in tag):
                self.send_json({"error": "Nome de snapshot inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            reims_bin = shutil.which("reims-ctl", path=ENV["PATH"])
            vm_list = run_quick([reims_bin, "list"]) if reims_bin else ""
            for info in list_vms_structured(vm_list):
                if info["name"] == vm and info["running"]:
                    self.send_json({"error": "Desligue a VM antes de usar snapshots."}, status=HTTPStatus.CONFLICT)
                    return
            disk = VMS_DIR / vm / "disk.qcow2"
            cfg = VMS_DIR / vm / "vm.toml"
            cfg_bak = VMS_DIR / vm / f"vm.toml.snap-{tag}"
            if not disk.exists():
                self.send_json({"error": f"Disco não encontrado: {disk}"}, status=HTTPStatus.NOT_FOUND)
                return
            if op == "create":
                cmd = ["qemu-img", "snapshot", "-c", tag, str(disk)]
            elif op == "restore":
                cmd = ["qemu-img", "snapshot", "-a", tag, str(disk)]
            elif op == "delete":
                cmd = ["qemu-img", "snapshot", "-d", tag, str(disk)]
            else:
                self.send_json({"error": "Operação inválida"}, status=HTTPStatus.BAD_REQUEST)
                return
            res = subprocess.run(cmd, env=ENV, capture_output=True, text=True, timeout=60, check=False)
            if res.returncode != 0:
                self.send_json({"error": (res.stderr or res.stdout).strip() or "Erro no qemu-img"}, status=HTTPStatus.BAD_REQUEST)
                return
            if op == "create" and cfg.exists():
                shutil.copy2(cfg, cfg_bak)
            elif op == "restore" and cfg_bak.exists():
                shutil.copy2(cfg_bak, cfg)
            elif op == "delete" and cfg_bak.exists():
                cfg_bak.unlink()
            self.send_json({"ok": True})
            return

        if path == "/api/audio/latency":
            try:
                q = int(body.get("quantum", 256))
            except (TypeError, ValueError):
                self.send_json({"error": "Quantum inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            ok, msg = set_quantum(q)
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"ok": True, "message": msg, "quantum": q})
            return

        if path == "/api/audio/eq/preset":
            op = str(body.get("op", "save")).strip()
            name = str(body.get("name", "")).strip()[:24]
            if not name:
                self.send_json({"error": "Nome obrigatório"}, status=HTTPStatus.BAD_REQUEST)
                return
            presets = load_custom_presets()
            if op == "delete":
                presets.pop(name, None)
            else:
                raw_gains = body.get("gains", [0, 0, 0, 0, 0])
                if not isinstance(raw_gains, list) or len(raw_gains) != 5:
                    self.send_json({"error": "Informe 5 bandas"}, status=HTTPStatus.BAD_REQUEST)
                    return
                presets[name] = [max(-12, min(12, int(x))) for x in raw_gains]
            save_custom_presets(presets)
            self.send_json({"ok": True, "presets": presets})
            return

        if path == "/api/terminal/exec":
            cmd_str = str(body.get("cmd", ""))
            result = exec_terminal_command(cmd_str)
            if not result.get("ok"):
                self.send_json(result, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json(result)
            return

        if path == "/api/system/repair":
            repair_script = str(Path(__file__).resolve().parent.parent / "scripts" / "setup-all.sh")
            ok, msg = start_background_task(
                "Reparar / Reaplicar Host",
                ["bash", repair_script, "--repair"],
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            self.send_json({"ok": True, "message": "Reparo unificado iniciado! Acompanhe na aba Logs."})
            return

        if path == "/api/system/update":
            upd_script = str(Path(__file__).resolve().parent.parent / "scripts" / "update.sh")
            with_reims = bool(body.get("with_reims", False))
            reims_mode = str(body.get("reims_mode") or "").strip().lower()
            cmd = ["bash", upd_script]
            if reims_mode in ("auto", "stable", "nightly", "source"):
                cmd += ["--reims-mode", reims_mode]
            elif with_reims:
                cmd += ["--reims"]
            ok, msg = start_background_task(
                "Atualizar ReimsBox",
                cmd,
                extra_env={"REIMS_PANEL_SELF_UPDATE": "1"},
                restart_panel_on_ok=True,
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            with _UPDATE_LOCK:
                _UPDATE_CACHE["ts"] = 0.0
                _UPDATE_CACHE["data"] = None
            self.send_json({"ok": True, "message": "Atualização iniciada! Reconectando em alguns segundos..."})
            return

        if path == "/api/system/reims-engine/update":
            mode = str(body.get("mode") or "stable").strip().lower()
            if mode not in ("stable", "nightly", "source"):
                self.send_json({"error": "Modo inválido (use stable, nightly ou source)."}, status=HTTPStatus.BAD_REQUEST)
                return
            upd_script = str(Path(__file__).resolve().parent.parent / "scripts" / "update.sh")
            labels = {
                "stable": "Atualizar reims-ctl (pré-compilado estável)",
                "nightly": "Atualizar reims-ctl (pré-compilado nightly)",
                "source": "Compilar reims-ctl no host (master)",
            }
            ok, msg = start_background_task(
                labels[mode],
                ["bash", upd_script, "--reims-only", "--reims-mode", mode],
                restart_panel_on_ok=False,
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            with _REIMS_ENGINE_LOCK:
                _REIMS_ENGINE_CACHE["ts"] = 0.0
                _REIMS_ENGINE_CACHE["remote"] = None
            self.send_json({"ok": True, "message": f"{labels[mode]} iniciado! Acompanhe na aba Logs."})
            return

        if path == "/api/audio/test":
            ok, msg = play_test_chime()
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            self.send_json({"ok": True, "message": msg})
            return

        if path == "/api/audio/volume":
            pactl = shutil.which("pactl", path=ENV["PATH"])
            if not pactl:
                self.send_json({"error": "pactl não instalado (pulseaudio-utils)"}, status=HTTPStatus.BAD_REQUEST)
                return
            if body.get("toggle_mute"):
                run_quick([pactl, "set-sink-mute", "@DEFAULT_SINK@", "toggle"], timeout=4)
            else:
                try:
                    vol = max(0, min(150, int(body.get("volume", 100))))
                except (TypeError, ValueError):
                    self.send_json({"error": "Volume inválido"}, status=HTTPStatus.BAD_REQUEST)
                    return
                run_quick([pactl, "set-sink-volume", "@DEFAULT_SINK@", f"{vol}%"], timeout=4)
            self.send_json({"ok": True})
            return

        if path == "/api/audio/sink":
            pactl = shutil.which("pactl", path=ENV["PATH"])
            sink = str(body.get("sink", "")).strip()
            if not pactl or not sink:
                self.send_json({"error": "Saída inválida"}, status=HTTPStatus.BAD_REQUEST)
                return
            run_quick([pactl, "set-default-sink", sink], timeout=4)
            self.send_json({"ok": True})
            return

        if path == "/api/audio/profile":
            pactl = shutil.which("pactl", path=ENV["PATH"])
            card = str(body.get("card", "")).strip()
            profile = str(body.get("profile", "")).strip()
            if not pactl or not card or not profile:
                self.send_json({"error": "Perfil inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            run_quick([pactl, "set-card-profile", card, profile], timeout=5)
            self.send_json({"ok": True})
            return

        if path == "/api/audio/eq":
            enabled = bool(body.get("enabled", False))
            raw_gains = body.get("gains", [0, 0, 0, 0, 0])
            if not isinstance(raw_gains, list) or len(raw_gains) != 5:
                self.send_json({"error": "Informe exatamente 5 bandas"}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                gains = [max(-12, min(12, int(x))) for x in raw_gains]
            except (TypeError, ValueError):
                self.send_json({"error": "Ganhos inválidos"}, status=HTTPStatus.BAD_REQUEST)
                return
            ok, msg = write_pipewire_eq(enabled, gains)
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            self.send_json({"ok": True, "message": msg})
            return

        if path == "/api/audio/mic/volume":
            pactl = shutil.which("pactl", path=ENV["PATH"])
            if not pactl:
                self.send_json({"error": "pactl não instalado (pulseaudio-utils)"}, status=HTTPStatus.BAD_REQUEST)
                return
            if body.get("toggle_mute"):
                run_quick([pactl, "set-source-mute", "@DEFAULT_SOURCE@", "toggle"], timeout=4)
            else:
                try:
                    vol = max(0, min(150, int(body.get("volume", 100))))
                except (TypeError, ValueError):
                    self.send_json({"error": "Volume inválido"}, status=HTTPStatus.BAD_REQUEST)
                    return
                run_quick([pactl, "set-source-volume", "@DEFAULT_SOURCE@", f"{vol}%"], timeout=4)
            self.send_json({"ok": True})
            return

        if path == "/api/audio/source":
            pactl = shutil.which("pactl", path=ENV["PATH"])
            source = str(body.get("source", "")).strip()
            if not pactl or not source:
                self.send_json({"error": "Microfone inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            run_quick([pactl, "set-default-source", source], timeout=4)
            self.send_json({"ok": True})
            return

        if path == "/api/audio/mic/fx":
            enabled = bool(body.get("enabled", False))
            engine = str(body.get("engine", "webrtc")).strip()
            noise = bool(body.get("noise", True))
            aec = bool(body.get("aec", False))
            agc = bool(body.get("agc", False))
            ladspa_path = str(body.get("ladspa_path", "")).strip()
            ok, msg = write_pipewire_mic_config(enabled, engine, noise, aec, agc, ladspa_path)
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"ok": True, "message": msg})
            return

        if path == "/api/auto-cli":
            enabled = bool(body.get("enabled", False))
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            if enabled:
                AUTO_CLI_FLAG.write_text("1", encoding="utf-8")
            elif AUTO_CLI_FLAG.exists():
                AUTO_CLI_FLAG.unlink()
            self.send_json({"ok": True, "auto_cli": enabled})
            return

        if path == "/api/wifi/connect":
            ssid = str(body.get("ssid", "")).strip()
            password = str(body.get("password", ""))
            if not ssid:
                self.send_json({"error": "Informe a rede Wi-Fi"}, status=HTTPStatus.BAD_REQUEST)
                return
            ok, msg = connect_wifi_network(ssid, password)
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"ok": True, "message": msg})
            return

        if path == "/api/boot-mode":
            mode = str(body.get("mode", "")).strip().lower()
            if mode not in ("panel", "cli", "bash"):
                self.send_json({"error": "Modo inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            BOOT_MODE_FILE.write_text(mode, encoding="utf-8")
            if mode == "cli":
                AUTO_CLI_FLAG.write_text("1", encoding="utf-8")
            elif mode == "bash" and AUTO_CLI_FLAG.exists():
                AUTO_CLI_FLAG.unlink()
            self.send_json({"ok": True, "boot_mode": mode})
            return

        if path == "/api/autostart":
            enabled = bool(body.get("enabled", False))
            boot_vm = str(body.get("boot_vm", "")).strip()
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            if boot_vm and all(c.isalnum() or c in "-_" for c in boot_vm):
                AUTOSTART_VM_FILE.write_text(boot_vm, encoding="utf-8")
            if enabled:
                AUTOSTART_FLAG.write_text("1", encoding="utf-8")
                if not AUTOSTART_VM_FILE.exists():
                    AUTOSTART_VM_FILE.write_text("mac", encoding="utf-8")
            else:
                if AUTOSTART_FLAG.exists():
                    AUTOSTART_FLAG.unlink()
            cur_vm = AUTOSTART_VM_FILE.read_text(encoding="utf-8").strip() if AUTOSTART_VM_FILE.exists() else "mac"
            self.send_json({"ok": True, "autostart": enabled, "boot_vm": cur_vm})
            return

        if path == "/api/host/power":
            mode = str(body.get("mode", "")).strip()
            if mode not in ("reboot", "poweroff"):
                self.send_json({"error": "Modo inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            cmd = ["systemctl", mode]
            def _do_power() -> None:
                time.sleep(0.6)
                subprocess.run(cmd, env=ENV, check=False)
            threading.Thread(target=_do_power, daemon=True).start()
            msg = "Reiniciando o host..." if mode == "reboot" else "Desligando o host..."
            self.send_json({"ok": True, "message": msg})
            return

        if path == "/api/vm/resize":
            vm = str(body.get("vm", "")).strip()
            if not vm or not all(c.isalnum() or c in "-_" for c in vm):
                self.send_json({"error": "Nome de VM inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                add_gb = int(body.get("add_gb", 0))
            except (TypeError, ValueError):
                self.send_json({"error": "Tamanho inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            if not (1 <= add_gb <= 500):
                self.send_json({"error": "Informe entre 1 e 500 GB"}, status=HTTPStatus.BAD_REQUEST)
                return

            reims_bin = shutil.which("reims-ctl", path=ENV["PATH"])
            vm_list = run_quick([reims_bin, "list"]) if reims_bin else ""
            for info in list_vms_structured(vm_list):
                if info["name"] == vm and info["running"]:
                    self.send_json(
                        {"error": "Desligue a VM antes de expandir o disco."},
                        status=HTTPStatus.CONFLICT,
                    )
                    return

            disk_path = VMS_DIR / vm / "disk.qcow2"
            if not disk_path.exists():
                self.send_json({"error": f"Disco não encontrado: {disk_path}"}, status=HTTPStatus.NOT_FOUND)
                return
            try:
                res = subprocess.run(
                    ["qemu-img", "resize", str(disk_path), f"+{add_gb}G"],
                    env=ENV,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
            except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
                self.send_json({"error": f"Falha ao executar qemu-img: {exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            out = (res.stdout + res.stderr).strip()
            if res.returncode != 0:
                self.send_json({"error": f"Erro ao expandir disco: {out}"}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"ok": True, "message": f"Disco +{add_gb}G aplicado! Expanda no Utilitário de Disco do macOS.\n{out}"})
            return

        if path == "/api/vm/update":
            vm = str(body.get("vm", "")).strip()
            if not vm or not all(c.isalnum() or c in "-_" for c in vm):
                self.send_json({"error": "Nome de VM inválido"}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                cpus = int(body.get("cpus", 0))
                ram_gb = int(body.get("ram_gb", 0))
            except (TypeError, ValueError):
                self.send_json({"error": "Valores inválidos"}, status=HTTPStatus.BAD_REQUEST)
                return
            if not (1 <= cpus <= 32 and 2 <= ram_gb <= 128):
                self.send_json({"error": "CPU/RAM fora do intervalo"}, status=HTTPStatus.BAD_REQUEST)
                return

            reims_bin = shutil.which("reims-ctl", path=ENV["PATH"])
            vm_list = run_quick([reims_bin, "list"]) if reims_bin else ""
            for info in list_vms_structured(vm_list):
                if info["name"] == vm and info["running"]:
                    self.send_json(
                        {"error": "Desligue a VM antes de editar CPU/RAM."},
                        status=HTTPStatus.CONFLICT,
                    )
                    return

            resolution = str(body.get("resolution", "")).strip()
            borderless = body.get("borderless")
            bl_bool = bool(borderless) if isinstance(borderless, bool) else None
            ok, msg = update_vm_toml(vm, cpus, ram_gb, resolution, bl_bool)
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"ok": True, "message": msg})
            return

        if path != "/api/action":
            self.send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return

        action = str(body.get("action", "")).strip()
        vm = str(body.get("vm", "mac")).strip() or "mac"
        macos = str(body.get("macos", "sequoia")).strip().lower()

        if not all(c.isalnum() or c in "-_" for c in vm):
            self.send_json({"error": "Nome de VM inválido"}, status=HTTPStatus.BAD_REQUEST)
            return
        if macos not in ("sequoia", "tahoe"):
            self.send_json({"error": "Versão macOS inválida"}, status=HTTPStatus.BAD_REQUEST)
            return

        try:
            cpus = int(body.get("cpus", 6))
            ram_gb = int(body.get("ram_gb", 10))
            disk_gb = int(body.get("disk_gb", 80))
        except (TypeError, ValueError):
            self.send_json({"error": "Valores de CPU/RAM/Disco inválidos"}, status=HTTPStatus.BAD_REQUEST)
            return

        if not (1 <= cpus <= 32 and 2 <= ram_gb <= 128 and 32 <= disk_gb <= 1000):
            self.send_json({"error": "CPU/RAM/Disco fora do intervalo permitido"}, status=HTTPStatus.BAD_REQUEST)
            return

        launch_script = str(Path(__file__).resolve().parent.parent / "scripts" / "launch-vm.sh")

        commands: dict[str, tuple[str, list[str]]] = {
            "doctor": ("reims-ctl doctor", ["reims-ctl", "doctor"]),
            "vulkan": ("vulkaninfo --summary", ["vulkaninfo", "--summary"]),
            "usb": ("Listar USB", ["reims-ctl", "usb"] if shutil.which("reims-ctl", path=ENV["PATH"]) else ["lsusb"]),
            "create": (
                f"Criar {macos} ({cpus}C / {ram_gb}G / {disk_gb}G)",
                [
                    "reims-ctl",
                    "create",
                    vm,
                    "--macos",
                    macos,
                    "--cpus",
                    str(cpus),
                    "--memory",
                    f"{ram_gb}G",
                    "--disk-size",
                    f"{disk_gb}G",
                ],
            ),
            "start": (f"Iniciar {vm}", ["bash", launch_script, vm]),
            "stop": (f"Parar {vm}", ["reims-ctl", "stop", vm]),
            "eject": (f"Ejetar instalador ({vm})", ["reims-ctl", "eject", vm]),
        }

        if action not in commands:
            self.send_json({"error": "Ação inválida"}, status=HTTPStatus.BAD_REQUEST)
            return

        label, cmd = commands[action]
        if action == "stop":
            try:
                (STATE_DIR / "no-poweroff-once").write_text("1", encoding="utf-8")
            except OSError:
                pass
        ok, msg = start_background_task(label, cmd)
        if not ok:
            self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
            return
        self.send_json({"ok": True, "message": msg, "task": label})


_load_static_cache()


def main() -> None:
    global HTTPS_CTRL
    HTTPS_CTRL = panel_security.HttpsListenerController(BIND, PanelHandler, ThreadingHTTPServer)
    sec_cfg = panel_security.load_security_cfg(SECURITY_CFG_FILE)
    if sec_cfg["https_enabled"]:
        try:
            cert_p, key_p = panel_security.ensure_self_signed_cert(
                TLS_DIR,
                lan_ip=_get_host_lan_ip(),
                hostname=platform.node(),
            )
            ok, msg = HTTPS_CTRL.start(sec_cfg["https_port"], cert_p, key_p)
            print(f"Reims-Book HTTPS: {msg}" if ok else f"Reims-Book HTTPS aviso: {msg}", flush=True)
        except RuntimeError as exc:
            print(f"Reims-Book HTTPS aviso: {exc}", flush=True)
    server = ThreadingHTTPServer((BIND, PORT), PanelHandler)
    print(f"Reims-Book panel listening on http://{BIND}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
