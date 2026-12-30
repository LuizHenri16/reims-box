#!/usr/bin/env python3
"""Unit tests for ReimsBox panel backend helpers (stdlib unittest)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "panel"))

import app  # noqa: E402


def _make_dtd(pclk_10khz: int, h_act: int, h_blk: int, v_act: int, v_blk: int) -> bytes:
    b = bytearray(18)
    b[0] = pclk_10khz & 0xFF
    b[1] = (pclk_10khz >> 8) & 0xFF
    b[2] = h_act & 0xFF
    b[3] = h_blk & 0xFF
    b[4] = ((h_act >> 8) << 4) | (h_blk >> 8)
    b[5] = v_act & 0xFF
    b[6] = v_blk & 0xFF
    b[7] = ((v_act >> 8) << 4) | (v_blk >> 8)
    return bytes(b)


class TestEdidParser(unittest.TestCase):
    def test_base_dtd_and_range_limit(self) -> None:
        edid = bytearray(128)
        edid[0:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
        edid[54:72] = _make_dtd(14850, 1920, 280, 1080, 45)  # 1920x1080 @ 60Hz
        edid[72:76] = b"\x00\x00\x00\xfd"
        edid[76] = 0
        edid[77] = 48
        edid[78] = 180
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(edid)
            p = Path(tf.name)
        try:
            rates, max_v = app._parse_edid_modes(p)
        finally:
            p.unlink(missing_ok=True)
        self.assertEqual(rates.get("1920x1080"), [60.0])
        self.assertEqual(max_v, 180)

    def test_cta861_extension_dtd(self) -> None:
        edid = bytearray(256)
        edid[0:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
        edid[126] = 1  # 1 extension block
        # CTA-861 block at offset 128
        edid[128] = 0x02
        edid[129] = 0x03
        edid[130] = 4  # DTDs start at offset 4 within extension
        # 2560x1440 @ 144Hz approx (pclk = 586.00 MHz -> 58600)
        edid[132:150] = _make_dtd(58600, 2560, 160, 1440, 56)
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(edid)
            p = Path(tf.name)
        try:
            rates, _ = app._parse_edid_modes(p)
        finally:
            p.unlink(missing_ok=True)
        self.assertIn("2560x1440", rates)
        self.assertTrue(any(140.0 <= hz <= 148.0 for hz in rates["2560x1440"]))

    def test_invalid_edid_returns_empty(self) -> None:
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(b"not-an-edid")
            p = Path(tf.name)
        try:
            rates, max_v = app._parse_edid_modes(p)
        finally:
            p.unlink(missing_ok=True)
        self.assertEqual(rates, {})
        self.assertIsNone(max_v)


class TestVmHelpers(unittest.TestCase):
    def test_list_and_update_vm_toml(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vms_dir = Path(td)
            mac_dir = vms_dir / "mac"
            mac_dir.mkdir(parents=True)
            cfg = mac_dir / "vm.toml"
            cfg.write_text(
                '[vm]\nprofile = "sequoia"\ncpus = 6\nmemory_mib = 10240\n\n[display]\nresolution = "1920x1080"\nborderless = true\n',
                encoding="utf-8",
            )
            with patch.object(app, "VMS_DIR", vms_dir):
                vms = app.list_vms_structured("mac: running, pid 1234")
                self.assertEqual(len(vms), 1)
                self.assertEqual(vms[0]["name"], "mac")
                self.assertTrue(vms[0]["running"])
                if app.tomllib is not None:
                    self.assertEqual(vms[0]["cpus"], 6)
                    self.assertEqual(vms[0]["memory"], "10 GB")
                    self.assertEqual(vms[0]["resolution"], "1920x1080")
                    self.assertTrue(vms[0]["borderless"])

                ok, _ = app.update_vm_toml("mac", cpus=8, ram_gb=12, resolution="2560x1440", borderless=False)
                self.assertTrue(ok)
                updated = cfg.read_text(encoding="utf-8")
                self.assertIn("cpus = 8", updated)
                self.assertIn("memory_mib = 12288", updated)
                self.assertIn('resolution = "2560x1440"', updated)
                self.assertIn("borderless = false", updated)


class TestSetupStateAndApps(unittest.TestCase):
    def test_get_setup_state_from_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_file = root / "state.json"
            stages_dir = root / "stages"
            stages_dir.mkdir()
            done_marker = root / "firstboot.done"
            fail_marker = root / "firstboot.failed"
            log_file = root / "firstboot.log"
            state_file.write_text(
                json.dumps(
                    {
                        "status": "done",
                        "phase": "online-done",
                        "stages": [
                            {"key": "00-network", "label": "Rede", "status": "ok", "seconds": 2, "exit_code": 0},
                            {"key": "01-install", "label": "Install", "status": "ok", "seconds": 95, "exit_code": 0},
                            {"key": "02-setup-all", "label": "Setup", "status": "warn", "seconds": 12, "exit_code": 1},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            log_file.write_text("line1\nline2\n", encoding="utf-8")
            with (
                patch.object(app, "SETUP_STATE_FILE", state_file),
                patch.object(app, "SETUP_STAGES_DIR", stages_dir),
                patch.object(app, "FIRSTBOOT_DONE_MARKER", done_marker),
                patch.object(app, "FIRSTBOOT_FAILED_MARKER", fail_marker),
                patch.object(app, "FIRSTBOOT_LOG_FILE", log_file),
            ):
                st = app.get_setup_state()
            self.assertEqual(st["status"], "done")
            self.assertEqual(st["phase"], "online-done")
            self.assertEqual(len(st["stages"]), 3)
            self.assertEqual(st["stages"][2]["status"], "warn")
            self.assertIn("line2", st["log_tail"])

    def test_get_setup_state_manual_default(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch.object(app, "SETUP_STATE_FILE", root / "missing.json"),
                patch.object(app, "SETUP_STAGES_DIR", root / "stages"),
                patch.object(app, "FIRSTBOOT_DONE_MARKER", root / "missing.done"),
                patch.object(app, "FIRSTBOOT_FAILED_MARKER", root / "missing.failed"),
                patch.object(app, "FIRSTBOOT_LOG_FILE", root / "missing.log"),
            ):
                st = app.get_setup_state()
            self.assertEqual(st["status"], "manual")
            self.assertEqual(len(st["stages"]), 3)

    def test_apps_catalog(self) -> None:
        apps_bat = app.build_apps_catalog("10.0.2.2:8088", bat_present=True)
        self.assertEqual(len(apps_bat), 2)
        ids = [a["id"] for a in apps_bat]
        self.assertIn("reimsbox-battery", ids)
        self.assertIn("reimsbox-deskflow-bridge", ids)
        bat_app = next(a for a in apps_bat if a["id"] == "reimsbox-battery")
        self.assertTrue(bat_app["available_for_host"])
        self.assertIn("http://10.0.2.2:8088/api/apps/battery/install.sh", bat_app["install_cmd"])

        apps_desk = app.build_apps_catalog("192.168.1.10:8088", bat_present=False)
        bat_desk = next(a for a in apps_desk if a["id"] == "reimsbox-battery")
        df_desk = next(a for a in apps_desk if a["id"] == "reimsbox-deskflow-bridge")
        self.assertFalse(bat_desk["available_for_host"])
        self.assertTrue(df_desk["available_for_host"])

    def test_host_health_keys(self) -> None:
        health = app.get_host_health()
        labels = [h["label"] for h in health]
        for expected in ("KVM", "udmabuf", "Vulkan", "PipeWire", "zram", "NM"):
            self.assertIn(expected, labels)


class TestTerminalHelper(unittest.TestCase):
    def test_echo_cd_and_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with patch.object(app, "TERM_STATE", {"cwd": td, "history": []}):
                r1 = app.exec_terminal_command("echo reimsbox-ok")
                self.assertTrue(r1["ok"])
                self.assertEqual(r1["exit_code"], 0)
                self.assertEqual(r1["output"], "reimsbox-ok")

                sub = Path(td) / "sub"
                sub.mkdir()
                r2 = app.exec_terminal_command("cd sub")
                self.assertTrue(r2["ok"])
                self.assertEqual(Path(r2["cwd"]).resolve(), sub.resolve())

                r3 = app.exec_terminal_command("exit 7")
                self.assertTrue(r3["ok"])
                self.assertEqual(r3["exit_code"], 7)

                r4 = app.exec_terminal_command("clear")
                self.assertTrue(r4.get("clear"))

                r5 = app.exec_terminal_command("   ")
                self.assertFalse(r5["ok"])


class TestMultiMonitorHelpers(unittest.TestCase):
    def test_detect_connected_drm_connectors_orders_edp_first(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            drm = Path(td)
            dp = drm / "card1-DP-1"
            dp.mkdir()
            (dp / "status").write_text("connected\n", encoding="utf-8")
            (dp / "modes").write_text("2560x1440\n1920x1080\n", encoding="utf-8")
            edp = drm / "card1-eDP-1"
            edp.mkdir()
            (edp / "status").write_text("connected\n", encoding="utf-8")
            (edp / "modes").write_text("1920x1080\n", encoding="utf-8")
            hdmi = drm / "card1-HDMI-A-1"
            hdmi.mkdir()
            (hdmi / "status").write_text("disconnected\n", encoding="utf-8")

            orig_path = app.Path
            def fake_path(p: str):
                return drm if p == "/sys/class/drm" else orig_path(p)

            with patch.object(app, "Path", side_effect=fake_path):
                conns = app._detect_connected_drm_connectors()
            self.assertEqual([c["name"] for c in conns], ["eDP-1", "DP-1"])
            self.assertEqual([c["resolution"] for c in conns], ["1920x1080", "2560x1440"])

    def test_compute_monitor_layout_positions(self) -> None:
        mons = [
            {"name": "eDP-1", "resolution": "1920x1080"},
            {"name": "DP-1", "resolution": "2560x1440"},
        ]
        # Acima: DP-1 em (0,0) e eDP-1 centralizado abaixo em (320,1440)
        above = app.compute_monitor_layout_positions(mons, "above")
        self.assertEqual(above, [("eDP-1", 320, 1440), ("DP-1", 0, 0)])

        # Abaixo: eDP-1 em (320,0) e DP-1 em (0,1080)
        below = app.compute_monitor_layout_positions(mons, "below")
        self.assertEqual(below, [("eDP-1", 320, 0), ("DP-1", 0, 1080)])

        # Esquerda: DP-1 em (0,0) e eDP-1 em (2560,180)
        left = app.compute_monitor_layout_positions(mons, "left")
        self.assertEqual(left, [("eDP-1", 2560, 180), ("DP-1", 0, 0)])

        # Direita: eDP-1 em (0,180) e DP-1 em (1920,0)
        right = app.compute_monitor_layout_positions(mons, "right")
        self.assertEqual(right, [("eDP-1", 0, 180), ("DP-1", 1920, 0)])

        # Principal trocado para DP-1 no modo acima
        above_dp = app.compute_monitor_layout_positions(mons, "above", mode="extend", primary="DP-1")
        self.assertEqual(above_dp, [("DP-1", 0, 1080), ("eDP-1", 320, 0)])

        # Modo espelhar: ambos em (0,0)
        mirror = app.compute_monitor_layout_positions(mons, "right", mode="mirror")
        self.assertEqual(mirror, [("eDP-1", 0, 0), ("DP-1", 0, 0)])

        # Modo so interna / so externa
        internal = app.compute_monitor_layout_positions(mons, "right", mode="internal")
        self.assertEqual(internal, [("eDP-1", 0, 0)])
        external = app.compute_monitor_layout_positions(mons, "right", mode="external")
        self.assertEqual(external, [("DP-1", 0, 0)])

    def test_parse_wlr_randr_outputs(self) -> None:
        sample = """DP-1 "AOC Q27G4 (DP-1)"
  Enabled: yes
  Position: 1920,0
  Scale: 1.250000
  Modes:
    2560x1440 px, 60.000000 Hz (preferred, current)
    1920x1080 px, 120.000000 Hz
eDP-1 "BOE (eDP-1)"
  Enabled: yes
  Position: 0,0
  Scale: 1.000000
  Modes:
    1920x1080 px, 59.999001 Hz (preferred, current)
"""
        parsed = app._parse_wlr_randr_outputs(sample)
        self.assertIn("DP-1", parsed)
        self.assertIn("eDP-1", parsed)
        self.assertEqual(parsed["DP-1"]["current_res"], "2560x1440")
        self.assertEqual(parsed["DP-1"]["scale"], 1.25)
        self.assertEqual(parsed["DP-1"]["x"], 1920)
        self.assertIn(120.0, parsed["DP-1"]["hz_by_res"]["1920x1080"])
        self.assertIn((60.0, "59.999001"), parsed["eDP-1"]["raw_hz_by_res"]["1920x1080"])

    def test_scaled_layout_positions(self) -> None:
        mons = [
            {"name": "eDP-1", "resolution": "1920x1080", "scale": 1.5},
            {"name": "DP-1", "resolution": "2560x1440", "scale": 1.0},
        ]
        # eDP-1 logico: 1280x720; direita coloca DP-1 em x=1280
        right = app.compute_monitor_layout_positions(mons, "right")
        self.assertEqual(right, [("eDP-1", 0, 360), ("DP-1", 1280, 0)])

    def test_build_wlr_randr_args_surgical_and_exact_hz(self) -> None:
        monitors = [
            {
                "name": "eDP-1",
                "enabled": True,
                "resolution": "1920x1080",
                "resolutions": ["1920x1080"],
                "current_hz": 60.0,
                "hz_by_res": {"1920x1080": [60.0]},
                "raw_hz_by_res": {"1920x1080": [(60.0, "59.999001")]},
                "scale": 1.0,
            },
            {
                "name": "DP-1",
                "enabled": True,
                "resolution": "2560x1440",
                "resolutions": ["2560x1440", "1920x1080"],
                "current_hz": 60.0,
                "hz_by_res": {"2560x1440": [60.0], "1920x1080": [120.0, 60.0]},
                "raw_hz_by_res": {"2560x1440": [(60.0, "60.000000")], "1920x1080": [(120.0, "120.000000"), (60.0, "60.000000")]},
                "scale": 1.0,
            },
        ]
        # Editando apenas DP-1: nao deve reenviar --mode/--scale para eDP-1
        outs = {
            "eDP-1": {"resolution": "1920x1080", "refresh_hz": 60.0, "scale": 1.0},
            "DP-1": {"resolution": "1920x1080", "refresh_hz": 120.0, "scale": 1.0},
        }
        cmd = app._build_wlr_randr_args(
            "wlr-randr", monitors, outs, "eDP-1", "right", "extend", "DP-1", "1920x1080", 120.0, 1.0
        )
        edp_idx = cmd.index("eDP-1")
        dp_idx = cmd.index("DP-1")
        edp_slice = cmd[edp_idx:dp_idx]
        dp_slice = cmd[dp_idx:]
        self.assertNotIn("--mode", edp_slice)
        self.assertIn("1920x1080@120.000000Hz", dp_slice)

        # Editando eDP-1: preserva string decimal exata 59.999001Hz
        cmd2 = app._build_wlr_randr_args(
            "wlr-randr", monitors, outs, "eDP-1", "right", "extend", "eDP-1", "1920x1080", 60.0, 1.0
        )
        self.assertIn("1920x1080@59.999001Hz", cmd2)

    def test_apply_display_cfg_no_leak_auto_extend_and_error(self) -> None:
        fake_info = {
            "connector": "eDP-1",
            "primary": "eDP-1",
            "resolution": "1920x1080",
            "monitors": [
                {
                    "name": "eDP-1",
                    "enabled": True,
                    "resolution": "1920x1080",
                    "resolutions": ["1920x1080"],
                    "current_hz": 60.0,
                    "hz_by_res": {"1920x1080": [60.0]},
                    "raw_hz_by_res": {"1920x1080": [(60.0, "59.999001")]},
                    "scale": 1.0,
                },
                {
                    "name": "DP-1",
                    "enabled": False,
                    "resolution": "2560x1440",
                    "resolutions": ["2560x1440", "1920x1080"],
                    "current_hz": 60.0,
                    "hz_by_res": {"2560x1440": [60.0], "1920x1080": [120.0, 60.0]},
                    "raw_hz_by_res": {"2560x1440": [(60.0, "60.000000")], "1920x1080": [(120.0, "120.000000")]},
                    "scale": 1.0,
                },
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td)
            cfg_file = cfg_dir / "display.json"
            cfg_file.write_text(
                json.dumps({"resolution": "1920x1080", "layout": "above", "mode": "internal", "primary": "eDP-1", "outputs": {}}),
                encoding="utf-8",
            )
            fake_run_fail = type("Res", (), {"returncode": 1, "stdout": "", "stderr": "failed to apply configuration"})()
            with (
                patch.object(app, "CFG_DIR", cfg_dir),
                patch.object(app, "DISPLAY_CFG_FILE", cfg_file),
                patch.object(app, "get_display_info", return_value=fake_info),
                patch.object(app, "_detect_sway_env", return_value={}),
                patch.object(app, "_detect_wayland_env", return_value={"WAYLAND_DISPLAY": "wayland-0"}),
                patch.object(app.shutil, "which", side_effect=lambda name, **kw: "/usr/bin/wlr-randr" if name == "wlr-randr" else None),
                patch.object(app.subprocess, "run", return_value=fake_run_fail),
            ):
                ok, msg = app.apply_display_cfg("2560x1440", 120.0, output="DP-1", scale=1.0)
            saved = json.loads(cfg_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["resolution"], "1920x1080")
            self.assertEqual(saved["mode"], "extend")
            self.assertEqual(saved["outputs"]["DP-1"]["resolution"], "2560x1440")
            self.assertFalse(ok)
            self.assertIn("failed to apply configuration", msg)

    def test_sway_outputs_cmds_and_window_ids(self) -> None:
        sample = [
            {
                "name": "eDP-1",
                "active": True,
                "scale": 1.0,
                "rect": {"x": 0, "y": 0, "width": 1920, "height": 1080},
                "adaptive_sync_status": "disabled",
                "current_mode": {"width": 1920, "height": 1080, "refresh": 59999},
                "modes": [{"width": 1920, "height": 1080, "refresh": 59999}],
            },
            {
                "name": "DP-1",
                "active": True,
                "scale": 1.0,
                "rect": {"x": 1920, "y": 0, "width": 2560, "height": 1440},
                "adaptive_sync_status": "disabled",
                "current_mode": {"width": 2560, "height": 1440, "refresh": 60000},
                "modes": [
                    {"width": 2560, "height": 1440, "refresh": 60000},
                    {"width": 1920, "height": 1080, "refresh": 120000},
                ],
            },
        ]
        parsed = app._parse_sway_outputs(sample)
        self.assertEqual(parsed["eDP-1"]["raw_hz_by_res"]["1920x1080"], [(60.0, "59.999")])
        self.assertFalse(parsed["DP-1"]["vrr"])

        mons = [
            {"name": "eDP-1", "resolution": "1920x1080", "resolutions": ["1920x1080"], "current_hz": 60.0, "enabled": True, "scale": 1.0, "vrr": False, **parsed["eDP-1"]},
            {"name": "DP-1", "resolution": "2560x1440", "resolutions": ["2560x1440", "1920x1080"], "current_hz": 60.0, "enabled": True, "scale": 1.0, "vrr": False, **parsed["DP-1"]},
        ]
        outs = {
            "eDP-1": {"resolution": "1920x1080", "refresh_hz": 60.0, "scale": 1.0, "vrr": False},
            "DP-1": {"resolution": "1920x1080", "refresh_hz": 120.0, "scale": 1.0, "vrr": True},
        }
        cmds = app._build_sway_output_cmds(mons, outs, "eDP-1", "right", "extend", "DP-1", "1920x1080", 120.0, 1.0, True)
        edp_cmd = next(c for c in cmds if '"eDP-1"' in c)
        dp_cmd = next(c for c in cmds if '"DP-1"' in c)
        self.assertNotIn("mode ", edp_cmd)
        self.assertIn("mode 1920x1080@120Hz", dp_cmd)
        self.assertIn("adaptive_sync on", dp_cmd)

        tree = {"type": "root", "nodes": [{"type": "workspace", "nodes": [{"type": "con", "id": 101, "app_id": "reims-vgpu"}, {"type": "con", "id": 202, "app_id": "reims-vgpu"}]}]}
        self.assertEqual(app._collect_sway_window_ids(tree), [101, 202])


class TestReimsEngineInfo(unittest.TestCase):
    def test_prebuilt_nightly_detected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pre = root / "reims-ctl"
            (pre / "bin").mkdir(parents=True)
            ctl = pre / "bin" / "reims-ctl"
            ctl.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            (pre / "VERSION").write_text("2026-12-29.18e7a27\n", encoding="utf-8")
            (pre / "update-channel").write_text("nightly\n", encoding="utf-8")
            with (
                patch.object(app, "REIMS_PREBUILT_DIR", pre),
                patch.object(app, "REIMS_SRC_DIR", root / "missing-src"),
                patch.object(app.shutil, "which", return_value=str(ctl)),
            ):
                info = app.get_reims_engine_info(check_remote=False)
            self.assertTrue(info["installed"])
            self.assertEqual(info["active_mode"], "prebuilt")
            self.assertEqual(info["channel"], "nightly")
            self.assertEqual(info["version"], "2026-12-29.18e7a27")

    def test_source_and_missing_states(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "reims-vgpu"
            (src / ".git").mkdir(parents=True)
            with (
                patch.object(app, "REIMS_PREBUILT_DIR", root / "no-pre"),
                patch.object(app, "REIMS_SRC_DIR", src),
                patch.object(app.shutil, "which", return_value=None),
                patch.object(app, "run_quick", return_value="b6141d2"),
            ):
                info = app.get_reims_engine_info(check_remote=False)
            self.assertTrue(info["installed"])
            self.assertEqual(info["active_mode"], "source")
            self.assertEqual(info["source_commit"], "b6141d2")

            with (
                patch.object(app, "REIMS_PREBUILT_DIR", root / "no-pre"),
                patch.object(app, "REIMS_SRC_DIR", root / "no-src"),
                patch.object(app.shutil, "which", return_value=None),
            ):
                missing = app.get_reims_engine_info(check_remote=False)
            self.assertFalse(missing["installed"])
            self.assertEqual(missing["active_mode"], "missing")


class TestBrightnessScript(unittest.TestCase):
    def test_brightness_up_down_floor_and_raw_priority(self) -> None:
        import os
        import subprocess

        script = ROOT / "scripts" / "brightness-control.sh"
        with tempfile.TemporaryDirectory() as td:
            bl_root = Path(td)
            fw = bl_root / "acpi_video0"
            fw.mkdir()
            (fw / "type").write_text("firmware\n", encoding="utf-8")
            (fw / "max_brightness").write_text("100\n", encoding="utf-8")
            (fw / "brightness").write_text("50\n", encoding="utf-8")

            raw = bl_root / "intel_backlight"
            raw.mkdir()
            (raw / "type").write_text("raw\n", encoding="utf-8")
            (raw / "max_brightness").write_text("1000\n", encoding="utf-8")
            (raw / "brightness").write_text("500\n", encoding="utf-8")

            env = os.environ.copy()
            env["REIMS_BACKLIGHT_DIR"] = str(bl_root)

            r_get = subprocess.run(["bash", str(script), "get"], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(r_get.stdout.strip(), "50")

            r_up = subprocess.run(["bash", str(script), "up", "10"], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(r_up.stdout.strip(), "60")
            self.assertEqual((raw / "brightness").read_text(encoding="utf-8").strip(), "600")
            self.assertEqual((fw / "brightness").read_text(encoding="utf-8").strip(), "50")

            # Nao deixa apagar a tela abaixo de 5%
            r_set = subprocess.run(["bash", str(script), "set", "1"], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(r_set.stdout.strip(), "5")
            self.assertEqual((raw / "brightness").read_text(encoding="utf-8").strip(), "50")

    def test_panel_brightness_api_helpers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bl_root = Path(td)
            raw = bl_root / "intel_backlight"
            raw.mkdir()
            (raw / "type").write_text("raw\n", encoding="utf-8")
            (raw / "max_brightness").write_text("1000\n", encoding="utf-8")
            (raw / "brightness").write_text("400\n", encoding="utf-8")
            with patch.object(app, "BACKLIGHT_DIR", bl_root):
                info = app.get_brightness_info()
                self.assertTrue(info["present"])
                self.assertEqual(info["device"], "intel_backlight")
                self.assertEqual(info["pct"], 40)
                ok, code, out = app.set_brightness_pct(2)
                self.assertTrue(ok)
                self.assertEqual(code, 200)
                self.assertEqual(out, "5")
                self.assertEqual((raw / "brightness").read_text(encoding="utf-8").strip(), "50")

            with patch.object(app, "BACKLIGHT_DIR", bl_root / "missing"):
                self.assertFalse(app.get_brightness_info()["present"])

    def test_sync_cpu_epp_for_profile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cpu_root = Path(td)
            cpufreq = cpu_root / "cpu0" / "cpufreq"
            cpufreq.mkdir(parents=True)
            (cpufreq / "energy_performance_available_preferences").write_text(
                "default performance balance_performance balance_power power\n", encoding="utf-8"
            )
            epp = cpufreq / "energy_performance_preference"
            epp.write_text("balance_performance\n", encoding="utf-8")
            with patch.object(app, "CPU_POLICY_DIR", cpu_root):
                self.assertEqual(app.sync_cpu_epp_for_profile("quiet"), "balance_power")
                self.assertEqual(epp.read_text(encoding="utf-8").strip(), "balance_power")
                self.assertEqual(app.sync_cpu_epp_for_profile("performance"), "performance")
                self.assertEqual(epp.read_text(encoding="utf-8").strip(), "performance")

    def test_get_battery_info_wattage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ps = Path(td)
            bat = ps / "BAT1"
            bat.mkdir()
            (bat / "capacity").write_text("67\n", encoding="utf-8")
            (bat / "status").write_text("Discharging\n", encoding="utf-8")
            (bat / "charge_full").write_text("3000000\n", encoding="utf-8")
            (bat / "charge_full_design").write_text("3780000\n", encoding="utf-8")
            (bat / "voltage_now").write_text("11603000\n", encoding="utf-8")
            (bat / "current_now").write_text("1059000\n", encoding="utf-8")
            with patch.object(app, "POWER_SUPPLY_DIR", ps):
                info = app.get_battery_info()
            self.assertTrue(info["present"])
            self.assertEqual(info["pct"], 67)
            self.assertEqual(info["health_pct"], 79)
            self.assertEqual(info["power_watts"], 12.3)

            # Prefere power_now quando presente
            (bat / "power_now").write_text("8750000\n", encoding="utf-8")
            with patch.object(app, "POWER_SUPPLY_DIR", ps):
                self.assertEqual(app.get_battery_info()["power_watts"], 8.8)

    def test_parse_bt_sharing_status(self) -> None:
        raw_off = (
            "The Bluetooth sharing service is not installed: reims-ctl bluetooth-sharing install installs it. "
            "AirDrop: AirDrop for VMs is off for now while this computer uses its Wi-Fi card."
        )
        installed, airdrop = app.parse_bt_sharing_status(raw_off)
        self.assertIs(installed, False)
        self.assertIn("off for now", airdrop)

        raw_on = "The Bluetooth sharing service is installed and running. AirDrop: ready."
        installed2, airdrop2 = app.parse_bt_sharing_status(raw_on)
        self.assertIs(installed2, True)
        self.assertEqual(airdrop2, "ready.")

    def test_port_forwards_presets_and_preserve_custom(self) -> None:
        self.assertEqual(
            app._format_forward_spec({"protocol": "tcp", "bind": "all", "host_port": 24800, "guest_port": 24800}),
            "tcp:0.0.0.0:24800-:24800",
        )
        cur = ["tcp:127.0.0.1:2222-:22"]
        with_df = app.compute_updated_forwards(cur, "deskflow", True)
        self.assertEqual(with_df, ["tcp:127.0.0.1:2222-:22", "tcp:0.0.0.0:24800-:24800"])

        with_ls = app.compute_updated_forwards(with_df, "localsend", True)
        self.assertIn("tcp:0.0.0.0:53317-:53317", with_ls)
        self.assertIn("udp:0.0.0.0:53317-:53317", with_ls)

        no_df = app.compute_updated_forwards(with_ls, "deskflow", False)
        self.assertNotIn("tcp:0.0.0.0:24800-:24800", no_df)
        self.assertIn("tcp:127.0.0.1:2222-:22", no_df)
        self.assertIn("tcp:0.0.0.0:53317-:53317", no_df)

        with tempfile.TemporaryDirectory() as td:
            vms_dir = Path(td)
            mac_dir = vms_dir / "mac"
            mac_dir.mkdir(parents=True)
            (mac_dir / "vm.toml").write_text(
                '[[network.forwards]]\nprotocol = "tcp"\nbind = "all"\nhost_port = 24800\nguest_port = 24800\n',
                encoding="utf-8",
            )
            with patch.object(app, "VMS_DIR", vms_dir), patch.object(app, "_get_host_lan_ip", return_value="192.168.1.50"):
                info = app.get_vm_forwards_info("mac")
            df = next(p for p in info["presets"] if p["id"] == "deskflow")
            self.assertTrue(df["enabled"])
            self.assertEqual(df["connect_addr"], "192.168.1.50:24800")


if __name__ == "__main__":
    unittest.main()
