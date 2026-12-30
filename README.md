# TimelineGeotag.lrplugin (v1.2.0)

English | [한국어](docs/README.ko.md)

**100% offline, multi-language GPS geotagging plug-in for Adobe Lightroom Classic (macOS & Windows)** using on-device Google Maps Timeline exports (Android `Timeline.json` / iOS `location-history.json`), Legacy Google Takeout (`Records.json`), and standard `.gpx` tracks — powered by a **Hybrid Standalone Binary + System Python 3.9+ Fallback** engine.

---

## 1. Why TimelineGeotag?

1. **Built for Post-2024 On-Device Google Maps Timeline:** After Google discontinued cloud-based Google Takeout Timeline exports and moved location history to encrypted on-device storage, legacy `Records.json`-only tools stopped working. `TimelineGeotag.lrplugin` natively parses both **Android `Timeline.json`** and **iOS `location-history.json`** alongside legacy `Records.json` and standard `.gpx` files.
2. **Direct Lightroom Classic Catalog API (Zero ExifTool Conflicts):** Instead of shelling out to ExifTool to rewrite RAW/XMP sidecar files behind Lightroom's back (which causes metadata conflict warnings and stale catalog caches), this plug-in writes exclusively through Lightroom Classic's official `catalog:withWriteAccessDo` / `photo:setRawMetadata` API — touching only `gps` and finite `gpsAltitude` in a single atomic transaction with full `Edit > Undo` support.
3. **100% Offline Privacy Guarantee:** Location history is among the most sensitive personal datasets you own. The plug-in contains **0 lines of `LrHttp` or `LrSocket`**, makes **0 network requests**, performs zero reverse geocoding or telemetry, and automatically deletes temporary local JSON IPC files via `LrFunctionContext` cleanup handlers.
4. **Zero-Install Standalone + Locale-Safe Engineering:** macOS and Windows release bundles ship with a pre-compiled standalone binary (no Python installation required), with automatic fallback to System Python 3.9+ (standard library only). Coordinates are serialized via a locale-safe JSON layer (`LocaleSafeJson.lua`) so comma-decimal OS locales (`es_ES`, `de_DE`, etc.) never corrupt GPS coordinates.

---

## 2. Download, Install, Update & Uninstall

Download the latest release from GitHub Releases:
**[https://github.com/Inmo-Kang/timeline-geotag-lrplugin/releases/latest](https://github.com/Inmo-Kang/timeline-geotag-lrplugin/releases/latest)**

### 2.1 Choose Your Release Bundle (v1.2.0)

| Release Asset | Recommended For | Python Required? | Included Contents |
| :--- | :--- | :--- | :--- |
| **`TimelineGeotag-v1.2.0-macos.zip`** | **macOS (Recommended)** — Apple Silicon standalone | **No** | `TimelineGeotag.lrplugin/` (bundled `bin/mac/matcher_cli` + `python/matcher_cli.py` fallback), `Install_or_Update_macOS.command`, `LICENSE` |
| **`TimelineGeotag-v1.2.0-windows.zip`** | **Windows 10/11 x64 (Recommended)** — standalone | **No** | `TimelineGeotag.lrplugin/` (bundled `bin/win/matcher_cli.exe` + `python/matcher_cli.py` fallback), `Install_or_Update_Windows.bat`, `LICENSE` |
| **`TimelineGeotag-v1.2.0-lite.zip`** | macOS (incl. Intel Mac) & Windows users with Python 3.9+ | **Yes** (Python 3.9+, stdlib only) | `TimelineGeotag.lrplugin/` (`python/matcher_cli.py` only), `Install_or_Update_macOS.command`, `Install_or_Update_Windows.bat`, `LICENSE` |
| **`SHA256SUMS.txt`** | Checksum verification for all 3 archives | — | SHA-256 digests |

**Verify Checksums (`SHA256SUMS.txt`)**

```bash
# macOS
shasum -a 256 -c SHA256SUMS.txt --ignore-missing

# Linux / Windows Git Bash
sha256sum -c --ignore-missing SHA256SUMS.txt

# Windows PowerShell
Get-FileHash .\TimelineGeotag-v1.2.0-windows.zip -Algorithm SHA256
```

### 2.2 One-Click Install, Update & Uninstall

Each release ZIP includes a native installer script that performs **atomic staging with automatic rollback** if a copy or file lock fails.

#### macOS (`Install_or_Update_macOS.command`)

- **Default Install Path:** `/Users/<username>/Library/Application Support/Adobe/Lightroom/Modules/TimelineGeotag.lrplugin`
- **Install or Update:** Unzip the release archive and double-click **`Install_or_Update_macOS.command`** (or run it in Terminal). Running it on a newer release cleanly replaces the previous installation and removes stale files.
- **Uninstall:** Run with `--uninstall` from Terminal:
  ```bash
  ./Install_or_Update_macOS.command --uninstall
  ```
- **Advanced CLI Options:**
  ```bash
  ./Install_or_Update_macOS.command [--uninstall] [--non-interactive] [--target-dir "/path/to/Modules"]
  ```

#### Windows (`Install_or_Update_Windows.bat`)

- **Default Install Path:** `%APPDATA%\Adobe\Lightroom\Modules\TimelineGeotag.lrplugin`
- **Install or Update:** Extract the full ZIP archive first (do not run from inside the compressed preview), close Lightroom Classic if files are locked, and double-click **`Install_or_Update_Windows.bat`**.
- **Uninstall:** Run from Command Prompt or PowerShell:
  ```bat
  Install_or_Update_Windows.bat --uninstall
  ```
- **Advanced CLI Options:**
  ```bat
  Install_or_Update_Windows.bat [--uninstall] [--non-interactive] [--target-dir "C:\Path\To\Modules"]
  ```

> **Manual Installation Alternative:** You can also move `TimelineGeotag.lrplugin` to any permanent folder (e.g., `/Users/<username>/Documents/Lightroom Plugins/TimelineGeotag.lrplugin`) and register it via **`File > Plug-in Manager... > Add...`** in Adobe Lightroom Classic.

### 2.3 First-Run OS Security Prompts (Unsigned Open-Source Builds)

Because open-source release binaries are unsigned, your operating system may ask for confirmation on first run:

- **macOS Gatekeeper:**
  - If macOS blocks `Install_or_Update_macOS.command` or `bin/mac/matcher_cli`, open **System Settings > Privacy & Security** and click **Open Anyway** / **Allow Anyway**.
  - Or remove the browser download quarantine flag once in Terminal:
    ```bash
    xattr -dr com.apple.quarantine "/Users/<username>/Library/Application Support/Adobe/Lightroom/Modules/TimelineGeotag.lrplugin"
    ```
  - **Read-Only Plug-in Guarantee:** The installer script clears quarantine on the installed bundle when you run it, while the Lightroom Classic plug-in itself (`PythonRunner.lua`) **never** runs `xattr -d` automatically — it only inspects quarantine read-only and falls back to System Python 3.9+ if available.
  - **Intel Mac (`x86_64`) Note:** If an Apple Silicon (`arm64`) binary reports a CPU mismatch, the plug-in cleanly falls back to System Python 3.9+ (or use `TimelineGeotag-v1.2.0-lite.zip`).
- **Windows SmartScreen:**
  - If Windows Defender SmartScreen appears on first launch of `Install_or_Update_Windows.bat` or `bin\win\matcher_cli.exe`, click **More info > Run anyway**.

### 2.4 Checking for Updates in Plug-in Manager

To preserve strict zero-network behavior, the plug-in **never** checks for updates automatically in the background. When you want to check for a new version manually:

1. Open **`File > Plug-in Manager... > Timeline Geotag`**.
2. Click **`[Open Releases & Updates Page...]`**.
3. Your default web browser opens `https://github.com/Inmo-Kang/timeline-geotag-lrplugin/releases` (triggered strictly on explicit click; `LrHttp` remains 0 lines).
4. In the same panel, click **`Test Engine`** to verify the active runtime (`Custom Path` → `Bundled Standalone Binary` → `System Python 3.9+`).

---

## 3. Exporting On-Device Google Maps Timeline Data (5 Language Regions)

`TimelineGeotag.lrplugin` ships with **6 UI locales** (`en`, `ko`, `es`, `ja`, `zh_cn`, `zh_tw`) that can be switched live inside the dialog without restarting Lightroom Classic or losing your current settings.

Export your on-device JSON directly from your phone and transfer it to your computer via USB, AirDrop, or local storage:

| Language Region | Android (`Timeline.json`) | iOS (`location-history.json`) |
| :--- | :--- | :--- |
| **English** | `Phone Settings > Location > Location services > Timeline > Export Timeline data`<br>*Alternative on some devices:* `Google Maps app > Profile icon > Your Timeline > ⋮ > Location and privacy settings > Export Timeline data` | `Google Maps app > Profile icon > Your Timeline > ⋯ (More) > Location and privacy settings > Export Timeline data` |
| **한국어** | `휴대전화 설정 > 위치 > 위치 서비스 > 타임라인 > 타임라인 데이터 내보내기`<br>*일부 기기:* `Google 지도 앱 > 프로필 아이콘 > 내 타임라인 > ⋮ > 위치 및 개인정보 보호 설정 > 타임라인 데이터 내보내기` | `Google 지도 앱 > 프로필 아이콘 > 내 타임라인 > ⋯(더보기) > 위치 및 개인정보 보호 설정 > 타임라인 데이터 내보내기` |
| **Español** *(España / Latinoamérica)* | **España:** `Ajustes del teléfono > Ubicación > Servicios de ubicación > Cronología > Exportar datos de Cronología`<br>**Latinoamérica:** `Configuración del teléfono > Ubicación > Servicios de ubicación > Rutas > Exportar datos de Rutas`<br>*En algunos dispositivos:* `app Google Maps > icono de perfil > Tu Cronología / Tus rutas > ⋮ > Ajustes / Configuración de ubicación y privacidad > Exportar datos de Cronología / Rutas` | **España:** `app Google Maps > icono de perfil > Tu Cronología > ⋯ (Más) > Ajustes de ubicación y privacidad > Exportar datos de Cronología`<br>**Latinoamérica:** `app Google Maps > icono de perfil > Tus rutas > ⋯ (Más) > Configuración de ubicación y privacidad > Exportar datos de Rutas` |
| **日本語** | `端末の「設定」 > 「位置情報」 > 「位置情報サービス」 > 「タイムライン」 > 「タイムライン データをエクスポート」`<br>*一部端末:* `Google マップアプリ > プロフィールアイコン > タイムライン > ⋮ > 位置情報とプライバシーの設定 > タイムライン データをエクスポート` | `Google マップアプリ > プロフィールアイコン > タイムライン > ⋯（その他） > 位置情報とプライバシーの設定 > タイムライン データをエクスポート` |
| **简体中文 / 繁體中文** | **简体中文:** `手机“设置” > “位置信息” > “位置信息服务” > “时间轴” > “导出时间轴数据”` *(部分设备：`Google 地图应用 > 个人资料图标 > 您的时间轴 > ⋮ > 位置信息和隐私设置 > 导出时间轴数据`)*<br>**繁體中文:** `手機「設定」 > 「位置」 > 「定位服務」 > 「時間軸」 > 「匯出時間軸資料」` *(部分裝置：`Google 地圖應用程式 > 個人資料圖示 > 你的時間軸 > ⋮ > 位置與隱私權設定 > 匯出時間軸資料`)* | **简体中文:** `Google 地图应用 > 个人资料图标 > 您的时间轴 > ⋯（更多） > 位置信息和隐私设置 > 导出时间轴数据`<br>**繁體中文:** `Google 地圖應用程式 > 個人資料圖示 > 你的時間軸 > ⋯（更多） > 位置與隱私權設定 > 匯出時間軸資料` |

---

## 4. 4-Step Geotagging Workflow

Open the dialog in Adobe Lightroom Classic's **Library** module:
> **`Library > Plug-in Extras > Geotag from Google Timeline / GPX...`**

### Step 1: Select Target Photos
- Choose **Selected photos only** or **All visible photos in filmstrip**.
- Video files are excluded automatically (GPS is written only to still photos).
- Review the displayed **Capture Time Range** (camera wall-clock) and count of photos that already have GPS coordinates.

### Step 2: Select Timeline JSON or GPX File
- Click **`Choose File...`** and select `Timeline.json`, `location-history.json`, `Records.json`, or a `.gpx` file.
- Click **`Timeline Export Guide...`** anytime inside the dialog to view localized phone export paths.

### Step 3: Calibrate Timezone, Overseas Override & Clock Drift
- **Camera Timezone (`UTC-12:00` to `UTC+14:00`, incl. 30/45-min offsets):** Applied to photos whose EXIF does not contain an explicit timezone offset.
- **EXIF Timezone Override (`override_exif_tz`, default OFF):** Check **Ignore embedded EXIF timezone offsets** when shooting abroad with the wrong camera timezone setting, or when Lightroom attached a spurious `"Z"` (UTC) offset.
- **Camera Clock Drift (`±MM:SS` or `±HH:MM:SS`, within `±24:00:00`):**
  - Use **`+`** when the camera clock is **slower** (behind real time) — e.g., real time `10:02:15` vs. camera EXIF `10:00:00` → enter **`+02:15`**.
  - Use **`-`** when the camera clock is **faster** (ahead of real time) — e.g., real time `09:58:30` vs. camera EXIF `10:00:00` → enter **`-01:30`**.
  - UTC conversion formula:
    ```text
    T_utc = (T_cocoa + 978307200) - effective_tz_offset_sec + clock_drift_sec
    ```
- **Matching Options:** Configure **Max Interpolation Gap** (`1–1440 min`, default `120`), **High-Precision Accuracy** (`1–1000 m`, default `65`), and **Protect Existing GPS** (default **ON** so smartphone/GPS-logger photos are never overwritten).

> **OS DST Boundary Note:** When Lightroom Classic provides `dateTimeOriginalISO8601` (standard in LrC v13–v16+), capture timestamps are parsed directly without host OS timezone/DST interference. Only legacy entries lacking `dateTimeOriginalISO8601` fall back to numeric `dateTimeOriginal` via `LrDate.timeToUserFormat(..., false)`, where photos captured inside the 1-hour host OS DST transition window may follow local OS DST rules.

### Step 4: Dry-Run Preview → Atomic Apply & Single Undo
1. Click **`Step 1: Preview Matches (Dry-Run)`**. No catalog metadata is modified. Inspect the auto-detected format, indexed timeline counts, per-tier match summary (`Tier 1`, `Tier 2`, `Tier 3`, `Skipped`, `Unmatched`), and up to 5 sample photos with exact coordinates, altitude, and UTC timestamps. If you adjust any parameter, a stale-preview notice reminds you to recalculate.
2. Click **`Step 2: Apply GPS to Catalog`** and confirm the photo count. Coordinates (`gps` and finite `gpsAltitude` only) are written inside a single `catalog:withWriteAccessDo` transaction with a cancelable progress bar.
3. Press **`Cmd+Z`** (macOS) or **`Ctrl+Z`** (Windows) (`Edit > Undo`) once to revert the entire batch cleanly in a single Undo step.

---

## 5. Supported Formats, 3-Tier Engine & Benchmark

### 5.1 Four Auto-Detected Location Formats

| Format | Typical Filename | Parsed Schema Highlights |
| :--- | :--- | :--- |
| **Android On-Device Timeline** | `Timeline.json` | Root object: `semanticSegments[]` (`visit.topCandidate.placeLocation.latLng` in `"lat°, lon°"` form, `timelinePath[].point`/`time`) and `rawSignals[].position` |
| **iOS On-Device Location History** | `location-history.json` | Root list or dict segments: `"geo:lat,lon"` URIs, `startTime`/`endTime`, `durationMinutesOffsetFromStartTime`, `visit`, `timelinePath` |
| **Legacy Google Takeout** | `Records.json` | Root object: `locations[]` with `latitudeE7`/`longitudeE7`, `timestamp` or `timestampMs`, `accuracy`, `altitude` |
| **Standard GPX Track** | `*.gpx` | Streaming `xml.etree.ElementTree.iterparse` (XML namespace agnostic) for `<trkpt lat="..." lon="...">`, `<ele>`, `<time>` |

### 5.2 3-Tier Hybrid Matching Engine

Before indexing, the engine excludes low-quality cellular tower signals (`CELL`, `CELL_TOWER`, `CELLULAR`), ignores non-location metadata segments (`timelineMemory`, `parking`, `wifiScan`, `activityRecord`, `deviceActive`, `note`), and safely skips malformed segments without aborting the file.

1. **Tier 1 — High-Precision Raw Signal / GPX (`TIER1_HIGH_PRECISION`):** Matches raw GPS signals within `max_accuracy_meters` (default `65 m`) and a `±5 min` (`300 s`) window — with a `60 s` visit-conflict guard so nearby noise never overrides a confirmed indoor stay — plus standard `.gpx` trackpoints.
2. **Tier 2 — Semantic Visit Pin (`TIER2_VISIT`):** Matches photos captured within a `visit` stay interval (`startTime <= T_utc <= endTime`), selecting the highest-probability and narrowest-span interval when overlapping visits exist.
3. **Tier 3 — Linear Path Interpolation (`TIER3_PATH_INTERP`):** Linearly interpolates coordinates between bracketing path points within `max_gap_minutes` (default `120 min`), using **antimeridian (`±180°`) shortest-arc** longitude math and **strict altitude interpolation** (interpolates elevation only when both endpoints have finite altitude).
4. **Tier 4 — Conservative Unmatched (`UNMATCHED`):** Never extrapolates outside the timeline range or across gaps exceeding `max_gap_minutes`.

### 5.3 Performance Benchmark

Using compact `array.array('d')` storage and `bisect` binary search (Python 3.9+ standard library only):

| Workload | Total Match Time | Peak Memory (RSS) |
| :--- | :--- | :--- |
| **100,000 timeline points + 3,000 photos** | **`1.52 s`** | **`54.4 MB`** |

---

## 6. Local Build, Testing, i18n Contribution & License

### 6.1 Verification & Test Suite

```bash
# 1. Locale parity & idempotency check (141 keys x 6 locales)
python3 scripts/build_locales.py --check

# 2. Static Lua 5.1 sandbox, ZString, Info.lua metadata & security invariants
python3 scripts/verify_lua.py

# 3. Python unit, hybrid runtime, locale/Lua & installer tests
python3 -m unittest discover -s tests -v

# 4. Real PUC-Rio Lua 5.1 VM headless E2E suite (requires lupa.lua51 or lua5.1 + standalone binary)
TIMELINE_GEOTAG_REQUIRE_LUA51=1 python3 -m unittest tests/test_lrc_lua51_e2e.py -v
```

The real Lua 5.1 VM E2E harness (`tests/mock_lrc_sdk.lua` + `tests/test_lrc_lua51_e2e.py`) compiles all 7 `.lua` files under PUC-Rio Lua 5.1 and verifies 4 headless scenarios: `yield_boundary_guard`, `tz_roundtrip`, `reopen_locale_6`, and `dryrun_and_apply_binary`.

### 6.2 Local Standalone Build & Release Packaging

PyInstaller is intentionally isolated in `.venv-build` (never installed globally):

```bash
# Create isolated build environment (macOS / Windows Git Bash)
python3 -m venv .venv-build
.venv-build/bin/python -m pip install --upgrade pip "pyinstaller>=6.10,<7"

# Compile & smoke-test standalone binary (--probe + GPX IPC v1 match)
bash scripts/build_standalone.sh --python .venv-build/bin/python

# Package release archives + installers + LICENSE + SHA256SUMS.txt
bash scripts/package_release.sh --platform macos
bash scripts/package_release.sh --platform windows
bash scripts/package_release.sh --lite-only
```

### 6.3 Contributing Translations (`locales/*.json`)

All user-facing strings live in a single source of truth: **`locales/{en,ko,es,ja,zh_cn,zh_tw}.json`** (**141 keys** per locale).

1. Edit the relevant JSON file(s) in `locales/` (or add a new locale file) while preserving every `{placeholder}` token verbatim.
2. Regenerate `TimelineGeotag.lrplugin/i18n.lua` and `TimelineGeotag.lrplugin/TranslatedStrings_*.txt`:
   ```bash
   python3 scripts/build_locales.py
   ```
3. Run the verification gates before opening a pull request:
   ```bash
   python3 scripts/build_locales.py --check
   python3 scripts/verify_lua.py
   python3 -m unittest discover -s tests -v
   ```

### 6.4 License

Released under the **MIT License** — see [LICENSE](LICENSE) (`Copyright (c) 2026 Inmo Kang`).
