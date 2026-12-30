#!/usr/bin/env python3
"""Local HTTP backend for the ReimsBox Live Visual Installer (stdlib only)."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

INST_DIR = Path(__file__).resolve().parent
STATIC_DIR = INST_DIR / "static"
PROJECT_DIR = INST_DIR.parent.parent
if str(INST_DIR) not in sys.path:
    sys.path.insert(0, str(INST_DIR))

import disk_planner  # noqa: E402
import installer_exec  # noqa: E402

HOST = os.environ.get("REIMS_INSTALLER_BIND", "127.0.0.1")
PORT = int(os.environ.get("REIMS_INSTALLER_PORT", "8099"))
DRY_RUN = os.environ.get("REIMS_INSTALLER_DRY_RUN", "1" if not Path("/run/live/medium").exists() else "0") == "1"

PROG_LOCK = threading.Lock()
PROGRESS: dict[str, Any] = {
    "status": "idle",  # idle | running | done | failed
    "stage": "",
    "pct": 0,
    "error": "",
    "logs": [],
}

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}


def _quick(cmd: list[str], timeout: int = 8) -> tuple[int, str]:
    env = os.environ.copy()
    if cmd and cmd[0] == "nmcli":
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
    try:
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout, check=False)
        return r.returncode, (r.stdout or "").strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def _detect_ram_gb() -> float:
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("MemTotal:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return round(int(parts[1]) / (1024 * 1024), 1)
    return 8.0


def _detect_gpu() -> str:
    rc, out = _quick(["lspci"], timeout=4)
    if rc == 0:
        for line in out.splitlines():
            if any(k in line for k in ("VGA compatible controller", "Display controller")):
                return line.split(":", 2)[-1].strip()
    return "GPU não identificada"


def _check_internet() -> bool:
    try:
        socket.getaddrinfo("deb.debian.org", 80)
        return True
    except OSError:
        return False


def _detect_live_boot_disk() -> set[str]:
    rc, out = _quick(["findmnt", "-no", "SOURCE", "/run/live/medium"], timeout=3)
    if rc != 0 or not out:
        return set()
    src = out.strip()
    rc2, pk = _quick(["lsblk", "-no", "PKNAME", src], timeout=3)
    if rc2 == 0 and pk:
        return {f"/dev/{pk.splitlines()[0].strip()}"}
    return {src}


def scan_disks() -> list[dict[str, Any]]:
    if not shutil.which("lsblk"):
        return []
    rc, lsblk_out = _quick(
        ["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,LABEL,PARTLABEL,PARTTYPE,MOUNTPOINT,MODEL,TRAN,RM"],
        timeout=8,
    )
    if rc != 0 or not lsblk_out:
        return []
    parted_map: dict[str, str] = {}
    if shutil.which("parted"):
        try:
            devs = json.loads(lsblk_out).get("blockdevices", [])
            for d in devs:
                if d.get("type") == "disk" and d.get("path"):
                    _, p_out = _quick(["parted", "-sm", str(d["path"]), "unit", "B", "print", "free"], timeout=6)
                    if p_out:
                        parted_map[str(d["path"])] = p_out
        except ValueError:
            pass
    return disk_planner.parse_lsblk_disks(
        lsblk_out,
        parted_free_by_dev=parted_map,
        exclude_paths=_detect_live_boot_disk(),
    )


def get_system_info() -> dict[str, Any]:
    cpu_cnt = os.cpu_count() or 4
    ram_gb = _detect_ram_gb()
    gpu = _detect_gpu()
    is_uefi = Path("/sys/firmware/efi").is_dir()
    disks = scan_disks()
    max_root = max((d["size_gb"] for d in disks), default=80.0)
    return {
        "hostname": platform.node(),
        "cpu_count": cpu_cnt,
        "ram_gb": ram_gb,
        "gpu": gpu,
        "is_uefi": is_uefi,
        "online": _check_internet(),
        "offline_bundle": Path("/run/live/medium/reimsbox-offline").is_dir(),
        "dry_run": DRY_RUN,
        "gparted_available": bool(shutil.which("gparted")),
        "nmcli_available": bool(shutil.which("nmcli")),
        "recommendation": disk_planner.recommend_macos_vm(cpu_cnt, ram_gb, max_root, gpu),
    }


def _nmcli(args: list[str], timeout: int = 12) -> tuple[int, str, str]:
    nm_env = os.environ.copy()
    nm_env["LC_ALL"] = "C"
    nm_env["LANG"] = "C"
    try:
        r = subprocess.run(["nmcli", *args], env=nm_env, capture_output=True, text=True, timeout=timeout, check=False)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def _list_wifi_with_error() -> tuple[list[dict[str, Any]], str]:
    if not shutil.which("nmcli"):
        return [], "nmcli não encontrado nesta sessão."
    if shutil.which("rfkill"):
        _quick(["rfkill", "unblock", "wifi"], timeout=3)
    rc, out = _quick(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "yes"], timeout=15)
    err = ""
    if rc != 0 or not out:
        rc2, out2 = _quick(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "no"], timeout=8)
        if out2:
            rc, out = rc2, out2
        elif rc2 != 0:
            err = "Falha ao consultar redes Wi-Fi (verifique se a placa está ativa)."
    if rc != 0 and not out:
        return [], err or "Falha ao listar redes Wi-Fi."
    seen: set[str] = set()
    nets: list[dict[str, Any]] = []
    for line in out.splitlines():
        parts = re.split(r"(?<!\\):", line)
        if len(parts) < 4:
            continue
        ssid = parts[1].replace("\\:", ":").replace("\\\\", "\\").strip()
        if not ssid or ssid in seen:
            continue
        seen.add(ssid)
        sig = int(parts[2].strip()) if parts[2].strip().isdigit() else 0
        nets.append({"active": parts[0].strip() == "*", "ssid": ssid, "signal": sig, "sec": parts[3].strip()})
    nets.sort(key=lambda n: (0 if n["active"] else 1, -n["signal"]))
    return nets[:25], ("" if nets else (err or "Nenhuma rede Wi-Fi detectada."))


def _list_wifi() -> list[dict[str, Any]]:
    nets, _ = _list_wifi_with_error()
    return nets


def _append_progress(stage: str, pct: int, line: str) -> None:
    with PROG_LOCK:
        if stage:
            PROGRESS["stage"] = stage
        if pct >= 0:
            PROGRESS["pct"] = pct
        if line:
            PROGRESS["logs"].append(line)
            if len(PROGRESS["logs"]) > 200:
                PROGRESS["logs"] = PROGRESS["logs"][-200:]


class InstallerHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict[str, Any] | None:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError:
            return None
        if length < 0 or length > 65536:
            return None
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            return data if isinstance(data, dict) else None
        except (ValueError, UnicodeDecodeError):
            return None

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            fp = STATIC_DIR / "index.html"
        elif path.startswith("/static/"):
            fp = (STATIC_DIR / path.removeprefix("/static/")).resolve()
            if STATIC_DIR.resolve() not in fp.parents:
                self._send_json({"error": "Forbidden"}, HTTPStatus.FORBIDDEN)
                return
        elif path == "/api/system":
            self._send_json(get_system_info())
            return
        elif path == "/api/disks":
            self._send_json({"disks": scan_disks(), "is_uefi": Path("/sys/firmware/efi").is_dir()})
            return
        elif path == "/api/wifi":
            nets, wifi_err = _list_wifi_with_error()
            self._send_json({"networks": nets, "online": _check_internet(), "error": wifi_err})
            return
        elif path == "/api/progress":
            with PROG_LOCK:
                self._send_json(dict(PROGRESS))
            return
        else:
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return

        if not fp.is_file():
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return
        raw = fp.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", MIME.get(fp.suffix, "application/octet-stream"))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        body = self._read_json()
        if body is None:
            self._send_json({"error": "JSON inválido"}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/plan":
            disks = scan_disks()
            try:
                plan = disk_planner.build_install_plan(disks, body, is_uefi=Path("/sys/firmware/efi").is_dir())
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            public_plan = {k: v for k, v in plan.items() if k != "account_secret"}
            self._send_json(public_plan)
            return

        if path == "/api/install":
            with PROG_LOCK:
                if PROGRESS["status"] == "running":
                    self._send_json({"error": "Instalação já em andamento."}, HTTPStatus.CONFLICT)
                    return
            disks = scan_disks()
            try:
                plan = disk_planner.build_install_plan(disks, body, is_uefi=Path("/sys/firmware/efi").is_dir())
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            with PROG_LOCK:
                PROGRESS.update({"status": "running", "stage": "Iniciando", "pct": 2, "error": "", "logs": []})

            def worker() -> None:
                try:
                    installer_exec.execute_install_plan(
                        plan,
                        payload_dir=PROJECT_DIR,
                        progress_cb=_append_progress,
                        dry_run=DRY_RUN,
                    )
                    with PROG_LOCK:
                        PROGRESS["status"] = "done"
                        PROGRESS["pct"] = 100
                except Exception as exc:
                    _append_progress("Falhou", -1, f"ERRO: {exc}")
                    with PROG_LOCK:
                        PROGRESS["status"] = "failed"
                        PROGRESS["error"] = str(exc)

            threading.Thread(target=worker, daemon=True).start()
            self._send_json({"ok": True, "dry_run": DRY_RUN})
            return

        if path == "/api/wifi":
            ssid = str(body.get("ssid") or "").strip()
            password = str(body.get("password") or "")
            if not ssid or not shutil.which("nmcli"):
                self._send_json({"error": "Rede inválida ou nmcli indisponível."}, HTTPStatus.BAD_REQUEST)
                return
            args = ["dev", "wifi", "connect", ssid]
            if password:
                args += ["password", password]
            rc, out, err = _nmcli(args, timeout=25)
            msg = (out + (" " + err if err else "")).strip()
            if rc != 0 and password and any(k in msg.lower() for k in ("key-mgmt", "keymgmt", "missing", "faltando")):
                d_rc, d_out, _ = _nmcli(["-t", "-f", "DEVICE,TYPE", "dev"], timeout=6)
                wifi_if = ""
                if d_rc == 0:
                    for line in d_out.splitlines():
                        parts = re.split(r"(?<!\\):", line)
                        if len(parts) >= 2 and parts[1].strip() == "wifi":
                            wifi_if = parts[0].strip()
                            break
                if wifi_if:
                    _nmcli(["con", "delete", ssid], timeout=8)
                    arc, _, _ = _nmcli(["con", "add", "type", "wifi", "ifname", wifi_if, "con-name", ssid, "ssid", ssid, "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password], timeout=12)
                    if arc == 0:
                        rc, out, err = _nmcli(["con", "up", ssid], timeout=25)
                        msg = (out + (" " + err if err else "")).strip()
            if rc != 0:
                self._send_json({"error": msg or "Falha ao conectar Wi-Fi"}, HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "online": _check_internet()})
            return

        if path == "/api/open-gparted":
            if shutil.which("gparted"):
                try:
                    subprocess.Popen(["gparted"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError as exc:
                    self._send_json({"error": f"Falha ao abrir GParted: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
                self._send_json({"ok": True, "message": "GParted aberto. Após aplicar as mudanças, clique em 'Reescanear'."})
                return
            self._send_json({"error": "GParted não encontrado nesta sessão."}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/reboot":
            if DRY_RUN:
                self._send_json({"ok": True, "message": "Modo simulação: reinício ignorado."})
                return
            threading.Thread(target=lambda: (time.sleep(0.5), subprocess.run(["systemctl", "reboot"], check=False)), daemon=True).start()
            self._send_json({"ok": True, "message": "Reiniciando..."})
            return

        if path == "/api/poweroff":
            if DRY_RUN:
                self._send_json({"ok": True, "message": "Modo simulação: desligamento ignorado."})
                return
            threading.Thread(target=lambda: (time.sleep(0.5), subprocess.run(["systemctl", "poweroff"], check=False)), daemon=True).start()
            self._send_json({"ok": True, "message": "Desligando o computador..."})
            return

        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)


def main() -> None:
    srv = ThreadingHTTPServer((HOST, PORT), InstallerHandler)
    print(f"ReimsBox Visual Installer listening on http://{HOST}:{PORT} (dry_run={DRY_RUN})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
