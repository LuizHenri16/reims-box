#!/usr/bin/env python3
"""ReimsBox CLI — menu interativo leve (100% Python stdlib) para gerenciar VMs macOS."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+ (Debian 13 traz Python 3.13)
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

HOME = Path.home()
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent
VMS_DIR = HOME / ".local" / "share" / "reims-ctl" / "vms"
CFG_DIR = HOME / ".config" / "reims-book"
STATE_DIR = HOME / ".local" / "state" / "reims-book"
AUTOSTART_FLAG = CFG_DIR / "autostart"
AUTOSTART_VM_FILE = CFG_DIR / "autostart-vm"
AUTO_CLI_FLAG = CFG_DIR / "auto-cli"
SKIP_POWEROFF_FLAG = STATE_DIR / "no-poweroff-once"

ENV = os.environ.copy()
ENV["PATH"] = f"{HOME / '.cargo' / 'bin'}:{ENV.get('PATH', '/usr/bin:/bin')}"

USE_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else text


def clear() -> None:
    if sys.stdout.isatty():
        print("\033[2J\033[H", end="")


def pause(msg: str = "Pressione Enter para continuar...") -> None:
    try:
        input(f"\n{c('90', msg)}")
    except (EOFError, KeyboardInterrupt):
        print()


def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        val = input(f"{prompt}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        return default
    return val or default


def run_cmd(cmd: list[str], capture: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        env=ENV,
        text=True,
        capture_output=capture,
        check=False,
    )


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


def detect_gpu() -> tuple[str, str]:
    """Retorna (nome, tipo: 'nvidia'|'amd'|'intel'|'unknown')."""
    out = run_cmd(["vulkaninfo", "--summary"], capture=True).stdout
    for line in out.splitlines():
        if "deviceName" in line and "llvmpipe" not in line.lower():
            name = line.split("=", 1)[-1].strip()
            low = name.lower()
            if "nvidia" in low or "geforce" in low or "rtx" in low or "gtx" in low:
                return name, "nvidia"
            if "amd" in low or "radeon" in low:
                return name, "amd"
            if "intel" in low or "iris" in low or "uhd" in low or "arc" in low:
                return name, "intel"
            return name, "unknown"
    pci = run_cmd(["lspci"], capture=True).stdout
    for line in pci.splitlines():
        if any(k in line for k in ("VGA compatible controller", "Display controller")):
            name = line.split(":", 2)[-1].strip()
            low = name.lower()
            kind = "nvidia" if "nvidia" in low else ("amd" if "amd" in low or "ati" in low else ("intel" if "intel" in low else "unknown"))
            return name, kind
    return "GPU nao detectada", "unknown"


def recommended_defaults() -> tuple[int, int, str]:
    threads = os.cpu_count() or 4
    _, total_ram = get_ram_gb()
    _, gpu_kind = detect_gpu()
    rec_cpu = max(2, min(threads - 2 if threads > 4 else threads, max(4, threads // 2)))
    rec_ram = max(4, min(int(total_ram * 0.65), max(4, int(total_ram) - 3))) if total_ram >= 6 else 4
    rec_os = "sequoia" if gpu_kind == "intel" else "sequoia"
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
    list_txt = run_cmd(["reims-ctl", "list"], capture=True).stdout.lower().splitlines()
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
        print(c("33", "Nenhuma VM encontrada ainda."))
        return None
    if len(vms) == 1:
        return vms[0]
    print()
    for idx, vm in enumerate(vms, 1):
        st = c("32", "RODANDO") if vm["running"] else c("90", "parada")
        print(f"  {idx}) {vm['name']} [{st}] — {vm['cpus']}C / {vm['mem_gb']}GB / {vm['res']}")
    choice = ask(prompt, "1")
    try:
        i = int(choice) - 1
        if 0 <= i < len(vms):
            return vms[i]
    except ValueError:
        pass
    print(c("31", "Opcao invalida."))
    return None


def update_vm_toml(vm_name: str, cpus: int, ram_gb: int, res: str, borderless: bool) -> bool:
    cfg = VMS_DIR / vm_name / "vm.toml"
    if not cfg.exists():
        print(c("31", f"Arquivo nao encontrado: {cfg}"))
        return False
    raw = cfg.read_text(encoding="utf-8")
    upd = raw
    upd = re.sub(r"^(\s*(?:cpus|vcpus|cores)\s*=\s*)\d+", rf"\g<1>{cpus}", upd, count=1, flags=re.MULTILINE)
    if re.search(r"^\s*(?:memory_mib|ram_mib|memory_mb)\s*=", upd, flags=re.MULTILINE):
        upd = re.sub(
            r"^(\s*(?:memory_mib|ram_mib|memory_mb)\s*=\s*)\d+",
            rf"\g<1>{ram_gb * 1024}",
            upd,
            count=1,
            flags=re.MULTILINE,
        )
    elif re.search(r'^\s*(?:memory|ram)\s*=\s*"', upd, flags=re.MULTILINE):
        upd = re.sub(
            r'^(\s*(?:memory|ram)\s*=\s*)"[^"]*"',
            rf'\g<1>"{ram_gb}G"',
            upd,
            count=1,
            flags=re.MULTILINE,
        )
    if re.match(r"^\d{3,5}x\d{3,5}$", res):
        upd = re.sub(
            r'^(\s*resolution\s*=\s*)"[^"]*"',
            rf'\g<1>"{res}"',
            upd,
            count=1,
            flags=re.MULTILINE,
        )
    bl = "true" if borderless else "false"
    upd = re.sub(
        r"^(\s*borderless\s*=\s*)(?:true|false)",
        rf"\g<1>{bl}",
        upd,
        count=1,
        flags=re.MULTILINE,
    )
    shutil.copy2(cfg, cfg.with_suffix(".toml.bak"))
    cfg.write_text(upd, encoding="utf-8")
    print(c("32", f"Configuracao de '{vm_name}' salva (backup em vm.toml.bak)."))
    return True


def action_start() -> None:
    vm = pick_vm(list_vms(), "VM para iniciar")
    if not vm:
        return
    launch = SCRIPT_DIR / "launch-vm.sh"
    print(c("36", f"Iniciando '{vm['name']}'..."))
    run_cmd(["bash", str(launch), vm["name"]])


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
    print(c("1;37", "\n== Criar nova VM macOS =="))
    print(f"GPU: {gpu_name} ({gpu_kind})")
    print("  1) macOS Sequoia (15) — mais leve e estavel (otimo para iGPU Intel)")
    print("  2) macOS Tahoe (26)   — mais recente (melhor em GPU dedicada AMD/NVIDIA)")
    os_pick = ask("Versao [1=sequoia, 2=tahoe]", "1" if rec_os == "sequoia" else "2")
    macos = "tahoe" if os_pick in ("2", "tahoe") else "sequoia"
    name = ask("Nome da VM", "mac" if not (VMS_DIR / "mac").exists() else f"mac-{macos}")
    if not re.match(r"^[A-Za-z0-9_-]+$", name):
        print(c("31", "Nome invalido (use apenas letras, numeros, - e _)."))
        return
    cpus = int(ask("Nucleos de CPU", str(rec_cpu)))
    ram_gb = int(ask("RAM (GB)", str(rec_ram)))
    disk_gb = int(ask("Disco (GB)", "80"))
    cmd = [
        "reims-ctl",
        "create",
        name,
        "--macos",
        macos,
        "--cpus",
        str(cpus),
        "--memory",
        f"{ram_gb}G",
        "--disk-size",
        f"{disk_gb}G",
    ]
    print(c("36", f"\nExecutando: {' '.join(cmd)}"))
    run_cmd(cmd)


def action_edit() -> None:
    vm = pick_vm(list_vms(), "VM para editar")
    if not vm:
        return
    if vm["running"]:
        print(c("33", "Desligue a VM antes de editar CPU/RAM/resolucao."))
        return
    cpus = int(ask("CPUs", str(vm["cpus"] or 6)))
    ram = int(ask("RAM (GB)", str(vm["mem_gb"] or 10)))
    res = ask("Resolucao (ex: 1920x1080)", vm["res"])
    bl_in = ask("Sem bordas / fullscreen? (s/n)", "s" if vm["borderless"] else "n").lower()
    update_vm_toml(vm["name"], cpus, ram, res, bl_in in ("s", "sim", "y", "yes"))


def action_resize() -> None:
    vm = pick_vm(list_vms(), "VM para expandir disco")
    if not vm:
        return
    if vm["running"]:
        print(c("33", "Desligue a VM antes de expandir o disco."))
        return
    disk = VMS_DIR / vm["name"] / "disk.qcow2"
    if not disk.exists():
        print(c("31", f"Disco nao encontrado: {disk}"))
        return
    add_gb = ask("Quantos GB adicionar? (ex: 20)", "20")
    if not add_gb.isdigit() or int(add_gb) < 1:
        print(c("31", "Valor invalido."))
        return
    res = run_cmd(["qemu-img", "resize", str(disk), f"+{add_gb}G"])
    if res.returncode == 0:
        print(c("32", f"Disco expandido em +{add_gb}G! Expanda o volume no Utilitario de Disco do macOS."))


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

    print(c("1;37", "\n== Boot automatico =="))
    print(f"  1) Autoboot para macOS: {c('32', 'ATIVO') if auto_on else c('90', 'desativado')} (VM: {boot_vm})")
    print(f"  2) Abrir esta CLI ao cancelar autoboot: {c('32', 'ATIVO') if cli_on else c('90', 'desativado')}")
    print("  3) Trocar VM padrao do autoboot")
    print("  0) Voltar")
    opt = ask("Escolha", "0")
    if opt == "1":
        if auto_on:
            run_cmd(["bash", str(enable_script), "--off"])
        else:
            run_cmd(["bash", str(enable_script), "--on", "--vm", boot_vm])
    elif opt == "2":
        if cli_on:
            AUTO_CLI_FLAG.unlink()
            print(c("33", "Auto-CLI desativada (ao cancelar o boot, cai direto no bash)."))
        else:
            AUTO_CLI_FLAG.write_text("1", encoding="utf-8")
            print(c("32", "Auto-CLI ativada!"))
    elif opt == "3":
        vm = pick_vm(list_vms(), "Nova VM padrao no boot")
        if vm:
            AUTOSTART_VM_FILE.write_text(vm["name"], encoding="utf-8")
            print(c("32", f"VM padrao no boot definida para '{vm['name']}'."))


def action_doctor() -> None:
    print(c("1;37", "\n== reims-ctl doctor =="))
    run_cmd(["reims-ctl", "doctor"])
    print(c("1;37", "\n== Vulkan =="))
    run_cmd(["vulkaninfo", "--summary"])
    print(c("1;37", "\n== Audio (aplay -l) =="))
    run_cmd(["aplay", "-l"])


def action_wifi() -> None:
    wifi = SCRIPT_DIR / "connect-wifi.sh"
    run_cmd(["bash", str(wifi)])
    ssid = ask("\nNome da rede (ou Enter para voltar)")
    if not ssid:
        return
    pwd = ask("Senha da rede")
    run_cmd(["bash", str(wifi), ssid, pwd])


def action_gpu_icd() -> None:
    icd_file = CFG_DIR / "vulkan-icd"
    icd_dir = Path("/usr/share/vulkan/icd.d")
    current = icd_file.read_text(encoding="utf-8").strip() if icd_file.exists() else "auto"
    icds = sorted(str(p) for p in icd_dir.glob("*.json")) if icd_dir.exists() else []
    print(c("1;37", "\n== Selecionar GPU Vulkan (multi-GPU) =="))
    print(f"Atual: {current}")
    print("  0) auto (deixar o sistema escolher)")
    for i, path in enumerate(icds, 1):
        print(f"  {i}) {Path(path).name}")
    val = ask("Escolha", "0")
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    if val == "0":
        icd_file.write_text("auto\n", encoding="utf-8")
        print(c("32", "GPU Vulkan definida para: auto"))
        return
    try:
        idx = int(val) - 1
        if 0 <= idx < len(icds):
            icd_file.write_text(icds[idx] + "\n", encoding="utf-8")
            print(c("32", f"GPU Vulkan definida para: {icds[idx]}"))
            return
    except ValueError:
        pass
    print(c("31", "Opcao invalida."))


def action_power() -> None:
    print("\n  1) Reiniciar host\n  2) Desligar host\n  0) Cancelar")
    opt = ask("Escolha", "0")
    if opt == "1":
        run_cmd(["systemctl", "reboot"])
    elif opt == "2":
        run_cmd(["systemctl", "poweroff"])


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] in ("--cli-on", "--cli-off", "--clear-pin", "update"):
        CFG_DIR.mkdir(parents=True, exist_ok=True)
        if sys.argv[1] == "--cli-on":
            AUTO_CLI_FLAG.write_text("1", encoding="utf-8")
            print("Auto-CLI ativada.")
        elif sys.argv[1] == "--cli-off":
            if AUTO_CLI_FLAG.exists():
                AUTO_CLI_FLAG.unlink()
            print("Auto-CLI desativada.")
        elif sys.argv[1] == "--clear-pin":
            auth_file = CFG_DIR / "panel-auth.json"
            if auth_file.exists():
                auth_file.unlink()
            print("PIN do painel web removido! Reinicie o painel: sudo systemctl restart reims-panel")
        elif sys.argv[1] == "update":
            upd = SCRIPT_DIR / "update.sh"
            extra = sys.argv[2:]
            run_cmd(["bash", str(upd), *extra])
        return

    if not list_vms() and sys.stdin.isatty():
        clear()
        gpu_name, gpu_kind = detect_gpu()
        rec_cpu, rec_ram, _ = recommended_defaults()
        print(c("1;33", "╔══════════════════════════════════════════════════════════╗"))
        print(c("1;33", "║") + c("1;37", "         BEM-VINDO AO REIMSBOX  —  PRIMEIRO USO           ") + c("1;33", "║"))
        print(c("1;33", "╚══════════════════════════════════════════════════════════╝"))
        print(f"\n GPU detectada: {c('36', gpu_name)} ({gpu_kind})")
        print(f" Sugestao automatica: {rec_cpu} CPUs / {rec_ram} GB RAM / 80 GB Disco")
        if ask("\nDeseja criar sua primeira VM macOS agora? (s/n)", "s").lower() in ("s", "sim", "y", "yes"):
            action_create()
            if list_vms() and ask("\nAtivar autoboot direto nessa VM ao ligar? (s/n)", "s").lower() in ("s", "sim", "y", "yes"):
                vm0 = list_vms()[0]["name"]
                run_cmd(["bash", str(SCRIPT_DIR / "enable-autostart.sh"), "--on", "--vm", vm0])
            pause()

    while True:
        clear()
        free_ram, total_ram = get_ram_gb()
        gpu_name, _ = detect_gpu()
        vms = list_vms()
        auto_on = AUTOSTART_FLAG.exists()
        cli_on = AUTO_CLI_FLAG.exists()
        boot_vm = AUTOSTART_VM_FILE.read_text(encoding="utf-8").strip() if AUTOSTART_VM_FILE.exists() else "mac"

        print(c("1;33", "╔══════════════════════════════════════════════════════════╗"))
        print(c("1;33", "║") + c("1;37", "              REIMSBOX  —  Painel CLI macOS VM            ") + c("1;33", "║"))
        print(c("1;33", "╚══════════════════════════════════════════════════════════╝"))
        print(f" Host: {c('37', platform.node())}  |  Kernel: {c('37', platform.release().split('-')[0])}  |  RAM: {free_ram}/{total_ram} GB livres")
        print(f" GPU:  {c('36', gpu_name)}")
        print(
            f" Boot: Autoboot {'ON (' + boot_vm + ')' if auto_on else 'OFF'}"
            f"  |  Auto-CLI {'ON' if cli_on else 'OFF'}  |  VMs: {len(vms)}"
        )
        print(c("90", "────────────────────────────────────────────────────────────"))
        if vms:
            for vm in vms:
                st = c("32", "RODANDO") if vm["running"] else c("90", "parada ")
                print(f"  • {vm['name']:<12} [{st}]  {vm['cpus'] or '?'}C  {vm['mem_gb'] or '?'}GB  {vm['res']}")
            print(c("90", "────────────────────────────────────────────────────────────"))

        print("  1) Iniciar VM              6) Ejetar instalador")
        print("  2) Parar VM                7) Autoboot & Auto-CLI")
        print("  3) Criar nova VM macOS     8) Diagnostico (doctor/Vulkan/audio)")
        print("  4) Editar VM (CPU/RAM/Res) 9) Wi-Fi")
        print("  5) Expandir disco          G) GPU Vulkan (multi-GPU)")
        print("  U) Atualizar ReimsBox      P) Energia (reiniciar / desligar)")
        print("  0) Sair para o terminal")
        print()

        choice = ask("Opcao", "").lower()
        if choice == "1":
            action_start()
            pause()
        elif choice == "2":
            action_stop()
            pause()
        elif choice == "3":
            action_create()
            pause()
        elif choice == "4":
            action_edit()
            pause()
        elif choice == "5":
            action_resize()
            pause()
        elif choice == "6":
            action_eject()
            pause()
        elif choice == "7":
            action_toggles()
            pause()
        elif choice == "8":
            action_doctor()
            pause()
        elif choice == "9":
            action_wifi()
            pause()
        elif choice == "g":
            action_gpu_icd()
            pause()
        elif choice == "u":
            upd = SCRIPT_DIR / "update.sh"
            with_reims = ask("Atualizar reims-ctl tambem? (s/n)", "n").lower() in ("s", "sim", "y", "yes")
            cmd = ["bash", str(upd)] + (["--reims"] if with_reims else [])
            run_cmd(cmd)
            pause()
        elif choice == "p":
            action_power()
            pause()
        elif choice in ("0", "q", "exit"):
            print("Saindo para o terminal bash. Digite 'reimsbox' a qualquer momento para voltar.")
            break


if __name__ == "__main__":
    main()
