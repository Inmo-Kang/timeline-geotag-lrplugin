#!/usr/bin/env python3
"""Isolated tests for macOS and Windows one-click installers and .gitattributes (v1.2.0).

SAFETY GUARANTEE:
Never touches ~/Library/Application Support/Adobe/Lightroom/Modules or %APPDATA%.
All install/update/uninstall executions operate strictly inside tempfile.TemporaryDirectory().
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALLER_DIR = REPO_ROOT / "installer"
MAC_INSTALLER = INSTALLER_DIR / "Install_or_Update_macOS.command"
WIN_INSTALLER = INSTALLER_DIR / "Install_or_Update_Windows.bat"
GITATTRIBUTES = REPO_ROOT / ".gitattributes"
PLUGIN_DIR = REPO_ROOT / "TimelineGeotag.lrplugin"


def _stage_mock_release_dir(release_root: Path, include_mac: bool = True, include_win: bool = True) -> Path:
    """Create an isolated extracted-ZIP layout inside $TMPDIR."""
    release_root.mkdir(parents=True, exist_ok=True)
    if include_mac:
        dst_mac = release_root / MAC_INSTALLER.name
        shutil.copy2(MAC_INSTALLER, dst_mac)
        if os.name != "nt":
            os.chmod(dst_mac, 0o755)
    if include_win:
        shutil.copy2(WIN_INSTALLER, release_root / WIN_INSTALLER.name)

    staged_plugin = release_root / "TimelineGeotag.lrplugin"
    staged_plugin.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PLUGIN_DIR / "Info.lua", staged_plugin / "Info.lua")
    (staged_plugin / "release_marker.txt").write_text("v1.2.0-fresh\n", encoding="utf-8")

    mac_bin = staged_plugin / "bin" / "mac" / "matcher_cli"
    mac_bin.parent.mkdir(parents=True, exist_ok=True)
    mac_bin.write_text("#!/bin/sh\necho ok\n", encoding="utf-8", newline="\n")
    if os.name != "nt":
        # Deliberately strip +x in staged copy to verify installer enforces 0755
        os.chmod(mac_bin, 0o644)

    return staged_plugin


class TestInstallerFormattingAndAttributes(unittest.TestCase):
    """Cross-platform EOL, permission, flag, and .gitattributes checks."""

    def test_gitattributes_enforces_eol_without_git_lfs(self) -> None:
        self.assertTrue(GITATTRIBUTES.is_file(), f"Missing {GITATTRIBUTES}")
        text = GITATTRIBUTES.read_text(encoding="utf-8")
        self.assertIn("*.bat text eol=crlf", text)
        self.assertIn("*.command text eol=lf", text)
        self.assertIn("*.sh text eol=lf", text)
        self.assertNotIn("filter=lfs", text)

    def test_mac_installer_is_lf_only_and_executable(self) -> None:
        self.assertTrue(MAC_INSTALLER.is_file(), f"Missing {MAC_INSTALLER}")
        raw = MAC_INSTALLER.read_bytes()
        self.assertTrue(raw.startswith(b"#!/usr/bin/env bash\n"))
        self.assertNotIn(b"\r", raw, "Install_or_Update_macOS.command must be LF-only (0 CR bytes)")

        if os.name != "nt":
            mode = stat.S_IMODE(MAC_INSTALLER.stat().st_mode)
            self.assertEqual(mode, 0o755, f"Expected 0755 on {MAC_INSTALLER.name}, got {oct(mode)}")

    def test_win_installer_is_strict_crlf_and_supports_required_flags(self) -> None:
        self.assertTrue(WIN_INSTALLER.is_file(), f"Missing {WIN_INSTALLER}")
        raw = WIN_INSTALLER.read_bytes()
        self.assertIn(b"\r\n", raw, "Install_or_Update_Windows.bat must use CRLF line endings")
        without_crlf = raw.replace(b"\r\n", b"")
        self.assertNotIn(b"\n", without_crlf, "Found bare LF (\\n) in Install_or_Update_Windows.bat")
        self.assertNotIn(b"\r", without_crlf, "Found bare CR (\\r) in Install_or_Update_Windows.bat")

        text = raw.decode("utf-8")
        for token in (
            "chcp 65001",
            "setlocal EnableExtensions DisableDelayedExpansion",
            "--uninstall",
            "--non-interactive",
            "--target-dir",
            "TIMELINE_GEOTAG_INSTALL_DIR",
            "TimelineGeotag.lrplugin",
        ):
            with self.subTest(token=token):
                self.assertIn(token, text)


@unittest.skipIf(os.name == "nt", "macOS bash installer tests run on POSIX hosts")
class TestMacInstallerIsolated(unittest.TestCase):
    """Test Install_or_Update_macOS.command syntax and lifecycle strictly inside $TMPDIR."""

    def test_bash_syntax_check_passes(self) -> None:
        proc = subprocess.run(
            ["bash", "-n", str(MAC_INSTALLER)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
            close_fds=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)

    def test_fresh_install_clean_update_env_priority_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tg_mac_inst_") as tmpdir:
            root = Path(tmpdir)
            release_dir = root / "extracted_release"
            modules_dir = root / "mock_modules"
            alt_env_dir = root / "env_modules"
            staged_plugin = _stage_mock_release_dir(release_dir, include_mac=True, include_win=False)
            installer = release_dir / MAC_INSTALLER.name

            # 1) Fresh install using --target-dir (overrides TIMELINE_GEOTAG_INSTALL_DIR)
            env = dict(os.environ)
            env["TIMELINE_GEOTAG_INSTALL_DIR"] = str(alt_env_dir)
            proc1 = subprocess.run(
                [str(installer), "--non-interactive", "--target-dir", str(modules_dir)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                env=env,
                close_fds=True,
                check=False,
            )
            self.assertEqual(proc1.returncode, 0, msg=proc1.stdout + proc1.stderr)
            installed_plugin = modules_dir / "TimelineGeotag.lrplugin"
            self.assertTrue((installed_plugin / "Info.lua").is_file())
            self.assertFalse((alt_env_dir / "TimelineGeotag.lrplugin").exists())

            installed_bin = installed_plugin / "bin" / "mac" / "matcher_cli"
            self.assertTrue(installed_bin.is_file())
            self.assertEqual(stat.S_IMODE(installed_bin.stat().st_mode), 0o755)
            # Zero leftover staging/backup directories
            self.assertEqual(
                [p.name for p in modules_dir.iterdir()],
                ["TimelineGeotag.lrplugin"],
            )

            # 2) Clean update removes stale files from previous version (via env var)
            stale_file = installed_plugin / "OBSOLETE_V100_ARTIFACT.lua"
            stale_file.write_text("-- stale\n", encoding="utf-8")
            (staged_plugin / "release_marker.txt").write_text("v1.2.0-updated\n", encoding="utf-8")

            env_update = dict(os.environ)
            env_update["TIMELINE_GEOTAG_INSTALL_DIR"] = str(modules_dir)
            proc2 = subprocess.run(
                [str(installer), "--non-interactive"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                env=env_update,
                close_fds=True,
                check=False,
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stdout + proc2.stderr)
            self.assertFalse(stale_file.exists(), "Stale file from older version must be removed on clean update")
            self.assertEqual(
                (installed_plugin / "release_marker.txt").read_text(encoding="utf-8"),
                "v1.2.0-updated\n",
            )
            self.assertEqual(
                [p.name for p in modules_dir.iterdir()],
                ["TimelineGeotag.lrplugin"],
            )

            # 3) Uninstall cleanly removes target plugin
            proc3 = subprocess.run(
                [str(installer), "--uninstall", "--non-interactive", "--target-dir", str(modules_dir)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                close_fds=True,
                check=False,
            )
            self.assertEqual(proc3.returncode, 0, msg=proc3.stdout + proc3.stderr)
            self.assertFalse(installed_plugin.exists())

            # 4) Second uninstall when already absent exits 0 cleanly
            proc4 = subprocess.run(
                [str(installer), "--uninstall", "--non-interactive", "--target-dir", str(modules_dir)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                close_fds=True,
                check=False,
            )
            self.assertEqual(proc4.returncode, 0, msg=proc4.stdout + proc4.stderr)

    def test_refuses_symlink_target_and_missing_source(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tg_mac_guard_") as tmpdir:
            root = Path(tmpdir)
            release_dir = root / "extracted_release"
            modules_dir = root / "mock_modules"
            outside_dir = root / "outside_important_dir"
            outside_dir.mkdir(parents=True, exist_ok=True)
            sentinel = outside_dir / "keep_me.txt"
            sentinel.write_text("precious\n", encoding="utf-8")

            _stage_mock_release_dir(release_dir, include_mac=True, include_win=False)
            installer = release_dir / MAC_INSTALLER.name

            modules_dir.mkdir(parents=True, exist_ok=True)
            symlink_target = modules_dir / "TimelineGeotag.lrplugin"
            os.symlink(outside_dir, symlink_target)

            # Install onto symlink target MUST be rejected
            proc_inst = subprocess.run(
                [str(installer), "--non-interactive", "--target-dir", str(modules_dir)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                close_fds=True,
                check=False,
            )
            self.assertNotEqual(proc_inst.returncode, 0, msg=proc_inst.stdout + proc_inst.stderr)
            self.assertIn("symbolic link", (proc_inst.stdout + proc_inst.stderr).lower())
            self.assertTrue(symlink_target.is_symlink())
            self.assertTrue(sentinel.is_file())

            # Uninstall on symlink target MUST also be rejected
            proc_uninst = subprocess.run(
                [str(installer), "--uninstall", "--non-interactive", "--target-dir", str(modules_dir)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                close_fds=True,
                check=False,
            )
            self.assertNotEqual(proc_uninst.returncode, 0, msg=proc_uninst.stdout + proc_uninst.stderr)
            self.assertTrue(symlink_target.is_symlink())
            self.assertTrue(sentinel.is_file())

            # Missing sibling TimelineGeotag.lrplugin source MUST fail cleanly
            empty_dir = root / "orphan_installer_dir"
            empty_dir.mkdir(parents=True, exist_ok=True)
            orphan_inst = empty_dir / MAC_INSTALLER.name
            shutil.copy2(MAC_INSTALLER, orphan_inst)
            os.chmod(orphan_inst, 0o755)
            proc_missing = subprocess.run(
                [str(orphan_inst), "--non-interactive", "--target-dir", str(root / "fresh_mod")],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                close_fds=True,
                check=False,
            )
            self.assertNotEqual(proc_missing.returncode, 0, msg=proc_missing.stdout + proc_missing.stderr)


@unittest.skipUnless(os.name == "nt", "Windows .bat execution test runs natively on Windows CI")
class TestWindowsInstallerNativeIsolated(unittest.TestCase):
    """Native Windows execution test for Install_or_Update_Windows.bat strictly inside $TMPDIR."""

    def test_windows_fresh_install_clean_update_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tg_win_inst_") as tmpdir:
            root = Path(tmpdir)
            release_dir = root / "extracted_release"
            modules_dir = root / "mock_modules"
            staged_plugin = _stage_mock_release_dir(release_dir, include_mac=False, include_win=True)
            installer = release_dir / WIN_INSTALLER.name

            # 1) Fresh install
            proc1 = subprocess.run(
                ["cmd", "/c", str(installer), "--non-interactive", "--target-dir", str(modules_dir)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc1.returncode, 0, msg=proc1.stdout + proc1.stderr)
            installed_plugin = modules_dir / "TimelineGeotag.lrplugin"
            self.assertTrue((installed_plugin / "Info.lua").is_file())

            # 2) Clean update removes stale file
            stale_file = installed_plugin / "OBSOLETE_V100_ARTIFACT.lua"
            stale_file.write_text("-- stale\n", encoding="utf-8")
            (staged_plugin / "release_marker.txt").write_text("v1.2.0-updated\n", encoding="utf-8")

            proc2 = subprocess.run(
                ["cmd", "/c", str(installer), "--non-interactive", "--target-dir", str(modules_dir)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stdout + proc2.stderr)
            self.assertFalse(stale_file.exists())
            self.assertEqual(
                (installed_plugin / "release_marker.txt").read_text(encoding="utf-8"),
                "v1.2.0-updated\n",
            )

            # 3) Uninstall
            proc3 = subprocess.run(
                [
                    "cmd",
                    "/c",
                    str(installer),
                    "--uninstall",
                    "--non-interactive",
                    "--target-dir",
                    str(modules_dir),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc3.returncode, 0, msg=proc3.stdout + proc3.stderr)
            self.assertFalse(installed_plugin.exists())


if __name__ == "__main__":
    unittest.main()
