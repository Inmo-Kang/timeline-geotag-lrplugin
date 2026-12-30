#!/usr/bin/env python3
"""Hybrid standalone binary runtime, stub CLI contract, packaging, and CI release tests (v1.2.0)."""

from __future__ import annotations

import ast
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_ROOT / "TimelineGeotag.lrplugin"
INFO_LUA = PLUGIN_DIR / "Info.lua"
PYTHON_RUNNER_LUA = PLUGIN_DIR / "PythonRunner.lua"
PLUGIN_INFO_PROVIDER_LUA = PLUGIN_DIR / "PluginInfoProvider.lua"
GEOTAG_DIALOG_LUA = PLUGIN_DIR / "GeotagDialog.lua"
MATCHER_CLI = REPO_ROOT / "python" / "matcher_cli.py"
GPX_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "sample_track.gpx"
BUILD_STANDALONE_SH = REPO_ROOT / "scripts" / "build_standalone.sh"
PACKAGE_RELEASE_SH = REPO_ROOT / "scripts" / "package_release.sh"
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"
LICENSE_FILE = REPO_ROOT / "LICENSE"
MAC_INSTALLER = REPO_ROOT / "installer" / "Install_or_Update_macOS.command"
WIN_INSTALLER = REPO_ROOT / "installer" / "Install_or_Update_Windows.bat"

EXPECTED_VERSION = "1.2.0"
EXPECTED_REPO_URL = "https://github.com/Inmo-Kang/timeline-geotag-lrplugin"
EXPECTED_RELEASES_URL = "https://github.com/Inmo-Kang/timeline-geotag-lrplugin/releases"
BINARY_PROBE_TOKEN = "TIMELINE_GEOTAG_BIN_OK"
UNIX_EPOCH_OFFSET = 978307200  # 2001-01-01T00:00:00Z


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _extract_info_lua_version(info_path: Path) -> str:
    text = info_path.read_text(encoding="utf-8")
    m_block = re.search(r"VERSION\s*=\s*\{([^}]*)\}", text, re.DOTALL)
    if not m_block:
        raise AssertionError("VERSION table not found in Info.lua")
    block = m_block.group(1)
    parts: dict[str, str] = {}
    for field in ("major", "minor", "revision"):
        m = re.search(rf"\b{field}\s*=\s*(\d+)\b", block)
        if not m:
            raise AssertionError(f"Missing {field} in Info.lua VERSION table")
        parts[field] = m.group(1)
    return f"{parts['major']}.{parts['minor']}.{parts['revision']}"


def _extract_matcher_engine_version(matcher_path: Path) -> str:
    tree = ast.parse(matcher_path.read_text(encoding="utf-8"), filename=str(matcher_path))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "ENGINE_VERSION":
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        return node.value.value
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "ENGINE_VERSION":
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    return node.value.value
    raise AssertionError("ENGINE_VERSION string constant not found in python/matcher_cli.py")


def _utc_iso_to_cocoa(iso_str: str) -> float:
    dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00")).astimezone(timezone.utc)
    return dt.timestamp() - UNIX_EPOCH_OFFSET


def _find_bash() -> str:
    """Resolve real bash executable (avoiding C:\\Windows\\System32\\bash.exe WSL stub on Windows)."""
    if os.name != "nt":
        return shutil.which("bash") or "bash"
    candidates = [
        Path(r"C:\Program Files\Git\bin\bash.exe"),
        Path(r"C:\Program Files\Git\usr\bin\bash.exe"),
    ]
    git_exe = shutil.which("git")
    if git_exe:
        git_root = Path(git_exe).resolve().parent.parent
        candidates.insert(0, git_root / "bin" / "bash.exe")
        candidates.insert(1, git_root / "usr" / "bin" / "bash.exe")
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        return found
    return "bash"


def _write_mock_standalone_stub(stub_path: Path) -> Path:
    """Create an executable mock standalone binary enforcing strict binary-mode CLI args."""
    stub_source = f"""#!{sys.executable}
import json
import sys
from pathlib import Path

args = sys.argv[1:]

# Binary mode MUST NEVER receive Python interpreter flags or matcher_cli.py path.
for tok in args:
    if tok in ("-X", "utf8") or tok.endswith("matcher_cli.py") or "matcher_cli.py" in tok:
        sys.stderr.write(f"FORBIDDEN_PYTHON_MODE_ARG: {{tok}}\\n")
        sys.exit(2)

if args == ["--probe"]:
    sys.stdout.write("{BINARY_PROBE_TOKEN}\\n{EXPECTED_VERSION}\\n")
    sys.stdout.flush()
    sys.exit(0)

if not (len(args) == 4 and args[0] == "--input" and args[2] == "--output"):
    sys.stderr.write(f"INVALID_BINARY_ARGS: {{args!r}}\\n")
    sys.exit(2)

in_path = Path(args[1])
out_path = Path(args[3])

sys.path.insert(0, {str(REPO_ROOT / "python")!r})
import matcher_cli  # noqa: E402

request = json.loads(in_path.read_text(encoding="utf-8"))
response = matcher_cli.process_request(request)
matcher_cli.write_json_atomic(str(out_path), response)
sys.exit(0)
"""
    stub_path.parent.mkdir(parents=True, exist_ok=True)
    stub_path.write_text(stub_source, encoding="utf-8", newline="\n")
    if os.name != "nt":
        os.chmod(stub_path, 0o755)
        return stub_path
    cmd_wrapper = stub_path.with_suffix(".cmd")
    cmd_wrapper.write_text(
        f'@echo off\r\n"{sys.executable}" "{stub_path}" %*\r\n',
        encoding="utf-8",
        newline="",
    )
    return cmd_wrapper


class TestMatcherCliProbeAndVersion(unittest.TestCase):
    """Verify matcher_cli.py --probe, CLI validation, Windows UTF-8 stream reconfigure, and version parity."""

    def test_probe_flag_outputs_token_and_version(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(MATCHER_CLI), "--probe"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            close_fds=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(lines, [BINARY_PROBE_TOKEN, EXPECTED_VERSION])

    def test_missing_input_or_output_without_probe_exits_2(self) -> None:
        cases = [
            [],
            ["--input", "/tmp/in.json"],
            ["--output", "/tmp/out.json"],
        ]
        for extra_args in cases:
            with self.subTest(args=extra_args):
                proc = subprocess.run(
                    [sys.executable, str(MATCHER_CLI), *extra_args],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    close_fds=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 2, msg=proc.stdout + proc.stderr)

    def test_windows_utf8_stream_reconfigure_present_in_main(self) -> None:
        source = MATCHER_CLI.read_text(encoding="utf-8")
        self.assertIn('hasattr(_stream, "reconfigure")', source)
        self.assertIn('.reconfigure(encoding="utf-8", errors="replace")', source)
        self.assertIn("for _stream in (sys.stdout, sys.stderr):", source)

    def test_info_lua_version_matches_matcher_cli_engine_version(self) -> None:
        info_ver = _extract_info_lua_version(INFO_LUA)
        engine_ver = _extract_matcher_engine_version(MATCHER_CLI)
        self.assertEqual(info_ver, EXPECTED_VERSION)
        self.assertEqual(engine_ver, EXPECTED_VERSION)
        self.assertEqual(info_ver, engine_ver)


class TestStubBinaryContract(unittest.TestCase):
    """Test real executable stub binary enforcing binary-mode arg separation and +x permissions."""

    def test_stub_binary_probe_real_gpx_match_and_arg_separation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tg_stub_") as tmpdir:
            tmp_root = Path(tmpdir)
            stub = _write_mock_standalone_stub(tmp_root / "bin" / "mac" / "matcher_cli")
            exec_prefix = ["cmd", "/c", str(stub)] if os.name == "nt" else [str(stub)]

            # 1) --probe returns token + version
            probe_proc = subprocess.run(
                [*exec_prefix, "--probe"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                close_fds=True,
                check=False,
            )
            self.assertEqual(probe_proc.returncode, 0, msg=probe_proc.stdout + probe_proc.stderr)
            self.assertEqual(
                [line.strip() for line in probe_proc.stdout.splitlines() if line.strip()],
                [BINARY_PROBE_TOKEN, EXPECTED_VERSION],
            )

            # 2) Direct binary-mode match (--input / --output ONLY, zero -X utf8 / matcher_cli.py)
            in_path = tmp_root / "in.json"
            out_path = tmp_root / "out.json"
            payload = {
                "schema_version": 1,
                "timeline_path": str(GPX_FIXTURE),
                "config": {
                    "tz_offset": "+00:00",
                    "clock_drift": "00:00",
                    "max_gap_minutes": 120,
                    "max_accuracy_meters": 65,
                    "skip_existing_gps": True,
                    "override_exif_tz": False,
                    "dry_run": True,
                },
                "photos": [
                    {
                        "id": "gpx-mid",
                        "filename": "MIDPOINT.JPG",
                        "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-03T01:01:00Z"),
                        "exif_tz_offset_sec": 0,
                        "has_gps": False,
                    }
                ],
            }
            in_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

            match_proc = subprocess.run(
                [*exec_prefix, "--input", str(in_path), "--output", str(out_path)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                close_fds=True,
                check=False,
            )
            self.assertEqual(match_proc.returncode, 0, msg=match_proc.stdout + match_proc.stderr)
            self.assertTrue(out_path.is_file())
            result = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["format_detected"], "gpx")
            self.assertEqual(result["summary"]["matched_total"], 1)
            self.assertEqual(result["results"][0]["tier"], "TIER1_HIGH_PRECISION")
            self.assertAlmostEqual(result["results"][0]["lat"], 37.5010, places=5)
            self.assertAlmostEqual(result["results"][0]["lon"], 127.0020, places=5)
            self.assertAlmostEqual(result["results"][0]["alt"], 150.0, places=3)

            # 3) Prefixing Python-mode args (-X utf8 matcher_cli.py) MUST fail with exit 2
            bad_out = tmp_root / "bad_out.json"
            bad_proc = subprocess.run(
                [
                    *exec_prefix,
                    "-X",
                    "utf8",
                    str(MATCHER_CLI),
                    "--input",
                    str(in_path),
                    "--output",
                    str(bad_out),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                close_fds=True,
                check=False,
            )
            self.assertEqual(bad_proc.returncode, 2, msg=bad_proc.stdout + bad_proc.stderr)
            self.assertIn("FORBIDDEN_PYTHON_MODE_ARG", bad_proc.stderr)
            self.assertFalse(bad_out.exists())

    @unittest.skipIf(os.name == "nt", "POSIX chmod +x permission test applies on macOS/POSIX")
    def test_stub_binary_permission_denied_and_restore(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tg_perm_") as tmpdir:
            stub = Path(tmpdir) / "bin" / "mac" / "matcher_cli"
            _write_mock_standalone_stub(stub)
            self.assertTrue(os.access(stub, os.X_OK))

            # Remove execute bit (0644) -> not executable
            os.chmod(stub, 0o644)
            self.assertFalse(os.access(stub, os.X_OK))
            with self.assertRaises(PermissionError):
                subprocess.run(
                    [str(stub), "--probe"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    close_fds=True,
                    check=False,
                )

            # Restore execute bit (0755) -> probe succeeds again
            os.chmod(stub, 0o755)
            self.assertTrue(os.access(stub, os.X_OK))
            proc = subprocess.run(
                [str(stub), "--probe"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
                close_fds=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            self.assertIn(BINARY_PROBE_TOKEN, proc.stdout)


class TestLuaHybridRuntimeContracts(unittest.TestCase):
    """Verify PythonRunner.lua, PluginInfoProvider.lua, GeotagDialog.lua, and scripts/*.sh contracts."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.runner_src = PYTHON_RUNNER_LUA.read_text(encoding="utf-8")
        cls.prefs_src = PLUGIN_INFO_PROVIDER_LUA.read_text(encoding="utf-8")
        cls.dialog_src = GEOTAG_DIALOG_LUA.read_text(encoding="utf-8")

    def test_python_runner_public_symbols_and_priority_order(self) -> None:
        for sym in (
            "function M.resolveBundledBinary(",
            "function M.getRuntimeCandidates(",
            "function M.buildMatcherCommand(",
            "function M.findRuntime(",
            "function M.clearRuntimeCache(",
            "function M.findPython(",
        ):
            with self.subTest(symbol=sym):
                self.assertIn(sym, self.runner_src)

        # Confirm 3-tier priority ordering inside getRuntimeCandidates: custom -> bundled -> system
        m_fn = re.search(
            r"function M\.getRuntimeCandidates\(.*?\nend",
            self.runner_src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_fn)
        fn_body = m_fn.group(0)
        idx_custom = fn_body.find('"custom"')
        idx_bundled = fn_body.find("M.resolveBundledBinary")
        idx_system = fn_body.find('"system"')
        self.assertNotEqual(idx_custom, -1)
        self.assertNotEqual(idx_bundled, -1)
        self.assertNotEqual(idx_system, -1)
        self.assertLess(idx_custom, idx_bundled)
        self.assertLess(idx_bundled, idx_system)

    def test_build_matcher_command_strictly_separates_binary_and_python_modes(self) -> None:
        m_fn = re.search(
            r"function M\.buildMatcherCommand\(.*?\nend",
            self.runner_src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_fn)
        fn_body = m_fn.group(0)

        m_branches = re.search(
            r'if\s+runtimeInfo\s+and\s+runtimeInfo\.mode\s*==\s*"binary"\s+then(.*?)else(.*?)end',
            fn_body,
            re.DOTALL,
        )
        self.assertIsNotNone(m_branches, "Could not locate binary/python mode branches in buildMatcherCommand")
        binary_branch = m_branches.group(1)
        python_branch = m_branches.group(2)

        # Binary branch: must pass --input/--output, must NOT inject -X utf8 or scriptPath
        self.assertIn("--input", binary_branch)
        self.assertIn("--output", binary_branch)
        self.assertNotIn("-X utf8", binary_branch)
        self.assertNotIn("scriptPath", binary_branch)

        # Python branch: must pass -X utf8 + scriptPath + --input/--output
        self.assertIn("-X utf8", python_branch)
        self.assertIn("scriptPath", python_branch)
        self.assertIn("--input", python_branch)
        self.assertIn("--output", python_branch)

    def test_find_runtime_cache_guard_err_path_promotion_and_mac_diagnostic_order(self) -> None:
        # 1) skipBinary cache guard in findRuntime
        self.assertRegex(
            self.runner_src,
            r'not\s*\(\s*skipBinary\s+and\s+cachedRuntime\.mode\s*==\s*"binary"\s*\)',
        )

        # 2) Top-level errRes.path promotion in runMatcher
        m_run = re.search(r"function M\.runMatcher\(.*", self.runner_src, re.DOTALL)
        self.assertIsNotNone(m_run)
        run_body = m_run.group(0)
        self.assertRegex(run_body, r"path\s*=\s*rtErr\s+and\s+rtErr\.path")
        self.assertIn("skipBinary = true", run_body)

        # 3) Exact macOS diagnostic order: test -x -> bad cpu type -> xattr -p com.apple.quarantine
        m_diag = re.search(
            r"local function diagnoseMacBinaryFailure\(.*?\nend",
            self.runner_src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_diag)
        diag_body = m_diag.group(0)
        idx_test_x = diag_body.find("test -x ")
        idx_chmod = diag_body.find("chmod u+x ")
        idx_bad_cpu = diag_body.find("bad cpu type")
        idx_xattr_p = diag_body.find("xattr -p com.apple.quarantine")
        self.assertNotEqual(idx_test_x, -1)
        self.assertNotEqual(idx_chmod, -1)
        self.assertNotEqual(idx_bad_cpu, -1)
        self.assertNotEqual(idx_xattr_p, -1)
        self.assertLess(idx_test_x, idx_chmod)
        self.assertLess(idx_chmod, idx_bad_cpu)
        self.assertLess(idx_bad_cpu, idx_xattr_p)

        # 4) Zero `xattr -d` / `xattr -dr` in PythonRunner.lua and scripts/*.sh
        xattr_del_re = re.compile(r"\bxattr\s+-[a-zA-Z]*d", re.IGNORECASE)
        self.assertIsNone(xattr_del_re.search(self.runner_src))
        for sh_path in sorted((REPO_ROOT / "scripts").glob("*.sh")):
            with self.subTest(script=sh_path.name):
                self.assertIsNone(
                    xattr_del_re.search(sh_path.read_text(encoding="utf-8")),
                    f"{sh_path.name} must never invoke xattr -d",
                )

    def test_plugin_info_provider_and_geotag_dialog_hybrid_diagnostics_wiring(self) -> None:
        # Info.lua metadata URL
        info_src = INFO_LUA.read_text(encoding="utf-8")
        self.assertIn(f'LrPluginInfoUrl = "{EXPECTED_REPO_URL}"', info_src)

        # PluginInfoProvider.lua
        self.assertIn("PythonRunner.findRuntime(prefs, true, nil)", self.prefs_src)
        self.assertIn(f'local RELEASES_URL = "{EXPECTED_RELEASES_URL}"', self.prefs_src)
        self.assertIn("local function onOpenReleasesPage()", self.prefs_src)
        self.assertIn("action = onOpenReleasesPage", self.prefs_src)
        self.assertNotIn("LrHttp", self.prefs_src)
        self.assertNotIn("LrSocket", self.prefs_src)
        for key in (
            "Prefs/EngineStatusBinaryBundled",
            "Prefs/EngineStatusBinaryCustom",
            "Prefs/EngineStatusPythonAuto",
            "Prefs/EngineStatusPythonCustom",
            "Prefs/EngineFallbackQuarantined",
            "Prefs/EngineFallbackPermission",
            "Prefs/OpenReleasesButton",
            "Error/BinaryQuarantined",
            "Error/BinaryPermissionDenied",
        ):
            with self.subTest(file="PluginInfoProvider.lua", key=key):
                self.assertIn(f'"{key}"', self.prefs_src)
        self.assertIn('"BINARY_QUARANTINED"', self.prefs_src)
        self.assertIn('"BINARY_PERMISSION_DENIED"', self.prefs_src)

        # GeotagDialog.lua
        m_trans = re.search(
            r"local function translateEngineError\(.*?\nend",
            self.dialog_src,
            re.DOTALL,
        )
        self.assertIsNotNone(m_trans)
        trans_body = m_trans.group(0)
        self.assertIn("result.path", trans_body)
        self.assertIn("result.details.path", trans_body)
        self.assertIn('"BINARY_QUARANTINED"', trans_body)
        self.assertIn('"Error/BinaryQuarantined"', trans_body)
        self.assertIn('"BINARY_PERMISSION_DENIED"', trans_body)
        self.assertIn('"Error/BinaryPermissionDenied"', trans_body)
        self.assertIn("{ path = errPath }", trans_body)


class TestBuildStandaloneScript(unittest.TestCase):
    """Verify scripts/build_standalone.sh --lite-only and PyInstaller-missing Fail-Closed behavior."""

    def test_build_standalone_lite_only_exits_0(self) -> None:
        proc = subprocess.run(
            [_find_bash(), str(BUILD_STANDALONE_SH), "--lite-only"],
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            close_fds=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertIn("--lite-only", proc.stdout)

    def test_build_standalone_fails_closed_without_pyinstaller(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tg_nopi_") as tmpdir:
            # Isolated fake Python wrapper that reports >= 3.9 but has NO PyInstaller module
            fake_helper = Path(tmpdir) / "fake_python_impl.py"
            fake_helper.write_text(
                """import sys
args = sys.argv[1:]
if len(args) >= 2 and args[0] == "-m" and args[1] == "PyInstaller":
    sys.stderr.write("No module named PyInstaller\\n")
    sys.exit(1)
if len(args) >= 2 and args[0] == "-c":
    exec(args[1])
    sys.exit(0)
sys.exit(0)
""",
                encoding="utf-8",
                newline="\n",
            )
            fake_py = Path(tmpdir) / "fake_python3"
            py_posix = Path(sys.executable).as_posix()
            helper_posix = fake_helper.as_posix()
            fake_py.write_text(
                f'#!/usr/bin/env bash\nexec "{py_posix}" "{helper_posix}" "$@"\n',
                encoding="utf-8",
                newline="\n",
            )
            if os.name != "nt":
                os.chmod(fake_py, 0o755)

            proc = subprocess.run(
                [
                    _find_bash(),
                    str(BUILD_STANDALONE_SH),
                    "--platform",
                    "mac",
                    "--python",
                    str(fake_py),
                ],
                cwd=str(REPO_ROOT),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                close_fds=True,
                check=False,
            )
            combined = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 1, msg=combined)
            self.assertIn(".venv-build", combined)
            self.assertIn("--lite-only", combined)


class TestPackageReleaseScriptIsolated(unittest.TestCase):
    """Verify scripts/package_release.sh in isolated --dist-dir (never touching repo dist/)."""

    def _parse_sha256sums(self, checksum_path: Path) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for line in checksum_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            parts = line.split("  ", 1)
            self.assertEqual(len(parts), 2, f"Malformed SHA256SUMS line: {line!r}")
            mapping[parts[1]] = parts[0]
        return mapping

    def _assert_zip_root_files(
        self,
        zf: zipfile.ZipFile,
        *,
        expect_mac_installer: bool,
        expect_win_installer: bool,
    ) -> None:
        names = zf.namelist()
        top_levels = {n.split("/", 1)[0] for n in names}
        expected_tops = {"TimelineGeotag.lrplugin", "LICENSE"}
        if expect_mac_installer:
            expected_tops.add("Install_or_Update_macOS.command")
        if expect_win_installer:
            expected_tops.add("Install_or_Update_Windows.bat")
        self.assertEqual(top_levels, expected_tops)

        # LICENSE parity + 0644
        self.assertIn("LICENSE", names)
        self.assertEqual(_sha256_bytes(zf.read("LICENSE")), _sha256_file(LICENSE_FILE))
        lic_info = zf.getinfo("LICENSE")
        self.assertEqual(lic_info.create_system, 3)
        self.assertEqual(stat.S_IMODE(lic_info.external_attr >> 16), 0o644)

        if expect_mac_installer:
            mac_raw = zf.read("Install_or_Update_macOS.command")
            self.assertEqual(_sha256_bytes(mac_raw), _sha256_file(MAC_INSTALLER))
            self.assertNotIn(b"\r", mac_raw)
            mac_info = zf.getinfo("Install_or_Update_macOS.command")
            self.assertEqual(mac_info.create_system, 3)
            self.assertEqual(stat.S_IMODE(mac_info.external_attr >> 16), 0o755)
        else:
            self.assertNotIn("Install_or_Update_macOS.command", names)

        if expect_win_installer:
            win_raw = zf.read("Install_or_Update_Windows.bat")
            self.assertEqual(_sha256_bytes(win_raw), _sha256_file(WIN_INSTALLER))
            self.assertIn(b"\r\n", win_raw)
            stripped = win_raw.replace(b"\r\n", b"")
            self.assertNotIn(b"\n", stripped)
            self.assertNotIn(b"\r", stripped)
            win_info = zf.getinfo("Install_or_Update_Windows.bat")
            self.assertEqual(win_info.create_system, 3)
            self.assertEqual(stat.S_IMODE(win_info.external_attr >> 16), 0o644)
        else:
            self.assertNotIn("Install_or_Update_Windows.bat", names)

    def test_package_lite_only_isolated(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tg_dist_lite_") as tmpdir:
            dist_dir = Path(tmpdir) / "dist"
            proc = subprocess.run(
                [
                    _find_bash(),
                    str(PACKAGE_RELEASE_SH),
                    "--lite-only",
                    "--skip-gates",
                    "--dist-dir",
                    str(dist_dir),
                ],
                cwd=str(REPO_ROOT),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
                close_fds=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)

            zip_name = f"TimelineGeotag-v{EXPECTED_VERSION}-lite.zip"
            zip_path = dist_dir / zip_name
            checksums_path = dist_dir / "SHA256SUMS.txt"
            self.assertTrue(zip_path.is_file())
            self.assertTrue(checksums_path.is_file())

            expected_matcher_sha = _sha256_file(MATCHER_CLI)
            with zipfile.ZipFile(zip_path, "r") as zf:
                self.assertIsNone(zf.testzip())
                self._assert_zip_root_files(zf, expect_mac_installer=True, expect_win_installer=True)
                names = zf.namelist()
                self.assertIn("TimelineGeotag.lrplugin/python/matcher_cli.py", names)
                self.assertEqual(
                    _sha256_bytes(zf.read("TimelineGeotag.lrplugin/python/matcher_cli.py")),
                    expected_matcher_sha,
                )
                bin_entries = [n for n in names if n.startswith("TimelineGeotag.lrplugin/bin/")]
                self.assertEqual(bin_entries, [])

            sums = self._parse_sha256sums(checksums_path)
            self.assertEqual(sums.get(zip_name), _sha256_file(zip_path))

    def test_package_macos_standalone_preserves_posix_exec_bit_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tg_dist_mac_") as tmpdir:
            tmp_root = Path(tmpdir)
            dist_dir = tmp_root / "dist"
            mock_bin = tmp_root / "mock_matcher_cli"
            _write_mock_standalone_stub(mock_bin)
            expected_bin_sha = _sha256_file(mock_bin)
            expected_matcher_sha = _sha256_file(MATCHER_CLI)

            proc = subprocess.run(
                [
                    _find_bash(),
                    str(PACKAGE_RELEASE_SH),
                    "--platform",
                    "macos",
                    "--binary",
                    str(mock_bin),
                    "--skip-gates",
                    "--dist-dir",
                    str(dist_dir),
                ],
                cwd=str(REPO_ROOT),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
                close_fds=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)

            zip_name = f"TimelineGeotag-v{EXPECTED_VERSION}-macos.zip"
            zip_path = dist_dir / zip_name
            checksums_path = dist_dir / "SHA256SUMS.txt"
            self.assertTrue(zip_path.is_file())
            self.assertTrue(checksums_path.is_file())

            mac_member = "TimelineGeotag.lrplugin/bin/mac/matcher_cli"
            py_member = "TimelineGeotag.lrplugin/python/matcher_cli.py"
            with zipfile.ZipFile(zip_path, "r") as zf:
                self.assertIsNone(zf.testzip())
                self._assert_zip_root_files(zf, expect_mac_installer=True, expect_win_installer=False)
                names = zf.namelist()
                self.assertIn(mac_member, names)
                self.assertIn(py_member, names)
                self.assertEqual(_sha256_bytes(zf.read(mac_member)), expected_bin_sha)
                self.assertEqual(_sha256_bytes(zf.read(py_member)), expected_matcher_sha)

                zi = zf.getinfo(mac_member)
                self.assertEqual(zi.create_system, 3)
                mode_bits = zi.external_attr >> 16
                self.assertEqual(mode_bits & 0o111, 0o111)
                self.assertEqual(stat.S_IMODE(mode_bits), 0o755)

            sums = self._parse_sha256sums(checksums_path)
            self.assertEqual(sums.get(zip_name), _sha256_file(zip_path))

    def test_package_windows_standalone_bundles_exe_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tg_dist_win_") as tmpdir:
            tmp_root = Path(tmpdir)
            dist_dir = tmp_root / "dist"
            mock_exe = tmp_root / "matcher_cli.exe"
            mock_exe.write_bytes(b"MZ\x90\x00MOCK_WINDOWS_STANDALONE_BINARY_V120")
            expected_exe_sha = _sha256_file(mock_exe)
            expected_matcher_sha = _sha256_file(MATCHER_CLI)

            proc = subprocess.run(
                [
                    _find_bash(),
                    str(PACKAGE_RELEASE_SH),
                    "--platform",
                    "windows",
                    "--binary",
                    str(mock_exe),
                    "--skip-gates",
                    "--dist-dir",
                    str(dist_dir),
                ],
                cwd=str(REPO_ROOT),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
                close_fds=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)

            zip_name = f"TimelineGeotag-v{EXPECTED_VERSION}-windows.zip"
            zip_path = dist_dir / zip_name
            checksums_path = dist_dir / "SHA256SUMS.txt"
            self.assertTrue(zip_path.is_file())
            self.assertTrue(checksums_path.is_file())

            win_member = "TimelineGeotag.lrplugin/bin/win/matcher_cli.exe"
            py_member = "TimelineGeotag.lrplugin/python/matcher_cli.py"
            with zipfile.ZipFile(zip_path, "r") as zf:
                self.assertIsNone(zf.testzip())
                self._assert_zip_root_files(zf, expect_mac_installer=False, expect_win_installer=True)
                names = zf.namelist()
                self.assertIn(win_member, names)
                self.assertIn(py_member, names)
                self.assertEqual(_sha256_bytes(zf.read(win_member)), expected_exe_sha)
                self.assertEqual(_sha256_bytes(zf.read(py_member)), expected_matcher_sha)

            sums = self._parse_sha256sums(checksums_path)
            self.assertEqual(sums.get(zip_name), _sha256_file(zip_path))


class TestReleaseWorkflowStructureAndSecurity(unittest.TestCase):
    """Validate .github/workflows/release.yml triggers, least-privilege permissions, matrix, and gates."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.yml = RELEASE_WORKFLOW.read_text(encoding="utf-8")

    def test_triggers_and_least_privilege_permissions(self) -> None:
        self.assertRegex(self.yml, r"(?m)^\s*push:\s*$")
        self.assertRegex(self.yml, r'(?m)^\s*tags:\s*\n\s*-\s*["\']v\*["\']')
        self.assertRegex(self.yml, r"(?m)^\s*workflow_dispatch:\s*$")

        # Top-level permissions: contents: read
        self.assertRegex(self.yml, r"(?m)^permissions:\s*\n\s+contents:\s+read\s*$")

        # publish-release job scopes permissions: contents: write
        m_pub = re.search(r"(?m)^  publish-release:.*", self.yml, re.DOTALL)
        self.assertIsNotNone(m_pub)
        pub_block = m_pub.group(0)
        self.assertRegex(pub_block, r"(?m)^    permissions:\s*\n\s+contents:\s+write\s*$")

    def test_matrix_gates_checksums_and_idempotent_gh_release(self) -> None:
        self.assertIn("macos-latest", self.yml)
        self.assertIn("windows-latest", self.yml)
        self.assertIn("build_locales.py --check", self.yml)
        self.assertIn("verify_lua.py", self.yml)
        self.assertIn("unittest", self.yml)
        self.assertIn("SHA256SUMS.txt", self.yml)
        self.assertIn("startsWith(github.ref, 'refs/tags/v')", self.yml)
        self.assertIn("gh release view", self.yml)
        self.assertIn("gh release upload", self.yml)
        self.assertIn("--clobber", self.yml)
        self.assertIn("gh release create", self.yml)


if __name__ == "__main__":
    unittest.main()
