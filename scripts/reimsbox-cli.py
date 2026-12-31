#!/usr/bin/env python3
"""ReimsBox CLI — interface interativa acessivel e leve (100% Python stdlib)."""

from __future__ import annotations

import io
import json
import math
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+ (Debian 13 traz Python 3.13)
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

HOME = Path.home()
SCRIPT_DIR = Path(__file__).resolve().parent
_PANEL_DIR = str(SCRIPT_DIR.parent / "panel")
if _PANEL_DIR not in sys.path:
    sys.path.insert(0, _PANEL_DIR)
import paths as reims_paths  # noqa: E402

VMS_DIR = HOME / ".local" / "share" / "reims-ctl" / "vms"
CFG_DIR = reims_paths.resolve_cfg_dir(HOME)
STATE_DIR = reims_paths.resolve_state_dir(HOME)
AUTOSTART_FLAG = CFG_DIR / "autostart"
AUTOSTART_VM_FILE = CFG_DIR / "autostart-vm"
AUTO_CLI_FLAG = CFG_DIR / "auto-cli"
SKIP_POWEROFF_FLAG = STATE_DIR / "no-poweroff-once"
VK_ICD_FILE = CFG_DIR / "vulkan-icd"
AUTH_FILE = CFG_DIR / "panel-auth.json"
EQ_STATE_FILE = CFG_DIR / "audio-eq.json"
PIPEWIRE_EQ_CONF = HOME / ".config" / "pipewire" / "pipewire.conf.d" / "99-reimsbox-eq.conf"

ENV = os.environ.copy()
ENV["PATH"] = f"{HOME / '.cargo' / 'bin'}:{ENV.get('PATH', '/usr/bin:/bin')}"
_UID = os.getuid() if hasattr(os, "getuid") else 1000
_RUN_DIR = Path(f"/run/user/{_UID}")
ENV.setdefault("XDG_RUNTIME_DIR", str(_RUN_DIR))
ENV.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={_RUN_DIR}/bus")

USE_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None

# Paleta ANSI proxima ao design system ReimsBox (grafite, lime, menta, ambar, coral)
C_RESET = "0"
C_BOLD = "1"
C_DIM = "90"
C_WHITE = "1;97"
C_LIME = "1;93"
C_MINT = "1;92"
C_AMBER = "33"
C_CORAL = "1;91"
C_CYAN = "36"

ASCII_LOGO = [
    "  ____      _                 ____            ",
    " |  _ \\ ___(_)_ __ ___  ___  | __ )  _____  __",
    " | |_) / _ \\ | '_ ` _ \\/ __| |  _ \\ / _ \\ \\/ /",
    " |  _ <  __/ | | | | | \\__ \\ | |_) | (_) >  < ",
    " |_| \\_\\___|_|_| |_| |_|___/ |____/ \\___/_/\\_\\",
]

EQ_PRESETS: dict[str, list[int]] = {
    "flat": [0, 0, 0, 0, 0],
    "notebook": [5, 3, 1, 3, 4],
    "bass": [7, 4, 0, 1, 2],
    "voice": [-2, 1, 5, 4, 0],
    "cinema": [6, 2, -1, 3, 5],
}


def c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[{C_RESET}m" if USE_COLOR else text


def clear() -> None:
    if sys.stdout.isatty():
        print("\033[2J\033[H", end="")


def rule(width: int = 74) -> str:
    return c(C_DIM, "─" * width)


def header_box(title: str) -> None:
    w = 72
    print()
    print(c(C_AMBER, "┌" + "─" * w + "┐"))
    print(c(C_AMBER, "│") + c(C_WHITE, f"  {title}".ljust(w)) + c(C_AMBER, "│"))
    print(c(C_AMBER, "└" + "─" * w + "┘"))


def pause(msg: str = "Pressione Enter para voltar ao menu...") -> None:
    try:
        input(f"\n{c(C_DIM, msg)}")
    except (EOFError, KeyboardInterrupt):
        print()


def ask(prompt: str, default: str = "") -> str:
    suffix = f" {c(C_DIM, f'[{default}]')}" if default else ""
    try:
        val = input(f"{c(C_MINT, '›')} {prompt}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    return val or default


def ask_int(prompt: str, default: int, min_v: int, max_v: int) -> int:
    while True:
        raw = ask(prompt, str(default))
        try:
            n = int(raw)
            if min_v <= n <= max_v:
                return n
        except ValueError:
            pass
        print(c(C_CORAL, f"  Valor invalido. Digite um numero entre {min_v} e {max_v}."))


def run_cmd(cmd: list[str], capture: bool = False, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            cmd,
            env=ENV,
            text=True,
            capture_output=capture,
            timeout=timeout,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(cmd, 1, "", str(exc))


def get_ram_gb() -> tuple[float, float]:
    try:
        info: dict[str, int] = {}
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2:
                    info[parts[0].rstrip(":")] = int(parts[1])
        total = info.get("MemTotal", 0) / (1024 * 1024)
        avail = info.get("MemAvailable", 0) / (1024 * 1024)
        return round(avail, 1), round(total, 1)
    except OSError:
        return 0.0, 0.0


def get_temp_summary() -> str:
    cpu_c: int | None = None
    try:
        for z in sorted(Path("/sys/class/thermal").glob("thermal_zone*")):
            tf = z / "temp"
            ty = z / "type"
            if tf.exists():
                tname = ty.read_text(encoding="utf-8", errors="ignore").lower() if ty.exists() else ""
                val = int(tf.read_text(encoding="utf-8").strip()) // 1000
                if 15 <= val <= 115:
                    if any(k in tname for k in ("x86_pkg", "cpu", "acpitz", "k10temp")):
                        cpu_c = val
                        break
                    if cpu_c is None:
                        cpu_c = val
    except Exception:
        pass
    return f"{cpu_c}°C" if cpu_c is not None else "N/D"


def get_battery_brief() -> tuple[bool, str]:
    bats = sorted(Path("/sys/class/power_supply").glob("BAT*"))
    if not bats:
        return False, ""
    try:
        pct = int((bats[0] / "capacity").read_text(encoding="utf-8").strip())
        st = (bats[0] / "status").read_text(encoding="utf-8").strip()
        sym = "⚡" if st in ("Charging", "Full", "Not charging") else "🔋"
        return True, f"{pct}% {sym}"
    except OSError:
        return False, ""


def get_health_badges() -> str:
    rel = platform.release()
    m = re.match(r"^(\d+)\.(\d+)", rel)
    k_ok = bool(m and (int(m.group(1)), int(m.group(2))) >= (7, 2))
    checks = [
        (f"Kernel {rel.split('-')[0]}", k_ok),
        ("KVM", Path("/dev/kvm").exists()),
        ("udmabuf", Path("/dev/udmabuf").exists()),
        ("Vulkan", bool(list(Path("/usr/share/vulkan/icd.d").glob("*.json"))) if Path("/usr/share/vulkan/icd.d").exists() else False),
        ("PipeWire", (_RUN_DIR / "pipewire-0").exists() or (_RUN_DIR / "pulse" / "native").exists()),
    ]
    out = []
    for label, ok in checks:
        out.append(c(C_MINT, f"● {label}") if ok else c(C_CORAL, f"○ {label}"))
    return "  ".join(out)


def detect_gpu() -> tuple[str, str]:
    out = run_cmd(["vulkaninfo", "--summary"], capture=True, timeout=4).stdout
    for line in out.splitlines():
        if "deviceName" in line and "llvmpipe" not in line.lower():
            name = line.split("=", 1)[-1].strip()
            low = name.lower()
            if any(k in low for k in ("nvidia", "geforce", "rtx", "gtx")):
                return name, "nvidia"
            if any(k in low for k in ("amd", "radeon")):
                return name, "amd"
            if any(k in low for k in ("intel", "iris", "uhd", "arc")):
                return name, "intel"
            return name, "unknown"
    pci = run_cmd(["lspci"], capture=True, timeout=4).stdout
    for line in pci.splitlines():
        if any(k in line for k in ("VGA compatible controller", "Display controller")):
            name = line.split(":", 2)[-1].strip()
            low = name.lower()
            kind = "nvidia" if "nvidia" in low else ("amd" if ("amd" in low or "ati" in low) else ("intel" if "intel" in low else "unknown"))
            return name, kind
    return "GPU nao detectada", "unknown"


def get_host_ip() -> str:
    out = run_cmd(["hostname", "-I"], capture=True, timeout=3).stdout.strip()
    return out.split()[0] if out else "sem IP"


def recommended_defaults() -> tuple[int, int, str]:
    threads = os.cpu_count() or 4
    _, total_ram = get_ram_gb()
    _, gpu_kind = detect_gpu()
    rec_cpu = max(2, min(threads - 2 if threads > 4 else threads, max(4, threads // 2)))
    rec_ram = max(4, min(int(total_ram * 0.65), max(4, int(total_ram) - 3))) if total_ram >= 6 else 4
    rec_os = "sequoia" if gpu_kind == "intel" else "tahoe"
    return rec_cpu, rec_ram, rec_os


def find_value(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for k in keys:
        if k in data:
            return data[k]
    for v in data.values():
        if isinstance(v, dict):
            found = find_value(v, keys)
            if found is not None:
                return found
    return None


def list_vms() -> list[dict[str, Any]]:
    vms: list[dict[str, Any]] = []
    if not VMS_DIR.exists():
        return vms
    list_txt = run_cmd(["reims-ctl", "list"], capture=True, timeout=5).stdout.lower().splitlines()
    for entry in sorted(VMS_DIR.iterdir()):
        if not entry.is_dir():
            continue
        cfg = entry / "vm.toml"
        cpus = None
        mem_gb = None
        res = "1920x1080"
        borderless = False
        profile = "q35-x86_64"
        if cfg.exists() and tomllib is not None:
            try:
                d = tomllib.loads(cfg.read_text(encoding="utf-8", errors="replace"))
                cpus = find_value(d, ("cpus", "vcpus", "cores"))
                mv = find_value(d, ("memory_mib", "ram_mib", "memory_mb", "memory", "ram"))
                if isinstance(mv, (int, float)):
                    mem_gb = int(round(mv / 1024)) if mv >= 256 else int(mv)
                elif isinstance(mv, str):
                    m = re.search(r"\d+", mv)
                    mem_gb = int(m.group(0)) if m else None
                res = str(find_value(d, ("resolution",)) or res)
                borderless = bool(find_value(d, ("borderless",)) or False)
                profile = str(find_value(d, ("profile",)) or profile)
            except Exception:
                pass
        running = any(
            entry.name.lower() in ln and ("running" in ln or "active" in ln)
            for ln in list_txt
        )
        vms.append(
            {
                "name": entry.name,
                "cpus": cpus,
                "mem_gb": mem_gb,
                "res": res,
                "borderless": borderless,
                "profile": profile,
                "running": running,
            }
        )
    return vms


def pick_vm(vms: list[dict[str, Any]], prompt: str = "Escolha a VM") -> dict[str, Any] | None:
    if not vms:
        print(c(C_AMBER, "  Nenhuma VM encontrada ainda. Use a opcao [3] para criar."))
        return None
    if len(vms) == 1:
        return vms[0]
    print()
    for idx, vm in enumerate(vms, 1):
        st = c(C_MINT, "RODANDO") if vm["running"] else c(C_DIM, "parada")
        print(f"  {c(C_WHITE, str(idx))}) {vm['name']} [{st}] — {vm['cpus']}C / {vm['mem_gb']}GB / {vm['res']}")
    i = ask_int(prompt, 1, 1, len(vms)) - 1
    return vms[i]


def update_vm_toml(vm_name: str, cpus: int, ram_gb: int, res: str, borderless: bool) -> bool:
    cfg = VMS_DIR / vm_name / "vm.toml"
    if not cfg.exists():
        print(c(C_CORAL, f"  Arquivo nao encontrado: {cfg}"))
        return False
    raw = cfg.read_text(encoding="utf-8")
    upd = re.sub(r"^(\s*(?:cpus|vcpus|cores)\s*=\s*)\d+", rf"\g<1>{cpus}", raw, count=1, flags=re.MULTILINE)
    if re.search(r"^\s*(?:memory_mib|ram_mib|memory_mb)\s*=", upd, flags=re.MULTILINE):
        upd = re.sub(r"^(\s*(?:memory_mib|ram_mib|memory_mb)\s*=\s*)\d+", rf"\g<1>{ram_gb * 1024}", upd, count=1, flags=re.MULTILINE)
    elif re.search(r'^\s*(?:memory|ram)\s*=\s*"', upd, flags=re.MULTILINE):
        upd = re.sub(r'^(\s*(?:memory|ram)\s*=\s*)"[^"]*"', rf'\g<1>"{ram_gb}G"', upd, count=1, flags=re.MULTILINE)
    if re.match(r"^\d{3,5}x\d{3,5}$", res):
        upd = re.sub(r'^(\s*resolution\s*=\s*)"[^"]*"', rf'\g<1>"{res}"', upd, count=1, flags=re.MULTILINE)
    bl = "true" if borderless else "false"
    upd = re.sub(r"^(\s*borderless\s*=\s*)(?:true|false)", rf"\g<1>{bl}", upd, count=1, flags=re.MULTILINE)
    shutil.copy2(cfg, cfg.with_suffix(".toml.bak"))
    cfg.write_text(upd, encoding="utf-8")
    print(c(C_MINT, f"  Configuracao de '{vm_name}' salva (backup em vm.toml.bak)."))
    return True


def action_start() -> None:
    vm = pick_vm(list_vms(), "VM para iniciar")
    if not vm:
        return
    print(c(C_CYAN, f"\n  Iniciando '{vm['name']}'..."))
    run_cmd(["bash", str(SCRIPT_DIR / "launch-vm.sh"), vm["name"]])


def action_stop() -> None:
    vm = pick_vm(list_vms(), "VM para parar")
    if not vm:
        return
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    SKIP_POWEROFF_FLAG.write_text("1", encoding="utf-8")
    run_cmd(["reims-ctl", "stop", vm["name"]])


def action_create() -> None:
    rec_cpu, rec_ram, rec_os = recommended_defaults()
    gpu_name, gpu_kind = detect_gpu()
    header_box("CRIAR NOVA VM macOS")
    print(f"  GPU detectada: {c(C_CYAN, gpu_name)} ({gpu_kind})\n")
    print(f"  {c(C_WHITE, '1')}) macOS Sequoia (15)  {c(C_MINT, '[Estavel — ideal para iGPU Intel]')}")
    print(f"  {c(C_WHITE, '2')}) macOS Tahoe (26)    {c(C_AMBER, '[Novo — otimo em AMD/NVIDIA dedicada]')}\n")
    os_pick = ask("Versao [1=sequoia, 2=tahoe]", "1" if rec_os == "sequoia" else "2")
    macos = "tahoe" if os_pick in ("2", "tahoe") else "sequoia"
    default_name = "mac" if not (VMS_DIR / "mac").exists() else f"mac-{macos}"
    name = ask("Nome da VM", default_name)
    if not re.match(r"^[A-Za-z0-9_-]+$", name):
        print(c(C_CORAL, "  Nome invalido (use apenas letras, numeros, - e _)."))
        return
    threads = os.cpu_count() or 12
    _, total_ram = get_ram_gb()
    cpus = ask_int("Nucleos de CPU", rec_cpu, 1, max(1, threads))
    ram_gb = ask_int("Memoria RAM (GB)", rec_ram, 2, max(4, int(total_ram or 128)))
    disk_gb = ask_int("Tamanho do disco (GB)", 80, 32, 1000)
    cmd = ["reims-ctl", "create", name, "--macos", macos, "--cpus", str(cpus), "--memory", f"{ram_gb}G", "--disk-size", f"{disk_gb}G"]
    print(c(C_CYAN, f"\n  Executando: {' '.join(cmd)}\n"))
    run_cmd(cmd)


def action_edit() -> None:
    vm = pick_vm(list_vms(), "VM para editar")
    if not vm:
        return
    if vm["running"]:
        print(c(C_AMBER, "  Desligue a VM antes de editar CPU/RAM/resolucao."))
        return
    header_box(f"EDITAR VM: {vm['name']}")
    cpus = ask_int("CPUs", int(vm["cpus"] or 6), 1, 64)
    ram = ask_int("RAM (GB)", int(vm["mem_gb"] or 10), 2, 256)
    res = ask("Resolucao (ex: 1920x1080)", vm["res"])
    bl_in = ask("Sem bordas / fullscreen? (s/n)", "s" if vm["borderless"] else "n").lower()
    update_vm_toml(vm["name"], cpus, ram, res, bl_in in ("s", "sim", "y", "yes"))


def action_resize() -> None:
    vm = pick_vm(list_vms(), "VM para expandir disco")
    if not vm:
        return
    if vm["running"]:
        print(c(C_AMBER, "  Desligue a VM antes de expandir o disco."))
        return
    disk = VMS_DIR / vm["name"] / "disk.qcow2"
    if not disk.exists():
        print(c(C_CORAL, f"  Disco nao encontrado: {disk}"))
        return
    add_gb = ask_int("Quantos GB adicionar?", 20, 1, 500)
    res = run_cmd(["qemu-img", "resize", str(disk), f"+{add_gb}G"])
    if res.returncode == 0:
        print(c(C_MINT, f"  Disco expandido em +{add_gb}G! Expanda no Utilitario de Disco do macOS."))


def action_snapshots() -> None:
    vm = pick_vm(list_vms(), "VM para snapshots")
    if not vm:
        return
    if vm["running"]:
        print(c(C_AMBER, "  Desligue a VM antes de criar ou restaurar snapshots."))
        return
    disk = VMS_DIR / vm["name"] / "disk.qcow2"
    if not disk.exists():
        print(c(C_CORAL, f"  Disco nao encontrado: {disk}"))
        return
    header_box(f"SNAPSHOTS: {vm['name']}")
    run_cmd(["qemu-img", "snapshot", "-l", str(disk)])
    print(f"\n  {c(C_WHITE, '1')}) Criar snapshot   {c(C_WHITE, '2')}) Restaurar   {c(C_WHITE, '3')}) Excluir   {c(C_WHITE, '0')}) Voltar")
    op = ask("Escolha", "0")
    if op == "0":
        return
    tag = ask("Nome do snapshot")
    if not re.match(r"^[A-Za-z0-9_.-]+$", tag):
        print(c(C_CORAL, "  Nome invalido."))
        return
    cfg = VMS_DIR / vm["name"] / "vm.toml"
    cfg_bak = VMS_DIR / vm["name"] / f"vm.toml.snap-{tag}"
    if op == "1":
        if run_cmd(["qemu-img", "snapshot", "-c", tag, str(disk)]).returncode == 0 and cfg.exists():
            shutil.copy2(cfg, cfg_bak)
            print(c(C_MINT, f"  Snapshot '{tag}' criado!"))
    elif op == "2":
        if run_cmd(["qemu-img", "snapshot", "-a", tag, str(disk)]).returncode == 0 and cfg_bak.exists():
            shutil.copy2(cfg_bak, cfg)
            print(c(C_MINT, f"  Snapshot '{tag}' restaurado!"))
    elif op == "3":
        if run_cmd(["qemu-img", "snapshot", "-d", tag, str(disk)]).returncode == 0 and cfg_bak.exists():
            cfg_bak.unlink()
            print(c(C_AMBER, f"  Snapshot '{tag}' excluido."))


def action_eject() -> None:
    vm = pick_vm(list_vms(), "VM para ejetar instalador")
    if not vm:
        return
    run_cmd(["reims-ctl", "eject", vm["name"]])


def action_toggles() -> None:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    enable_script = SCRIPT_DIR / "enable-autostart.sh"
    auto_on = AUTOSTART_FLAG.exists()
    cli_on = AUTO_CLI_FLAG.exists()
    boot_vm = AUTOSTART_VM_FILE.read_text(encoding="utf-8").strip() if AUTOSTART_VM_FILE.exists() else "mac"
    header_box("BOOT AUTOMATICO & AUTO-CLI")
    print(f"  {c(C_WHITE, '1')}) Autoboot macOS: {c(C_MINT, 'ATIVO') if auto_on else c(C_DIM, 'desativado')}  (VM: {boot_vm})")
    print(f"  {c(C_WHITE, '2')}) Auto-CLI (reimsbox ao cancelar): {c(C_MINT, 'ATIVA') if cli_on else c(C_DIM, 'desativada')}")
    print(f"  {c(C_WHITE, '3')}) Trocar VM padrao no boot")
    print(f"  {c(C_WHITE, '0')}) Voltar")
    opt = ask("Escolha", "0")
    if opt == "1":
        run_cmd(["bash", str(enable_script), "--off" if auto_on else "--on", *([] if auto_on else ["--vm", boot_vm])])
    elif opt == "2":
        run_cmd(["bash", str(enable_script), "--cli-off" if cli_on else "--cli-on"])
    elif opt == "3":
        vm = pick_vm(list_vms(), "Nova VM padrao")
        if vm:
            AUTOSTART_VM_FILE.write_text(vm["name"], encoding="utf-8")
            print(c(C_MINT, f"  VM padrao no boot definida para '{vm['name']}'."))


def action_audio() -> None:
    header_box("AUDIO & EQUALIZADOR (PIPEWIRE)")
    print(f"  {c(C_WHITE, '1')}) Ajustar volume (%)       {c(C_WHITE, '2')}) Mudo / Ativar")
    print(f"  {c(C_WHITE, '3')}) Testar som (chime)       {c(C_WHITE, '4')}) Aplicar preset EQ")
    print(f"  {c(C_WHITE, '0')}) Voltar")
    opt = ask("Escolha", "0")
    if opt == "1":
        vol = ask_int("Volume (0-150%)", 100, 0, 150)
        run_cmd(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{vol}%"])
    elif opt == "2":
        run_cmd(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])
    elif opt == "3":
        player = shutil.which("paplay", path=ENV["PATH"]) or shutil.which("aplay", path=ENV["PATH"])
        if not player:
            print(c(C_CORAL, "  Instale pulseaudio-utils ou alsa-utils."))
            return
        sr, dur = 48000, 0.45
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(sr)
            frames = bytearray()
            for i in range(int(sr * dur)):
                t = i / sr
                freq = 523.25 if t < 0.14 else (659.25 if t < 0.28 else 783.99)
                env = min(1.0, (t % 0.14) / 0.012) * math.exp(-7.0 * (t % 0.14 if t < 0.28 else max(0.0, t - 0.28)))
                v = int(max(-1.0, min(1.0, math.sin(2.0 * math.pi * freq * t) * 0.28 * env)) * 32767)
                frames.extend(struct.pack("<hh", v, v))
            wf.writeframes(bytes(frames))
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tf.write(buf.getvalue()); tmp = tf.name
        try:
            run_cmd([player, tmp], timeout=6)
            print(c(C_MINT, "  Som de teste reproduzido!"))
        finally:
            Path(tmp).unlink(missing_ok=True)
    elif opt == "4":
        names = list(EQ_PRESETS.keys())
        for i, n in enumerate(names, 1):
            print(f"  {i}) {n}  {EQ_PRESETS[n]}")
        idx = ask_int("Preset", 2, 1, len(names)) - 1
        pname = names[idx]
        gains = EQ_PRESETS[pname]
        CFG_DIR.mkdir(parents=True, exist_ok=True)
        EQ_STATE_FILE.write_text(json.dumps({"enabled": pname != "flat", "gains": gains}, indent=2), encoding="utf-8")
        PIPEWIRE_EQ_CONF.parent.mkdir(parents=True, exist_ok=True)
        if pname == "flat":
            PIPEWIRE_EQ_CONF.unlink(missing_ok=True)
        else:
            PIPEWIRE_EQ_CONF.write_text(
                f"""context.modules = [
  {{
    name = libpipewire-module-filter-chain
    args = {{
      node.description = "ReimsBox Equalizer"
      media.name = "ReimsBox Equalizer"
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
      audio.channels = 2
      audio.position = [ FL FR ]
      capture.props = {{ node.name = "effect_input.reimsbox_eq" media.class = Audio/Sink }}
      playback.props = {{ node.name = "effect_output.reimsbox_eq" node.passive = true }}
    }}
  }}
]
""",
                encoding="utf-8",
            )
        run_cmd(["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"])
        print(c(C_MINT, f"  Preset '{pname}' aplicado!"))


def action_laptop() -> None:
    header_box("BATERIA & PERFIL TERMICO")
    prof_f = Path("/sys/firmware/acpi/platform_profile")
    ch_f = Path("/sys/firmware/acpi/platform_profile_choices")
    lim_files = sorted(Path("/sys/class/power_supply").glob("BAT*/charge_control_end_threshold"))
    if ch_f.exists():
        choices = ch_f.read_text(encoding="utf-8").strip().split()
        cur = prof_f.read_text(encoding="utf-8").strip() if prof_f.exists() else "?"
        print(f"  Perfil atual: {c(C_MINT, cur)}  |  Opcoes: {', '.join(choices)}")
    if lim_files:
        print(f"  Limite de carga atual: {lim_files[0].read_text(encoding='utf-8').strip()}%")
    print(f"\n  {c(C_WHITE, '1')}) Perfil termico   {c(C_WHITE, '2')}) Limite de carga (80/85/100)   {c(C_WHITE, '0')}) Voltar")
    opt = ask("Escolha", "0")
    if opt == "1" and ch_f.exists():
        choices = ch_f.read_text(encoding="utf-8").strip().split()
        for i, ch in enumerate(choices, 1):
            print(f"  {i}) {ch}")
        idx = ask_int("Perfil", 1, 1, len(choices)) - 1
        try:
            prof_f.write_text(choices[idx] + "\n", encoding="utf-8")
            print(c(C_MINT, f"  Perfil definido: {choices[idx]}"))
        except PermissionError:
            print(c(C_CORAL, "  Sem permissao. Rode ./scripts/enable-laptop-controls.sh"))
    elif opt == "2" and lim_files:
        lim = ask_int("Limite (50-100%)", 80, 50, 100)
        try:
            lim_files[0].write_text(f"{lim}\n", encoding="utf-8")
            print(c(C_MINT, f"  Limite definido: {lim}%"))
        except PermissionError:
            print(c(C_CORAL, "  Sem permissao. Rode ./scripts/enable-laptop-controls.sh"))


def action_doctor() -> None:
    header_box("DIAGNOSTICO DO HOST")
    print(c(C_WHITE, "== reims-ctl doctor =="))
    run_cmd(["reims-ctl", "doctor"])
    print(c(C_WHITE, "\n== Vulkan =="))
    run_cmd(["vulkaninfo", "--summary"])
    print(c(C_WHITE, "\n== Audio (aplay -l) =="))
    run_cmd(["aplay", "-l"])


def action_wifi() -> None:
    wifi = SCRIPT_DIR / "connect-wifi.sh"
    header_box("REDE & WI-FI")
    run_cmd(["bash", str(wifi)])
    ssid = ask("\nNome da rede (Enter para voltar)")
    if not ssid:
        return
    pwd = ask("Senha da rede")
    run_cmd(["bash", str(wifi), ssid, pwd])


def action_gpu_icd() -> None:
    icd_dir = Path("/usr/share/vulkan/icd.d")
    current = VK_ICD_FILE.read_text(encoding="utf-8").strip() if VK_ICD_FILE.exists() else "auto"
    icds = sorted(str(p) for p in icd_dir.glob("*.json")) if icd_dir.exists() else []
    header_box("GPU VULKAN (MULTI-GPU)")
    print(f"  Atual: {c(C_CYAN, current)}\n")
    print("  0) auto (padrao do sistema)")
    for i, path in enumerate(icds, 1):
        print(f"  {i}) {Path(path).name}")
    idx = ask_int("Escolha", 0, 0, len(icds))
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    if idx == 0:
        VK_ICD_FILE.write_text("auto\n", encoding="utf-8")
        print(c(C_MINT, "  GPU Vulkan definida para: auto"))
    else:
        VK_ICD_FILE.write_text(icds[idx - 1] + "\n", encoding="utf-8")
        print(c(C_MINT, f"  GPU Vulkan definida para: {icds[idx - 1]}"))


def action_power() -> None:
    header_box("ENERGIA DO HOST")
    print(f"  {c(C_WHITE, '1')}) Reiniciar host   {c(C_CORAL, '2')}) Desligar host   {c(C_WHITE, '0')}) Cancelar")
    opt = ask("Escolha", "0")
    if opt == "1":
        run_cmd(["systemctl", "reboot"])
    elif opt == "2":
        run_cmd(["systemctl", "poweroff"])


def draw_dashboard() -> None:
    clear()
    free_ram, total_ram = get_ram_gb()
    gpu_name, _ = detect_gpu()
    host_ip = get_host_ip()
    temp_s = get_temp_summary()
    has_bat, bat_s = get_battery_brief()
    vms = list_vms()
    auto_on = AUTOSTART_FLAG.exists()
    cli_on = AUTO_CLI_FLAG.exists()
    boot_vm = AUTOSTART_VM_FILE.read_text(encoding="utf-8").strip() if AUTOSTART_VM_FILE.exists() else "mac"

    print()
    for line in ASCII_LOGO:
        print(c(C_LIME, line))
    print(c(C_DIM, "  Debian 13 + KVM + reims-vgpu  |  Painel web: ") + c(C_CYAN, f"http://{host_ip}:8088"))
    print(rule())
    bat_part = f"  |  Bat: {bat_s}" if has_bat else ""
    print(f"  Host: {c(C_WHITE, platform.node())}  |  RAM: {free_ram}/{total_ram} GB livres  |  Temp: {temp_s}{bat_part}")
    print(f"  GPU:  {c(C_CYAN, gpu_name)}")
    print(f"  {get_health_badges()}")
    print(
        f"  Boot: Autoboot {c(C_MINT, f'ON ({boot_vm})') if auto_on else c(C_DIM, 'OFF')}"
        f"  |  Auto-CLI {c(C_MINT, 'ON') if cli_on else c(C_DIM, 'OFF')}"
        f"  |  VMs: {len(vms)}"
    )
    print(rule())

    if vms:
        for vm in vms:
            vname = f"{vm['name']:<11}"
            st = c(C_MINT, "RODANDO") if vm["running"] else c(C_DIM, "parada ")
            b_tag = c(C_AMBER, " [boot]") if vm["name"] == boot_vm else ""
            print(f"  • {c(C_WHITE, vname)} [{st}]  {vm['cpus'] or '?'}C  {vm['mem_gb'] or '?'}GB  {vm['res']}{b_tag}")
        print(rule())

    print(f"  {c(C_AMBER, 'MAQUINAS VIRTUAIS')}                  {c(C_AMBER, 'SISTEMA & HARDWARE')}")
    print(f"  {c(C_WHITE, '1')}) Iniciar VM                      {c(C_WHITE, '8')}) Autoboot & Auto-CLI")
    print(f"  {c(C_WHITE, '2')}) Parar VM                        {c(C_WHITE, '9')}) GPU Vulkan (multi-GPU)")
    print(f"  {c(C_WHITE, '3')}) Criar nova VM macOS             {c(C_WHITE, 'A')}) Audio & Equalizador")
    if has_bat:
        print(f"  {c(C_WHITE, '4')}) Editar VM (CPU/RAM/Res)         {c(C_WHITE, 'B')}) Bateria & Perfil termico")
    else:
        print(f"  {c(C_WHITE, '4')}) Editar VM (CPU/RAM/Res)         {c(C_WHITE, 'W')}) Rede & Wi-Fi")
    print(f"  {c(C_WHITE, '5')}) Expandir disco                  {c(C_WHITE, 'D')}) Diagnostico (doctor/Vulkan)")
    print(f"  {c(C_WHITE, '6')}) Snapshots (criar/restaurar)     {c(C_WHITE, 'U')}) Atualizar ReimsBox")
    print(f"  {c(C_WHITE, '7')}) Ejetar instalador               {c(C_WHITE, 'G')}) Painel visual (fullscreen)")
    if has_bat:
        print(f"  {c(C_WHITE, 'W')}) Rede & Wi-Fi                    {c(C_WHITE, 'P')}) Energia (reiniciar/desligar)")
        print(f"  {c(C_WHITE, '0')}) Sair para o bash")
    else:
        print(f"  {c(C_WHITE, 'P')}) Energia (reiniciar/desligar)    {c(C_WHITE, '0')}) Sair para o bash")
    print(rule())


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] in ("--cli-on", "--cli-off", "--clear-pin", "update", "panel", "repair"):
        CFG_DIR.mkdir(parents=True, exist_ok=True)
        if sys.argv[1] == "--cli-on":
            AUTO_CLI_FLAG.write_text("1", encoding="utf-8")
            print("Auto-CLI ativada.")
        elif sys.argv[1] == "--cli-off":
            AUTO_CLI_FLAG.unlink(missing_ok=True)
            print("Auto-CLI desativada.")
        elif sys.argv[1] == "--clear-pin":
            AUTH_FILE.unlink(missing_ok=True)
            print("PIN do painel web removido! Reinicie: sudo systemctl restart reims-panel")
        elif sys.argv[1] == "update":
            run_cmd(["bash", str(SCRIPT_DIR / "update.sh"), *sys.argv[2:]])
        elif sys.argv[1] == "panel":
            run_cmd(["bash", str(SCRIPT_DIR / "launch-panel.sh"), *sys.argv[2:]])
        elif sys.argv[1] == "repair":
            run_cmd(["bash", str(SCRIPT_DIR / "setup-all.sh"), "--repair", *sys.argv[2:]])
        return

    if not list_vms() and sys.stdin.isatty():
        clear()
        for line in ASCII_LOGO:
            print(c(C_LIME, line))
        gpu_name, gpu_kind = detect_gpu()
        rec_cpu, rec_ram, _ = recommended_defaults()
        header_box("BEM-VINDO AO REIMSBOX — PRIMEIRO USO")
        print(f"  GPU detectada: {c(C_CYAN, gpu_name)} ({gpu_kind})")
        print(f"  Sugestao inicial: {rec_cpu} CPUs / {rec_ram} GB RAM / 80 GB Disco")
        if ask("\nDeseja criar sua primeira VM macOS agora? (s/n)", "s").lower() in ("s", "sim", "y", "yes"):
            action_create()
            if list_vms() and ask("\nAtivar autoboot direto nessa VM ao ligar? (s/n)", "s").lower() in ("s", "sim", "y", "yes"):
                run_cmd(["bash", str(SCRIPT_DIR / "enable-autostart.sh"), "--on", "--vm", list_vms()[0]["name"]])
            pause()

    while True:
        draw_dashboard()
        choice = ask("Opcao", "").lower()
        if choice == "1":
            action_start(); pause()
        elif choice == "2":
            action_stop(); pause()
        elif choice == "3":
            action_create(); pause()
        elif choice == "4":
            action_edit(); pause()
        elif choice == "5":
            action_resize(); pause()
        elif choice == "6":
            action_snapshots(); pause()
        elif choice == "7":
            action_eject(); pause()
        elif choice == "8":
            action_toggles(); pause()
        elif choice == "9":
            action_gpu_icd(); pause()
        elif choice == "a":
            action_audio(); pause()
        elif choice == "b":
            action_laptop(); pause()
        elif choice == "w":
            action_wifi(); pause()
        elif choice == "d":
            action_doctor(); pause()
        elif choice == "u":
            with_reims = ask("Atualizar reims-ctl tambem? (s/n)", "n").lower() in ("s", "sim", "y", "yes")
            run_cmd(["bash", str(SCRIPT_DIR / "update.sh")] + (["--reims"] if with_reims else []))
            pause()
        elif choice == "g":
            run_cmd(["bash", str(SCRIPT_DIR / "launch-panel.sh")])
        elif choice == "p":
            action_power(); pause()
        elif choice in ("0", "q", "exit"):
            print(c(C_DIM, "\nSaindo para o bash. Digite 'reimsbox' a qualquer momento para voltar.\n"))
            break


if __name__ == "__main__":
    main()
