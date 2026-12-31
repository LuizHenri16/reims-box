#!/usr/bin/env python3
"""Physical backlight, EDID/DRM parser, Sway/wlr-randr multi-monitor & window focus."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable


def find_backlight_device(backlight_dir: Path) -> tuple[str, Path, Path] | None:
    if not backlight_dir.is_dir():
        return None
    candidates: list[tuple[int, str, Path, Path]] = []
    for d in sorted(backlight_dir.iterdir()):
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


def get_brightness_info(backlight_dir: Path) -> dict[str, Any]:
    dev = find_backlight_device(backlight_dir)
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


def set_brightness_pct(pct: int, backlight_dir: Path, project_dir: Path, env: dict[str, str]) -> tuple[bool, int, str]:
    dev = find_backlight_device(backlight_dir)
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
        script = project_dir / "scripts" / "brightness-control.sh"
        if script.is_file():
            res = subprocess.run(["bash", str(script), "set", str(clamped)], env=env, capture_output=True, text=True, timeout=4, check=False)
            if res.returncode == 0:
                return True, 200, (res.stdout.strip() or str(clamped))
        return False, 403, "Sem permissão de brilho. Rode reimsbox repair no host."
    except OSError as exc:
        return False, 500, str(exc)


def detect_connected_drm_connectors(drm_dir: Path) -> list[dict[str, Any]]:
    if not drm_dir.is_dir():
        return []
    edp: list[dict[str, Any]] = []
    ext: list[dict[str, Any]] = []
    for status_file in sorted(drm_dir.glob("card*-*/status")):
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


def load_display_cfg(display_cfg_file: Path) -> dict[str, Any]:
    if not display_cfg_file.is_file():
        return {}
    try:
        data = json.loads(display_cfg_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def parse_dtd(block: bytes) -> tuple[str, float] | None:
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


def parse_edid_modes(edid_path: Path) -> tuple[dict[str, list[float]], int | None]:
    """Extrai taxas de atualizacao (Hz) do EDID binario (base + CTA-861 + DisplayID)."""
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
        parsed = parse_dtd(desc)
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
                    parsed = parse_dtd(ext[pos : pos + 18])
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


def detect_sway_env(base_env: dict[str, str], run_dir: Path) -> dict[str, str]:
    env = base_env.copy()
    sock = env.get("SWAYSOCK", "")
    if sock and Path(sock).exists():
        return env
    if run_dir.is_dir():
        for cand in sorted(run_dir.glob("sway-ipc.*.sock")):
            if cand.exists():
                env["SWAYSOCK"] = str(cand)
                return env
    return env


def detect_wayland_env(base_env: dict[str, str], run_dir: Path) -> dict[str, str]:
    env = base_env.copy()
    if env.get("WAYLAND_DISPLAY"):
        return env
    if run_dir.is_dir():
        for sock in sorted(run_dir.glob("wayland-*")):
            if sock.name.endswith(".lock"):
                continue
            env["WAYLAND_DISPLAY"] = sock.name
            break
    return env


def parse_sway_outputs(outputs_json: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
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


def collect_sway_window_ids(tree: dict[str, Any]) -> list[int]:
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


def focus_primary_vm_window(
    path_env: str,
    senv: dict[str, str],
    which_fn: Callable[..., str | None] = shutil.which,
    run_fn: Callable[..., Any] = subprocess.run,
) -> tuple[bool, str]:
    sway_bin = which_fn("swaymsg", path=path_env)
    if not sway_bin or not senv.get("SWAYSOCK"):
        return False, "Sessão Sway (swaymsg) não está ativa; no labwc use Ctrl+Alt+Tab."
    try:
        proc = run_fn([sway_bin, "-t", "get_tree"], env=senv, capture_output=True, text=True, timeout=4, check=False)
        if proc.returncode != 0:
            return False, (proc.stderr or proc.stdout or "Falha ao consultar janelas do Sway.").strip()
        ids = collect_sway_window_ids(json.loads(proc.stdout))
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return False, f"Erro ao consultar Sway: {exc}"
    if not ids:
        return False, "Nenhuma janela aberta na sessão Sway."
    res = run_fn([sway_bin, f"[con_id={ids[0]}] focus"], env=senv, capture_output=True, text=True, timeout=4, check=False)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout or "Falha ao focar tela principal.").strip()
    return True, "Foco movido para a janela principal (Display 0)."


def parse_wlr_randr_outputs(wlr_text: str) -> dict[str, dict[str, Any]]:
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


def merge_edid_rates(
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
        edid_rates, edid_max_vfreq = parse_edid_modes(conn_dir / "edid")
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


def read_drm_modes(conn_dir: Path | None) -> list[str]:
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


def order_monitors_with_primary(monitors: list[dict[str, Any]], primary: str) -> list[dict[str, Any]]:
    if not primary:
        return list(monitors)
    prim = [m for m in monitors if m.get("name") == primary]
    rest = [m for m in monitors if m.get("name") != primary]
    return prim + rest if prim else list(monitors)


def filter_monitors_for_mode(monitors: list[dict[str, Any]], mode: str) -> tuple[list[dict[str, Any]], list[str]]:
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


def compute_monitor_layout_positions(
    monitors: list[dict[str, Any]],
    layout: str = "right",
    mode: str = "extend",
    primary: str = "",
) -> list[tuple[str, int, int]]:
    if not monitors:
        return []
    ordered = order_monitors_with_primary(monitors, primary)
    if mode == "mirror":
        return [(str(m["name"]), 0, 0) for m in ordered]
    active, _ = filter_monitors_for_mode(ordered, mode)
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
    else:
        x_cursor = pw
        for name, w, h in ext:
            raw.append((name, x_cursor, (ph - h) // 2))
            x_cursor += w

    min_x = min(x for _, x, _ in raw)
    min_y = min(y for _, _, y in raw)
    return [(name, x - min_x, y - min_y) for name, x, y in raw]


def pick_exact_mode_str(mon: dict[str, Any], target_res: str, target_hz: float | None) -> str | None:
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


def build_wlr_randr_args(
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
    ordered = order_monitors_with_primary(monitors, target_primary)
    _, disabled_names = filter_monitors_for_mode(ordered, target_mode)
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
        mode_differs = desired_res != cur_res or (
            desired_hz is not None and (cur_hz is None or abs(float(cur_hz) - desired_hz) > 0.5)
        )
        if (is_edited and (explicit_res is not None or explicit_hz is not None)) or not was_enabled or mode_differs:
            mode_str = pick_exact_mode_str(m, desired_res, desired_hz)
            if mode_str:
                cmd_args += ["--mode", mode_str]
        if (is_edited and explicit_scale is not None) or not was_enabled or abs(cur_scale - desired_scale) > 0.02:
            cmd_args += ["--scale", f"{desired_scale:g}"]
        if m_name in pos_map:
            px, py = pos_map[m_name]
            cmd_args += ["--pos", f"{px},{py}"]
    return cmd_args


def build_sway_output_cmds(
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
    ordered = order_monitors_with_primary(monitors, target_primary)
    _, disabled_names = filter_monitors_for_mode(ordered, target_mode)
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
            mode_str = pick_exact_mode_str(m, desired_res, desired_hz)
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


def get_display_info(
    drm_conns: list[dict[str, Any]],
    display_cfg_file: Path,
    path_env: str,
    host_model: str,
    detect_sway_env_fn: Callable[[], dict[str, str]],
    detect_wayland_env_fn: Callable[[], dict[str, str]],
    which_fn: Callable[..., str | None] = shutil.which,
    run_fn: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    cfg = load_display_cfg(display_cfg_file)
    saved_layout = str(cfg.get("layout") or "right").strip().lower()
    if saved_layout not in ("above", "below", "left", "right"):
        saved_layout = "right"
    saved_mode = str(cfg.get("mode") or "extend").strip().lower()
    if saved_mode not in ("extend", "mirror", "internal", "external"):
        saved_mode = "extend"
    saved_outputs = cfg.get("outputs") if isinstance(cfg.get("outputs"), dict) else {}
    saved_primary = str(cfg.get("primary") or "").strip()

    sway_bin = which_fn("swaymsg", path=path_env)
    senv = detect_sway_env_fn()
    sway_active = False
    wlr_bin = which_fn("wlr-randr", path=path_env)
    wlr_available = bool(wlr_bin or sway_bin)
    wlr_active = False
    wlr_outputs: dict[str, dict[str, Any]] = {}
    if sway_bin and senv.get("SWAYSOCK"):
        try:
            proc = run_fn([sway_bin, "-t", "get_outputs"], env=senv, capture_output=True, text=True, timeout=4, check=False)
            if proc.returncode == 0 and proc.stdout.strip():
                parsed_sway = parse_sway_outputs(json.loads(proc.stdout))
                if parsed_sway:
                    sway_active = True
                    wlr_active = True
                    wlr_outputs = parsed_sway
        except (FileNotFoundError, subprocess.TimeoutExpired, ValueError):
            pass
    if not sway_active and wlr_bin:
        wenv = detect_wayland_env_fn()
        if wenv.get("WAYLAND_DISPLAY"):
            try:
                proc = run_fn([wlr_bin], env=wenv, capture_output=True, text=True, timeout=4, check=False)
                out = proc.stdout if proc.returncode == 0 else ""
            except (FileNotFoundError, subprocess.TimeoutExpired):
                out = ""
            if out:
                wlr_active = True
                wlr_outputs = parse_wlr_randr_outputs(out)

    drm_by_name: dict[str, dict[str, Any]] = {str(c["name"]): c for c in drm_conns}
    ordered_names = [str(c["name"]) for c in drm_conns]
    for wn in wlr_outputs:
        if wn not in ordered_names:
            ordered_names.append(wn)

    if saved_primary not in ordered_names:
        saved_primary = ordered_names[0] if ordered_names else ""

    monitors: list[dict[str, Any]] = []
    for name in ordered_names:
        c_dir = drm_by_name.get(name, {}).get("dir")
        resolutions = read_drm_modes(c_dir)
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
        rates, src, max_vfreq = merge_edid_rates(c_dir, resolutions, hz_by_res, target_res, native_res)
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

    active_mons, disabled_names = filter_monitors_for_mode(
        order_monitors_with_primary(monitors, saved_primary), saved_mode
    )
    pos_map = {n: (px, py) for n, px, py in compute_monitor_layout_positions(active_mons, saved_layout, saved_mode, saved_primary)}
    for m in monitors:
        m["enabled_in_mode"] = m["name"] not in disabled_names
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
        "host_model": host_model,
    }


def apply_display_cfg(
    resolution: str | None,
    refresh_hz: float | None,
    cfg_dir: Path,
    display_cfg_file: Path,
    autostart_vm_file: Path,
    project_dir: Path,
    env: dict[str, str],
    get_display_info_fn: Callable[[], dict[str, Any]],
    detect_sway_env_fn: Callable[[], dict[str, str]],
    detect_wayland_env_fn: Callable[[], dict[str, str]],
    which_fn: Callable[..., str | None] = shutil.which,
    run_fn: Callable[..., Any] = subprocess.run,
    layout: str | None = None,
    output: str | None = None,
    scale: float | None = None,
    mode: str | None = None,
    primary: str | None = None,
    vrr: bool | None = None,
) -> tuple[bool, str]:
    info = get_display_info_fn()
    monitors = info.get("monitors") or []
    existing_cfg = load_display_cfg(display_cfg_file)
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

    mode_auto_switched = False
    if mode is None and target_out and monitors:
        edited_any = target_res is not None or hz_num is not None or scale_num is not None or vrr is not None
        if edited_any:
            _, cur_disabled = filter_monitors_for_mode(order_monitors_with_primary(monitors, target_primary), target_mode)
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

    prim_info = next((m for m in monitors if m["name"] == target_primary), {})
    prim_cfg = outputs_cfg.get(target_primary, {})
    top_res = prim_cfg.get("resolution") or prim_info.get("resolution") or existing_cfg.get("resolution") or "1920x1080"
    top_hz = prim_cfg.get("refresh_hz") if prim_cfg.get("refresh_hz") not in (None, "") else existing_cfg.get("refresh_hz")
    if target_out == target_primary and hz_num is not None:
        top_hz = hz_num

    cfg_dir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "resolution": top_res,
        "layout": target_layout,
        "mode": target_mode,
        "primary": target_primary,
        "outputs": outputs_cfg,
    }
    if top_hz is not None:
        payload["refresh_hz"] = top_hz
    display_cfg_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    cfg_script = project_dir / "scripts" / "configure-display.sh"
    if cfg_script.is_file():
        boot_vm = autostart_vm_file.read_text(encoding="utf-8").strip() if autostart_vm_file.exists() else "mac"
        args = ["bash", str(cfg_script), "--write-rc"]
        if boot_vm and all(c.isalnum() or c in "-_" for c in boot_vm):
            args += ["--sync-vm", boot_vm]
        run_fn(args, env=env, check=False, timeout=8)

    applied_live = False
    live_error = ""
    path_env = env.get("PATH", "")
    sway_bin = which_fn("swaymsg", path=path_env)
    senv = detect_sway_env_fn()
    if sway_bin and senv.get("SWAYSOCK") and monitors:
        sway_cmds = build_sway_output_cmds(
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
            res = run_fn([sway_bin, scmd], env=senv, capture_output=True, text=True, timeout=6, check=False)
            if res.returncode != 0:
                all_ok = False
                errs.append((res.stderr or res.stdout or f"exit {res.returncode}").strip())
        if sway_cmds and all_ok:
            applied_live = True
        elif errs:
            live_error = "; ".join(errs)
    else:
        wlr_bin = which_fn("wlr-randr", path=path_env)
        wenv = detect_wayland_env_fn()
        if wlr_bin and wenv.get("WAYLAND_DISPLAY") and monitors:
            cmd_args = build_wlr_randr_args(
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
                res = run_fn(cmd_args, env=wenv, capture_output=True, text=True, timeout=6, check=False)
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
