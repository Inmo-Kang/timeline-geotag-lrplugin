#!/usr/bin/env python3
"""Locale SSOT compiler and validator for TimelineGeotag.lrplugin.

Reads locales/{en,ko,es,ja,zh_cn,zh_tw}.json, enforces fail-closed invariants,
and generates:
  1. TimelineGeotag.lrplugin/TranslatedStrings_{en,ko,es,ja,zh_cn,zh_tw}.txt
  2. TimelineGeotag.lrplugin/i18n.lua

Use --check to verify byte-for-byte idempotency against generated files on disk.
Python 3.9+ standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Set, Tuple

SUPPORTED_LOCALES: Tuple[str, ...] = ("en", "ko", "es", "ja", "zh_cn", "zh_tw")
LANGUAGE_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto (LrC)", "auto"),
    ("English", "en"),
    ("한국어", "ko"),
    ("Español", "es"),
    ("日本語", "ja"),
    ("简体中文", "zh_cn"),
    ("繁體中文", "zh_tw"),
)

KEY_PATTERN = re.compile(r"^[A-Za-z0-9_]+/[A-Za-z0-9_]+$")
PLACEHOLDER_PATTERN = re.compile(r"\{([A-Za-z0-9_]+)\}")
ZSTRING_PLACEHOLDER_RE = re.compile(r"\^[0-9]")
NO_PLACEHOLDER_PREFIXES: Tuple[str, ...] = ("Plugin/", "Menu/")


def _no_duplicate_keys_hook(pairs: List[Tuple[str, object]]) -> Dict[str, object]:
    result: Dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


def extract_placeholders(text: str) -> Set[str]:
    """Extract {name} placeholders and reject malformed brace usage."""
    stripped = PLACEHOLDER_PATTERN.sub("", text)
    if "{" in stripped or "}" in stripped:
        raise ValueError(f"Malformed brace/placeholder syntax in value: {text!r}")
    return set(PLACEHOLDER_PATTERN.findall(text))


def load_and_validate_locales(locales_dir: Path) -> Dict[str, Dict[str, str]]:
    """Load all 6 locale JSON files and enforce all fail-closed invariants."""
    errors: List[str] = []
    loaded: Dict[str, Dict[str, str]] = {}

    for locale in SUPPORTED_LOCALES:
        path = locales_dir / f"{locale}.json"
        if not path.is_file():
            errors.append(f"Missing locale file: {path}")
            continue
        try:
            raw_text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            errors.append(f"Invalid UTF-8 in {path}: {exc}")
            continue
        except OSError as exc:
            errors.append(f"Cannot read {path}: {exc}")
            continue

        try:
            parsed = json.loads(raw_text, object_pairs_hook=_no_duplicate_keys_hook)
        except (json.JSONDecodeError, ValueError) as exc:
            errors.append(f"Invalid JSON in {path}: {exc}")
            continue

        if not isinstance(parsed, dict) or not parsed:
            errors.append(f"Locale file {path} must be a non-empty JSON object")
            continue

        clean_map: Dict[str, str] = {}
        for k, v in parsed.items():
            if not isinstance(k, str) or not KEY_PATTERN.match(k):
                errors.append(f"[{locale}] Invalid flat key format (expected Section/Key): {k!r}")
                continue
            if not isinstance(v, str):
                errors.append(f"[{locale}] Value for {k!r} must be a string, got {type(v).__name__}")
                continue
            if not v.strip():
                errors.append(f"[{locale}] Empty or whitespace-only string for key {k!r}")
                continue
            if "\r" in v:
                errors.append(f"[{locale}] CR (\\r) character forbidden in key {k!r}")
                continue
            if ZSTRING_PLACEHOLDER_RE.search(v):
                errors.append(
                    f"[{locale}] Adobe ZString placeholder (^0..^9) forbidden in key {k!r}: {v!r}"
                )
                continue
            try:
                placeholders = extract_placeholders(v)
            except ValueError as exc:
                errors.append(f"[{locale}] {k}: {exc}")
                continue

            if k.startswith(NO_PLACEHOLDER_PREFIXES) and placeholders:
                errors.append(
                    f"[{locale}] Key {k!r} must not contain placeholders, found {sorted(placeholders)}"
                )
            clean_map[k] = v

        if clean_map.get("Meta/LocaleCode") != locale:
            errors.append(
                f"[{locale}] Meta/LocaleCode must equal {locale!r}, got {clean_map.get('Meta/LocaleCode')!r}"
            )

        loaded[locale] = clean_map

    if errors:
        raise ValueError("\n".join(errors))

    # Cross-locale 1:1 key set and placeholder set parity
    base_locale = "en"
    base_map = loaded[base_locale]
    base_keys = set(base_map.keys())
    base_placeholders = {k: extract_placeholders(v) for k, v in base_map.items()}

    required_keys = ("Meta/LocaleCode", "Plugin/Name", "Menu/GeotagFromTimeline")
    for req in required_keys:
        if req not in base_keys:
            errors.append(f"Required key missing from {base_locale}.json: {req!r}")

    for locale in SUPPORTED_LOCALES:
        if locale == base_locale:
            continue
        cur_map = loaded[locale]
        cur_keys = set(cur_map.keys())
        missing = sorted(base_keys - cur_keys)
        extra = sorted(cur_keys - base_keys)
        if missing:
            errors.append(f"[{locale}] Missing keys compared to {base_locale}.json: {missing}")
        if extra:
            errors.append(f"[{locale}] Extra keys compared to {base_locale}.json: {extra}")

        for k in sorted(base_keys & cur_keys):
            cur_ph = extract_placeholders(cur_map[k])
            if cur_ph != base_placeholders[k]:
                errors.append(
                    f"[{locale}] Placeholder mismatch for {k!r}: "
                    f"expected {sorted(base_placeholders[k])}, got {sorted(cur_ph)}"
                )

    if errors:
        raise ValueError("\n".join(errors))

    return loaded


def escape_lrc_string(value: str) -> str:
    """Escape a string value for Lightroom Classic TranslatedStrings_*.txt (Adobe ZString)."""
    out = value.replace("\\", "\\\\")
    out = out.replace('"', '\\"')
    out = out.replace("^", "^^")
    out = out.replace("\n", "^n")
    out = out.replace("\t", "^t")
    return out


def escape_lua_string(value: str) -> str:
    """Escape a string value for a double-quoted Lua 5.1 string literal."""
    out = value.replace("\\", "\\\\")
    out = out.replace('"', '\\"')
    out = out.replace("\n", "\\n")
    out = out.replace("\r", "\\r")
    out = out.replace("\t", "\\t")
    return out


def render_translated_strings(locale_map: Dict[str, str]) -> bytes:
    """Render deterministic UTF-8 content for TranslatedStrings_<locale>.txt."""
    lines: List[str] = []
    for key in sorted(locale_map.keys()):
        escaped = escape_lrc_string(locale_map[key])
        lines.append(f'"$$$/TimelineGeotag/{key}={escaped}"')
    content = "\n".join(lines) + "\n"
    return content.encode("utf-8")


def render_i18n_lua(all_locales: Dict[str, Dict[str, str]]) -> bytes:
    """Render deterministic UTF-8 content for TimelineGeotag.lrplugin/i18n.lua."""
    lines: List[str] = [
        "-- Auto-generated by scripts/build_locales.py. Do not edit manually.",
        "-- Source of truth: locales/{en,ko,es,ja,zh_cn,zh_tw}.json",
        "",
        "local M = {}",
        "",
        "M.SUPPORTED_LOCALES = { "
        + ", ".join(f'"{loc}"' for loc in SUPPORTED_LOCALES)
        + " }",
        "",
        "M.SUPPORTED_LOCALE_SET = {",
    ]
    for loc in SUPPORTED_LOCALES:
        lines.append(f"    {loc} = true,")
    lines.append("}")
    lines.append("")
    lines.append("M.LANGUAGE_OPTIONS = {")
    for title, value in LANGUAGE_OPTIONS:
        lines.append(
            f'    {{ title = "{escape_lua_string(title)}", value = "{escape_lua_string(value)}" }},'
        )
    lines.append("}")
    lines.append("")
    lines.append("M.STRINGS = {")

    for loc in SUPPORTED_LOCALES:
        lines.append(f"    {loc} = {{")
        loc_map = all_locales[loc]
        for key in sorted(loc_map.keys()):
            k_esc = escape_lua_string(key)
            v_esc = escape_lua_string(loc_map[key])
            lines.append(f'        ["{k_esc}"] = "{v_esc}",')
        lines.append("    },")

    lines.extend(
        [
            "}",
            "",
            "function M.detectLrLocale()",
            "    local detected = nil",
            '    if type(LOC) == "function" then',
            "        local ok, val = pcall(function()",
            '            return LOC "$$$/TimelineGeotag/Meta/LocaleCode=en"',
            "        end)",
            '        if ok and type(val) == "string" then',
            "            detected = val",
            "        end",
            "    end",
            "    if detected and M.SUPPORTED_LOCALE_SET[detected] then",
            "        return detected",
            "    end",
            '    return "en"',
            "end",
            "",
            "function M.resolveLocale(pref)",
            '    if type(pref) == "string" and pref ~= "" and pref ~= "auto" then',
            "        if M.SUPPORTED_LOCALE_SET[pref] then",
            "            return pref",
            "        end",
            '        local normalized = string.gsub(string.lower(pref), "%-", "_")',
            "        if M.SUPPORTED_LOCALE_SET[normalized] then",
            "            return normalized",
            "        end",
            "    end",
            "    return M.detectLrLocale()",
            "end",
            "",
            "function M.t(locale, key, params)",
            '    local resolved = (type(locale) == "string" and M.SUPPORTED_LOCALE_SET[locale])',
            "        and locale",
            "        or M.resolveLocale(locale)",
            '    local tbl = M.STRINGS[resolved] or M.STRINGS["en"]',
            '    local tpl = tbl[key] or M.STRINGS["en"][key] or tostring(key)',
            '    if type(params) ~= "table" then',
            "        return tpl",
            "    end",
            '    local rendered = string.gsub(tpl, "{([%w_]+)}", function(k)',
            "        local v = params[k]",
            "        if v == nil then",
            '            return "{" .. k .. "}"',
            "        end",
            "        return tostring(v)",
            "    end)",
            "    return rendered",
            "end",
            "",
            "return M",
            "",
        ]
    )
    return "\n".join(lines).encode("utf-8")


def build_artifacts(repo_root: Path) -> Dict[Path, bytes]:
    """Validate locales and produce the complete map of output paths to bytes."""
    locales_dir = repo_root / "locales"
    plugin_dir = repo_root / "TimelineGeotag.lrplugin"
    all_locales = load_and_validate_locales(locales_dir)

    artifacts: Dict[Path, bytes] = {}
    for loc in SUPPORTED_LOCALES:
        out_txt = plugin_dir / f"TranslatedStrings_{loc}.txt"
        artifacts[out_txt] = render_translated_strings(all_locales[loc])

    artifacts[plugin_dir / "i18n.lua"] = render_i18n_lua(all_locales)
    return artifacts


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_bytes(data)
    os.replace(tmp_path, path)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compile and validate TimelineGeotag locale SSOT files."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify on-disk generated files match compiler output byte-for-byte without writing.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root directory (defaults to parent of scripts/).",
    )
    args = parser.parse_args(argv)
    repo_root = args.repo_root.resolve()

    try:
        artifacts = build_artifacts(repo_root)
    except ValueError as exc:
        print(f"[ERROR] Locale validation failed:\n{exc}", file=sys.stderr)
        return 1

    if args.check:
        mismatches: List[str] = []
        for path, expected in sorted(artifacts.items()):
            rel = path.relative_to(repo_root)
            if not path.is_file():
                mismatches.append(f"Missing generated file: {rel}")
                continue
            actual = path.read_bytes()
            if actual != expected:
                mismatches.append(
                    f"Out-of-date generated file: {rel} "
                    f"(disk={len(actual)} bytes, expected={len(expected)} bytes)"
                )
        if mismatches:
            print("[ERROR] Locale artifact check failed:", file=sys.stderr)
            for msg in mismatches:
                print(f"  - {msg}", file=sys.stderr)
            print("Run `python3 scripts/build_locales.py` to regenerate.", file=sys.stderr)
            return 1
        print(f"[OK] All {len(artifacts)} locale artifacts are valid and up-to-date.")
        return 0

    for path, content in sorted(artifacts.items()):
        write_atomic(path, content)
    print(f"[OK] Generated {len(artifacts)} locale artifacts successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
