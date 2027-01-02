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
sys.path.insert(0, str(ROOT / "iso" / "live-installer"))

import app  # noqa: E402
import backup as vm_backup  # noqa: E402
import disk_planner  # noqa: E402
import installer_exec  # noqa: E402
import security as panel_security  # noqa: E402
import telemetry as host_telemetry  # noqa: E402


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
        apps_bat = app.build_apps_catalog("10.0.2.2:8088", bat_present=True, host_ip="192.168.1.25", forwards_map={"deskflow": True})
        self.assertEqual(len(apps_bat), 5)
        ids = [a["id"] for a in apps_bat]
        self.assertIn("reimsbox-quick-control", ids)
        self.assertIn("reimsbox-battery", ids)
        self.assertIn("deskflow-guide", ids)
        self.assertIn("localsend-guide", ids)
        self.assertIn("reimsbox-deskflow-bridge", ids)
        bat_app = next(a for a in apps_bat if a["id"] == "reimsbox-battery")
        qc_app = next(a for a in apps_bat if a["id"] == "reimsbox-quick-control")
        df_guide = next(a for a in apps_bat if a["id"] == "deskflow-guide")
        self.assertTrue(bat_app["available_for_host"])
        self.assertTrue(qc_app["available_for_host"])
        self.assertTrue(df_guide["forward_enabled"])
        self.assertEqual(df_guide["connect_addr"], "192.168.1.25:24800")
        self.assertIn("http://10.0.2.2:8088/api/apps/battery/install.sh", bat_app["install_cmd"])
        self.assertIn("http://10.0.2.2:8088/api/apps/quickcontrol/install.sh", qc_app["install_cmd"])

        apps_desk = app.build_apps_catalog("192.168.1.10:8088", bat_present=False)
        bat_desk = next(a for a in apps_desk if a["id"] == "reimsbox-battery")
        qc_desk = next(a for a in apps_desk if a["id"] == "reimsbox-quick-control")
        self.assertFalse(bat_desk["available_for_host"])
        self.assertTrue(qc_desk["available_for_host"])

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

    def test_get_vm_wireless_info_top_level_toml_and_wifi_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vms_dir = Path(td)
            mac_dir = vms_dir / "mac"
            mac_dir.mkdir(parents=True)
            # Formato real do reims-ctl: `wireless = true` na raiz, antes de [network]
            (mac_dir / "vm.toml").write_text('name = "mac"\nwireless = true\n\n[network]\nenabled = true\n', encoding="utf-8")
            with patch.object(app, "VMS_DIR", vms_dir), patch("shutil.which", return_value=None):
                info = app.get_vm_wireless_info("mac")
            self.assertTrue(info["enabled"])

        def fake_nmcli(_nmcli: str, args: list[str], timeout: int = 12) -> tuple[int, str, str]:
            if args[-1] == "dev":
                return 0, "lo:loopback:connected\nwlo1:wifi:unavailable\n", ""
            return 0, "", ""

        with patch("shutil.which", return_value="/usr/bin/nmcli"), patch.object(app, "_run_nmcli", side_effect=fake_nmcli):
            winfo = app.get_wifi_info(rescan=False)
        self.assertTrue(winfo["available"])
        self.assertEqual(winfo["networks"], [])
        self.assertIn("indisponível", winfo.get("error", ""))
        self.assertIn("enable-wifi-nm.sh", winfo.get("error", ""))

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


class TestPortableBackup(unittest.TestCase):
    def test_backup_roundtrip_clone_overwrite_and_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            vms = root / "vms"
            media = root / "media"
            usb = media / "PENDRIVE"
            usb.mkdir(parents=True)
            home.mkdir()
            mac = vms / "mac"
            mac.mkdir(parents=True)
            (mac / "vm.toml").write_text('name = "mac"\ncpus = 6\n', encoding="utf-8")
            (mac / "disk.qcow2").write_bytes(b"QCOW2-FAKE-DISK-DATA" * 64)
            (mac / "OVMF_VARS.fd").write_bytes(b"VARS-DATA")
            (mac / "opencore.qcow2").write_bytes(b"OC-DATA")

            targets = vm_backup.list_backup_targets(home, media_roots=(media,))
            self.assertEqual(len(targets), 2)
            self.assertEqual(targets[0]["kind"], "local")
            self.assertEqual(targets[1]["kind"], "external")

            dest_dir = vm_backup.validate_backup_dir(targets[1]["path"], home, media_roots=(media,))
            res = vm_backup.create_vm_backup(
                vm="mac",
                vms_dir=vms,
                dest_dir=dest_dir,
                compression="gz",
                include_opencore=True,
            )
            self.assertTrue(res["ok"])
            archive = Path(res["path"])
            self.assertTrue(archive.is_file())

            # Path traversal rejected
            with self.assertRaises(ValueError):
                vm_backup.validate_backup_dir(str(root / "evil"), home, media_roots=(media,))
            with self.assertRaises(ValueError):
                vm_backup.validate_backup_file(str(root / "evil.reimsbackup.tar.gz"), home, media_roots=(media,))

            # Listing reads metadata
            listed = vm_backup.list_backups(home, media_roots=(media,))
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["vm"], "mac")
            self.assertTrue(listed[0]["verified"])

            # Restore as clone updates vm.toml name
            clone_res = vm_backup.restore_vm_backup(archive, vms, target_vm="mac-clone", overwrite=False)
            self.assertTrue(clone_res["ok"])
            self.assertIn('name = "mac-clone"', (vms / "mac-clone" / "vm.toml").read_text(encoding="utf-8"))
            self.assertTrue((vms / "mac-clone" / "opencore.qcow2").is_file())

            # Refuses overwrite unless flag is True
            with self.assertRaises(FileExistsError):
                vm_backup.restore_vm_backup(archive, vms, target_vm="mac", overwrite=False)

            # Overwrite preserves existing dir as .mac.bak-*
            ov_res = vm_backup.restore_vm_backup(archive, vms, target_vm="mac", overwrite=True)
            self.assertTrue(ov_res["ok"])
            self.assertIsNotNone(ov_res["backup_previous"])
            self.assertTrue(Path(ov_res["backup_previous"]).is_dir())

            # Delete removes archive and sidecar
            vm_backup.delete_backup(archive)
            self.assertFalse(archive.exists())
            self.assertFalse(archive.with_name(archive.name + ".json").exists())

    def test_restore_rejects_bad_sha256_and_path_traversal_member(self) -> None:
        import tarfile

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_tar = root / "bad.reimsbackup.tar.gz"
            manifest = json.dumps(
                {
                    "format": vm_backup.BACKUP_FORMAT,
                    "vm": "mac",
                    "files": [{"name": "disk.qcow2", "size": 3, "sha256": "0" * 64}],
                }
            ).encode("utf-8")
            with tarfile.open(bad_tar, "w:gz") as tf:
                import io

                mi = tarfile.TarInfo("manifest.json")
                mi.size = len(manifest)
                tf.addfile(mi, io.BytesIO(manifest))
                di = tarfile.TarInfo("disk.qcow2")
                di.size = 3
                tf.addfile(di, io.BytesIO(b"abc"))

            with self.assertRaises(RuntimeError):
                vm_backup.restore_vm_backup(bad_tar, root / "vms", target_vm="mac")

            evil_tar = root / "evil.reimsbackup.tar.gz"
            with tarfile.open(evil_tar, "w:gz") as tf:
                import io

                ei = tarfile.TarInfo("../escape.txt")
                ei.size = 2
                tf.addfile(ei, io.BytesIO(b"hi"))

            with self.assertRaises(ValueError):
                vm_backup.restore_vm_backup(evil_tar, root / "vms", target_vm="mac")


class TestTelemetry(unittest.TestCase):
    def test_parse_nvidia_smi_csv(self) -> None:
        sample = "NVIDIA GeForce RTX 4060, 42, 18, 3072, 8188, 56, 48.5, 115.0, 2460, 8501, 35\n"
        gpus = host_telemetry._parse_nvidia_smi_csv(sample)
        self.assertEqual(len(gpus), 1)
        g = gpus[0]
        self.assertEqual(g["vendor"], "nvidia")
        self.assertEqual(g["util_pct"], 42.0)
        self.assertEqual(g["vram_used_mb"], 3072)
        self.assertEqual(g["vram_total_mb"], 8188)
        self.assertEqual(g["temp_c"], 56)
        self.assertEqual(g["power_w"], 48.5)
        self.assertEqual(g["fan_pct"], 35)

        na_sample = "NVIDIA GTX 1050, 10, [N/A], 512, 4096, 45, [N/A], [N/A], 1354, 3504, [Not Supported]\n"
        g2 = host_telemetry._parse_nvidia_smi_csv(na_sample)[0]
        self.assertIsNone(g2["power_w"])
        self.assertIsNone(g2["fan_pct"])

    def test_collect_sysfs_amd_intel_fans_sensors_cpu_swap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            drm = root / "drm"
            amd = drm / "card0" / "device"
            amd_hm = amd / "hwmon" / "hwmon2"
            amd_hm.mkdir(parents=True)
            (amd / "vendor").write_text("0x1002\n", encoding="utf-8")
            (amd / "gpu_busy_percent").write_text("67\n", encoding="utf-8")
            (amd / "mem_info_vram_used").write_text(str(2048 * 1024 * 1024), encoding="utf-8")
            (amd / "mem_info_vram_total").write_text(str(8192 * 1024 * 1024), encoding="utf-8")
            (amd / "pp_dpm_sclk").write_text("0: 300Mhz\n1: 1850Mhz *\n", encoding="utf-8")
            (amd_hm / "temp1_input").write_text("62000\n", encoding="utf-8")
            (amd_hm / "power1_average").write_text("42500000\n", encoding="utf-8")
            (amd_hm / "fan1_input").write_text("1420\n", encoding="utf-8")
            (amd_hm / "pwm1").write_text("128\n", encoding="utf-8")

            intel = drm / "card1"
            (intel / "device").mkdir(parents=True)
            (intel / "device" / "vendor").write_text("0x8086\n", encoding="utf-8")
            (intel / "gt_act_freq_mhz").write_text("650\n", encoding="utf-8")
            (intel / "gt_max_freq_mhz").write_text("1300\n", encoding="utf-8")

            gpus = host_telemetry._collect_sysfs_gpus(drm_dir=drm, fallback_name="AMD Radeon RX 6600")
            self.assertEqual(len(gpus), 2)
            self.assertEqual(gpus[0]["vendor"], "amd")
            self.assertEqual(gpus[0]["name"], "AMD Radeon RX 6600")
            self.assertEqual(gpus[0]["clock_mhz"], 1850)
            self.assertEqual(gpus[0]["vram_pct"], 25.0)
            self.assertEqual(gpus[0]["power_w"], 42.5)
            self.assertEqual(gpus[1]["vendor"], "intel")
            self.assertEqual(gpus[1]["freq_ratio_pct"], 50.0)

            hwmon = root / "hwmon"
            hm0 = hwmon / "hwmon0"
            hm0.mkdir(parents=True)
            (hm0 / "name").write_text("coretemp\n", encoding="utf-8")
            (hm0 / "fan1_input").write_text("2100\n", encoding="utf-8")
            (hm0 / "fan1_label").write_text("CPU Fan\n", encoding="utf-8")
            (hm0 / "temp1_input").write_text("54000\n", encoding="utf-8")
            (hm0 / "temp1_label").write_text("Package id 0\n", encoding="utf-8")
            self.assertEqual(host_telemetry.collect_fans(hwmon)[0]["rpm"], 2100)
            self.assertEqual(host_telemetry.collect_sensors(hwmon, root / "tz")[0]["temp_c"], 54)

            cpudir = root / "cpu"
            (cpudir / "cpu0" / "cpufreq").mkdir(parents=True)
            (cpudir / "cpu1" / "cpufreq").mkdir(parents=True)
            (cpudir / "intel_pstate").mkdir(parents=True)
            (cpudir / "cpu0" / "cpufreq" / "scaling_cur_freq").write_text("2400000\n", encoding="utf-8")
            (cpudir / "cpu1" / "cpufreq" / "scaling_cur_freq").write_text("3600000\n", encoding="utf-8")
            (cpudir / "cpu0" / "cpufreq" / "scaling_governor").write_text("powersave\n", encoding="utf-8")
            (cpudir / "cpu0" / "cpufreq" / "energy_performance_preference").write_text("balance_power\n", encoding="utf-8")
            (cpudir / "intel_pstate" / "no_turbo").write_text("0\n", encoding="utf-8")
            cpu_info = host_telemetry.collect_cpu_details(cpudir)
            self.assertEqual(cpu_info["avg_mhz"], 3000)
            self.assertEqual(cpu_info["epp"], "balance_power")
            self.assertTrue(cpu_info["boost"])

            meminfo = root / "meminfo"
            meminfo.write_text("SwapTotal:       8388608 kB\nSwapFree:        6291456 kB\n", encoding="utf-8")
            zdir = root / "block"
            (zdir / "zram0").mkdir(parents=True)
            (zdir / "zram0" / "mm_stat").write_text("536870912 134217728 200000000\n", encoding="utf-8")
            sw = host_telemetry.collect_swap_zram(meminfo, zdir)
            self.assertEqual(sw["swap_total_gb"], 8.0)
            self.assertEqual(sw["swap_pct"], 25)
            self.assertEqual(sw["zram_orig_mb"], 512)
            self.assertEqual(sw["zram_compr_mb"], 128)


class TestSecurityModule(unittest.TestCase):
    def test_local_or_vm_ip(self) -> None:
        self.assertTrue(panel_security.is_local_or_vm_ip("127.0.0.1"))
        self.assertTrue(panel_security.is_local_or_vm_ip("::ffff:127.0.0.1"))
        self.assertTrue(panel_security.is_local_or_vm_ip("::1"))
        self.assertTrue(panel_security.is_local_or_vm_ip("10.0.2.15"))
        self.assertFalse(panel_security.is_local_or_vm_ip("192.168.1.25"))
        self.assertFalse(panel_security.is_local_or_vm_ip("10.0.3.5"))

    def test_auth_store_legacy_pin_and_user_password(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            auth_file = Path(td) / "panel-auth.json"
            # Legacy PIN-only format compatibility
            salt = "00" * 16
            legacy_hash = panel_security.hash_secret("1234", salt, iterations=100_000)
            auth_file.write_text(json.dumps({"salt": salt, "hash": legacy_hash}), encoding="utf-8")
            store = panel_security.AuthStore(auth_file)
            self.assertTrue(store.is_enabled())
            self.assertEqual(store.info()["mode"], "pin")
            self.assertTrue(store.verify("1234"))
            self.assertFalse(store.verify("9999"))

            # Upgrade to username + password
            store.set_credentials("s3cr3t!", username="luiz")
            self.assertEqual(store.info()["mode"], "password")
            self.assertTrue(store.verify("s3cr3t!", username="luiz"))
            self.assertFalse(store.verify("s3cr3t!", username="other"))
            self.assertFalse(store.verify("wrong", username="luiz"))

            s1 = store.create_session("luiz", "192.168.1.10")
            s2 = store.create_session("luiz", "192.168.1.20")
            self.assertTrue(store.is_valid_session(s1))
            removed = store.revoke_all(keep_sid=s1)
            self.assertEqual(removed, 1)
            self.assertTrue(store.is_valid_session(s1))
            self.assertFalse(store.is_valid_session(s2))
            store.revoke_session(s1)
            self.assertFalse(store.is_valid_session(s1))

            store.set_credentials("")
            self.assertFalse(store.is_enabled())

    def test_rate_limiter_backoff(self) -> None:
        rl = panel_security.LoginRateLimiter(max_attempts=3, window_sec=60.0, base_lock_sec=30.0)
        self.assertEqual(rl.record_failure("1.2.3.4", now=100.0), 0)
        self.assertEqual(rl.record_failure("1.2.3.4", now=101.0), 0)
        self.assertEqual(rl.record_failure("1.2.3.4", now=102.0), 30)
        self.assertGreater(rl.check_blocked("1.2.3.4", now=110.0), 0)
        self.assertEqual(rl.check_blocked("1.2.3.4", now=140.0), 0)
        rl.reset("1.2.3.4")
        self.assertEqual(rl.check_blocked("1.2.3.4", now=140.0), 0)

    def test_self_signed_cert_and_ssl_context(self) -> None:
        import shutil

        if not shutil.which("openssl"):
            self.skipTest("openssl unavailable")
        with tempfile.TemporaryDirectory() as td:
            tls_dir = Path(td) / "tls"
            cert_p, key_p = panel_security.ensure_self_signed_cert(tls_dir, lan_ip="192.168.1.10", hostname="reims-desk")
            self.assertTrue(cert_p.is_file())
            self.assertTrue(key_p.is_file())
            ctx = panel_security.build_ssl_context(cert_p, key_p)
            self.assertIsNotNone(ctx)


class TestLiveVisualInstaller(unittest.TestCase):
    def _sample_disks(self) -> list[dict[str, object]]:
        gib = 1024**3
        lsblk = json.dumps(
            {
                "blockdevices": [
                    {
                        "name": "nvme0n1",
                        "path": "/dev/nvme0n1",
                        "size": 512 * gib,
                        "type": "disk",
                        "model": "Samsung 980",
                        "tran": "nvme",
                        "rm": False,
                        "children": [
                            {
                                "name": "nvme0n1p1",
                                "path": "/dev/nvme0n1p1",
                                "size": 512 * 1024 * 1024,
                                "type": "part",
                                "fstype": "vfat",
                                "parttype": disk_planner.ESP_GUID,
                                "partlabel": "EFI system partition",
                            },
                            {
                                "name": "nvme0n1p2",
                                "path": "/dev/nvme0n1p2",
                                "size": 300 * gib,
                                "type": "part",
                                "fstype": "ntfs",
                                "label": "Windows",
                            },
                        ],
                    },
                    {
                        "name": "sda",
                        "path": "/dev/sda",
                        "size": 256 * gib,
                        "type": "disk",
                        "model": "Empty SSD",
                        "tran": "sata",
                        "rm": False,
                        "children": [],
                    },
                    {
                        "name": "loop0",
                        "path": "/dev/loop0",
                        "size": 20 * gib,
                        "type": "disk",
                    },
                ]
            }
        )
        parted_nvme = "\n".join(
            [
                "BYT;",
                f"/dev/nvme0n1:{512 * gib}B:nvme:512:512:gpt:Samsung 980:;",
                f"1:{1024**2}B:{513 * 1024**2}B:{512 * 1024**2}B:fat32:EFI system partition:boot, esp;",
                f"2:{513 * 1024**2}B:{301 * gib}B:{300 * gib}B:ntfs:Basic data partition:msftdata;",
                f"1:{301 * gib}B:{511 * gib}B:{210 * gib}B:free;",
            ]
        )
        return disk_planner.parse_lsblk_disks(lsblk, parted_free_by_dev={"/dev/nvme0n1": parted_nvme})

    def test_scan_and_free_space_dualboot_plan(self) -> None:
        disks = self._sample_disks()
        self.assertEqual(len(disks), 2)  # loop0 excluded
        # Empty internal SSD comes first
        self.assertEqual(disks[0]["name"], "sda")
        self.assertTrue(disks[0]["is_empty"])
        win_disk = next(d for d in disks if d["name"] == "nvme0n1")
        self.assertTrue(win_disk["has_windows"])
        self.assertTrue(win_disk["can_free_space"])
        self.assertGreater(win_disk["eligible_free_gaps"][0]["size_gb"], 200.0)

        plan = disk_planner.build_install_plan(
            disks,
            {
                "mode": "free_space",
                "disk_path": "/dev/nvme0n1",
                "account": {"username": "reims", "password": "secret", "password_confirm": "secret", "hostname": "reimsbox", "keymap": "br"},
                "macos_choice": {"macos": "tahoe", "vm_name": "mac", "cpus": 8, "ram_gb": 12, "disk_gb": 80, "auto_create": True},
            },
            is_uefi=True,
        )
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["disk"]["efi_part"], "/dev/nvme0n1p1")
        self.assertFalse(plan["disk"]["format_efi"])
        self.assertTrue(plan["disk"]["format_root"])
        self.assertEqual(plan["disk"]["root_part"], "/dev/nvme0n1p3")
        self.assertEqual(plan["macos_choice"]["status"], "pending")
        self.assertTrue(any("Windows detectado" in w for w in plan["warnings"]))

    def test_whole_disk_safety_and_manual_efi_warning(self) -> None:
        disks = self._sample_disks()
        acct = {"username": "reims", "password": "secret", "password_confirm": "secret"}
        # Non-empty disk rejected without typed confirmation
        with self.assertRaises(ValueError):
            disk_planner.build_install_plan(disks, {"mode": "whole_disk", "disk_path": "/dev/nvme0n1", "account": acct})

        # Empty disk allowed directly
        ok_empty = disk_planner.build_install_plan(disks, {"mode": "whole_disk", "disk_path": "/dev/sda", "account": acct})
        self.assertEqual(ok_empty["disk"]["root_part"], "/dev/sda2")

        # Manual warning when formatting Windows EFI
        man = disk_planner.build_install_plan(
            disks,
            {"mode": "manual", "root_part": "/dev/nvme0n1p2", "efi_part": "/dev/nvme0n1p1", "format_efi": True, "account": acct},
            is_uefi=True,
        )
        self.assertTrue(any("Windows" in w for w in man["warnings"]))

    def test_recommend_macos_and_executor_dry_run_guard(self) -> None:
        igpu_rec = disk_planner.recommend_macos_vm(12, 16, 120, "Intel Iris Xe")
        self.assertEqual(igpu_rec["macos"], "sequoia")
        dgpu_rec = disk_planner.recommend_macos_vm(12, 32, 250, "NVIDIA GeForce RTX 4060")
        self.assertEqual(dgpu_rec["macos"], "tahoe")

        disks = self._sample_disks()
        plan = disk_planner.build_install_plan(
            disks,
            {"mode": "whole_disk", "disk_path": "/dev/sda", "account": {"username": "reims", "password": "secret", "password_confirm": "secret"}},
        )
        stages: list[str] = []
        installer_exec.execute_install_plan(plan, ROOT, lambda st, pct, _msg: stages.append(st) if st else None, dry_run=True)
        self.assertIn("Concluído", stages)

        # Real install blocked outside /run/live/medium
        with patch.dict("os.environ", {"REIMS_ALLOW_REAL_INSTALL": "0"}):
            with patch.object(Path, "exists", return_value=False):
                with self.assertRaises(RuntimeError):
                    installer_exec.execute_install_plan(plan, ROOT, lambda *_a: None, dry_run=False)

    def test_panel_macos_onboarding_state(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            choice_f = root / "macos-choice.json"
            state_f = root / "onboarding.json"
            vms_d = root / "vms"
            choice_f.write_text(
                json.dumps({"macos": "sequoia", "vm_name": "mac", "cpus": 6, "ram_gb": 10, "disk_gb": 80, "auto_create": True, "status": "pending"}),
                encoding="utf-8",
            )
            with (
                patch.object(app, "MACOS_CHOICE_FILE", choice_f),
                patch.object(app, "MACOS_ONBOARD_STATE_FILE", state_f),
                patch.object(app, "VMS_DIR", vms_d),
            ):
                info = app.get_macos_onboarding()
                self.assertTrue(info["present"])
                self.assertEqual(info["status"], "pending")
                self.assertFalse(info["vm_exists"])
                (vms_d / "mac").mkdir(parents=True)
                (vms_d / "mac" / "vm.toml").write_text('name = "mac"\n', encoding="utf-8")
                self.assertEqual(app.get_macos_onboarding()["status"], "created")
                app._save_macos_onboarding_state({"dismissed": True})
                self.assertEqual(app.get_macos_onboarding()["status"], "dismissed")


class TestRoadmapSprintFeatures(unittest.TestCase):
    def test_paths_legacy_migration(self) -> None:
        import paths as reims_paths

        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            legacy_cfg = home / ".config" / "reims-book"
            legacy_cfg.mkdir(parents=True)
            (legacy_cfg / "display.json").write_text('{"mode":"extend"}\n', encoding="utf-8")

            resolved = reims_paths.resolve_cfg_dir(home)
            self.assertEqual(resolved, home / ".config" / "reims-box")
            self.assertTrue((resolved / "display.json").is_file())
            self.assertTrue(legacy_cfg.is_symlink())
            self.assertEqual((legacy_cfg / "display.json").read_text(encoding="utf-8"), '{"mode":"extend"}\n')

    def test_ram_safety_evaluation(self) -> None:
        ok = app.evaluate_ram_safety(12, host_total_mib=16384)
        self.assertEqual(ok["level"], "ok")
        self.assertEqual(ok["safe_max_gb"], 13)

        warn = app.evaluate_ram_safety(14, host_total_mib=16384)
        self.assertEqual(warn["level"], "warn")
        self.assertIn("Atenção de RAM", warn["message"])

        danger = app.evaluate_ram_safety(15, host_total_mib=16384)
        self.assertEqual(danger["level"], "danger")
        self.assertIn("OOM Killer", danger["message"])

    def test_lan_auth_required_when_unconfigured(self) -> None:
        import security as panel_security

        with tempfile.TemporaryDirectory() as td:
            store = panel_security.AuthStore(Path(td) / "panel-auth.json")
            # Local & QEMU VM IPs allowed without setup
            self.assertEqual(panel_security.is_request_authorized(store, "", "127.0.0.1"), (True, False))
            self.assertEqual(panel_security.is_request_authorized(store, "", "10.0.2.15"), (True, False))
            # LAN IP blocked with setup_required=True until credentials exist
            self.assertEqual(panel_security.is_request_authorized(store, "", "192.168.1.42"), (False, True))

            store.set_credentials("secret123", username="admin")
            self.assertEqual(panel_security.is_request_authorized(store, "", "127.0.0.1"), (False, False))
            sid = store.create_session(username="admin", client_ip="192.168.1.42")
            self.assertEqual(panel_security.is_request_authorized(store, sid, "192.168.1.42"), (True, False))

    def test_live_eq_via_pw_cli_without_pipewire_restart(self) -> None:
        import audio as panel_audio

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            eq_state = cfg_dir / "audio-eq.json"
            eq_conf = root / "99-reimsbox-eq.conf"
            lat_conf = root / "10-lowlatency.conf"
            eq_conf.write_text("# active filter-chain\n", encoding="utf-8")

            calls: list[list[str]] = []

            def fake_which(name: str, **_kw):
                if name in ("pw-dump", "pw-cli"):
                    return f"/usr/bin/{name}"
                return None

            def fake_run(cmd, **_kw):
                calls.append(list(cmd))
                res = unittest.mock.MagicMock()
                res.returncode = 0
                res.stderr = ""
                if cmd[0].endswith("pw-dump"):
                    res.stdout = json.dumps([
                        {"id": 77, "type": "PipeWire:Interface:Node", "info": {"props": {"node.name": "effect_input.reimsbox_eq"}}}
                    ])
                else:
                    res.stdout = ""
                return res

            ok, msg = panel_audio.write_pipewire_eq(
                True,
                [5, 3, 1, 3, 4],
                cfg_dir=cfg_dir,
                eq_state_file=eq_state,
                pipewire_eq_conf=eq_conf,
                latency_conf=lat_conf,
                env={"PATH": "/usr/bin"},
                run_quick_fn=lambda *_a, **_k: "",
                which_fn=fake_which,
                run_fn=fake_run,
            )
            self.assertTrue(ok)
            self.assertIn("ao vivo", msg)
            # Must have invoked pw-cli set-param 77 Props and NOT systemctl restart
            self.assertTrue(any(c[:4] == ["/usr/bin/pw-cli", "set-param", "77", "Props"] for c in calls))
            self.assertFalse(any("systemctl" in c[0] for c in calls))

    def test_volume_keys_mode_and_rollback_info(self) -> None:
        import audio as panel_audio
        import system as panel_system

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            state_dir = root / "state"
            state_dir.mkdir(parents=True)
            self.assertEqual(panel_audio.get_volume_keys_mode(cfg_dir), "macos")

            reload_calls: list[list[str]] = []

            def fake_run(cmd, **_kw):
                reload_calls.append(list(cmd))
                m = unittest.mock.MagicMock()
                m.returncode = 0
                return m

            ok, msg = panel_audio.set_volume_keys_mode(
                "host",
                cfg_dir=cfg_dir,
                project_dir=root,
                env={"PATH": "/usr/bin"},
                sway_env={"SWAYSOCK": "/tmp/fake.sock", "PATH": "/usr/bin"},
                which_fn=lambda name, **_k: "/usr/bin/swaymsg" if name == "swaymsg" else None,
                run_fn=fake_run,
            )
            self.assertTrue(ok)
            self.assertEqual(panel_audio.get_volume_keys_mode(cfg_dir), "host")
            self.assertIn(["/usr/bin/swaymsg", "reload"], reload_calls)
            self.assertIn("ao vivo", msg)

            (state_dir / "rollback.json").write_text(
                json.dumps({"commit": "1234567890abcdef", "short": "1234567", "subject": "feat: previous"}),
                encoding="utf-8",
            )
            rb = panel_system.read_rollback_info(state_dir)
            self.assertTrue(rb["available"])
            self.assertEqual(rb["short"], "1234567")

    def test_screen_sleep_action_respects_active_media_and_resume_noop(self) -> None:
        import os
        import socket
        import subprocess

        script = ROOT / "scripts" / "screen-sleep-action.sh"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            state_dir = root / "state"
            state_dir.mkdir()
            alsa_dir = root / "asound"
            pcm_dir = alsa_dir / "card0" / "pcm0p" / "sub0"
            pcm_dir.mkdir(parents=True)
            log_file = root / "calls.log"
            sleep_flag = state_dir / "screen-sleeping"
            inhibit_flag = state_dir / "inhibit-screen-sleep"
            disp_script = root / "fake-display.sh"
            disp_script.write_text(f"#!/usr/bin/env bash\necho \"display $*\" >> '{log_file}'\n", encoding="utf-8")
            os.chmod(disp_script, 0o755)

            sock_path = root / "sway.sock"
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                srv.bind(str(sock_path))
                sway_bin = bin_dir / "swaymsg"
                sway_bin.write_text(f"#!/usr/bin/env bash\necho \"swaymsg $*\" >> '{log_file}'\n", encoding="utf-8")
                os.chmod(sway_bin, 0o755)

                pactl_state = root / "pactl_out.txt"
                pactl_bin = bin_dir / "pactl"
                pactl_bin.write_text(f"#!/usr/bin/env bash\ncat '{pactl_state}'\n", encoding="utf-8")
                os.chmod(pactl_bin, 0o755)

                base_env = {
                    **os.environ,
                    "PATH": f"{bin_dir}:/usr/bin:/bin",
                    "HOME": str(root),
                    "REIMS_STATE_DIR": str(state_dir),
                    "REIMS_SLEEP_FLAG": str(sleep_flag),
                    "REIMS_INHIBIT_FLAG": str(inhibit_flag),
                    "REIMS_DISPLAY_SCRIPT": str(disp_script),
                    "REIMS_ALSA_DIR": str(alsa_dir),
                    "REIMS_WAKE_DELAY": "0",
                    "SWAYSOCK": str(sock_path),
                }

                # 1. Active audio (YouTube live) via pactl -> must NOT turn off screen
                pactl_state.write_text("Sink Input #1\n\tCorked: no\n", encoding="utf-8")
                res = subprocess.run(["bash", str(script), "off"], env=base_env, capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0)
                self.assertFalse(sleep_flag.exists())
                self.assertIn("audio/midia", res.stdout)
                self.assertFalse(log_file.exists())

                # 2. Resume when screen never slept -> fast no-op (no flicker/apply-hz)
                res = subprocess.run(["bash", str(script), "on"], env=base_env, capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0)
                self.assertFalse(log_file.exists())

                # 3. Active ALSA playback (even when pactl is corked) -> must NOT turn off screen
                pactl_state.write_text("Sink Input #1\n\tCorked: yes\n", encoding="utf-8")
                (pcm_dir / "status").write_text("state: RUNNING\n", encoding="utf-8")
                res = subprocess.run(["bash", str(script), "off"], env=base_env, capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0)
                self.assertFalse(sleep_flag.exists())

                # 4. Inhibit flag -> must NOT turn off screen
                (pcm_dir / "status").write_text("closed\n", encoding="utf-8")
                inhibit_flag.write_text("1\n", encoding="utf-8")
                res = subprocess.run(["bash", str(script), "off"], env=base_env, capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0)
                self.assertFalse(sleep_flag.exists())
                inhibit_flag.unlink()

                # 5. Idle with no audio & no inhibit -> powers off and sets sleep flag
                res = subprocess.run(["bash", str(script), "off"], env=base_env, capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0)
                self.assertTrue(sleep_flag.exists())
                self.assertIn("swaymsg output * power off", log_file.read_text(encoding="utf-8"))

                # 6. Resume after real sleep -> clears flag, powers on, reapplies Hz
                log_file.write_text("", encoding="utf-8")
                res = subprocess.run(["bash", str(script), "on"], env=base_env, capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0)
                self.assertFalse(sleep_flag.exists())
                calls = log_file.read_text(encoding="utf-8")
                self.assertIn("swaymsg output * power on", calls)
                self.assertIn("display --apply-hz", calls)

                # 7. force-off (before-sleep) ALWAYS powers off even if audio is playing
                pactl_state.write_text("Sink Input #1\n\tCorked: no\n", encoding="utf-8")
                res = subprocess.run(["bash", str(script), "force-off"], env=base_env, capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0)
                self.assertTrue(sleep_flag.exists())
            finally:
                srv.close()

    def test_update_sh_switches_cargo_symlink_to_prebuilt_nightly(self) -> None:
        import os
        import subprocess

        upd = ROOT / "scripts" / "update.sh"
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            cargo_dir = home / ".cargo" / "bin"
            prebuilt_dir = home / "reims-ctl" / "bin"
            cargo_dir.mkdir(parents=True)
            prebuilt_dir.mkdir(parents=True)
            (home / "reims-ctl" / "VERSION").write_text("2027-01-01.3c16040\n", encoding="utf-8")

            old_bin = cargo_dir / "reims-ctl"
            old_bin.write_text("#!/usr/bin/env bash\necho 'reims-ctl 2026-12-30.fab29bb'\n", encoding="utf-8")
            os.chmod(old_bin, 0o755)

            new_bin = prebuilt_dir / "reims-ctl"
            new_bin.write_text(
                "#!/usr/bin/env bash\nif [ \"${1:-}\" = \"update\" ]; then echo 'updated'; exit 0; fi\necho 'reims-ctl 2027-01-01.3c16040'\n",
                encoding="utf-8",
            )
            os.chmod(new_bin, 0o755)

            env = {
                **os.environ,
                "HOME": str(home),
                "PATH": f"{cargo_dir}:/usr/bin:/bin",
            }
            res = subprocess.run(
                ["bash", str(upd), "--reims-only", "--reims-mode", "nightly"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
            self.assertTrue(old_bin.is_symlink())
            self.assertEqual(old_bin.resolve(), new_bin.resolve())
            self.assertTrue((cargo_dir / "reims-ctl.source.bak").is_file())
            self.assertIn("2027-01-01.3c16040", res.stdout)

    def test_perf_tuning_and_iso_slimming_contracts(self):
        import subprocess

        root = Path(__file__).resolve().parent.parent
        tuning = (root / "scripts" / "apply-host-tuning.sh").read_text(encoding="utf-8")
        self.assertIn("vm.max_map_count = 2097152", tuning)
        self.assertIn("vm.page-cluster = 0", tuning)
        self.assertIn("vm.compaction_proactiveness = 0", tuning)

        session = (root / "scripts" / "run-vm-session.sh").read_text(encoding="utf-8")
        self.assertIn('export PATH="${HOME}/reims-ctl/bin:${HOME}/.cargo/bin:${PATH}"', session)
        self.assertIn("sleep 30", session)

        build_iso = (root / "iso" / "build-live-iso.sh").read_text(encoding="utf-8")
        self.assertIn("--no-gparted", build_iso)
        self.assertIn("rm -rf /usr/share/doc/* /usr/share/man/*", build_iso)
        self.assertIn('! -name "pt_BR"', build_iso)

        bench = root / "scripts" / "bench-host.sh"
        res = subprocess.run(["bash", str(bench), "mac"], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        self.assertIn("## Snapshot de Desempenho", res.stdout)

    def test_panel_sudo_askpass_contracts(self):
        root = Path(__file__).resolve().parent.parent
        lib_sudo = (root / "scripts" / "lib-sudo.sh").read_text(encoding="utf-8")
        self.assertIn("SUDO_ASKPASS", lib_sudo)
        self.assertIn("sudo -A", lib_sudo)

        index_html = (root / "panel" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="sudoBackdrop"', index_html)
        self.assertIn('id="sudoPasswordInput"', index_html)
        self.assertIn("runApplyTuning", index_html)

        app_js = (root / "panel" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("/api/system/sudo-status", app_js)
        self.assertIn("/api/system/apply-tuning", app_js)
        self.assertIn("askSudoPassword", app_js)

        app_py = (root / "panel" / "app.py").read_text(encoding="utf-8")
        self.assertIn("/api/system/sudo-status", app_py)
        self.assertIn("/api/system/apply-tuning", app_py)
        self.assertIn("def prepare_sudo_askpass", app_py)
        self.assertIn("def sudo_needs_password", app_py)


if __name__ == "__main__":
    unittest.main()
