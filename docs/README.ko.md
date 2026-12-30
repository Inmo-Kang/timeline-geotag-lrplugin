# TimelineGeotag.lrplugin (v1.2.0)

[English](../README.md) | 한국어

**Adobe Lightroom Classic (macOS / Windows)용 100% 오프라인 다국어 GPS 지오태깅 플러그인**입니다. Google 지도 온디바이스 타임라인(Android `Timeline.json` / iOS `location-history.json`), 구형 Google Takeout(`Records.json`), 표준 `.gpx` 트랙을 읽어 카탈로그에 GPS 좌표와 고도를 기록하며, **내장 Standalone 바이너리 + 시스템 Python 3.9+ 자동 폴백** 하이브리드 엔진으로 동작합니다.

---

## 1. 해결하는 핵심 문제

1. **2024년 이후 Google 지도 온디바이스 타임라인 전환 완벽 대응:** Google이 Google Takeout 클라우드 위치 기록 내보내기를 중단하고 타임라인을 스마트폰 기기 내 암호화 저장으로 전환하면서, 기존 `Records.json` 전용 지오태깅 도구가 더 이상 동작하지 않게 되었습니다. 본 플러그인은 최신 **Android `Timeline.json`**과 **iOS `location-history.json`**을 구형 `Records.json` 및 `.gpx`와 함께 단일 엔진으로 자동 판별·파싱합니다.
2. **외부 ExifTool 메타데이터 충돌 제로(Lightroom Classic 카탈로그 API 직접 기록):** 외부 ExifTool로 RAW/XMP 사이드카 파일을 뒤에서 덮어쓰면 Lightroom 카탈로그와 메타데이터 충돌 경고가 발생합니다. `TimelineGeotag.lrplugin`은 Adobe 공식 카탈로그 API(`catalog:withWriteAccessDo` / `photo:setRawMetadata`)만 사용해 `gps`와 유효 `gpsAltitude`만 단일 트랜잭션으로 안전하게 기록하며, `편집 > 실행 취소(Undo)`를 완벽하게 보존합니다.
3. **100% 오프라인 프라이버시 보장:** 이동 경로는 가장 민감한 개인정보입니다. 플러그인 전체 코드에 **`LrHttp` / `LrSocket` 0줄**, **네트워크 요청 0건**, 외부 역지오코딩·텔레메트리 0건 원칙을 강제하며, 매칭에 쓰인 임시 JSON 파일도 `LrFunctionContext` 정리 핸들러로 즉시 자동 삭제합니다.
4. **Python 무설치 Standalone + 로케일 안전 설계:** macOS·Windows Standalone 배포판은 실행 바이너리를 내장해 Python 설치 없이 압축 해제 후 바로 사용할 수 있으며, 필요 시 시스템 Python 3.9+(표준 라이브러리 전용)로 자동 폴백합니다. 또한 `LocaleSafeJson.lua`를 통해 소수점으로 쉼표(`,`)를 쓰는 유럽·스페인어권 OS 로케일(`LC_NUMERIC`)에서도 GPS 좌표 손상을 원천 차단합니다.

---

## 2. 다운로드, 원클릭 설치·업데이트·제거 및 OS 보안 허용

최신 릴리스 다운로드:
**[https://github.com/Inmo-Kang/timeline-geotag-lrplugin/releases/latest](https://github.com/Inmo-Kang/timeline-geotag-lrplugin/releases/latest)**

### 2.1 다운로드 선택 가이드 (v1.2.0)

| 릴리스 파일 | 권장 대상 | Python 필요 여부 | 포함 구성 |
| :--- | :--- | :--- | :--- |
| **`TimelineGeotag-v1.2.0-macos.zip`** | **macOS (권장)** — Apple Silicon Standalone | **불필요** | `TimelineGeotag.lrplugin/` (내장 `bin/mac/matcher_cli` + `python/matcher_cli.py` 폴백), `Install_or_Update_macOS.command`, `LICENSE` |
| **`TimelineGeotag-v1.2.0-windows.zip`** | **Windows 10/11 x64 (권장)** — Standalone | **불필요** | `TimelineGeotag.lrplugin/` (내장 `bin/win/matcher_cli.exe` + `python/matcher_cli.py` 폴백), `Install_or_Update_Windows.bat`, `LICENSE` |
| **`TimelineGeotag-v1.2.0-lite.zip`** | Python 3.9+ 보유자 (Intel Mac 포함 macOS / Windows) | **필요** (Python 3.9+, 표준 라이브러리만 사용) | `TimelineGeotag.lrplugin/` (`python/matcher_cli.py` 전용), `Install_or_Update_macOS.command`, `Install_or_Update_Windows.bat`, `LICENSE` |
| **`SHA256SUMS.txt`** | 배포 압축 파일 3종 무결성 검증용 | — | SHA-256 해시 목록 |

**무결성 검증 (`SHA256SUMS.txt`)**

```bash
# macOS
shasum -a 256 -c SHA256SUMS.txt --ignore-missing

# Linux / Windows Git Bash
sha256sum -c --ignore-missing SHA256SUMS.txt

# Windows PowerShell
Get-FileHash .\TimelineGeotag-v1.2.0-windows.zip -Algorithm SHA256
```

### 2.2 원클릭 설치·업데이트·제거 방법

각 릴리스 ZIP에는 **임시 스테이징 복사 후 원자적 교체 및 실패 시 자동 롤백**을 수행하는 설치 스크립트가 포함되어 있습니다.

#### macOS (`Install_or_Update_macOS.command`)

- **기본 설치 경로:** `/Users/<username>/Library/Application Support/Adobe/Lightroom/Modules/TimelineGeotag.lrplugin`
- **설치 / 업데이트:** 릴리스 ZIP 압축을 푼 뒤 **`Install_or_Update_macOS.command`**를 더블클릭(또는 터미널 실행)합니다. 새 버전으로 다시 실행하면 기존 잔여 파일을 정리하며 깔끔하게 업데이트됩니다.
- **제거 (`--uninstall`):** 터미널에서 아래 명령을 실행합니다.
  ```bash
  ./Install_or_Update_macOS.command --uninstall
  ```
- **고급 옵션:**
  ```bash
  ./Install_or_Update_macOS.command [--uninstall] [--non-interactive] [--target-dir "/path/to/Modules"]
  ```

#### Windows (`Install_or_Update_Windows.bat`)

- **기본 설치 경로:** `%APPDATA%\Adobe\Lightroom\Modules\TimelineGeotag.lrplugin`
- **설치 / 업데이트:** ZIP 파일 압축을 완전히 푼 뒤(압축 미리보기 창 안에서 실행 금지), Lightroom Classic이 실행 중이라면 종료한 다음 **`Install_or_Update_Windows.bat`**를 더블클릭합니다.
- **제거 (`--uninstall`):** 명령 프롬프트 또는 PowerShell에서 실행합니다.
  ```bat
  Install_or_Update_Windows.bat --uninstall
  ```
- **고급 옵션:**
  ```bat
  Install_or_Update_Windows.bat [--uninstall] [--non-interactive] [--target-dir "C:\Path\To\Modules"]
  ```

> **수동 등록 방법:** 원하는 영구 폴더(예: `/Users/<username>/Documents/Lightroom Plugins/TimelineGeotag.lrplugin`)에 폴더를 직접 옮긴 뒤, Lightroom Classic의 **`파일 > 플러그인 관리자... > 추가...`**에서 등록할 수도 있습니다.

### 2.3 최초 실행 시 OS 보안 경고 허용 절차

오픈소스 릴리스 바이너리는 미서명 빌드이므로 최초 실행 시 운영체제 보안 확인이 표시될 수 있습니다.

- **macOS Gatekeeper:**
  - `Install_or_Update_macOS.command` 또는 내장 바이너리(`bin/mac/matcher_cli`)가 차단되면 **시스템 설정 > 개인정보 보호 및 보안**에서 **그래도 열기(확인 없이 허용)**를 클릭하세요.
  - 또는 터미널에서 설치된 플러그인 폴더에 격리 속성 해제 명령을 한 번 실행하세요.
    ```bash
    xattr -dr com.apple.quarantine "/Users/<username>/Library/Application Support/Adobe/Lightroom/Modules/TimelineGeotag.lrplugin"
    ```
  - **플러그인 읽기 전용 보안 원칙:** 사용자가 직접 실행하는 설치 스크립트는 설치된 폴더의 격리 속성을 자동 정리하지만, Lightroom Classic 플러그인 런타임(`PythonRunner.lua`) 자체는 **절대 `xattr -d`를 자동 실행하지 않습니다.** 읽기 전용으로만 상태를 진단하며, 차단 시 시스템 Python 3.9+로 안전하게 폴백합니다.
  - **Intel Mac (`x86_64`) 안내:** Apple Silicon(`arm64`) 바이너리의 아키텍처 불일치가 감지되면 시스템 Python 3.9+로 자동 폴백합니다(`TimelineGeotag-v1.2.0-lite.zip` 사용 권장).
- **Windows SmartScreen:**
  - `Install_or_Update_Windows.bat` 또는 `bin\win\matcher_cli.exe` 최초 실행 시 Windows Defender SmartScreen 창이 뜨면 **추가 정보 > 실행**을 클릭하세요.

### 2.4 플러그인 관리자 수동 업데이트 확인 버튼

완전 오프라인 원칙을 지키기 위해 플러그인은 백그라운드 자동 업데이트 확인을 전혀 수행하지 않습니다. 새 버전 확인이 필요할 때만 아래 버튼을 사용하세요.

1. **`파일 > 플러그인 관리자... > 타임라인 지오태그`**를 엽니다.
2. **`[릴리스 및 업데이트 페이지 열기...]`** 버튼을 클릭합니다.
3. 클릭한 시점에만 기본 웹 브라우저로 `https://github.com/Inmo-Kang/timeline-geotag-lrplugin/releases`가 열립니다(`LrHttp` 0줄 유지).
4. 같은 화면의 **`엔진 테스트`** 버튼으로 현재 활성 엔진(`수동 지정` → `내장 독립 실행 바이너리` → `시스템 Python 3.9+`)과 버전을 즉시 진단할 수 있습니다.

---

## 3. Google 지도 온디바이스 타임라인 추출 메뉴 경로 (5개 언어권)

플러그인 UI는 **6종 로케일(`en`, `ko`, `es`, `ja`, `zh_cn`, `zh_tw`)**을 지원하며, 대화상자 상단 드롭다운에서 Lightroom Classic 재시작이나 입력값 초기화 없이 즉시 언어를 전환할 수 있습니다.

스마트폰에서 온디바이스 JSON을 직접 내보낸 뒤 USB, AirDrop 또는 로컬 저장소로 PC에 복사해 사용하세요.

| 언어권 | Android (`Timeline.json`) | iOS (`location-history.json`) |
| :--- | :--- | :--- |
| **English** | `Phone Settings > Location > Location services > Timeline > Export Timeline data`<br>*일부 기기:* `Google Maps app > Profile icon > Your Timeline > ⋮ > Location and privacy settings > Export Timeline data` | `Google Maps app > Profile icon > Your Timeline > ⋯ (More) > Location and privacy settings > Export Timeline data` |
| **한국어** | `휴대전화 설정 > 위치 > 위치 서비스 > 타임라인 > 타임라인 데이터 내보내기`<br>*일부 기기:* `Google 지도 앱 > 프로필 아이콘 > 내 타임라인 > ⋮ > 위치 및 개인정보 보호 설정 > 타임라인 데이터 내보내기` | `Google 지도 앱 > 프로필 아이콘 > 내 타임라인 > ⋯(더보기) > 위치 및 개인정보 보호 설정 > 타임라인 데이터 내보내기` |
| **Español** *(España / Latinoamérica)* | **España:** `Ajustes del teléfono > Ubicación > Servicios de ubicación > Cronología > Exportar datos de Cronología`<br>**Latinoamérica:** `Configuración del teléfono > Ubicación > Servicios de ubicación > Rutas > Exportar datos de Rutas`<br>*일부 기기:* `app Google Maps > icono de perfil > Tu Cronología / Tus rutas > ⋮ > Ajustes / Configuración de ubicación y privacidad > Exportar datos de Cronología / Rutas` | **España:** `app Google Maps > icono de perfil > Tu Cronología > ⋯ (Más) > Ajustes de ubicación y privacidad > Exportar datos de Cronología`<br>**Latinoamérica:** `app Google Maps > icono de perfil > Tus rutas > ⋯ (Más) > Configuración de ubicación y privacidad > Exportar datos de Rutas` |
| **日本語** | `端末の「設定」 > 「位置情報」 > 「位置情報サービス」 > 「タイムライン」 > 「タイムライン データをエクスポート」`<br>*일부 기기:* `Google マップアプリ > プロフィールアイコン > タイムライン > ⋮ > 位置情報とプライバシーの設定 > タイムライン データをエクスポート` | `Google マップアプリ > プロフィールアイコン > タイムライン > ⋯（その他） > 位置情報とプライバシーの設定 > タイムライン データをエクスポート` |
| **简体中文 / 繁體中文** | **简体中文:** `手机“设置” > “位置信息” > “位置信息服务” > “时间轴” > “导出时间轴数据”` *(일부 기기: `Google 地图应用 > 个人资料图标 > 您的时间轴 > ⋮ > 位置信息和隐私设置 > 导出时间轴数据`)*<br>**繁體中文:** `手機「設定」 > 「位置」 > 「定位服務」 > 「時間軸」 > 「匯出時間軸資料」` *(일부 기기: `Google 地圖應用程式 > 個人資料圖示 > 你的時間軸 > ⋮ > 位置與隱私權設定 > 匯出時間軸資料`)* | **简体中文:** `Google 地图应用 > 个人资料图标 > 您的时间轴 > ⋯（更多） > 位置信息和隐私设置 > 导出时间轴数据`<br>**繁體中文:** `Google 地圖應用程式 > 個人資料圖示 > 你的時間軸 > ⋯（更多） > 位置與隱私權設定 > 匯出時間軸資料` |

---

## 4. 4단계 사용 워크플로우

Lightroom Classic **라이브러리(Library)** 모듈에서 아래 메뉴로 대화상자를 엽니다.
> **`라이브러리 > 플러그인 기타 > Google 타임라인 / GPX로 지오태깅...`**

### 1단계: 대상 사진 선택
- **선택한 사진만** 또는 **현재 필름스트립 전체 사진** 중 처리 범위를 선택합니다.
- 동영상 파일은 자동으로 제외되며(정지 사진에만 GPS 기록), 대상 사진의 **촬영 시각 범위(카메라 기준 시각)**와 기존 GPS 보유 장수가 즉시 표시됩니다.

### 2단계: 타임라인 / GPX 파일 선택
- **`파일 선택...`**을 눌러 `Timeline.json`, `location-history.json`, `Records.json`, 또는 `.gpx` 파일을 지정합니다.
- 대화상자 안의 **`타임라인 내보내기 가이드...`** 버튼을 누르면 언제든 현재 UI 언어에 맞춘 스마트폰 추출 경로를 확인할 수 있습니다.

### 3단계: 타임존·해외 출사 오프셋 무시·카메라 시계 오차 보정
- **촬영 타임존 (`UTC-12:00` ~ `UTC+14:00`, 30분·45분 오프셋 포함):** EXIF에 명시적 타임존 오프셋이 없는 사진에 적용됩니다.
- **EXIF 타임존 무시 (`override_exif_tz`, 기본 OFF):** 해외 출사 시 카메라 타임존을 현지 시각으로 변경하지 않고 촬영했거나, Lightroom이 잘못된 `"Z"`(UTC) 오프셋을 붙인 경우 **내장 EXIF 타임존 오프셋 무시**에 체크해 위에서 선택한 촬영 타임존을 강제 적용할 수 있습니다.
- **카메라 시계 오차 (`±MM:SS` 또는 `±HH:MM:SS`, `±24:00:00` 이내):**
  - 카메라 시계가 실제보다 **느릴 때(뒤처짐)** **`+`** 입력 — 예: 실제 `10:02:15`, 카메라 EXIF `10:00:00` → **`+02:15`**
  - 카메라 시계가 실제보다 **빠를 때(앞서감)** **`-`** 입력 — 예: 실제 `09:58:30`, 카메라 EXIF `10:00:00` → **`-01:30`**
  - UTC 변환 수식:
    ```text
    T_utc = (T_cocoa + 978307200) - effective_tz_offset_sec + clock_drift_sec
    ```
- **매칭 세부 옵션:** **최대 보간 간격**(`1~1440분`, 기본 `120분`), **고정밀 허용 오차**(`1~1000m`, 기본 `65m`), **기존 GPS 보호**(기본 **ON**, 스마트폰·외장 GPS 로거 촬영본 보호)를 설정합니다.

> **OS 서머타임(DST) 경계 안내:** LrC v13~v16+에서 제공하는 `dateTimeOriginalISO8601`이 존재하면 OS 타임존·DST 간섭 없이 카메라 벽시계를 직접 파싱합니다. `dateTimeOriginalISO8601`이 없는 구형 카탈로그 항목만 숫자형 `dateTimeOriginal` 폴백(`LrDate.timeToUserFormat(..., false)`)을 사용하며, 이 경우 연 1~2회 1시간짜리 OS 서머타임 전환 구간에서 호스트 OS의 로컬 DST 해석 영향을 받을 수 있습니다.

### 4단계: 1단계 Dry-Run 미리보기 → 2단계 카탈로그 적용 및 단일 실행 취소
1. **`1단계: 매칭 미리보기 (Dry-Run)`**를 클릭합니다. 이 단계에서는 카탈로그에 단 1건도 기록하지 않고 인식된 포맷, 타임라인 통계, 티어별 매칭 장수(`Tier 1`, `Tier 2`, `Tier 3`, `기존 GPS 보존`, `미매칭`)와 대표 샘플 최대 5건(좌표·고도·UTC 시각)을 먼저 확인합니다. 설정이나 범위를 바꾸면 미리보기 만료 안내가 표시됩니다.
2. **`2단계: 카탈로그에 GPS 적용`**을 누르고 확인 창에서 대상 장수를 확인합니다. 진행률 표시줄과 함께 단일 `catalog:withWriteAccessDo` 트랜잭션으로 `gps` 및 유한 `gpsAltitude`만 기록합니다.
3. 적용 후 되돌리고 싶다면 **`Cmd+Z`**(macOS) 또는 **`Ctrl+Z`**(Windows, `편집 > 실행 취소`) 한 번으로 전체 일괄 기록을 깔끔하게 원복할 수 있습니다.

---

## 5. 4종 지원 포맷, 3-Tier 매칭 엔진 및 성능 벤치마크

### 5.1 자동 판별 지원 포맷 4종

| 포맷 | 대표 파일명 | 주요 파싱 구조 |
| :--- | :--- | :--- |
| **Android 온디바이스 타임라인** | `Timeline.json` | 루트 dict: `semanticSegments[]`(`visit.topCandidate.placeLocation.latLng` `"lat°, lon°"` 형식, `timelinePath[].point`/`time`) 및 `rawSignals[].position` |
| **iOS 온디바이스 위치 기록** | `location-history.json` | 루트 list 또는 dict: `"geo:lat,lon"` URI, `startTime`/`endTime`, `durationMinutesOffsetFromStartTime`, `visit`, `timelinePath` |
| **구형 Google Takeout** | `Records.json` | 루트 dict: `locations[]` (`latitudeE7`/`longitudeE7`, `timestamp` 또는 `timestampMs`, `accuracy`, `altitude`) |
| **표준 GPX 트랙** | `*.gpx` | `xml.etree.ElementTree.iterparse` 스트리밍 파싱(XML 네임스페이스 무관): `<trkpt lat="..." lon="...">`, `<ele>`, `<time>` |

### 5.2 3-Tier 하이브리드 매칭 엔진

인덱싱 전 단계에서 저품질 기지국 신호(`CELL`, `CELL_TOWER`, `CELLULAR`)와 비위치 세그먼트(`timelineMemory`, `parking`, `wifiScan`, `activityRecord`, `deviceActive`, `note`)를 자동 배제하며, 일부 손상된 세그먼트가 있어도 전체 중단 없이 안전하게 건너뜁니다.

1. **Tier 1 — 고정밀 원시 신호 / GPX (`TIER1_HIGH_PRECISION`):** 허용 오차 반경(기본 `65 m`) 이내 및 `±5분(300초)` 창 내 원시 GPS 신호(실내 체류 구간과 충돌하지 않도록 `60초` 체류 보호 가드 적용) 및 `.gpx` 트랙포인트를 최우선 매칭합니다.
2. **Tier 2 — 체류 구간 고정 (`TIER2_VISIT`):** `visit` 체류 구간(`startTime <= T_utc <= endTime`) 내 촬영 사진을 고정 매칭하며, 겹치는 구간이 있으면 확률이 가장 높고 기간이 가장 좁은 체류 지점을 우선합니다.
3. **Tier 3 — 이동 경로 선형 보간 (`TIER3_PATH_INTERP`):** 최대 보간 간격(기본 `120분`) 이내의 앞뒤 `timelinePath` 포인트 사이를 선형 보간합니다. **날짜변경선(`±180°`) 최단 호** 보간과 **엄격한 고도 보간**(양 끝점 모두 유한 고도가 있을 때만 계산)을 적용합니다.
4. **Tier 4 — 보수적 미매칭 (`UNMATCHED`):** 타임라인 기록 범위 밖이거나 최대 보간 간격을 초과한 사진은 억지 외삽 없이 미매칭으로 남깁니다.

### 5.3 성능 벤치마크 요약

Python 3.9+ 표준 라이브러리 전용 `array.array('d')` 압축 배열과 `bisect` 이진 탐색 기반으로 측정한 결과입니다.

| 테스트 워크로드 | 총 매칭 소요 시간 | 피크 메모리 (RSS) |
| :--- | :--- | :--- |
| **100,000개 타임라인 포인트 + 3,000장 사진** | **`1.52s`** | **`54.4 MB`** |

---

## 6. 로컬 빌드, 테스트, 다국어 기여 및 라이선스

### 6.1 검증 및 테스트 실행

```bash
# 1. 다국어 키 정합성 및 멱등성 검증 (141개 키 x 6종 로케일)
python3 scripts/build_locales.py --check

# 2. Lua 5.1 정적 샌드박스, ZString, Info.lua 메타데이터 및 보안 불변식 검증
python3 scripts/verify_lua.py

# 3. 단위 테스트, 하이브리드 런타임, 로케일/Lua, 설치 스크립트 테스트
python3 -m unittest discover -s tests -v

# 4. 실제 PUC-Rio Lua 5.1 VM 헤드리스 E2E 테스트 (lupa.lua51 또는 lua5.1 + Standalone 바이너리 필요)
TIMELINE_GEOTAG_REQUIRE_LUA51=1 python3 -m unittest tests/test_lrc_lua51_e2e.py -v
```

실제 Lua 5.1 VM E2E 하니스(`tests/mock_lrc_sdk.lua` + `tests/test_lrc_lua51_e2e.py`)는 7개 `.lua` 파일 전체를 PUC-Rio Lua 5.1로 컴파일하고 4가지 시나리오(`yield_boundary_guard`, `tz_roundtrip`, `reopen_locale_6`, `dryrun_and_apply_binary`)를 검증합니다.

### 6.2 로컬 Standalone 빌드 및 릴리스 패키징

PyInstaller는 전역 설치하지 않고 격리된 `.venv-build` 가상환경에서만 실행합니다.

```bash
# 격리 빌드 환경 생성 (macOS / Windows Git Bash)
python3 -m venv .venv-build
.venv-build/bin/python -m pip install --upgrade pip "pyinstaller>=6.10,<7"

# Standalone 바이너리 컴파일 및 자동 스모크 테스트 (--probe + GPX IPC v1 매칭)
bash scripts/build_standalone.sh --python .venv-build/bin/python

# 릴리스 아카이브 + 원클릭 설치기 + LICENSE + SHA256SUMS.txt 패키징
bash scripts/package_release.sh --platform macos
bash scripts/package_release.sh --platform windows
bash scripts/package_release.sh --lite-only
```

### 6.3 다국어 (`locales/*.json`) 기여 가이드

모든 UI 문자열의 단일 정본(SSOT)은 **`locales/{en,ko,es,ja,zh_cn,zh_tw}.json`**(로케일당 **141개 키**)입니다.

1. `locales/` 폴더의 JSON 파일을 수정하거나 새 로케일 JSON을 추가할 때 모든 `{placeholder}` 변수를 원형 그대로 유지하세요.
2. 아래 명령으로 `TimelineGeotag.lrplugin/i18n.lua`와 `TimelineGeotag.lrplugin/TranslatedStrings_*.txt`를 재생성합니다.
   ```bash
   python3 scripts/build_locales.py
   ```
3. Pull Request 전 검증 게이트를 모두 통과하는지 확인하세요.
   ```bash
   python3 scripts/build_locales.py --check
   python3 scripts/verify_lua.py
   python3 -m unittest discover -s tests -v
   ```

### 6.4 라이선스

본 프로젝트는 **MIT License**로 배포됩니다. 자세한 내용은 [LICENSE](../LICENSE) (`Copyright (c) 2026 Inmo Kang`)를 참고하세요.
