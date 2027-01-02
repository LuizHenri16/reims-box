#!/usr/bin/env python3
"""ReimsBox Web — painel mobile-first e ultraleve (100% Python stdlib, offline)."""

from __future__ import annotations

import gzip
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

_PANEL_DIR = str(Path(__file__).resolve().parent)
if _PANEL_DIR not in sys.path:
    sys.path.insert(0, _PANEL_DIR)

import audio as panel_audio  # noqa: E402
import backup as vm_backup  # noqa: E402
import display as panel_display  # noqa: E402
import network as panel_network  # noqa: E402
import paths as reims_paths  # noqa: E402
import security as panel_security  # noqa: E402
import system as panel_system  # noqa: E402
import telemetry as host_telemetry  # noqa: E402
import vm as panel_vm  # noqa: E402

HOME = Path.home()
PROJECT_DIR = Path(__file__).resolve().parent.parent
STATE_DIR = reims_paths.resolve_state_dir(HOME)
STATE_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = STATE_DIR / "last-task.log"
VMS_DIR = HOME / ".local" / "share" / "reims-ctl" / "vms"
REIMS_PREBUILT_DIR = HOME / "reims-ctl"
REIMS_SRC_DIR = HOME / ".local" / "src" / "reims-vgpu"
CFG_DIR = reims_paths.resolve_cfg_dir(HOME)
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
POWER_SUPPLY_DIR = Path("/sys/class/power_supply")
CPU_POLICY_DIR = Path("/sys/devices/system/cpu")
FIRSTBOOT_DONE_MARKER = Path("/var/lib/reims-box-firstboot.done")
LEGACY_FIRSTBOOT_DONE_MARKER = Path("/var/lib/reims-book-firstboot.done")
FIRSTBOOT_FAILED_MARKER = Path("/var/lib/reims-box-firstboot.failed")
FIRSTBOOT_LOG_FILE = Path("/var/log/reims-box-firstboot.log")
LEGACY_FIRSTBOOT_LOG_FILE = Path("/var/log/reims-book-firstboot.log")
PIPEWIRE_EQ_CONF = HOME / ".config" / "pipewire" / "pipewire.conf.d" / "99-reimsbox-eq.conf"
PIPEWIRE_MIC_CONF = HOME / ".config" / "pipewire" / "pipewire.conf.d" / "98-reimsbox-mic.conf"
PIPEWIRE_LATENCY_CONF = HOME / ".config" / "pipewire" / "pipewire.conf.d" / "10-reimsbox-lowlatency.conf"

HIST_LOCK = threading.Lock()
METRICS_HISTORY: dict[str, list[int]] = {"cpu": [], "ram": [], "temp": []}
AUTH_STORE = panel_security.AuthStore(AUTH_FILE)
RATE_LIMITER = panel_security.LoginRateLimiter()
HTTPS_CTRL: panel_security.HttpsListenerController | None = None
EQ_BANDS = panel_audio.EQ_BANDS
EQ_PRESETS = panel_audio.EQ_PRESETS
FORWARD_PRESETS = panel_network.FORWARD_PRESETS
tomllib = panel_vm.tomllib
_format_forward_spec = panel_network.format_forward_spec
_VM_LIST_CACHE: dict[str, Any] = {"ts": 0.0, "text": ""}

BIND = os.environ.get("REIMS_PANEL_BIND", "0.0.0.0")
PORT = int(os.environ.get("REIMS_PANEL_PORT", "8088"))

ENV = os.environ.copy()
ENV["PATH"] = f"{HOME / 'reims-ctl' / 'bin'}:{HOME / '.cargo' / 'bin'}:{ENV.get('PATH', '/usr/bin:/bin')}"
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
        res = subprocess.run(cmd, env=ENV, capture_output=True, text=True, timeout=timeout, check=False)
        return (res.stdout + res.stderr).strip()
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return f"({exc})"


# --- Delegating wrappers (preserve module-level API & test monkeypatch hooks) ---

def exec_terminal_command(cmd: str, timeout: int = 30) -> dict[str, Any]:
    return panel_system.exec_terminal_command(cmd, HOME, ENV, TERM_STATE, TERM_LOCK, timeout=timeout)


def get_ram_info() -> dict[str, Any]:
    return panel_system.get_ram_info()


def get_disk_info() -> dict[str, Any]:
    return panel_system.get_disk_info(HOME)


def build_apps_catalog(
    host_hdr: str,
    bat_present: bool,
    host_ip: str = "",
    forwards_map: dict[str, bool] | None = None,
) -> list[dict[str, Any]]:
    return panel_system.build_apps_catalog(host_hdr, bat_present, host_ip=host_ip, forwards_map=forwards_map)


def get_macos_onboarding() -> dict[str, Any]:
    return panel_vm.get_macos_onboarding(
        MACOS_CHOICE_FILE, MACOS_ONBOARD_STATE_FILE, VMS_DIR, ENV["PATH"], which_fn=shutil.which
    )


def _save_macos_onboarding_state(updates: dict[str, Any]) -> None:
    panel_vm.save_macos_onboarding_state(CFG_DIR, MACOS_ONBOARD_STATE_FILE, updates)


def get_setup_state() -> dict[str, Any]:
    return panel_system.get_setup_state(
        SETUP_STATE_FILE,
        SETUP_STAGES_DIR,
        FIRSTBOOT_DONE_MARKER,
        FIRSTBOOT_FAILED_MARKER,
        FIRSTBOOT_LOG_FILE,
        legacy_done_marker=LEGACY_FIRSTBOOT_DONE_MARKER,
        legacy_log_file=LEGACY_FIRSTBOOT_LOG_FILE,
    )


def get_brightness_info() -> dict[str, Any]:
    return panel_display.get_brightness_info(BACKLIGHT_DIR)


def set_brightness_pct(pct: int) -> tuple[bool, int, str]:
    return panel_display.set_brightness_pct(pct, BACKLIGHT_DIR, PROJECT_DIR, ENV)


def get_host_health() -> list[dict[str, Any]]:
    return panel_system.get_host_health(_RUN_DIR, run_quick)


def get_load_avg() -> str:
    return panel_system.get_load_avg()


def get_host_model() -> str:
    return panel_system.get_host_model()


def _detect_connected_drm_connectors() -> list[dict[str, Any]]:
    return panel_display.detect_connected_drm_connectors(Path("/sys/class/drm"))


def _parse_dtd(block: bytes) -> tuple[str, float] | None:
    return panel_display.parse_dtd(block)


def _parse_edid_modes(edid_path: Path) -> tuple[dict[str, list[float]], int | None]:
    return panel_display.parse_edid_modes(edid_path)


def _detect_sway_env() -> dict[str, str]:
    return panel_display.detect_sway_env(ENV, _RUN_DIR)


def _detect_wayland_env() -> dict[str, str]:
    return panel_display.detect_wayland_env(ENV, _RUN_DIR)


def _parse_sway_outputs(outputs_json: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return panel_display.parse_sway_outputs(outputs_json)


def _collect_sway_window_ids(tree: dict[str, Any]) -> list[int]:
    return panel_display.collect_sway_window_ids(tree)


def focus_primary_vm_window() -> tuple[bool, str]:
    return panel_display.focus_primary_vm_window(ENV["PATH"], _detect_sway_env(), which_fn=shutil.which, run_fn=subprocess.run)


def _parse_wlr_randr_outputs(wlr_text: str) -> dict[str, dict[str, Any]]:
    return panel_display.parse_wlr_randr_outputs(wlr_text)


def _order_monitors_with_primary(monitors: list[dict[str, Any]], primary: str) -> list[dict[str, Any]]:
    return panel_display.order_monitors_with_primary(monitors, primary)


def _filter_monitors_for_mode(monitors: list[dict[str, Any]], mode: str) -> tuple[list[dict[str, Any]], list[str]]:
    return panel_display.filter_monitors_for_mode(monitors, mode)


def compute_monitor_layout_positions(
    monitors: list[dict[str, Any]],
    layout: str = "right",
    mode: str = "extend",
    primary: str = "",
) -> list[tuple[str, int, int]]:
    return panel_display.compute_monitor_layout_positions(monitors, layout=layout, mode=mode, primary=primary)


def _pick_exact_mode_str(mon: dict[str, Any], target_res: str, target_hz: float | None) -> str | None:
    return panel_display.pick_exact_mode_str(mon, target_res, target_hz)


def _build_wlr_randr_args(*args: Any, **kwargs: Any) -> list[str]:
    return panel_display.build_wlr_randr_args(*args, **kwargs)


def _build_sway_output_cmds(*args: Any, **kwargs: Any) -> list[str]:
    return panel_display.build_sway_output_cmds(*args, **kwargs)


def get_display_info() -> dict[str, Any]:
    return panel_display.get_display_info(
        drm_conns=_detect_connected_drm_connectors(),
        display_cfg_file=DISPLAY_CFG_FILE,
        path_env=ENV["PATH"],
        host_model=get_host_model(),
        detect_sway_env_fn=_detect_sway_env,
        detect_wayland_env_fn=_detect_wayland_env,
        which_fn=shutil.which,
        run_fn=subprocess.run,
    )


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
    return panel_display.apply_display_cfg(
        resolution=resolution,
        refresh_hz=refresh_hz,
        cfg_dir=CFG_DIR,
        display_cfg_file=DISPLAY_CFG_FILE,
        autostart_vm_file=AUTOSTART_VM_FILE,
        project_dir=PROJECT_DIR,
        env=ENV,
        get_display_info_fn=get_display_info,
        detect_sway_env_fn=_detect_sway_env,
        detect_wayland_env_fn=_detect_wayland_env,
        which_fn=shutil.which,
        run_fn=subprocess.run,
        layout=layout,
        output=output,
        scale=scale,
        mode=mode,
        primary=primary,
        vrr=vrr,
    )


def _get_host_lan_ip() -> str:
    return panel_network.get_host_lan_ip(run_quick)


def _read_vm_forward_specs(vm: str) -> list[str]:
    return panel_network.read_vm_forward_specs(vm, VMS_DIR)


def compute_updated_forwards(current_specs: list[str], preset_id: str, enabled: bool) -> list[str]:
    return panel_network.compute_updated_forwards(current_specs, preset_id, enabled)


def get_vm_forwards_info(vm: str) -> dict[str, Any]:
    return panel_network.get_vm_forwards_info(vm, VMS_DIR, _get_host_lan_ip())


def parse_bt_sharing_status(raw: str) -> tuple[bool | None, str]:
    return panel_network.parse_bt_sharing_status(raw)


def get_vm_wireless_info(vm: str) -> dict[str, Any]:
    return panel_network.get_vm_wireless_info(vm, VMS_DIR, ENV["PATH"], run_quick, which_fn=shutil.which)


def get_gpu_name() -> str:
    return panel_vm.get_gpu_name(run_quick)


def get_hw_recommendation() -> dict[str, Any]:
    return panel_vm.get_hw_recommendation(get_ram_info(), get_gpu_name())


def evaluate_ram_safety(vm_ram_gb: float | int, host_total_mib: int | None = None) -> dict[str, Any]:
    tot = int(host_total_mib) if host_total_mib is not None else int(get_ram_info().get("total_mib", 0))
    return panel_vm.evaluate_ram_safety(vm_ram_gb, tot)


def list_vms_structured(vm_list_text: str) -> list[dict[str, Any]]:
    return panel_vm.list_vms_structured(vm_list_text, VMS_DIR)


def update_vm_toml(vm: str, cpus: int, ram_gb: int, resolution: str = "", borderless: bool | None = None) -> tuple[bool, str]:
    return panel_vm.update_vm_toml(vm, cpus, ram_gb, VMS_DIR, resolution=resolution, borderless=borderless)


def get_battery_info() -> dict[str, Any]:
    return panel_system.get_battery_info(POWER_SUPPLY_DIR)


def sync_cpu_epp_for_profile(profile: str) -> str | None:
    return panel_system.sync_cpu_epp_for_profile(profile, CPU_POLICY_DIR)


def get_thermal_info() -> dict[str, Any]:
    return panel_system.get_thermal_info()


def get_temps() -> dict[str, Any]:
    return panel_system.get_temps(ENV["PATH"], run_quick, which_fn=shutil.which)


def list_vulkan_icds() -> dict[str, Any]:
    return panel_system.list_vulkan_icds(VK_ICD_FILE)


def play_test_chime() -> tuple[bool, str]:
    return panel_audio.play_test_chime(ENV, which_fn=shutil.which)


def get_quantum() -> int:
    return panel_audio.get_quantum(PIPEWIRE_LATENCY_CONF)


def set_quantum(quantum: int) -> tuple[bool, str]:
    return panel_audio.set_quantum(quantum, CFG_DIR, EQ_STATE_FILE, PIPEWIRE_EQ_CONF, PIPEWIRE_LATENCY_CONF, ENV, run_quick)


def get_volume_keys_mode() -> str:
    return panel_audio.get_volume_keys_mode(CFG_DIR)


def set_volume_keys_mode(mode: str) -> tuple[bool, str]:
    return panel_audio.set_volume_keys_mode(
        mode, CFG_DIR, PROJECT_DIR, ENV, _detect_sway_env(), which_fn=shutil.which, run_fn=subprocess.run
    )


def record_history(cpu_pct: int, ram_pct: int, temp_c: int | None) -> dict[str, list[int]]:
    with HIST_LOCK:
        for k, v in (("cpu", cpu_pct), ("ram", ram_pct), ("temp", temp_c if temp_c is not None else 0)):
            arr = METRICS_HISTORY[k]
            arr.append(int(v))
            if len(arr) > 30:
                del arr[:-30]
        return {k: list(v) for k, v in METRICS_HISTORY.items()}


def load_custom_presets() -> dict[str, list[int]]:
    return panel_audio.load_custom_presets(EQ_CUSTOM_PRESETS_FILE)


def save_custom_presets(presets: dict[str, list[int]]) -> None:
    panel_audio.save_custom_presets(presets, CFG_DIR, EQ_CUSTOM_PRESETS_FILE)


def list_snapshots(vm: str) -> list[dict[str, str]]:
    return panel_vm.list_snapshots(vm, VMS_DIR, run_quick)


def is_pin_enabled() -> bool:
    return AUTH_STORE.is_enabled()


def verify_pin(pin: str, username: str = "") -> bool:
    return AUTH_STORE.verify(pin, username=username)


def set_pin_value(pin: str, username: str = "") -> None:
    AUTH_STORE.set_credentials(pin, username=username)


def get_boot_mode() -> str:
    return panel_system.get_boot_mode(BOOT_MODE_FILE, AUTO_CLI_FLAG)


def _run_nmcli(nmcli: str, args: list[str], timeout: int = 12) -> tuple[int, str, str]:
    return panel_network.run_nmcli(nmcli, args, ENV, timeout=timeout)


def get_wifi_info(rescan: bool = False) -> dict[str, Any]:
    return panel_network.get_wifi_info(rescan, ENV["PATH"], _run_nmcli, which_fn=shutil.which)


def connect_wifi_network(ssid: str, password: str) -> tuple[bool, str]:
    return panel_network.connect_wifi_network(ssid, password, ENV["PATH"], _run_nmcli, which_fn=shutil.which)


def load_eq_state() -> dict[str, Any]:
    return panel_audio.load_eq_state(EQ_STATE_FILE)


def write_pipewire_eq(enabled: bool, gains: list[int]) -> tuple[bool, str]:
    return panel_audio.write_pipewire_eq(
        enabled,
        gains,
        cfg_dir=CFG_DIR,
        eq_state_file=EQ_STATE_FILE,
        pipewire_eq_conf=PIPEWIRE_EQ_CONF,
        latency_conf=PIPEWIRE_LATENCY_CONF,
        env=ENV,
        run_quick_fn=run_quick,
        which_fn=shutil.which,
        run_fn=subprocess.run,
    )


def scan_audio_plugins() -> dict[str, Any]:
    return panel_audio.scan_audio_plugins(HOME)


def load_mic_state() -> dict[str, Any]:
    return panel_audio.load_mic_state(MIC_STATE_FILE)


def write_pipewire_mic_config(
    enabled: bool,
    engine: str,
    noise: bool,
    aec: bool,
    agc: bool,
    ladspa_path: str,
) -> tuple[bool, str]:
    return panel_audio.write_pipewire_mic_config(
        enabled, engine, noise, aec, agc, ladspa_path, CFG_DIR, MIC_STATE_FILE, PIPEWIRE_MIC_CONF, ENV, run_quick
    )


def get_audio_info() -> dict[str, Any]:
    return panel_audio.get_audio_info(
        HOME, CFG_DIR, EQ_STATE_FILE, EQ_CUSTOM_PRESETS_FILE, MIC_STATE_FILE, PIPEWIRE_LATENCY_CONF, ENV["PATH"], run_quick, which_fn=shutil.which
    )


def get_reims_engine_info(check_remote: bool = False, force: bool = False) -> dict[str, Any]:
    return panel_system.get_reims_engine_info(
        REIMS_PREBUILT_DIR, REIMS_SRC_DIR, ENV["PATH"], run_quick, which_fn=shutil.which, check_remote=check_remote, force=force
    )


def check_reimsbox_update(force: bool = False) -> dict[str, Any]:
    return panel_system.check_reimsbox_update(PROJECT_DIR, STATE_DIR, run_quick, force=force)


def read_log_tail(max_chars: int = 14000) -> str:
    if not LOG_FILE.exists():
        return ""
    try:
        return LOG_FILE.read_text(encoding="utf-8", errors="replace")[-max_chars:]
    except OSError:
        return ""


def sudo_needs_password() -> bool:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return False
    try:
        res = subprocess.run(["sudo", "-n", "true"], env=ENV, capture_output=True, timeout=3, check=False)
        return res.returncode != 0
    except (OSError, subprocess.SubprocessError):
        return True


def prepare_sudo_askpass(password: str | None) -> tuple[dict[str, str], Callable[[], None] | None, str]:
    """Valida senha sudo via stdin e cria SUDO_ASKPASS efemero (0700/0600).

    A senha nunca entra em argv, logs ou respostas JSON, e o diretorio temporario
    e removido assim que a tarefa em background termina.
    """
    if not sudo_needs_password():
        return {}, None, ""
    if not password:
        return {}, None, "Senha sudo necessária para executar esta ação pelo painel."
    try:
        check = subprocess.run(
            ["sudo", "-S", "-k", "-p", "", "true"],
            input=password + "\n",
            text=True,
            env=ENV,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {}, None, "Tempo esgotado ao validar a senha sudo."
    except OSError as exc:
        return {}, None, f"Falha ao executar sudo: {exc}"
    if check.returncode != 0:
        return {}, None, "Senha sudo incorreta."

    ask_dir = tempfile.mkdtemp(prefix="reims-sudo-")
    os.chmod(ask_dir, 0o700)
    pw_path = Path(ask_dir) / "pw"
    script_path = Path(ask_dir) / "askpass.sh"
    try:
        pw_path.write_text(password + "\n", encoding="utf-8")
        os.chmod(pw_path, 0o600)
        script_path.write_text(f"#!/usr/bin/env bash\ncat '{pw_path}'\n", encoding="utf-8")
        os.chmod(script_path, 0o700)
    except OSError as exc:
        shutil.rmtree(ask_dir, ignore_errors=True)
        return {}, None, f"Falha ao preparar autenticação sudo: {exc}"

    def _cleanup() -> None:
        shutil.rmtree(ask_dir, ignore_errors=True)

    return {"SUDO_ASKPASS": str(script_path)}, _cleanup, ""


def start_background_task(
    name: str,
    cmd: list[str],
    extra_env: dict[str, str] | None = None,
    restart_panel_on_ok: bool = False,
    cleanup_fn: Callable[[], None] | None = None,
) -> tuple[bool, str]:
    with TASK_LOCK:
        if TASK_STATE["running"]:
            if cleanup_fn:
                cleanup_fn()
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

    def _worker() -> None:
        code = 1
        task_env = ENV.copy()
        if extra_env:
            task_env.update(extra_env)
        try:
            with LOG_FILE.open("w", encoding="utf-8") as logf:
                logf.write(f"$ {' '.join(cmd)}\n\n")
                logf.flush()
                proc = subprocess.Popen(
                    cmd,
                    env=task_env,
                    stdout=logf,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                code = proc.wait()
        except FileNotFoundError as exc:
            LOG_FILE.write_text(f"Comando não encontrado: {exc}\n", encoding="utf-8")
            code = 127
        finally:
            if cleanup_fn:
                try:
                    cleanup_fn()
                except Exception:
                    pass
            with TASK_LOCK:
                TASK_STATE["running"] = False
                TASK_STATE["exit_code"] = code
                TASK_STATE["finished_at"] = int(time.time())
            if restart_panel_on_ok and code == 0:
                time.sleep(0.8)
                os._exit(0)

    threading.Thread(target=_worker, daemon=True).start()
    return True, f"Tarefa iniciada: {name}"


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

    def _worker() -> None:
        code = 0
        try:
            with LOG_FILE.open("w", encoding="utf-8") as logf:
                logf.write(f"=== {name} ===\n\n")
                logf.flush()

                def _emit(line: str) -> None:
                    logf.write(line.rstrip("\n") + "\n")
                    logf.flush()

                fn(_emit)
                _emit("\nConcluído com sucesso!")
        except Exception as exc:
            code = 1
            try:
                with LOG_FILE.open("a", encoding="utf-8") as logf:
                    logf.write(f"\nERRO: {exc}\n")
            except OSError:
                pass
        finally:
            with TASK_LOCK:
                TASK_STATE["running"] = False
                TASK_STATE["exit_code"] = code
                TASK_STATE["finished_at"] = int(time.time())

    threading.Thread(target=_worker, daemon=True).start()
    return True, f"Tarefa iniciada: {name}"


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
        "require_lan_auth": cfg.get("require_lan_auth", True),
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

    def _auth_state(self) -> tuple[bool, bool]:
        cfg = panel_security.load_security_cfg(SECURITY_CFG_FILE)
        return panel_security.is_request_authorized(
            AUTH_STORE,
            self._session_cookie_id(),
            self._client_ip(),
            require_lan_auth=bool(cfg.get("require_lan_auth", True)),
        )

    def _is_authed(self) -> bool:
        ok, _ = self._auth_state()
        return ok

    def _reject_unauthed(self, setup_required: bool) -> None:
        if setup_required:
            self.send_json(
                {
                    "error": "Primeiro acesso pela rede local: crie uma senha ou PIN para continuar.",
                    "setup_required": True,
                },
                status=HTTPStatus.UNAUTHORIZED,
            )
        else:
            self.send_json({"error": "Autenticação obrigatória"}, status=HTTPStatus.UNAUTHORIZED)

    def _read_json(self) -> dict[str, Any] | None:
        length = int(self.headers.get("Content-Length", "0"))
        try:
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return None

    def _serve_macos_app_installer(
        self,
        host_hdr: str,
        swift_route: str,
        swift_filename: str,
        app_bundle: str,
        exec_name: str,
        bundle_id: str,
        display_name: str,
        version: str,
    ) -> None:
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
echo "==> Baixando {swift_filename} de ${{BASE_URL}}..."
curl -fsSL "${{BASE_URL}}{swift_route}" -o "${{TMP_DIR}}/{swift_filename}"
APP_DIR="${{HOME}}/Applications/{app_bundle}"
BIN_PATH="${{APP_DIR}}/Contents/MacOS/{exec_name}"
AGENT_PLIST="${{HOME}}/Library/LaunchAgents/{bundle_id}.plist"
mkdir -p "${{HOME}}/.config" "${{APP_DIR}}/Contents/MacOS" "${{HOME}}/Library/LaunchAgents"
echo "${{BASE_URL}}" > "${{HOME}}/.config/reimsbox-host"
echo "==> Compilando {app_bundle}..."
swiftc -O -framework Cocoa "${{TMP_DIR}}/{swift_filename}" -o "${{BIN_PATH}}"
cat > "${{APP_DIR}}/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key><string>{exec_name}</string>
  <key>CFBundleIdentifier</key><string>{bundle_id}</string>
  <key>CFBundleName</key><string>{display_name}</string>
  <key>CFBundleShortVersionString</key><string>{version}</string>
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
  <key>Label</key><string>{bundle_id}</string>
  <key>ProgramArguments</key><array><string>${{BIN_PATH}}</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><false/>
</dict>
</plist>
PLIST
launchctl bootout "gui/$(id -u)" "${{AGENT_PLIST}}" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "${{AGENT_PLIST}}" >/dev/null 2>&1 || open "${{APP_DIR}}"
echo "{display_name} instalado/atualizado na barra de menus!"
"""
        raw = script.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/x-shellscript; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="install-{exec_name.lower()}.sh"')
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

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
            logo_file = PROJECT_DIR / "assets" / "logo.svg"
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
            info = AUTH_STORE.info()
            _, setup_req = self._auth_state()
            info["is_lan"] = not panel_security.is_local_or_vm_ip(self._client_ip())
            info["setup_required"] = setup_req
            self.send_json(info)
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

        # App installer scripts & Swift sources are public so `curl ... | bash` works inside macOS VM
        if path == "/api/apps/battery/ReimsBattery.swift":
            src = PROJECT_DIR / "macos" / "ReimsBattery.swift"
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
            self._serve_macos_app_installer(
                host_hdr=host_hdr,
                swift_route="/api/apps/battery/ReimsBattery.swift",
                swift_filename="ReimsBattery.swift",
                app_bundle="ReimsBoxBattery.app",
                exec_name="ReimsBoxBattery",
                bundle_id="local.reimsbox.battery",
                display_name="ReimsBox Battery",
                version="1.2",
            )
            return

        if path == "/api/apps/quickcontrol/ReimsQuickControl.swift":
            src = PROJECT_DIR / "macos" / "ReimsQuickControl.swift"
            if not src.is_file():
                self.send_json({"error": "ReimsQuickControl.swift não encontrado"}, status=HTTPStatus.NOT_FOUND)
                return
            raw = src.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/apps/quickcontrol/install.sh":
            host_hdr = self.headers.get("Host") or f"127.0.0.1:{PORT}"
            self._serve_macos_app_installer(
                host_hdr=host_hdr,
                swift_route="/api/apps/quickcontrol/ReimsQuickControl.swift",
                swift_filename="ReimsQuickControl.swift",
                app_bundle="ReimsBoxQuickControl.app",
                exec_name="ReimsBoxQuickControl",
                bundle_id="local.reimsbox.quickcontrol",
                display_name="ReimsBox Quick Control",
                version="1.0",
            )
            return

        authed, setup_req = self._auth_state()
        if not authed:
            self._reject_unauthed(setup_req)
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

        if path == "/api/vm/ram-safety":
            qs = parse_qs(parsed.query)
            try:
                ram_gb = float(qs.get("ram_gb", ["10"])[0])
            except (TypeError, ValueError):
                ram_gb = 10.0
            self.send_json(evaluate_ram_safety(ram_gb))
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

        if path == "/api/system/sudo-status":
            self.send_json({"needs_password": sudo_needs_password()})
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

        if path == "/api/quickcontrol":
            aud = get_audio_info()
            self.send_json(
                {
                    "audio": {
                        "available": aud.get("available", False),
                        "volume": aud.get("volume", 100),
                        "muted": aud.get("muted", False),
                        "sinks": aud.get("sinks", []),
                        "eq": aud.get("eq", {"enabled": False, "gains": [0, 0, 0, 0, 0]}),
                        "custom_presets": aud.get("custom_presets", {}),
                    },
                    "thermal": get_thermal_info(),
                    "brightness": get_brightness_info(),
                    "battery": get_battery_info(),
                    "host_model": get_host_model(),
                }
            )
            return

        if path == "/api/audio/volume-keys":
            self.send_json({"mode": get_volume_keys_mode()})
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
            boot_vm = AUTOSTART_VM_FILE.read_text(encoding="utf-8").strip() if AUTOSTART_VM_FILE.exists() else "mac"
            fwd_info = get_vm_forwards_info(boot_vm or "mac")
            fw_map = {str(p["id"]): bool(p["enabled"]) for p in fwd_info.get("presets", [])}
            apps = build_apps_catalog(host_hdr, bat_present, host_ip=fwd_info.get("host_ip", ""), forwards_map=fw_map)
            self.send_json({"apps": apps, "host_url": f"http://{host_hdr}", "vm": boot_vm or "mac"})
            return

        if path == "/api/apps/deskflow/install.sh":
            mdns_name = f"{platform.node().split('.')[0]}.local"
            host_user = ENV.get("USER") or "reims"
            script = f"""#!/usr/bin/env bash
set -euo pipefail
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

        # Allow initial credential setup from LAN ONLY when no password/PIN has been configured yet (#10)
        if path == "/api/auth/set" and not AUTH_STORE.is_enabled():
            is_lan = not panel_security.is_local_or_vm_ip(self._client_ip())
            username = str(body.get("username", "")).strip()
            secret = str(body.get("password") if "password" in body else body.get("pin", "")).strip()
            if is_lan and not secret:
                self.send_json({"error": "Informe uma senha ou PIN para liberar o acesso na LAN."}, status=HTTPStatus.BAD_REQUEST)
                return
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

        authed, setup_req = self._auth_state()
        if not authed:
            self._reject_unauthed(setup_req)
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
            req_lan = bool(body.get("require_lan_auth", cfg.get("require_lan_auth", True)))
            regen = bool(body.get("regenerate_cert", False))
            if enabled and not AUTH_STORE.is_enabled():
                self.send_json(
                    {"error": "Defina um usuário/senha (ou PIN) antes de ativar o HTTPS na rede local."},
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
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
                "require_lan_auth": req_lan,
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
                    vm=vm, vms_dir=VMS_DIR, dest_dir=dest_dir, compression=compression, include_opencore=include_oc, path_env=ENV["PATH"], log=emit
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
                    archive=archive, vms_dir=VMS_DIR, target_vm=target_vm, overwrite=overwrite, path_env=ENV["PATH"], log=emit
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
                    reims_bin, "create", info["vm_name"],
                    "--macos", info["macos"],
                    "--cpus", str(info["cpus"]),
                    "--memory", f"{info['ram_gb']}G",
                    "--disk-size", f"{info['disk_gb']}G",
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
            launch_script = str(PROJECT_DIR / "scripts" / "launch-vm.sh")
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
                    {"error": "Sem permissão. Rode reimsbox repair no terminal/SSH."},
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
                    {"error": "Sem permissão. Rode reimsbox repair no terminal/SSH."},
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
            vrr_val: bool | None = bool(raw_vrr) if raw_vrr is not None else None
            ok, msg = apply_display_cfg(
                res_val, hz_val, layout=layout_val, output=out_val, scale=scale_val, mode=mode_val, primary=primary_val, vrr=vrr_val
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
                    self.send_json({"error": "Desligue a VM antes de alterar port-forwards."}, status=HTTPStatus.CONFLICT)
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
                self.send_json({"error": (res.stderr or res.stdout).strip() or "Falha ao atualizar --forward"}, status=HTTPStatus.BAD_REQUEST)
                return
            fwd_info = get_vm_forwards_info(vm)
            label = FORWARD_PRESETS[preset_id]["label"]
            addr = FORWARD_PRESETS[preset_id]["addr_tpl"].format(ip=fwd_info["host_ip"])
            msg = f"{label} ativado! Conecte em {addr} após iniciar '{vm}'." if enabled else f"{label} desativado em '{vm}'."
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
                        {"error": "O serviço bluetooth-sharing exige senha sudo (sem TTY no painel). Rode no SSH/terminal do host: reims-ctl bluetooth-sharing install"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                ok, msg = start_background_task("Instalar bluetooth-sharing", [reims_bin, "bluetooth-sharing", "install"])
                if not ok:
                    self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                    return
                self.send_json({"ok": True, "message": "Instalação do serviço Bluetooth/AirDrop iniciada! Acompanhe na aba Logs."})
                return
            vm_list = run_quick([reims_bin, "list"])
            for info_vm in list_vms_structured(vm_list):
                if info_vm["name"] == vm and info_vm["running"]:
                    self.send_json({"error": "Desligue a VM antes de alterar Wireless/Bluetooth."}, status=HTTPStatus.CONFLICT)
                    return
            enabled = bool(body.get("enabled", False))
            res = subprocess.run(
                [reims_bin, "set", vm, "--wireless", "true" if enabled else "false"],
                env=ENV, capture_output=True, text=True, timeout=20, check=False,
            )
            if res.returncode != 0:
                self.send_json({"error": (res.stderr or res.stdout).strip() or "Falha ao alterar --wireless"}, status=HTTPStatus.BAD_REQUEST)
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

        if path == "/api/audio/volume-keys":
            mode = str(body.get("mode", "")).strip().lower()
            ok, msg = set_volume_keys_mode(mode)
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.BAD_REQUEST)
                return
            self.send_json({"ok": True, "mode": mode, "message": msg})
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
            sudo_env, sudo_cleanup, sudo_err = prepare_sudo_askpass(body.get("sudo_password"))
            if sudo_err:
                self.send_json({"error": sudo_err, "needs_sudo": True}, status=HTTPStatus.UNAUTHORIZED)
                return
            repair_script = str(PROJECT_DIR / "scripts" / "setup-all.sh")
            ok, msg = start_background_task(
                "Reparar / Reaplicar Host",
                ["bash", repair_script, "--repair"],
                extra_env=sudo_env,
                cleanup_fn=sudo_cleanup,
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            self.send_json({"ok": True, "message": "Reparo unificado iniciado! Acompanhe na aba Logs."})
            return

        if path == "/api/system/apply-tuning":
            sudo_env, sudo_cleanup, sudo_err = prepare_sudo_askpass(body.get("sudo_password"))
            if sudo_err:
                self.send_json({"error": sudo_err, "needs_sudo": True}, status=HTTPStatus.UNAUTHORIZED)
                return
            tuning_script = str(PROJECT_DIR / "scripts" / "apply-host-tuning.sh")
            ok, msg = start_background_task(
                "Aplicar otimizações do host",
                ["bash", tuning_script],
                extra_env=sudo_env,
                cleanup_fn=sudo_cleanup,
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            self.send_json({"ok": True, "message": "Aplicando otimizações do host! Acompanhe na aba Logs."})
            return

        if path == "/api/system/update":
            upd_script = str(PROJECT_DIR / "scripts" / "update.sh")
            with_reims = bool(body.get("with_reims", False))
            reims_mode = str(body.get("reims_mode") or "").strip().lower()
            sudo_env: dict[str, str] = {}
            sudo_cleanup: Callable[[], None] | None = None
            raw_pw = body.get("sudo_password")
            if raw_pw:
                sudo_env, sudo_cleanup, sudo_err = prepare_sudo_askpass(str(raw_pw))
                if sudo_err:
                    self.send_json({"error": sudo_err, "needs_sudo": True}, status=HTTPStatus.UNAUTHORIZED)
                    return
            cmd = ["bash", upd_script]
            if reims_mode in ("auto", "stable", "nightly", "source"):
                cmd += ["--reims-mode", reims_mode]
            elif with_reims:
                cmd += ["--reims"]
            task_env = {"REIMS_PANEL_SELF_UPDATE": "1", **sudo_env}
            ok, msg = start_background_task(
                "Atualizar ReimsBox",
                cmd,
                extra_env=task_env,
                restart_panel_on_ok=True,
                cleanup_fn=sudo_cleanup,
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            panel_system.invalidate_update_cache()
            self.send_json({"ok": True, "message": "Atualização iniciada! Reconectando em alguns segundos..."})
            return

        if path == "/api/system/rollback":
            rb = panel_system.read_rollback_info(STATE_DIR)
            if not rb.get("available"):
                self.send_json({"error": "Nenhum ponto de rollback disponível no momento."}, status=HTTPStatus.BAD_REQUEST)
                return
            sudo_env = {}
            sudo_cleanup = None
            raw_pw = body.get("sudo_password")
            if raw_pw:
                sudo_env, sudo_cleanup, sudo_err = prepare_sudo_askpass(str(raw_pw))
                if sudo_err:
                    self.send_json({"error": sudo_err, "needs_sudo": True}, status=HTTPStatus.UNAUTHORIZED)
                    return
            upd_script = str(PROJECT_DIR / "scripts" / "update.sh")
            ok, msg = start_background_task(
                f"Rollback ReimsBox ({rb['short']})",
                ["bash", upd_script, "--rollback"],
                extra_env={"REIMS_PANEL_SELF_UPDATE": "1", **sudo_env},
                restart_panel_on_ok=True,
                cleanup_fn=sudo_cleanup,
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            panel_system.invalidate_update_cache()
            self.send_json({"ok": True, "message": f"Voltando para {rb['short']}! Reconectando em alguns segundos..."})
            return

        if path == "/api/system/reims-engine/update":
            mode = str(body.get("mode") or "stable").strip().lower()
            if mode not in ("stable", "nightly", "source"):
                self.send_json({"error": "Modo inválido (use stable, nightly ou source)."}, status=HTTPStatus.BAD_REQUEST)
                return
            upd_script = str(PROJECT_DIR / "scripts" / "update.sh")
            labels = {
                "stable": "Atualizar reims-ctl (pré-compilado estável)",
                "nightly": "Atualizar reims-ctl (pré-compilado nightly)",
                "source": "Compilar reims-ctl no host (master)",
            }
            ok, msg = start_background_task(
                labels[mode], ["bash", upd_script, "--reims-only", "--reims-mode", mode], restart_panel_on_ok=False
            )
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.CONFLICT)
                return
            panel_system.invalidate_engine_cache()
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
            elif AUTOSTART_FLAG.exists():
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
                    self.send_json({"error": "Desligue a VM antes de expandir o disco."}, status=HTTPStatus.CONFLICT)
                    return
            disk_path = VMS_DIR / vm / "disk.qcow2"
            if not disk_path.exists():
                self.send_json({"error": f"Disco não encontrado: {disk_path}"}, status=HTTPStatus.NOT_FOUND)
                return
            try:
                res = subprocess.run(
                    ["qemu-img", "resize", str(disk_path), f"+{add_gb}G"],
                    env=ENV, capture_output=True, text=True, timeout=30, check=False,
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
                    self.send_json({"error": "Desligue a VM antes de editar CPU/RAM."}, status=HTTPStatus.CONFLICT)
                    return
            resolution = str(body.get("resolution", "")).strip()
            borderless = body.get("borderless")
            bl_bool = bool(borderless) if isinstance(borderless, bool) else None
            ok, msg = update_vm_toml(vm, cpus, ram_gb, resolution, bl_bool)
            if not ok:
                self.send_json({"error": msg}, status=HTTPStatus.BAD_REQUEST)
                return
            safety = evaluate_ram_safety(ram_gb)
            self.send_json({"ok": True, "message": msg, "ram_safety": safety})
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

        launch_script = str(PROJECT_DIR / "scripts" / "launch-vm.sh")
        commands: dict[str, tuple[str, list[str]]] = {
            "doctor": ("reims-ctl doctor", ["reims-ctl", "doctor"]),
            "vulkan": ("vulkaninfo --summary", ["vulkaninfo", "--summary"]),
            "usb": ("Listar USB", ["reims-ctl", "usb"] if shutil.which("reims-ctl", path=ENV["PATH"]) else ["lsusb"]),
            "create": (
                f"Criar {macos} ({cpus}C / {ram_gb}G / {disk_gb}G)",
                ["reims-ctl", "create", vm, "--macos", macos, "--cpus", str(cpus), "--memory", f"{ram_gb}G", "--disk-size", f"{disk_gb}G"],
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
        resp: dict[str, Any] = {"ok": True, "message": msg, "task": label}
        if action == "create":
            resp["ram_safety"] = evaluate_ram_safety(ram_gb)
        self.send_json(resp)


_load_static_cache()


def main() -> None:
    global HTTPS_CTRL
    HTTPS_CTRL = panel_security.HttpsListenerController(BIND, PanelHandler, ThreadingHTTPServer)
    sec_cfg = panel_security.load_security_cfg(SECURITY_CFG_FILE)
    if sec_cfg["https_enabled"] and AUTH_STORE.is_enabled():
        try:
            cert_p, key_p = panel_security.ensure_self_signed_cert(
                TLS_DIR, lan_ip=_get_host_lan_ip(), hostname=platform.node()
            )
            ok, msg = HTTPS_CTRL.start(sec_cfg["https_port"], cert_p, key_p)
            print(f"ReimsBox HTTPS: {msg}" if ok else f"ReimsBox HTTPS aviso: {msg}", flush=True)
        except RuntimeError as exc:
            print(f"ReimsBox HTTPS aviso: {exc}", flush=True)
    server = ThreadingHTTPServer((BIND, PORT), PanelHandler)
    print(f"ReimsBox panel listening on http://{BIND}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
