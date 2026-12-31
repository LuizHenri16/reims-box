#!/usr/bin/env python3
"""NetworkManager Wi-Fi, VM Wireless/Bluetooth sharing & 1-click Port-Forwarding."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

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


def get_host_lan_ip(run_quick_fn: Callable[..., str]) -> str:
    out = run_quick_fn(["hostname", "-I"], timeout=3)
    for tok in out.split():
        if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", tok) and not tok.startswith("127."):
            return tok
    return "IP_DO_HOST"


def format_forward_spec(entry: dict[str, Any]) -> str | None:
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


def read_vm_forward_specs(vm: str, vms_dir: Path) -> list[str]:
    cfg_path = vms_dir / vm / "vm.toml"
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
                        s = format_forward_spec(item)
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
            s = format_forward_spec(d)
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


def get_vm_forwards_info(vm: str, vms_dir: Path, host_ip: str) -> dict[str, Any]:
    cur_specs = read_vm_forward_specs(vm, vms_dir)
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


def get_vm_wireless_info(
    vm: str,
    vms_dir: Path,
    path_env: str,
    run_quick_fn: Callable[..., str],
    which_fn: Callable[..., str | None] = shutil.which,
) -> dict[str, Any]:
    cfg_path = vms_dir / vm / "vm.toml"
    enabled = False
    if cfg_path.is_file():
        raw_cfg = cfg_path.read_text(encoding="utf-8", errors="replace")
        if tomllib is not None:
            try:
                parsed = tomllib.loads(raw_cfg)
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
    reims_bin = which_fn("reims-ctl", path=path_env)
    if reims_bin:
        bt_status = run_quick_fn([reims_bin, "bluetooth-sharing"], timeout=5)
        bt_installed, airdrop_status = parse_bt_sharing_status(bt_status)
    return {
        "vm": vm,
        "enabled": enabled,
        "bt_installed": bt_installed,
        "bt_sharing_status": bt_status,
        "airdrop_status": airdrop_status,
        "supported_macos": "macOS 15.7.9–15.8.5 e 26.6.1–26.7.5 (Wi-Fi/BT/AirDrop em x86-64)",
    }


def run_nmcli(nmcli: str, args: list[str], env: dict[str, str], timeout: int = 12) -> tuple[int, str, str]:
    nm_env = env.copy()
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


def get_wifi_info(
    rescan: bool,
    path_env: str,
    run_nmcli_fn: Callable[[str, list[str], int], tuple[int, str, str]],
    which_fn: Callable[..., str | None] = shutil.which,
) -> dict[str, Any]:
    nmcli = which_fn("nmcli", path=path_env)
    if not nmcli:
        return {"available": False, "error": "Instale network-manager (nmcli)", "active_ssid": "", "networks": []}

    d_rc, d_out, d_err = run_nmcli_fn(nmcli, ["-t", "-f", "DEVICE,TYPE,STATE", "dev"], 6)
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
            "error": "Wi-Fi não gerenciado pelo NetworkManager (em uso por /etc/network/interfaces). Rode: reimsbox repair (ou bash ~/reims-box/scripts/enable-wifi-nm.sh --yes)",
        }
    if wifi_devs and all("unavailable" in st.lower() or "indispon" in st.lower() or "não disponível" in st.lower() for _, st in wifi_devs):
        return {
            "available": True,
            "active_ssid": "",
            "networks": [],
            "error": "Wi-Fi indisponível no NetworkManager (provável conflito com wpa_supplicant do ifupdown ou rfkill). Rode: reimsbox repair (ou bash ~/reims-box/scripts/enable-wifi-nm.sh --yes)",
        }

    scan_err = ""
    raw = ""
    rc = 0
    if rescan:
        rc, raw, scan_err = run_nmcli_fn(
            nmcli,
            ["-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "yes"],
            15,
        )
        if rc != 0 or not raw:
            rc2, raw2, err2 = run_nmcli_fn(
                nmcli,
                ["-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "no"],
                8,
            )
            if raw2:
                raw = raw2
                rc = rc2
            elif err2 and not scan_err:
                scan_err = err2
    else:
        rc, raw, scan_err = run_nmcli_fn(
            nmcli,
            ["-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "no"],
            8,
        )
        if rc == 0 and not raw:
            rc, raw, scan_err = run_nmcli_fn(
                nmcli,
                ["-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "yes"],
                15,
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


def connect_wifi_network(
    ssid: str,
    password: str,
    path_env: str,
    run_nmcli_fn: Callable[[str, list[str], int], tuple[int, str, str]],
    which_fn: Callable[..., str | None] = shutil.which,
) -> tuple[bool, str]:
    nmcli = which_fn("nmcli", path=path_env)
    if not nmcli:
        return False, "nmcli não encontrado (network-manager)"

    args = ["dev", "wifi", "connect", ssid]
    if password:
        args += ["password", password]
    rc, out, err = run_nmcli_fn(nmcli, args, 25)
    msg = (out + (" " + err if err else "")).strip()
    if rc == 0:
        return True, f"Conectado em '{ssid}'!"

    low = msg.lower()
    if password and ("key-mgmt" in low or "keymgmt" in low or "missing" in low or "faltando" in low):
        wifi_if = ""
        d_rc, d_out, _ = run_nmcli_fn(nmcli, ["-t", "-f", "DEVICE,TYPE", "dev"], 6)
        if d_rc == 0:
            for line in d_out.splitlines():
                parts = re.split(r"(?<!\\):", line)
                if len(parts) >= 2 and parts[1].strip() == "wifi":
                    wifi_if = parts[0].strip()
                    break
        if wifi_if:
            run_nmcli_fn(nmcli, ["con", "delete", ssid], 8)
            add_rc, add_out, add_err = run_nmcli_fn(
                nmcli,
                [
                    "con", "add", "type", "wifi",
                    "ifname", wifi_if,
                    "con-name", ssid,
                    "ssid", ssid,
                    "wifi-sec.key-mgmt", "wpa-psk",
                    "wifi-sec.psk", password,
                ],
                12,
            )
            if add_rc == 0:
                up_rc, up_out, up_err = run_nmcli_fn(nmcli, ["con", "up", ssid], 25)
                if up_rc == 0:
                    return True, f"Conectado em '{ssid}'!"
                msg = (up_out + (" " + up_err if up_err else "")).strip() or msg
            else:
                msg = (add_out + (" " + add_err if add_err else "")).strip() or msg

    return False, msg or "Falha ao conectar no Wi-Fi"
