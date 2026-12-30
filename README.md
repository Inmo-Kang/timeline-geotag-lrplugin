# TimelineGeotag.lrplugin (v1.1.0)

**100% offline GPS geotagging plug-in for Adobe Lightroom Classic (macOS & Windows)** using Google Maps on-device Timeline exports (`Timeline.json` / `location-history.json`), Legacy Google Takeout (`Records.json`), and standard `.gpx` track logs — powered by a **Hybrid Standalone Binary + System Python 3.9+ Fallback** engine.

> **Language Quick Links:** [English](#english) · [한국어](#한국어) · [Español](#español) · [日本語](#日本語) · [中文 (简体 / 繁體)](#中文-简体--繁體)

---

## Multilingual Overview (5 Language Regions / 6 Locales)

### English

**TimelineGeotag.lrplugin** matches still photos in Adobe Lightroom Classic (LrC v13–v16+) against local location history files with **zero network calls**. Release bundles for macOS and Windows ship with a **pre-compiled standalone binary** so photographers can unzip and start geotagging immediately without installing Python, while automatically falling back to **System Python 3.9+ (standard library only)** if needed.

- **Zero-Install Standalone & Hybrid Fallback:** Runs `Custom Path` → `Bundled Standalone Binary` → `System Python 3.9+` automatically, with live active-engine diagnostics in Plug-in Manager (`Test Engine`).
- **4 Location Formats Auto-Detected:** Android on-device `Timeline.json`, iOS on-device `location-history.json`, Legacy Google Takeout `Records.json`, and standard `.gpx` tracks (`<trkpt>`).
- **3-Tier Hybrid Matching:**
  1. **Tier 1 (High-Precision / GPX):** Raw GPS signals within your accuracy threshold (default `65 m`, 5-minute window, with a 60-second visit-conflict guard) and `.gpx` trackpoints.
  2. **Tier 2 (Visit Pin):** Semantic visit intervals (`startTime <= T_utc <= endTime`), prioritizing highest probability and narrowest span.
  3. **Tier 3 (Path Interpolation):** Linear interpolation along timeline path points within `max_gap_minutes` (default `120 min`), antimeridian (`±180°`) shortest-arc safe, and strict altitude interpolation (only when both endpoints have finite elevation).
  4. **Tier 4 (Unmatched):** Never extrapolates outside the timeline range or across exceeded gaps.
- **2-Step Safe Catalog Workflow:** Run **Step 1: Preview Matches (Dry-Run)** first to inspect counts and sample coordinates, then **Step 2: Apply GPS to Catalog** in a single atomic `withWriteAccessDo` transaction (`gps` and `gpsAltitude` only) that cleanly supports `Edit > Undo`.
- **Instant Runtime Language Switching:** Switch among **English, 한국어, Español, 日本語, 简体中文, 繁體中文** directly inside the dialog without restarting Lightroom Classic or losing form inputs.

---

### 한국어

**TimelineGeotag.lrplugin**은 Adobe Lightroom Classic(LrC v13~v16+, macOS/Windows)에서 **완전 오프라인(네트워크 요청 0건)**으로 Google Maps 온디바이스 타임라인과 GPX 트랙을 읽어 사진 카탈로그에 GPS 좌표와 고도를 기록하는 플러그인입니다. macOS·Windows용 **Standalone 번들**은 실행 바이너리를 내장해 **Python 미설치 환경에서도 압축 해제 즉시 사용**할 수 있으며, 필요 시 **시스템 Python 3.9+ 표준 라이브러리**로 자동 폴백합니다.

- **하이브리드 엔진 (무설치 Standalone 우선 + Python 3.9+ 폴백):** `사용자 지정 경로` → `내장 Standalone 바이너리` → `시스템 Python 3.9+` 순으로 자동 탐색하며, 플러그인 관리자(`엔진 테스트`)에서 현재 활성 엔진·버전·폴백 사유를 즉시 진단합니다.
- **4종 위치 파일 자동 판별:** Android 온디바이스 `Timeline.json`, iOS 온디바이스 `location-history.json`, 구형 Google Takeout `Records.json`, 표준 `.gpx` 트랙.
- **3-Tier 하이브리드 매칭:** 고정밀 원시 신호/GPX(Tier 1) → 체류 구간 핀(Tier 2) → 경로 선형 보간(Tier 3, 날짜변경선 ±180° 최단 호 및 양 끝점 유한 고도 보간) → 미매칭(Tier 4, 외삽 금지).
- **안전한 2단계 워크플로우:** **1단계 미리보기(Dry-Run)**로 형식·통계·샘플 5장을 먼저 확인한 뒤, **2단계 카탈로그 GPS 적용** 시 단일 트랜잭션(`gps`, `gpsAltitude` 전용)으로 기록해 `편집 > 실행 취소(Undo)`를 완벽하게 보존합니다.
- **실시간 언어 전환:** 대화상자 상단에서 **6종 로케일(`en`, `ko`, `es`, `ja`, `zh_cn`, `zh_tw`)**을 입력값 유지 상태로 즉시 전환할 수 있습니다.
- **온디바이스 타임라인 내보내기:**
  - Android: `휴대전화 설정 > 위치 > 위치 서비스 > 타임라인 > 타임라인 데이터 내보내기` (`Timeline.json`)
  - iOS: `Google 지도 앱 > 프로필 > 내 타임라인 > ⋯ > 위치 및 개인정보 보호 설정 > 타임라인 데이터 내보내기` (`location-history.json`)

---

### Español

**TimelineGeotag.lrplugin** es un complemento **100 % sin conexión** para Adobe Lightroom Classic (macOS y Windows) que geoetiqueta fotografías con datos locales de **Cronología (España) / Rutas (Latinoamérica)** de Google Maps, `Records.json` antiguo y pistas `.gpx`. Los paquetes **Standalone** incluyen un binario independiente listo para usar **sin instalar Python**, con respaldo automático a la biblioteca estándar de **Python 3.9+**.

- **Motor híbrido (Binario independiente + respaldo Python 3.9+):** Resuelve automáticamente `Ruta personalizada` → `Binario incluido` → `Python del sistema 3.9+`, con diagnóstico en el Gestor de complementos (`Probar motor`).
- **4 formatos compatibles con detección automática:** `Timeline.json` (Android), `location-history.json` (iOS), `Records.json` (Google Takeout antiguo) y archivos `.gpx` estándar.
- **Coincidencia híbrida en 3 niveles:** Nivel 1 (señales GPS de alta precisión / GPX) → Nivel 2 (visitas / lugares) → Nivel 3 (interpolación de ruta con cruce seguro del meridiano ±180°) → Sin coincidencia (sin extrapolación fuera de rango).
- **Flujo seguro en 2 pasos:** Ejecuta primero el **Paso 1: Vista previa (Simulación)** y luego el **Paso 2: Aplicar GPS al catálogo** en una única transacción compatible con `Edición > Deshacer`.
- **Cómo exportar los datos locales de Google Maps:**
  - **Android:**
    - España: `Ajustes del teléfono > Ubicación > Servicios de ubicación > Cronología > Exportar datos de Cronología` (`Timeline.json`)
    - Latinoamérica: `Configuración del teléfono > Ubicación > Servicios de ubicación > Rutas > Exportar datos de Rutas` (`Timeline.json`)
  - **iOS:**
    - España: `App Google Maps > icono de perfil > Tu Cronología > ⋯ > Ajustes de ubicación y privacidad > Exportar datos de Cronología` (`location-history.json`)
    - Latinoamérica: `App Google Maps > icono de perfil > Tus rutas > ⋯ > Configuración de ubicación y privacidad > Exportar datos de Rutas` (`location-history.json`)

---

### 日本語

**TimelineGeotag.lrplugin** は、Adobe Lightroom Classic（macOS / Windows）向けに設計された**完全オフライン（通信ゼロ）**の GPS ジオタグプラグインです。macOS / Windows 向け **Standalone 版**は実行バイナリを同梱しており **Python 未インストール環境でも展開してすぐ動作**し、必要に応じて **システム Python 3.9+（標準ライブラリのみ）**へ自動フォールバックします。

- **ハイブリッド実行エンジン:** `カスタムパス` → `同梱スタンドアロンバイナリ` → `システム Python 3.9+` の順に自動検出し、プラグインマネージャー（`エンジンをテスト`）で稼働中エンジンを診断できます。
- **4 種類の位置履歴フォーマットに自動対応:** Android 端末内 `Timeline.json`、iOS 端末内 `location-history.json`、旧 Google Takeout `Records.json`、標準 `.gpx` トラック。
- **3 層ハイブリッドマッチング:** Tier 1（高精度 GPS 信号 / GPX）→ Tier 2（滞在ピン）→ Tier 3（経路補間・日付変更線 ±180° 最短弧対応・両端有限値時のみ標高補間）→ Tier 4（範囲外・間隔超過時は推測せず未一致）。
- **安全な 2 ステップ処理:** まず**ステップ 1（プレビュー / ドライラン）**で件数とサンプル座標を確認し、**ステップ 2（カタログへ GPS 適用）**で単一トランザクション書き込み（`gps` / `gpsAltitude` のみ）を行うため、`編集 > 取り消し` に対応します。
- **Google マップ端末内タイムラインのエクスポート:**
  - Android: `端末の設定 > 位置情報 > 位置情報サービス > タイムライン > タイムライン データをエクスポート`（`Timeline.json`）
  - iOS: `Google マップ アプリ > プロフィール > タイムライン > ⋯ > 位置情報とプライバシーの設定 > タイムライン データをエクスポート`（`location-history.json`）

---

### 中文 (简体 / 繁體)

- **简体中文：** **TimelineGeotag.lrplugin** 是一款适用于 Adobe Lightroom Classic（macOS / Windows）的**完全离线（零网络请求）**地理标记插件。macOS / Windows **独立版（Standalone）**已内置独立可执行文件，**无需安装 Python 解压即用**，并保留 **Python 3.9+ 标准库**自动回退。自动识别 Android 设备端 `Timeline.json`、iOS 设备端 `location-history.json`、旧版 Google Takeout `Records.json` 与标准 `.gpx` 轨迹，采用三层混合匹配（高精度信号/GPX → 停留地点 → 路径线性插值，支持 ±180° 跨日界线最短弧与严格海拔插值），先通过**第 1 步预览（演练模式）**核对结果，再通过**第 2 步写入目录**单事务写入 `gps` / `gpsAltitude`（完整支持撤销）。
- **繁體中文：** **TimelineGeotag.lrplugin** 是一款專為 Adobe Lightroom Classic（macOS / Windows）打造的**完全離線（零網路連線）** GPS 地理標記外掛。macOS / Windows **獨立版（Standalone）**內建獨立執行檔，**無需安裝 Python 解壓即用**，同時支援 **Python 3.9+ 標準函式庫**自動備援。自動偵測 Android 裝置端 `Timeline.json`、iOS 裝置端 `location-history.json`、舊版 Google Takeout `Records.json` 及標準 `.gpx` 軌跡檔；透過三層混合比對與**兩步驟（先預覽演練、再單一交易套用至目錄）**安全流程，完整保留「編輯 > 還原」並支援介面內即時切換六種語系。

---

## Release Bundles & Hybrid Runtime Architecture

### 1. Choose Your Release Bundle (v1.1.0)

| Release Archive | Target Platform | Python Required? | Bundled Engine Assets |
| :--- | :--- | :--- | :--- |
| **`TimelineGeotag-v1.1.0-macos.zip`** | macOS (Apple Silicon / Standalone) | **No** (unzip & run immediately) | `bin/mac/matcher_cli` + `python/matcher_cli.py` (fallback) |
| **`TimelineGeotag-v1.1.0-windows.zip`** | Windows 10/11 (x64 / Standalone) | **No** (unzip & run immediately) | `bin/win/matcher_cli.exe` + `python/matcher_cli.py` (fallback) |
| **`TimelineGeotag-v1.1.0-lite.zip`** | macOS & Windows (Lightweight) | **Yes** (Python 3.9+, stdlib only) | `python/matcher_cli.py` only (zero binary overhead) |

> **Checksum Verification (`SHA256SUMS.txt`):** Every release includes `SHA256SUMS.txt` covering all three archives. Verify downloaded archives before unzipping:
> ```bash
> # macOS
> shasum -a 256 -c SHA256SUMS.txt --ignore-missing
> # Linux / Windows Git Bash
> sha256sum -c --ignore-missing SHA256SUMS.txt
> # Windows PowerShell
> Get-FileHash .\TimelineGeotag-v1.1.0-windows.zip -Algorithm SHA256
> ```

### 2. Hybrid Runtime Resolution Priority

The plug-in resolves the matching engine deterministically in three priority tiers:

1. **Custom Path Override (`File > Plug-in Manager > Timeline Geotag`):** If you configure a manual path to either a standalone `matcher_cli` binary or a `python3`/`python` executable, it is probed first.
2. **Bundled Standalone Binary:**
   - macOS: `TimelineGeotag.lrplugin/bin/mac/matcher_cli`
   - Windows: `TimelineGeotag.lrplugin/bin/win/matcher_cli.exe`
3. **System Python 3.9+ Fallback (Standard Library Only):**
   - **macOS:** `/opt/homebrew/bin/python3`, `/usr/local/bin/python3`, `/Library/Frameworks/Python.framework/Versions/Current/bin/python3`, `/usr/bin/python3`, `python3`
   - **Windows:** `py -3`, `python3`, `python` (verifies Python ≥ 3.9 and filters out the Microsoft Store stub)
   - Uses the bundled `TimelineGeotag.lrplugin/python/matcher_cli.py` (or `../python/matcher_cli.py` when running directly from a git checkout).

### 3. Register Plug-in in Adobe Lightroom Classic

1. Download and unzip the release archive for your platform (`TimelineGeotag-v1.1.0-macos.zip`, `TimelineGeotag-v1.1.0-windows.zip`, or `TimelineGeotag-v1.1.0-lite.zip`).
2. Move the **`TimelineGeotag.lrplugin`** folder to a permanent location (e.g., `~/Documents/Lightroom Plugins/TimelineGeotag.lrplugin`).
3. Open **Adobe Lightroom Classic**.
4. Go to **`File > Plug-in Manager...`** (macOS / Windows).
5. Click **`Add...`**, select the **`TimelineGeotag.lrplugin`** folder, and click **`Add Plug-in`**.
6. In the **Timeline Geotag Settings** section, click **`Test Engine`** to confirm the active engine (`Standalone Binary v1.1.0 (bundled)`, `System Python 3.x (auto-detected)`, or `custom`) and choose your preferred UI language.
7. Click **`Done`**.

### 4. OS Security Notices (macOS Gatekeeper & Windows SmartScreen)

- **macOS Gatekeeper (`com.apple.quarantine`):**
  - Because release binaries are unsigned open-source builds, macOS may quarantine files downloaded via a browser.
  - **Read-Only Security Guarantee:** `TimelineGeotag.lrplugin` **never** runs `xattr -d` automatically. It only checks `xattr -p com.apple.quarantine` read-only to give you an accurate diagnosis (and automatically falls back to System Python 3.9+ if available).
  - To run the bundled standalone binary on macOS, either:
    1. Open **System Settings > Privacy & Security** and click **Allow Anyway**, **or**
    2. Run the following command once in Terminal on the extracted folder:
       ```bash
       xattr -dr com.apple.quarantine "/path/to/TimelineGeotag.lrplugin"
       ```
  - **Intel Mac (`x86_64`) Note:** If an Apple Silicon (`arm64`) binary reports a CPU architecture mismatch (`bad cpu type`), the plug-in skips quarantine warnings and cleanly falls back to System Python 3.9+ (or install `TimelineGeotag-v1.1.0-lite.zip`).
- **Windows SmartScreen:**
  - Windows Defender SmartScreen may display a prompt on first launch of an unsigned executable (`bin\win\matcher_cli.exe`). Click **More info > Run anyway**, or keep Python 3.9+ installed so the plug-in can fall back seamlessly.

---

## Usage & Manual Verification Checklist

Launch the dialog in Lightroom Classic **Library** module via:

> **`Library > Plug-in Extras > Geotag from Google Timeline / GPX...`**

### Manual Testing Checklist (2-Step Workflow)

#### Pre-Flight & UI Checks
- [ ] Open **`File > Plug-in Manager > Timeline Geotag`** and click **`Test Engine`** — confirm active engine status displays `Standalone Binary v1.1.0 (bundled)` (on standalone bundles) or `System Python 3.9+ (auto-detected)` (on Lite/fallback), along with any fallback reason if applicable.
- [ ] Select a subset of photos (including at least 1 photo that already has GPS and optionally 1 video) in Library Grid/Filmstrip, then open **`Library > Plug-in Extras > Geotag from Google Timeline / GPX...`**.
- [ ] Verify the **Photo Scope** radio selector lets you toggle between **Selected photos only** and **All visible photos in filmstrip**, updating the capture time range and excluded video count immediately.
- [ ] Click **`Timeline Export Guide...`** and confirm export instructions open cleanly.
- [ ] Switch **Language** in the top bar (e.g., `한국어` → `Español` → `日本語` → `English`) — confirm all labels, group box titles, and buttons update immediately without clipping and without clearing entered fields.

#### Step 1: Dry-Run Preview (`Step 1: Preview Matches (Dry-Run)`)
- [ ] Choose a `Timeline.json`, `location-history.json`, `Records.json`, or `.gpx` file via **`Choose File...`**.
- [ ] Set **Camera Timezone**, optional **EXIF Timezone Override**, **Camera Clock Drift**, **Max Interpolation Gap (min)**, **High-Precision Accuracy (m)**, and **Protect Existing GPS**.
- [ ] Click **`Step 1: Preview Matches (Dry-Run)`**.
- [ ] Confirm the preview panel displays:
  - Detected file format (`android_timeline`, `ios_location_history`, `legacy_records`, or `gpx`).
  - Timeline statistics (high-precision points, visits, path points, skipped malformed segments).
  - Match breakdown (`Total`, `Matched`, `Skipped (GPS)`, `Unmatched`, and Tier 1 / Tier 2 / Tier 3 counts).
  - Sample preview lines (up to 5 photos with coordinates, altitude if present, and UTC timestamp).
- [ ] Confirm that **no GPS metadata was written** to the catalog during Step 1.
- [ ] Edit any parameter (e.g., change Clock Drift from `00:00` to `+01:00`) and confirm the stale preview notice appears.

#### Step 2: Apply GPS to Catalog (`Step 2: Apply GPS to Catalog`)
- [ ] Click **`Step 2: Apply GPS to Catalog`** and confirm the confirmation dialog showing the exact number of matched photos.
- [ ] Watch the progress bar complete (optionally test canceling mid-batch on a large set to verify partial-commit reporting).
- [ ] Inspect the **Metadata** panel (`GPS` and `Altitude`) and **Map** module to confirm coordinates match the Step 1 preview.
- [ ] Confirm photos that already had GPS were untouched when **Protect Existing GPS** was checked.
- [ ] Press **`Edit > Undo`** (`Cmd+Z` / `Ctrl+Z`) once and confirm the entire batch write reverts cleanly in a single Undo step.

---

## Time Calibration, Clock Drift Convention & DST Notice

### UTC Conversion Formula

```text
T_actual = T_camera + clock_drift_sec
T_utc    = (T_cocoa + 978307200) - effective_tz_offset_sec + clock_drift_sec
```

### Camera Clock Drift Sign Convention (`+` Slow / `-` Fast)

Accepted formats: `±MM:SS` or `±HH:MM:SS` (within `±24:00:00`).

| Camera Clock Behavior | Example | Value to Enter | Effect |
| :--- | :--- | :--- | :--- |
| **Camera clock is slower** (behind real time) | Real time `10:02:15`, camera EXIF `10:00:00` | **`+02:15`** (`+135s`) | Adds `2m 15s` to camera time |
| **Camera clock is faster** (ahead of real time) | Real time `09:58:30`, camera EXIF `10:00:00` | **`-01:30`** (`-90s`) | Subtracts `1m 30s` from camera time |
| **No drift** | Camera synced accurately | **`00:00`** (or blank) | `0s` adjustment |

### EXIF Timezone Precedence, Override & OS DST Boundary Disclosure

1. **Priority 1 — `dateTimeOriginalISO8601` (OS timezone & DST isolated):**
   - When Lightroom Classic provides `dateTimeOriginalISO8601`, the plug-in parses the exact camera wall-clock date/time directly without OS timezone interference.
   - By default, if the photo's EXIF includes an explicit timezone offset (e.g., `+09:00`, `-05:00`, or `Z`), **that per-photo EXIF offset takes precedence** over the dialog's **Camera Timezone** dropdown.
   - If `dateTimeOriginalISO8601` has no timezone suffix, the dialog's **Camera Timezone** offset (`UTC-12:00` through `UTC+14:00`, including 30- and 45-minute offsets) is applied.
2. **EXIF Timezone Override (`Ignore embedded EXIF timezone offsets`, default OFF):**
   - Enable the **EXIF Timezone Override** checkbox in Section 3 to ignore embedded EXIF offsets (such as overseas photos captured with the wrong camera `OffsetTimeOriginal`, or photos where Lightroom Classic attached a spurious `"Z"` UTC offset) and force your selected **Camera Timezone** above instead.
3. **Priority 2 — Numeric `dateTimeOriginal` fallback (OS DST boundary limitation):**
   - Only for rare legacy catalog entries or older Lightroom Classic versions where `dateTimeOriginalISO8601` is unavailable, the plug-in falls back to formatting numeric `dateTimeOriginal` via `LrDate.timeToUserFormat(..., false)` to invert the host OS timezone offset and recover camera wall-clock time.
   - **Known Limitation:** For legacy entries that lack both an explicit EXIF timezone offset and `dateTimeOriginalISO8601`, photos captured during the 1-hour operating system Daylight Saving Time (DST) transition window (once or twice per year) may be subject to the host OS's local DST wall-clock interpretation.

---

## Developer Workflow

All verification and packaging scripts use **Python 3.9+ standard library** + `bash` (100% compatible with macOS and Windows Git Bash; zero external `zip`/`unzip`/`rsync` dependencies). Only optional standalone binary compilation uses PyInstaller inside an isolated `.venv-build`.

### 1. Build & Validate Locales (SSOT: `locales/*.json`, 140 keys × 6 locales)

```bash
# Regenerate TimelineGeotag.lrplugin/TranslatedStrings_*.txt and i18n.lua
python3 scripts/build_locales.py

# Fail-closed parity & byte-for-byte idempotency check
python3 scripts/build_locales.py --check
```

### 2. Static Lua 5.1 Sandbox, ZString & Hybrid Security Verification

```bash
# Lexer balance, Lua 5.2+ syntax/escape blocking, LrC sandbox global checks (zero os.*),
# yield-safe LrTasks.pcall enforcement (including findRuntime), explicit LrDate.timeToUserFormat
# isGMT checks, string.gsub safety, Adobe ZString TranslatedStrings_*.txt state-machine checks,
# LOC/i18n.t key parity, LrView.share width rules, LC_NUMERIC safety, LrC SDK Undo/offline
# invariants, PythonRunner.lua Gatekeeper read-only guard (zero xattr -d), SSOT anti-drift check
python3 scripts/verify_lua.py
```

### 3. Run Unit & Integration Tests

```bash
python3 -m unittest discover -s tests -v
```

### 4. Build Standalone Binary (`scripts/build_standalone.sh`)

PyInstaller is intentionally **never** installed globally (Fail-Closed). Use an isolated `.venv-build` (or pass `--lite-only` to skip binary compilation):

```bash
# macOS (isolated build venv)
python3 -m venv .venv-build
.venv-build/bin/python -m pip install --upgrade pip "pyinstaller>=6.10,<7"
bash scripts/build_standalone.sh --python .venv-build/bin/python

# Windows (Git Bash, isolated build venv)
python -m venv .venv-build
.venv-build/Scripts/python.exe -m pip install --upgrade pip "pyinstaller>=6.10,<7"
bash scripts/build_standalone.sh --python .venv-build/Scripts/python.exe

# Skip binary compilation (Lite build only)
bash scripts/build_standalone.sh --lite-only
```

`build_standalone.sh` automatically runs two live smoke tests against the compiled binary:
1. `<bin> --probe` (`TIMELINE_GEOTAG_BIN_OK` + exit `0`)
2. End-to-end IPC v1 match against `tests/fixtures/sample_track.gpx` (`status == "ok"`)

### 5. Package & Verify Release Archives (`scripts/package_release.sh`)

```bash
# Package Lite archive only (runs all verification gates + Info.lua/ENGINE_VERSION parity)
bash scripts/package_release.sh --lite-only

# Package platform standalone archive (bundles bin/<mac|win>/matcher_cli + python/matcher_cli.py fallback,
# enforces POSIX 0o100755 execute permission on macOS binary, verifies ZIP integrity & SHA-256)
bash scripts/package_release.sh --platform macos
bash scripts/package_release.sh --platform windows

# Package into a custom isolated output directory (optional --binary / --skip-gates)
bash scripts/package_release.sh --lite-only --dist-dir /tmp/tg-dist

# Verify SHA256SUMS.txt
cd dist && shasum -a 256 -c SHA256SUMS.txt
```

### 6. Automated GitHub Actions Release Pipeline (`.github/workflows/release.yml`)

Pushing a version tag matching `v*` (e.g. `v1.1.0`) or triggering `workflow_dispatch`:
1. Verifies 3-way version parity (`git tag == "v" + Info.lua VERSION == "v" + matcher_cli.ENGINE_VERSION`).
2. Runs `build_locales.py --check`, `verify_lua.py`, and `unittest` across `ubuntu-latest`, `macos-latest`, and `windows-latest`.
3. Builds and smoke-tests standalone binaries on `macos-latest` and `windows-latest`, plus the Lite archive on `ubuntu-latest`.
4. Generates and verifies `SHA256SUMS.txt` and publishes all 4 assets (`-lite.zip`, `-macos.zip`, `-windows.zip`, `SHA256SUMS.txt`) idempotently to GitHub Releases.

---

## Privacy & Offline Guarantee

- **Zero network access:** Neither `LrHttp` nor `LrSocket` is imported or called anywhere in the plug-in, and `python/matcher_cli.py` (both source and compiled binary) uses strictly local file I/O.
- **No Gatekeeper tampering:** The plug-in never executes `xattr -d` or mutates macOS quarantine attributes.
- **Automatic temp cleanup:** Temporary UTF-8 JSON exchange files created during matching are automatically deleted via `LrFunctionContext` cleanup handlers even if an error occurs.
