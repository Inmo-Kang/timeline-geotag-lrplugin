#!/usr/bin/env python3
"""Locale SSOT, build_locales.py idempotency/fail-closed, and Lua static invariant tests."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCALES_DIR = REPO_ROOT / "locales"
PLUGIN_DIR = REPO_ROOT / "TimelineGeotag.lrplugin"
SCRIPTS_DIR = REPO_ROOT / "scripts"
BUILD_LOCALES_SCRIPT = SCRIPTS_DIR / "build_locales.py"
VERIFY_LUA_SCRIPT = SCRIPTS_DIR / "verify_lua.py"
LOCALE_SAFE_JSON_LUA = PLUGIN_DIR / "LocaleSafeJson.lua"

SUPPORTED_LOCALES = ("en", "ko", "es", "ja", "zh_cn", "zh_tw")
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z0-9_]+)\}")


def _strip_lua_strings_and_comments(source: str) -> str:
    """Strip Lua comments (--, --[[...]]) and string literals so static operator checks ignore text."""
    out: list[str] = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        # Comments
        if ch == "-" and i + 1 < n and source[i + 1] == "-":
            i += 2
            # Check long comment --[=*[
            if i < n and source[i] == "[":
                j = i + 1
                while j < n and source[j] == "=":
                    j += 1
                if j < n and source[j] == "[":
                    eq = "=" * (j - i - 1)
                    close = "]" + eq + "]"
                    end = source.find(close, j + 1)
                    if end == -1:
                        break
                    out.append(" ")
                    i = end + len(close)
                    continue
            # Single-line comment
            nl = source.find("\n", i)
            if nl == -1:
                break
            out.append("\n")
            i = nl + 1
            continue

        # Long string [=*[ ... ]=*]
        if ch == "[":
            j = i + 1
            while j < n and source[j] == "=":
                j += 1
            if j < n and source[j] == "[":
                eq = "=" * (j - i - 1)
                close = "]" + eq + "]"
                end = source.find(close, j + 1)
                if end == -1:
                    break
                out.append(" ")
                i = end + len(close)
                continue

        # Quoted strings
        if ch in ('"', "'"):
            quote = ch
            i += 1
            while i < n:
                c = source[i]
                if c == "\\":
                    i += 2
                    continue
                if c == quote:
                    i += 1
                    break
                i += 1
            out.append('""')
            continue

        out.append(ch)
        i += 1

    return "".join(out)


class TestLocaleSSOTParity(unittest.TestCase):
    """Verify 1:1 key & {placeholder} parity across all 6 locale JSON files."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.locales: dict[str, dict[str, str]] = {}
        for loc in SUPPORTED_LOCALES:
            path = LOCALES_DIR / f"{loc}.json"
            cls.locales[loc] = json.loads(path.read_text(encoding="utf-8"))

    def test_all_six_locales_exist_and_match_keys_1_to_1(self) -> None:
        base_keys = set(self.locales["en"].keys())
        self.assertGreater(len(base_keys), 0)

        for loc in SUPPORTED_LOCALES:
            with self.subTest(locale=loc):
                cur_keys = set(self.locales[loc].keys())
                missing = sorted(base_keys - cur_keys)
                extra = sorted(cur_keys - base_keys)
                self.assertEqual(missing, [], f"[{loc}] missing keys: {missing}")
                self.assertEqual(extra, [], f"[{loc}] extra keys: {extra}")
                self.assertEqual(self.locales[loc].get("Meta/LocaleCode"), loc)

    def test_all_placeholders_match_1_to_1_and_no_empty_strings(self) -> None:
        base_map = self.locales["en"]
        base_placeholders = {k: set(PLACEHOLDER_RE.findall(v)) for k, v in base_map.items()}

        for loc in SUPPORTED_LOCALES:
            cur_map = self.locales[loc]
            for key, val in cur_map.items():
                with self.subTest(locale=loc, key=key):
                    self.assertIsInstance(val, str)
                    self.assertTrue(val.strip(), f"[{loc}] empty value for {key}")
                    self.assertNotIn("\r", val)
                    cur_ph = set(PLACEHOLDER_RE.findall(val))
                    self.assertEqual(
                        cur_ph,
                        base_placeholders[key],
                        f"[{loc}] placeholder mismatch for {key}: {cur_ph} vs {base_placeholders[key]}",
                    )
                    if key.startswith(("Plugin/", "Menu/")):
                        self.assertEqual(cur_ph, set(), f"[{loc}] {key} must not have placeholders")

    def test_spanish_locale_includes_spain_and_latam_dual_terms(self) -> None:
        es_map = self.locales["es"]
        all_es_text = "\n".join(es_map.values())

        # Spain terms
        self.assertIn("Ajustes", all_es_text)
        self.assertIn("Cronología", all_es_text)
        # Latin America terms
        self.assertIn("Configuración", all_es_text)
        self.assertIn("Rutas", all_es_text)

        # Verify critical guide entries explicitly pair both regional variants
        for key in ("Guide/AndroidPath", "Guide/IosPath", "Guide/Notice"):
            with self.subTest(key=key):
                text = es_map[key]
                self.assertIn("Ajustes", text)
                self.assertIn("Configuración", text)
                self.assertIn("Cronología", text)
                self.assertIn("Rutas", text)


class TestBuildLocalesIdempotencyAndFailClosed(unittest.TestCase):
    """Verify scripts/build_locales.py --check idempotency (exit 0) and fail-closed tamper detection (exit 1)."""

    def _run_build_check(self, repo_root: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(BUILD_LOCALES_SCRIPT), "--check", "--repo-root", str(repo_root)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_build_locales_check_passes_on_repo(self) -> None:
        proc = self._run_build_check(REPO_ROOT)
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)

    def test_build_locales_check_fails_closed_on_tampered_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            shutil.copytree(LOCALES_DIR, tmp_root / "locales")
            shutil.copytree(PLUGIN_DIR, tmp_root / "TimelineGeotag.lrplugin")

            # Clean copy must pass
            clean_proc = self._run_build_check(tmp_root)
            self.assertEqual(clean_proc.returncode, 0, msg=clean_proc.stdout + clean_proc.stderr)

            # 1) Tamper generated TranslatedStrings_es.txt -> exit 1
            es_txt = tmp_root / "TimelineGeotag.lrplugin" / "TranslatedStrings_es.txt"
            orig_es_txt = es_txt.read_bytes()
            es_txt.write_bytes(orig_es_txt + b"\n# tampered\n")
            tampered_txt_proc = self._run_build_check(tmp_root)
            self.assertEqual(tampered_txt_proc.returncode, 1)
            es_txt.write_bytes(orig_es_txt)

            # 2) Tamper generated i18n.lua -> exit 1
            i18n_lua = tmp_root / "TimelineGeotag.lrplugin" / "i18n.lua"
            orig_i18n = i18n_lua.read_bytes()
            i18n_lua.write_bytes(orig_i18n + b"\n-- tampered\n")
            tampered_lua_proc = self._run_build_check(tmp_root)
            self.assertEqual(tampered_lua_proc.returncode, 1)
            i18n_lua.write_bytes(orig_i18n)

            # 3) Tamper locale SSOT JSON (remove a key) -> exit 1
            ko_json_path = tmp_root / "locales" / "ko.json"
            orig_ko_text = ko_json_path.read_text(encoding="utf-8")
            ko_data = json.loads(orig_ko_text)
            ko_data.pop("Status/Ready")
            ko_json_path.write_text(json.dumps(ko_data, ensure_ascii=False, indent=2), encoding="utf-8")
            missing_key_proc = self._run_build_check(tmp_root)
            self.assertEqual(missing_key_proc.returncode, 1)
            ko_json_path.write_text(orig_ko_text, encoding="utf-8")

            # 4) Tamper locale SSOT JSON (mismatch placeholder) -> exit 1
            ja_json_path = tmp_root / "locales" / "ja.json"
            orig_ja_text = ja_json_path.read_text(encoding="utf-8")
            ja_data = json.loads(orig_ja_text)
            ja_data["Dialog/ExistingGpsCount"] = "GPSあり: {wrong_placeholder}"
            ja_json_path.write_text(json.dumps(ja_data, ensure_ascii=False, indent=2), encoding="utf-8")
            bad_ph_proc = self._run_build_check(tmp_root)
            self.assertEqual(bad_ph_proc.returncode, 1)


class TestLocaleSafeJsonStaticInvariants(unittest.TestCase):
    """Static verification of LocaleSafeJson.lua LC_NUMERIC & Lua 5.1 safety invariants."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_source = LOCALE_SAFE_JSON_LUA.read_text(encoding="utf-8")
        cls.code_only = _strip_lua_strings_and_comments(cls.raw_source)

    def test_os_dec_sep_detection_present(self) -> None:
        self.assertRegex(
            self.raw_source,
            r'local\s+OS_DEC_SEP\s*=\s*string\.match\(\s*tostring\(\s*1\.5\s*\)\s*,\s*"\^1\(\.\)5\$"\s*\)\s*or\s*"\."',
        )

    def test_single_variable_gsub_capture_before_tonumber(self) -> None:
        # Must NEVER pass string.gsub(...) directly as an argument to tonumber()
        # because Lua 5.1 forwards gsub's 2nd return value (count) as tonumber's radix base!
        self.assertNotRegex(self.code_only, r"\btonumber\s*\(\s*string\.gsub\s*\(")
        self.assertNotRegex(self.code_only, r"\btonumber\s*\([^)]*:gsub\s*\(")

        # Verify explicit single-local capture before tonumber()
        self.assertRegex(
            self.raw_source,
            r'local\s+\w+\s*=\s*string\.gsub\(\s*s\s*,\s*"%\."\s*,\s*OS_DEC_SEP_REPL\s*\)',
        )
        self.assertRegex(self.code_only, r"\btonumber\(\s*norm\s*\)")

    def test_empty_array_sentinel_present(self) -> None:
        self.assertIn("function M.emptyArray()", self.raw_source)
        self.assertIn("EMPTY_ARRAY_MT", self.raw_source)
        self.assertIn('return "[]"', self.raw_source)

    def test_no_lua51_incompatible_bitwise_operators_or_libs(self) -> None:
        # Lua 5.3+ bitwise operators (<<, >>, //, &, |) and Lua 5.2+/5.3+ stdlibs (bit32, utf8)
        forbidden_patterns = [
            (r"<<", "Lua 5.3 left shift operator '<<'"),
            (r">>", "Lua 5.3 right shift operator '>>'"),
            (r"//", "Lua 5.3 integer division operator '//'"),
            (r"&", "Lua 5.3 bitwise AND operator '&'"),
            (r"\|", "Lua 5.3 bitwise OR operator '|'"),
            (r"~(?!=)", "Lua 5.3 bitwise XOR/NOT operator '~'"),
            (r"\bbit32\b", "Lua 5.2 bit32 library"),
            (r"\butf8\.", "Lua 5.3 utf8 library"),
        ]
        for pattern, desc in forbidden_patterns:
            with self.subTest(forbidden=desc):
                self.assertIsNone(
                    re.search(pattern, self.code_only),
                    f"Found forbidden Lua 5.1-incompatible construct ({desc}) in LocaleSafeJson.lua",
                )


class TestVerifyLuaScript(unittest.TestCase):
    """Run scripts/verify_lua.py when present and require exit code 0."""

    def test_verify_lua_script_passes(self) -> None:
        if not VERIFY_LUA_SCRIPT.is_file():
            self.skipTest("scripts/verify_lua.py is not yet created")

        proc = subprocess.run(
            [sys.executable, str(VERIFY_LUA_SCRIPT)],
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"verify_lua.py failed (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
