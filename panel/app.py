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
import tempfile
import threading
import time
import wave
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

try:
    import tomllib  # Python 3.11+ (Debian 13 traz Python 3.13)
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

HOME = Path.home()
STATE_DIR = HOME / ".local" / "state" / "reims-book"
STATE_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = STATE_DIR / "last-task.log"
VMS_DIR = HOME / ".local" / "share" / "reims-ctl" / "vms"
CFG_DIR = HOME / ".config" / "reims-book"
AUTOSTART_FLAG = CFG_DIR / "autostart"
AUTOSTART_VM_FILE = CFG_DIR / "autostart-vm"
AUTO_CLI_FLAG = CFG_DIR / "auto-cli"
BOOT_MODE_FILE = CFG_DIR / "boot-mode"
EQ_STATE_FILE = CFG_DIR / "audio-eq.json"
EQ_CUSTOM_PRESETS_FILE = CFG_DIR / "audio-eq-presets.json"
MIC_STATE_FILE = CFG_DIR / "audio-mic.json"
AUTH_FILE = CFG_DIR / "panel-auth.json"
VK_ICD_FILE = CFG_DIR / "vulkan-icd"
PIPEWIRE_EQ_CONF = HOME / ".config" / "pipewire" / "pipewire.conf.d" / "99-reimsbox-eq.conf"
PIPEWIRE_MIC_CONF = HOME / ".config" / "pipewire" / "pipewire.conf.d" / "98-reimsbox-mic.conf"
PIPEWIRE_LATENCY_CONF = HOME / ".config" / "pipewire" / "pipewire.conf.d" / "10-reimsbox-lowlatency.conf"
HIST_LOCK = threading.Lock()
METRICS_HISTORY: dict[str, list[int]] = {"cpu": [], "ram": [], "temp": []}
SESSIONS: set[str] = set()
SESSIONS_LOCK = threading.Lock()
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

HTML_PAGE = r"""<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, viewport-fit=cover">
  <meta name="theme-color" content="#141517">
  <meta name="apple-mobile-web-app-capable" content="yes">
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
  <meta name="apple-mobile-web-app-title" content="ReimsBox">
  <link rel="manifest" href="/manifest.json">
  <link rel="icon" type="image/svg+xml" href="/icon.svg">
  <link rel="apple-touch-icon" href="/icon.svg">
  <title>ReimsBox</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #141517;
      --rail: #101113;
      --surface: #1e1f22;
      --surface-2: #25272b;
      --well: #191a1d;
      --border: rgba(255, 255, 255, .075);
      --border-strong: rgba(255, 255, 255, .14);
      --text: #f3f4f6;
      --text-2: #a1a6b0;
      --muted: #6f747d;

      /* Signature palette from design system */
      --lime: #e9f59d;
      --mint: #86efac;
      --mint-bg: rgba(134, 239, 172, .13);
      --mint-bd: rgba(134, 239, 172, .26);
      --amber: #f0a94c;
      --amber-bg: rgba(240, 169, 76, .12);
      --amber-bd: rgba(240, 169, 76, .24);
      --coral: #f0837b;
      --coral-bg: rgba(240, 131, 123, .13);
      --coral-bd: rgba(240, 131, 123, .26);

      --r-lg: 20px;
      --r-md: 14px;
      --r-sm: 10px;
      --r-pill: 999px;
      --shadow: 0 18px 42px rgba(0, 0, 0, .42);
      --rail-w: 72px;
    }

    * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
    html, body { min-height: 100%; max-width: 100%; margin: 0; overflow-x: hidden; background: var(--bg); }
    body {
      font-family: system-ui, -apple-system, "SF Pro Display", "Segoe UI", Roboto, sans-serif;
      background:
        radial-gradient(640px 320px at 85% -5%, rgba(240, 169, 76, .05), transparent 65%) no-repeat fixed,
        radial-gradient(560px 320px at 10% 100%, rgba(134, 239, 172, .04), transparent 65%) no-repeat fixed,
        var(--bg);
      color: var(--text);
      line-height: 1.4;
      width: 100%;
      font-size: 15px;
    }
    code { overflow-wrap: anywhere; word-break: break-word; }

    .app {
      display: grid;
      grid-template-columns: var(--rail-w) minmax(0, 1fr);
      min-height: 100dvh;
      width: 100%;
      max-width: 100vw;
    }

    /* Slim Icon Rail (Desktop) */
    .rail {
      background: var(--rail);
      border-right: 1px solid var(--border);
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 18px 10px;
      gap: 20px;
      position: sticky;
      top: 0;
      height: 100dvh;
      z-index: 20;
    }
    .logo {
      width: 40px;
      height: 40px;
      border-radius: 12px;
      display: grid;
      place-items: center;
      color: var(--lime);
      flex-shrink: 0;
    }
    .nav-list {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 8px;
      width: 100%;
    }
    .nav-btn {
      width: 46px;
      height: 46px;
      border-radius: 50%;
      border: 1px solid transparent;
      background: transparent;
      color: var(--muted);
      display: grid;
      place-items: center;
      cursor: pointer;
      transition: .18s ease;
      position: relative;
    }
    .nav-btn svg { width: 20px; height: 20px; }
    .nav-btn span.lbl { display: none; }
    .nav-btn:hover { color: var(--text); background: rgba(255,255,255,.06); }
    .nav-btn.active {
      background: #ffffff;
      color: #141517;
      box-shadow: 0 6px 20px rgba(255,255,255,.16);
    }
    .rail-bottom {
      margin-top: auto;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 10px;
    }
    .engine-dot {
      width: 10px;
      height: 10px;
      border-radius: 50%;
      background: var(--muted);
    }
    .engine-dot.ok { background: var(--mint); box-shadow: 0 0 10px rgba(134,239,172,.75); }
    .engine-dot.err { background: var(--coral); }
    .rail-brand { display: none; font-weight: 700; font-size: 1rem; letter-spacing: -.01em; color: var(--text); }
    .rail-status-lbl { display: none; font-size: .78rem; color: var(--muted); }

    @media (min-width: 1024px) {
      .app { grid-template-columns: 216px minmax(0, 1fr); }
      .rail {
        align-items: stretch;
        padding: 20px 14px;
        gap: 18px;
      }
      .rail-head {
        display: flex;
        align-items: center;
        gap: 10px;
        padding: 0 4px;
      }
      .rail-brand { display: block; }
      .nav-list { align-items: stretch; gap: 6px; }
      .nav-btn {
        width: 100%;
        height: 44px;
        border-radius: 12px;
        display: flex;
        align-items: center;
        justify-content: flex-start;
        gap: 12px;
        padding: 0 14px;
        font-size: .9rem;
        font-weight: 500;
      }
      .nav-btn span.lbl { display: inline; }
      .nav-btn.active {
        background: #ffffff;
        color: #141517;
      }
      .rail-bottom {
        flex-direction: row;
        align-items: center;
        justify-content: flex-start;
        padding: 10px 12px;
        border-radius: 12px;
        background: var(--surface);
        border: 1px solid var(--border);
      }
      .rail-status-lbl { display: inline; }
      main { padding: 24px 32px 48px; max-width: 1360px; }
    }

    /* Main workspace */
    main {
      padding: 18px 26px 40px;
      max-width: 1220px;
      width: 100%;
      min-width: 0;
      margin: 0 auto;
    }

    /* Top KPI Chip Strip */
    .chip-strip {
      display: flex;
      align-items: center;
      gap: 8px;
      width: 100%;
      max-width: 100%;
      min-width: 0;
      overflow-x: auto;
      scrollbar-width: none;
      padding-bottom: 4px;
      margin-bottom: 18px;
      -webkit-overflow-scrolling: touch;
    }
    .chip-strip::-webkit-scrollbar { display: none; }
    .stat-chip {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      padding: 7px 13px;
      border-radius: var(--r-pill);
      background: var(--surface);
      border: 1px solid var(--border);
      font-size: .8rem;
      white-space: nowrap;
      color: var(--text-2);
      flex-shrink: 0;
    }
    .stat-chip svg { width: 14px; height: 14px; color: var(--muted); }
    .stat-chip strong { color: var(--text); font-weight: 650; }
    .stat-chip.right { margin-left: auto; }

    /* Header */
    .header {
      display: flex;
      justify-content: space-between;
      align-items: flex-end;
      gap: 14px;
      flex-wrap: wrap;
      margin-bottom: 18px;
    }
    .header h1 {
      margin: 0;
      font-size: clamp(1.45rem, 3vw, 1.9rem);
      font-weight: 700;
      letter-spacing: -.03em;
    }
    .header p {
      margin: 3px 0 0;
      font-size: .86rem;
      color: var(--muted);
    }

    .status-pill {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      padding: 6px 12px;
      border-radius: var(--r-pill);
      font-size: .78rem;
      font-weight: 600;
      background: var(--surface);
      border: 1px solid var(--border);
      color: var(--text-2);
      white-space: nowrap;
    }
    .status-pill.ok { background: var(--mint-bg); border-color: var(--mint-bd); color: var(--mint); }
    .status-pill.warn { background: var(--amber-bg); border-color: var(--amber-bd); color: var(--amber); }
    .status-pill.err { background: var(--coral-bg); border-color: var(--coral-bd); color: var(--coral); }
    .dot {
      width: 7px; height: 7px; border-radius: 50%; background: var(--muted); flex-shrink: 0;
    }
    .status-pill.ok .dot { background: var(--mint); box-shadow: 0 0 8px rgba(134,239,172,.7); }
    .status-pill.warn .dot { background: var(--amber); animation: blink 1.1s infinite; }
    .status-pill.err .dot { background: var(--coral); }
    @keyframes blink { 0%,100%{opacity:1} 50%{opacity:.3} }

    /* Toolbar: segmented pills + mint toggle */
    .toolbar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
      margin-bottom: 18px;
    }
    .seg-bar {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 4px;
      border-radius: var(--r-pill);
      background: var(--surface);
      border: 1px solid var(--border);
      overflow-x: auto;
      max-width: 100%;
      scrollbar-width: none;
    }
    .seg-bar::-webkit-scrollbar { display: none; }
    .seg-btn {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      border: 0;
      background: transparent;
      color: var(--text-2);
      padding: 7px 13px;
      border-radius: var(--r-pill);
      font-size: .82rem;
      font-weight: 550;
      cursor: pointer;
      white-space: nowrap;
      transition: .16s ease;
    }
    .seg-btn .cnt {
      min-width: 20px;
      height: 20px;
      padding: 0 6px;
      border-radius: var(--r-pill);
      background: rgba(255,255,255,.08);
      color: var(--text-2);
      font-size: .72rem;
      font-weight: 700;
      display: inline-grid;
      place-items: center;
    }
    .seg-btn.active { background: #34363b; color: #fff; }
    .seg-btn.active .cnt { background: #fff; color: #141517; }

    .toggle-wrap {
      display: inline-flex;
      align-items: center;
      gap: 9px;
      font-size: .82rem;
      color: var(--text-2);
      cursor: pointer;
      user-select: none;
    }
    .switch {
      width: 42px;
      height: 24px;
      border-radius: var(--r-pill);
      background: #2f3136;
      border: 1px solid var(--border);
      position: relative;
      transition: .18s ease;
      flex-shrink: 0;
    }
    .switch::after {
      content: "";
      position: absolute;
      width: 18px;
      height: 18px;
      border-radius: 50%;
      background: #d4d7dc;
      top: 2px;
      left: 2px;
      transition: .18s ease;
    }
    .toggle-wrap.on .switch { background: var(--mint-bg); border-color: var(--mint-bd); }
    .toggle-wrap.on .switch::after {
      transform: translateX(18px);
      background: var(--mint);
    }

    /* Sections */
    .section { display: none; animation: rise .18s ease; min-width: 0; max-width: 100%; }
    .section.active { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; }
    @keyframes rise { from{opacity:0;transform:translateY(5px)} to{opacity:1;transform:translateY(0)} }

    /* Signature Cards */
    .dash-grid {
      display: grid;
      grid-template-columns: minmax(0, 1.15fr) minmax(0, .85fr);
      gap: 16px;
      align-items: start;
      min-width: 0;
      width: 100%;
    }
    .dash-grid > * { min-width: 0; max-width: 100%; }
    .card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--r-lg);
      padding: 20px;
      box-shadow: var(--shadow);
      min-width: 0;
      max-width: 100%;
      overflow-x: hidden;
    }
    .card-head {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      flex-wrap: wrap;
      gap: 10px 12px;
      margin-bottom: 16px;
      min-width: 0;
    }
    .card-head > div { min-width: 0; flex: 1 1 180px; }
    .card-title { margin: 0; font-size: 1.08rem; font-weight: 700; letter-spacing: -.01em; overflow-wrap: anywhere; }
    .card-sub { margin: 2px 0 0; font-size: .8rem; color: var(--muted); overflow-wrap: anywhere; }

    /* Striped Amber Progress Well */
    .progress-well {
      background: var(--well);
      border: 1px solid var(--border);
      border-radius: var(--r-md);
      padding: 14px;
      margin-bottom: 14px;
    }
    .progress-row {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 8px;
      font-size: .84rem;
      margin-bottom: 10px;
    }
    .progress-row .meta { color: var(--muted); font-size: .79rem; }
    .progress-row strong { font-variant-numeric: tabular-nums; }
    .stripe-track {
      height: 10px;
      border-radius: var(--r-pill);
      background: #2b2d32;
      overflow: hidden;
    }
    .stripe-fill {
      height: 100%;
      width: 0%;
      border-radius: var(--r-pill);
      background: repeating-linear-gradient(
        -55deg,
        var(--amber),
        var(--amber) 7px,
        #d48a2b 7px,
        #d48a2b 12px
      );
      transition: width .45s ease;
    }
    .stripe-fill.mint {
      background: repeating-linear-gradient(
        -55deg,
        var(--mint),
        var(--mint) 7px,
        #5fd38a 7px,
        #5fd38a 12px
      );
    }
    .stripe-fill.coral {
      background: repeating-linear-gradient(
        -55deg,
        var(--coral),
        var(--coral) 7px,
        #d8635a 7px,
        #d8635a 12px
      );
    }

    /* Two Signature Gauges */
    .gauges {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 12px;
      margin-bottom: 14px;
    }
    .gauge-card {
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 14px;
      display: flex;
      flex-direction: column;
      align-items: center;
      min-height: 196px;
    }
    .gauge-top {
      width: 100%;
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 6px;
    }
    .gauge-label { font-size: .82rem; color: var(--text-2); font-weight: 550; }
    .mini-badge {
      font-size: .7rem;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: var(--r-pill);
      background: var(--amber-bg);
      border: 1px solid var(--amber-bd);
      color: var(--amber);
    }
    .mini-badge.ok { background: var(--mint-bg); border-color: var(--mint-bd); color: var(--mint); }
    .mini-badge.err { background: var(--coral-bg); border-color: var(--coral-bd); color: var(--coral); }

    .gauge-svg { width: 138px; height: 112px; }
    .gauge-val { font-size: 1.08rem; font-weight: 700; margin-top: -2px; font-variant-numeric: tabular-nums; }

    /* Liquid circle gauge */
    .liquid-wrap {
      width: 124px;
      height: 124px;
      border-radius: 50%;
      background: #1a1b1f;
      border: 1.5px solid rgba(255,255,255,.11);
      position: relative;
      overflow: hidden;
      margin-top: 6px;
      box-shadow: inset 0 4px 16px rgba(0,0,0,.45);
    }
    .liquid-fill {
      position: absolute;
      left: -10%;
      right: -10%;
      bottom: 0;
      height: 30%;
      background: linear-gradient(180deg, #f3b55f, #d98827);
      border-radius: 42% 46% 0 0 / 18px 20px 0 0;
      transition: height .55s ease;
    }
    .liquid-fill::before {
      content: "";
      position: absolute;
      left: -6%;
      right: -6%;
      top: -9px;
      height: 18px;
      background: rgba(255, 224, 173, .32);
      border-radius: 50%;
    }
    .liquid-center {
      position: relative;
      z-index: 2;
      height: 100%;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      text-align: center;
      text-shadow: 0 2px 8px rgba(0,0,0,.65);
    }
    .liquid-num { font-size: 1.1rem; font-weight: 700; font-variant-numeric: tabular-nums; }
    .liquid-sub {
      margin-top: 4px;
      font-size: .7rem;
      padding: 2px 8px;
      border-radius: var(--r-pill);
      background: rgba(20, 21, 23, .62);
      color: var(--text-2);
    }

    /* Warm Amber Alert Banner */
    .callout {
      display: flex;
      align-items: flex-start;
      gap: 10px;
      background: var(--amber-bg);
      border: 1px solid var(--amber-bd);
      border-radius: var(--r-md);
      padding: 12px 14px;
      font-size: .82rem;
      color: #f4d3a1;
    }
    .callout svg { width: 17px; height: 17px; color: var(--amber); flex-shrink: 0; margin-top: 1px; }
    .callout strong { color: #fde6be; }

    /* Buttons */
    .btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 7px;
      min-height: 44px;
      padding: 0 16px;
      border-radius: var(--r-pill);
      border: 1px solid var(--border-strong);
      background: var(--surface-2);
      color: var(--text);
      font-size: .87rem;
      font-weight: 600;
      cursor: pointer;
      transition: .15s ease;
    }
    .btn:hover { background: #2f3137; }
    .btn:active { transform: scale(.97); }
    .btn:disabled { opacity: .38; pointer-events: none; }
    .btn svg { transition: transform .22s cubic-bezier(.22,1,.36,1); }
    .btn:hover svg.ico-spin { transform: rotate(90deg); }
    .btn:hover svg.ico-pop { transform: scale(1.16); }
    .btn:hover svg.ico-pulse { animation: icoPulse .9s ease-in-out infinite; }
    .btn.is-loading { opacity: .72; pointer-events: none; }
    .btn.is-loading::before {
      content: "";
      width: 13px;
      height: 13px;
      border-radius: 50%;
      border: 2px solid currentColor;
      border-top-color: transparent;
      animation: spin .65s linear infinite;
      flex-shrink: 0;
    }
    .nav-btn svg { transition: transform .2s ease; }
    .nav-btn:hover svg { transform: scale(1.1); }
    .nav-btn.active svg { transform: scale(1.06); }
    .spin-live { animation: spin .9s linear infinite; }
    @keyframes spin { to { transform: rotate(360deg); } }
    @keyframes icoPulse { 0%,100% { transform: scale(1); opacity: 1; } 50% { transform: scale(1.18); opacity: .75; } }
    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after { animation: none !important; transition: none !important; }
    }
    .btn.primary {
      background: #ffffff;
      color: #141517;
      border-color: #ffffff;
    }
    .btn.primary:hover { background: #e8eaed; }
    .btn.mint {
      background: var(--mint-bg);
      border-color: var(--mint-bd);
      color: var(--mint);
    }
    .btn.danger {
      background: var(--coral-bg);
      border-color: var(--coral-bd);
      color: var(--coral);
    }
    .btn.sm { min-height: 36px; padding: 0 13px; font-size: .81rem; }
    .btn.icon-only { width: 42px; min-height: 42px; padding: 0; }
    .btn svg { width: 16px; height: 16px; }
    .btn-row { display: flex; gap: 8px; flex-wrap: wrap; }

    /* VM Cards */
    .vm-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
      gap: 14px;
    }
    .vm-card {
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .vm-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
    .vm-name { font-size: 1.05rem; font-weight: 700; letter-spacing: -.01em; }
    .vm-sub { font-size: .78rem; color: var(--muted); margin-top: 2px; }
    .vm-specs { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
    .spec-box {
      background: var(--well);
      border: 1px solid var(--border);
      border-radius: 11px;
      padding: 9px 10px;
    }
    .spec-k { font-size: .68rem; color: var(--muted); text-transform: uppercase; letter-spacing: .05em; }
    .spec-v { font-size: .92rem; font-weight: 650; margin-top: 2px; font-variant-numeric: tabular-nums; }
    .vm-actions { display: grid; grid-template-columns: 1fr 1fr auto; gap: 8px; }

    /* Forms (16px font prevents iOS auto-zoom!) */
    input[type="text"], input[type="number"], input[type="password"], select {
      width: 100%;
      min-width: 0;
      max-width: 100%;
      min-height: 46px;
      background: var(--well);
      color: var(--text);
      border: 1px solid var(--border-strong);
      border-radius: 12px;
      padding: 10px 14px;
      font-size: 16px;
      outline: none;
    }
    select { text-overflow: ellipsis; }
    .btn-row { display: flex; gap: 8px; flex-wrap: wrap; min-width: 0; max-width: 100%; }
    .btn-row > select, .btn-row > input { min-width: 0; }
    input:focus, select:focus { border-color: var(--amber); }

    .os-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin-bottom: 18px; }
    .os-opt {
      background: var(--well);
      border: 1.5px solid var(--border);
      border-radius: 16px;
      padding: 16px;
      cursor: pointer;
      transition: .16s ease;
    }
    .os-opt.selected { border-color: var(--mint); background: var(--mint-bg); }
    .os-title { font-weight: 700; font-size: .98rem; display: flex; justify-content: space-between; gap: 8px; align-items: center; }
    .os-desc { font-size: .82rem; color: var(--text-2); margin-top: 5px; }

    .slider-grid { display: grid; gap: 14px; margin-bottom: 18px; }
    .slider-box {
      background: var(--well);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 14px;
    }
    .slider-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 8px;
      font-size: .85rem;
      color: var(--text-2);
    }
    .slider-head strong { color: var(--text); font-size: .96rem; font-variant-numeric: tabular-nums; }
    input[type="range"] {
      width: 100%;
      height: 28px;
      accent-color: var(--amber);
      cursor: pointer;
    }

    pre {
      margin: 0;
      background: #101113;
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 14px;
      max-height: 400px;
      overflow: auto;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: .79rem;
      line-height: 1.55;
      white-space: pre-wrap;
      word-break: break-word;
      color: #d6dae2;
    }
    .empty {
      padding: 28px 18px;
      text-align: center;
      border: 1px dashed var(--border-strong);
      border-radius: 14px;
      color: var(--muted);
      font-size: .88rem;
    }

    /* Toast notifications */
    .toast-wrap {
      position: fixed;
      top: 18px;
      right: 18px;
      z-index: 120;
      display: flex;
      flex-direction: column;
      gap: 8px;
      max-width: min(360px, calc(100vw - 28px));
      pointer-events: none;
    }
    .toast {
      pointer-events: auto;
      display: flex;
      align-items: flex-start;
      gap: 10px;
      padding: 12px 14px;
      border-radius: 14px;
      background: rgba(30, 31, 34, .96);
      border: 1px solid var(--border-strong);
      border-left: 3px solid var(--mint);
      color: var(--text);
      font-size: .84rem;
      font-weight: 550;
      box-shadow: 0 14px 36px rgba(0, 0, 0, .5);
      backdrop-filter: blur(10px);
      cursor: pointer;
      animation: toastIn .22s ease;
    }
    .toast.warn { border-left-color: var(--amber); }
    .toast.err { border-left-color: var(--coral); }
    .toast.out { animation: toastOut .2s ease forwards; }
    @keyframes toastIn { from { opacity: 0; transform: translateY(-8px) scale(.97); } to { opacity: 1; transform: translateY(0) scale(1); } }
    @keyframes toastOut { to { opacity: 0; transform: translateY(-6px) scale(.97); } }
    @media (max-width: 760px) {
      .toast-wrap {
        top: auto;
        right: 14px;
        left: 14px;
        bottom: calc(82px + env(safe-area-inset-bottom));
        max-width: none;
      }
    }

    /* Bottom Sheet Modal (great on mobile!) */
    .backdrop {
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, .64);
      backdrop-filter: blur(5px);
      display: none;
      align-items: center;
      justify-content: center;
      padding: 20px;
      z-index: 60;
    }
    .backdrop.open { display: flex; }
    .modal {
      width: 100%;
      max-width: 440px;
      max-height: 88dvh;
      overflow-y: auto;
      -webkit-overflow-scrolling: touch;
      background: var(--surface);
      border: 1px solid var(--border-strong);
      border-radius: 22px;
      padding: 20px;
      box-shadow: 0 28px 70px rgba(0,0,0,.6);
    }
    .sheet-handle {
      display: none;
      width: 40px;
      height: 4px;
      border-radius: 99px;
      background: rgba(255,255,255,.22);
      margin: 0 auto 14px;
    }
    .form-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 14px; }
    .field-lbl { display: block; font-size: .8rem; color: var(--text-2); margin-bottom: 6px; font-weight: 550; }
    .preset-row { display: flex; gap: 7px; flex-wrap: wrap; margin-bottom: 14px; }
    .preset-chip {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 6px 11px;
      border-radius: var(--r-pill);
      border: 1px solid var(--border-strong);
      background: var(--surface-2);
      color: var(--text);
      font-size: .8rem;
      font-weight: 600;
      cursor: pointer;
    }
    .preset-chip .del-x { color: var(--coral); font-weight: 700; padding-left: 2px; }
    .snap-list { display: grid; gap: 7px; margin-top: 8px; max-height: 150px; overflow-y: auto; }
    .snap-item {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      padding: 8px 10px;
      background: var(--well);
      border: 1px solid var(--border);
      border-radius: 10px;
      font-size: .8rem;
    }
    .lock-overlay {
      position: fixed;
      inset: 0;
      z-index: 100;
      display: none;
      place-items: center;
      padding: 20px;
      background: rgba(14, 15, 17, .96);
      backdrop-filter: blur(10px);
    }
    .lock-overlay.open { display: grid; }
    .lock-card {
      width: 100%;
      max-width: 340px;
      background: var(--surface);
      border: 1px solid var(--border-strong);
      border-radius: 22px;
      padding: 24px;
      text-align: center;
      box-shadow: var(--shadow);
    }
    .eq-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin-bottom: 16px; }
    .eq-band {
      background: var(--well);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 12px 8px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 8px;
    }
    .eq-db { font-size: .82rem; font-weight: 700; color: var(--amber); font-variant-numeric: tabular-nums; }
    .eq-freq { font-size: .74rem; color: var(--muted); }
    @media (max-width: 560px) {
      .eq-grid { grid-template-columns: 1fr; }
      .eq-band { flex-direction: row; justify-content: space-between; align-items: center; padding: 10px 14px; gap: 10px; }
      .eq-freq { min-width: 50px; flex-shrink: 0; }
      .eq-db { min-width: 48px; text-align: right; flex-shrink: 0; }
      .eq-band input[type="range"] { flex: 1; min-width: 0; width: auto; margin: 0; }
    }

    /* Responsive: Mobile-First Bottom Navigation */
    @media (max-width: 980px) {
      .dash-grid { grid-template-columns: minmax(0, 1fr); }
    }
    @media (max-width: 760px) {
      .app { grid-template-columns: minmax(0, 1fr); width: 100%; }
      .rail {
        position: fixed;
        top: auto;
        bottom: 0;
        left: 0;
        right: 0;
        width: 100%;
        max-width: 100vw;
        height: auto;
        flex-direction: row;
        justify-content: space-between;
        padding: 7px 8px calc(8px + env(safe-area-inset-bottom));
        border-right: 0;
        border-top: 1px solid var(--border);
        background: rgba(16, 17, 19, .95);
        backdrop-filter: blur(14px);
      }
      .logo, .rail-bottom { display: none; }
      .nav-list {
        flex-direction: row;
        justify-content: space-between;
        width: 100%;
        max-width: 100%;
        gap: 4px;
      }
      .nav-btn {
        width: auto;
        min-width: 0;
        flex: 1 1 0;
        height: 50px;
        border-radius: 14px;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 2px;
        padding: 4px 2px;
      }
      .nav-btn svg { width: 18px; height: 18px; }
      .nav-btn span.lbl {
        display: block;
        font-size: .64rem;
        font-weight: 600;
        line-height: 1.1;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
        max-width: 100%;
      }
      .nav-btn.active { border-radius: 14px; }

      main {
        padding: 12px 12px calc(88px + env(safe-area-inset-bottom));
        width: 100%;
        max-width: 100vw;
        min-width: 0;
      }
      .header { align-items: flex-start; margin-bottom: 14px; gap: 10px; }
      .header h1 { font-size: 1.4rem; }
      .header p { font-size: .8rem; }
      .toolbar { gap: 10px; margin-bottom: 14px; }
      .seg-bar { width: 100%; justify-content: space-between; }
      .seg-btn { flex: 1 1 auto; justify-content: center; padding: 7px 10px; font-size: .79rem; }
      .card { padding: 14px; border-radius: 16px; }
      .progress-well, .slider-box { padding: 12px; }
      .gauges { gap: 10px; }
      .gauge-card { min-height: 170px; padding: 10px; min-width: 0; }
      .gauge-svg { width: 112px; height: 92px; max-width: 100%; }
      .liquid-wrap { width: 100px; height: 100px; }
      .liquid-num { font-size: .98rem; }
      .os-grid { grid-template-columns: minmax(0, 1fr); }
      .vm-grid { grid-template-columns: minmax(0, 1fr); }
      .vm-specs { gap: 6px; }
      .spec-box { padding: 8px; min-width: 0; }
      .spec-v { font-size: .86rem; }
      .vm-actions { grid-template-columns: 1fr 1fr auto; }
      .stat-chip.right { margin-left: 0; }
      .callout { font-size: .79rem; padding: 10px 12px; overflow-wrap: anywhere; }
      pre { font-size: .75rem; padding: 10px; max-height: 300px; max-width: 100%; overflow-x: auto; white-space: pre; word-break: normal; -webkit-overflow-scrolling: touch; }
      .stat-chip { font-size: .78rem; padding: 7px 11px; }
      .card-title { font-size: 1.05rem; }
      .btn { min-height: 44px; font-size: .88rem; }
      .btn.sm { min-height: 38px; font-size: .82rem; }

      /* Bottom Sheet on phones */
      .backdrop { align-items: flex-end; padding: 0; }
      .modal {
        max-width: none;
        width: 100%;
        max-height: 88dvh;
        border-radius: 22px 22px 0 0;
        border-bottom: 0;
        padding: 12px 16px calc(22px + env(safe-area-inset-bottom));
      }
      .sheet-handle { display: block; }
    }
    @media (max-width: 480px) {
      .form-2 { grid-template-columns: minmax(0, 1fr); }
      .btn-row > select { flex: 1 1 100%; }
      .gauges { grid-template-columns: minmax(0, 1fr); }
      .gauge-card { flex-direction: row; justify-content: space-between; min-height: auto; padding: 12px 14px; }
      .gauge-top { width: auto; flex-direction: column; align-items: flex-start; gap: 6px; margin-bottom: 0; }
      .gauge-svg { width: 104px; height: 84px; flex-shrink: 0; }
      .liquid-wrap { width: 88px; height: 88px; margin-top: 0; flex-shrink: 0; }
      .gauge-val { font-size: 1rem; margin-top: 0; }
    }
  </style>
</head>
<body>
  <div class="app">
    <aside class="rail" aria-label="Navegação">
      <div class="rail-head">
        <div class="logo" title="ReimsBox">
          <svg viewBox="0 0 24 24" fill="currentColor" width="26" height="26">
            <path d="M10.5 3h3v7.5H21v3h-7.5V21h-3v-7.5H3v-3h7.5V3z" rx="2"/>
          </svg>
        </div>
        <span class="rail-brand">ReimsBox</span>
      </div>

      <nav class="nav-list">
        <button class="nav-btn active" data-tab="overview" onclick="switchTab('overview')" title="Visão Geral">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/></svg>
          <span class="lbl">Início</span>
        </button>
        <button class="nav-btn" data-tab="vms" onclick="switchTab('vms')" title="Máquinas Virtuais">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="4" width="20" height="12" rx="2"/><path d="M6 20h12M12 16v4"/></svg>
          <span class="lbl">VMs</span>
        </button>
        <button class="nav-btn" data-tab="audio" onclick="switchTab('audio'); loadAudio()" title="Áudio & Equalizador">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/></svg>
          <span class="lbl">Áudio</span>
        </button>
        <button class="nav-btn" data-tab="system" onclick="switchTab('system'); loadGpuIcds(); checkUpdate(false); loadWifi(false)" title="Sistema & Atualizações">
          <svg class="ico-spin" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.604.852.997 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z"/></svg>
          <span class="lbl">Sistema</span>
        </button>
        <button class="nav-btn" data-tab="logs" onclick="switchTab('logs')" title="Diagnóstico & Logs">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 17l6-6-6-6M12 19h8"/></svg>
          <span class="lbl">Logs</span>
        </button>
      </nav>

      <div class="rail-bottom">
        <span id="sideDot" class="engine-dot ok" title="Status do reims-ctl"></span>
        <span class="rail-status-lbl" id="sideStatusLbl">reims-ctl</span>
      </div>
    </aside>

    <main>
      <!-- Top KPI pill strip -->
      <div class="chip-strip">
        <span class="stat-chip">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="4" width="20" height="12" rx="2"/><path d="M8 20h8"/></svg>
          Ativas <strong id="chipActive">0/0</strong>
        </span>
        <span class="stat-chip">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 6h16M4 12h16M4 18h10"/></svg>
          RAM <strong id="chipRam">-%</strong>
        </span>
        <span class="stat-chip">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>
          Disco <strong id="chipDisk">-%</strong>
        </span>
        <span class="stat-chip">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
          Kernel <strong id="chipKernel">-</strong>
        </span>
        <span class="stat-chip">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 14.76V3.5a2.5 2.5 0 0 0-5 0v11.26a4.5 4.5 0 1 0 5 0z"/></svg>
          Temp <strong id="chipTemp">-</strong>
        </span>
        <span class="stat-chip" id="chipBatWrap" style="display:none">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="7" width="18" height="10" rx="2"/><path d="M22 11v2"/></svg>
          Bateria <strong id="chipBat">-</strong>
        </span>
        <span class="stat-chip right">
          <span class="dot" id="chipEngineDot" style="background:var(--mint)"></span>
          <strong id="chipEngine">reims-ctl</strong>
        </span>
      </div>

      <!-- Page header -->
      <header class="header">
        <div>
          <h1 id="pageTitle">ReimsBox</h1>
          <p id="pageSub">Visão em tempo real · Debian 13 + KVM + Vulkan</p>
        </div>
        <span id="updBadge" class="status-pill warn" style="display:none;cursor:pointer" onclick="switchTab('system'); checkUpdate(false)" title="Atualização disponível"><span class="dot"></span>Atualização</span>
        <button id="kioskExitBtn" class="btn sm" style="display:none" onclick="window.location.href='reimsbox://exit'" title="Voltar ao terminal (Ctrl+Q)">Terminal</button>
        <span id="taskBadge" class="status-pill"><span id="taskDot" class="dot"></span><span id="taskText">Ocioso</span></span>
      </header>

      <!-- Filter pill bar & Auto-refresh switch -->
      <div class="toolbar">
        <div class="seg-bar" role="tablist">
          <button class="seg-btn active" data-filter="all" onclick="setFilter('all')">Todas <span class="cnt" id="cntAll">0</span></button>
          <button class="seg-btn" data-filter="running" onclick="setFilter('running')">Rodando <span class="cnt" id="cntRun">0</span></button>
          <button class="seg-btn" data-filter="stopped" onclick="setFilter('stopped')">Paradas <span class="cnt" id="cntStop">0</span></button>
        </div>

        <div class="toggle-wrap on" id="autoToggle" onclick="toggleAuto()">
          <span>Auto-atualizar</span>
          <span class="switch"></span>
        </div>
      </div>

      <!-- VISAO GERAL -->
      <section id="tab-overview" class="section active">
        <div id="onboardingCard" class="card" style="display:none;margin-bottom:16px;border-color:rgba(233,245,157,.35)">
          <div class="card-head">
            <div>
              <h2 class="card-title">Bem-vindo ao ReimsBox</h2>
              <p class="card-sub">Configure sua primeira máquina virtual macOS sem precisar de terminal</p>
            </div>
            <span class="status-pill warn"><span class="dot"></span>Primeiro uso</span>
          </div>
          <div class="btn-row" style="flex-wrap:wrap;gap:10px">
            <button class="btn sm" onclick="switchTab('system'); loadWifi(true)">1. Conectar Wi-Fi</button>
            <button class="btn primary sm" onclick="switchTab('create')">2. Criar VM macOS</button>
            <button class="btn sm" onclick="switchTab('system')">3. Configurar Boot</button>
          </div>
        </div>
        <div class="dash-grid">
          <div class="card">
            <div class="card-head">
              <div>
                <h2 class="card-title" id="heroHost">reims-book</h2>
                <p class="card-sub" id="heroGpu">Verificando GPU Vulkan...</p>
              </div>
              <span class="status-pill ok" id="heroPill"><span class="dot"></span>Pronto</span>
            </div>

            <div class="progress-well">
              <div class="progress-row">
                <span>Memória RAM <span class="meta" id="ramMeta">-</span></span>
                <strong id="ramPctText">0%</strong>
              </div>
              <div class="stripe-track">
                <div class="stripe-fill" id="ramStripe"></div>
              </div>
              <div class="progress-row" style="margin:10px 0 0;font-size:.79rem;color:var(--muted)">
                <span id="ramFreeText">- livres</span>
                <span id="loadText">Load: -</span>
              </div>
            </div>

            <div class="gauges">
              <div class="gauge-card">
                <div class="gauge-top">
                  <span class="gauge-label">Carga CPU</span>
                  <span class="mini-badge ok" id="cpuBadge">OK</span>
                </div>
                <svg class="gauge-svg" viewBox="0 0 160 120">
                  <defs>
                    <linearGradient id="arcGrad" x1="0%" y1="0%" x2="100%" y2="0%">
                      <stop offset="0%" stop-color="#86efac"/>
                      <stop offset="55%" stop-color="#f0a94c"/>
                      <stop offset="100%" stop-color="#f0837b"/>
                    </linearGradient>
                  </defs>
                  <path d="M 22 98 A 58 58 0 1 1 138 98" fill="none" stroke="url(#arcGrad)" stroke-width="10" stroke-linecap="round" opacity=".2"/>
                  <path id="cpuArc" d="M 22 98 A 58 58 0 1 1 138 98" fill="none" stroke="url(#arcGrad)" stroke-width="10" stroke-linecap="round" stroke-dasharray="235" stroke-dashoffset="235"/>
                  <g id="cpuNeedle" transform="rotate(-112 80 86)">
                    <line x1="80" y1="86" x2="80" y2="38" stroke="#e9f59d" stroke-width="3" stroke-linecap="round"/>
                  </g>
                  <circle cx="80" cy="86" r="5" fill="#f3f4f6"/>
                </svg>
                <div class="gauge-val" id="cpuGaugeVal">0%</div>
              </div>

              <div class="gauge-card">
                <div class="gauge-top">
                  <span class="gauge-label">Disco (HOME)</span>
                  <span class="mini-badge" id="diskBadge">0%</span>
                </div>
                <div class="liquid-wrap">
                  <div class="liquid-fill" id="liquidFill"></div>
                  <div class="liquid-center">
                    <div class="liquid-num" id="diskFreeNum">-</div>
                    <div class="liquid-sub" id="diskTotalSub">livres</div>
                  </div>
                </div>
              </div>
            </div>

            <div id="healthRow" class="btn-row" style="margin-bottom:14px;gap:6px"></div>

            <div class="progress-well" style="margin-bottom:14px">
              <div class="progress-row" style="margin-bottom:8px">
                <span style="font-size:.82rem;color:var(--text-2)">Histórico ao vivo</span>
                <span class="meta" style="font-size:.73rem"><span style="color:var(--mint)">● CPU</span> · <span style="color:var(--amber)">● RAM</span> · <span style="color:var(--coral)">● Temp</span></span>
              </div>
              <svg id="sparkSvg" viewBox="0 0 320 56" width="100%" height="56" style="display:block">
                <polyline id="sparkRam" fill="none" stroke="#f0a94c" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points=""/>
                <polyline id="sparkCpu" fill="none" stroke="#86efac" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points=""/>
                <polyline id="sparkTemp" fill="none" stroke="#f0837b" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" stroke-dasharray="4 3" points=""/>
              </svg>
            </div>

            <div id="lowDiskAlert" class="callout" style="display:none;margin-bottom:12px;background:var(--coral-bg);border-color:var(--coral-bd);color:#fecaca">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="color:var(--coral)"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
              <div id="lowDiskTxt"><strong>Pouco espaço livre!</strong></div>
            </div>
            <div class="callout">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
              <div id="hwTip"><strong>Recomendação automática:</strong> analisando CPU, RAM e GPU...</div>
            </div>
          </div>

          <div style="display:grid;gap:16px">
            <div class="card">
              <div class="card-head">
                <div>
                  <h2 class="card-title">Suas VMs</h2>
                  <p class="card-sub">Toque para iniciar, parar ou editar</p>
                </div>
                <button class="btn primary sm" onclick="switchTab('create')">+ Nova</button>
              </div>
              <div id="overviewVms" class="vm-grid" style="grid-template-columns:1fr"></div>
            </div>

            <div class="card">
              <div class="card-head" style="margin-bottom:12px">
                <h2 class="card-title">Ações rápidas</h2>
                <div class="btn-row" style="gap:12px">
                  <div class="toggle-wrap" id="autostartToggle" onclick="toggleAutostart()" title="Iniciar macOS ao ligar">
                    <span>Autostart</span>
                    <span class="switch"></span>
                  </div>
                  <div class="toggle-wrap" id="autoCliToggle" onclick="toggleAutoCli()" title="Abrir CLI reimsbox ao cancelar autoboot">
                    <span>Auto-CLI</span>
                    <span class="switch"></span>
                  </div>
                </div>
              </div>
              <div class="btn-row" style="margin-bottom:10px">
                <button class="btn sm" onclick="runAction('doctor'); switchTab('logs')">Doctor</button>
                <button class="btn sm" onclick="runAction('vulkan'); switchTab('logs')">Vulkan</button>
                <button class="btn sm" onclick="refresh()">Atualizar</button>
              </div>
              <div class="btn-row">
                <button class="btn sm" onclick="hostPower('reboot')">Reiniciar host</button>
                <button class="btn danger sm" onclick="hostPower('poweroff')">Desligar host</button>
              </div>
            </div>

            <div class="card" id="laptopCard" style="display:none">
              <div class="card-head" style="margin-bottom:12px">
                <div>
                  <h2 class="card-title">Bateria &amp; Térmico</h2>
                  <p class="card-sub" id="laptopSub">Monitoramento do notebook</p>
                </div>
                <span class="status-pill" id="batPill"><span class="dot"></span><span id="batStatusTxt">-</span></span>
              </div>

              <div id="batSection" style="display:none;margin-bottom:14px">
                <div class="progress-well" style="margin-bottom:10px">
                  <div class="progress-row">
                    <span>Carga da Bateria <span class="meta" id="batHealth">-</span></span>
                    <strong id="batPctTxt">-</strong>
                  </div>
                  <div class="stripe-track">
                    <div class="stripe-fill mint" id="batStripe"></div>
                  </div>
                </div>
                <div id="batLimitBox" style="display:none">
                  <div class="field-lbl">Limite de carga (preservar bateria)</div>
                  <div class="btn-row">
                    <button class="btn sm" onclick="setBatLimit(80)">80%</button>
                    <button class="btn sm" onclick="setBatLimit(85)">85%</button>
                    <button class="btn sm" onclick="setBatLimit(100)">100%</button>
                  </div>
                </div>
              </div>

              <div id="thermalSection">
                <div class="progress-row" style="margin-bottom:8px">
                  <span style="color:var(--text-2);font-size:.82rem">Ventoinha / Perfil térmico</span>
                  <strong id="fanRpmTxt" style="font-size:.82rem">-</strong>
                </div>
                <div id="profileBtns" class="btn-row"></div>
                <div id="thermalNote" class="callout" style="display:none;margin-top:10px">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
                  <div id="thermalNoteTxt"></div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <!-- VMs -->
      <section id="tab-vms" class="section">
        <div class="card">
          <div class="card-head">
            <div>
              <h2 class="card-title">Máquinas Virtuais</h2>
              <p class="card-sub">Gerencie recursos, ligue ou desligue com um toque</p>
            </div>
            <button class="btn primary sm" onclick="switchTab('create')">+ Criar VM</button>
          </div>
          <div id="vmCards" class="vm-grid"></div>
        </div>

        <div class="card">
          <div class="card-head">
            <h2 class="card-title">Saída bruta</h2>
            <p class="card-sub">reims-ctl list</p>
          </div>
          <pre id="vmRaw">Carregando...</pre>
        </div>
      </section>

      <!-- CRIAR VM -->
      <section id="tab-create" class="section">
        <div class="card">
          <div class="card-head">
            <div>
              <h2 class="card-title">Baixar e Criar VM macOS</h2>
              <p class="card-sub">Os arquivos vêm direto dos servidores da Apple</p>
            </div>
          </div>

          <div class="os-grid">
            <div class="os-opt selected" data-os="sequoia" onclick="selectOs('sequoia')">
              <div class="os-title">macOS Sequoia (15) <span class="mini-badge ok">Estável</span></div>
              <div class="os-desc">Mais leve e maduro via Vulkan (ideal para iGPU Intel e uso diário).</div>
            </div>
            <div class="os-opt" data-os="tahoe" onclick="selectOs('tahoe')">
              <div class="os-title">macOS Tahoe (26) <span class="mini-badge">Novo</span></div>
              <div class="os-desc">Versão mais recente (recomendada especialmente para GPUs dedicadas AMD/NVIDIA).</div>
            </div>
          </div>

          <div style="margin-bottom:14px">
            <label class="field-lbl" for="vmName">Nome da VM</label>
            <input id="vmName" type="text" value="mac" placeholder="ex.: mac">
          </div>

          <div class="slider-grid">
            <div class="slider-box">
              <div class="slider-head"><span>Núcleos de CPU</span><strong id="cpusVal">6 CPUs</strong></div>
              <input id="cpus" type="range" min="1" max="12" value="6" oninput="cpusVal.textContent=this.value+' CPUs'">
            </div>
            <div class="slider-box">
              <div class="slider-head"><span>Memória RAM</span><strong id="ramVal">10 GB</strong></div>
              <input id="ramGb" type="range" min="2" max="16" value="10" oninput="ramVal.textContent=this.value+' GB'">
            </div>
            <div class="slider-box">
              <div class="slider-head"><span>Tamanho do Disco</span><strong id="diskVal">80 GB</strong></div>
              <input id="diskGb" type="range" min="32" max="512" step="8" value="80" oninput="diskVal.textContent=this.value+' GB'">
            </div>
          </div>

          <div class="btn-row">
            <button class="btn primary" style="flex:1" onclick="createVm()">Baixar e Criar VM</button>
            <button class="btn" onclick="runAction('doctor'); switchTab('logs')">Doctor</button>
          </div>
        </div>
      </section>

      <!-- AUDIO -->
      <section id="tab-audio" class="section">
        <div class="dash-grid">
          <div class="card">
            <div class="card-head">
              <div>
                <h2 class="card-title">Saída &amp; Perfil de Áudio</h2>
                <p class="card-sub">PipeWire / WirePlumber em tempo real</p>
              </div>
              <button class="btn sm" onclick="loadAudio()">Atualizar</button>
            </div>

            <div class="slider-box" style="margin-bottom:14px">
              <div class="slider-head">
                <span>Volume geral</span>
                <strong id="volVal">-</strong>
              </div>
              <input id="volRange" type="range" min="0" max="150" value="100" oninput="volVal.textContent=this.value+'%'" onchange="setVolume()">
              <div class="btn-row" style="margin-top:10px">
                <button class="btn sm" id="muteBtn" onclick="toggleMute()">Mudo / Ativar</button>
                <button class="btn mint sm" onclick="withLoading(this, testSound)">
                  <svg class="ico-pulse" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>
                  Testar som
                </button>
                <span class="status-pill" id="audioStatusPill"><span class="dot"></span><span id="audioStatusTxt">Verificando...</span></span>
              </div>
            </div>

            <div style="margin-bottom:12px">
              <label class="field-lbl" for="sinkSelect">Saída padrão (alto-falante / fone / HDMI)</label>
              <div class="btn-row">
                <select id="sinkSelect" style="flex:1"></select>
                <button class="btn primary sm" onclick="applySink()">Usar</button>
              </div>
            </div>

            <div>
              <label class="field-lbl" for="profileSelect">Perfil da placa de som</label>
              <div class="btn-row">
                <select id="profileSelect" style="flex:1"></select>
                <button class="btn sm" onclick="applyProfile()">Aplicar</button>
              </div>
            </div>
            <div style="margin-top:12px">
              <label class="field-lbl">Latência PipeWire (quantum — menor = menos delay)</label>
              <div class="btn-row" id="quantumBtns">
                <button class="btn sm" data-q="128" onclick="setQuantum(128)">128</button>
                <button class="btn sm" data-q="256" onclick="setQuantum(256)">256</button>
                <button class="btn sm" data-q="512" onclick="setQuantum(512)">512</button>
                <button class="btn sm" data-q="1024" onclick="setQuantum(1024)">1024</button>
              </div>
            </div>
          </div>

          <div class="card">
            <div class="card-head">
              <div>
                <h2 class="card-title">Equalizador 5 Bandas</h2>
                <p class="card-sub">Filtro nativo do PipeWire (sem apps extras)</p>
              </div>
              <div class="toggle-wrap" id="eqToggle" onclick="toggleEqUi()">
                <span>Ativo</span>
                <span class="switch"></span>
              </div>
            </div>

            <div class="preset-row" id="presetRow">
              <button class="btn sm" onclick="applyPreset('flat')">Flat</button>
              <button class="btn sm" onclick="applyPreset('notebook')">Notebook</button>
              <button class="btn sm" onclick="applyPreset('bass')">Graves</button>
              <button class="btn sm" onclick="applyPreset('voice')">Voz</button>
              <button class="btn sm" onclick="applyPreset('cinema')">Cinema</button>
            </div>
            <div class="btn-row" style="margin-bottom:14px">
              <input id="customPresetName" type="text" placeholder="Nome do preset (ex.: Fone)" style="flex:1;min-width:140px">
              <button class="btn sm" onclick="saveCustomPreset()">Salvar preset</button>
            </div>

            <div class="eq-grid">
              <div class="eq-band">
                <span class="eq-freq">60 Hz</span>
                <input id="eq0" type="range" min="-12" max="12" step="1" value="0" oninput="eqDb0.textContent=fmtDb(this.value)">
                <span class="eq-db" id="eqDb0">0 dB</span>
              </div>
              <div class="eq-band">
                <span class="eq-freq">250 Hz</span>
                <input id="eq1" type="range" min="-12" max="12" step="1" value="0" oninput="eqDb1.textContent=fmtDb(this.value)">
                <span class="eq-db" id="eqDb1">0 dB</span>
              </div>
              <div class="eq-band">
                <span class="eq-freq">1 kHz</span>
                <input id="eq2" type="range" min="-12" max="12" step="1" value="0" oninput="eqDb2.textContent=fmtDb(this.value)">
                <span class="eq-db" id="eqDb2">0 dB</span>
              </div>
              <div class="eq-band">
                <span class="eq-freq">4 kHz</span>
                <input id="eq3" type="range" min="-12" max="12" step="1" value="0" oninput="eqDb3.textContent=fmtDb(this.value)">
                <span class="eq-db" id="eqDb3">0 dB</span>
              </div>
              <div class="eq-band">
                <span class="eq-freq">12 kHz</span>
                <input id="eq4" type="range" min="-12" max="12" step="1" value="0" oninput="eqDb4.textContent=fmtDb(this.value)">
                <span class="eq-db" id="eqDb4">0 dB</span>
              </div>
            </div>

            <button class="btn primary" style="width:100%" onclick="saveEq()">Aplicar Equalização</button>
            <button class="btn sm" style="width:100%;margin-top:8px" onclick="window.location='/api/audio/eq/export'">Baixar backup de presets (JSON)</button>
            <div class="callout" style="margin-top:12px">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
              <div>Ao aplicar o EQ, o PipeWire reinicia rapidamente (~1s). O preset <strong>Notebook</strong> ajuda bastante em alto-falantes finos.</div>
            </div>
          </div>

          <div class="card">
            <div class="card-head">
              <div>
                <h2 class="card-title">Entrada de Áudio (Microfone)</h2>
                <p class="card-sub">Volume, supressão de ruído nativa (WebRTC / RNNoise) e plugins</p>
              </div>
              <div class="toggle-wrap" id="micFxToggle" onclick="toggleMicFxUi()">
                <span>Filtro</span>
                <span class="switch"></span>
              </div>
            </div>

            <div class="slider-box" style="margin-bottom:14px">
              <div class="slider-head">
                <span>Volume do microfone</span>
                <strong id="micVolVal">-</strong>
              </div>
              <input id="micVolRange" type="range" min="0" max="150" value="100" oninput="micVolVal.textContent=this.value+'%'" onchange="setMicVolume()">
              <div class="btn-row" style="margin-top:10px">
                <button class="btn sm" id="micMuteBtn" onclick="toggleMicMute()">Mudo / Ativar</button>
                <span class="status-pill" id="micStatusPill"><span class="dot"></span><span id="micStatusTxt">Verificando...</span></span>
              </div>
            </div>

            <div style="margin-bottom:14px">
              <label class="field-lbl" for="sourceSelect">Microfone padrão (entrada)</label>
              <div class="btn-row">
                <select id="sourceSelect" style="flex:1"></select>
                <button class="btn primary sm" onclick="applySource()">Usar</button>
              </div>
            </div>

            <div style="margin-bottom:12px">
              <label class="field-lbl" for="micEngineSelect">Motor de melhoria de voz</label>
              <select id="micEngineSelect" style="width:100%" onchange="onMicEngineChange()">
                <option value="webrtc">WebRTC nativo do PipeWire (zero downloads)</option>
                <option value="rnnoise">RNNoise LADSPA (IA local, se instalado)</option>
              </select>
            </div>

            <div id="micWebrtcOpts" class="btn-row" style="margin-bottom:12px;gap:14px;flex-wrap:wrap">
              <label style="display:flex;align-items:center;gap:6px;font-size:.86rem;cursor:pointer">
                <input type="checkbox" id="micNoiseChk" checked> Supressão de ruído
              </label>
              <label style="display:flex;align-items:center;gap:6px;font-size:.86rem;cursor:pointer">
                <input type="checkbox" id="micAecChk"> Cancelamento de eco (AEC)
              </label>
              <label style="display:flex;align-items:center;gap:6px;font-size:.86rem;cursor:pointer">
                <input type="checkbox" id="micAgcChk"> Ganho automático (AGC)
              </label>
            </div>

            <div id="micLadspaBox" style="display:none;margin-bottom:12px">
              <label class="field-lbl" for="micLadspaSelect">Plugin LADSPA detectado (RNNoise)</label>
              <select id="micLadspaSelect" style="width:100%"></select>
            </div>

            <button class="btn primary" style="width:100%" onclick="withLoading(this, saveMicFx)">Aplicar no Microfone</button>

            <div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--border)">
              <div class="slider-head" style="margin-bottom:8px">
                <span style="font-weight:600;font-size:.88rem">Plugins de Áudio detectados</span>
                <span class="badge" id="pluginTotalBadge">0</span>
              </div>
              <div id="pluginSummary" style="font-size:.82rem;color:var(--muted);line-height:1.5">Verificando pastas de plugins...</div>
              <div class="callout" style="margin-top:10px">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
                <div>O filtro <strong>WebRTC</strong> já vem embutido no PipeWire (recomendado). Para <strong>RNNoise</strong>, instale <code>librnnoise_ladspa.so</code> em <code>/usr/lib/ladspa</code>. Plugins <strong>VST / VST3</strong> com interface gráfica exigem um host como <strong>Carla</strong> ou <strong>EasyEffects</strong> roteado para o PipeWire.</div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <!-- SISTEMA -->
      <section id="tab-system" class="section">
        <div class="dash-grid">
          <div class="card">
            <div class="card-head">
              <div>
                <h2 class="card-title">Atualizações do ReimsBox</h2>
                <p class="card-sub" id="sysVersionTxt">Verificando versão...</p>
              </div>
              <button class="btn sm" onclick="withLoading(this, () => checkUpdate(true))">
                <svg class="ico-spin" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>
                Verificar
              </button>
            </div>
            <div class="btn-row">
              <button class="btn primary sm" onclick="withLoading(this, () => runReimsUpdate(false))">
                <svg class="ico-pop" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3v12M7 10l5 5 5-5"/><path d="M5 21h14"/></svg>
                Atualizar ReimsBox
              </button>
              <button class="btn sm" onclick="withLoading(this, () => runReimsUpdate(true))">Atualizar + reims-ctl</button>
            </div>
            <div class="callout" style="margin-top:12px">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
              <div>O painel reinicia sozinho ao finalizar (~5s). Requer que o repositório seja um clone Git.</div>
            </div>
          </div>

          <div class="card">
            <div class="card-head">
              <div>
                <h2 class="card-title">Rede &amp; Wi-Fi</h2>
                <p class="card-sub" id="wifiStatusTxt">Conecte direto pelo painel (NetworkManager)</p>
              </div>
              <button class="btn sm" onclick="withLoading(this, () => loadWifi(true))">Buscar redes</button>
            </div>
            <div style="margin-bottom:10px">
              <label class="field-lbl" for="wifiSelect">Rede Wi-Fi</label>
              <select id="wifiSelect" style="width:100%"><option value="">Toque em "Buscar redes"</option></select>
            </div>
            <div class="btn-row">
              <input id="wifiPass" type="password" placeholder="Senha da rede (vazio se aberta)" style="flex:1;min-width:140px">
              <button class="btn primary sm" onclick="withLoading(this, connectWifi)">Conectar</button>
            </div>
          </div>

          <div class="card">
            <div class="card-head">
              <div>
                <h2 class="card-title">GPU Vulkan (multi-GPU)</h2>
                <p class="card-sub">Escolha qual GPU o macOS usa ao iniciar</p>
              </div>
            </div>
            <div class="btn-row">
              <select id="vkIcdSelect" style="flex:1"></select>
              <button class="btn primary sm" onclick="withLoading(this, saveGpuIcd)">Aplicar</button>
            </div>
            <div class="note" style="margin-top:10px;font-size:.78rem;color:var(--muted)">
              Ideal em PCs com iGPU + placa dedicada (ex.: Ryzen 5600G + RTX 4060). Vale no próximo start da VM.
            </div>
          </div>

          <div class="card">
            <div class="card-head">
              <div>
                <h2 class="card-title">Segurança (PIN do painel)</h2>
                <p class="card-sub" id="pinStatusTxt">Sem PIN configurado</p>
              </div>
            </div>
            <div class="btn-row">
              <input id="newPinInput" type="password" placeholder="Novo PIN (mín. 4 chars)" style="flex:1;min-width:130px" inputmode="numeric">
              <button class="btn primary sm" onclick="setPin()">Salvar PIN</button>
              <button class="btn danger sm" id="removePinBtn" style="display:none" onclick="clearPin()">Remover</button>
            </div>
            <div class="note" style="margin-top:10px;font-size:.78rem;color:var(--muted)">
              Recuperação no SSH: <code>reimsbox --clear-pin &amp;&amp; sudo systemctl restart reims-panel</code>.
            </div>
          </div>

          <div class="card">
            <div class="card-head">
              <div>
                <h2 class="card-title">Ao cancelar o autoboot</h2>
                <p class="card-sub">Escolha o que abre na tela local (/dev/tty1)</p>
              </div>
            </div>
            <div class="btn-row" id="bootModeBtns">
              <button class="btn sm" data-bm="panel" onclick="setBootMode('panel')">Painel Visual</button>
              <button class="btn sm" data-bm="cli" onclick="setBootMode('cli')">CLI (reimsbox)</button>
              <button class="btn sm" data-bm="bash" onclick="setBootMode('bash')">Bash</button>
            </div>
            <div class="note" style="margin-top:10px;font-size:.78rem;color:var(--muted)">
              Com <strong>Painel Visual</strong>, o ReimsBox abre em tela cheia sem precisar de celular ou terminal.
            </div>
          </div>

          <div class="card">
            <div class="card-head">
              <div>
                <h2 class="card-title">Energia do Host</h2>
                <p class="card-sub">Reiniciar ou desligar o Debian diretamente</p>
              </div>
            </div>
            <div class="btn-row">
              <button class="btn sm" onclick="hostPower('reboot')">
                <svg class="ico-spin" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>
                Reiniciar host
              </button>
              <button class="btn danger sm" onclick="hostPower('poweroff')">
                <svg class="ico-pulse" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2v10"/><path d="M18.36 6.64a9 9 0 1 1-12.73 0"/></svg>
                Desligar host
              </button>
            </div>
          </div>
        </div>
      </section>

      <!-- LOGS -->
      <section id="tab-logs" class="section">
        <div class="card">
          <div class="card-head">
            <div>
              <h2 class="card-title">Diagnóstico &amp; Console</h2>
              <p class="card-sub">Acompanhe o resultado da última ação</p>
            </div>
            <div class="btn-row">
              <button class="btn sm" onclick="runAction('doctor')">Doctor</button>
              <button class="btn sm" onclick="runAction('vulkan')">Vulkan</button>
              <button class="btn sm" onclick="runAction('usb')">USB</button>
            </div>
          </div>
          <pre id="logOut">Nenhum log ainda.</pre>
        </div>
      </section>
    </main>
  </div>

  <!-- BOTTOM SHEET / MODAL EDITAR -->
  <div id="editBackdrop" class="backdrop" onclick="if(event.target===this) closeEdit()">
    <div class="modal">
      <div class="sheet-handle"></div>
      <div class="card-head">
        <div>
          <h2 class="card-title">Editar: <span id="editVmName"></span></h2>
          <p class="card-sub">Salva backup automático em vm.toml.bak</p>
        </div>
        <button class="btn sm icon-only" onclick="closeEdit()" aria-label="Fechar">✕</button>
      </div>
      <div class="form-2">
        <div>
          <label class="field-lbl" for="editCpus">CPUs</label>
          <input id="editCpus" type="number" min="1" max="32" inputmode="numeric">
        </div>
        <div>
          <label class="field-lbl" for="editRam">RAM (GB)</label>
          <input id="editRam" type="number" min="2" max="128" inputmode="numeric">
        </div>
      </div>
      <div class="form-2">
        <div>
          <label class="field-lbl" for="editRes">Resolução</label>
          <input id="editRes" type="text" placeholder="1920x1080">
        </div>
        <div>
          <label class="field-lbl" for="editBorderless">Sem bordas</label>
          <select id="editBorderless">
            <option value="true">Sim (tela cheia)</option>
            <option value="false">Não (janela)</option>
          </select>
        </div>
      </div>
      <div class="btn-row" style="margin-bottom:12px">
        <button class="btn primary" style="flex:1" onclick="saveEdit()">Salvar alterações</button>
        <button class="btn" onclick="ejectInstaller()">Ejetar</button>
        <button class="btn sm" onclick="if(editingVm) window.location='/api/vm/export?vm='+encodeURIComponent(editingVm)">Backup</button>
      </div>
      <div style="border-top:1px solid var(--border);padding-top:12px;margin-top:4px">
        <label class="field-lbl" for="resizeGb">Expandir disco (GB extras — VM desligada)</label>
        <div class="btn-row">
          <input id="resizeGb" type="number" min="1" max="500" value="20" inputmode="numeric" style="flex:1;min-width:90px">
          <button class="btn mint sm" onclick="resizeDisk()">+ Expandir</button>
        </div>
      </div>
      <div style="border-top:1px solid var(--border);padding-top:12px;margin-top:12px">
        <label class="field-lbl" for="snapName">Snapshots rápidos (VM desligada)</label>
        <div class="btn-row">
          <input id="snapName" type="text" placeholder="ex.: antes-update" style="flex:1;min-width:120px">
          <button class="btn sm" onclick="snapAction('create')">Criar</button>
        </div>
        <div id="snapList" class="snap-list"></div>
      </div>
      <div class="callout" style="margin-top:14px">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
        <div>Desligue a VM antes de editar, expandir disco ou restaurar snapshot. Backup em <code>vm.toml.bak</code>.</div>
      </div>
    </div>
  </div>

  <!-- CONFIRM BOTTOM SHEET (substitui confirm() nativo) -->
  <div id="confirmBackdrop" class="backdrop" style="z-index:90" onclick="if(event.target===this) resolveConfirm(false)">
    <div class="modal" style="max-width:390px">
      <div class="sheet-handle"></div>
      <h2 class="card-title" style="margin-bottom:8px" id="confirmTitle">Confirmar ação</h2>
      <p class="card-sub" style="font-size:.9rem;color:var(--text-2);margin-bottom:18px" id="confirmMsg"></p>
      <div class="btn-row">
        <button class="btn" style="flex:1" onclick="resolveConfirm(false)">Cancelar</button>
        <button class="btn primary" id="confirmOkBtn" style="flex:1" onclick="resolveConfirm(true)">Confirmar</button>
      </div>
    </div>
  </div>

  <!-- TOAST CONTAINER -->
  <div id="toastWrap" class="toast-wrap" aria-live="polite"></div>

  <!-- LOCK OVERLAY (quando PIN estiver ativo) -->
  <div id="lockOverlay" class="lock-overlay">
    <div class="lock-card">
      <h2 class="card-title" style="margin-bottom:6px">ReimsBox Bloqueado</h2>
      <p class="card-sub" style="margin-bottom:16px">Digite seu PIN para acessar o painel</p>
      <input id="loginPin" type="password" placeholder="PIN" inputmode="numeric" style="text-align:center;margin-bottom:12px" onkeydown="if(event.key==='Enter') doLogin()">
      <button class="btn primary" style="width:100%" onclick="doLogin()">Entrar</button>
    </div>
  </div>

  <script>
    const TITLES = {
      overview: ['ReimsBox', 'Visão em tempo real · Debian 13 + KVM + Vulkan'],
      vms: ['Máquinas Virtuais', 'Gerencie, ligue ou ajuste CPU, RAM e disco'],
      create: ['Criar Nova VM', 'Escolha o macOS (Sequoia ou Tahoe) e os recursos'],
      audio: ['Áudio & Equalizador', 'Perfis PipeWire, volume, latência, teste e EQ'],
      system: ['Sistema', 'Atualizações, GPU Vulkan, segurança e energia'],
      logs: ['Diagnóstico & Logs', 'reims-ctl doctor, Vulkan, USB e console ao vivo']
    };

    let selectedOs = 'sequoia';
    let vmFilter = 'all';
    let autoRefresh = true;
    let timerId = null;
    let lastVms = [];
    let editingVm = null;
    let slidersInit = false;

    function esc(s) {
      return String(s ?? '').replace(/[&<>"']/g, c => ({
        '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
      }[c]));
    }

    let _confirmRes = null;
    function askConfirm(msg, danger = false, title = 'Confirmar ação') {
      document.getElementById('confirmTitle').textContent = title;
      document.getElementById('confirmMsg').textContent = msg;
      const okBtn = document.getElementById('confirmOkBtn');
      okBtn.className = danger ? 'btn danger' : 'btn primary';
      okBtn.textContent = danger ? 'Confirmar' : 'Continuar';
      document.getElementById('confirmBackdrop').classList.add('open');
      return new Promise(res => { _confirmRes = res; });
    }
    function resolveConfirm(val) {
      document.getElementById('confirmBackdrop').classList.remove('open');
      if (_confirmRes) { _confirmRes(Boolean(val)); _confirmRes = null; }
    }

    async function withLoading(btn, fn) {
      if (btn && btn.classList) btn.classList.add('is-loading');
      try { return await fn(); }
      finally { if (btn && btn.classList) btn.classList.remove('is-loading'); }
    }

    function toast(msg, kind = 'ok', ms = 3600) {
      const wrap = document.getElementById('toastWrap');
      if (!wrap) return;
      const el = document.createElement('div');
      el.className = 'toast' + (kind === 'err' ? ' err' : (kind === 'warn' ? ' warn' : ''));
      const ico = kind === 'err' ? '✕' : (kind === 'warn' ? '!' : '✓');
      const col = kind === 'err' ? 'var(--coral)' : (kind === 'warn' ? 'var(--amber)' : 'var(--mint)');
      el.innerHTML = `<span style="color:${col};font-weight:800;line-height:1.3">${ico}</span><span style="flex:1;white-space:pre-line">${esc(msg)}</span>`;
      const dismiss = () => {
        el.classList.add('out');
        setTimeout(() => el.remove(), 220);
      };
      el.onclick = dismiss;
      wrap.appendChild(el);
      setTimeout(dismiss, ms);
    }

    function switchTab(id) {
      document.querySelectorAll('.nav-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === id));
      document.querySelectorAll('.section').forEach(s => s.classList.toggle('active', s.id === 'tab-' + id));
      const [t, sub] = TITLES[id] || TITLES.overview;
      document.getElementById('pageTitle').textContent = t;
      document.getElementById('pageSub').textContent = sub;
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    function selectOs(os) {
      selectedOs = os;
      document.querySelectorAll('.os-opt').forEach(el => el.classList.toggle('selected', el.dataset.os === os));
    }

    function setFilter(f) {
      vmFilter = f;
      document.querySelectorAll('.seg-btn').forEach(b => b.classList.toggle('active', b.dataset.filter === f));
      renderAllVms();
    }

    function toggleAuto() {
      autoRefresh = !autoRefresh;
      document.getElementById('autoToggle').classList.toggle('on', autoRefresh);
      if (autoRefresh) {
        refresh();
        startTimer();
      } else if (timerId) {
        clearInterval(timerId);
        timerId = null;
      }
    }

    function startTimer() {
      if (timerId) clearInterval(timerId);
      timerId = setInterval(() => { if (autoRefresh && !document.hidden) refresh(); }, 3000);
    }

    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && autoRefresh) refresh();
    });

    function filteredVms() {
      if (vmFilter === 'running') return lastVms.filter(v => v.running);
      if (vmFilter === 'stopped') return lastVms.filter(v => !v.running);
      return lastVms;
    }

    function renderVmList(vms, targetId) {
      const box = document.getElementById(targetId);
      if (!vms.length) {
        box.innerHTML = `<div class="empty">Nenhuma VM neste filtro ainda.</div>`;
        return;
      }
      box.innerHTML = vms.map(vm => {
        const pillCls = vm.running ? 'status-pill ok' : 'status-pill';
        const label = vm.running ? 'Rodando' : 'Parada';
        const isBoot = vm.name === bootVmName;
        return `
          <div class="vm-card">
            <div class="vm-head">
              <div>
                <div class="vm-name">${esc(vm.name)} ${isBoot ? '<span class="mini-badge ok" style="margin-left:6px;vertical-align:middle">Boot</span>' : ''}</div>
                <div class="vm-sub">${esc(vm.os_label || 'macOS VM')}</div>
              </div>
              <span class="${pillCls}"><span class="dot"></span>${label}</span>
            </div>
            <div class="vm-specs">
              <div class="spec-box"><div class="spec-k">CPUs</div><div class="spec-v">${esc(vm.cpus ?? 'Auto')}</div></div>
              <div class="spec-box"><div class="spec-k">RAM</div><div class="spec-v">${esc(vm.memory || 'Auto')}</div></div>
              <div class="spec-box"><div class="spec-k">Disco</div><div class="spec-v">${esc(vm.disk_used || 'N/D')}</div></div>
            </div>
            <div class="vm-actions">
              <button class="btn mint sm" ${vm.running ? 'disabled' : ''} onclick="runVmAction('start','${esc(vm.name)}')">Iniciar</button>
              <button class="btn danger sm" ${!vm.running ? 'disabled' : ''} onclick="runVmAction('stop','${esc(vm.name)}')">Parar</button>
              <button class="btn sm icon-only" onclick="openEdit('${esc(vm.name)}')" aria-label="Editar">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4Z"/></svg>
              </button>
            </div>
            ${!isBoot ? `<button class="btn sm" style="width:100%" onclick="setBootVm('${esc(vm.name)}')">Definir como boot padrão</button>` : ''}
          </div>`;
      }).join('');
    }

    function renderAllVms() {
      const f = filteredVms();
      renderVmList(f, 'overviewVms');
      renderVmList(f, 'vmCards');
    }

    function openEdit(name) {
      const vm = lastVms.find(v => v.name === name);
      if (!vm) return;
      editingVm = name;
      document.getElementById('editVmName').textContent = name;
      document.getElementById('editCpus').value = vm.cpus || 6;
      const m = String(vm.memory || '10').match(/\d+/);
      document.getElementById('editRam').value = m ? parseInt(m[0], 10) : 10;
      document.getElementById('editRes').value = vm.resolution || '1920x1080';
      document.getElementById('editBorderless').value = vm.borderless ? 'true' : 'false';
      document.getElementById('editBackdrop').classList.add('open');
      loadSnapshots(name);
    }

    async function loadSnapshots(vm) {
      const box = document.getElementById('snapList');
      box.innerHTML = '<div style="font-size:.78rem;color:var(--muted)">Carregando...</div>';
      const r = await fetch('/api/vm/snapshots?vm=' + encodeURIComponent(vm));
      const d = await r.json();
      const snaps = d.snapshots || [];
      if (!snaps.length) {
        box.innerHTML = '<div style="font-size:.78rem;color:var(--muted)">Nenhum snapshot ainda.</div>';
        return;
      }
      box.innerHTML = snaps.map(s => `
        <div class="snap-item">
          <span><strong>${esc(s.tag)}</strong> <span style="color:var(--muted)">${esc(s.size || '')}</span></span>
          <span class="btn-row" style="gap:5px">
            <button class="btn mint sm" style="min-height:28px;padding:0 9px;font-size:.74rem" onclick="snapAction('restore','${esc(s.tag)}')">Restaurar</button>
            <button class="btn danger sm" style="min-height:28px;padding:0 9px;font-size:.74rem" onclick="snapAction('delete','${esc(s.tag)}')">✕</button>
          </span>
        </div>`).join('');
    }

    async function snapAction(op, tagArg) {
      if (!editingVm) return;
      const tag = (tagArg || document.getElementById('snapName').value).trim();
      if (!tag) return toast('Informe um nome para o snapshot.', 'warn');
      if (op === 'restore' && !(await askConfirm(`Restaurar "${editingVm}" para o snapshot "${tag}"?`, true, 'Restaurar snapshot'))) return;
      if (op === 'delete' && !(await askConfirm(`Excluir o snapshot "${tag}"?`, true, 'Excluir snapshot'))) return;
      const r = await fetch('/api/vm/snapshot', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ vm: editingVm, op, tag })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Erro no snapshot', 'err');
      if (op === 'create') { document.getElementById('snapName').value = ''; toast(`Snapshot "${tag}" criado.`); }
      else if (op === 'restore') toast(`Snapshot "${tag}" restaurado.`);
      else toast(`Snapshot "${tag}" excluído.`, 'warn');
      loadSnapshots(editingVm);
    }

    async function setBootVm(name) {
      const r = await fetch('/api/autostart', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: true, boot_vm: name })
      });
      if (!r.ok) { const d = await r.json(); return toast(d.error || 'Erro', 'err'); }
      toast(`"${name}" definida como boot padrão.`);
      refresh();
    }

    async function loadWifi(rescan = false) {
      try {
        const r = await fetch('/api/wifi' + (rescan ? '?rescan=1' : ''));
        if (!r.ok) return;
        const d = await r.json();
        const st = document.getElementById('wifiStatusTxt');
        const sel = document.getElementById('wifiSelect');
        if (!d.available) {
          if (st) st.textContent = d.error || 'nmcli indisponível';
          if (sel) sel.innerHTML = '<option value="">NetworkManager não disponível</option>';
          return;
        }
        if (st) st.textContent = d.active_ssid ? `Conectado em: ${d.active_ssid}` : 'Nenhuma rede Wi-Fi conectada';
        const nets = d.networks || [];
        if (sel) {
          sel.innerHTML = nets.map(n =>
            `<option value="${esc(n.ssid)}" ${n.active ? 'selected' : ''}>${esc(n.ssid)} (${n.signal}%${n.security ? ' · ' + esc(n.security) : ' · aberta'})</option>`
          ).join('') || '<option value="">Nenhuma rede encontrada</option>';
        }
        if (rescan) toast(`${nets.length} rede(s) Wi-Fi encontrada(s).`);
      } catch (e) { console.error(e); }
    }

    async function connectWifi() {
      const ssid = document.getElementById('wifiSelect').value;
      const password = document.getElementById('wifiPass').value;
      if (!ssid) return toast('Selecione uma rede Wi-Fi.', 'warn');
      const r = await fetch('/api/wifi/connect', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ssid, password })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao conectar no Wi-Fi', 'err');
      document.getElementById('wifiPass').value = '';
      toast(d.message || `Conectado em "${ssid}"!`);
      loadWifi(false);
    }

    async function loadGpuIcds() {
      const r = await fetch('/api/gpu-icd');
      if (r.status === 401) return;
      const d = await r.json();
      const sel = document.getElementById('vkIcdSelect');
      const opts = [{ path: 'auto', label: 'Automático (padrão do sistema)' }].concat(d.icds || []);
      sel.innerHTML = opts.map(o =>
        `<option value="${esc(o.path)}" ${o.path === d.selected ? 'selected' : ''}>${esc(o.label)}</option>`
      ).join('');
    }

    async function saveGpuIcd() {
      const icd = document.getElementById('vkIcdSelect').value;
      const r = await fetch('/api/gpu-icd', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ icd })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Erro ao salvar GPU Vulkan', 'err');
      toast(d.message || 'GPU Vulkan salva!');
    }

    async function doLogin() {
      const pin = document.getElementById('loginPin').value;
      const r = await fetch('/api/auth/login', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin })
      });
      if (!r.ok) return toast('PIN incorreto.', 'err');
      document.getElementById('loginPin').value = '';
      document.getElementById('lockOverlay').classList.remove('open');
      toast('Bem-vindo ao ReimsBox!');
      refresh();
      loadGpuIcds();
    }

    async function setPin() {
      const pin = document.getElementById('newPinInput').value.trim();
      if (pin.length < 4) return toast('Use pelo menos 4 caracteres.', 'warn');
      const r = await fetch('/api/auth/set', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Erro ao salvar PIN', 'err');
      document.getElementById('newPinInput').value = '';
      toast('PIN ativado com sucesso!');
      refresh();
    }

    async function clearPin() {
      if (!(await askConfirm('Remover o PIN do painel web?', true, 'Remover PIN'))) return;
      const r = await fetch('/api/auth/set', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin: '' })
      });
      if (r.ok) { toast('PIN removido.', 'warn'); refresh(); }
    }

    function closeEdit() {
      editingVm = null;
      document.getElementById('editBackdrop').classList.remove('open');
    }

    async function saveEdit() {
      if (!editingVm) return;
      const cpus = parseInt(document.getElementById('editCpus').value, 10);
      const ram_gb = parseInt(document.getElementById('editRam').value, 10);
      const resolution = document.getElementById('editRes').value.trim();
      const borderless = document.getElementById('editBorderless').value === 'true';
      const r = await fetch('/api/vm/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ vm: editingVm, cpus, ram_gb, resolution, borderless })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Erro ao salvar vm.toml', 'err');
      toast('Configurações da VM salvas!');
      closeEdit();
      refresh();
    }

    async function ejectInstaller() {
      if (!editingVm) return;
      const r = await fetch('/api/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'eject', vm: editingVm })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao ejetar instalador', 'err');
      toast('Ejetando instalador...');
      closeEdit();
      switchTab('logs');
      refresh();
    }

    async function resizeDisk() {
      if (!editingVm) return;
      const add_gb = parseInt(document.getElementById('resizeGb').value, 10);
      if (!add_gb || add_gb < 1) return toast('Informe um valor válido em GB.', 'warn');
      if (!(await askConfirm(`Expandir o disco da VM "${editingVm}" em +${add_gb} GB?`, false, 'Expandir disco'))) return;
      const r = await fetch('/api/vm/resize', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ vm: editingVm, add_gb })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao expandir disco', 'err');
      toast(d.message || 'Disco expandido!', 'ok', 5000);
      closeEdit();
      refresh();
    }

    let eqEnabled = false;
    let audioMuted = false;
    const EQ_PRESETS = {
      flat: [0, 0, 0, 0, 0],
      notebook: [5, 3, 1, 3, 4],
      bass: [7, 4, 0, 1, 2],
      voice: [-2, 1, 5, 4, 0],
      cinema: [6, 2, -1, 3, 5]
    };

    function renderSpark(id, vals, maxVal = 100) {
      const el = document.getElementById(id);
      if (!el || !vals || vals.length < 2) { if (el) el.setAttribute('points', ''); return; }
      const w = 320, h = 50, pad = 3;
      const step = w / Math.max(1, vals.length - 1);
      const pts = vals.map((v, i) => {
        const clamped = Math.max(0, Math.min(maxVal, v));
        const x = (i * step).toFixed(1);
        const y = (h - pad - ((clamped / maxVal) * (h - pad * 2))).toFixed(1);
        return `${x},${y}`;
      }).join(' ');
      el.setAttribute('points', pts);
    }

    async function setQuantum(q) {
      const r = await fetch('/api/audio/latency', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ quantum: q })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao ajustar latência', 'err');
      toast(d.message || `Latência quantum ${q} aplicada!`);
      loadAudio();
    }

    function fmtDb(v) {
      const n = parseInt(v, 10) || 0;
      return (n > 0 ? '+' : '') + n + ' dB';
    }

    function applyPreset(name) {
      const vals = EQ_PRESETS[name] || EQ_PRESETS.flat;
      vals.forEach((v, i) => {
        document.getElementById('eq' + i).value = v;
        document.getElementById('eqDb' + i).textContent = fmtDb(v);
      });
      eqEnabled = name !== 'flat';
      document.getElementById('eqToggle').classList.toggle('on', eqEnabled);
    }

    let micFxEnabled = false;
    let micMuted = false;

    function toggleEqUi() {
      eqEnabled = !eqEnabled;
      document.getElementById('eqToggle').classList.toggle('on', eqEnabled);
    }

    function toggleMicFxUi() {
      micFxEnabled = !micFxEnabled;
      document.getElementById('micFxToggle').classList.toggle('on', micFxEnabled);
    }

    function onMicEngineChange() {
      const eng = document.getElementById('micEngineSelect').value;
      document.getElementById('micWebrtcOpts').style.display = eng === 'webrtc' ? 'flex' : 'none';
      document.getElementById('micLadspaBox').style.display = eng === 'rnnoise' ? 'block' : 'none';
    }

    async function loadAudio() {
      try {
        const r = await fetch('/api/audio');
        const d = await r.json();
        const pill = document.getElementById('audioStatusPill');
        const txt = document.getElementById('audioStatusTxt');
        if (!d.available) {
          pill.className = 'status-pill err';
          txt.textContent = d.error || 'pactl indisponível';
        } else {
          audioMuted = Boolean(d.muted);
          pill.className = audioMuted ? 'status-pill warn' : 'status-pill ok';
          txt.textContent = audioMuted ? 'Mutado' : 'Ativo';
          document.getElementById('volRange').value = d.volume ?? 100;
          document.getElementById('volVal').textContent = (d.volume ?? 100) + '%';
        }
        const sSel = document.getElementById('sinkSelect');
        sSel.innerHTML = (d.sinks || []).map(s =>
          `<option value="${esc(s.name)}" ${s.default ? 'selected' : ''}>${esc(s.label)}</option>`
        ).join('') || '<option value="">Nenhuma saída</option>';

        const pSel = document.getElementById('profileSelect');
        pSel.innerHTML = (d.profiles || []).map(p =>
          `<option value="${esc(p.card)}||${esc(p.name)}" ${p.active ? 'selected' : ''}>${esc(p.label)}</option>`
        ).join('') || '<option value="">Nenhum perfil</option>';

        const micPill = document.getElementById('micStatusPill');
        const micTxt = document.getElementById('micStatusTxt');
        if (!d.available) {
          micPill.className = 'status-pill err';
          micTxt.textContent = 'Indisponível';
        } else if (!(d.sources || []).length) {
          micPill.className = 'status-pill warn';
          micTxt.textContent = 'Sem microfone';
        } else {
          micMuted = Boolean(d.mic_muted);
          micPill.className = micMuted ? 'status-pill warn' : 'status-pill ok';
          micTxt.textContent = micMuted ? 'Mutado' : 'Ativo';
          document.getElementById('micVolRange').value = d.mic_volume ?? 100;
          document.getElementById('micVolVal').textContent = (d.mic_volume ?? 100) + '%';
        }
        const srcSel = document.getElementById('sourceSelect');
        srcSel.innerHTML = (d.sources || []).map(s =>
          `<option value="${esc(s.name)}" ${s.default ? 'selected' : ''}>${esc(s.label)}</option>`
        ).join('') || '<option value="">Nenhum microfone</option>';

        const plugins = d.plugins || { ladspa: [], lv2: [], vst: [], vst3: [], rnnoise_path: '' };
        const ladspaSel = document.getElementById('micLadspaSelect');
        const ladspaList = plugins.ladspa || [];
        ladspaSel.innerHTML = ladspaList.map(p =>
          `<option value="${esc(p.path)}">${esc(p.name)}</option>`
        ).join('') || '<option value="">Nenhum plugin LADSPA encontrado</option>';

        if (d.mic) {
          micFxEnabled = Boolean(d.mic.enabled);
          document.getElementById('micFxToggle').classList.toggle('on', micFxEnabled);
          document.getElementById('micEngineSelect').value = d.mic.engine || 'webrtc';
          document.getElementById('micNoiseChk').checked = d.mic.noise !== false;
          document.getElementById('micAecChk').checked = Boolean(d.mic.aec);
          document.getElementById('micAgcChk').checked = Boolean(d.mic.agc);
          if (d.mic.ladspa_path) ladspaSel.value = d.mic.ladspa_path;
          else if (plugins.rnnoise_path) ladspaSel.value = plugins.rnnoise_path;
          onMicEngineChange();
        }

        const totalPlugins = (plugins.ladspa || []).length + (plugins.lv2 || []).length + (plugins.vst || []).length + (plugins.vst3 || []).length;
        document.getElementById('pluginTotalBadge').textContent = String(totalPlugins);
        const parts = [];
        if ((plugins.ladspa || []).length) parts.push(`<strong>LADSPA (${plugins.ladspa.length}):</strong> ${plugins.ladspa.slice(0, 6).map(x => esc(x.name)).join(', ')}${plugins.ladspa.length > 6 ? ' ...' : ''}`);
        if ((plugins.lv2 || []).length) parts.push(`<strong>LV2 (${plugins.lv2.length}):</strong> ${plugins.lv2.slice(0, 6).map(x => esc(x.name)).join(', ')}${plugins.lv2.length > 6 ? ' ...' : ''}`);
        if ((plugins.vst || []).length) parts.push(`<strong>VST (${plugins.vst.length}):</strong> ${plugins.vst.slice(0, 6).map(x => esc(x.name)).join(', ')}${plugins.vst.length > 6 ? ' ...' : ''}`);
        if ((plugins.vst3 || []).length) parts.push(`<strong>VST3 (${plugins.vst3.length}):</strong> ${plugins.vst3.slice(0, 6).map(x => esc(x.name)).join(', ')}${plugins.vst3.length > 6 ? ' ...' : ''}`);
        document.getElementById('pluginSummary').innerHTML = parts.length
          ? parts.join('<br>')
          : 'Nenhum plugin LADSPA, LV2, VST ou VST3 encontrado nas pastas padrão (<code>/usr/lib/ladspa</code>, <code>~/.lv2</code>, <code>~/.vst</code>, <code>~/.vst3</code>).';

        if (d.eq) {
          eqEnabled = Boolean(d.eq.enabled);
          document.getElementById('eqToggle').classList.toggle('on', eqEnabled);
          (d.eq.gains || [0,0,0,0,0]).forEach((v, i) => {
            document.getElementById('eq' + i).value = v;
            document.getElementById('eqDb' + i).textContent = fmtDb(v);
          });
        }
        customPresets = d.custom_presets || {};
        renderPresets();
        const curQ = d.quantum || 256;
        document.querySelectorAll('#quantumBtns button').forEach(b => {
          b.classList.toggle('mint', parseInt(b.dataset.q, 10) === curQ);
        });
      } catch (e) {
        console.error(e);
      }
    }

    async function setMicVolume() {
      const volume = parseInt(document.getElementById('micVolRange').value, 10) || 0;
      await fetch('/api/audio/mic/volume', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ volume })
      });
      loadAudio();
    }

    async function toggleMicMute() {
      await fetch('/api/audio/mic/volume', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ toggle_mute: true })
      });
      loadAudio();
    }

    async function applySource() {
      const source = document.getElementById('sourceSelect').value;
      if (!source) return;
      const r = await fetch('/api/audio/source', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source })
      });
      const d = await r.json();
      if (!r.ok) toast(d.error || 'Falha ao trocar microfone', 'err');
      else toast('Microfone padrão alterado.');
      loadAudio();
    }

    async function saveMicFx() {
      const payload = {
        enabled: micFxEnabled,
        engine: document.getElementById('micEngineSelect').value,
        noise: document.getElementById('micNoiseChk').checked,
        aec: document.getElementById('micAecChk').checked,
        agc: document.getElementById('micAgcChk').checked,
        ladspa_path: document.getElementById('micLadspaSelect').value,
      };
      const r = await fetch('/api/audio/mic/fx', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao aplicar filtro de microfone', 'err');
      toast(d.message || 'Filtro de microfone aplicado!');
      setTimeout(loadAudio, 1200);
    }

    async function setVolume() {
      const volume = parseInt(document.getElementById('volRange').value, 10) || 0;
      await fetch('/api/audio/volume', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ volume })
      });
      loadAudio();
    }

    async function toggleMute() {
      await fetch('/api/audio/volume', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ toggle_mute: true })
      });
      loadAudio();
    }

    async function testSound() {
      const r = await fetch('/api/audio/test', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({})
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao testar áudio', 'err');
      toast(d.message || 'Som de teste enviado!');
    }

    async function applySink() {
      const sink = document.getElementById('sinkSelect').value;
      if (!sink) return;
      const r = await fetch('/api/audio/sink', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sink })
      });
      const d = await r.json();
      if (!r.ok) toast(d.error || 'Falha ao trocar saída', 'err');
      else toast('Saída de áudio alterada.');
      loadAudio();
    }

    async function applyProfile() {
      const raw = document.getElementById('profileSelect').value;
      if (!raw || !raw.includes('||')) return;
      const [card, profile] = raw.split('||');
      const r = await fetch('/api/audio/profile', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ card, profile })
      });
      const d = await r.json();
      if (!r.ok) toast(d.error || 'Falha ao trocar perfil', 'err');
      else toast('Perfil de áudio aplicado.');
      loadAudio();
    }

    async function saveEq() {
      const gains = [0,1,2,3,4].map(i => parseInt(document.getElementById('eq' + i).value, 10) || 0);
      const r = await fetch('/api/audio/eq', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: eqEnabled, gains })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao aplicar EQ', 'err');
      toast(d.message || 'Equalização aplicada!');
      setTimeout(loadAudio, 1200);
    }

    let customPresets = {};
    function renderPresets() {
      const row = document.getElementById('presetRow');
      const builtins = [
        ['flat', 'Flat'], ['notebook', 'Notebook'], ['bass', 'Graves'], ['voice', 'Voz'], ['cinema', 'Cinema']
      ].map(([k, lbl]) => `<button class="btn sm" onclick="applyPreset('${k}')">${lbl}</button>`);
      const customs = Object.entries(customPresets).map(([name, vals]) =>
        `<span class="preset-chip" onclick="applyCustomPreset('${esc(name)}')">${esc(name)}<span class="del-x" onclick="event.stopPropagation();deleteCustomPreset('${esc(name)}')">×</span></span>`
      );
      row.innerHTML = builtins.concat(customs).join('');
    }

    function applyCustomPreset(name) {
      const vals = customPresets[name];
      if (!vals) return;
      vals.forEach((v, i) => {
        document.getElementById('eq' + i).value = v;
        document.getElementById('eqDb' + i).textContent = fmtDb(v);
      });
      eqEnabled = true;
      document.getElementById('eqToggle').classList.toggle('on', true);
    }

    async function saveCustomPreset() {
      const name = document.getElementById('customPresetName').value.trim();
      if (!name) return toast('Informe um nome para o preset.', 'warn');
      const gains = [0,1,2,3,4].map(i => parseInt(document.getElementById('eq' + i).value, 10) || 0);
      const r = await fetch('/api/audio/eq/preset', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ op: 'save', name, gains })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Erro ao salvar preset', 'err');
      customPresets = d.presets || {};
      document.getElementById('customPresetName').value = '';
      renderPresets();
      toast(`Preset "${name}" salvo!`);
    }

    async function deleteCustomPreset(name) {
      const r = await fetch('/api/audio/eq/preset', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ op: 'delete', name })
      });
      const d = await r.json();
      if (r.ok) { customPresets = d.presets || {}; renderPresets(); }
    }

    function renderLaptopCard(bat, th) {
      const hasBat = bat && bat.present;
      const hasTh = th && ((th.choices && th.choices.length) || th.fan_rpm !== null);
      const wrapChip = document.getElementById('chipBatWrap');
      wrapChip.style.display = hasBat ? 'inline-flex' : 'none';
      if (hasBat) {
        document.getElementById('chipBat').textContent = `${bat.pct}%${bat.ac_online ? ' ⚡' : ''}`;
      }

      const card = document.getElementById('laptopCard');
      card.style.display = (hasBat || hasTh) ? 'block' : 'none';
      if (!hasBat && !hasTh) return;

      const batSec = document.getElementById('batSection');
      batSec.style.display = hasBat ? 'block' : 'none';
      if (hasBat) {
        document.getElementById('batPctTxt').textContent = `${bat.pct}%`;
        document.getElementById('batHealth').textContent = bat.health_pct ? `Saúde ${bat.health_pct}%` : '';
        const pill = document.getElementById('batPill');
        const stTxt = document.getElementById('batStatusTxt');
        const stMap = {
          'Charging': 'Carregando',
          'Discharging': 'Na bateria',
          'Full': 'Completa',
          'Not charging': 'Tomada'
        };
        stTxt.textContent = stMap[bat.status] || bat.status || (bat.ac_online ? 'Tomada' : 'Bateria');
        pill.className = bat.pct <= 20 && !bat.ac_online ? 'status-pill err' : (bat.ac_online ? 'status-pill ok' : 'status-pill warn');
        const stripe = document.getElementById('batStripe');
        stripe.style.width = bat.pct + '%';
        stripe.className = 'stripe-fill ' + (bat.pct <= 20 ? 'coral' : (bat.pct <= 45 ? '' : 'mint'));
        const limBox = document.getElementById('batLimitBox');
        limBox.style.display = bat.charge_limit !== null ? 'block' : 'none';
        if (bat.charge_limit !== null) {
          document.getElementById('laptopSub').textContent = `Limite atual: ${bat.charge_limit}%`;
        }
      }

      const rpmTxt = document.getElementById('fanRpmTxt');
      rpmTxt.textContent = (th && th.fan_rpm !== null) ? `${th.fan_rpm} RPM` : 'Controle automático (EC)';
      const pBtns = document.getElementById('profileBtns');
      const note = document.getElementById('thermalNote');
      const noteTxt = document.getElementById('thermalNoteTxt');
      const lblMap = {
        'low-power': 'Silencioso',
        'quiet': 'Silencioso',
        'balanced': 'Balanceado',
        'balanced-performance': 'Bal. Perf.',
        'performance': 'Performance'
      };
      if (th && th.choices && th.choices.length) {
        pBtns.innerHTML = th.choices.map(ch =>
          `<button class="btn sm ${ch === th.profile ? 'mint' : ''}" onclick="setThermalProfile('${esc(ch)}')">${esc(lblMap[ch] || ch)}</button>`
        ).join('');
        note.style.display = 'none';
      } else {
        pBtns.innerHTML = '';
        note.style.display = 'flex';
        noteTxt.innerHTML = 'A BIOS deste equipamento não expõe controle direto da ventoinha via <code>platform_profile</code>. Rode <code>scripts/enable-laptop-controls.sh</code> para verificar/liberar.';
      }
    }

    async function setThermalProfile(profile) {
      const r = await fetch('/api/power/profile', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ profile })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao mudar perfil térmico', 'err');
      toast(`Perfil térmico: ${profile}`);
      refresh();
    }

    async function setBatLimit(limit) {
      const r = await fetch('/api/battery/limit', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ limit })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao definir limite de carga', 'err');
      toast(`Limite de carga definido para ${limit}%.`);
      refresh();
    }

    let autostartEnabled = false;
    let autoCliEnabled = false;
    let bootVmName = 'mac';
    async function toggleAutostart() {
      const target = !autostartEnabled;
      const r = await fetch('/api/autostart', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: target })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao alterar autostart', 'err');
      toast(target ? 'Autostart ativado.' : 'Autostart desativado.', target ? 'ok' : 'warn');
      refresh();
    }

    async function toggleAutoCli() {
      const target = !autoCliEnabled;
      const r = await fetch('/api/auto-cli', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: target })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao alterar auto-CLI', 'err');
      toast(target ? 'Auto-CLI ativada.' : 'Auto-CLI desativada.', target ? 'ok' : 'warn');
      refresh();
    }

    async function hostPower(mode) {
      const label = mode === 'poweroff' ? 'DESLIGAR' : 'REINICIAR';
      if (!(await askConfirm(`Tem certeza que deseja ${label} o host Debian?`, true, 'Energia do host'))) return;
      const r = await fetch('/api/host/power', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha no comando de energia', 'err');
      toast(d.message || 'Comando enviado.', 'warn', 5000);
    }

    const IS_KIOSK = new URLSearchParams(location.search).get('kiosk') === '1';
    if (IS_KIOSK) {
      const kb = document.getElementById('kioskExitBtn');
      if (kb) kb.style.display = 'inline-flex';
    }

    async function setBootMode(mode) {
      const r = await fetch('/api/boot-mode', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Erro ao salvar modo de boot', 'err');
      toast(`Modo de boot alterado para: ${mode}`);
      refresh();
    }

    async function runVmAction(action, vm) {
      if (action === 'start' && IS_KIOSK) {
        toast(`Abrindo "${vm}" em tela cheia...`);
        setTimeout(() => { window.location.href = `reimsbox://launch-vm/${encodeURIComponent(vm)}`; }, 150);
        return;
      }
      const r = await fetch('/api/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, vm })
      });
      const d = await r.json();
      if (!r.ok) toast(d.error || 'Falha', 'err');
      else toast(action === 'start' ? `Iniciando "${vm}"...` : `Parando "${vm}"...`);
      refresh();
    }

    async function runAction(action) {
      const r = await fetch('/api/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action })
      });
      const d = await r.json();
      if (!r.ok) toast(d.error || 'Falha', 'err');
      else toast(`Executando ${action}...`);
      refresh();
    }

    async function createVm() {
      const vm = document.getElementById('vmName').value.trim() || 'mac';
      const cpus = parseInt(document.getElementById('cpus').value, 10) || 6;
      const ram_gb = parseInt(document.getElementById('ramGb').value, 10) || 10;
      const disk_gb = parseInt(document.getElementById('diskGb').value, 10) || 80;
      const r = await fetch('/api/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'create', vm, macos: selectedOs, cpus, ram_gb, disk_gb })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao criar VM', 'err');
      toast(`Criando VM "${vm}" (${selectedOs})...`);
      switchTab('logs');
      refresh();
    }

    async function refresh() {
      try {
        const r = await fetch('/api/status');
        if (r.status === 401) {
          document.getElementById('lockOverlay').classList.add('open');
          return;
        }
        document.getElementById('lockOverlay').classList.remove('open');
        const d = await r.json();

        lastVms = d.vms || [];
        bootVmName = d.boot_vm || 'mac';
        const pinOn = Boolean(d.pin_enabled);
        document.getElementById('pinStatusTxt').textContent = pinOn ? 'PIN ativado (protegido)' : 'Sem PIN configurado';
        document.getElementById('removePinBtn').style.display = pinOn ? 'inline-flex' : 'none';
        if (d.temps && d.temps.summary) {
          document.getElementById('chipTemp').textContent = d.temps.summary;
        }
        if (d.health) {
          document.getElementById('healthRow').innerHTML = d.health.map(h =>
            `<span class="status-pill ${h.ok ? 'ok' : 'err'}" style="padding:4px 10px;font-size:.73rem"><span class="dot"></span>${esc(h.label)}</span>`
          ).join('');
        }
        if (d.history) {
          renderSpark('sparkCpu', d.history.cpu, 100);
          renderSpark('sparkRam', d.history.ram, 100);
          renderSpark('sparkTemp', d.history.temp, 105);
        }
        renderLaptopCard(d.battery, d.thermal);
        const runningCnt = lastVms.filter(v => v.running).length;
        const stoppedCnt = lastVms.length - runningCnt;

        document.getElementById('cntAll').textContent = lastVms.length;
        document.getElementById('cntRun').textContent = runningCnt;
        document.getElementById('cntStop').textContent = stoppedCnt;
        document.getElementById('chipActive').textContent = `${runningCnt}/${lastVms.length}`;
        document.getElementById('chipRam').textContent = `${d.ram.pct}%`;
        document.getElementById('chipDisk').textContent = `${d.disk.pct}%`;
        document.getElementById('chipKernel').textContent = String(d.kernel).split('-')[0];
        document.getElementById('chipEngine').textContent = d.reims_available ? 'reims-ctl' : 'ausente';
        document.getElementById('chipEngineDot').style.background = d.reims_available ? 'var(--mint)' : 'var(--coral)';
        document.getElementById('sideDot').className = d.reims_available ? 'engine-dot ok' : 'engine-dot err';
        const sLbl = document.getElementById('sideStatusLbl');
        if (sLbl) sLbl.textContent = d.reims_available ? 'reims-ctl pronto' : 'reims-ctl ausente';

        document.getElementById('heroHost').textContent = d.hostname;
        document.getElementById('heroGpu').textContent = `${d.gpu_name || 'GPU N/D'} · ${d.cpu_count} threads`;
        autostartEnabled = Boolean(d.autostart);
        autoCliEnabled = Boolean(d.auto_cli);
        document.getElementById('autostartToggle').classList.toggle('on', autostartEnabled);
        document.getElementById('autoCliToggle').classList.toggle('on', autoCliEnabled);
        const curBm = d.boot_mode || 'cli';
        document.querySelectorAll('#bootModeBtns button').forEach(b => {
          b.classList.toggle('mint', b.dataset.bm === curBm);
        });
        if (d.recommendation) {
          document.getElementById('hwTip').innerHTML =
            `<strong>Recomendado para este hardware:</strong> ${esc(d.recommendation.cpus)} CPUs · ${esc(d.recommendation.ram_gb)} GB RAM · ${esc(d.recommendation.os_note)}`;
        }

        // RAM striped bar
        document.getElementById('ramMeta').textContent = `${d.ram.used_gb} / ${d.ram.total_gb} GB`;
        document.getElementById('ramPctText').textContent = `${d.ram.pct}%`;
        document.getElementById('ramFreeText').textContent = `${d.ram.free_gb} GB livres`;
        document.getElementById('loadText').textContent = `Load: ${d.load_avg}`;
        const stripe = document.getElementById('ramStripe');
        stripe.style.width = d.ram.pct + '%';
        stripe.className = 'stripe-fill' + (d.ram.pct >= 85 ? ' coral' : (d.ram.pct < 55 ? ' mint' : ''));

        // CPU arc gauge (based on 1-min load / cpu_count)
        const load1 = parseFloat(String(d.load_avg).split('/')[0]) || 0;
        const cpuPct = Math.min(100, Math.round((load1 / Math.max(1, d.cpu_count)) * 100));
        document.getElementById('cpuArc').style.strokeDashoffset = String(235 - (235 * cpuPct / 100));
        const angle = -112 + (224 * cpuPct / 100);
        document.getElementById('cpuNeedle').setAttribute('transform', `rotate(${angle} 80 86)`);
        document.getElementById('cpuGaugeVal').textContent = `${cpuPct}%`;
        const cpuBadge = document.getElementById('cpuBadge');
        if (cpuPct >= 80) { cpuBadge.className = 'mini-badge err'; cpuBadge.textContent = 'Alto'; }
        else if (cpuPct >= 50) { cpuBadge.className = 'mini-badge'; cpuBadge.textContent = 'Médio'; }
        else { cpuBadge.className = 'mini-badge ok'; cpuBadge.textContent = 'OK'; }

        // Liquid disk gauge
        document.getElementById('liquidFill').style.height = Math.max(10, Math.min(92, d.disk.pct)) + '%';
        document.getElementById('diskFreeNum').textContent = `${d.disk.free_gb} GB`;
        document.getElementById('diskTotalSub').textContent = `de ${d.disk.total_gb} GB`;
        const dBadge = document.getElementById('diskBadge');
        dBadge.textContent = `${d.disk.pct}%`;
        dBadge.className = d.disk.pct >= 85 ? 'mini-badge err' : (d.disk.pct < 60 ? 'mini-badge ok' : 'mini-badge');
        const lowBox = document.getElementById('lowDiskAlert');
        if (d.disk.free_gb > 0 && d.disk.free_gb < 20) {
          lowBox.style.display = 'flex';
          document.getElementById('lowDiskTxt').innerHTML = `<strong>Pouco espaço em disco:</strong> apenas ${d.disk.free_gb} GB livres. Considere remover snapshots antigos.`;
        } else {
          lowBox.style.display = 'none';
        }

        if (!slidersInit && d.cpu_count) {
          slidersInit = true;
          const cEl = document.getElementById('cpus');
          const rEl = document.getElementById('ramGb');
          cEl.max = Math.max(2, d.cpu_count);
          const recC = Math.min(6, Math.max(2, Math.floor(d.cpu_count / 2)));
          cEl.value = recC;
          document.getElementById('cpusVal').textContent = recC + ' CPUs';

          rEl.max = Math.max(4, Math.floor(d.ram.total_gb));
          const recR = Math.min(12, Math.max(4, Math.floor(d.ram.total_gb * 0.65)));
          rEl.value = recR;
          document.getElementById('ramVal').textContent = recR + ' GB';
        }

        renderAllVms();
        const obCard = document.getElementById('onboardingCard');
        if (obCard) obCard.style.display = lastVms.length === 0 ? 'block' : 'none';
        document.getElementById('vmRaw').textContent = d.vm_list || 'Nenhuma VM listada.';
        document.getElementById('logOut').textContent = d.log || 'Nenhum log ainda.';

        const pill = document.getElementById('taskBadge');
        const txt = document.getElementById('taskText');
        if (d.task.running) {
          pill.className = 'status-pill warn';
          txt.textContent = d.task.name;
        } else if (d.task.exit_code === 0) {
          pill.className = 'status-pill ok';
          txt.textContent = `OK: ${d.task.name}`;
        } else if (d.task.exit_code !== null) {
          pill.className = 'status-pill err';
          txt.textContent = `Erro (${d.task.exit_code})`;
        } else {
          pill.className = 'status-pill';
          txt.textContent = 'Ocioso';
        }
      } catch (e) {
        console.error(e);
      }
    }

    let updateNotified = false;
    async function checkUpdate(force = false) {
      try {
        const r = await fetch('/api/system/update-check' + (force ? '?force=1' : ''));
        if (!r.ok) return;
        const d = await r.json();
        const verEl = document.getElementById('sysVersionTxt');
        const updBadge = document.getElementById('updBadge');
        if (verEl) {
          verEl.textContent = d.is_git
            ? `Commit ${d.current}` + (d.available ? ` · ${d.behind} atualização(ões) disponível(is)` : ' · Atualizado')
            : 'Instalação manual (clone via Git para atualizar pelo painel)';
        }
        if (updBadge) updBadge.style.display = d.available ? 'inline-flex' : 'none';
        if (d.available && (!updateNotified || force)) {
          updateNotified = true;
          toast(`Atualização disponível (${d.behind} commit${d.behind > 1 ? 's' : ''}): ${d.latest_msg || 'nova versão'}`, 'warn', 6500);
        } else if (force && d.is_git && !d.available) {
          toast('ReimsBox já está na última versão!');
        }
      } catch (e) { console.error(e); }
    }

    async function runReimsUpdate(withReims = false) {
      if (withReims && !(await askConfirm('Atualizar também o reims-ctl (pode recompilar o QEMU e levar alguns minutos)?', false, 'Atualizar reims-ctl'))) return;
      const r = await fetch('/api/system/update', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ with_reims: withReims })
      });
      const d = await r.json();
      if (!r.ok) return toast(d.error || 'Falha ao iniciar atualização', 'err');
      toast(d.message || 'Atualizando ReimsBox...', 'warn', 6000);
      setTimeout(() => location.reload(), 5500);
    }

    refresh();
    loadGpuIcds();
    checkUpdate(false);
    startTimer();
  </script>
</body>
</html>
"""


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


def get_host_health() -> list[dict[str, Any]]:
    rel = platform.release()
    m = re.match(r"^(\d+)\.(\d+)", rel)
    k_ok = bool(m and (int(m.group(1)), int(m.group(2))) >= (7, 2))
    kvm_ok = Path("/dev/kvm").exists()
    udma_ok = Path("/dev/udmabuf").exists()
    vk_ok = bool(list(Path("/usr/share/vulkan/icd.d").glob("*.json"))) if Path("/usr/share/vulkan/icd.d").exists() else False
    pw_ok = (_RUN_DIR / "pipewire-0").exists() or (_RUN_DIR / "pulse" / "native").exists()
    return [
        {"label": f"Kernel {rel.split('-')[0]}", "ok": k_ok},
        {"label": "KVM", "ok": kvm_ok},
        {"label": "udmabuf", "ok": udma_ok},
        {"label": "Vulkan", "ok": vk_ok},
        {"label": "PipeWire", "ok": pw_ok},
    ]


def get_load_avg() -> str:
    try:
        one, five, fifteen = os.getloadavg()
        return f"{one:.2f} / {five:.2f} / {fifteen:.2f}"
    except OSError:
        return "N/D"


_GPU_CACHE: dict[str, str] = {"name": ""}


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


def get_battery_info() -> dict[str, Any]:
    ps_dir = Path("/sys/class/power_supply")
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

    return {
        "present": True,
        "name": bat.name,
        "pct": pct,
        "status": _read_str("status"),
        "ac_online": ac_online,
        "health_pct": health_pct,
        "charge_limit": charge_limit,
    }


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


def set_quantum(quantum: int) -> tuple[bool, str]:
    if quantum not in (128, 256, 512, 1024):
        return False, "Quantum invalido (use 128, 256, 512 ou 1024)."
    min_q = max(64, quantum // 2)
    max_q = min(2048, quantum * 2)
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
    res = subprocess.run(
        ["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"],
        env=ENV, capture_output=True, text=True, timeout=15, check=False,
    )
    if res.returncode != 0:
        return False, f"Salvo, mas falhou ao reiniciar PipeWire: {(res.stderr or res.stdout).strip()}"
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


def _hash_pin(pin: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt), 100_000).hex()


def is_pin_enabled() -> bool:
    return AUTH_FILE.exists()


def verify_pin(pin: str) -> bool:
    if not AUTH_FILE.exists():
        return True
    try:
        data = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
        expected = str(data.get("hash", ""))
        salt = str(data.get("salt", ""))
        return hmac.compare_digest(_hash_pin(pin, salt), expected)
    except Exception:
        return False


def set_pin_value(pin: str) -> None:
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    if not pin:
        if AUTH_FILE.exists():
            AUTH_FILE.unlink()
        with SESSIONS_LOCK:
            SESSIONS.clear()
        return
    salt = secrets.token_hex(16)
    AUTH_FILE.write_text(json.dumps({"salt": salt, "hash": _hash_pin(pin, salt)}), encoding="utf-8")
    os.chmod(AUTH_FILE, 0o600)


def get_boot_mode() -> str:
    if BOOT_MODE_FILE.exists():
        val = BOOT_MODE_FILE.read_text(encoding="utf-8").strip().lower()
        if val in ("panel", "cli", "bash"):
            return val
    return "cli" if AUTO_CLI_FLAG.exists() else "bash"


def get_wifi_info(rescan: bool = False) -> dict[str, Any]:
    nmcli = shutil.which("nmcli", path=ENV["PATH"])
    if not nmcli:
        return {"available": False, "error": "Instale network-manager (nmcli)", "active_ssid": "", "networks": []}
    if rescan:
        run_quick([nmcli, "dev", "wifi", "rescan"], timeout=10)
    raw = run_quick([nmcli, "-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list"], timeout=10)
    best: dict[str, dict[str, Any]] = {}
    active_ssid = ""
    for line in raw.splitlines():
        parts = line.split(":")
        if len(parts) < 4:
            continue
        is_active = parts[0].strip().lower() == "yes"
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
    return {"available": True, "active_ssid": active_ssid, "networks": nets[:30]}


def connect_wifi_network(ssid: str, password: str) -> tuple[bool, str]:
    nmcli = shutil.which("nmcli", path=ENV["PATH"])
    if not nmcli:
        return False, "nmcli não encontrado (network-manager)"
    cmd = [nmcli, "dev", "wifi", "connect", ssid]
    if password:
        cmd += ["password", password]
    res = subprocess.run(cmd, env=ENV, capture_output=True, text=True, timeout=25, check=False)
    out = (res.stdout + res.stderr).strip()
    if res.returncode != 0:
        return False, out or "Falha ao conectar no Wi-Fi"
    return True, f"Conectado em '{ssid}'!"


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
        conf = f"""context.modules = [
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
    if enabled and any(g != 0 for g in gains):
        pactl = shutil.which("pactl", path=ENV["PATH"])
        if pactl:
            time.sleep(0.8)
            run_quick([pactl, "set-default-sink", "effect_input.reimsbox_eq"], timeout=4)
    return True, "Equalização aplicada e PipeWire reiniciado!"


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
      node.latency = 1024/48000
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


class PanelHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _is_authed(self) -> bool:
        if not is_pin_enabled():
            return True
        cookie_hdr = self.headers.get("Cookie", "")
        if not cookie_hdr:
            return False
        c = SimpleCookie()
        try:
            c.load(cookie_hdr)
        except Exception:
            return False
        morsel = c.get("reimsbox_sid")
        if not morsel:
            return False
        with SESSIONS_LOCK:
            return morsel.value in SESSIONS

    def _read_json(self) -> dict[str, Any] | None:
        length = int(self.headers.get("Content-Length", "0"))
        try:
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return None

    def do_GET(self) -> None:  # noqa: N802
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
            svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'
                '<rect width="128" height="128" rx="28" fill="#141517"/>'
                '<rect x="52" y="28" width="24" height="72" rx="6" fill="#e9f59d"/>'
                '<rect x="28" y="52" width="72" height="24" rx="6" fill="#e9f59d"/>'
                '</svg>'
            ).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(svg)))
            self.end_headers()
            self.wfile.write(svg)
            return

        if path in ("/", "/index.html"):
            raw_html = HTML_PAGE.encode("utf-8")
            accept_enc = self.headers.get("Accept-Encoding", "")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            if "gzip" in accept_enc:
                body = _HTML_GZIP
                self.send_header("Content-Encoding", "gzip")
            else:
                body = raw_html
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if not self._is_authed():
            self.send_json({"error": "PIN obrigatório"}, status=HTTPStatus.UNAUTHORIZED)
            return

        if path == "/api/system/update-check":
            force = "force=1" in parsed.query
            self.send_json(check_reimsbox_update(force=force))
            return

        if path == "/api/gpu-icd":
            self.send_json(list_vulkan_icds())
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
        path = urlparse(self.path).path
        body = self._read_json()
        if body is None:
            self.send_json({"error": "JSON inválido"}, status=HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/auth/login":
            pin = str(body.get("pin", ""))
            if not verify_pin(pin):
                self.send_json({"error": "PIN incorreto"}, status=HTTPStatus.UNAUTHORIZED)
                return
            sid = secrets.token_urlsafe(24)
            with SESSIONS_LOCK:
                SESSIONS.add(sid)
            raw = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Set-Cookie", f"reimsbox_sid={sid}; Path=/; HttpOnly; SameSite=Lax")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if not self._is_authed():
            self.send_json({"error": "PIN obrigatório"}, status=HTTPStatus.UNAUTHORIZED)
            return

        if path == "/api/auth/set":
            pin = str(body.get("pin", "")).strip()
            if pin and len(pin) < 4:
                self.send_json({"error": "Use pelo menos 4 caracteres"}, status=HTTPStatus.BAD_REQUEST)
                return
            set_pin_value(pin)
            if pin:
                sid = secrets.token_urlsafe(24)
                with SESSIONS_LOCK:
                    SESSIONS.add(sid)
                raw = json.dumps({"ok": True, "pin_enabled": True}).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Set-Cookie", f"reimsbox_sid={sid}; Path=/; HttpOnly; SameSite=Lax")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_json({"ok": True, "pin_enabled": False})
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
            self.send_json({"ok": True, "profile": profile})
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

        if path == "/api/system/update":
            upd_script = str(Path(__file__).resolve().parent.parent / "scripts" / "update.sh")
            with_reims = bool(body.get("with_reims", False))
            cmd = ["bash", upd_script] + (["--reims"] if with_reims else [])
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


_HTML_GZIP = gzip.compress(HTML_PAGE.encode("utf-8"), compresslevel=6)


def main() -> None:
    server = ThreadingHTTPServer((BIND, PORT), PanelHandler)
    print(f"Reims-Book panel listening on http://{BIND}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
