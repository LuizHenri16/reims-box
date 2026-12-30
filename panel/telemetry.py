#!/usr/bin/env python3
"""Dedicated GPU, multi-fan, thermal zone, CPU & ZRAM telemetry (stdlib only)."""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

DRM_DIR = Path("/sys/class/drm")
HWMON_DIR = Path("/sys/class/hwmon")
THERMAL_DIR = Path("/sys/class/thermal")
CPU_DIR = Path("/sys/devices/system/cpu")
MEMINFO_PATH = Path("/proc/meminfo")
ZRAM_DIR = Path("/sys/block")

_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _read_int(path: Path) -> int | None:
    raw = _read_text(path)
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _parse_float_field(val: str) -> float | None:
    s = (val or "").strip()
    if not s or s.upper() in ("[N/A]", "N/A", "[NOT SUPPORTED]"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _parse_nvidia_smi_csv(output: str) -> list[dict[str, Any]]:
    gpus: list[dict[str, Any]] = []
    for line in (output or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 11:
            continue
        name = parts[0]
        util_gpu = _parse_float_field(parts[1])
        util_mem = _parse_float_field(parts[2])
        mem_used = _parse_float_field(parts[3])
        mem_total = _parse_float_field(parts[4])
        temp_c = _parse_float_field(parts[5])
        power_w = _parse_float_field(parts[6])
        power_lim = _parse_float_field(parts[7])
        clk_core = _parse_float_field(parts[8])
        clk_mem = _parse_float_field(parts[9])
        fan_pct = _parse_float_field(parts[10])
        vram_pct = round((mem_used / mem_total) * 100.0, 1) if (mem_used is not None and mem_total) else None
        gpus.append(
            {
                "vendor": "nvidia",
                "name": name or "NVIDIA GPU",
                "util_pct": round(util_gpu, 1) if util_gpu is not None else None,
                "mem_util_pct": round(util_mem, 1) if util_mem is not None else None,
                "vram_used_mb": int(round(mem_used)) if mem_used is not None else None,
                "vram_total_mb": int(round(mem_total)) if mem_total is not None else None,
                "vram_pct": vram_pct,
                "temp_c": int(round(temp_c)) if temp_c is not None else None,
                "power_w": round(power_w, 1) if power_w is not None else None,
                "power_limit_w": round(power_lim, 1) if power_lim is not None else None,
                "clock_mhz": int(round(clk_core)) if clk_core is not None else None,
                "mem_clock_mhz": int(round(clk_mem)) if clk_mem is not None else None,
                "fan_pct": int(round(fan_pct)) if fan_pct is not None else None,
                "fan_rpm": None,
            }
        )
    return gpus


def _read_amd_clock_mhz(dev_dir: Path) -> int | None:
    raw = _read_text(dev_dir / "pp_dpm_sclk")
    for line in raw.splitlines():
        if "*" in line:
            m = re.search(r"(\d+)\s*Mhz", line, re.IGNORECASE)
            if m:
                return int(m.group(1))
    return None


def _collect_sysfs_gpus(drm_dir: Path = DRM_DIR, fallback_name: str = "") -> list[dict[str, Any]]:
    gpus: list[dict[str, Any]] = []
    if not drm_dir.exists():
        return gpus
    for card in sorted(drm_dir.glob("card[0-9]*")):
        dev = card / "device"
        vendor = _read_text(dev / "vendor").lower()
        if vendor == "0x1002":
            util = _read_int(dev / "gpu_busy_percent")
            vram_u = _read_int(dev / "mem_info_vram_used")
            vram_t = _read_int(dev / "mem_info_vram_total")
            temp_c: int | None = None
            power_w: float | None = None
            fan_rpm: int | None = None
            fan_pct: int | None = None
            hwmon_root = dev / "hwmon"
            if hwmon_root.exists():
                for hm in sorted(hwmon_root.glob("hwmon*")):
                    t_raw = _read_int(hm / "temp1_input")
                    if t_raw and 1000 <= t_raw <= 125000:
                        temp_c = t_raw // 1000
                    p_raw = _read_int(hm / "power1_average") or _read_int(hm / "power1_input")
                    if p_raw and p_raw >= 0:
                        power_w = round(p_raw / 1_000_000.0, 1)
                    f_raw = _read_int(hm / "fan1_input")
                    if f_raw is not None and f_raw >= 0:
                        fan_rpm = f_raw
                    pwm = _read_int(hm / "pwm1")
                    if pwm is not None and 0 <= pwm <= 255:
                        fan_pct = int(round((pwm / 255.0) * 100))
                    break
            u_mb = int(vram_u // (1024 * 1024)) if vram_u is not None else None
            t_mb = int(vram_t // (1024 * 1024)) if vram_t is not None else None
            gpus.append(
                {
                    "vendor": "amd",
                    "name": fallback_name if (fallback_name and ("amd" in fallback_name.lower() or "radeon" in fallback_name.lower())) else f"AMD GPU ({card.name})",
                    "util_pct": float(util) if util is not None else None,
                    "mem_util_pct": None,
                    "vram_used_mb": u_mb,
                    "vram_total_mb": t_mb,
                    "vram_pct": round((u_mb / t_mb) * 100.0, 1) if (u_mb is not None and t_mb) else None,
                    "temp_c": temp_c,
                    "power_w": power_w,
                    "power_limit_w": None,
                    "clock_mhz": _read_amd_clock_mhz(dev),
                    "mem_clock_mhz": None,
                    "fan_pct": fan_pct,
                    "fan_rpm": fan_rpm,
                }
            )
        elif vendor == "0x8086":
            gt0 = card / "gt" / "gt0"
            cur_mhz = (
                _read_int(card / "gt_act_freq_mhz")
                or _read_int(gt0 / "rps_act_freq_mhz")
                or _read_int(card / "gt_cur_freq_mhz")
                or _read_int(gt0 / "rps_cur_freq_mhz")
            )
            max_mhz = (
                _read_int(card / "gt_max_freq_mhz")
                or _read_int(gt0 / "rps_max_freq_mhz")
                or _read_int(card / "gt_RP0_freq_mhz")
            )
            util_est = None
            if cur_mhz is not None and max_mhz and max_mhz > 0:
                util_est = round(min(100.0, (cur_mhz / max_mhz) * 100.0), 1)
            label = fallback_name if (fallback_name and "intel" in fallback_name.lower()) else f"Intel iGPU ({card.name})"
            gpus.append(
                {
                    "vendor": "intel",
                    "name": label,
                    "util_pct": None,
                    "freq_ratio_pct": util_est,
                    "mem_util_pct": None,
                    "vram_used_mb": None,
                    "vram_total_mb": None,
                    "vram_pct": None,
                    "temp_c": None,
                    "power_w": None,
                    "power_limit_w": None,
                    "clock_mhz": cur_mhz,
                    "max_clock_mhz": max_mhz,
                    "mem_clock_mhz": None,
                    "fan_pct": None,
                    "fan_rpm": None,
                }
            )
    return gpus


def collect_fans(hwmon_dir: Path = HWMON_DIR) -> list[dict[str, Any]]:
    fans: list[dict[str, Any]] = []
    if not hwmon_dir.exists():
        return fans
    for hm in sorted(hwmon_dir.glob("hwmon*")):
        sensor = _read_text(hm / "name") or hm.name
        for fin in sorted(hm.glob("fan*_input")):
            rpm = _read_int(fin)
            if rpm is None or rpm < 0:
                continue
            prefix = fin.name.replace("_input", "")
            label = _read_text(hm / f"{prefix}_label") or f"{sensor} {prefix}"
            fans.append({"sensor": sensor, "label": label, "rpm": rpm})
    return fans


def collect_sensors(hwmon_dir: Path = HWMON_DIR, thermal_dir: Path = THERMAL_DIR) -> list[dict[str, Any]]:
    sensors: list[dict[str, Any]] = []
    seen_labels: set[str] = set()
    if hwmon_dir.exists():
        for hm in sorted(hwmon_dir.glob("hwmon*")):
            sname = _read_text(hm / "name") or hm.name
            for tin in sorted(hm.glob("temp*_input")):
                raw = _read_int(tin)
                if raw is None:
                    continue
                deg = raw // 1000
                if not (5 <= deg <= 125):
                    continue
                prefix = tin.name.replace("_input", "")
                lbl = _read_text(hm / f"{prefix}_label")
                full_lbl = f"{sname}: {lbl}" if lbl else sname
                key = f"{full_lbl}:{deg}"
                if key in seen_labels:
                    continue
                seen_labels.add(key)
                sensors.append({"group": sname, "label": lbl or sname, "temp_c": deg})
    if not sensors and thermal_dir.exists():
        for z in sorted(thermal_dir.glob("thermal_zone*")):
            raw = _read_int(z / "temp")
            if raw is None:
                continue
            deg = raw // 1000
            if not (5 <= deg <= 125):
                continue
            tname = _read_text(z / "type") or z.name
            sensors.append({"group": "thermal", "label": tname, "temp_c": deg})
    # Show hottest sensors first, cap to 12 to keep UI clean
    sensors.sort(key=lambda s: s["temp_c"], reverse=True)
    return sensors[:12]


def collect_cpu_details(cpu_dir: Path = CPU_DIR) -> dict[str, Any]:
    freqs: list[int] = []
    governor = ""
    epp = ""
    if cpu_dir.exists():
        for f in sorted(cpu_dir.glob("cpu[0-9]*/cpufreq/scaling_cur_freq")):
            val = _read_int(f)
            if val and val > 0:
                freqs.append(val // 1000)  # kHz -> MHz
        governor = _read_text(cpu_dir / "cpu0" / "cpufreq" / "scaling_governor")
        epp = _read_text(cpu_dir / "cpu0" / "cpufreq" / "energy_performance_preference")
    avg_mhz = int(round(sum(freqs) / len(freqs))) if freqs else None
    max_mhz = max(freqs) if freqs else None
    min_mhz = min(freqs) if freqs else None
    turbo_off = _read_int(cpu_dir / "intel_pstate" / "no_turbo")
    amd_boost = _read_int(cpu_dir / "cpufreq" / "boost")
    boost_enabled: bool | None = None
    if turbo_off is not None:
        boost_enabled = turbo_off == 0
    elif amd_boost is not None:
        boost_enabled = amd_boost == 1
    return {
        "avg_mhz": avg_mhz,
        "min_mhz": min_mhz,
        "max_mhz": max_mhz,
        "governor": governor or None,
        "epp": epp or None,
        "boost": boost_enabled,
    }


def collect_swap_zram(meminfo_path: Path = MEMINFO_PATH, zram_dir: Path = ZRAM_DIR) -> dict[str, Any]:
    swap_total_kb = 0
    swap_free_kb = 0
    if meminfo_path.exists():
        for line in _read_text(meminfo_path).splitlines():
            if line.startswith("SwapTotal:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    swap_total_kb = int(parts[1])
            elif line.startswith("SwapFree:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    swap_free_kb = int(parts[1])
    swap_used_kb = max(0, swap_total_kb - swap_free_kb)
    zram_orig_mb: int | None = None
    zram_compr_mb: int | None = None
    if zram_dir.exists():
        for zr in sorted(zram_dir.glob("zram*")):
            mm = _read_text(zr / "mm_stat")
            parts = mm.split()
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                orig_b = int(parts[0])
                comp_b = int(parts[1])
                zram_orig_mb = (zram_orig_mb or 0) + (orig_b // (1024 * 1024))
                zram_compr_mb = (zram_compr_mb or 0) + (comp_b // (1024 * 1024))
    return {
        "swap_total_gb": round(swap_total_kb / (1024 * 1024), 1),
        "swap_used_gb": round(swap_used_kb / (1024 * 1024), 2),
        "swap_pct": int(round((swap_used_kb / swap_total_kb) * 100)) if swap_total_kb > 0 else 0,
        "zram_orig_mb": zram_orig_mb,
        "zram_compr_mb": zram_compr_mb,
    }


def get_full_telemetry(
    path_env: str | None = None,
    gpu_fallback_name: str = "",
    ttl: float = 3.0,
) -> dict[str, Any]:
    now = time.time()
    with _CACHE_LOCK:
        if _CACHE["data"] is not None and (now - _CACHE["ts"]) < ttl:
            return dict(_CACHE["data"])

    gpus: list[dict[str, Any]] = []
    nvidia_smi = shutil.which("nvidia-smi", path=path_env)
    if nvidia_smi:
        try:
            res = subprocess.run(
                [
                    nvidia_smi,
                    "--query-gpu=name,utilization.gpu,utilization.memory,memory.used,memory.total,temperature.gpu,power.draw,power.limit,clocks.gr,clocks.mem,fan.speed",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                gpus.extend(_parse_nvidia_smi_csv(res.stdout))
        except (OSError, subprocess.TimeoutExpired):
            pass

    for g in _collect_sysfs_gpus(fallback_name=gpu_fallback_name):
        # Avoid duplicating NVIDIA cards (vendor 0x10de is already skipped above)
        gpus.append(g)

    # Prefer dedicated GPU first for primary display
    gpus.sort(key=lambda g: 0 if g["vendor"] == "nvidia" else (1 if g["vendor"] == "amd" else 2))

    data = {
        "gpus": gpus,
        "fans": collect_fans(),
        "sensors": collect_sensors(),
        "cpu": collect_cpu_details(),
        "swap": collect_swap_zram(),
    }
    with _CACHE_LOCK:
        _CACHE["ts"] = now
        _CACHE["data"] = data
    return dict(data)
