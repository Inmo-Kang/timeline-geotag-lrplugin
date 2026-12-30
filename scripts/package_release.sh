#!/usr/bin/env bash
set -euo pipefail

# Build a clean, self-contained release archive:
#   dist/TimelineGeotag-v<major>.<minor>.<revision>.zip
# containing TimelineGeotag.lrplugin/... with python/matcher_cli.py bundled inside.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLUGIN_DIR="${REPO_ROOT}/TimelineGeotag.lrplugin"
INFO_LUA="${PLUGIN_DIR}/Info.lua"
MATCHER_CLI="${REPO_ROOT}/python/matcher_cli.py"

if [[ ! -f "${INFO_LUA}" ]]; then
    echo "[ERROR] Info.lua not found at ${INFO_LUA}" >&2
    exit 1
fi

if [[ ! -f "${MATCHER_CLI}" ]]; then
    echo "[ERROR] python/matcher_cli.py not found at ${MATCHER_CLI}" >&2
    exit 1
fi

# 1. Extract major.minor.revision from TimelineGeotag.lrplugin/Info.lua
VERSION="$(python3 - "${INFO_LUA}" <<'PY'
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8")
m_block = re.search(r"VERSION\s*=\s*\{([^}]*)\}", text, re.DOTALL)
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

print(f"{parts['major']}.{parts['minor']}.{parts['revision']}")
PY
)"

echo "[INFO] Detected plugin version: v${VERSION}"

# 2. Pre-packaging verification gates
echo "[GATE 1/3] Checking locale artifacts (scripts/build_locales.py --check)..."
python3 "${REPO_ROOT}/scripts/build_locales.py" --check

echo "[GATE 2/3] Verifying Lua sources (scripts/verify_lua.py)..."
python3 "${REPO_ROOT}/scripts/verify_lua.py"

echo "[GATE 3/3] Checking unit tests (tests/)..."
if [[ -d "${REPO_ROOT}/tests" ]] && [[ -n "$(find "${REPO_ROOT}/tests" -maxdepth 2 -type f -name 'test*.py' -print -quit)" ]]; then
    (cd "${REPO_ROOT}" && python3 -m unittest discover -s tests -v)
else
    echo "[INFO] No test*.py files found in tests/; skipping unittest gate."
fi

# 3. Stage clean plugin bundle in a temporary directory
STAGE_DIR="$(mktemp -d)"
cleanup() {
    rm -rf "${STAGE_DIR}"
}
trap cleanup EXIT

STAGED_PLUGIN="${STAGE_DIR}/TimelineGeotag.lrplugin"
mkdir -p "${STAGED_PLUGIN}"

# Copy plugin directory excluding unwanted build/OS/internal metadata and any local python dir
if command -v rsync >/dev/null 2>&1; then
    rsync -a \
        --exclude '__pycache__' \
        --exclude '*.pyc' \
        --exclude '*.pyo' \
        --exclude '.DS_Store' \
        --exclude '.egm' \
        --exclude '.orchestra' \
        --exclude '.git' \
        --exclude 'python' \
        "${PLUGIN_DIR}/" "${STAGED_PLUGIN}/"
else
    cp -R "${PLUGIN_DIR}/." "${STAGED_PLUGIN}/"
fi

# Unconditionally replace staged python/ directory (covers both rsync and cp -R fallback)
rm -rf "${STAGED_PLUGIN}/python" && mkdir -p "${STAGED_PLUGIN}/python"

# Bundle SSOT matcher_cli.py inside TimelineGeotag.lrplugin/python/
cp "${MATCHER_CLI}" "${STAGED_PLUGIN}/python/matcher_cli.py"

# Defensive sweep to guarantee zero forbidden artifacts in staging tree
find "${STAGE_DIR}" \( \
    -name '__pycache__' -o \
    -name '*.pyc' -o \
    -name '*.pyo' -o \
    -name '.DS_Store' -o \
    -name '.egm' -o \
    -name '.orchestra' \
\) -exec rm -rf {} +

if [[ ! -f "${STAGED_PLUGIN}/python/matcher_cli.py" ]]; then
    echo "[ERROR] Staged matcher_cli.py missing after copy" >&2
    exit 1
fi

# 4. Build release ZIP under dist/
DIST_DIR="${REPO_ROOT}/dist"
mkdir -p "${DIST_DIR}"
ZIP_PATH="${DIST_DIR}/TimelineGeotag-v${VERSION}.zip"
rm -f "${ZIP_PATH}"

(
    cd "${STAGE_DIR}"
    zip -r -q "${ZIP_PATH}" "TimelineGeotag.lrplugin"
)

# 5. Verify archive integrity and structure
echo "[VERIFY] Testing ZIP integrity with unzip -t..."
unzip -t "${ZIP_PATH}" >/dev/null

python3 - "${ZIP_PATH}" "${MATCHER_CLI}" <<'PY'
import hashlib
from pathlib import Path
import sys
import zipfile

zip_path = sys.argv[1]
matcher_cli_path = Path(sys.argv[2])
forbidden_tokens = ("__pycache__", ".pyc", ".pyo", ".DS_Store", ".egm", ".orchestra")
bundled_member = "TimelineGeotag.lrplugin/python/matcher_cli.py"

with zipfile.ZipFile(zip_path, "r") as zf:
    names = zf.namelist()

    if not names:
        sys.stderr.write("[ERROR] Release archive is empty\n")
        sys.exit(1)

    bad_roots = [n for n in names if not n.startswith("TimelineGeotag.lrplugin/")]
    if bad_roots:
        sys.stderr.write(f"[ERROR] Unexpected top-level ZIP entries: {bad_roots[:5]}\n")
        sys.exit(1)

    if bundled_member not in names:
        sys.stderr.write(f"[ERROR] Missing {bundled_member} in ZIP\n")
        sys.exit(1)

    bad_files = [
        n for n in names
        if any(tok in n.split("/") or n.endswith(tok) for tok in forbidden_tokens)
    ]
    if bad_files:
        sys.stderr.write(f"[ERROR] Forbidden files found in ZIP: {bad_files}\n")
        sys.exit(1)

    bundled_bytes = zf.read(bundled_member)

src_sha256 = hashlib.sha256(matcher_cli_path.read_bytes()).hexdigest()
zip_sha256 = hashlib.sha256(bundled_bytes).hexdigest()
if src_sha256 != zip_sha256:
    sys.stderr.write(
        f"[ERROR] SHA-256 mismatch for {bundled_member}: "
        f"source={src_sha256} vs zip={zip_sha256}\n"
    )
    sys.exit(1)

print(
    f"[OK] Archive structure and SHA-256 verified "
    f"({len(names)} entries, matcher_cli.py sha256={zip_sha256[:12]}...)."
)
PY

echo "[OK] Release package created: ${ZIP_PATH}"
