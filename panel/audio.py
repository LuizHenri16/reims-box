#!/usr/bin/env python3
"""PipeWire audio, live 5-band EQ via pw-cli (#9), volume-keys mode (#10) & mic noise filter."""

from __future__ import annotations

import io
import json
import math
import re
import shutil
import struct
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Any, Callable

EQ_BANDS = [60, 250, 1000, 4000, 12000]
EQ_PRESETS: dict[str, list[float]] = {
    "flat": [0, 0, 0, 0, 0],
    "notebook": [5, 3, 1, 3, 4],
    "bass": [7, 4, 0, 1, 2],
    "voice": [-2, 1, 5, 4, 0],
    "cinema": [6, 2, -1, 3, 5],
}


def get_volume_keys_mode(cfg_dir: Path) -> str:
    vf = cfg_dir / "volume-keys-mode"
    if vf.is_file():
        try:
            val = vf.read_text(encoding="utf-8", errors="ignore").strip().lower()
            if val in ("macos", "host"):
                return val
        except OSError:
            pass
    return "macos"


def set_volume_keys_mode(
    mode: str,
    cfg_dir: Path,
    project_dir: Path,
    env: dict[str, str],
    sway_env: dict[str, str],
    which_fn: Callable[..., str | None] = shutil.which,
    run_fn: Callable[..., Any] = subprocess.run,
) -> tuple[bool, str]:
    clean = (mode or "").strip().lower()
    if clean not in ("macos", "host"):
        return False, "Modo inválido (use 'macos' ou 'host')."
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "volume-keys-mode").write_text(clean + "\n", encoding="utf-8")

    cfg_script = project_dir / "scripts" / "configure-display.sh"
    if cfg_script.is_file():
        run_fn(["bash", str(cfg_script), "--write-rc"], env=env, capture_output=True, text=True, timeout=8, check=False)

    reloaded = False
    sway_bin = which_fn("swaymsg", path=env.get("PATH", ""))
    if sway_bin and sway_env.get("SWAYSOCK"):
        res = run_fn([sway_bin, "reload"], env=sway_env, capture_output=True, text=True, timeout=4, check=False)
        reloaded = res.returncode == 0
    else:
        labwc_bin = which_fn("labwc", path=env.get("PATH", ""))
        if labwc_bin:
            res = run_fn([labwc_bin, "-r"], env=env, capture_output=True, text=True, timeout=4, check=False)
            reloaded = res.returncode == 0

    lbl = "PipeWire do Host (pactl)" if clean == "host" else "Passar direto ao macOS"
    suffix = " (aplicado ao vivo na sessão!)" if reloaded else " (aplicado na próxima sessão)."
    return True, f"Teclas de volume definidas para: {lbl}{suffix}"


def play_test_chime(env: dict[str, str], which_fn: Callable[..., str | None] = shutil.which) -> tuple[bool, str]:
    """Gera um chime estereo suave (0.45s, C5 -> E5 -> G5) e toca via paplay/aplay."""
    path_env = env.get("PATH", "")
    player = which_fn("paplay", path=path_env) or which_fn("aplay", path=path_env)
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
            env_amp = min(1.0, (t % 0.14) / 0.012) * math.exp(-7.0 * (t % 0.14 if t < 0.28 else max(0.0, t - 0.28)))
            val = int(max(-1.0, min(1.0, math.sin(2.0 * math.pi * freq * t) * 0.28 * env_amp)) * 32767)
            frames.extend(struct.pack("<hh", val, val))
        wf.writeframes(bytes(frames))
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tf.write(buf.getvalue())
            tmp_path = tf.name
        res = subprocess.run([player, tmp_path], env=env, capture_output=True, text=True, timeout=6, check=False)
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


def get_quantum(latency_conf: Path) -> int:
    if latency_conf.exists():
        try:
            m = re.search(r"default\.clock\.quantum\s*=\s*(\d+)", latency_conf.read_text(encoding="utf-8"))
            if m:
                return int(m.group(1))
        except OSError:
            pass
    return 256


def pin_pipewire_quantum(quantum: int, path_env: str, run_quick_fn: Callable[..., str], which_fn: Callable[..., str | None] = shutil.which) -> None:
    pw_meta = which_fn("pw-metadata", path=path_env)
    if pw_meta:
        run_quick_fn([pw_meta, "-n", "settings", "0", "clock.force-quantum", str(quantum)], timeout=4)
        run_quick_fn([pw_meta, "-n", "settings", "0", "clock.force-rate", "48000"], timeout=4)


def move_active_streams_to_sink(sink_name: str, path_env: str, run_quick_fn: Callable[..., str], which_fn: Callable[..., str | None] = shutil.which) -> None:
    pactl = which_fn("pactl", path=path_env)
    if not pactl:
        return
    run_quick_fn([pactl, "set-default-sink", sink_name], timeout=4)
    out = run_quick_fn([pactl, "list", "short", "sink-inputs"], timeout=4)
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0].isdigit():
            run_quick_fn([pactl, "move-sink-input", parts[0], sink_name], timeout=4)


def load_eq_state(eq_state_file: Path) -> dict[str, Any]:
    if eq_state_file.exists():
        try:
            data = json.loads(eq_state_file.read_text(encoding="utf-8"))
            gains = [max(-12, min(12, int(x))) for x in data.get("gains", [0, 0, 0, 0, 0])][:5]
            while len(gains) < 5:
                gains.append(0)
            return {"enabled": bool(data.get("enabled", False)), "gains": gains}
        except Exception:
            pass
    return {"enabled": False, "gains": [0, 0, 0, 0, 0]}


def find_reimsbox_eq_node_id(
    env: dict[str, str],
    which_fn: Callable[..., str | None] = shutil.which,
    run_fn: Callable[..., Any] = subprocess.run,
) -> int | None:
    """Locate active PipeWire filter-chain node ID for effect_input.reimsbox_eq (#9)."""
    path_env = env.get("PATH", "")
    pw_dump = which_fn("pw-dump", path=path_env)
    if pw_dump:
        try:
            res = run_fn([pw_dump], env=env, capture_output=True, text=True, timeout=3, check=False)
            if res.returncode == 0 and res.stdout.strip():
                items = json.loads(res.stdout)
                if isinstance(items, list):
                    for obj in items:
                        if not isinstance(obj, dict) or "Node" not in str(obj.get("type", "")):
                            continue
                        props = ((obj.get("info") or {}).get("props") or {}) if isinstance(obj.get("info"), dict) else {}
                        nname = str(props.get("node.name") or "")
                        ndesc = str(props.get("node.description") or "")
                        if nname == "effect_input.reimsbox_eq" or ndesc == "ReimsBox Equalizer":
                            return int(obj["id"])
        except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
            pass

    pw_cli = which_fn("pw-cli", path=path_env)
    if pw_cli:
        try:
            res = run_fn([pw_cli, "ls", "Node"], env=env, capture_output=True, text=True, timeout=3, check=False)
            if res.returncode == 0 and res.stdout:
                cur_id: int | None = None
                for line in res.stdout.splitlines():
                    m_id = re.match(r"^\s*id\s+(\d+)\s*,", line)
                    if m_id:
                        cur_id = int(m_id.group(1))
                        continue
                    if cur_id is not None and ("effect_input.reimsbox_eq" in line or "ReimsBox Equalizer" in line):
                        return cur_id
        except (OSError, subprocess.TimeoutExpired):
            pass
    return None


def try_apply_eq_live_pw_cli(
    gains: list[int],
    env: dict[str, str],
    which_fn: Callable[..., str | None] = shutil.which,
    run_fn: Callable[..., Any] = subprocess.run,
) -> bool:
    """Update eq_b1..eq_b5 Gain parameters in-place via pw-cli without restarting PipeWire (#9)."""
    pw_cli = which_fn("pw-cli", path=env.get("PATH", ""))
    if not pw_cli:
        return False
    node_id = find_reimsbox_eq_node_id(env, which_fn=which_fn, run_fn=run_fn)
    if node_id is None:
        return False
    params_parts = [f'"eq_b{idx + 1}:Gain" {float(g):.1f}' for idx, g in enumerate(gains[:5])]
    spa_arg = "{ params = [ " + " ".join(params_parts) + " ] }"
    try:
        res = run_fn(
            [pw_cli, "set-param", str(node_id), "Props", spa_arg],
            env=env,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def write_pipewire_eq(
    enabled: bool,
    gains: list[int],
    cfg_dir: Path,
    eq_state_file: Path,
    pipewire_eq_conf: Path,
    latency_conf: Path,
    env: dict[str, str],
    run_quick_fn: Callable[..., str],
    allow_live: bool = True,
    which_fn: Callable[..., str | None] = shutil.which,
    run_fn: Callable[..., Any] = subprocess.run,
) -> tuple[bool, str]:
    prev_had_conf = pipewire_eq_conf.is_file()
    want_active = bool(enabled and any(g != 0 for g in gains))

    cfg_dir.mkdir(parents=True, exist_ok=True)
    eq_state_file.write_text(
        json.dumps({"enabled": enabled, "gains": gains}, indent=2),
        encoding="utf-8",
    )
    pipewire_eq_conf.parent.mkdir(parents=True, exist_ok=True)
    q = get_quantum(latency_conf)

    if not want_active:
        if pipewire_eq_conf.exists():
            pipewire_eq_conf.unlink()
    else:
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
        pipewire_eq_conf.write_text(conf, encoding="utf-8")

    # Fast path (#9): if filter-chain is already active (or setting flat gains while active), update live via pw-cli!
    if allow_live and prev_had_conf and enabled:
        live_gains = gains if want_active else [0, 0, 0, 0, 0]
        if not want_active:
            # Keep conf removed only if user disabled EQ; if enabled with all-zero (Flat), live-zero avoids audio cut
            pass
        if want_active and try_apply_eq_live_pw_cli(live_gains, env, which_fn=which_fn, run_fn=run_fn):
            move_active_streams_to_sink("effect_input.reimsbox_eq", env.get("PATH", ""), run_quick_fn, which_fn=which_fn)
            return True, "Equalização atualizada ao vivo (sem corte de áudio)!"

    res = run_fn(
        ["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0:
        return False, f"Config salva, mas falhou ao reiniciar PipeWire: {(res.stderr or res.stdout).strip()}"
    time.sleep(0.8)
    pin_pipewire_quantum(q, env.get("PATH", ""), run_quick_fn, which_fn=which_fn)
    if want_active:
        move_active_streams_to_sink("effect_input.reimsbox_eq", env.get("PATH", ""), run_quick_fn, which_fn=which_fn)
    return True, f"Equalização aplicada (quantum {q} travado)!"


def set_quantum(
    quantum: int,
    cfg_dir: Path,
    eq_state_file: Path,
    pipewire_eq_conf: Path,
    latency_conf: Path,
    env: dict[str, str],
    run_quick_fn: Callable[..., str],
) -> tuple[bool, str]:
    if quantum not in (128, 256, 512, 1024):
        return False, "Quantum invalido (use 128, 256, 512 ou 1024)."
    min_q = max(64, quantum // 2)
    max_q = quantum
    latency_conf.parent.mkdir(parents=True, exist_ok=True)
    latency_conf.write_text(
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
    eq = load_eq_state(eq_state_file)
    if eq["enabled"] and any(g != 0 for g in eq["gains"]):
        return write_pipewire_eq(
            True,
            eq["gains"],
            cfg_dir=cfg_dir,
            eq_state_file=eq_state_file,
            pipewire_eq_conf=pipewire_eq_conf,
            latency_conf=latency_conf,
            env=env,
            run_quick_fn=run_quick_fn,
            allow_live=False,
        )
    res = subprocess.run(
        ["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0:
        return False, f"Salvo, mas falhou ao reiniciar PipeWire: {(res.stderr or res.stdout).strip()}"
    time.sleep(0.5)
    pin_pipewire_quantum(quantum, env.get("PATH", ""), run_quick_fn)
    return True, f"Latência ajustada para quantum {quantum}!"


def load_custom_presets(presets_file: Path) -> dict[str, list[int]]:
    if presets_file.exists():
        try:
            raw = json.loads(presets_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                out: dict[str, list[int]] = {}
                for k, v in raw.items():
                    if isinstance(v, list) and len(v) == 5:
                        out[str(k)[:24]] = [max(-12, min(12, int(x))) for x in v]
                return out
        except Exception:
            pass
    return {}


def save_custom_presets(presets: dict[str, list[int]], cfg_dir: Path, presets_file: Path) -> None:
    cfg_dir.mkdir(parents=True, exist_ok=True)
    presets_file.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")


def scan_audio_plugins(home: Path) -> dict[str, Any]:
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

    _scan("ladspa", [Path("/usr/lib/ladspa"), Path("/usr/lib/x86_64-linux-gnu/ladspa"), Path("/usr/local/lib/ladspa"), home / ".ladspa"], ".so", False)
    _scan("lv2", [Path("/usr/lib/lv2"), Path("/usr/local/lib/lv2"), home / ".lv2"], ".lv2", True)
    _scan("vst", [Path("/usr/lib/vst"), Path("/usr/local/lib/vst"), home / ".vst"], ".so", False)
    _scan("vst3", [Path("/usr/lib/vst3"), Path("/usr/local/lib/vst3"), home / ".vst3"], ".vst3", True)
    return results


def load_mic_state(mic_state_file: Path) -> dict[str, Any]:
    default = {
        "enabled": False,
        "engine": "webrtc",
        "noise": True,
        "aec": False,
        "agc": False,
        "ladspa_path": "",
    }
    if mic_state_file.exists():
        try:
            data = json.loads(mic_state_file.read_text(encoding="utf-8"))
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
    cfg_dir: Path,
    mic_state_file: Path,
    pipewire_mic_conf: Path,
    env: dict[str, str],
    run_quick_fn: Callable[..., str],
) -> tuple[bool, str]:
    eng = engine if engine in ("webrtc", "rnnoise") else "webrtc"
    if enabled and eng == "rnnoise":
        lp = Path(ladspa_path) if ladspa_path else Path("")
        if not ladspa_path or not lp.exists() or not lp.is_file():
            return False, "Plugin LADSPA (RNNoise) não encontrado. Instale librnnoise_ladspa.so ou use WebRTC nativo."
    if enabled and eng == "webrtc" and not (noise or aec or agc):
        return False, "Ative pelo menos uma opção (ruído, eco ou AGC) ou desligue o filtro."

    cfg_dir.mkdir(parents=True, exist_ok=True)
    mic_state_file.write_text(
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
    pipewire_mic_conf.parent.mkdir(parents=True, exist_ok=True)

    target_source = ""
    if not enabled:
        if pipewire_mic_conf.exists():
            pipewire_mic_conf.unlink()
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
        pipewire_mic_conf.write_text(conf, encoding="utf-8")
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
        pipewire_mic_conf.write_text(conf, encoding="utf-8")
        target_source = "reimsbox_mic_clean"

    res = subprocess.run(
        ["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0:
        return False, f"Config salva, mas falhou ao reiniciar PipeWire: {(res.stderr or res.stdout).strip()}"
    if target_source:
        pactl = shutil.which("pactl", path=env.get("PATH", ""))
        if pactl:
            time.sleep(0.8)
            run_quick_fn([pactl, "set-default-source", target_source], timeout=4)
        return True, f"Filtro de microfone ({eng.upper()}) aplicado e definido como padrão!"
    return True, "Filtro de microfone desativado e PipeWire reiniciado."


def get_audio_info(
    home: Path,
    cfg_dir: Path,
    eq_state_file: Path,
    presets_file: Path,
    mic_state_file: Path,
    latency_conf: Path,
    path_env: str,
    run_quick_fn: Callable[..., str],
    which_fn: Callable[..., str | None] = shutil.which,
) -> dict[str, Any]:
    pactl = which_fn("pactl", path=path_env)
    vol_keys = get_volume_keys_mode(cfg_dir)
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
            "eq": load_eq_state(eq_state_file),
            "mic": load_mic_state(mic_state_file),
            "plugins": scan_audio_plugins(home),
            "volume_keys_mode": vol_keys,
        }

    default_sink = run_quick_fn([pactl, "get-default-sink"], timeout=4).strip()
    vol_out = run_quick_fn([pactl, "get-sink-volume", "@DEFAULT_SINK@"], timeout=4)
    vol_m = re.search(r"(\d+)%", vol_out)
    volume = int(vol_m.group(1)) if vol_m else 100
    mute_out = run_quick_fn([pactl, "get-sink-mute", "@DEFAULT_SINK@"], timeout=4).lower()
    muted = "yes" in mute_out

    default_source = run_quick_fn([pactl, "get-default-source"], timeout=4).strip()
    mvol_out = run_quick_fn([pactl, "get-source-volume", "@DEFAULT_SOURCE@"], timeout=4)
    mvol_m = re.search(r"(\d+)%", mvol_out)
    mic_volume = int(mvol_m.group(1)) if mvol_m else 100
    mmute_out = run_quick_fn([pactl, "get-source-mute", "@DEFAULT_SOURCE@"], timeout=4).lower()
    mic_muted = "yes" in mmute_out

    sinks: list[dict[str, Any]] = []
    sinks_raw = run_quick_fn([pactl, "list", "sinks"], timeout=5)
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
    sources_raw = run_quick_fn([pactl, "list", "sources"], timeout=5)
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
    cards_raw = run_quick_fn([pactl, "list", "cards"], timeout=5)
    cur_card = ""
    active_prof = ""
    in_profiles = False
    card_profs: list[tuple[str, str]] = []

    def _flush_card() -> None:
        for pn, pd in card_profs:
            profiles.append({"card": cur_card, "name": pn, "label": pd, "active": pn == active_prof})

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
        "eq": load_eq_state(eq_state_file),
        "mic": load_mic_state(mic_state_file),
        "plugins": scan_audio_plugins(home),
        "custom_presets": load_custom_presets(presets_file),
        "quantum": get_quantum(latency_conf),
        "volume_keys_mode": vol_keys,
    }
