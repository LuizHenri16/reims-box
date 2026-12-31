#!/usr/bin/env python3
"""HTTPS (TLS 8443), user/pass + PIN auth, rate limiting & session management."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

DEFAULT_HTTPS_PORT = 8443
PBKDF2_ITERATIONS = 150_000


def is_local_or_vm_ip(ip_str: str) -> bool:
    """Return True for loopback or QEMU slirp user-mode NAT (10.0.2.x)."""
    raw = (ip_str or "").strip()
    if raw.startswith("::ffff:"):
        raw = raw[7:]
    if raw in ("127.0.0.1", "::1", "localhost"):
        return True
    try:
        addr = ipaddress.ip_address(raw)
        if addr.is_loopback:
            return True
        if isinstance(addr, ipaddress.IPv4Address) and addr in ipaddress.ip_network("10.0.2.0/24"):
            return True
    except ValueError:
        return False
    return False


def hash_secret(secret: str, salt_hex: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    return hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), bytes.fromhex(salt_hex), iterations).hex()


class AuthStore:
    """Backwards-compatible PIN + Username/Password store with active session metadata."""

    def __init__(self, auth_file: Path) -> None:
        self.auth_file = auth_file
        self._lock = threading.Lock()
        self._sessions: dict[str, dict[str, Any]] = {}

    def _load(self) -> dict[str, Any] | None:
        if not self.auth_file.exists():
            return None
        try:
            data = json.loads(self.auth_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def is_enabled(self) -> bool:
        return self.auth_file.exists()

    def info(self) -> dict[str, Any]:
        data = self._load()
        with self._lock:
            n_sess = len(self._sessions)
        if not data:
            return {
                "enabled": False,
                "mode": "none",
                "username": "",
                "active_sessions": n_sess,
            }
        username = str(data.get("username", "")).strip()
        mode = str(data.get("mode") or ("password" if username else "pin"))
        return {
            "enabled": True,
            "mode": mode,
            "username": username,
            "active_sessions": n_sess,
        }

    def verify(self, secret: str, username: str = "") -> bool:
        data = self._load()
        if not data:
            return True
        expected_hash = str(data.get("hash", ""))
        salt = str(data.get("salt", ""))
        iters = int(data.get("iterations", 100_000))
        expected_user = str(data.get("username", "")).strip()
        if expected_user and not hmac.compare_digest(username.strip(), expected_user):
            return False
        if not salt or not expected_hash:
            return False
        try:
            actual = hash_secret(secret, salt, iterations=iters)
        except ValueError:
            return False
        return hmac.compare_digest(actual, expected_hash)

    def set_credentials(self, secret: str, username: str = "") -> None:
        self.auth_file.parent.mkdir(parents=True, exist_ok=True)
        clean_secret = (secret or "").strip()
        clean_user = (username or "").strip()
        if not clean_secret:
            if self.auth_file.exists():
                self.auth_file.unlink()
            with self._lock:
                self._sessions.clear()
            return
        salt = secrets.token_hex(16)
        payload = {
            "mode": "password" if clean_user else "pin",
            "username": clean_user,
            "salt": salt,
            "iterations": PBKDF2_ITERATIONS,
            "hash": hash_secret(clean_secret, salt, iterations=PBKDF2_ITERATIONS),
        }
        self.auth_file.write_text(json.dumps(payload), encoding="utf-8")
        try:
            os.chmod(self.auth_file, 0o600)
        except OSError:
            pass
        # Rotate existing sessions when password/PIN changes
        with self._lock:
            self._sessions.clear()

    def create_session(self, username: str = "", client_ip: str = "") -> str:
        sid = secrets.token_urlsafe(28)
        with self._lock:
            self._sessions[sid] = {
                "user": username or "",
                "ip": client_ip,
                "created_at": time.time(),
            }
        return sid

    def is_valid_session(self, sid: str) -> bool:
        if not self.is_enabled():
            return True
        if not sid:
            return False
        with self._lock:
            return sid in self._sessions

    def revoke_session(self, sid: str) -> None:
        if not sid:
            return
        with self._lock:
            self._sessions.pop(sid, None)

    def revoke_all(self, keep_sid: str = "") -> int:
        with self._lock:
            before = len(self._sessions)
            if keep_sid and keep_sid in self._sessions:
                kept = self._sessions[keep_sid]
                self._sessions = {keep_sid: kept}
            else:
                self._sessions.clear()
            return before - len(self._sessions)


class LoginRateLimiter:
    """Sliding-window brute-force protection per client IP."""

    def __init__(self, max_attempts: int = 5, window_sec: float = 300.0, base_lock_sec: float = 30.0) -> None:
        self.max_attempts = max_attempts
        self.window_sec = window_sec
        self.base_lock_sec = base_lock_sec
        self._lock = threading.Lock()
        self._fails: dict[str, list[float]] = {}
        self._locked_until: dict[str, float] = {}
        self._strikes: dict[str, int] = {}

    def check_blocked(self, ip: str, now: float | None = None) -> int:
        ts = time.time() if now is None else now
        with self._lock:
            until = self._locked_until.get(ip, 0.0)
            if until > ts:
                return int(round(until - ts))
            return 0

    def record_failure(self, ip: str, now: float | None = None) -> int:
        ts = time.time() if now is None else now
        with self._lock:
            hist = [t for t in self._fails.get(ip, []) if (ts - t) <= self.window_sec]
            hist.append(ts)
            self._fails[ip] = hist
            if len(hist) >= self.max_attempts:
                strike = self._strikes.get(ip, 0) + 1
                self._strikes[ip] = strike
                lock_dur = min(300.0, self.base_lock_sec * (2 ** (strike - 1)))
                self._locked_until[ip] = ts + lock_dur
                self._fails[ip] = []
                return int(round(lock_dur))
            return 0

    def reset(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)
            self._locked_until.pop(ip, None)
            self._strikes.pop(ip, None)


def load_security_cfg(cfg_file: Path) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "https_enabled": False,
        "https_port": DEFAULT_HTTPS_PORT,
        "http_local_only": True,
        "require_lan_auth": True,
    }
    if not cfg_file.exists():
        return defaults
    try:
        raw = json.loads(cfg_file.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            port = int(raw.get("https_port", DEFAULT_HTTPS_PORT))
            if not (1024 <= port <= 65535):
                port = DEFAULT_HTTPS_PORT
            return {
                "https_enabled": bool(raw.get("https_enabled", False)),
                "https_port": port,
                "http_local_only": bool(raw.get("http_local_only", True)),
                "require_lan_auth": bool(raw.get("require_lan_auth", True)),
            }
    except (OSError, ValueError, TypeError):
        pass
    return defaults


def is_request_authorized(
    auth_store: AuthStore,
    sid: str,
    client_ip: str,
    require_lan_auth: bool = True,
) -> tuple[bool, bool]:
    """Return (authorized, setup_required).

    - When auth is enabled: valid session cookie is required for everyone.
    - When auth is not yet configured:
      - loopback / QEMU VM NAT (10.0.2.x) is allowed (keeps local kiosk & macOS menubar apps working).
      - external LAN IPs are blocked with setup_required=True when require_lan_auth is True.
    """
    if auth_store.is_enabled():
        return auth_store.is_valid_session(sid), False
    if is_local_or_vm_ip(client_ip) or not require_lan_auth:
        return True, False
    return False, True


def save_security_cfg(cfg_file: Path, cfg: dict[str, Any]) -> None:
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def _detect_san_entries(lan_ip: str = "", hostname: str = "") -> list[str]:
    host = (hostname or socket.gethostname()).split(".")[0].strip()
    entries = ["DNS:localhost", "IP:127.0.0.1", "IP:10.0.2.2"]
    if host:
        entries.append(f"DNS:{host}")
        entries.append(f"DNS:{host}.local")
    if lan_ip and lan_ip != "127.0.0.1":
        try:
            ipaddress.ip_address(lan_ip)
            entries.append(f"IP:{lan_ip}")
        except ValueError:
            pass
    # Deduplicate keeping order
    seen: set[str] = set()
    uniq: list[str] = []
    for e in entries:
        if e not in seen:
            seen.add(e)
            uniq.append(e)
    return uniq


def ensure_self_signed_cert(
    tls_dir: Path,
    lan_ip: str = "",
    hostname: str = "",
    force: bool = False,
) -> tuple[Path, Path]:
    cert_path = tls_dir / "panel.crt"
    key_path = tls_dir / "panel.key"
    if cert_path.is_file() and key_path.is_file() and not force:
        return cert_path, key_path
    openssl_bin = shutil.which("openssl")
    if not openssl_bin:
        raise RuntimeError("Instale 'openssl' para gerar o certificado TLS do painel.")
    tls_dir.mkdir(parents=True, exist_ok=True)
    sans = ",".join(_detect_san_entries(lan_ip=lan_ip, hostname=hostname))
    cn = (hostname or socket.gethostname()).split(".")[0] or "reimsbox"
    cmd = [
        openssl_bin,
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-sha256",
        "-days",
        "825",
        "-subj",
        f"/CN={cn}.local/O=ReimsBox",
        "-addext",
        f"subjectAltName={sans}",
        "-keyout",
        str(key_path),
        "-out",
        str(cert_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"Falha ao gerar certificado TLS: {(res.stderr or res.stdout).strip()}")
    try:
        os.chmod(key_path, 0o600)
        os.chmod(cert_path, 0o644)
    except OSError:
        pass
    return cert_path, key_path


def build_ssl_context(cert_path: Path, key_path: Path) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    return ctx


class HttpsListenerController:
    """Starts/stops the dedicated HTTPS server thread live without panel downtime."""

    def __init__(self, bind: str, handler_cls: type[Any], server_cls: type[Any]) -> None:
        self.bind = bind
        self.handler_cls = handler_cls
        self.server_cls = server_cls
        self._lock = threading.Lock()
        self._server: Any = None
        self._thread: threading.Thread | None = None
        self._port: int = DEFAULT_HTTPS_PORT
        self._last_error: str = ""

    def is_running(self) -> bool:
        with self._lock:
            return self._server is not None and self._thread is not None and self._thread.is_alive()

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._server is not None and self._thread is not None and self._thread.is_alive()
            return {"running": running, "port": self._port, "error": self._last_error}

    def start(self, port: int, cert_path: Path, key_path: Path) -> tuple[bool, str]:
        self.stop()
        try:
            ctx = build_ssl_context(cert_path, key_path)
            srv = self.server_cls((self.bind, port), self.handler_cls)
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
            srv.is_https = True
        except OSError as exc:
            msg = f"Falha ao abrir HTTPS na porta {port}: {exc}"
            with self._lock:
                self._last_error = msg
            return False, msg
        except ssl.SSLError as exc:
            msg = f"Erro TLS no certificado: {exc}"
            with self._lock:
                self._last_error = msg
            return False, msg

        t = threading.Thread(target=srv.serve_forever, name=f"reimsbox-https-{port}", daemon=True)
        with self._lock:
            self._server = srv
            self._thread = t
            self._port = port
            self._last_error = ""
        t.start()
        return True, f"HTTPS ativo na porta {port}"

    def stop(self) -> None:
        with self._lock:
            srv = self._server
            t = self._thread
            self._server = None
            self._thread = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
