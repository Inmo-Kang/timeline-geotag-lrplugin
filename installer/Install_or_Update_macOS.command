#!/usr/bin/env bash
set -euo pipefail

# One-click macOS installer / updater / uninstaller for TimelineGeotag.lrplugin
# Usage:
#   Install_or_Update_macOS.command [--uninstall] [--non-interactive] [--target-dir <dir>]

PLUGIN_NAME="TimelineGeotag.lrplugin"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_PLUGIN="${SCRIPT_DIR}/${PLUGIN_NAME}"

UNINSTALL=0
NON_INTERACTIVE=0
TARGET_DIR_ARG=""

if [[ "${TIMELINE_GEOTAG_NONINTERACTIVE:-0}" == "1" ]]; then
    NON_INTERACTIVE=1
fi

usage() {
    cat <<'EOF'
Usage: Install_or_Update_macOS.command [OPTIONS]

Options:
  --uninstall          Remove TimelineGeotag.lrplugin from the target Modules directory
  --non-interactive    Skip interactive prompts (also enabled by TIMELINE_GEOTAG_NONINTERACTIVE=1)
  --target-dir <dir>   Override Lightroom Modules directory (highest priority)
  -h, --help           Show this help message
EOF
}

finish_exit() {
    local code="$1"
    if [[ "${NON_INTERACTIVE}" -eq 0 && -t 0 ]]; then
        printf '\nPress Enter to close...'
        read -r _ || true
    fi
    exit "${code}"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --uninstall)
            UNINSTALL=1
            shift
            ;;
        --non-interactive)
            NON_INTERACTIVE=1
            shift
            ;;
        --target-dir)
            if [[ $# -lt 2 || -z "$2" ]]; then
                echo "[ERROR] --target-dir requires a directory path." >&2
                finish_exit 1
            fi
            TARGET_DIR_ARG="$2"
            shift 2
            ;;
        --target-dir=*)
            TARGET_DIR_ARG="${1#--target-dir=}"
            if [[ -z "${TARGET_DIR_ARG}" ]]; then
                echo "[ERROR] --target-dir requires a directory path." >&2
                finish_exit 1
            fi
            shift
            ;;
        -h|--help)
            usage
            finish_exit 0
            ;;
        *)
            echo "[ERROR] Unknown option: $1" >&2
            usage >&2
            finish_exit 1
            ;;
    esac
done

# Target directory priority: --target-dir > $TIMELINE_GEOTAG_INSTALL_DIR > default LrC Modules dir
if [[ -n "${TARGET_DIR_ARG}" ]]; then
    INSTALL_BASE="${TARGET_DIR_ARG}"
elif [[ -n "${TIMELINE_GEOTAG_INSTALL_DIR:-}" ]]; then
    INSTALL_BASE="${TIMELINE_GEOTAG_INSTALL_DIR}"
else
    INSTALL_BASE="${HOME}/Library/Application Support/Adobe/Lightroom/Modules"
fi

# Normalize trailing slashes (refuse empty or filesystem root)
while [[ "${INSTALL_BASE}" != "/" && "${INSTALL_BASE}" == */ ]]; do
    INSTALL_BASE="${INSTALL_BASE%/}"
done
if [[ -z "${INSTALL_BASE}" || "${INSTALL_BASE}" == "/" ]]; then
    echo "[ERROR] Refusing invalid target directory: '${INSTALL_BASE}'" >&2
    finish_exit 1
fi

TARGET_PLUGIN="${INSTALL_BASE}/${PLUGIN_NAME}"

# Safety guards: strict basename check and refuse symlinks or non-directory files
if [[ "$(basename "${TARGET_PLUGIN}")" != "${PLUGIN_NAME}" ]]; then
    echo "[ERROR] Refusing target whose basename is not ${PLUGIN_NAME}: ${TARGET_PLUGIN}" >&2
    finish_exit 1
fi

if [[ -L "${TARGET_PLUGIN}" ]]; then
    echo "[ERROR] Refusing to modify symbolic link at target: ${TARGET_PLUGIN}" >&2
    finish_exit 1
fi

if [[ -e "${TARGET_PLUGIN}" && ! -d "${TARGET_PLUGIN}" ]]; then
    echo "[ERROR] Target exists and is not a directory: ${TARGET_PLUGIN}" >&2
    finish_exit 1
fi

# Non-blocking warning if Adobe Lightroom Classic is currently running
if command -v pgrep >/dev/null 2>&1; then
    if pgrep -x "Adobe Lightroom Classic" >/dev/null 2>&1; then
        echo "[WARN] Adobe Lightroom Classic is currently running."
        echo "[WARN] Please restart Lightroom Classic after this operation to reload the plugin."
    fi
fi

# ---------------------------------------------------------------------------
# Uninstall flow
# ---------------------------------------------------------------------------
if [[ "${UNINSTALL}" -eq 1 ]]; then
    if [[ ! -e "${TARGET_PLUGIN}" ]]; then
        echo "[INFO] ${PLUGIN_NAME} is not installed at: ${TARGET_PLUGIN}"
        finish_exit 0
    fi

    UNINSTALL_TMP="${INSTALL_BASE}/${PLUGIN_NAME}.uninstall.$$"
    rm -rf "${UNINSTALL_TMP}" 2>/dev/null || true
    if ! mv "${TARGET_PLUGIN}" "${UNINSTALL_TMP}"; then
        echo "[ERROR] Failed to remove plugin directory: ${TARGET_PLUGIN}" >&2
        finish_exit 1
    fi
    if [[ "$(basename "${UNINSTALL_TMP}")" == "${PLUGIN_NAME}.uninstall.$$" ]]; then
        rm -rf "${UNINSTALL_TMP}"
    fi

    echo "[OK] Uninstalled ${PLUGIN_NAME} from:"
    echo "     ${TARGET_PLUGIN}"
    echo "[INFO] Restart Adobe Lightroom Classic if it is open."
    finish_exit 0
fi

# ---------------------------------------------------------------------------
# Install / Update flow
# ---------------------------------------------------------------------------
if [[ ! -d "${SOURCE_PLUGIN}" || ! -f "${SOURCE_PLUGIN}/Info.lua" ]]; then
    echo "[ERROR] Source plugin not found next to this installer:" >&2
    echo "        ${SOURCE_PLUGIN}" >&2
    echo "[HINT]  Extract the full release ZIP archive and run this script from the extracted folder." >&2
    finish_exit 1
fi

if [[ -d "${TARGET_PLUGIN}" ]]; then
    SRC_REAL="$(cd "${SOURCE_PLUGIN}" && pwd -P)"
    DST_REAL="$(cd "${TARGET_PLUGIN}" && pwd -P)"
    if [[ "${SRC_REAL}" == "${DST_REAL}" ]]; then
        echo "[ERROR] Source and target plugin directories are identical: ${DST_REAL}" >&2
        finish_exit 1
    fi
fi

if ! mkdir -p "${INSTALL_BASE}"; then
    echo "[ERROR] Failed to create Modules directory: ${INSTALL_BASE}" >&2
    finish_exit 1
fi

STAGING_PLUGIN="${INSTALL_BASE}/${PLUGIN_NAME}.staging.$$"
BACKUP_PLUGIN="${INSTALL_BASE}/${PLUGIN_NAME}.backup.$$"

cleanup_staging() {
    if [[ -n "${STAGING_PLUGIN:-}" && -d "${STAGING_PLUGIN}" && ! -L "${STAGING_PLUGIN}" ]]; then
        if [[ "$(basename "${STAGING_PLUGIN}")" == "${PLUGIN_NAME}.staging.$$" ]]; then
            rm -rf "${STAGING_PLUGIN}" 2>/dev/null || true
        fi
    fi
}
trap cleanup_staging EXIT

rm -rf "${STAGING_PLUGIN}" "${BACKUP_PLUGIN}" 2>/dev/null || true
mkdir -p "${STAGING_PLUGIN}"

if ! cp -Rp "${SOURCE_PLUGIN}/." "${STAGING_PLUGIN}/"; then
    echo "[ERROR] Failed to copy plugin files into staging directory: ${STAGING_PLUGIN}" >&2
    finish_exit 1
fi

if [[ ! -f "${STAGING_PLUGIN}/Info.lua" ]]; then
    echo "[ERROR] Staged plugin copy is incomplete (missing Info.lua): ${STAGING_PLUGIN}" >&2
    finish_exit 1
fi

if [[ -f "${STAGING_PLUGIN}/bin/mac/matcher_cli" ]]; then
    chmod 0755 "${STAGING_PLUGIN}/bin/mac/matcher_cli"
fi

HAD_EXISTING=0
ACTION="Installed"
if [[ -e "${TARGET_PLUGIN}" ]]; then
    HAD_EXISTING=1
    ACTION="Updated"
    if ! mv "${TARGET_PLUGIN}" "${BACKUP_PLUGIN}"; then
        echo "[ERROR] Failed to back up existing installation at: ${TARGET_PLUGIN}" >&2
        finish_exit 1
    fi
fi

if ! mv "${STAGING_PLUGIN}" "${TARGET_PLUGIN}"; then
    echo "[ERROR] Failed to move staged plugin into target: ${TARGET_PLUGIN}" >&2
    if [[ "${HAD_EXISTING}" -eq 1 && -d "${BACKUP_PLUGIN}" ]]; then
        echo "[INFO] Rolling back previous installation..." >&2
        if mv "${BACKUP_PLUGIN}" "${TARGET_PLUGIN}"; then
            echo "[INFO] Previous installation restored safely." >&2
        else
            echo "[ERROR] Rollback failed. Backup remains at: ${BACKUP_PLUGIN}" >&2
        fi
    fi
    finish_exit 1
fi

if [[ "${HAD_EXISTING}" -eq 1 && -d "${BACKUP_PLUGIN}" ]]; then
    if [[ "$(basename "${BACKUP_PLUGIN}")" == "${PLUGIN_NAME}.backup.$$" ]]; then
        rm -rf "${BACKUP_PLUGIN}" 2>/dev/null || true
    fi
fi

if [[ -f "${TARGET_PLUGIN}/bin/mac/matcher_cli" ]]; then
    chmod 0755 "${TARGET_PLUGIN}/bin/mac/matcher_cli"
fi

if command -v xattr >/dev/null 2>&1; then
    xattr -dr com.apple.quarantine "${TARGET_PLUGIN}" 2>/dev/null || true
fi

echo "[OK] ${ACTION} ${PLUGIN_NAME} successfully:"
echo "     ${TARGET_PLUGIN}"
echo ""
echo "Next steps:"
echo "  1. Restart Adobe Lightroom Classic (or open File > Plug-in Manager > Reload Plug-in)."
echo "  2. In Plug-in Manager, confirm Timeline Geotag is listed and enabled."
echo ""
echo "macOS Gatekeeper note:"
echo "  Quarantine attributes were cleared automatically on the installed plugin."
echo "  If macOS still blocks the bundled binary on first run, open:"
echo "  System Settings > Privacy & Security > Allow Anyway,"
echo "  or run: xattr -dr com.apple.quarantine \"${TARGET_PLUGIN}\""

finish_exit 0
