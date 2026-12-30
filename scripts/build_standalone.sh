#!/usr/bin/env bash
set -euo pipefail

# Build a standalone one-file matcher_cli binary using PyInstaller
# and run live probe + GPX IPC v1 smoke tests against the compiled output.
#
# Usage:
#   bash scripts/build_standalone.sh [--lite-only] [--platform mac|win] [--output-dir <dir>] [--python <exe>]

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MATCHER_CLI="${REPO_ROOT}/python/matcher_cli.py"
GPX_FIXTURE="${REPO_ROOT}/tests/fixtures/sample_track.gpx"

LITE_ONLY=0
PLATFORM=""
OUTPUT_DIR=""
EXPLICIT_PYTHON=""

usage() {
    cat <<'EOF'
Usage: bash scripts/build_standalone.sh [OPTIONS]

Options:
  --lite-only           Skip standalone binary compilation and exit 0
  --platform mac|win    Target platform directory (auto-detected if omitted)
  --output-dir <dir>    Output directory for compiled binary (default: build/standalone/<mac|win>)
  --python <exe>        Python 3.9+ executable to use (e.g. .venv-build/bin/python)
  -h, --help            Show this help message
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
                echo "[ERROR] --platform requires an argument (mac or win)" >&2
                exit 1
            fi
            PLATFORM="$2"
            shift 2
            ;;
        --output-dir)
            if [[ $# -lt 2 ]]; then
                echo "[ERROR] --output-dir requires a directory path" >&2
                exit 1
            fi
            OUTPUT_DIR="$2"
            shift 2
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

if [[ "${LITE_ONLY}" -eq 1 ]]; then
    echo "[INFO] --lite-only specified: skipping standalone binary build (PyInstaller not required)."
    exit 0
fi

# Detect or validate target platform
if [[ -z "${PLATFORM}" ]]; then
    UNAME_S="$(uname -s)"
    case "${UNAME_S}" in
        Darwin*)
            PLATFORM="mac"
            ;;
        MINGW*|MSYS*|CYGWIN*)
            PLATFORM="win"
            ;;
        *)
            echo "[ERROR] Unsupported host OS '${UNAME_S}' for standalone build; pass --platform mac|win or use --lite-only." >&2
            exit 1
            ;;
    esac
fi

case "${PLATFORM}" in
    mac|win)
        ;;
    *)
        echo "[ERROR] Invalid --platform '${PLATFORM}' (expected 'mac' or 'win')" >&2
        exit 1
        ;;
esac

if [[ -z "${OUTPUT_DIR}" ]]; then
    OUTPUT_DIR="${REPO_ROOT}/build/standalone/${PLATFORM}"
fi

if [[ ! -f "${MATCHER_CLI}" ]]; then
    echo "[ERROR] python/matcher_cli.py not found at ${MATCHER_CLI}" >&2
    exit 1
fi

if [[ ! -f "${GPX_FIXTURE}" ]]; then
    echo "[ERROR] Smoke-test GPX fixture not found at ${GPX_FIXTURE}" >&2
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
PY_VER="$("${PYTHON_BIN}" -c "import sys; print('.'.join(str(x) for x in sys.version_info[:3]))" < /dev/null)"
echo "[INFO] Using Python ${PY_VER}: ${PYTHON_BIN}"

# Fail-Closed check for PyInstaller (never run global pip install)
if ! PYI_VER="$("${PYTHON_BIN}" -m PyInstaller --version 2>/dev/null < /dev/null)"; then
    cat >&2 <<'EOF'
[ERROR] PyInstaller is not available in the selected Python environment.
Global 'pip install' is intentionally disabled (Fail-Closed).

Set up an isolated build virtual environment (.venv-build):

  macOS:
    python3 -m venv .venv-build
    .venv-build/bin/python -m pip install --upgrade pip "pyinstaller>=6.10,<7"
    bash scripts/build_standalone.sh --python .venv-build/bin/python

  Windows (Git Bash):
    python -m venv .venv-build
    .venv-build/Scripts/python.exe -m pip install --upgrade pip "pyinstaller>=6.10,<7"
    bash scripts/build_standalone.sh --python .venv-build/Scripts/python.exe

Or skip standalone compilation and build the Lite package only:
    bash scripts/build_standalone.sh --lite-only
    bash scripts/package_release.sh --lite-only
EOF
    exit 1
fi

echo "[INFO] PyInstaller version: ${PYI_VER}"

WORK_DIR="${REPO_ROOT}/build/pyinstaller/work"
SPEC_DIR="${REPO_ROOT}/build/pyinstaller/spec"
mkdir -p "${OUTPUT_DIR}" "${WORK_DIR}" "${SPEC_DIR}"

echo "[BUILD] Compiling standalone matcher_cli for platform '${PLATFORM}' -> ${OUTPUT_DIR}"
"${PYTHON_BIN}" -m PyInstaller \
    --onefile \
    --clean \
    --noconfirm \
    --name matcher_cli \
    --distpath "${OUTPUT_DIR}" \
    --workpath "${WORK_DIR}" \
    --specpath "${SPEC_DIR}" \
    "${MATCHER_CLI}" < /dev/null

if [[ "${PLATFORM}" == "mac" ]]; then
    BIN_PATH="${OUTPUT_DIR}/matcher_cli"
else
    BIN_PATH="${OUTPUT_DIR}/matcher_cli.exe"
fi

if [[ ! -f "${BIN_PATH}" ]]; then
    echo "[ERROR] Expected compiled binary not found at ${BIN_PATH}" >&2
    exit 1
fi

if [[ "${PLATFORM}" == "mac" ]]; then
    chmod 0755 "${BIN_PATH}"
fi

echo "[SMOKE] Running live probe and GPX IPC v1 smoke tests on ${BIN_PATH}..."
"${PYTHON_BIN}" - "${BIN_PATH}" "${GPX_FIXTURE}" <<'PY'
import json
from pathlib import Path
import subprocess
import sys
import tempfile

bin_path = Path(sys.argv[1]).resolve()
gpx_fixture = Path(sys.argv[2]).resolve()

# Smoke Test 1: --probe healthcheck
probe_proc = subprocess.run(
    [str(bin_path), "--probe"],
    stdin=subprocess.DEVNULL,
    capture_output=True,
    text=True,
    encoding="utf-8",
    errors="replace",
    timeout=60,
    close_fds=True,
    check=False,
)
if probe_proc.returncode != 0 or "TIMELINE_GEOTAG_BIN_OK" not in probe_proc.stdout:
    sys.stderr.write(
        f"[ERROR] Smoke test 1 (--probe) failed: exit={probe_proc.returncode}\n"
        f"stdout={probe_proc.stdout!r}\nstderr={probe_proc.stderr!r}\n"
    )
    sys.exit(1)

print(f"[PASS] Smoke test 1 (--probe): {probe_proc.stdout.strip().splitlines()[0]}")

# Smoke Test 2: Real IPC v1 GPX match with guaranteed temp cleanup
with tempfile.TemporaryDirectory(prefix="tg_smoke_") as tmp_dir:
    tmp_root = Path(tmp_dir)
    in_path = tmp_root / "input.json"
    out_path = tmp_root / "output.json"

    payload = {
        "schema_version": 1,
        "timeline_path": str(gpx_fixture),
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
                "id": "smoke1",
                "filename": "SMOKE.JPG",
                "capture_time_cocoa": 799336800.0,
                "exif_tz_offset_sec": 0,
                "has_gps": False,
            }
        ],
    }
    in_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    match_proc = subprocess.run(
        [str(bin_path), "--input", str(in_path), "--output", str(out_path)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        close_fds=True,
        check=False,
    )
    if match_proc.returncode != 0:
        sys.stderr.write(
            f"[ERROR] Smoke test 2 (GPX match) exited {match_proc.returncode}\n"
            f"stdout={match_proc.stdout!r}\nstderr={match_proc.stderr!r}\n"
        )
        sys.exit(1)

    if not out_path.is_file():
        sys.stderr.write(f"[ERROR] Smoke test 2 did not produce output JSON at {out_path}\n")
        sys.exit(1)

    result = json.loads(out_path.read_text(encoding="utf-8"))
    if result.get("status") != "ok":
        sys.stderr.write(
            f"[ERROR] Smoke test 2 returned non-ok status: {result!r}\n"
        )
        sys.exit(1)

print("[PASS] Smoke test 2 (GPX IPC v1 match): status=ok")
PY

echo "[OK] Standalone binary built and verified: ${BIN_PATH}"
