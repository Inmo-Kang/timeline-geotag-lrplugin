# Final Specification: TimelineGeotag.lrplugin (v1.1.0)

*   **Author:** Inmo Kang (Elephant Architect)
*   **Status:** Hardened & Verified (v1.0.0 Hardened Baseline `6db572d` + v1.1.0 EGM Goldfish 5-Stage Adversarial Review — All P0/P1/P2 Resolved)
*   **Date:** 2026-12-30

--------------------------------------------------------------------------------

## Overview

`TimelineGeotag.lrplugin`은 Adobe Lightroom Classic(LrC v6~v16+, macOS/Windows; 권장 v13~v16+)에서 완전 오프라인(네트워크 호출 0건)으로 Google Maps 온디바이스 타임라인(Android `Timeline.json`, iOS `location-history.json`), 구형 Google Takeout `Records.json`, 표준 `.gpx` 트랙 파일을 파싱해 사진 카탈로그에 GPS 좌표와 고도를 기록하는 5개 언어권 6종 로케일(`en`, `ko`, `es`, `ja`, `zh_cn`, `zh_tw`) 플러그인이다.

아키텍처는 **경량 Lua 5.1 프론트엔드(`TimelineGeotag.lrplugin/`)**와 **단일 정본 매칭 엔진(`python/matcher_cli.py`, Python 3.9+ 표준 라이브러리 전용)**으로 분리되며, v1.1.0부터 **하이브리드 런타임(PyInstaller Standalone 바이너리 우선 + 시스템 Python 3.9+ 자동 폴백)** 및 **GitHub Actions 멀티플랫폼 릴리스 파이프라인**을 제공한다. `locales/{en,ko,es,ja,zh_cn,zh_tw}.json`(v1.0.0 132키 → v1.1.0 140키) 단일 정본에서 LrC 정적 번역(`TranslatedStrings_*.txt`)과 런타임 즉시 전환 모듈(`i18n.lua`)을 자동 생성한다.

## Resolved Design Contracts (Goldfish & 2nd Red-Team Audit Hardening)

### 1. LrC Cocoa Epoch 벽시계 정규화, EXIF 오프셋 보호/오버라이드 및 타임존·시계 오차 수식 (GF-P0-1, GF-P1-4, RT-P0-3, GF-B-P0-1, GF-B-P1-4)

#### 1.1 Lua 측 촬영 시각 추출 (`GeotagDialog.lua`)
- `fetchRawMetadataSafe(catalog, unionPhotos)`가 `LrTasks.pcall`로 `catalog:batchGetRawMetadata(unionPhotos, { "dateTimeOriginalISO8601", "dateTimeOriginal", "gps", "isVideo" })`를 일괄 조회한다. `"dateTimeOriginalISO8601"` 키를 지원하지 않는 구형 LrC 버전에서 호출이 실패하거나 테이블을 반환하지 않으면 자동으로 `{ "dateTimeOriginal", "gps", "isVideo" }` 3키 폴백 조회로 전환한다.
- **`LrDate.timeToComponents`는 LrC SDK에 존재하지 않으므로 절대 사용하지 않는다.**
- 각 사진의 촬영 시각 추출 우선순위:
  1. **`dateTimeOriginalISO8601` 존재 시 (1순위, OS 타임존/DST 완전 차단):**
     - 정규 패턴 `^(%d%d%d%d)%-(%d%d)%-(%d%d)[T ](%d%d):(%d%d):(%d%d)(%.?%d*)(.*)$`로 파싱.
     - 벽시계 초: `wallCocoa = LrDate.timeFromComponents(y, mo, d, h, mi, s, 0) + frac` (7번째 인자 `0` = UTC 오프셋 0초).
     - 말미 오프셋 문자열이 `"Z"`이면 `exif_tz_offset_sec = 0`, `"[+-]HH:MM"` 또는 `"[+-]HHMM"`이면 해당 정수 초를 `exif_tz_offset_sec`로 함께 Python에 전달한다.
     - 말미 오프셋이 없으면 `exif_tz_offset_sec = nil`(Python이 사용자 선택 `tz_offset_sec` 적용).
  2. **`dateTimeOriginalISO8601`이 `nil`이고 `dateTimeOriginal` 숫자가 존재할 때 (2순위 폴백, `isGMT = false` 수학적 필수 규약):**
     - `local okFmt, wallStr = pcall(LrDate.timeToUserFormat, rawTime, "%Y-%m-%d %H:%M:%S", false)`로 **`isGMT = false`를 명시**해 OS 로컬 벽시계 문자열을 복원하고 `(y, mo, d, h, mi, s)`에 소수초 `frac = rawTime - math.floor(rawTime)`를 더해 `wallCocoa = LrDate.timeFromComponents(y, mo, d, h, mi, s, 0) + frac`를 계산한다(`exif_tz_offset_sec = nil`).
     - **수학적 근거 (`isGMT = false` 필수 이유):** LrC `dateTimeOriginal` 숫자는 EXIF 벽시계 시각을 **호스트 OS 로컬 타임존**으로 해석해 인코딩한 Cocoa UTC 초다(예: 파리 14:00:00 촬영본을 서울 KST `+09:00` PC에서 읽으면 `05:00:00Z`). `isGMT = false`로 포맷해야 호스트 OS 오프셋(`+09:00`)이 정확히 역변환되어 진짜 카메라 벽시계 `"14:00:00"`이 복원되고, 이어 `timeFromComponents(..., 0)`이 호스트 무관 벽시계 초를 만든 뒤 Python이 사용자 `tz_offset_sec`을 단 1회 차감한다. 반대로 `isGMT = true`를 전달하면 `timeToUserFormat(..., true)` → `timeFromComponents(..., 0)`이 항등함수가 되어 호스트 OS 오프셋이 잔류하고 타임존이 2중 차감되는 치명적 오차가 발생하므로 금지한다.
     - 한계 고지: EXIF에 오프셋이 없고 `dateTimeOriginalISO8601`도 없는 극소수 구형 카탈로그 항목에서 OS DST 전환 시각(1년에 1시간)에는 OS 로컬 시간 해석 한계가 존재할 수 있음을 README에 명시한다.
  3. 둘 다 없으면 `capture_time_cocoa = nil` → Python이 `UNMATCHED (NO_CAPTURE_TIME)` 반환.

#### 1.2 Python 측 UTC 변환 수식 & `override_exif_tz` 계약 (`python/matcher_cli.py`)
- 상수: `UNIX_EPOCH_OFFSET = 978307200` (2001-01-01T00:00:00Z).
- 유효 타임존 오프셋 결정 (`config.override_exif_tz`, 기본값 `false`):
  - `effective_tz = tz_offset_sec if (override_exif_tz or exif_tz_val is None) else int(round(exif_tz_val))`
  - `override_exif_tz = false` (기본): 사진에 `exif_tz_offset_sec`가 명시되어 있으면 사진별 내장 EXIF 오프셋을 존중하고, 없을 때만 사용자 선택 `tz_offset_sec` 적용.
  - `override_exif_tz = true` (강제 오버라이드): 내장 EXIF 오프셋(해외 여행 중 카메라 타임존 미변경으로 잘못 기록된 `OffsetTimeOriginal`이나 LrC가 임의 부여한 `"Z"` UTC 오프셋 포함)을 무시하고 사용자 선택 `tz_offset_sec`을 강제 적용해 사진을 구제한다.
  - Lua는 항상 순수 벽시계 `capture_time_cocoa`와 원본 `exif_tz_offset_sec` 및 `config.override_exif_tz`를 그대로 전달하며, 유효 오프셋 선택과 UTC 변환은 Python 단일 경로에서 수행한다(`_validate_and_extract_config` 8-tuple의 index `6`이 `override_exif_tz: bool`, 비-bool 전달 시 `INVALID_INPUT`).
- **시계 오차 부호 규약:** `T_actual = T_camera + clock_drift_sec`
  - 카메라 시계가 실제보다 **느리면 양수(`+`)** (예: 실제 10:02:15, 카메라 10:00:00 → `+02:15` → `+135s`).
  - 카메라 시계가 실제보다 **빠르면 음수(`-`)** (예: 실제 09:58:30, 카메라 10:00:00 → `-01:30` → `-90s`).
- 최종 수식:
  ```text
  T_utc = (T_cocoa + 978307200) - effective_tz_offset_sec + clock_drift_sec
  ```
- **`parse_tz_offset(tz_str: str) -> int`:**
  - `"Z"` / `"UTC"` → `0`.
  - 선택적 `"UTC"` 접두 제거 후 정규식 `^([+-])(\d{2}):?(\d{2})$` 매칭.
  - 부호 문자를 먼저 추출(`sign = -1 if m.group(1) == "-" else 1`)해 `"-00:30"` 같은 음수-0시 경계 버그 차단.
  - 분은 `{0, 15, 30, 45}`만 허용, 최종 초는 `-43200 <= sec <= 50400` (`UTC-12:00` ~ `UTC+14:00`) 강제.
- **`parse_clock_drift(drift_str: str) -> int`:**
  - 빈 문자열 / `"0"` / `"00:00"` / `"+00:00"` / `"-00:00"` → `0`.
  - 허용 형식: `^([+-])?(\d{1,4}):(\d{2})$` (`MM:SS`, `SS < 60`) 또는 `^([+-])?(\d{1,2}):(\d{2}):(\d{2})$` (`HH:MM:SS`, `MM < 60`, `SS < 60`).
  - 부호 문자를 먼저 추출(`sign = -1 if s.startswith("-") else 1`)해 `"-00:30"` → `-30` 보장.
  - 최대 허용 범위: `-86400 <= sec <= 86400` (`±24:00:00`), 초과·오형식 시 `ValueError`.

---

### 2. 4종 위치 포맷 파싱 & Python 3.9 호환성 & 메모리 전략 (GF-P0-2, GF-P1-1, GF-P2-1)

#### 2.1 Python 3.9 완벽 호환 ISO-8601 파서 (`parse_iso_timestamp`)
- Python 3.9/3.10의 `datetime.fromisoformat()` 한계(`Z`, 가변 소수초, `+HHMM`)를 원천 회피하기 위해 정규식 파서 사용:
  `^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|z|[+-]\d{2}:?\d{2})?$`
- 소수초: 6자리 초과 절삭, 6자리 미만 우측 `0` 패딩(`(frac + "000000")[:6]`).
- 타임존: `Z`/`z` → `timezone.utc`, `[+-]HH[:]MM` → `timezone(timedelta(...))`, 타임존 부재(naive) → GPX/Timeline 표준에 따라 `timezone.utc`로 간주(실행 OS 로컬 타임존 개입 0건).

#### 2.2 4종 포맷 자동 판별 및 필드 매핑
- 파일 스니핑 및 JSON 오픈 시 `encoding="utf-8-sig"`(UTF-8 BOM 제거), GPX `ET.iterparse`는 바이너리 `"rb"` 모드 사용.
- 포맷 자동 판별:
  1. 확장자 `.gpx` 또는 BOM 제거 후 첫 비공백 문자 `<` → **`gpx`**.
  2. JSON 로드 후:
     - `isinstance(data, list)` → **`ios_location_history`** (루트 배열).
     - `isinstance(data, dict)`:
       - `isinstance(data.get("locations"), list)` → **`legacy_records`**.
       - `"semanticSegments"` 또는 `"rawSignals"` 키 존재 → **`android_timeline`** (내부에 `"geo:..."` 좌표가 섞여도 통합 좌표 파서가 자동 처리).
       - `isinstance(data.get("timelineObjects"), list)` 또는 `isinstance(data.get("segments"), list)` → **`ios_location_history`**.
- **통합 좌표 파서 (`parse_latlng`):**
  - `"37.4923°, 127.0142°"` (도 기호 `°`, 음수, 공백 허용)
  - `"geo:37.4923,127.0142"` (선택적 `;u=...` 파라미터 무시)
  - `"37.4923, 127.0142"`
  - `dict`: `latLng` / `LatLng`, `latitude`+`longitude`, `latitudeE7`+`longitudeE7` (`/ 1e7`)
  - 검증: `math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0`.
- **세부 포맷 규칙 및 저품질 셀타워(`CELL`) 방어 (RT-P1-2, GF-B-P1-3):**
  - **저품질 신호 소스 집합 (`_LOW_QUALITY_SIGNAL_SOURCES`):** `{"CELL", "CELL_TOWER", "CELLULAR"}` (대문자 정규화; `position.source` 우선, 없으면 상위 `signal.source` 참조).
    - Android `rawSignals[]`와 Legacy `Records.json` 모두에서 소스가 저품질 집합에 속하면 보고된 `accuracy` 값과 무관하게 **Tier 1 (`hp_raw`) 편입을 원천 배제**한다.
    - Tier 3 (`path_raw`) 편입 시에도 정렬 키를 `acc_sort = math.inf`로 강등한다. 이로써 (1) `visit` 체류 구간 내부에서 Tier 2(`TIER2_VISIT`)가 `CELL`에 역전되는 현상 0건, (2) 동일 초에 `GPS`와 `CELL`이 공존하면 `GPS`가 `acc_sort` 우위로 승리, (3) `visit`·`GPS`가 전혀 없는 구간에서만 최후 보간 보조점으로 활용된다.
  - **Android `Timeline.json`:**
    - `semanticSegments[]`: `visit` → `topCandidate.placeLocation` (dict `latLng` 또는 string) 파싱 후 좌표가 없으면 `visit.placeLocation`으로 폴백(`if coords is None: coords = parse_latlng(visit_obj.get("placeLocation"))`). `placeVisit` 구간 시간 판정은 `0.0 or` 대신 명시적 `is None` 체크 적용. `probability` (float 변환 실패/부재 시 `0.0`), `startTime <= endTime` 검증(`start_ts > end_ts`면 `skipped_segments += 1`). `timelinePath[]` → `point`, `time` 또는 `durationMinutesOffsetFromStartTime` (부모 `startTime + float(min) * 60`). `activity` → `start`/`end` 좌표를 `startTime`/`endTime` 경로점으로 보조 추가. `timelineMemory`·`parking` 등 위치 없는 정상 세그먼트는 `ignored_non_location += 1`.
    - `rawSignals[]`: `position` 키가 없으면(`wifiScan`, `activityRecord`) `ignored_non_location += 1`. `position` 내 `LatLng`/`latLng`, `accuracyMeters` 또는 `accuracyMm / 1000.0`, `altitudeMeters`/`altitude`, `timestamp`(또는 상위 `signal.timestamp`). 비저품질(`not is_low_quality_source`)이면서 `accuracy is not None and 0 <= accuracy <= max_accuracy_meters`일 때만 Tier 1(`hp_raw`) + Tier 3(`path_raw`) 편입; 그 외 유효 좌표는 Tier 3 편입(저품질 `CELL*` 소스는 `acc_sort = math.inf` 강등).
  - **iOS `location-history.json`:** 루트 list 또는 dict 세그먼트 배열 처리. `visit.topCandidate.placeLocation`(또는 `visit.placeLocation` 폴백)이 `"geo:..."` 직접 문자열이어도 파싱, `probability` 문자열(`"0.85"`) float 변환, `timelinePath[].durationMinutesOffsetFromStartTime` 문자열/숫자/음수/소수(`"-2.5"`, `"12.75"`) 모두 처리.
  - **Legacy `Records.json`:** `locations[]`의 `latitudeE7`/`longitudeE7`, `timestamp`(ISO) 또는 `timestampMs`(str/int ms `/ 1000.0`), `accuracy`(m), `altitude`(m), `source`. 비저품질(`not is_low_quality_source`)이면서 `accuracy is not None and 0 <= accuracy <= max_accuracy_meters` → Tier 1 + Tier 3; 그 외(및 `CELL`/`CELL_TOWER`/`CELLULAR` 강등분) → Tier 3(`CELL*`는 `acc_sort = math.inf`).
  - **`.gpx`:** `ET.iterparse(f, events=("start", "end"))`로 `root` 참조 확보 후 로컬 태그명 `trkpt` 파싱(`lat`, `lon`, 자식 `ele`, `time`). `<trkpt>`는 GPS 트랙이므로 Tier 1 + Tier 3 모두 편입. 각 `trkpt` 완료 후 `elem.clear()`, `<trkseg>` 완료 후 `root.clear()`로 메모리 회수. `<rtept>`/`<wpt>`는 트랙이 아니므로 무시.
- **메모리 전략 (`TimelineIndex` 단일화 — GF-P0-6, GF-P2-1):**
  - `json.load()` 파싱 직후 `del data`로 원본 파이썬 dict/list를 즉시 해제한다(100MB JSON 로드 시 피크 RAM 약 5~8배 점유 후 즉시 회수).
  - `TimelineIndex`는 `array.array('d')` 병렬 배열(`hp_ts`, `hp_lat`, `hp_lon`, `hp_alt`, `path_ts`, `path_lat`, `path_lon`, `path_alt`, 결측 고도는 `math.nan`)과 정렬된 `VisitInterval` 리스트(`visit_starts`, `visit_prefix_max_ends`, `visits`)로 구성한다.
  - 포인트 정렬 키: `(ts, accuracy_or_inf)`로 결정론적 정렬 후 동일 `ts` 중복 시 가장 정확도 높은(앞선) 1건으로 병합(deduplicate)하여 `dt == 0` 0나눗셈을 구조적으로 제거하고, 보간 함수에도 `dt <= 0` 방어 가드를 둔다.

---

### 3. 3-Tier 하이브리드 매칭 & 경계 조건 (GF-P0-3, GF-P1-2, GF-P1-5)

- **Pre-check:**
  1. `skip_existing_gps == True` AND `photo.has_gps == True` → `tier = "SKIPPED_EXISTING_GPS"` (고도만 결측이어도 기존 GPS 사진은 전체 건너뜀).
  2. `photo.capture_time_cocoa is None` → `tier = "UNMATCHED"`, `reason = "NO_CAPTURE_TIME"`.
  3. 타임라인에 유효 포인트/체류가 0건 → `tier = "UNMATCHED"`, `reason = "NO_TIMELINE_DATA"`.
- **공통 보간 수식:**
  - 경도 최단 호(±180° 날짜변경선):
    ```python
    def interpolate_lon(lon1: float, lon2: float, ratio: float) -> float:
        delta = lon2 - lon1
        if delta > 180.0:
            delta -= 360.0
        elif delta < -180.0:
            delta += 360.0
        lon = lon1 + delta * ratio
        if lon > 180.0:
            lon -= 360.0
        elif lon < -180.0:
            lon += 360.0
        return lon
    ```
    (`|lon2 - lon1| == 180.0`일 때는 `delta = lon2 - lon1` 그대로 결정론적 진행.)
  - 고도 보간: **양 끝점 모두 유한 숫자(`not math.isnan(a1) and not math.isnan(a2)`)일 때만 선형 보간**, 한쪽이라도 결측(`NaN`)이면 `None` 반환. 음수 고도(예: `-400.0`m) 정상 허용. 단일 포인트 정확 일치/스냅 시 해당 포인트 고도가 유한하면 그대로 반환.
- **Tier 1 (`TIER1_HIGH_PRECISION`):**
  - 대상 포인트: 고품질 원시 GPS 신호(`hp_raw`, GPX `<trkpt>` 포함). Android 및 Legacy의 저품질 `CELL`/`CELL_TOWER`/`CELLULAR` 신호는 `hp_raw`에서 원천 배제된다.
  - 유효 창: `effective_hp_window = min(300.0, max_gap_minutes * 60.0)`.
  - `hp_ts`에서 `bisect_left`로 `p_prev (t <= T_utc)`와 `p_next (t >= T_utc)` 탐색.
  - 정확 일치(`t == T_utc`) → 해당 포인트 즉시 반환(`gap_sec = 0.0`).
  - 양쪽 모두 존재하고 `T_utc - p_prev.t <= effective_hp_window` AND `p_next.t - T_utc <= effective_hp_window` AND `(p_next.t - p_prev.t) <= max_gap_minutes * 60.0` → 선형 보간 반환.
  - 한쪽만 `effective_hp_window` 이내일 때: `T_utc`가 유효 `visit` 구간(Tier 2) 내부가 **아니면** 최근접 Tier 1 포인트 스냅; `visit` 구간 내부라면 단측 스냅이 5분 전 외부 도로 좌표로 튀는 것을 막기 위해 **단측 거리 ≤ 60초일 때만 Tier 1 스냅, 60초 초과 시 Tier 2 체류 좌표 우선**으로 충돌 해소(GF-P0-3 반영!).
- **Tier 2 (`TIER2_VISIT`):**
  - `visit_starts`에서 `bisect_right(visit_starts, T_utc) - 1`부터 역방향으로 `visit_prefix_max_ends[idx] >= T_utc`인 동안 `start_ts <= T_utc <= end_ts` 후보 수집(비중첩 일반 $O(\log N)$, 최악 $O(N)$). `visit.topCandidate.placeLocation`이 없으면 `visit.placeLocation` 폴백 좌표를 사용한다.
  - 다중 중첩 시 `(-probability, end_ts - start_ts, start_ts)` 오름차순으로 가장 신뢰도 높고 구체적인(짧은) 체류 구간 선택.
- **Tier 3 (`TIER3_PATH_INTERP`):**
  - `path_ts`에서 `p_prev (t <= T_utc)`와 `p_next (t >= T_utc)` 탐색(`CELL`/`CELL_TOWER`/`CELLULAR` 신호는 `acc_sort = math.inf`로 강등되어 동일 시각 GPS 신호에 항상 양보하며, Tier 2 체류 구간에도 우선하지 못한다).
  - 정확 일치 → 즉시 반환.
  - 양쪽 모두 존재하고 `(p_next.t - p_prev.t) <= max_gap_minutes * 60.0` → 선형 보간 반환.
  - 한쪽이라도 없으면(타임라인 시작 전/종료 후) 외삽 금지 → Tier 4 (`UNMATCHED`, `reason = "OUT_OF_RANGE"`).
  - 간격 초과 시 → Tier 4 (`UNMATCHED`, `reason = "GAP_EXCEEDED"`).
- **Tier 4 (`UNMATCHED`):** 좌표 미할당(`lat = None, lon = None, alt = None`).

---

### 4. Lua ↔ Python IPC JSON 스키마 및 CLI 계약 (GF-P0-6)

- **CLI 실행:** `python3 -X utf8 matcher_cli.py --input <in.json> --output <out.json>`
- **Exit Codes:** `0` = 정상 처리(결과 JSON `status == "ok"`), `1` = 실행/파일/파싱/입력 검증 오류(가능한 경우 `out.json`에 `status == "error"` 기록), `2` = CLI 인자 오류.
- **`dry_run` 플래그 소속:** IPC 입력에 포함하되, Python은 본래 읽기 전용 엔진이므로 `dry_run: true`일 때도 `summary`와 `samples` 및(캐시 재사용을 위해) `results`를 정상 반환하며, **카탈로그 쓰기 여부는 전적으로 Lua `GeotagDialog.lua`의 1단계/2단계 버튼이 통제**한다(`dry_run: true`는 감사/로그용 명시 필드).
- **Input JSON (`in.json`):**
  ```json
  {
    "schema_version": 1,
    "timeline_path": "/abs/path/to/Timeline.json",
    "config": {
      "tz_offset": "+09:00",
      "clock_drift": "+02:15",
      "max_gap_minutes": 120,
      "max_accuracy_meters": 65,
      "skip_existing_gps": true,
      "override_exif_tz": false,
      "dry_run": true
    },
    "photos": [
      {
        "id": "10421",
        "filename": "IMG_0001.CR3",
        "capture_time_cocoa": 799336800.0,
        "exif_tz_offset_sec": null,
        "has_gps": false
      }
    ]
  }
  ```
- **Output JSON — Success (`out.json`, 원자적 동일 디렉터리 `.tmp` → `os.replace`):**
  ```json
  {
    "schema_version": 1,
    "status": "ok",
    "format_detected": "android_timeline",
    "timeline_stats": {
      "high_precision_points": 1240,
      "visits": 18,
      "path_points": 3420,
      "skipped_segments": 0,
      "ignored_non_location": 412
    },
    "summary": {
      "total": 50,
      "matched_total": 42,
      "tier1_high_precision": 15,
      "tier2_visit": 19,
      "tier3_path_interp": 8,
      "skipped_existing_gps": 5,
      "unmatched": 3
    },
    "samples": [
      {
        "id": "10421",
        "filename": "IMG_0001.CR3",
        "tier": "TIER2_VISIT",
        "reason": null,
        "lat": 37.4923,
        "lon": 127.0142,
        "alt": null,
        "utc_iso": "2026-05-01T05:02:15Z",
        "gap_sec": 0.0
      }
    ],
    "results": [
      {
        "id": "10421",
        "tier": "TIER2_VISIT",
        "reason": null,
        "lat": 37.4923,
        "lon": 127.0142,
        "alt": null,
        "utc_iso": "2026-05-01T05:02:15Z",
        "gap_sec": 0.0
      }
    ]
  }
  ```
- **Output JSON — Error (`out.json`):**
  ```json
  {
    "schema_version": 1,
    "status": "error",
    "error_code": "INVALID_CLOCK_DRIFT | INVALID_TZ_OFFSET | FILE_NOT_FOUND | UNSUPPORTED_FORMAT | PARSE_ERROR | INVALID_INPUT",
    "error_message": "Human-readable diagnostic detail"
  }
  ```
- **Enum 집합:**
  - `format_detected`: `"android_timeline"`, `"ios_location_history"`, `"legacy_records"`, `"gpx"`
  - `tier`: `"TIER1_HIGH_PRECISION"`, `"TIER2_VISIT"`, `"TIER3_PATH_INTERP"`, `"SKIPPED_EXISTING_GPS"`, `"UNMATCHED"`
  - `reason`: `null`, `"NO_CAPTURE_TIME"`, `"NO_TIMELINE_DATA"`, `"GAP_EXCEEDED"`, `"OUT_OF_RANGE"`
  - `samples`: 매칭 성공(`TIER1`/`TIER2`/`TIER3`) 사진 우선 최대 5건(매칭이 5건 미만이면 나머지 슬롯에 `UNMATCHED`/`SKIPPED_EXISTING_GPS` 포함 가능, 단 총 5건 이내).

---

### 5. `LocaleSafeJson.lua` (`LC_NUMERIC` 완전 방어 — GF-P0-3, GF-P1-4)

- `OS_DEC_SEP = string.match(tostring(1.5), "^1(.)5$") or "."`
- `escapePattern(ch)` 헬퍼로 `.` / `,` 등 Lua 패턴 메타문자 이스케이프.
- `safeToNumber(val)`:
  - 숫자면 유한 검사 후 그대로 반환.
  - 문자열은 앞뒤 공백 제거 후 엄격 JSON 숫자 패턴 검증(과학적 표기법 `1.5e-5` 지원). `OS_DEC_SEP ~= "."`이면 `local norm = string.gsub(s, "%.", OS_DEC_SEP)`처럼 **반드시 단일 로컬 변수에 캡처**한 뒤 `tonumber(norm)` 호출(`gsub` 2번째 반환값이 `base`로 전달되는 버그 원천 차단).
- `safeFormatNumber(num, decimals)`:
  - `num ~= num or num == math.huge or num == -math.huge` → `error("Non-finite number")` (NaN/Inf 명시적 차단).
  - `decimals` 지정 시 `string.format("%." .. decimals .. "f", num)`, 미지정 시 정수면 `string.format("%.0f", num)`, 실수면 `string.format("%.15g", num)` 후 `OS_DEC_SEP` → `"."` 치환.
- `M.emptyArray()`: 고유 센티널 메타테이블을 가진 빈 테이블 반환 → `encode` 시 `"[]"` 출력(일반 빈 테이블 `{}`은 `"{}"`).
- Lua 5.1 순수 산술 UTF-8 인코더(`encodeCodepoint(cp)`)로 `\uXXXX` 및 UTF-16 대리쌍(`0xD800..0xDBFF` + `0xDC00..0xDFFF`) 디코딩, 짝 없는 대리쌍은 `U+FFFD` 치환.

---

### 6. `PythonRunner.lua` 크로스플랫폼 탐색, Zero `os.*` 샌드박스 준수 & 안전 IPC (GF-P0-4, GF-P1-3, RT-P0-2, RT-P1-4, GF-B-P1-1, GF-B-P2-1)

- **Zero `os.*` 샌드박스 준수 & Yield-Safe 공용 래퍼 (`safeCall`):**
  - LrC Lua 5.1 샌드박스에서 차단될 수 있는 `os.*` 호출(`os.remove`, `os.getenv` 등)을 **전면 제거**한다.
  - 공용 `safeCall(fn, ...)` 헬퍼가 `LrTasks.canYield()`이면 `LrTasks.pcall`, 비동기 태스크 외부이면 `pcall`로 위임해 Yield 경계 안전성과 동기 호환성을 동시에 보장한다.
  - 임시 파일 삭제(`safeDeleteFile`)는 `safeCall(LrFileUtils.delete, path)` 단독 사용한다.
- 후보 구조체: `{ exe = "...", args = { ... }, checkExists = true|false }`:
  - 최우선: `prefs.pythonPath` (사용자 지정 시).
  - macOS (`MAC_ENV`):
    1. `/opt/homebrew/bin/python3` (`checkExists = true`)
    2. `/usr/local/bin/python3` (`checkExists = true`)
    3. `/Library/Frameworks/Python.framework/Versions/Current/bin/python3` (`checkExists = true`)
    4. `/usr/bin/python3` (`checkExists = true`)
    5. `python3` (`checkExists = false`)
  - Windows (`WIN_ENV`):
    1. `{ exe = "py", args = { "-3" }, checkExists = false }`
    2. `{ exe = "python3", args = {}, checkExists = false }`
    3. `{ exe = "python", args = {}, checkExists = false }`
- 프로브 검증: 임시 probe 출력 파일(UUID)에 `<cmd> -X utf8 -c "import sys; print('TIMELINE_GEOTAG_PY_OK' if sys.version_info >= (3, 9) else 'OLD')" > "<probeOut>" 2>&1 < /dev/null` (Windows는 `< NUL`) 실행 후 **exit code == 0 AND 출력 파일에 `TIMELINE_GEOTAG_PY_OK` 포함** 시에만 채택(Windows Store `9009` 스텁 및 3.8 이하 즉시 배제).
- Windows 실행 규약: `cmd.exe /c` 외곽 따옴표 벗김 방지를 위해 전체 명령을 `'"chcp 65001 >NUL && ' .. innerCmd .. '"' `로 래핑하고, 타임라인 경로는 CLI 인자가 아니라 UTF-8 `in.json` 내부로만 전달.
- **Unicode-Safe 읽기 & Windows 정적 ASCII 임시 디렉터리 폴백 (`readTextFile` / `writeTempFileWithFallback`):**
  - **읽기 우선순위 (`readTextFile`):** Unicode 안전 C++ API인 `safeCall(LrFileUtils.readFile, path)`를 **1순위**로 시도하고, 실패/`nil` 시에만 `io.open(path, "rb")`로 폴백한다.
  - **쓰기 폴백 & 왕복 검증 (`writeTempFileWithFallback`):** LrC SDK에 파일 쓰기 API(`LrFileUtils.writeFile`)가 없으므로 `io.open(path, "wb")`를 사용하되, 1순위 `LrPathUtils.getStandardFilePath("temp")`에 `tg_<kind>_<uuid>.*` 작성 직후 `readTextFile` 왕복 검증을 수행한다. Windows 비ASCII 사용자명 등으로 실패하면 `os.getenv` 대신 정적 ASCII 후보 목록 `WINDOWS_FALLBACK_TEMP_DIRS` (`C:\Users\Public\Documents`, `C:\Windows\Temp`, `C:\Users\Public`, `C:\ProgramData`, `C:\Temp`)를 순서대로 시도하며 각 후보마다 직접 쓰기 + `readTextFile` 왕복 검증(실패 잔여 파일은 즉시 `safeDeleteFile` 삭제)을 수행한다. 전 후보 실패 시 Fail-Closed로 `TEMP_WRITE_ERROR`를 반환한다.
  - 모든 임시 파일(`in`, `out`, `err`, `probe`)은 `LrFunctionContext.callWithContext`의 `addCleanupHandler` + `safeDeleteFile`로 예외 시에도 100% 삭제한다.
- **`resolveMatcherScript` 경로 표준화 및 루트 가드:**
  - `_PLUGIN.path`에 `safeCall(LrPathUtils.standardizePath, pluginPath)`를 적용(실패/`nil` 시 원본 유지)한 뒤, 루트 경로 보호 조건(`#clean > 1 and not string.match(clean, "^[A-Za-z]:[/\\]$")`) 하에 말미 `/`/`\`를 제거한다.
  - 1순위: `<clean>/python/matcher_cli.py` (ZIP 배포본), 2순위: `<LrPathUtils.parent(clean)>/python/matcher_cli.py` (개발 체크아웃 직결 등록).

---

### 7. `GeotagDialog.lua` & `PluginInfoProvider.lua` UI/UX, Yield-Safety, 트랜잭션 & 런타임 언어 전환 (GF-P0-5, GF-P1-3, GF-P1-4, GF-P1-5, RT-P0-1, C2-04, GF-B-P1-2)

- **전면 `LrTasks.pcall` Yield-Safety (Lua 5.1 C-call 경계 크래시 원천 차단):**
  - 비동기 태스크 및 LrC SDK yielding 호출을 감싸는 모든 보호 블록(`GeotagDialog.lua`의 `runGeotagDialog`, `onPreviewAction`, `onApplyAction`, `fetchRawMetadataSafe`, `photo:setRawMetadata("gps" / "gpsAltitude")`, 그리고 `PluginInfoProvider.lua`의 `onTestPython` 태스크 본문 전체)에 표준 `pcall` 대신 **`LrTasks.pcall`**을 사용한다.
  - 비-Yield 순수 Lua/C 호출(`LocaleSafeJson.encode/decode`, `LrDate.*`, `LOC`)만 동기 UI 콜백 안전성을 위해 표준 `pcall`을 유지한다.
- **진입 가드:** `targetPhotos` 및 `allPhotos`가 모두 0장이면 로컬라이즈드 안내 후 즉시 종료.
- **대상 스코프 선택:** `allPhotos` 중 선택 사진이 1장뿐이거나(`#selected == 1 and #all > 1`) 부분 선택 시, 라디오 버튼으로 **"선택한 사진 N장"** vs **"현재 표시된 전체 사진 M장"** 명확 선택 + 선택 변경 시 촬영 시각 범위(최초~최종 벽시계 시각 및 동영상 제외 장수) 즉시 재계산.
- **동영상 및 `has_gps` 판정:**
  - `isVideo == true` 항목은 매칭 대상에서 사전 제외(`skippedVideoCount` 표시).
  - `has_gps`: `type(gps) == "table" and type(gps.latitude) == "number" and type(gps.longitude) == "number" and gps.latitude == gps.latitude and gps.longitude == gps.longitude`.
- **표준 38개 타임존 오프셋 목록 & `overrideExifTz` 체크박스:**
  - `UTC-12:00` ~ `UTC+14:00` (30분/45분 오프셋 전부 포함: `-09:30`, `-03:30`, `+03:30`, `+04:30`, `+05:30`, `+05:45`, `+06:30`, `+08:45`, `+09:30`, `+10:30`, `+12:45`, `+13:00`, `+14:00`). 기본값은 저장된 `prefs.tzOffset` 또는 OS 현재 `LrDate.timeZone()` 근사값.
  - Section 3에 **EXIF Timezone Override** 체크박스(`overrideExifTz`, 기본값 `false`, `PluginInit.lua` 초기화)를 제공하며, 상태 동기화·`paramKeys` Stale 무효화·`computeFingerprint`·`prefs.overrideExifTz` 영속 저장·IPC `config.override_exif_tz`까지 전 8개 연동 지점을 일관 연결한다.
- **UI 수치 입력 검증:** `maxGapMinutes` (`1 ~ 1440`) 및 `maxAccuracyMeters` (`1 ~ 1000`)는 쉼표(`,`) 입력도 `.`으로 정규화해 `LocaleSafeJson.safeToNumber`로 파싱·검증.
- **스페인어 텍스트 팽창 & 런타임 즉시 언어 전환:**
  - 모든 폼 라벨에 `width = LrView.share("label_width")` 적용(고정 픽셀 폭 전면 금지).
  - 언어 드롭다운 변경 시 현재 입력 상태(`state`: 파일 경로, 타임존, `overrideExifTz`, 시계 오차, 간격, 정확도, 기존 GPS 보호, 스코프, 마지막 미리보기 결과)를 유지한 채 `LrDialogs.stopModalWithResult(contents, "reopen_locale")`로 모달을 즉시 재생성해 창 제목·그룹 박스 제목·`LrView.share("label_width")`까지 완벽 재계산.
- **비동기 실행, `dialogClosed` 수명 가드 & Stale Preview 무효화:**
  - 1단계(Preview) / 2단계(Apply) 버튼 액션은 반드시 `LrTasks.startAsyncTask`로 래핑하고 `props.isBusy`로 실행 중 컨트롤 잠금.
  - `presentSingleDialog` 내 `local dialogClosed = false` 및 `dlgContext:addCleanupHandler(function() dialogClosed = true end)`를 등록한다. `onPreviewAction`/`onApplyAction`에서 `PythonRunner.runMatcher` 반환 직후 `if dialogClosed then return end`로 이미 닫힌 모달에 대한 `props` 갱신·`LrDialogs.confirm`·`withWriteAccessDo`·`LrDialogs.message` 호출을 즉시 차단하며, 종료 시에도 `if not dialogClosed then setBusy(false) end`로 보호한다.
  - 파라미터 변경 시 `previewFingerprint`를 비교해 불일치하면 캐시된 미리보기를 무효화(상태 안내 갱신). 2단계 Apply 클릭 시 캐시가 최신이면 그대로 적용, 무효화/미실행 상태면 최신 파라미터로 `matcher_cli.py`를 자동 실행 후 적용.
- **단독 트랜잭션 GPS 쓰기, `ApplyProgress` 자동 해제 & 대량 쓰기 응답성 (Undo 버그 방지):**
  - 카탈로그 쓰기 진행률 바는 반드시 `LrFunctionContext.callWithContext("TimelineGeotag.ApplyProgress", function(progressCtx) ... LrProgressScope({ title = ..., functionContext = progressCtx }) ... end)` 내부에서 생성해 예외 발생 시에도 프로그레스 스코프가 100% 자동 종료되도록 보장한다.
  - 단일 `catalog:withWriteAccessDo(actionName, function(context) ... end, { timeout = 30 })` 내부에서 오직:
    - `LrTasks.pcall(entry.photo.setRawMetadata, entry.photo, "gps", { latitude = m.lat, longitude = m.lon })`
    - `if m.alt ~= nil then LrTasks.pcall(entry.photo.setRawMetadata, entry.photo, "gpsAltitude", m.alt) end`
  - **UI 기아 방지 및 진행률 스로틀링:** `WRITE_YIELD_INTERVAL = 25` (매 25장마다 `LrTasks.yield()` 호출해 UI 응답성과 Cancel 감지를 보장) 및 `WRITE_CAPTION_INTERVAL = 20` (`i == 1`, `i == total`, 또는 `i % 20 == 0`일 때만 `progressScope:setCaption` 갱신).
  - **Cancel 부분 커밋 계약:** 루프 도중 `progressScope:isCanceled()` 감지 시 즉시 탈출하며, 이미 기록된 `appliedCount`장은 단일 Undo 단위로 부분 커밋된 상태로 남고 `Status/ApplyCanceled` 안내(기록 수 및 `Edit > Undo` 안내)를 표시한다.
  - `withWriteAccessDo` 반환값이 `"executed"`가 아니면(`"aborted"` 등) 타임아웃/락 실패 에러를 사용자에게 명확히 보고.

---

### 8. 6종 로케일 SSOT & 빌드/검증/패키징 (`locales/*.json`, `scripts/*`) (GF-P1-4, GF-P2-2, RT-P0-4, RT-P2-1, RT-P2-2, GF-B-P0-2, GF-B-P0-3)

- **Flat 키 규격 (로케일당 132키):** `locales/{en,ko,es,ja,zh_cn,zh_tw}.json`은 Flat 키(`"Section/Key"`) JSON 객체이며 6종 모두 132키(`Dialog/OverrideExifTzLabel`, `Dialog/OverrideExifTzCheckbox`, `Dialog/OverrideExifTzHelp` 포함) 1:1 일치한다.
  - `es.json`에 스페인(`Ajustes` / `Cronología`)과 중남미(`Configuración` / `Rutas`) 메뉴 용어 병기.
  - `Info.lua`에서 사용하는 `Plugin/*`, `Menu/*` 키에는 `{placeholder}` 금지.
- **`scripts/build_locales.py` (Adobe ZString 5단계 이스케이프 & `\^[0-9]` 거부):**
  - 6종 JSON 키 집합 100% 일치 + `{placeholder}` 집합 100% 일치 + 빈 문자열 0건 + **`\^[0-9]`(`^0`..`^9`) 패턴 포함 시 Fail-Closed 거부**(Adobe ZString 위치 플레이스홀더와 `i18n.lua` `{name}` 보간 충돌 원천 차단).
  - `escape_lrc_string(value)` 확정 5단계 이스케이프 순서: `\` → `\\`, `"` → `\"`, `^` → `^^`, `\n` → `^n`, `\t` → `^t`.
  - 생성: `TimelineGeotag.lrplugin/TranslatedStrings_{en,ko,es,ja,zh_cn,zh_tw}.txt` (6종, UTF-8) 및 `TimelineGeotag.lrplugin/i18n.lua` (1종, `i18n.detectLrLocale()` 폴백 `"en"`, `i18n.t` 함수형 `string.gsub` `%` 안전 치환).
  - `--check` 플래그로 7개 산출물 전체의 디스크 바이트 1:1 멱등성 검증.
- **`scripts/verify_lua.py` (업그레이드 LrC Lua 5.1 샌드박스 정적 분석기, Fail-Closed exit 1):**
  1. 모든 `.lua` 파일 문자열/주석 인식 렉서로 괄호(`()`, `{}`, `[]`) 및 블록(`function`/`if`/`for`/`while`/`do` ↔ `end`, `repeat` ↔ `until`) 균형 검증.
  2. **Lua 5.2+ 금지 문법/이스케이프 차단:** 단문자열 렉싱 시 `\x`, `\u`, `\z` 차단(주석/롱 스트링 오탐 없음) 및 `goto`, `table.unpack`, `bit32`, `utf8.`, 연속 연산자 `<<`, `>>`, `//`, `::`, 불법 문자 `&`, `|`, 단독 `~`(`~=` 허용) 차단.
  3. **LrC 샌드박스 금지 전역 차단:** `os.*`(전면 차단), `io.popen`, `package.*`, `debug.*`, `dofile`, `loadfile`, `setfenv`, `getfenv`.
  4. **Yield-Unsafe `pcall`/`xpcall` 차단:** `LrTasks.pcall` 외 `pcall(...)`, `_G.pcall(...)`, `xpcall(...)` 인자 트리 내 yielding 심볼(`getTargetPhotos`, `getMultipleSelectedOrAllPhotos`, `batchGetRawMetadata`, `batchGetFormattedMetadata`, `withWriteAccessDo`, `setRawMetadata`, `execute`, `presentModalDialog`, `confirm`, `message`, `yield`, `sleep`, `runMatcher`, `findPython`) 등장 시 FAIL.
  5. **`LrDate.timeToUserFormat` `isGMT` 명시 검증:** 모든 호출에 3번째 boolean 인자 명시 필수(`GeotagDialog.lua`의 `dateTimeOriginal` 복원 호출은 `false` 강제).
  6. **`string.gsub` / `:gsub` 치환 안전성 검증:** 치환 인자가 함수 리터럴, 선언된 함수 식별자, 테이블 리터럴, `*_REPL` 사전 이스케이프 상수, 또는 안전 문자열 리터럴(비유효 `%` 캡처 없음)인지 검증.
  7. `LOC "$$$/TimelineGeotag/<key>=..."` 및 `i18n.t("<key>")`의 모든 키가 `locales/en.json`에 실존하는지 검증 + **Adobe ZString `TranslatedStrings_*.txt` 문자 상태 머신 검증**(원시 탭/개행/미이스케이프 `"` 금지, 허용된 `^` 이스케이프 외 및 `^0`..`^9` 금지, 모든 키가 `locales/en.json`에 실존).
  8. `GeotagDialog.lua`에서 폼 라벨 고정 픽셀 폭(`width = <숫자>`) 금지 및 `LrView.share("label_width")` 존재 확인.
  9. `LocaleSafeJson.lua` 외 파일에서 부동소수 `string.format("%...f")` 또는 무방어 `tonumber(` 직접 사용 차단(정수 `%d` 및 명시적 주석 허용 라인 제외).
  10. `GeotagDialog.lua`에서 `LrDate.timeToComponents` 금지, `withWriteAccessDo` 내부 비-GPS `setRawMetadata` 호출 금지, 오프라인 계약(`LrHttp`/`LrSocket` 금지) 검증.
  11. **SSOT Anti-Drift 검증:** `python/matcher_cli.py` 존재 필수, 워킹트리에 `TimelineGeotag.lrplugin/python/matcher_cli.py` 사본 존재 시 즉시 FAIL(배포 번들링은 `package_release.sh` 전용).
  12. 시스템에 `luac`가 있으면 `luac -p` 병행 실행.
- **`scripts/package_release.sh`:**
  - `Info.lua`에서 `VERSION` 추출(`1.0.0`) → `build_locales.py --check`, `verify_lua.py`, `unittest` 통과 확인 → `rsync --exclude 'python'` 및 `rm -rf "${STAGED_PLUGIN}/python" && mkdir -p "${STAGED_PLUGIN}/python"` 초기화 후 SSOT `python/matcher_cli.py`만 통합(`__pycache__`, `*.pyc`, `.DS_Store`, `.egm`, `.orchestra` 제외) → `dist/TimelineGeotag-v1.0.0.zip` 생성 → `unzip -t` 무결성 검증 및 **원본 `python/matcher_cli.py`와 ZIP 내부 `TimelineGeotag.lrplugin/python/matcher_cli.py`의 SHA-256 해시 완전 일치 검증** 강제.

---

### 9. v1.1.0 Hybrid Standalone Binary Runtime & Multi-Platform Release Architecture (GF-P0-1..6, GF-P1-1..4, GF-P2-1)

v1.1.0은 위 Sections 1~8의 v1.0.0 확정 불변식(100% 오프라인, Lua 5.1 샌드박스 Zero `os.*`, `LrTasks.pcall` Yield-Safety, `isGMT = false`, `LocaleSafeJson.lua`, 단일 트랜잭션 Undo, 6종 로케일 1:1 정합성)을 100% 보존하면서, Python 미설치 환경에서도 압축 해제 즉시 동작하는 Standalone 바이너리 실행 계층과 멀티플랫폼 CI 릴리스 체계를 추가한다.

#### 9.1 결정론적 바이너리 헬스체크 및 Windows UTF-8 스트림 방어 (`python/matcher_cli.py`)
- **모듈 상수:**
  - `ENGINE_VERSION = "1.1.0"`: `TimelineGeotag.lrplugin/Info.lua` `VERSION`과 1:1 일치해야 하며, `scripts/package_release.sh`, `.github/workflows/release.yml`, `tests/test_hybrid_runtime.py`가 Fail-Closed로 강제 검증한다.
  - `BINARY_PROBE_TOKEN = "TIMELINE_GEOTAG_BIN_OK"`.
- **Windows 비ASCII 리다이렉트 스트림 UTF-8 고정 (`GF-P0-2`):**
  - PyInstaller `binary` 모드는 Python 인터프리터 플래그 `-X utf8`를 받지 못하며 Windows `chcp 65001`은 파일 리다이렉트 핸들 인코딩을 바꾸지 않는다. 따라서 `main()` 진입 즉시 `sys.stdout` 및 `sys.stderr`에 `reconfigure(encoding="utf-8", errors="replace")`를 적용한다.
- **CLI `--probe` 계약:**
  - `--probe` (`action="store_true"`) 추가, `--input`/`--output`은 `required=False`로 전환.
  - `--probe` 지정 시 `TIMELINE_GEOTAG_BIN_OK\n1.1.0\n`을 stdout으로 출력하고 exit `0` 반환.
  - `--probe` 미지정 상태에서 `--input` 또는 `--output` 누락 시 `parser.error(...)` 호출로 exit `2`를 반환해 v1.0.0 CLI 오류 코드 계약을 보존한다.

#### 9.2 하이브리드 런타임 탐색, 명령 분리 및 macOS 진단 (`TimelineGeotag.lrplugin/PythonRunner.lua`)
- **경로 표준화 & 번들 바이너리 해석:**
  - 공용 `normalizePluginPath()`가 `_PLUGIN.path`에 `LrPathUtils.standardizePath` 적용 및 루트 경로 보호 하에 말미 슬래시를 제거한다.
  - `M.resolveBundledBinary(isWindows)`: macOS/POSIX는 `<plugin>/bin/mac/matcher_cli`, Windows는 `<plugin>/bin/win/matcher_cli.exe`를 검사해 실파일 존재 시 `(binPath, nil)`, 없으면 `(nil, "not_found")` 반환.
- **3단계 하이브리드 후보 우선순위 (`M.getRuntimeCandidates(prefs, isWindows)`):**
  - 후보 구조체: `{ exe, args, mode = "binary" | "python", source = "custom" | "bundled" | "system", checkExists }` (중복 키: `mode .. "\0" .. exe .. "\0" .. table.concat(args, "\0")`).
  - **Priority 0 (`source = "custom"`):** `prefs.pythonPath`가 비어 있지 않으면 소문자 basename을 판별해 `^python` / `py` / `py.exe`이면 `python` 우선 → `binary` 차선, 그 외에는 `binary` 우선 → `python` 차선으로 등록한다. 커스텀 경로 실패 시 Priority 1/2로 폴백하며, 플러그인 관리자 진단 UI에 실제 활성 `source`를 명시해 사용자가 오인하지 않게 한다.
  - **Priority 1 (`source = "bundled"`):** `M.resolveBundledBinary(isWin)` 발견 시 `mode = "binary"`, `source = "bundled"`, `checkExists = true` 등록.
  - **Priority 2 (`source = "system"`):** v1.0.0 검증된 시스템 Python 3.9+ 후보(`mode = "python"`, `source = "system"`) 등록.
  - v1.0.0 하위 호환: `M.findPython(prefs, forceReprobe)`는 `M.findRuntime(prefs, forceReprobe, nil)`로 위임하고, `M.getPythonCandidates(prefs)` 및 `M.clearPythonCache()`(별칭 `M.clearRuntimeCache()`)를 유지한다.
- **엄격한 실행 명령 분리 (`M.buildMatcherCommand`):**
  - `runtimeInfo.mode == "binary"`: `<prefix> --input <in> --output <out> > <nullDev> 2> <err> < <nullDev>` (`-X utf8` 및 `scriptPath` 절대 주입 금지).
  - `runtimeInfo.mode == "python"`: `<prefix> -X utf8 <scriptPath> --input <in> --output <out> > <nullDev> 2> <err> < <nullDev>`.
  - 양쪽 모두 `wrapPlatformCommand(..., isWin)`으로 Windows `chcp 65001 >NUL &&` 래핑을 일관 적용한다.
- **프로브, 캐시 가드 및 macOS 실패 진단 순서 (`M.findRuntime` & `diagnoseMacBinaryFailure`):**
  - 캐시 히트 가드: `not forceReprobe and cachedRuntime ~= nil and cachedCustomPath == currentCustomPath and not (skipBinary and cachedRuntime.mode == "binary")`.
  - macOS 전용 `diagnoseMacBinaryFailure` 실행 순서(실파일 존재 시):
    1. **실행 권한(`+x`) 우선 검사 (`test -x`):** 권한 부재 시 `source == "bundled"`에 한해 1회 안전한 `chmod u+x` + 재프로브 시도. 여전히 실행 불가이거나 `source == "custom"`(사용자 파일 변조 금지)이면 즉시 `BINARY_PERMISSION_DENIED`를 반환하고 `xattr -p`를 생략해 원인 덮어쓰기를 방지한다(`GF-P1-1`).
    2. **CPU 아키텍처 불일치 보호 (`bad cpu type`):** Intel Mac(`x86_64`)에서 Apple Silicon 바이너리 실행 실패 시 `nil` 진단을 반환해 거짓 `BINARY_QUARANTINED` 없이 시스템 Python으로 매끄럽게 폴백한다.
    3. **읽기 전용 Gatekeeper 검사 (`xattr -p com.apple.quarantine`):** exit `0`이면 `BINARY_QUARANTINED` 반환. **보안 불변식:** Lua 및 빌드 스크립트 어디에서도 `xattr -d`를 절대 호출하지 않는다.
  - **커스텀 경로 이중 트리거 차단 (`blockedCustomExes`):** `source == "custom"` 바이너리가 `BINARY_QUARANTINED` 또는 `BINARY_PERMISSION_DENIED`로 차단되면 동일 경로의 반대 모드 후보를 즉시 건너뛰어 macOS Gatekeeper 경고창 중복 팝업을 막는다.
  - 시스템 Python이 최종 성공하고 `bundledDiagnostic ~= nil`이면 `foundRuntime.fallbackReason = bundledDiagnostic`을 첨부한다. 전체 후보 실패 시 `TEMP_WRITE_ERROR` > `bundledDiagnostic or customDiagnostic` (`BINARY_QUARANTINED` / `BINARY_PERMISSION_DENIED`, `path` 포함) > `PYTHON_NOT_FOUND` 순으로 반환한다.
- **단일 재시도 런타임 폴백 (`M.runMatcher`):**
  - `findRuntime` 실패 시 `errRes.path = rtErr and rtErr.path`를 최상위 필드로 승격한다(`GF-P0-3`).
  - `mode == "binary" and source == "bundled"` 실행이 출력 파일 미생성(`outText == nil or outText == ""`) 및 `exitCode ~= 0 and exitCode ~= 2`로 실패한 경우, 최대 1회 `diagnoseMacBinaryFailure` 수집 → `clearRuntimeCache()` → `findRuntime(prefs, true, { skipBinary = true })` + `resolveMatcherScript()`로 시스템 Python 폴백 재실행을 수행한다(`GF-P0-4`). 폴백 불가 시 `launchDiag`가 있으면 `BINARY_QUARANTINED` / `BINARY_PERMISSION_DENIED`(+ `path`)를 반환한다.

#### 9.3 진단 UI, 에러 번역 및 6종 로케일 동기화 (`Info.lua`, `PluginInfoProvider.lua`, `GeotagDialog.lua`, `locales/*.json`)
- **`Info.lua`:** `VERSION = { major = 1, minor = 1, revision = 0, build = 1 }`.
- **`PluginInfoProvider.lua`:**
  - `LrTasks.pcall` 내부에서 `PythonRunner.findRuntime(prefs, true, nil)` 호출.
  - `(mode, source)` 조합별 4종 활성 엔진 상태 키 표시: `Prefs/EngineStatusBinaryBundled`, `Prefs/EngineStatusBinaryCustom`, `Prefs/EngineStatusPythonAuto`, `Prefs/EngineStatusPythonCustom` (`{version}`, `{path}`).
  - `fallbackReason` 존재 시 `Prefs/EngineFallbackQuarantined` 또는 `Prefs/EngineFallbackPermission` 1줄 추가.
  - 실패 시 `BINARY_QUARANTINED` → `Error/BinaryQuarantined`, `BINARY_PERMISSION_DENIED` → `Error/BinaryPermissionDenied`, 그 외에는 중립화된 `Prefs/PythonStatusFail` 표시. 상태 텍스트는 `height_in_lines = 5`로 확장하고 `LrView.share("prefs_label_width")` 유지.
- **`GeotagDialog.lua`:** `translateEngineError`에서 `result.path` 또는 `result.details.path`를 추출해 `BINARY_QUARANTINED` / `BINARY_PERMISSION_DENIED`를 6종 로케일 안내문으로 번역한다.
- **6종 로케일 SSOT (`locales/*.json`, 132 → 140키):** 신규 8키(`Error/BinaryQuarantined`, `Error/BinaryPermissionDenied`, `Prefs/EngineStatusBinaryBundled`, `Prefs/EngineStatusBinaryCustom`, `Prefs/EngineStatusPythonAuto`, `Prefs/EngineStatusPythonCustom`, `Prefs/EngineFallbackQuarantined`, `Prefs/EngineFallbackPermission`) 추가 및 기존 6키(`Prefs/PythonPathLabel`, `Prefs/PythonPathPlaceholder`, `Prefs/PythonPathHelp`, `Prefs/PythonStatusFail`, `Prefs/TestPythonButton`, `Prefs/OfflineNotice`) 하이브리드 엔진 문구 중립화.

#### 9.4 정적 검증, 격리 빌드, 100% Python 패키징 & GitHub Actions CI
- **`.gitignore`:** `.egm/`, `.orchestra/`, `dist/`, `build/`, `TimelineGeotag.lrplugin/bin/`, `.venv-build/` 차단.
- **`scripts/verify_lua.py`:**
  - `YIELDING_SDK_SYMBOLS`에 `"findRuntime"` 추가.
  - Check 14 (`check_python_runner_invariants`): `PythonRunner.lua`에 한정해 문자열 리터럴 내 `xattr -d` / `xattr -dr` 차단(`i18n.lua` 안내문 오탐 없음) 및 `resolveBundledBinary`, `buildMatcherCommand`, `findRuntime` 심볼 존재 검증.
- **`scripts/build_standalone.sh`:**
  - 크로스플랫폼 Python 3.9+ 탐색(`--python` / `python3` / `python`), `--lite-only` 즉시 exit `0`, PyInstaller 미설치 시 전역 `pip install` 금지(Fail-Closed exit `1` + `.venv-build` / `--lite-only` 안내).
  - PyInstaller `--onefile --clean --noconfirm --name matcher_cli` 빌드, macOS `chmod 0755`, 라이브 2종 스모크 테스트(`--probe` + `tests/fixtures/sample_track.gpx` IPC v1 매칭 `status == "ok"`).
- **`scripts/package_release.sh`:**
  - `Info.lua VERSION == matcher_cli.ENGINE_VERSION` Fail-Closed 교차 검증.
  - 외부 `zip`/`unzip`/`rsync` 의존성 0건의 **100% Python 표준 라이브러리** 스테이징·압축·검증 파이프라인 (`ZipInfo.create_system = 3`, macOS 바이너리 `0o100755 << 16`, 일반 파일 `0o100644 << 16`, `ZipFile.testzip()`, `python/matcher_cli.py` 및 바이너리 SHA-256 일치 확인, `<dist-dir>/SHA256SUMS.txt` 정렬 생성).
  - 산출물: `TimelineGeotag-v1.1.0-lite.zip`, `TimelineGeotag-v1.1.0-macos.zip`, `TimelineGeotag-v1.1.0-windows.zip`, `SHA256SUMS.txt`.
- **`.github/workflows/release.yml`:**
  - 트리거: `push.tags: ["v*"]` 및 `workflow_dispatch`. 최상위 최소 권한 `permissions: contents: read`, `publish-release`만 `contents: write`.
  - 3-Job 파이프라인: `verify-and-lite` (`ubuntu-latest`, 태그 3-way 버전 일치 + 검증 게이트 + Lite ZIP) → `build-standalone` (`macos-latest` & `windows-latest` 매트릭스, 네이티브 게이트 + `.venv-build` PyInstaller + 스모크 테스트 + 플랫폼 ZIP) → `publish-release` (3 ZIP 합류 + `SHA256SUMS.txt` 생성/검증 + `startsWith(github.ref, 'refs/tags/v')` 시 `gh release view`/`upload --clobber`/`create` 멱등 발행).

---

## Detailed Implementation Plan — File Manifest & Batches (v1.1.0)

| Batch | File(s) | Owner / Model |
| :--- | :--- | :--- |
| v1.0.0 Baseline (`6db572d`) | `locales/*.json`, `scripts/build_locales.py`, `python/matcher_cli.py`, `TimelineGeotag.lrplugin/*.lua`, `scripts/verify_lua.py`, `scripts/package_release.sh`, `tests/fixtures/*`, `tests/test_matcher.py`, `tests/test_locales_and_lua.py`, `README.md`, `docs/DESIGN_DOC.md` | Completed (`6db572d`) |
| v1.1.0 Batch 1 (Parallel) | `python/matcher_cli.py`, `TimelineGeotag.lrplugin/Info.lua`, `TimelineGeotag.lrplugin/PythonRunner.lua` | Worker A (`inherit`) |
| v1.1.0 Batch 1 (Parallel) | `locales/{en,ko,es,ja,zh_cn,zh_tw}.json`, `TimelineGeotag.lrplugin/PluginInfoProvider.lua`, `TimelineGeotag.lrplugin/GeotagDialog.lua` (+ `build_locales.py`) | Worker B (`inherit`) |
| v1.1.0 Batch 1 (Parallel) | `.gitignore`, `scripts/verify_lua.py`, `scripts/build_standalone.sh`, `scripts/package_release.sh`, `.github/workflows/release.yml` | Worker C (`inherit`) |
| v1.1.0 Batch 2 (Sequential) | `tests/test_locales_and_lua.py`, `tests/test_hybrid_runtime.py`, `README.md`, `docs/DESIGN_DOC.md` | Worker D (`inherit`) |

### Do Not Touch Boundaries
- 전역 `~/dotfiles` 및 사용자 시스템 설정 수정 금지.
- 원격 저장소 `git push` 금지(로컬 선별 커밋만 최종 단계에서 수행).

### Verification Plan (v1.1.0)
1. `python3 scripts/build_locales.py --check`
2. `python3 scripts/verify_lua.py`
3. `python3 -m unittest discover -s tests -v` (기존 v1.0.0 55건 + v1.1.0 하이브리드 런타임/스텁 바이너리/패키징/CI 테스트 전체 통과)
4. `bash scripts/build_standalone.sh --lite-only`
5. `bash scripts/package_release.sh --lite-only && unzip -t dist/TimelineGeotag-v1.1.0-lite.zip && cat dist/SHA256SUMS.txt`
