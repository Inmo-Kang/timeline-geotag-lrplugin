#!/usr/bin/env bash
set -euo pipefail

# Build clean, self-contained release archives using a 100% Python stdlib pipeline
# (zero external archive/sync shell tool dependencies; macOS & Windows Git Bash compatible):
#   <dist-dir>/TimelineGeotag-v<VERSION>-lite.zip
#   <dist-dir>/TimelineGeotag-v<VERSION>-macos.zip
#   <dist-dir>/TimelineGeotag-v<VERSION>-windows.zip
#   <dist-dir>/SHA256SUMS.txt
#
# Usage:
#   bash scripts/package_release.sh [--lite-only] [--platform macos|windows]
#       [--binary <path>] [--dist-dir <dir>] [--skip-gates] [--python <exe>]

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLUGIN_DIR="${REPO_ROOT}/TimelineGeotag.lrplugin"
INFO_LUA="${PLUGIN_DIR}/Info.lua"
MATCHER_CLI="${REPO_ROOT}/python/matcher_cli.py"

LITE_ONLY=0
TARGET_PLATFORM=""
BINARY_PATH=""
DIST_DIR="${REPO_ROOT}/dist"
SKIP_GATES=0
EXPLICIT_PYTHON=""

usage() {
    cat <<'EOF'
Usage: bash scripts/package_release.sh [OPTIONS]

Options:
  --lite-only                Build only TimelineGeotag-v<VER>-lite.zip
  --platform macos|windows   Build only the specified standalone platform archive
  --binary <path>            Explicit path to compiled matcher_cli binary (requires --platform)
  --dist-dir <dir>           Output directory for archives & SHA256SUMS.txt (default: dist)
  --skip-gates               Skip pre-packaging locale/Lua/unittest gates
  --python <exe>             Python 3.9+ executable to use
  -h, --help                 Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --lite-only)
            LITE_ONLY=1
            shift
            ;;
        --platform)
            if [[ $# -lt 2 ]]; then
                echo "[ERROR] --platform requires an argument (macos or windows)" >&2
                exit 1
            fi
            TARGET_PLATFORM="$2"
            shift 2
            ;;
        --binary)
            if [[ $# -lt 2 ]]; then
                echo "[ERROR] --binary requires a file path" >&2
                exit 1
            fi
            BINARY_PATH="$2"
            shift 2
            ;;
        --dist-dir)
            if [[ $# -lt 2 ]]; then
                echo "[ERROR] --dist-dir requires a directory path" >&2
                exit 1
            fi
            DIST_DIR="$2"
            shift 2
            ;;
        --skip-gates)
            SKIP_GATES=1
            shift
            ;;
        --python)
            if [[ $# -lt 2 ]]; then
                echo "[ERROR] --python requires an executable path" >&2
                exit 1
            fi
            EXPLICIT_PYTHON="$2"
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "[ERROR] Unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

if [[ "${LITE_ONLY}" -eq 1 && -n "${TARGET_PLATFORM}" ]]; then
    echo "[ERROR] --lite-only and --platform cannot be used together." >&2
    exit 1
fi

if [[ -n "${BINARY_PATH}" && -z "${TARGET_PLATFORM}" ]]; then
    echo "[ERROR] --binary requires --platform macos|windows." >&2
    exit 1
fi

if [[ -n "${TARGET_PLATFORM}" && "${TARGET_PLATFORM}" != "macos" && "${TARGET_PLATFORM}" != "windows" ]]; then
    echo "[ERROR] Invalid --platform '${TARGET_PLATFORM}' (expected 'macos' or 'windows')." >&2
    exit 1
fi

if [[ ! -f "${INFO_LUA}" ]]; then
    echo "[ERROR] Info.lua not found at ${INFO_LUA}" >&2
    exit 1
fi

if [[ ! -f "${MATCHER_CLI}" ]]; then
    echo "[ERROR] python/matcher_cli.py not found at ${MATCHER_CLI}" >&2
    exit 1
fi

# Cross-platform Python 3.9+ resolver (avoids Windows Store python3 stub)
probe_python39() {
    local cand="$1"
    if [[ -z "${cand}" ]]; then
        return 1
    fi
    if ! command -v "${cand}" >/dev/null 2>&1 && [[ ! -f "${cand}" ]]; then
        return 1
    fi
    "${cand}" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >/dev/null 2>&1 < /dev/null
}

resolve_python() {
    if [[ -n "${EXPLICIT_PYTHON}" ]]; then
        if probe_python39 "${EXPLICIT_PYTHON}"; then
            printf '%s\n' "${EXPLICIT_PYTHON}"
            return 0
        fi
        echo "[ERROR] Specified --python '${EXPLICIT_PYTHON}' is missing or older than Python 3.9." >&2
        return 1
    fi

    local cand
    for cand in python3 python; do
        if probe_python39 "${cand}"; then
            printf '%s\n' "${cand}"
            return 0
        fi
    done

    echo "[ERROR] Python 3.9+ executable not found in PATH (probed 'python3' and 'python')." >&2
    return 1
}

PYTHON_BIN="$(resolve_python)"

# 1. Extract and cross-verify Info.lua VERSION == python/matcher_cli.py ENGINE_VERSION (Fail-Closed)
VERSION="$("${PYTHON_BIN}" - "${INFO_LUA}" "${MATCHER_CLI}" <<'PY'
import ast
from pathlib import Path
import re
import sys

info_path = Path(sys.argv[1])
matcher_path = Path(sys.argv[2])

info_text = info_path.read_text(encoding="utf-8")
m_block = re.search(r"VERSION\s*=\s*\{([^}]*)\}", info_text, re.DOTALL)
if not m_block:
    sys.stderr.write("[ERROR] Could not locate VERSION table in Info.lua\n")
    sys.exit(1)

block = m_block.group(1)
parts = {}
for field in ("major", "minor", "revision"):
    m = re.search(rf"\b{field}\s*=\s*(\d+)\b", block)
    if not m:
        sys.stderr.write(f"[ERROR] Missing '{field}' in Info.lua VERSION table\n")
        sys.exit(1)
    parts[field] = m.group(1)

info_version = f"{parts['major']}.{parts['minor']}.{parts['revision']}"

matcher_tree = ast.parse(matcher_path.read_text(encoding="utf-8"), filename=str(matcher_path))
engine_version = None
for node in matcher_tree.body:
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == "ENGINE_VERSION":
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    engine_version = node.value.value
    elif isinstance(node, ast.AnnAssign):
        if isinstance(node.target, ast.Name) and node.target.id == "ENGINE_VERSION":
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                engine_version = node.value.value

if not engine_version:
    sys.stderr.write("[ERROR] Could not locate string constant ENGINE_VERSION in python/matcher_cli.py\n")
    sys.exit(1)

if info_version != engine_version:
    sys.stderr.write(
        f"[ERROR] Version mismatch (Fail-Closed): Info.lua VERSION={info_version} "
        f"!= matcher_cli.py ENGINE_VERSION={engine_version}\n"
    )
    sys.exit(1)

print(info_version)
PY
)"

echo "[INFO] Verified plugin & engine version parity: v${VERSION}"

# 2. Pre-packaging verification gates (unless --skip-gates)
if [[ "${SKIP_GATES}" -eq 0 ]]; then
    echo "[GATE 1/3] Checking locale artifacts (scripts/build_locales.py --check)..."
    "${PYTHON_BIN}" "${REPO_ROOT}/scripts/build_locales.py" --check

    echo "[GATE 2/3] Verifying Lua sources (scripts/verify_lua.py)..."
    "${PYTHON_BIN}" "${REPO_ROOT}/scripts/verify_lua.py"

    echo "[GATE 3/3] Running unit tests (tests/)..."
    if [[ -d "${REPO_ROOT}/tests" ]]; then
        (cd "${REPO_ROOT}" && "${PYTHON_BIN}" -m unittest discover -s tests -v)
    else
        echo "[INFO] tests/ directory not found; skipping unittest gate."
    fi
else
    echo "[INFO] --skip-gates specified: skipping pre-packaging verification gates."
fi

# 3. 100% Python single-path staging, ZIP packaging, verification, and SHA256SUMS.txt generation
mkdir -p "${DIST_DIR}"

DEFAULT_MAC_BIN="${REPO_ROOT}/build/standalone/mac/matcher_cli"
DEFAULT_WIN_BIN="${REPO_ROOT}/build/standalone/win/matcher_cli.exe"

MODE="default"
if [[ "${LITE_ONLY}" -eq 1 ]]; then
    MODE="lite"
elif [[ -n "${TARGET_PLATFORM}" ]]; then
    MODE="${TARGET_PLATFORM}"
fi

"${PYTHON_BIN}" - \
    "${REPO_ROOT}" \
    "${PLUGIN_DIR}" \
    "${MATCHER_CLI}" \
    "${DIST_DIR}" \
    "${VERSION}" \
    "${MODE}" \
    "${BINARY_PATH}" \
    "${DEFAULT_MAC_BIN}" \
    "${DEFAULT_WIN_BIN}" <<'PY'
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from typing import Optional
import zipfile

repo_root = Path(sys.argv[1]).resolve()
plugin_dir = Path(sys.argv[2]).resolve()
matcher_cli_path = Path(sys.argv[3]).resolve()
dist_dir = Path(sys.argv[4]).resolve()
version = sys.argv[5]
mode = sys.argv[6]  # "lite" | "macos" | "windows" | "default"
explicit_binary = sys.argv[7]
default_mac_bin = Path(sys.argv[8])
default_win_bin = Path(sys.argv[9])

EXCLUDED_DIRS = {"__pycache__", ".egm", ".orchestra", ".git", "python", "bin"}
EXCLUDED_FILES = {".DS_Store"}
EXCLUDED_SUFFIXES = (".pyc", ".pyo")
FORBIDDEN_TOKENS = ("__pycache__", ".pyc", ".pyo", ".DS_Store", ".egm", ".orchestra")

BUNDLED_MATCHER_MEMBER = "TimelineGeotag.lrplugin/python/matcher_cli.py"
MAC_BIN_MEMBER = "TimelineGeotag.lrplugin/bin/mac/matcher_cli"
WIN_BIN_MEMBER = "TimelineGeotag.lrplugin/bin/win/matcher_cli.exe"

MAC_INSTALLER_MEMBER = "Install_or_Update_macOS.command"
WIN_INSTALLER_MEMBER = "Install_or_Update_Windows.bat"
LICENSE_MEMBER = "LICENSE"

MAC_INSTALLER_SRC = repo_root / "installer" / MAC_INSTALLER_MEMBER
WIN_INSTALLER_SRC = repo_root / "installer" / WIN_INSTALLER_MEMBER
LICENSE_SRC = repo_root / LICENSE_MEMBER


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def zip_date_time(path: Path) -> tuple[int, int, int, int, int, int]:
    st = path.stat()
    tm = time.localtime(st.st_mtime)
    if tm.tm_year < 1980:
        return (1980, 1, 1, 0, 0, 0)
    return (tm.tm_year, tm.tm_mon, tm.tm_mday, tm.tm_hour, tm.tm_min, tm.tm_sec)


def copy_clean_plugin_tree(src_root: Path, dst_root: Path) -> None:
    dst_root.mkdir(parents=True, exist_ok=True)
    for cur_dir, dirnames, filenames in os.walk(src_root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
        cur_path = Path(cur_dir)
        rel_dir = cur_path.relative_to(src_root)
        target_dir = dst_root / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)

        for fname in sorted(filenames):
            if fname in EXCLUDED_FILES or fname.endswith(EXCLUDED_SUFFIXES):
                continue
            src_file = cur_path / fname
            if src_file.is_symlink() or not src_file.is_file():
                continue
            shutil.copy2(src_file, target_dir / fname)


def required_root_files(variant: str) -> dict[str, Path]:
    if variant == "macos":
        return {
            MAC_INSTALLER_MEMBER: MAC_INSTALLER_SRC,
            LICENSE_MEMBER: LICENSE_SRC,
        }
    if variant == "windows":
        return {
            WIN_INSTALLER_MEMBER: WIN_INSTALLER_SRC,
            LICENSE_MEMBER: LICENSE_SRC,
        }
    if variant == "lite":
        return {
            MAC_INSTALLER_MEMBER: MAC_INSTALLER_SRC,
            WIN_INSTALLER_MEMBER: WIN_INSTALLER_SRC,
            LICENSE_MEMBER: LICENSE_SRC,
        }
    sys.stderr.write(f"[ERROR] Unknown archive variant: {variant}\n")
    sys.exit(1)


def build_and_verify_zip(variant: str, binary_src: Optional[Path]) -> Path:
    zip_name = f"TimelineGeotag-v{version}-{variant}.zip"
    zip_path = dist_dir / zip_name

    if binary_src is not None and not binary_src.is_file():
        sys.stderr.write(f"[ERROR] Standalone binary not found for '{variant}': {binary_src}\n")
        sys.exit(1)

    root_files = required_root_files(variant)
    for member_name, src_path in root_files.items():
        if not src_path.is_file():
            sys.stderr.write(
                f"[ERROR] Required release root file missing for '{variant}': {src_path} "
                f"(archive member '{member_name}')\n"
            )
            sys.exit(1)

    with tempfile.TemporaryDirectory(prefix=f"tg_stage_{variant}_") as tmp_dir:
        stage_root = Path(tmp_dir)
        staged_plugin = stage_root / "TimelineGeotag.lrplugin"
        copy_clean_plugin_tree(plugin_dir, staged_plugin)

        # Always bundle SSOT python/matcher_cli.py (fallback in standalone & primary in lite)
        staged_py_dir = staged_plugin / "python"
        staged_py_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(matcher_cli_path, staged_py_dir / "matcher_cli.py")

        # Stage platform one-click installer(s) and LICENSE at ZIP root
        for member_name, src_path in root_files.items():
            shutil.copy2(src_path, stage_root / member_name)

        expected_bin_member: Optional[str] = None
        if variant == "macos":
            assert binary_src is not None
            staged_bin_dir = staged_plugin / "bin" / "mac"
            staged_bin_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(binary_src, staged_bin_dir / "matcher_cli")
            expected_bin_member = MAC_BIN_MEMBER
        elif variant == "windows":
            assert binary_src is not None
            staged_bin_dir = staged_plugin / "bin" / "win"
            staged_bin_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(binary_src, staged_bin_dir / "matcher_cli.exe")
            expected_bin_member = WIN_BIN_MEMBER

        # Collect files in deterministic sorted POSIX order (root files + TimelineGeotag.lrplugin/)
        files_to_pack: list[tuple[str, Path]] = []
        for cur_dir, dirnames, filenames in os.walk(stage_root):
            dirnames.sort()
            cur_path = Path(cur_dir)
            for fname in sorted(filenames):
                fpath = cur_path / fname
                rel_posix = fpath.relative_to(stage_root).as_posix()
                files_to_pack.append((rel_posix, fpath))
        files_to_pack.sort(key=lambda item: item[0])

        if zip_path.exists():
            zip_path.unlink()

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arcname, fpath in files_to_pack:
                zi = zipfile.ZipInfo(filename=arcname, date_time=zip_date_time(fpath))
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.create_system = 3  # Unix permissions respected on macOS/POSIX
                if arcname in (MAC_BIN_MEMBER, MAC_INSTALLER_MEMBER):
                    zi.external_attr = 0o100755 << 16
                else:
                    zi.external_attr = 0o100644 << 16
                zf.writestr(zi, fpath.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)

    # Verify archive integrity, structure, permissions, EOLs, forbidden files, and SHA-256 parity
    src_matcher_sha = sha256_file(matcher_cli_path)
    src_bin_sha = sha256_file(binary_src) if binary_src is not None else None
    src_root_shas = {name: sha256_file(path) for name, path in root_files.items()}
    expected_top_levels = {"TimelineGeotag.lrplugin", *root_files.keys()}

    with zipfile.ZipFile(zip_path, "r") as zf:
        corrupt = zf.testzip()
        if corrupt is not None:
            sys.stderr.write(f"[ERROR] Corrupt ZIP member '{corrupt}' in {zip_path}\n")
            sys.exit(1)

        names = zf.namelist()
        if not names:
            sys.stderr.write(f"[ERROR] Empty ZIP archive: {zip_path}\n")
            sys.exit(1)

        top_levels = {n.split("/", 1)[0] for n in names}
        if top_levels != expected_top_levels:
            sys.stderr.write(
                f"[ERROR] Top-level entry mismatch in {zip_name}: "
                f"found={sorted(top_levels)} expected={sorted(expected_top_levels)}\n"
            )
            sys.exit(1)

        bad_non_plugin = [
            n
            for n in names
            if not n.startswith("TimelineGeotag.lrplugin/") and n not in root_files
        ]
        if bad_non_plugin:
            sys.stderr.write(
                f"[ERROR] Unexpected non-plugin entries in {zip_name}: {bad_non_plugin[:5]}\n"
            )
            sys.exit(1)

        bad_files = [
            n
            for n in names
            if any(tok in n.split("/") or n.endswith(tok) for tok in FORBIDDEN_TOKENS)
        ]
        if bad_files:
            sys.stderr.write(f"[ERROR] Forbidden artifacts found in {zip_name}: {bad_files}\n")
            sys.exit(1)

        # Verify LICENSE & platform installer(s)
        if LICENSE_MEMBER not in names:
            sys.stderr.write(f"[ERROR] Missing {LICENSE_MEMBER} in {zip_name}\n")
            sys.exit(1)

        for member_name, expected_sha in src_root_shas.items():
            if member_name not in names:
                sys.stderr.write(f"[ERROR] Missing root file {member_name} in {zip_name}\n")
                sys.exit(1)
            raw_bytes = zf.read(member_name)
            if not raw_bytes:
                sys.stderr.write(f"[ERROR] Empty root file {member_name} in {zip_name}\n")
                sys.exit(1)
            if sha256_bytes(raw_bytes) != expected_sha:
                sys.stderr.write(f"[ERROR] SHA-256 mismatch for {member_name} in {zip_name}\n")
                sys.exit(1)

            member_info = zf.getinfo(member_name)
            member_mode = (member_info.external_attr >> 16) & 0o777
            if member_name == MAC_INSTALLER_MEMBER:
                if member_info.create_system != 3 or member_mode != 0o755:
                    sys.stderr.write(
                        f"[ERROR] Invalid POSIX metadata on {MAC_INSTALLER_MEMBER} in {zip_name}: "
                        f"create_system={member_info.create_system}, mode={oct(member_mode)}\n"
                    )
                    sys.exit(1)
                if b"\r" in raw_bytes:
                    sys.stderr.write(
                        f"[ERROR] {MAC_INSTALLER_MEMBER} in {zip_name} must use LF-only line endings (found CR)\n"
                    )
                    sys.exit(1)
            elif member_name == WIN_INSTALLER_MEMBER:
                if member_info.create_system != 3 or member_mode != 0o644:
                    sys.stderr.write(
                        f"[ERROR] Invalid POSIX metadata on {WIN_INSTALLER_MEMBER} in {zip_name}: "
                        f"create_system={member_info.create_system}, mode={oct(member_mode)}\n"
                    )
                    sys.exit(1)
                without_crlf = raw_bytes.replace(b"\r\n", b"")
                if b"\r\n" not in raw_bytes or b"\n" in without_crlf or b"\r" in without_crlf:
                    sys.stderr.write(
                        f"[ERROR] {WIN_INSTALLER_MEMBER} in {zip_name} must use strict CRLF line endings\n"
                    )
                    sys.exit(1)
            elif member_name == LICENSE_MEMBER:
                if member_info.create_system != 3 or member_mode != 0o644:
                    sys.stderr.write(
                        f"[ERROR] Invalid POSIX metadata on {LICENSE_MEMBER} in {zip_name}: "
                        f"create_system={member_info.create_system}, mode={oct(member_mode)}\n"
                    )
                    sys.exit(1)

        if BUNDLED_MATCHER_MEMBER not in names:
            sys.stderr.write(f"[ERROR] Missing {BUNDLED_MATCHER_MEMBER} in {zip_name}\n")
            sys.exit(1)

        zip_matcher_sha = sha256_bytes(zf.read(BUNDLED_MATCHER_MEMBER))
        if zip_matcher_sha != src_matcher_sha:
            sys.stderr.write(
                f"[ERROR] SHA-256 mismatch for {BUNDLED_MATCHER_MEMBER} in {zip_name}: "
                f"source={src_matcher_sha} vs zip={zip_matcher_sha}\n"
            )
            sys.exit(1)

        if variant == "lite":
            bin_entries = [n for n in names if n.startswith("TimelineGeotag.lrplugin/bin/")]
            if bin_entries:
                sys.stderr.write(
                    f"[ERROR] Lite archive {zip_name} must not contain bin/ entries: {bin_entries}\n"
                )
                sys.exit(1)
        else:
            assert expected_bin_member is not None and src_bin_sha is not None
            if expected_bin_member not in names:
                sys.stderr.write(f"[ERROR] Missing {expected_bin_member} in {zip_name}\n")
                sys.exit(1)

            zip_bin_sha = sha256_bytes(zf.read(expected_bin_member))
            if zip_bin_sha != src_bin_sha:
                sys.stderr.write(
                    f"[ERROR] SHA-256 mismatch for {expected_bin_member} in {zip_name}: "
                    f"source={src_bin_sha} vs zip={zip_bin_sha}\n"
                )
                sys.exit(1)

            if variant == "macos":
                bin_info = zf.getinfo(MAC_BIN_MEMBER)
                unix_mode = (bin_info.external_attr >> 16) & 0o777
                if bin_info.create_system != 3 or unix_mode != 0o755:
                    sys.stderr.write(
                        f"[ERROR] Invalid POSIX metadata on {MAC_BIN_MEMBER} in {zip_name}: "
                        f"create_system={bin_info.create_system}, mode={oct(unix_mode)}\n"
                    )
                    sys.exit(1)

    print(
        f"[OK] Built & verified {zip_name} "
        f"({len(names)} entries, matcher_cli.py sha256={zip_matcher_sha[:12]}...)"
    )
    return zip_path


targets: list[tuple[str, Optional[Path]]] = []
if mode == "lite":
    targets.append(("lite", None))
elif mode == "macos":
    bin_src = Path(explicit_binary).resolve() if explicit_binary else default_mac_bin
    if not bin_src.is_file():
        sys.stderr.write(
            f"[ERROR] macOS standalone binary not found at {bin_src}. "
            f"Run scripts/build_standalone.sh first or pass --binary <path>.\n"
        )
        sys.exit(1)
    targets.append(("macos", bin_src))
elif mode == "windows":
    bin_src = Path(explicit_binary).resolve() if explicit_binary else default_win_bin
    if not bin_src.is_file():
        sys.stderr.write(
            f"[ERROR] Windows standalone binary not found at {bin_src}. "
            f"Run scripts/build_standalone.sh first or pass --binary <path>.\n"
        )
        sys.exit(1)
    targets.append(("windows", bin_src))
else:
    targets.append(("lite", None))
    if default_mac_bin.is_file():
        targets.append(("macos", default_mac_bin))
    if default_win_bin.is_file():
        targets.append(("windows", default_win_bin))

for variant, bin_src in targets:
    build_and_verify_zip(variant, bin_src)

# Generate <dist-dir>/SHA256SUMS.txt over all matching versioned ZIPs in dist_dir
pattern = f"TimelineGeotag-v{version}-*.zip"
matching_zips = sorted(
    (p for p in dist_dir.glob(pattern) if p.is_file()),
    key=lambda p: p.name,
)
if not matching_zips:
    sys.stderr.write(f"[ERROR] No release archives matching {pattern} found in {dist_dir}\n")
    sys.exit(1)

checksum_lines = [f"{sha256_file(zp)}  {zp.name}\n" for zp in matching_zips]
checksums_path = dist_dir / "SHA256SUMS.txt"
checksums_path.write_text("".join(checksum_lines), encoding="utf-8", newline="\n")
print(f"[OK] Wrote {checksums_path} ({len(checksum_lines)} archive(s))")
PY
