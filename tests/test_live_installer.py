#!/usr/bin/env python3
"""Comprehensive tests for ReimsBox Live Visual Installer (planner, executor, HTTP server, UI contract)."""

from __future__ import annotations

import json
import re
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
INST_DIR = ROOT / "iso" / "live-installer"
sys.path.insert(0, str(INST_DIR))

import disk_planner  # noqa: E402
import installer_exec  # noqa: E402
import server  # noqa: E402

GIB = 1024**3
MIB = 1024**2


def _make_dualboot_lsblk() -> str:
    return json.dumps(
        {
            "blockdevices": [
                {
                    "name": "nvme0n1",
                    "path": "/dev/nvme0n1",
                    "size": 512 * GIB,
                    "type": "disk",
                    "model": "Samsung 980 PRO",
                    "tran": "nvme",
                    "rm": False,
                    "children": [
                        {
                            "name": "nvme0n1p1",
                            "path": "/dev/nvme0n1p1",
                            "size": 512 * MIB,
                            "type": "part",
                            "fstype": "vfat",
                            "parttype": disk_planner.ESP_GUID,
                            "partlabel": "EFI system partition",
                        },
                        {
                            "name": "nvme0n1p2",
                            "path": "/dev/nvme0n1p2",
                            "size": 250 * GIB,
                            "type": "part",
                            "fstype": "ntfs",
                            "label": "Windows",
                            "mountpoint": "",
                        },
                        {
                            "name": "nvme0n1p4",
                            "path": "/dev/nvme0n1p4",
                            "size": 100 * GIB,
                            "type": "part",
                            "fstype": "ext4",
                            "label": "Ubuntu",
                            "mountpoint": "/",
                        },
                    ],
                },
                {
                    "name": "sda",
                    "path": "/dev/sda",
                    "size": 256 * GIB,
                    "type": "disk",
                    "model": "Kingston Blank SSD",
                    "tran": "sata",
                    "rm": False,
                    "children": [],
                },
                {
                    "name": "sdb",
                    "path": "/dev/sdb",
                    "size": 64 * GIB,
                    "type": "disk",
                    "model": "USB Stick",
                    "tran": "usb",
                    "rm": True,
                    "children": [],
                },
                {
                    "name": "mmcblk0",
                    "path": "/dev/mmcblk0",
                    "size": 128 * GIB,
                    "type": "disk",
                    "model": "eMMC",
                    "tran": "mmc",
                    "rm": False,
                    "children": [],
                },
                {"name": "tiny0", "path": "/dev/tiny0", "size": 4 * GIB, "type": "disk"},
                {"name": "zram0", "path": "/dev/zram0", "size": 16 * GIB, "type": "disk"},
                {"name": "sr0", "path": "/dev/sr0", "size": 16 * GIB, "type": "disk"},
            ]
        }
    )


def _sample_parted_two_gaps() -> str:
    return "\n".join(
        [
            "BYT;",
            f"/dev/nvme0n1:{512 * GIB}B:nvme:512:512:gpt:Samsung 980 PRO:;",
            f"1:{MIB}B:{513 * MIB}B:{512 * MIB}B:fat32:EFI:boot, esp;",
            f"2:{513 * MIB}B:{251 * GIB}B:{250 * GIB}B:ntfs:Windows:msftdata;",
            f"1:{251 * GIB}B:{301 * GIB}B:{50 * GIB}B:free;",  # 50 GiB gap
            f"4:{301 * GIB}B:{401 * GIB}B:{100 * GIB}B:ext4:Ubuntu:;",
            f"1:{401 * GIB}B:{511 * GIB}B:{110 * GIB}B:free;",  # 110 GiB gap (largest)
            f"1:{511 * GIB}B:{511 * GIB + 30 * MIB}B:{30 * MIB}B:free;",  # tiny gap ignored
        ]
    )


class TestDiskScannerEdgeCases(unittest.TestCase):
    def test_parse_parted_gaps_and_filters(self) -> None:
        gaps = disk_planner.parse_parted_free_bytes(_sample_parted_two_gaps())
        self.assertEqual(len(gaps), 2)  # 30 MiB ignored
        self.assertGreater(gaps[0]["size_bytes"], gaps[1]["size_bytes"])  # sorted biggest first
        self.assertAlmostEqual(gaps[0]["size_gb"], 110.0, delta=0.5)
        self.assertAlmostEqual(gaps[1]["size_gb"], 50.0, delta=0.5)

    def test_invalid_lsblk_and_exclude_live_usb(self) -> None:
        self.assertEqual(disk_planner.parse_lsblk_disks("not-json"), [])
        self.assertEqual(disk_planner.parse_lsblk_disks("{}"), [])
        disks = disk_planner.parse_lsblk_disks(
            _make_dualboot_lsblk(),
            parted_free_by_dev={"/dev/nvme0n1": _sample_parted_two_gaps()},
            exclude_paths={"/dev/sdb"},
        )
        names = [d["name"] for d in disks]
        self.assertNotIn("sdb", names)
        self.assertNotIn("tiny0", names)
        self.assertNotIn("zram0", names)
        self.assertNotIn("sr0", names)
        # Internal empty disks sorted before non-empty free-space disk
        self.assertTrue(disks[0]["is_empty"])
        self.assertEqual(names[-1], "nvme0n1")

    def test_partition_naming_nvme_sata_mmc(self) -> None:
        self.assertEqual(disk_planner._part_device_path("/dev/sda", 2), "/dev/sda2")
        self.assertEqual(disk_planner._part_device_path("/dev/vda", 1), "/dev/vda1")
        self.assertEqual(disk_planner._part_device_path("/dev/nvme0n1", 3), "/dev/nvme0n1p3")
        self.assertEqual(disk_planner._part_device_path("/dev/mmcblk0", 2), "/dev/mmcblk0p2")


class TestInstallPlannerExhaustive(unittest.TestCase):
    def setUp(self) -> None:
        self.disks = disk_planner.parse_lsblk_disks(
            _make_dualboot_lsblk(),
            parted_free_by_dev={"/dev/nvme0n1": _sample_parted_two_gaps()},
        )
        self.acct = {
            "username": "luiz",
            "password": "strong-password",
            "password_confirm": "strong-password",
            "hostname": "reims-pc",
            "keymap": "br",
        }

    def test_free_space_specific_gap_and_size_cap(self) -> None:
        nvme = next(d for d in self.disks if d["name"] == "nvme0n1")
        small_gap = nvme["eligible_free_gaps"][1]  # ~50 GiB
        plan = disk_planner.build_install_plan(
            self.disks,
            {
                "mode": "free_space",
                "disk_path": "/dev/nvme0n1",
                "gap_start_bytes": small_gap["start_bytes"],
                "root_size_gb": 40,
                "account": self.acct,
                "macos_choice": {"macos": "sequoia", "vm_name": "mac", "cpus": 6, "ram_gb": 10, "disk_gb": 60, "auto_create": True},
            },
            is_uefi=True,
        )
        self.assertEqual(plan["disk"]["root_part"], "/dev/nvme0n1p3")  # fills lowest free slot
        self.assertAlmostEqual(plan["disk"]["root_size_gb"], 40.0, delta=0.2)
        self.assertFalse(plan["disk"]["create_gpt"])
        self.assertFalse(plan["disk"]["format_efi"])
        self.assertEqual(plan["disk"]["efi_part"], "/dev/nvme0n1p1")

    def test_free_space_on_blank_ssd_creates_gpt_and_efi(self) -> None:
        only_blank = [d for d in self.disks if d["name"] == "sda"]
        plan = disk_planner.build_install_plan(
            only_blank,
            {"mode": "free_space", "disk_path": "/dev/sda", "account": self.acct},
            is_uefi=True,
        )
        self.assertTrue(plan["disk"]["create_gpt"])
        self.assertTrue(plan["disk"]["create_efi"])
        self.assertEqual(plan["disk"]["efi_part"], "/dev/sda1")
        self.assertEqual(plan["disk"]["root_part"], "/dev/sda2")
        self.assertTrue(plan["disk"]["format_efi"])

    def test_free_space_skips_used_part_numbers_when_creating_efi(self) -> None:
        lsblk = json.dumps(
            {
                "blockdevices": [
                    {
                        "name": "sda",
                        "path": "/dev/sda",
                        "size": 256 * GIB,
                        "type": "disk",
                        "model": "SSD",
                        "tran": "sata",
                        "rm": False,
                        "children": [
                            {"name": "sda1", "path": "/dev/sda1", "size": 50 * GIB, "type": "part", "fstype": "ntfs", "label": "Windows", "mountpoint": ""},
                            {"name": "sda3", "path": "/dev/sda3", "size": 50 * GIB, "type": "part", "fstype": "ext4", "label": "Dados", "mountpoint": ""},
                        ],
                    }
                ]
            }
        )
        parted = "\n".join(
            [
                "BYT;",
                f"/dev/sda:{256 * GIB}B:scsi:512:512:gpt:SSD:;",
                f"1:{101 * GIB}B:{201 * GIB}B:{100 * GIB}B:free;",
            ]
        )
        disks = disk_planner.parse_lsblk_disks(lsblk, parted_free_by_dev={"/dev/sda": parted})
        plan = disk_planner.build_install_plan(
            disks,
            {"mode": "free_space", "disk_path": "/dev/sda", "account": self.acct},
            is_uefi=True,
        )
        self.assertTrue(plan["disk"]["create_efi"])
        self.assertEqual(plan["disk"]["efi_part"], "/dev/sda2")
        self.assertEqual(plan["disk"]["root_part"], "/dev/sda4")
        self.assertEqual(plan["disk"]["efi_part_num"], 2)
        self.assertEqual(plan["disk"]["root_part_num"], 4)
        self.assertEqual(plan["disk"]["existing_partitions"], ["/dev/sda1", "/dev/sda3"])

        logs: list[str] = []
        installer_exec.execute_install_plan(plan, ROOT, lambda _st, _pct, msg: logs.append(msg) if msg else None, dry_run=True)
        joined = "\n".join(logs)
        self.assertIn("set 2 esp on", joined)
        self.assertIn("mkfs.fat -F 32 -n EFI /dev/sda2", joined)
        self.assertIn("mkfs.ext4 -F -L ReimsBox /dev/sda4", joined)
        self.assertNotIn("mkfs.ext4 -F -L ReimsBox /dev/sda3", joined)

        # Fail-closed guards: tampered root_part, tampered efi_part, and missing existing_partitions
        for bad_disk in (
            dict(plan["disk"], root_part="/dev/sda3"),
            dict(plan["disk"], efi_part="/dev/sda1"),
            {k: v for k, v in plan["disk"].items() if k != "existing_partitions"},
        ):
            bad = dict(plan, disk=bad_disk)
            bad_logs: list[str] = []
            with self.assertRaises(RuntimeError):
                installer_exec.execute_install_plan(bad, ROOT, lambda _st, _pct, msg: bad_logs.append(msg) if msg else None, dry_run=True)
            self.assertNotIn("mkfs", "\n".join(bad_logs))

    def test_free_space_bios_legacy_no_efi(self) -> None:
        only_blank = [d for d in self.disks if d["name"] == "sda"]
        plan = disk_planner.build_install_plan(
            only_blank,
            {"mode": "free_space", "disk_path": "/dev/sda", "account": self.acct},
            is_uefi=False,
        )
        self.assertFalse(plan["disk"]["create_efi"])
        self.assertIsNone(plan["disk"]["efi_part"])
        self.assertEqual(plan["disk"]["root_part"], "/dev/sda1")

    def test_free_space_rejects_under_30gb_cap(self) -> None:
        with self.assertRaises(ValueError):
            disk_planner.build_install_plan(
                self.disks,
                {"mode": "free_space", "disk_path": "/dev/nvme0n1", "root_size_gb": 15, "account": self.acct},
            )

    def test_whole_disk_requires_exact_typed_name_when_non_empty(self) -> None:
        with self.assertRaises(ValueError):
            disk_planner.build_install_plan(
                self.disks,
                {"mode": "whole_disk", "disk_path": "/dev/nvme0n1", "confirm_wipe": True, "confirm_disk_name": "wrong", "account": self.acct},
            )
        plan = disk_planner.build_install_plan(
            self.disks,
            {"mode": "whole_disk", "disk_path": "/dev/nvme0n1", "confirm_wipe": True, "confirm_disk_name": "nvme0n1", "account": self.acct},
        )
        self.assertTrue(plan["disk"]["wipe_disk"])
        self.assertTrue(any("APAGADOS" in w for w in plan["warnings"]))

    def test_manual_blocks_formatting_mounted_root_and_injection(self) -> None:
        with self.assertRaises(ValueError):
            disk_planner.build_install_plan(
                self.disks,
                {"mode": "manual", "root_part": "/dev/nvme0n1p4", "efi_part": "/dev/nvme0n1p1", "format_root": True, "account": self.acct},
                is_uefi=True,
            )
        with self.assertRaises(ValueError):
            disk_planner.build_install_plan(
                self.disks,
                {"mode": "manual", "root_part": "/dev/sda1;rm -rf /", "efi_part": "/dev/nvme0n1p1", "account": self.acct},
                is_uefi=True,
            )
        with self.assertRaises(ValueError):
            disk_planner.build_install_plan(
                self.disks,
                {"mode": "manual", "root_part": "/dev/nvme0n1p2", "efi_part": "", "account": self.acct},
                is_uefi=True,
            )
        with self.assertRaises(ValueError):
            disk_planner.build_install_plan(
                self.disks,
                {"mode": "manual", "root_part": "/dev/nvme0n1p1", "efi_part": "/dev/nvme0n1p1", "account": self.acct},
                is_uefi=True,
            )

    def test_account_and_macos_choice_validation(self) -> None:
        with self.assertRaises(ValueError):
            disk_planner.validate_account_spec({"username": "Bad User!", "password": "secret"})
        with self.assertRaises(ValueError):
            disk_planner.validate_account_spec({"username": "reims", "password": "12", "password_confirm": "12"})
        with self.assertRaises(ValueError):
            disk_planner.validate_account_spec({"username": "reims", "password": "secret", "password_confirm": "diff"})
        with self.assertRaises(ValueError):
            disk_planner.validate_account_spec({"username": "reims", "password": "secret", "hostname": "bad host"})
        acc = disk_planner.validate_account_spec({"username": "reims", "password": "secret", "keymap": "xx"})
        self.assertEqual(acc["keymap"], "br")

        with self.assertRaises(ValueError):
            disk_planner.validate_macos_choice({"macos": "monterey"})
        with self.assertRaises(ValueError):
            disk_planner.validate_macos_choice({"macos": "tahoe", "vm_name": "../bad"})
        later = disk_planner.validate_macos_choice({"macos": "later", "auto_create": True})
        self.assertFalse(later["auto_create"])
        self.assertEqual(later["status"], "skipped")


class TestExecutorCommandSequence(unittest.TestCase):
    def test_blank_ssd_free_space_uefi_sequence(self) -> None:
        disks = disk_planner.parse_lsblk_disks(_make_dualboot_lsblk())
        only_blank = [d for d in disks if d["name"] == "sda"]
        plan = disk_planner.build_install_plan(
            only_blank,
            {"mode": "free_space", "disk_path": "/dev/sda", "account": {"username": "reims", "password": "secret", "password_confirm": "secret"}},
            is_uefi=True,
        )
        logs: list[str] = []
        installer_exec.execute_install_plan(plan, ROOT, lambda _st, _pct, msg: logs.append(msg) if msg else None, dry_run=True)
        joined = "\n".join(logs)
        self.assertIn("parted -s /dev/sda mklabel gpt", joined)
        self.assertIn("mkpart ESP fat32", joined)
        self.assertIn("set 1 esp on", joined)
        self.assertIn("mkpart ReimsBox ext4", joined)
        self.assertIn("udevadm settle", joined)
        self.assertIn("mkfs.fat -F 32 -n EFI /dev/sda1", joined)
        self.assertIn("mkfs.ext4 -F -L ReimsBox /dev/sda2", joined)
        self.assertIn("/sys/firmware/efi/efivars", joined)
        self.assertIn("grub-install --target=x86_64-efi", joined)
        self.assertIn("update-grub", joined)
        # Ensure efivars unmounted cleanly before /sys
        efiv_u = joined.find("umount -lf /target/sys/firmware/efi/efivars")
        sys_u = joined.find("umount -lf /target/sys\n")
        self.assertGreater(efiv_u, 0)
        self.assertGreater(sys_u, efiv_u)


class TestInstallerHttpLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self.sample_disks = disk_planner.parse_lsblk_disks(
            _make_dualboot_lsblk(),
            parted_free_by_dev={"/dev/nvme0n1": _sample_parted_two_gaps()},
        )
        with server.PROG_LOCK:
            server.PROGRESS.update({"status": "idle", "stage": "", "pct": 0, "error": "", "logs": []})
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.InstallerHandler)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()

    def _req(self, path: str, body: dict[str, object] | None = None) -> tuple[int, bytes]:
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_static_traversal_blocked_and_api_install_lifecycle(self) -> None:
        code, _ = self._req("/static/../../disk_planner.py")
        self.assertIn(code, (403, 404))

        code, raw = self._req("/api/plan", {"mode": "invalid"})
        self.assertEqual(code, 400)

        with patch.object(server, "scan_disks", return_value=self.sample_disks), patch.object(server, "DRY_RUN", True):
            payload = {
                "mode": "free_space",
                "disk_path": "/dev/nvme0n1",
                "account": {"username": "reims", "password": "secret", "password_confirm": "secret", "hostname": "reimsbox"},
                "macos_choice": {"macos": "tahoe", "vm_name": "mac", "cpus": 6, "ram_gb": 10, "disk_gb": 80, "auto_create": True},
            }
            code, raw = self._req("/api/plan", payload)
            self.assertEqual(code, 200)
            plan = json.loads(raw.decode())
            self.assertNotIn("account_secret", plan)  # never leaks plaintext password!
            self.assertTrue(plan["ok"])

            code, raw = self._req("/api/install", payload)
            self.assertEqual(code, 200)
            # Second concurrent install should return 409 or already done quickly
            deadline = time.time() + 5.0
            final = {}
            while time.time() < deadline:
                _, pr = self._req("/api/progress")
                final = json.loads(pr.decode())
                if final["status"] in ("done", "failed"):
                    break
                time.sleep(0.05)
            self.assertEqual(final.get("status"), "done")
            self.assertEqual(final.get("pct"), 100)

            code, raw = self._req("/api/reboot", {})
            self.assertEqual(code, 200)
            self.assertIn("simulação", json.loads(raw.decode()).get("message", ""))

    def test_wifi_parser_escaped_colons(self) -> None:
        fake_out = "*:Cafe\\:5G:88:WPA2\n :Home\\:Net:52:WPA2\n"
        with patch("shutil.which", return_value="/usr/bin/nmcli"), patch.object(server, "_quick", return_value=(0, fake_out)):
            nets = server._list_wifi()
        self.assertEqual(nets[0]["ssid"], "Cafe:5G")
        self.assertTrue(nets[0]["active"])
        self.assertEqual(nets[1]["ssid"], "Home:Net")

    def test_ui_html_js_api_contract(self) -> None:
        html = (INST_DIR / "static" / "index.html").read_text(encoding="utf-8")
        js = (INST_DIR / "static" / "app.js").read_text(encoding="utf-8")
        srv = (INST_DIR / "server.py").read_text(encoding="utf-8")

        html_ids = set(re.findall(r'id="([^"]+)"', html))
        js_ids = set(re.findall(r"getElementById\('([^']+)'\)", js))
        self.assertEqual(sorted(js_ids - html_ids), [])

        srv_routes = set(re.findall(r'path\s*==\s*"(/api/[^"]+)"', srv))
        js_routes = set(re.findall(r"fetch\('(/api/[^'?]+)", js))
        self.assertEqual(sorted(js_routes - srv_routes), [])


if __name__ == "__main__":
    unittest.main()
