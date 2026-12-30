# Final Specification: TimelineGeotag.lrplugin (v1.0.0)

*   **Author:** Inmo Kang (Elephant Architect)
*   **Status:** Approved (All Goldfish P0/P1/P2 Resolved — Ready for Phase 4 Implementation)
*   **Date:** 2026-12-30

--------------------------------------------------------------------------------

## Overview

`TimelineGeotag.lrplugin`은 Adobe Lightroom Classic(LrC v13~v16+, macOS/Windows)에서 완전 오프라인(네트워크 호출 0건)으로 Google Maps 온디바이스 타임라인(Android `Timeline.json`, iOS `location-history.json`), 구형 Google Takeout `Records.json`, 표준 `.gpx` 트랙 파일을 파싱해 사진 카탈로그에 GPS 좌표와 고도를 기록하는 5개 언어권 6종 로케일(`en`, `ko`, `es`, `ja`, `zh_cn`, `zh_tw`) 플러그인이다.

아키텍처는 **경량 Lua 5.1 프론트엔드(`TimelineGeotag.lrplugin/`)**와 **Python 3.9+ 표준 라이브러리 전용 매칭 CLI 엔진(`python/matcher_cli.py`)**으로 분리되며, `locales/{en,ko,es,ja,zh_cn,zh_tw}.json` 단일 정본에서 LrC 정적 번역(`TranslatedStrings_*.txt`)과 런타임 즉시 전환 모듈(`i18n.lua`)을 자동 생성한다.

## Resolved Design Contracts (All P0/P1/P2 Fixes Applied)

### 1. LrC Cocoa Epoch 벽시계 정규화, EXIF 오프셋 보호 및 타임존·시계 오차 수식 (GF-P0-1, GF-P1-4)

#### 1.1 Lua 측 촬영 시각 추출 (`GeotagDialog.lua`)
- `catalog:batchGetRawMetadata(photos, { "dateTimeOriginalISO8601", "dateTimeOriginal", "gps", "isVideo" })`로 대상 사진 메타데이터를 일괄 조회한다.
- **`LrDate.timeToComponents`는 LrC SDK에 존재하지 않으므로 절대 사용하지 않는다.**
- 각 사진의 촬영 시각 추출 우선순위:
  1. **`dateTimeOriginalISO8601` 존재 시 (1순위, OS 타임존/DST 완전 차단):**
     - 정규 패턴 `^(%d%d%d%d)%-(%d%d)%-(%d%d)[T ](%d%d):(%d%d):(%d%d)(%.?%d*)(.*)$`로 파싱.
     - 벽시계 초: `wallCocoa = LrDate.timeFromComponents(y, mo, d, h, mi, s, 0) + frac` (7번째 인자 `0` = UTC 오프셋 0초).
     - 말미 오프셋 문자열이 `"Z"`이면 `exif_tz_offset_sec = 0`, `"[+-]HH:MM"` 또는 `"[+-]HHMM"`이면 해당 정수 초를 `exif_tz_offset_sec`로 함께 Python에 전달한다.
     - 말미 오프셋이 없으면 `exif_tz_offset_sec = nil`(Python이 사용자 선택 `tz_offset_sec` 적용).
  2. **`dateTimeOriginalISO8601`이 `nil`이고 `dateTimeOriginal` 숫자가 존재할 때 (2순위 폴백):**
     - `local wallStr = LrDate.timeToUserFormat(rawTime, "%Y-%m-%d %H:%M:%S")`로 OS 로컬 벽시계 문자열을 추출해 `(y, mo, d, h, mi, s)`를 얻고, 소수초 `frac = rawTime - math.floor(rawTime)`를 더해 `wallCocoa = LrDate.timeFromComponents(y, mo, d, h, mi, s, 0) + frac`를 계산한다(`exif_tz_offset_sec = nil`).
     - 한계 고지: EXIF에 오프셋이 없고 `dateTimeOriginalISO8601`도 없는 극소수 구형 카탈로그 항목에서 OS DST 전환 시각(1년에 1시간)에는 OS 로컬 시간 해석 한계가 존재할 수 있음을 README에 명시한다.
  3. 둘 다 없으면 `capture_time_cocoa = nil` → Python이 `UNMATCHED (NO_CAPTURE_TIME)` 반환.

#### 1.2 Python 측 UTC 변환 수식 (`python/matcher_cli.py`)
- 상수: `UNIX_EPOCH_OFFSET = 978307200` (2001-01-01T00:00:00Z).
- 유효 타임존 오프셋: 사진에 `exif_tz_offset_sec`가 명시되어 있으면 `effective_tz = exif_tz_offset_sec`, 아니면 사용자 설정 `tz_offset_sec`.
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
- **세부 포맷 규칙:**
  - **Android `Timeline.json`:**
    - `semanticSegments[]`: `visit` → `topCandidate.placeLocation` (dict `latLng` 또는 string), `probability` (float 변환 실패/부재 시 `0.0`), `startTime <= endTime` 검증(`start_ts > end_ts`면 `skipped_segments += 1`). `timelinePath[]` → `point`, `time` 또는 `durationMinutesOffsetFromStartTime` (부모 `startTime + float(min) * 60`). `activity` → `start`/`end` 좌표를 `startTime`/`endTime` 경로점으로 보조 추가. `timelineMemory`·`parking` 등 위치 없는 정상 세그먼트는 `ignored_non_location += 1`.
    - `rawSignals[]`: `position` 키가 없으면(`wifiScan`, `activityRecord`) `ignored_non_location += 1`. `position` 내 `LatLng`/`latLng`, `accuracyMeters` 또는 `accuracyMm / 1000.0`, `altitudeMeters`/`altitude`, `timestamp`(또는 상위 `signal.timestamp`). `accuracy is not None and 0 <= accuracy <= max_accuracy_meters`일 때만 Tier 1 + Tier 3 편입; 그 외 유효 좌표는 Tier 3 편입.
  - **iOS `location-history.json`:** 루트 list 또는 dict 세그먼트 배열 처리. `visit.topCandidate.placeLocation`이 `"geo:..."` 직접 문자열이어도 파싱, `probability` 문자열(`"0.85"`) float 변환, `timelinePath[].durationMinutesOffsetFromStartTime` 문자열/숫자/음수 모두 처리.
  - **Legacy `Records.json`:** `locations[]`의 `latitudeE7`/`longitudeE7`, `timestamp`(ISO) 또는 `timestampMs`(str/int ms `/ 1000.0`), `accuracy`(m), `altitude`(m). `accuracy is not None and 0 <= accuracy <= max_accuracy_meters` → Tier 1 + Tier 3; 그 외 → Tier 3.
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
  - 유효 창: `effective_hp_window = min(300.0, max_gap_minutes * 60.0)`.
  - `hp_ts`에서 `bisect_left`로 `p_prev (t <= T_utc)`와 `p_next (t >= T_utc)` 탐색.
  - 정확 일치(`t == T_utc`) → 해당 포인트 즉시 반환(`gap_sec = 0.0`).
  - 양쪽 모두 존재하고 `T_utc - p_prev.t <= effective_hp_window` AND `p_next.t - T_utc <= effective_hp_window` AND `(p_next.t - p_prev.t) <= max_gap_minutes * 60.0` → 선형 보간 반환.
  - 한쪽만 `effective_hp_window` 이내일 때: `T_utc`가 유효 `visit` 구간(Tier 2) 내부가 **아니면** 최근접 Tier 1 포인트 스냅; `visit` 구간 내부라면 단측 스냅이 5분 전 외부 도로 좌표로 튀는 것을 막기 위해 **단측 거리 ≤ 60초일 때만 Tier 1 스냅, 60초 초과 시 Tier 2 체류 좌표 우선**으로 충돌 해소(GF-P0-3 반영!).
- **Tier 2 (`TIER2_VISIT`):**
  - `visit_starts`에서 `bisect_right(visit_starts, T_utc) - 1`부터 역방향으로 `visit_prefix_max_ends[idx] >= T_utc`인 동안 `start_ts <= T_utc <= end_ts` 후보 수집(비중첩 일반 $O(\log N)$, 최악 $O(N)$).
  - 다중 중첩 시 `(-probability, end_ts - start_ts, start_ts)` 오름차순으로 가장 신뢰도 높고 구체적인(짧은) 체류 구간 선택.
- **Tier 3 (`TIER3_PATH_INTERP`):**
  - `path_ts`에서 `p_prev (t <= T_utc)`와 `p_next (t >= T_utc)` 탐색.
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

### 6. `PythonRunner.lua` 크로스플랫폼 탐색 & 안전 IPC (GF-P0-4, GF-P1-3)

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
- 임시 디렉터리 안전 확보: `LrPathUtils.getStandardFilePath("temp")`에 `LrUUID.generateUUID()` 기반 파일 생성 시도 → Windows 비ASCII 사용자명 등으로 `io.open` 실패 시 `os.getenv("SystemRoot") .. "\\Temp"` ASCII 폴백 시도 → 모든 임시 파일(`in`, `out`, `err`, `probe`)은 `LrFunctionContext.callWithContext`의 `addCleanupHandler` + `pcall`로 예외 시에도 100% 삭제.
- `matcher_cli.py` 경로 탐색: `_PLUGIN.path/python/matcher_cli.py` 우선 → 없으면 `_PLUGIN.path/../python/matcher_cli.py`.

---

### 7. `GeotagDialog.lua` UI/UX, 트랜잭션 & 런타임 언어 전환 (GF-P0-5, GF-P1-3, GF-P1-4, GF-P1-5)

- **진입 가드:** `targetPhotos` 및 `allPhotos`가 모두 0장이면 로컬라이즈드 안내 후 즉시 종료.
- **대상 스코프 선택:** `allPhotos` 중 선택 사진이 1장뿐이거나(`#selected == 1 and #all > 1`) 부분 선택 시, 라디오 버튼으로 **"선택한 사진 N장"** vs **"현재 표시된 전체 사진 M장"** 명확 선택 + 선택 변경 시 촬영 시각 범위(최초~최종 벽시계 시각 및 동영상 제외 장수) 즉시 재계산.
- **동영상 및 `has_gps` 판정:**
  - `isVideo == true` 항목은 매칭 대상에서 사전 제외(`skippedVideoCount` 표시).
  - `has_gps`: `type(gps) == "table" and type(gps.latitude) == "number" and type(gps.longitude) == "number" and gps.latitude == gps.latitude and gps.longitude == gps.longitude`.
- **표준 38개 타임존 오프셋 목록:** `UTC-12:00` ~ `UTC+14:00` (30분/45분 오프셋 전부 포함: `-09:30`, `-03:30`, `+03:30`, `+04:30`, `+05:30`, `+05:45`, `+06:30`, `+08:45`, `+09:30`, `+10:30`, `+12:45`, `+13:00`, `+14:00`). 기본값은 저장된 `prefs.tzOffset` 또는 OS 현재 `LrDate.timeZone()` 근사값.
- **UI 수치 입력 검증:** `maxGapMinutes` (`1 ~ 1440`) 및 `maxAccuracyMeters` (`1 ~ 1000`)는 쉼표(`,`) 입력도 `.`으로 정규화해 `LocaleSafeJson.safeToNumber`로 파싱·검증.
- **스페인어 텍스트 팽창 & 런타임 즉시 언어 전환:**
  - 모든 폼 라벨에 `width = LrView.share("label_width")` 적용(고정 픽셀 폭 전면 금지).
  - 언어 드롭다운 변경 시 현재 입력 상태(`state`: 파일 경로, 타임존, 시계 오차, 간격, 정확도, 기존 GPS 보호, 스코프, 마지막 미리보기 결과)를 유지한 채 `LrDialogs.stopModalWithResult(contents, "reopen_locale")`로 모달을 즉시 재생성해 창 제목·그룹 박스 제목·`LrView.share("label_width")`까지 완벽 재계산.
- **비동기 실행, 잠금 및 Stale Preview 무효화:**
  - 1단계(Preview) / 2단계(Apply) 버튼 액션은 반드시 `LrTasks.startAsyncTask`로 래핑하고 `props.isBusy`로 실행 중 컨트롤 잠금.
  - 파라미터 변경 시 `previewFingerprint`를 비교해 불일치하면 캐시된 미리보기를 무효화(상태 안내 갱신). 2단계 Apply 클릭 시 캐시가 최신이면 그대로 적용, 무효화/미실행 상태면 최신 파라미터로 `matcher_cli.py`를 자동 실행 후 적용.
- **단독 트랜잭션 GPS 쓰기 (Undo 버그 방지):**
  - `LrProgressScope` 생성 후 `catalog:withWriteAccessDo(actionName, function(context) ... end, { timeout = 30 })` 내부에서 오직:
    - `photo:setRawMetadata("gps", { latitude = m.lat, longitude = m.lon })`
    - `if m.alt ~= nil then photo:setRawMetadata("gpsAltitude", m.alt) end`
  - 각 쓰기는 `pcall`로 개별 보호하고, `progressScope:isCanceled()` 감지 시 루프를 중단하며 이미 기록된 `appliedCount`와 취소 상태를 정확히 보고(부분 커밋 정책 명시).
  - `withWriteAccessDo` 반환값이 `"executed"`가 아니면(`"aborted"` 등) 타임아웃/락 실패 에러를 사용자에게 명확히 보고.

---

### 8. 6종 로케일 SSOT & 빌드/검증/패키징 (`locales/*.json`, `scripts/*`) (GF-P1-4, GF-P2-2)

- **Flat 키 규격:** `locales/{en,ko,es,ja,zh_cn,zh_tw}.json`은 Flat 키(`"Section/Key"`) JSON 객체.
  - `es.json`에 스페인(`Ajustes` / `Cronología`)과 중남미(`Configuración` / `Rutas`) 메뉴 용어 병기.
  - `Info.lua`에서 사용하는 `Plugin/*`, `Menu/*` 키에는 `{placeholder}` 금지.
- **`scripts/build_locales.py`:**
  - 6종 JSON 키 집합 100% 일치 + `{placeholder}` 집합 100% 일치 + 빈 문자열 0건 Fail-Closed 검증.
  - 생성: `TimelineGeotag.lrplugin/TranslatedStrings_{en,ko,es,ja,zh_cn,zh_tw}.txt` (UTF-8, `"`, `\`, `\n` 이스케이프) 및 `TimelineGeotag.lrplugin/i18n.lua` (`i18n.detectLrLocale()` 폴백 `"en"`, `i18n.t` 함수형 `string.gsub` `%` 안전 치환).
  - `--check` 플래그로 디스크 산출물과 바이트 1:1 멱등성 검증.
- **`scripts/verify_lua.py` (Fail-Closed exit 1):**
  1. 모든 `.lua` 파일 문자열/주석 인식 렉서로 괄호(`()`, `{}`, `[]`) 및 블록(`function`/`if`/`for`/`while`/`do` ↔ `end`, `repeat` ↔ `until`) 균형 검증.
  2. `LOC "$$$/TimelineGeotag/<key>=..."`의 모든 키가 `locales/en.json`에 실존하는지 검증.
  3. `GeotagDialog.lua`에서 폼 라벨 고정 픽셀 폭(`width = <숫자>`) 금지 및 `LrView.share("label_width")` 존재 확인.
  4. `LocaleSafeJson.lua` 외 파일에서 부동소수 `string.format("%...f")` 또는 무방어 `tonumber(` 직접 사용 차단(정수 `%d` 및 명시적 주석 허용 라인 제외).
  5. `GeotagDialog.lua`에서 `LrDate.timeToComponents` 금지 및 `withWriteAccessDo` 내부 비-GPS `setRawMetadata` 호출 금지 확인.
  6. 시스템에 `luac`가 있으면 `luac -p` 병행 실행.
- **`scripts/package_release.sh`:**
  - `Info.lua`에서 `VERSION` 추출(`1.0.0`) → `build_locales.py --check`, `unittest`, `verify_lua.py` 통과 확인 → 임시 스테이징에 `TimelineGeotag.lrplugin/` + `TimelineGeotag.lrplugin/python/matcher_cli.py` 통합(`__pycache__`, `*.pyc`, `.DS_Store`, `.egm` 제외) → `dist/TimelineGeotag-v1.0.0.zip` 생성 → `unzip -t` 무결성 검증.

---

## Detailed Implementation Plan — File Manifest & Batches

| Batch | File(s) | Owner / Model |
| :--- | :--- | :--- |
| Batch 1 (Parallel) | `locales/{en,ko,es,ja,zh_cn,zh_tw}.json`, `scripts/build_locales.py` | Worker A (`inherit`) |
| Batch 1 (Parallel) | `python/matcher_cli.py` | Worker B (`inherit`) |
| Batch 1 (Parallel) | `TimelineGeotag.lrplugin/LocaleSafeJson.lua`, `TimelineGeotag.lrplugin/PythonRunner.lua` | Worker C (`inherit`) |
| Batch 2 (Sequential after Batch 1) | `TimelineGeotag.lrplugin/Info.lua`, `PluginInit.lua`, `PluginInfoProvider.lua`, `GeotagDialog.lua` + run `build_locales.py` | Worker D (`inherit`) |
| Batch 3 (Parallel after Batch 2) | `scripts/verify_lua.py`, `scripts/package_release.sh`, `README.md` | Worker E (`inherit`) |
| Batch 3 (Parallel after Batch 2) | `tests/fixtures/{android_timeline.json,ios_location_history.json,legacy_records.json,sample_track.gpx}`, `tests/test_matcher.py`, `tests/test_locales_and_lua.py` | Worker F (`inherit`) |

### Do Not Touch Boundaries
- 전역 `~/dotfiles` 및 사용자 시스템 설정 수정 금지.
- 원격 저장소 `git push` 금지(로컬 선별 커밋만 최종 단계에서 수행).

### Verification Plan
1. `python3 scripts/build_locales.py && python3 scripts/build_locales.py --check`
2. `python3 -m unittest discover -s tests -v`
3. `python3 scripts/verify_lua.py`
4. `bash scripts/package_release.sh && unzip -t dist/TimelineGeotag-v1.0.0.zip && unzip -l dist/TimelineGeotag-v1.0.0.zip`
