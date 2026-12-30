# Product Requirements Document (PRD): TimelineGeotag for Adobe Lightroom Classic

- **Product:** `TimelineGeotag.lrplugin` (v1.0.0)
- **Target Platform:** Adobe Lightroom Classic (LrC v13 ~ v16+, macOS / Windows)
- **Runtime Dependencies:** Python 3.9+ (Standard Library Only, 0 external pip packages, 0 network calls)
- **Supported Locales:** 5개 언어권 6종 로케일 (`en`, `ko`, `es`, `ja`, `zh_cn`, `zh_tw`)
- **Date:** 2026-12-30

---

## 1. 문제 정의 및 배경

Google이 Google Maps 위치 기록(Timeline)을 클라우드(Takeout)에서 **온디바이스 암호화 저장**으로 전환함에 따라, 기존 사진가들이 사용하던 `Records.json` 기반 지오태깅 도구가 Android `Timeline.json`과 iOS `location-history.json`의 신규 스키마를 읽지 못하는 문제가 발생했다. 또한 대다수 기존 도구는 다음 실무 결함을 안고 있다.

1. **카메라 벽시계·해외 타임존 오차:** DSLR/미러리스 카메라는 EXIF에 타임존 정보 없이 로컬 벽시계만 기록하거나, 해외 출장 시 카메라 시계를 현지 시각으로 바꾸지 않아 수 시간~수 분의 오차가 발생한다.
2. **스페인어·유럽 로케일 붕괴:** OS `LC_NUMERIC`가 쉼표(`,`) 소수점을 쓰는 환경(`es_ES`, `es_AR`, `de_DE` 등)에서 Lua `tonumber`/`string.format`이 좌표를 파손한다.
3. **비안전 일괄 쓰기:** 미리보기(Dry-Run) 없이 카탈로그를 덮어쓰거나 기존 GPS 좌표(스마트폰 촬영본·외장 GPS 로거 촬영본)를 무차별 덮어쓴다.
4. **LrC Undo 스택 버그:** `catalog:withWriteAccessDo` 내부에 GPS 외 메타데이터를 혼재 기록할 때 최신 LrC(v13~v16+)에서 Undo 손상이 발생한다.

---

## 2. 제품 목표 (Goals)

- **G1 (4종 스키마 통합 지원):** Android `Timeline.json`, iOS `location-history.json`, 구형 Takeout `Records.json`, 표준 `.gpx`를 단일 UI·엔진으로 자동 판별해 파싱한다.
- **G2 (3-Tier 하이브리드 정확도 & 보수적 안전 경계):** 고밀도 원시 신호/GPX(Tier 1) → 체류 구간 고정(Tier 2) → 경로 선형 보간(Tier 3) → 허용 간격 초과 시 미매칭(Tier 4) 원칙으로 억지 좌표 기록을 방지한다.
- **G3 (2단계 Dry-Run → Apply 안전 워크플로우):** 카탈로그를 수정하기 전에 티어별 통계와 대표 5건 미리보기를 확인하고, 기존 GPS 보호(기본 ON) 상태로 단독 트랜잭션 적용한다.
- **G4 (5개 언어권 6종 로케일 & 런타임 즉시 전환):** LrC UI 언어와 무관하게 플러그인 대화상자 안에서 `Auto (LrC)` 및 6종 언어를 즉시 전환할 수 있고, 각 언어권의 Android/iOS 구글 지도 내보내기 메뉴 경로를 제공한다.
- **G5 (완전 오프라인 & 크로스플랫폼 무설치 Python):** 네트워크 요청 0건, pip 설치 0건, macOS/Windows Python 경로 자동 탐색 및 Plug-in Manager 수동 오버라이드를 지원한다.

## 3. 비목표 (Non-Goals)

- 역지오코딩(좌표 → 도시/국가명 텍스트 자동 입력) 및 외부 지도 API 호출(오프라인 원칙 및 LrC Undo 안전성 유지).
- RAW/XMP 사이드카 파일의 직접 바이너리 수정(반드시 LrC 카탈로그 API `setRawMetadata`만 사용).
- 사진 촬영 시각(EXIF DateTimeOriginal) 자체의 영구 수정(타임존·시계 오차는 매칭 계산에만 적용).

---

## 4. 핵심 기능 요구사항

### 4.1 입력 데이터 및 스키마 자동 인식
| 포맷 | 대표 파일명 | 주요 좌표·시각 구조 |
|---|---|---|
| Android 온디바이스 | `Timeline.json` | 루트 dict: `semanticSegments[].visit.topCandidate.placeLocation.latLng` (`"37.4923°, 127.0142°"`), `timelinePath[].point`/`time`, `rawSignals[].position` |
| iOS 온디바이스 | `location-history.json` | 루트 list 또는 dict: `"geo:37.4923,127.0142"`, `startTime`/`endTime`, `durationMinutesOffsetFromStartTime` |
| Legacy Takeout | `Records.json` | 루트 dict: `locations[].latitudeE7`/`longitudeE7`, `timestamp` 또는 `timestampMs`, `accuracy`, `altitude` |
| 표준 GPX | `*.gpx` | XML 네임스페이스 무관 `<trkpt lat="..." lon="...">`, `<ele>`, `<time>` |

### 4.2 시각 보정 수식 및 파라미터
- 기준 수식: `T_utc = (T_cocoa + 978307200) - tz_offset_sec + clock_drift_sec`
- 촬영 타임존: `UTC-12:00` ~ `UTC+14:00` (30분·45분 오프셋 포함 전체 표준 타임존 드롭다운)
- 카메라 시계 오차: `±MM:SS` (예: `+02:15`, `-01:30`, 카메라가 실제보다 느리면 `+`, 빠르면 `-`)
- 최대 보간 간격(`max_gap_minutes`): 기본 `120`분 (1 ~ 1440분)
- 고밀도 신호 허용 오차(`max_accuracy_meters`): 기본 `65`m (1 ~ 1000m)
- 기존 GPS 보호(`skip_existing_gps`): 기본 `ON` (`true`)

### 4.3 2단계 플러그인 UX (`Library > Plug-in Extras`)
1. 대상 사진 범위 표시: 선택 사진이 1장뿐일 때 **"선택한 사진 1장만"** vs **"현재 필름스트립 전체 N장"**을 라디오/선택기로 명확히 선택할 수 있으며, 대상 사진의 촬영 시각 범위를 요약 표시한다.
2. **1단계 — 매칭 미리보기 (Dry-Run):** 카탈로그 쓰기 없이 매칭 엔진을 호출해 티어별 매칭 장수(고밀도/GPX, 체류 고정, 경로 보간, 기존 GPS 보존, 미매칭)와 대표 샘플 최대 5건을 대화상자 내에 즉시 표시한다.
3. **2단계 — 카탈로그에 GPS 적용 (Apply):** 1단계 완료 또는 직접 실행 시 `LrProgressScope` 진행률을 표시하며 `catalog:withWriteAccessDo` 단독 트랜잭션으로 `gps` 및 유효 `gpsAltitude`만 기록한다.
4. 언어 전환기 및 구글 지도 내보내기 가이드: 대화상자 상단에서 언어를 즉시 전환하고, Android/iOS 온디바이스 JSON 내보내기 경로를 확인한다(스페인어는 스페인/중남미 메뉴명 `Ajustes / Configuración`, `Cronología / Rutas` 병기).

---

## 5. 품질 및 검증 기준 (Acceptance Criteria)

- 4종 포맷 합성 픽스처 기반 단위 테스트 100% 통과(타임존/시계 오차/3-Tier/날짜변경선/간격 초과/기존 GPS 보호/손상 세그먼트 부분 스킵).
- 6종 로케일 JSON 키 1:1 일치, `{placeholder}` 일치, `build_locales.py` 멱등성 검증 통과.
- 모든 `.lua` 파일 구문·괄호·문자열·`LOC` 키·로케일 안전 숫자 처리 정적 검증 통과.
- `scripts/package_release.sh` 실행으로 `dist/TimelineGeotag-v1.0.0.zip` 정상 생성 및 내부 구조 검증 통과.
