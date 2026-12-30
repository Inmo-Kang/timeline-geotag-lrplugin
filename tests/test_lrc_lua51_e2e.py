#!/usr/bin/env python3
"""Real PUC-Rio Lua 5.1 VM bytecode compilation & headless LrC SDK E2E tests (v1.2.0)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_ROOT / "TimelineGeotag.lrplugin"
MOCK_SDK_LUA = REPO_ROOT / "tests" / "mock_lrc_sdk.lua"
GPX_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "sample_track.gpx"
MAC_COMPILED_BINARY = REPO_ROOT / "build" / "standalone" / "mac" / "matcher_cli"

PLUGIN_LUA_FILES = (
    "Info.lua",
    "PluginInit.lua",
    "PluginInfoProvider.lua",
    "GeotagDialog.lua",
    "PythonRunner.lua",
    "LocaleSafeJson.lua",
    "i18n.lua",
)

REQUIRE_LUA51 = os.environ.get("TIMELINE_GEOTAG_REQUIRE_LUA51") == "1"


def _detect_lua51_backend() -> tuple[Optional[str], Optional[Any]]:
    """Detect PUC-Rio Lua 5.1 runtime: prefer lupa.lua51, fallback to lua5.1 CLI."""
    try:
        import lupa.lua51 as lupa_lua51  # type: ignore

        rt = lupa_lua51.LuaRuntime(unpack_returned_tuples=True)
        ver = rt.eval("_VERSION")
        if ver == "Lua 5.1":
            return "lupa.lua51", lupa_lua51
    except Exception:
        pass

    candidates = [
        shutil.which("lua5.1"),
        str(REPO_ROOT / ".venv-build" / "bin" / "lua5.1"),
    ]
    for cand in candidates:
        if not cand or not Path(cand).is_file():
            continue
        try:
            proc = subprocess.run(
                [cand, "-v"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                close_fds=True,
                check=False,
            )
            combined = (proc.stdout or "") + (proc.stderr or "")
            if "Lua 5.1" in combined:
                return "cli", cand
        except OSError:
            continue

    return None, None


def _detect_luac51() -> Optional[str]:
    candidates = [
        shutil.which("luac5.1"),
        str(REPO_ROOT / ".venv-build" / "bin" / "luac5.1"),
    ]
    for cand in candidates:
        if not cand or not Path(cand).is_file():
            continue
        try:
            proc = subprocess.run(
                [cand, "-v"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                close_fds=True,
                check=False,
            )
            if "5.1" in ((proc.stdout or "") + (proc.stderr or "")):
                return cand
        except OSError:
            continue
    return None


def _host_exec(cmd: str) -> int:
    """Host subprocess callback injected into Lua 5.1 LrTasks.execute."""
    proc = subprocess.run(
        cmd,
        shell=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
        close_fds=True,
        check=False,
    )
    return int(proc.returncode)


def _write_fallback_binary_stub(dest_path: Path) -> None:
    """Fallback executable stub used only when REQUIRE_LUA51 is unset and binary isn't built."""
    stub_source = f"""#!{sys.executable}
import json
import sys
from pathlib import Path

args = sys.argv[1:]
for tok in args:
    if tok in ("-X", "utf8") or "matcher_cli.py" in tok:
        sys.stderr.write(f"FORBIDDEN_PYTHON_ARG: {{tok}}\\n")
        sys.exit(2)

if args == ["--probe"]:
    sys.stdout.write("TIMELINE_GEOTAG_BIN_OK\\n1.2.0\\n")
    sys.stdout.flush()
    sys.exit(0)

if not (len(args) == 4 and args[0] == "--input" and args[2] == "--output"):
    sys.stderr.write(f"INVALID_ARGS: {{args!r}}\\n")
    sys.exit(2)

sys.path.insert(0, {str(REPO_ROOT / "python")!r})
import matcher_cli  # noqa: E402

req = json.loads(Path(args[1]).read_text(encoding="utf-8"))
resp = matcher_cli.process_request(req)
matcher_cli.write_json_atomic(args[3], resp)
sys.exit(0)
"""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text(stub_source, encoding="utf-8", newline="\n")
    os.chmod(dest_path, 0o755)


class TestLrcLua51E2E(unittest.TestCase):
    """Real PUC-Rio Lua 5.1 VM bytecode and headless LrC SDK E2E test suite."""

    backend_kind: Optional[str] = None
    backend_obj: Optional[Any] = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.backend_kind, cls.backend_obj = _detect_lua51_backend()

    def _require_lua51_backend(self) -> tuple[str, Any]:
        if self.backend_kind is None or self.backend_obj is None:
            msg = (
                "Real PUC-Rio Lua 5.1 VM (lupa.lua51 or lua5.1 CLI) is unavailable. "
                "Install lupa in .venv-build or run with .venv-build/bin/python."
            )
            if REQUIRE_LUA51:
                self.fail(f"[FAIL-CLOSED TIMELINE_GEOTAG_REQUIRE_LUA51=1] {msg}")
            self.skipTest(msg)
        return self.backend_kind, self.backend_obj

    def _run_harness_scenario(
        self,
        scenario_name: str,
        plugin_dir: Path,
        config: dict[str, Any],
    ) -> dict[str, Any]:
        kind, obj = self._require_lua51_backend()
        with tempfile.TemporaryDirectory(prefix=f"tg_lua51_{scenario_name}_") as tmpdir:
            tmp_root = Path(tmpdir)
            ipc_tmp = tmp_root / "ipc_tmp"
            ipc_tmp.mkdir(parents=True, exist_ok=True)

            cfg = dict(config)
            cfg.setdefault("temp_dir", str(ipc_tmp))
            config_path = tmp_root / "config.json"
            report_path = tmp_root / "report.json"
            config_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

            if kind == "lupa.lua51":
                rt = obj.LuaRuntime(unpack_returned_tuples=True)
                self.assertEqual(rt.eval("_VERSION"), "Lua 5.1")
                harness = rt.eval("function(p) return assert(dofile(p)) end")(str(MOCK_SDK_LUA))
                harness.run_scenario(
                    scenario_name,
                    str(plugin_dir),
                    str(config_path),
                    str(report_path),
                    _host_exec,
                )
            else:
                proc = subprocess.run(
                    [
                        str(obj),
                        str(MOCK_SDK_LUA),
                        scenario_name,
                        str(plugin_dir),
                        str(config_path),
                        str(report_path),
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=90,
                    close_fds=True,
                    check=False,
                )
                if not report_path.is_file():
                    self.fail(
                        f"lua5.1 CLI scenario '{scenario_name}' failed without report "
                        f"(exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
                    )

            self.assertTrue(report_path.is_file(), f"Missing report JSON for {scenario_name}")
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report.get("lua_version"), "Lua 5.1")
            return report

    def test_all_seven_plugin_lua_files_compile_to_lua51_bytecode(self) -> None:
        kind, obj = self._require_lua51_backend()
        targets = [PLUGIN_DIR / fname for fname in PLUGIN_LUA_FILES] + [MOCK_SDK_LUA]
        self.assertEqual(len(PLUGIN_LUA_FILES), 7)

        if kind == "lupa.lua51":
            rt = obj.LuaRuntime(unpack_returned_tuples=True)
            self.assertEqual(rt.eval("_VERSION"), "Lua 5.1")
            compile_fn = rt.eval(
                """
                function(path)
                    assert(_VERSION == "Lua 5.1", "Expected Lua 5.1, got " .. tostring(_VERSION))
                    local fn, err = loadfile(path)
                    assert(fn, "loadfile failed: " .. tostring(err))
                    local dump = assert(string.dump(fn))
                    assert(string.byte(dump, 1) == 27 and string.sub(dump, 2, 4) == "Lua" and string.byte(dump, 5) == 0x51,
                        "Invalid Lua 5.1 bytecode header")
                    return #dump
                end
                """
            )
            for path in targets:
                with self.subTest(file=path.name):
                    self.assertTrue(path.is_file(), f"Missing Lua file: {path}")
                    bc_len = compile_fn(str(path))
                    self.assertGreater(bc_len, 16)
        else:
            lua_snippet = (
                'assert(_VERSION == "Lua 5.1"); '
                "local fn = assert(loadfile(arg[1])); "
                "local d = assert(string.dump(fn)); "
                'assert(string.byte(d, 1) == 27 and string.sub(d, 2, 4) == "Lua" and string.byte(d, 5) == 81)'
            )
            for path in targets:
                with self.subTest(file=path.name):
                    proc = subprocess.run(
                        [str(obj), "-e", lua_snippet, str(path)],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=30,
                        close_fds=True,
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)

        luac51 = _detect_luac51()
        if luac51:
            for path in targets:
                with self.subTest(luac51=path.name):
                    proc = subprocess.run(
                        [luac51, "-p", str(path)],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=15,
                        close_fds=True,
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)

    def test_scenario_1_yield_boundary_guard(self) -> None:
        report = self._run_harness_scenario(
            "yield_boundary_guard",
            PLUGIN_DIR,
            {
                "timeline_path": str(GPX_FIXTURE),
                "host_tz_sec": 0,
                "camera_tz_offset": "+00:00",
                "override_exif_tz": False,
                "photo_count": 1,
                "locales": ["en"],
                "binary_path": None,
            },
        )
        self.assertTrue(report["ok"], msg=f"yield_boundary_guard failed: {report.get('error')}")
        self.assertTrue(report["yield_boundary_lrtasks_ok"])
        pcall_err = str(report.get("yield_boundary_pcall_error") or "")
        self.assertIn("yield", pcall_err.lower())
        self.assertIn("c-call boundary", pcall_err.lower())
        self.assertGreaterEqual(report["yield_count"], 4)

    def test_scenario_2_tz_roundtrip_and_override_exif_tz(self) -> None:
        self._require_lua51_backend()
        numeric_cocoa_by_tz: dict[int, float] = {}

        for tz_sec, override_flag, sim_4key in (
            (32400, False, False),   # UTC+09:00 (KST)
            (-25200, True, False),   # UTC-07:00 (PDT) + override_exif_tz=True
            (0, False, True),        # UTC+00:00 + 4-key -> 3-key fallback
        ):
            with self.subTest(host_tz_sec=tz_sec, override_exif_tz=override_flag, sim_4key=sim_4key):
                report = self._run_harness_scenario(
                    "tz_roundtrip",
                    PLUGIN_DIR,
                    {
                        "timeline_path": str(GPX_FIXTURE),
                        "host_tz_sec": tz_sec,
                        "camera_tz_offset": "+09:00",
                        "override_exif_tz": override_flag,
                        "photo_count": 2,
                        "locales": ["en"],
                        "binary_path": None,
                        "simulate_4key_failure": sim_4key,
                    },
                )
                self.assertTrue(report["ok"], msg=f"tz_roundtrip failed: {report.get('error')}")
                reqs = report["captured_requests"]
                self.assertGreaterEqual(len(reqs), 1)
                first_req = reqs[0]
                self.assertEqual(first_req["config"]["tz_offset"], "+09:00")
                self.assertEqual(first_req["config"]["override_exif_tz"], override_flag)

                photos_by_id = {p["id"]: p for p in first_req["photos"]}
                self.assertIn("101", photos_by_id)
                self.assertIn("102", photos_by_id)
                numeric_cocoa_by_tz[tz_sec] = float(photos_by_id["101"]["capture_time_cocoa"])

                if sim_4key:
                    self.assertTrue(report["fallback_4key_triggered"])
                    # 3-key fallback strips ISO8601 key -> both photos use numeric isGMT=false path
                    self.assertIsNone(photos_by_id["102"].get("exif_tz_offset_sec"))
                    self.assertEqual(
                        float(photos_by_id["102"]["capture_time_cocoa"]),
                        numeric_cocoa_by_tz[tz_sec],
                    )
                else:
                    self.assertFalse(report["fallback_4key_triggered"])
                    self.assertIsNone(photos_by_id["101"].get("exif_tz_offset_sec"))
                    self.assertEqual(photos_by_id["102"].get("exif_tz_offset_sec"), 7200)

        # 0-second drift across +09:00, -07:00, and +00:00 host OS timezones!
        self.assertEqual(numeric_cocoa_by_tz[32400], numeric_cocoa_by_tz[0])
        self.assertEqual(numeric_cocoa_by_tz[-25200], numeric_cocoa_by_tz[0])

    def test_scenario_3_reopen_locale_6_preserves_state(self) -> None:
        all_locales = ["en", "ko", "es", "ja", "zh_cn", "zh_tw"]
        report = self._run_harness_scenario(
            "reopen_locale_6",
            PLUGIN_DIR,
            {
                "timeline_path": str(GPX_FIXTURE),
                "host_tz_sec": 32400,
                "camera_tz_offset": "+09:00",
                "override_exif_tz": False,
                "photo_count": 2,
                "locales": all_locales,
                "binary_path": None,
            },
        )
        self.assertTrue(report["ok"], msg=f"reopen_locale_6 failed: {report.get('error')}")
        self.assertEqual(report["locales_visited"], all_locales)
        self.assertGreaterEqual(report["reopen_count"], 5)
        self.assertEqual(report["preserved_timeline_path"], str(GPX_FIXTURE))
        self.assertEqual(report["preserved_clock_drift"], "+01:30")

    @unittest.skipIf(os.name == "nt", "macOS standalone binary E2E applies on macOS/POSIX")
    def test_scenario_4_dryrun_and_apply_binary_26_photos_and_releases_btn(self) -> None:
        self._require_lua51_backend()

        with tempfile.TemporaryDirectory(prefix="tg_plugin_bin_") as tmpdir:
            tmp_plugin = Path(tmpdir) / "TimelineGeotag.lrplugin"
            shutil.copytree(PLUGIN_DIR, tmp_plugin)
            dest_bin = tmp_plugin / "bin" / "mac" / "matcher_cli"

            if MAC_COMPILED_BINARY.is_file():
                dest_bin.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(MAC_COMPILED_BINARY, dest_bin)
                os.chmod(dest_bin, 0o755)
            elif REQUIRE_LUA51:
                self.fail(
                    f"[FAIL-CLOSED TIMELINE_GEOTAG_REQUIRE_LUA51=1] Missing compiled binary: "
                    f"{MAC_COMPILED_BINARY}"
                )
            else:
                _write_fallback_binary_stub(dest_bin)

            report = self._run_harness_scenario(
                "dryrun_and_apply_binary",
                tmp_plugin,
                {
                    "timeline_path": str(GPX_FIXTURE),
                    "host_tz_sec": 32400,
                    "camera_tz_offset": "+00:00",
                    "override_exif_tz": False,
                    "photo_count": 26,
                    "locales": ["en"],
                    "binary_path": str(dest_bin),
                },
            )

        self.assertTrue(report["ok"], msg=f"dryrun_and_apply_binary failed: {report.get('error')}")
        self.assertEqual(report["engine_mode"], "binary")
        self.assertGreaterEqual(len(report["captured_requests"]), 1)
        self.assertTrue(report["captured_requests"][0]["config"]["dry_run"])
        self.assertEqual(len(report["captured_requests"][0]["photos"]), 26)
        self.assertEqual(report["confirm_count"], 1)
        self.assertEqual(report["write_transactions"], 1)
        self.assertEqual(report["written_photo_count"], 26)
        self.assertTrue(set(report["written_keys"]).issubset({"gps", "gpsAltitude"}))
        self.assertIn("gps", report["written_keys"])
        self.assertIn("gpsAltitude", report["written_keys"])
        # 26 writes + WRITE_YIELD_INTERVAL=25 yield + execute yields
        self.assertGreater(report["yield_count"], 26)
        self.assertEqual(
            report["releases_command"],
            'open "https://github.com/Inmo-Kang/timeline-geotag-lrplugin/releases" < /dev/null > /dev/null 2>&1',
        )


if __name__ == "__main__":
    unittest.main()
