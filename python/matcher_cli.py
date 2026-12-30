#!/usr/bin/env python3
"""Offline timeline geotagging matching engine for TimelineGeotag.lrplugin.

Supports:
- Android on-device Timeline.json (semanticSegments + rawSignals)
- iOS on-device location-history.json (root list or dict segments)
- Legacy Google Takeout Records.json (locations[] with E7 coordinates)
- Standard GPX 1.0/1.1 track files (.gpx, streaming via ElementTree.iterparse)

Standard library only (Python 3.9+). Zero network calls. Read-only engine.
"""

from __future__ import annotations

import argparse
import array
import bisect
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math
import os
import re
import sys
import tempfile
from typing import Any, Mapping, Optional, Sequence
import xml.etree.ElementTree as ET


SCHEMA_VERSION = 1
ENGINE_VERSION = "1.1.0"
BINARY_PROBE_TOKEN = "TIMELINE_GEOTAG_BIN_OK"
UNIX_EPOCH_OFFSET = 978307200  # 2001-01-01T00:00:00Z (Apple Cocoa epoch)
HIGH_PRECISION_WINDOW_SEC = 300.0
VISIT_HP_SNAP_OVERRIDE_SEC = 60.0
DEFAULT_MAX_GAP_MINUTES = 120.0
DEFAULT_MAX_ACCURACY_METERS = 65.0
MAX_SAMPLES = 5

_UNIX_EPOCH_DT = datetime(1970, 1, 1, tzinfo=timezone.utc)

_TZ_OFFSET_RE = re.compile(r"^([+-])(\d{2}):?(\d{2})$")
_DRIFT_MMSS_RE = re.compile(r"^([+-])?(\d{1,4}):(\d{2})$")
_DRIFT_HHMMSS_RE = re.compile(r"^([+-])?(\d{1,2}):(\d{2}):(\d{2})$")
_ISO_TS_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|z|[+-]\d{2}:?\d{2})?$"
)
_GEO_URI_RE = re.compile(
    r"^geo:\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
    r"(?:\s*,\s*[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)?"
    r"(?:\s*;.*)?$",
    re.IGNORECASE,
)
_PLAIN_LATLNG_RE = re.compile(
    r"^([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*°?\s*,\s*"
    r"([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*°?$"
)

_NON_LOCATION_SEGMENT_KEYS = frozenset(
    {
        "timelineMemory",
        "parking",
        "wifiScan",
        "activityRecord",
        "deviceActive",
        "note",
    }
)

_MATCHED_TIERS = frozenset(
    {
        "TIER1_HIGH_PRECISION",
        "TIER2_VISIT",
        "TIER3_PATH_INTERP",
    }
)

_LOW_QUALITY_SIGNAL_SOURCES = frozenset({"CELL", "CELL_TOWER", "CELLULAR"})


class MatcherError(Exception):
    """Structured domain error mapped directly to IPC error JSON."""

    def __init__(self, error_code: str, error_message: str) -> None:
        super().__init__(error_message)
        self.error_code = error_code
        self.error_message = error_message


@dataclass(frozen=True)
class VisitInterval:
    """A stay/visit interval from Android/iOS semantic timeline segments."""

    start_ts: float
    end_ts: float
    lat: float
    lon: float
    probability: float = 0.0


@dataclass(frozen=True)
class TimelineStats:
    """Summary counts captured while indexing a timeline file."""

    high_precision_points: int
    visits: int
    path_points: int
    skipped_segments: int
    ignored_non_location: int


@dataclass
class TimelineIndex:
    """Memory-compact indexed representation of a timeline file."""

    format_detected: str
    hp_ts: array.array
    hp_lat: array.array
    hp_lon: array.array
    hp_alt: array.array
    path_ts: array.array
    path_lat: array.array
    path_lon: array.array
    path_alt: array.array
    visits: list[VisitInterval]
    visit_starts: list[float]
    visit_prefix_max_ends: list[float]
    stats: TimelineStats

    @property
    def is_empty(self) -> bool:
        return (
            len(self.hp_ts) == 0
            and len(self.path_ts) == 0
            and len(self.visits) == 0
        )


@dataclass(frozen=True)
class MatchResult:
    """Per-photo matching result."""

    id: str
    tier: str
    reason: Optional[str]
    lat: Optional[float]
    lon: Optional[float]
    alt: Optional[float]
    utc_iso: Optional[str]
    gap_sec: Optional[float]


def _parse_finite_float(value: Any) -> Optional[float]:
    """Parse a finite float from int/float/str, rejecting bool/NaN/Inf."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        fval = float(value)
    elif isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            fval = float(s)
        except ValueError:
            return None
    else:
        return None
    return fval if math.isfinite(fval) else None


def parse_tz_offset(tz_str: str) -> int:
    """Parse timezone offset string into signed integer seconds.

    Accepts 'Z', 'UTC', optional 'UTC' prefix, and '[+-]HH:MM' / '[+-]HHMM'.
    Enforces minutes in {0, 15, 30, 45} and range [-43200, 50400] (UTC-12:00..UTC+14:00).
    """
    if not isinstance(tz_str, str):
        raise ValueError(f"Timezone offset must be a string, got {type(tz_str).__name__}")
    s = tz_str.strip()
    if not s:
        raise ValueError("Timezone offset cannot be empty")
    upper = s.upper()
    if upper in ("Z", "UTC"):
        return 0
    if upper.startswith("UTC"):
        s = s[3:].strip()
    match = _TZ_OFFSET_RE.match(s)
    if not match:
        raise ValueError(f"Invalid timezone offset format: {tz_str!r}")
    sign = -1 if match.group(1) == "-" else 1
    hours = int(match.group(2))
    minutes = int(match.group(3))
    if minutes not in (0, 15, 30, 45):
        raise ValueError(f"Invalid timezone offset minutes (expected 00/15/30/45): {tz_str!r}")
    total_sec = sign * (hours * 3600 + minutes * 60)
    if total_sec < -43200 or total_sec > 50400:
        raise ValueError(
            f"Timezone offset out of range [-12:00, +14:00]: {tz_str!r}"
        )
    return total_sec


def parse_clock_drift(drift_str: str) -> int:
    """Parse camera clock drift string into signed integer seconds.

    Sign convention: T_actual = T_camera + clock_drift_sec.
    Accepts '', '0', '[+-]?MM:SS' (SS < 60), '[+-]?HH:MM:SS' (MM < 60, SS < 60).
    Extracts leading sign before numeric parsing to protect '-00:30' -> -30.
    Enforces range [-86400, 86400] (+/-24:00:00).
    """
    if not isinstance(drift_str, str):
        raise ValueError(f"Clock drift must be a string, got {type(drift_str).__name__}")
    s = drift_str.strip()
    if s in ("", "0", "+0", "-0"):
        return 0

    sign = -1 if s.startswith("-") else 1

    match_hm = _DRIFT_HHMMSS_RE.match(s)
    if match_hm:
        hours = int(match_hm.group(2))
        minutes = int(match_hm.group(3))
        seconds = int(match_hm.group(4))
        if minutes >= 60 or seconds >= 60:
            raise ValueError(f"Clock drift minutes/seconds must be < 60: {drift_str!r}")
        total_sec = sign * (hours * 3600 + minutes * 60 + seconds)
    else:
        match_ms = _DRIFT_MMSS_RE.match(s)
        if not match_ms:
            raise ValueError(f"Invalid clock drift format: {drift_str!r}")
        minutes = int(match_ms.group(2))
        seconds = int(match_ms.group(3))
        if seconds >= 60:
            raise ValueError(f"Clock drift seconds must be < 60: {drift_str!r}")
        total_sec = sign * (minutes * 60 + seconds)

    if total_sec < -86400 or total_sec > 86400:
        raise ValueError(f"Clock drift out of range [-24:00:00, +24:00:00]: {drift_str!r}")
    return 0 if total_sec == 0 else total_sec


def cocoa_to_utc(
    capture_time_cocoa: float,
    tz_offset_sec: int,
    clock_drift_sec: int,
) -> float:
    """Convert Lightroom wall-clock Cocoa seconds to UTC Unix epoch seconds."""
    cocoa_val = _parse_finite_float(capture_time_cocoa)
    if cocoa_val is None:
        raise ValueError(f"capture_time_cocoa must be a finite number: {capture_time_cocoa!r}")
    return (cocoa_val + UNIX_EPOCH_OFFSET) - float(tz_offset_sec) + float(clock_drift_sec)


def format_utc_iso(ts: float) -> str:
    """Format Unix UTC timestamp to ISO-8601 Z string without OS timezone dependency."""
    rounded = round(ts)
    if abs(ts - rounded) < 1e-6:
        dt = _UNIX_EPOCH_DT + timedelta(seconds=int(rounded))
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    dt = _UNIX_EPOCH_DT + timedelta(seconds=ts)
    if dt.microsecond == 0:
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    frac = f"{dt.microsecond:06d}".rstrip("0")
    return f"{dt.strftime('%Y-%m-%dT%H:%M:%S')}.{frac}Z"


def parse_iso_timestamp(value: str) -> float:
    """Python 3.9/3.10-safe ISO-8601 timestamp parser returning UTC Unix seconds.

    Handles trailing 'Z'/'z', variable-length fractional seconds (1..9+ digits),
    '[+-]HH:MM' and '[+-]HHMM' offsets, and naive timestamps (treated as UTC).
    """
    if not isinstance(value, str):
        raise ValueError(f"ISO timestamp must be a string, got {type(value).__name__}")
    s = value.strip()
    match = _ISO_TS_RE.match(s)
    if not match:
        raise ValueError(f"Invalid ISO-8601 timestamp: {value!r}")

    year = int(match.group(1))
    month = int(match.group(2))
    day = int(match.group(3))
    hour = int(match.group(4))
    minute = int(match.group(5))
    second = int(match.group(6))
    frac_str = match.group(7)
    tz_part = match.group(8)

    microsecond = int((frac_str + "000000")[:6]) if frac_str else 0

    if not tz_part or tz_part in ("Z", "z"):
        tzinfo = timezone.utc
    else:
        sign = -1 if tz_part[0] == "-" else 1
        digits = tz_part[1:].replace(":", "")
        tz_hours = int(digits[:2])
        tz_minutes = int(digits[2:4])
        if tz_hours > 23 or tz_minutes > 59:
            raise ValueError(f"Invalid timezone offset in timestamp: {value!r}")
        tzinfo = timezone(timedelta(seconds=sign * (tz_hours * 3600 + tz_minutes * 60)))

    dt = datetime(year, month, day, hour, minute, second, microsecond, tzinfo=tzinfo)
    return (dt - _UNIX_EPOCH_DT).total_seconds()


def _validate_latlng(lat: Optional[float], lon: Optional[float]) -> Optional[tuple[float, float]]:
    if lat is None or lon is None:
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return (lat, lon)


def parse_latlng(value: Any, _depth: int = 0) -> Optional[tuple[float, float]]:
    """Parse coordinates from Android/iOS/Legacy string or dict representations."""
    if value is None or _depth > 3:
        return None

    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        geo_match = _GEO_URI_RE.match(s)
        if geo_match:
            return _validate_latlng(
                _parse_finite_float(geo_match.group(1)),
                _parse_finite_float(geo_match.group(2)),
            )
        plain_match = _PLAIN_LATLNG_RE.match(s)
        if plain_match:
            return _validate_latlng(
                _parse_finite_float(plain_match.group(1)),
                _parse_finite_float(plain_match.group(2)),
            )
        return None

    if isinstance(value, Mapping):
        for key in ("latLng", "LatLng"):
            if key in value and value[key] is not None:
                parsed = parse_latlng(value[key], _depth + 1)
                if parsed is not None:
                    return parsed

        if "latitude" in value and "longitude" in value:
            parsed = _validate_latlng(
                _parse_finite_float(value["latitude"]),
                _parse_finite_float(value["longitude"]),
            )
            if parsed is not None:
                return parsed

        if "latitudeE7" in value and "longitudeE7" in value:
            lat_e7 = _parse_finite_float(value["latitudeE7"])
            lon_e7 = _parse_finite_float(value["longitudeE7"])
            if lat_e7 is not None and lon_e7 is not None:
                parsed = _validate_latlng(lat_e7 / 1e7, lon_e7 / 1e7)
                if parsed is not None:
                    return parsed

        if "lat" in value and "lon" in value:
            parsed = _validate_latlng(
                _parse_finite_float(value["lat"]),
                _parse_finite_float(value["lon"]),
            )
            if parsed is not None:
                return parsed

        if "lat" in value and "lng" in value:
            parsed = _validate_latlng(
                _parse_finite_float(value["lat"]),
                _parse_finite_float(value["lng"]),
            )
            if parsed is not None:
                return parsed

    return None


def interpolate_lon(lon1: float, lon2: float, ratio: float) -> float:
    """Interpolate longitude along the shortest arc across the +/-180 deg dateline."""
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


def _extract_altitude(obj: Mapping[str, Any]) -> float:
    for key in ("altitudeMeters", "altitude"):
        if key in obj and obj[key] is not None:
            val = _parse_finite_float(obj[key])
            if val is not None:
                return val
    return math.nan


def _extract_accuracy(obj: Mapping[str, Any]) -> Optional[float]:
    if "accuracyMeters" in obj and obj["accuracyMeters"] is not None:
        val = _parse_finite_float(obj["accuracyMeters"])
        if val is not None:
            return val
    if "accuracyMm" in obj and obj["accuracyMm"] is not None:
        val = _parse_finite_float(obj["accuracyMm"])
        if val is not None:
            return val / 1000.0
    if "accuracy" in obj and obj["accuracy"] is not None:
        val = _parse_finite_float(obj["accuracy"])
        if val is not None:
            return val
    return None


def _extract_signal_source(
    obj: Mapping[str, Any],
    fallback_obj: Optional[Mapping[str, Any]] = None,
) -> str:
    """Extract normalized uppercase signal source from obj or optional fallback_obj."""
    for candidate in (obj, fallback_obj) if fallback_obj is not None else (obj,):
        raw = candidate.get("source")
        if isinstance(raw, str):
            normalized = raw.strip().upper()
            if normalized:
                return normalized
    return ""


def _parse_optional_iso(value: Any) -> Optional[float]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return parse_iso_timestamp(value)
    except ValueError:
        return None


def _parse_record_timestamp(obj: Mapping[str, Any], fallback_obj: Optional[Mapping[str, Any]] = None) -> Optional[float]:
    for source in (obj, fallback_obj) if fallback_obj is not None else (obj,):
        ts_iso = source.get("timestamp")
        if isinstance(ts_iso, str) and ts_iso.strip():
            parsed = _parse_optional_iso(ts_iso)
            if parsed is not None:
                return parsed
        ts_ms = source.get("timestampMs")
        if ts_ms is not None:
            ms_val = _parse_finite_float(ts_ms)
            if ms_val is not None:
                return ms_val / 1000.0
    return None


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _sniff_is_gpx(timeline_path: str) -> bool:
    if os.path.splitext(timeline_path)[1].lower() == ".gpx":
        return True
    with open(timeline_path, "rb") as f:
        head = f.read(4096)
    text = head.decode("utf-8-sig", errors="ignore").lstrip()
    return text.startswith("<")


def _build_point_arrays(
    raw_points: list[tuple[float, float, float, float, float]],
) -> tuple[array.array, array.array, array.array, array.array]:
    """Deterministically sort by (ts, accuracy_or_inf), deduplicate equal timestamps, and pack."""
    ts_arr = array.array("d")
    lat_arr = array.array("d")
    lon_arr = array.array("d")
    alt_arr = array.array("d")

    if not raw_points:
        return ts_arr, lat_arr, lon_arr, alt_arr

    # Timsort is stable: (ts, accuracy_or_inf) keeps the highest-accuracy (then earliest) entry.
    raw_points.sort(key=lambda p: (p[0], p[1]))

    last_ts: Optional[float] = None
    for ts, _acc, lat, lon, alt in raw_points:
        if last_ts is not None and ts == last_ts:
            continue
        ts_arr.append(ts)
        lat_arr.append(lat)
        lon_arr.append(lon)
        alt_arr.append(alt)
        last_ts = ts

    return ts_arr, lat_arr, lon_arr, alt_arr


def _build_timeline_index(
    format_detected: str,
    hp_raw: list[tuple[float, float, float, float, float]],
    path_raw: list[tuple[float, float, float, float, float]],
    visits: list[VisitInterval],
    skipped_segments: int,
    ignored_non_location: int,
) -> TimelineIndex:
    hp_ts, hp_lat, hp_lon, hp_alt = _build_point_arrays(hp_raw)
    hp_raw.clear()
    path_ts, path_lat, path_lon, path_alt = _build_point_arrays(path_raw)
    path_raw.clear()

    visits.sort(key=lambda v: (v.start_ts, v.end_ts))
    visit_starts: list[float] = []
    visit_prefix_max_ends: list[float] = []
    running_max = -math.inf
    for v in visits:
        visit_starts.append(v.start_ts)
        if v.end_ts > running_max:
            running_max = v.end_ts
        visit_prefix_max_ends.append(running_max)

    stats = TimelineStats(
        high_precision_points=len(hp_ts),
        visits=len(visits),
        path_points=len(path_ts),
        skipped_segments=skipped_segments,
        ignored_non_location=ignored_non_location,
    )
    return TimelineIndex(
        format_detected=format_detected,
        hp_ts=hp_ts,
        hp_lat=hp_lat,
        hp_lon=hp_lon,
        hp_alt=hp_alt,
        path_ts=path_ts,
        path_lat=path_lat,
        path_lon=path_lon,
        path_alt=path_alt,
        visits=visits,
        visit_starts=visit_starts,
        visit_prefix_max_ends=visit_prefix_max_ends,
        stats=stats,
    )


def _parse_gpx(timeline_path: str) -> TimelineIndex:
    hp_raw: list[tuple[float, float, float, float, float]] = []
    path_raw: list[tuple[float, float, float, float, float]] = []
    skipped_segments = 0

    try:
        with open(timeline_path, "rb") as f:
            root: Optional[ET.Element] = None
            for event, elem in ET.iterparse(f, events=("start", "end")):
                if event == "start":
                    if root is None:
                        root = elem
                        if _local_tag(root.tag).lower() != "gpx":
                            raise MatcherError(
                                "UNSUPPORTED_FORMAT",
                                f"XML root element is <{_local_tag(root.tag)}>, expected <gpx>.",
                            )
                    continue

                local = _local_tag(elem.tag).lower()
                if local == "trkpt":
                    lat = _parse_finite_float(elem.attrib.get("lat"))
                    lon = _parse_finite_float(elem.attrib.get("lon"))
                    coords = _validate_latlng(lat, lon)

                    ts: Optional[float] = None
                    alt = math.nan
                    for child in elem:
                        child_tag = _local_tag(child.tag).lower()
                        if child_tag == "time" and child.text:
                            ts = _parse_optional_iso(child.text)
                        elif child_tag == "ele" and child.text:
                            ele_val = _parse_finite_float(child.text)
                            if ele_val is not None:
                                alt = ele_val

                    if coords is not None and ts is not None:
                        pt = (ts, math.inf, coords[0], coords[1], alt)
                        hp_raw.append(pt)
                        path_raw.append(pt)
                    else:
                        skipped_segments += 1

                    elem.clear()
                elif local == "trkseg":
                    elem.clear()
                    if root is not None:
                        root.clear()
                elif local in ("rtept", "wpt"):
                    elem.clear()
    except MatcherError:
        raise
    except ET.ParseError as exc:
        raise MatcherError("PARSE_ERROR", f"Failed to parse GPX XML: {exc}") from exc
    except OSError as exc:
        raise MatcherError("PARSE_ERROR", f"Failed to read GPX file: {exc}") from exc

    return _build_timeline_index(
        format_detected="gpx",
        hp_raw=hp_raw,
        path_raw=path_raw,
        visits=[],
        skipped_segments=skipped_segments,
        ignored_non_location=0,
    )


def _parse_semantic_segments(
    segments: Sequence[Any],
    path_raw: list[tuple[float, float, float, float, float]],
    visits: list[VisitInterval],
) -> tuple[int, int]:
    """Parse Android/iOS semantic segments. Returns (skipped_segments, ignored_non_location)."""
    skipped = 0
    ignored = 0

    for seg in segments:
        if not isinstance(seg, Mapping):
            skipped += 1
            continue

        has_visit = "visit" in seg and seg["visit"] is not None
        has_path = "timelinePath" in seg and seg["timelinePath"] is not None
        has_activity = "activity" in seg and seg["activity"] is not None
        has_legacy_visit = "placeVisit" in seg and seg["placeVisit"] is not None
        has_legacy_activity = "activitySegment" in seg and seg["activitySegment"] is not None

        if not (has_visit or has_path or has_activity or has_legacy_visit or has_legacy_activity):
            if any(k in seg for k in _NON_LOCATION_SEGMENT_KEYS):
                ignored += 1
            else:
                skipped += 1
            continue

        seg_start_ts = _parse_optional_iso(seg.get("startTime"))
        seg_end_ts = _parse_optional_iso(seg.get("endTime"))
        if seg_start_ts is not None and seg_end_ts is not None and seg_start_ts > seg_end_ts:
            skipped += 1
            continue

        if has_visit:
            visit_obj = seg["visit"]
            if not isinstance(visit_obj, Mapping) or seg_start_ts is None or seg_end_ts is None:
                skipped += 1
            else:
                top_cand = visit_obj.get("topCandidate")
                coords = None
                prob: Optional[float] = None
                if isinstance(top_cand, Mapping):
                    coords = parse_latlng(top_cand.get("placeLocation"))
                    prob = _parse_finite_float(top_cand.get("probability"))
                if coords is None:
                    coords = parse_latlng(visit_obj.get("placeLocation"))
                if prob is None:
                    prob = _parse_finite_float(visit_obj.get("probability"))
                if coords is None:
                    skipped += 1
                else:
                    visits.append(
                        VisitInterval(
                            start_ts=seg_start_ts,
                            end_ts=seg_end_ts,
                            lat=coords[0],
                            lon=coords[1],
                            probability=prob if prob is not None else 0.0,
                        )
                    )

        if has_path:
            path_items = seg["timelinePath"]
            if not isinstance(path_items, list):
                skipped += 1
            else:
                for pt in path_items:
                    if not isinstance(pt, Mapping):
                        skipped += 1
                        continue
                    coords = parse_latlng(pt.get("point"))
                    if coords is None and "latLng" in pt:
                        coords = parse_latlng(pt.get("latLng"))
                    if coords is None:
                        skipped += 1
                        continue

                    ts = _parse_optional_iso(pt.get("time"))
                    if ts is None and "durationMinutesOffsetFromStartTime" in pt:
                        offset_min = _parse_finite_float(pt.get("durationMinutesOffsetFromStartTime"))
                        if offset_min is not None and seg_start_ts is not None:
                            ts = seg_start_ts + offset_min * 60.0

                    if ts is None:
                        skipped += 1
                        continue

                    alt = _extract_altitude(pt)
                    path_raw.append((ts, math.inf, coords[0], coords[1], alt))

        if has_activity:
            act_obj = seg["activity"]
            if not isinstance(act_obj, Mapping):
                skipped += 1
            else:
                start_coords = parse_latlng(act_obj.get("start"))
                if start_coords is None and "startLocation" in act_obj:
                    start_coords = parse_latlng(act_obj.get("startLocation"))
                end_coords = parse_latlng(act_obj.get("end"))
                if end_coords is None and "endLocation" in act_obj:
                    end_coords = parse_latlng(act_obj.get("endLocation"))

                added_any = False
                if start_coords is not None and seg_start_ts is not None:
                    path_raw.append((seg_start_ts, math.inf, start_coords[0], start_coords[1], math.nan))
                    added_any = True
                if end_coords is not None and seg_end_ts is not None:
                    path_raw.append((seg_end_ts, math.inf, end_coords[0], end_coords[1], math.nan))
                    added_any = True
                if not added_any:
                    skipped += 1

        if has_legacy_visit:
            pv = seg["placeVisit"]
            if not isinstance(pv, Mapping):
                skipped += 1
            else:
                dur = pv.get("duration") if isinstance(pv.get("duration"), Mapping) else {}
                v_start = _parse_optional_iso(dur.get("startTimestamp"))
                if v_start is None:
                    v_start = _parse_optional_iso(dur.get("startTimestampMs"))
                v_end = _parse_optional_iso(dur.get("endTimestamp"))
                if v_end is None:
                    v_end = _parse_optional_iso(dur.get("endTimestampMs"))
                if v_start is None and dur.get("startTimestampMs") is not None:
                    ms = _parse_finite_float(dur.get("startTimestampMs"))
                    v_start = ms / 1000.0 if ms is not None else None
                if v_end is None and dur.get("endTimestampMs") is not None:
                    ms = _parse_finite_float(dur.get("endTimestampMs"))
                    v_end = ms / 1000.0 if ms is not None else None
                coords = parse_latlng(pv.get("location"))
                if coords is None or v_start is None or v_end is None or v_start > v_end:
                    skipped += 1
                else:
                    prob = _parse_finite_float(pv.get("locationConfidence"))
                    if prob is not None and prob > 1.0:
                        prob = prob / 100.0
                    visits.append(
                        VisitInterval(
                            start_ts=v_start,
                            end_ts=v_end,
                            lat=coords[0],
                            lon=coords[1],
                            probability=prob if prob is not None else 0.0,
                        )
                    )

        if has_legacy_activity:
            act_seg = seg["activitySegment"]
            if not isinstance(act_seg, Mapping):
                skipped += 1
            else:
                dur = act_seg.get("duration") if isinstance(act_seg.get("duration"), Mapping) else {}
                a_start = _parse_optional_iso(dur.get("startTimestamp"))
                a_end = _parse_optional_iso(dur.get("endTimestamp"))
                if a_start is None and dur.get("startTimestampMs") is not None:
                    ms = _parse_finite_float(dur.get("startTimestampMs"))
                    a_start = ms / 1000.0 if ms is not None else None
                if a_end is None and dur.get("endTimestampMs") is not None:
                    ms = _parse_finite_float(dur.get("endTimestampMs"))
                    a_end = ms / 1000.0 if ms is not None else None
                if a_start is not None and a_end is not None and a_start > a_end:
                    skipped += 1
                else:
                    start_coords = parse_latlng(act_seg.get("startLocation"))
                    end_coords = parse_latlng(act_seg.get("endLocation"))
                    added_any = False
                    if start_coords is not None and a_start is not None:
                        path_raw.append((a_start, math.inf, start_coords[0], start_coords[1], math.nan))
                        added_any = True
                    if end_coords is not None and a_end is not None:
                        path_raw.append((a_end, math.inf, end_coords[0], end_coords[1], math.nan))
                        added_any = True
                    if not added_any:
                        skipped += 1

    return skipped, ignored


def _parse_raw_signals(
    raw_signals: Sequence[Any],
    max_accuracy_meters: float,
    hp_raw: list[tuple[float, float, float, float, float]],
    path_raw: list[tuple[float, float, float, float, float]],
) -> tuple[int, int]:
    """Parse Android rawSignals[]. Returns (skipped_segments, ignored_non_location)."""
    skipped = 0
    ignored = 0

    for sig in raw_signals:
        if not isinstance(sig, Mapping):
            skipped += 1
            continue
        if "position" not in sig or sig["position"] is None:
            ignored += 1
            continue
        pos = sig["position"]
        if not isinstance(pos, Mapping):
            skipped += 1
            continue

        coords = parse_latlng(pos)
        ts = _parse_record_timestamp(pos, fallback_obj=sig)
        if coords is None or ts is None:
            skipped += 1
            continue

        acc = _extract_accuracy(pos)
        alt = _extract_altitude(pos)
        is_low_quality_source = (
            _extract_signal_source(pos, sig) in _LOW_QUALITY_SIGNAL_SOURCES
        )
        acc_sort = (
            math.inf
            if is_low_quality_source
            else (acc if (acc is not None and acc >= 0.0) else math.inf)
        )

        pt = (ts, acc_sort, coords[0], coords[1], alt)
        path_raw.append(pt)
        if not is_low_quality_source and acc is not None and 0.0 <= acc <= max_accuracy_meters:
            hp_raw.append((ts, acc, coords[0], coords[1], alt))

    return skipped, ignored


def _parse_legacy_records(
    locations: Sequence[Any],
    max_accuracy_meters: float,
    hp_raw: list[tuple[float, float, float, float, float]],
    path_raw: list[tuple[float, float, float, float, float]],
) -> int:
    """Parse legacy Google Takeout Records.json locations[]. Returns skipped_segments."""
    skipped = 0

    for loc in locations:
        if not isinstance(loc, Mapping):
            skipped += 1
            continue

        coords = parse_latlng(loc)
        ts = _parse_record_timestamp(loc)
        if coords is None or ts is None:
            skipped += 1
            continue

        acc = _extract_accuracy(loc)
        alt = _extract_altitude(loc)
        is_low_quality_source = (
            _extract_signal_source(loc) in _LOW_QUALITY_SIGNAL_SOURCES
        )
        acc_sort = (
            math.inf
            if is_low_quality_source
            else (acc if (acc is not None and acc >= 0.0) else math.inf)
        )

        pt = (ts, acc_sort, coords[0], coords[1], alt)
        path_raw.append(pt)
        if not is_low_quality_source and acc is not None and 0.0 <= acc <= max_accuracy_meters:
            hp_raw.append((ts, acc, coords[0], coords[1], alt))

    return skipped


def detect_and_parse(
    timeline_path: str,
    max_accuracy_meters: float = DEFAULT_MAX_ACCURACY_METERS,
) -> TimelineIndex:
    """Auto-detect timeline format (GPX / Android / iOS / Legacy) and build TimelineIndex."""
    if not isinstance(timeline_path, str) or not timeline_path.strip():
        raise MatcherError("INVALID_INPUT", "timeline_path must be a non-empty string.")
    if not os.path.isfile(timeline_path):
        raise MatcherError("FILE_NOT_FOUND", f"Timeline file not found: {timeline_path}")

    if _sniff_is_gpx(timeline_path):
        return _parse_gpx(timeline_path)

    try:
        with open(timeline_path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except UnicodeDecodeError as exc:
        raise MatcherError("PARSE_ERROR", f"Timeline file is not valid UTF-8: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise MatcherError("PARSE_ERROR", f"Invalid JSON in timeline file: {exc}") from exc
    except OSError as exc:
        raise MatcherError("PARSE_ERROR", f"Failed to read timeline file: {exc}") from exc

    hp_raw: list[tuple[float, float, float, float, float]] = []
    path_raw: list[tuple[float, float, float, float, float]] = []
    visits: list[VisitInterval] = []
    skipped_segments = 0
    ignored_non_location = 0

    try:
        if isinstance(data, list):
            format_detected = "ios_location_history"
            s_skip, s_ign = _parse_semantic_segments(data, path_raw, visits)
            skipped_segments += s_skip
            ignored_non_location += s_ign
        elif isinstance(data, dict):
            if isinstance(data.get("locations"), list):
                format_detected = "legacy_records"
                skipped_segments += _parse_legacy_records(
                    data["locations"], max_accuracy_meters, hp_raw, path_raw
                )
            elif "semanticSegments" in data or "rawSignals" in data:
                format_detected = "android_timeline"
                sem_segs = data.get("semanticSegments")
                if sem_segs is not None:
                    if not isinstance(sem_segs, list):
                        raise MatcherError(
                            "PARSE_ERROR",
                            "Expected 'semanticSegments' to be a JSON array.",
                        )
                    s_skip, s_ign = _parse_semantic_segments(sem_segs, path_raw, visits)
                    skipped_segments += s_skip
                    ignored_non_location += s_ign
                raw_sigs = data.get("rawSignals")
                if raw_sigs is not None:
                    if not isinstance(raw_sigs, list):
                        raise MatcherError(
                            "PARSE_ERROR",
                            "Expected 'rawSignals' to be a JSON array.",
                        )
                    r_skip, r_ign = _parse_raw_signals(
                        raw_sigs, max_accuracy_meters, hp_raw, path_raw
                    )
                    skipped_segments += r_skip
                    ignored_non_location += r_ign
            elif isinstance(data.get("timelineObjects"), list) or isinstance(data.get("segments"), list):
                format_detected = "ios_location_history"
                segs = (
                    data["segments"]
                    if isinstance(data.get("segments"), list)
                    else data["timelineObjects"]
                )
                s_skip, s_ign = _parse_semantic_segments(segs, path_raw, visits)
                skipped_segments += s_skip
                ignored_non_location += s_ign
            else:
                raise MatcherError(
                    "UNSUPPORTED_FORMAT",
                    "Unrecognized JSON timeline structure (expected Android Timeline.json, "
                    "iOS location-history.json, or Legacy Records.json).",
                )
        else:
            raise MatcherError(
                "UNSUPPORTED_FORMAT",
                f"Unsupported JSON root type: {type(data).__name__}.",
            )
    finally:
        # Immediately release raw parsed JSON object tree before packing compact arrays.
        del data

    return _build_timeline_index(
        format_detected=format_detected,
        hp_raw=hp_raw,
        path_raw=path_raw,
        visits=visits,
        skipped_segments=skipped_segments,
        ignored_non_location=ignored_non_location,
    )


load_timeline = detect_and_parse


def _find_bracketing_indices(
    ts_arr: array.array,
    t_utc: float,
) -> tuple[Optional[int], Optional[int], bool]:
    """Return (prev_idx, next_idx, is_exact) for t_utc in strictly increasing ts_arr."""
    n = len(ts_arr)
    if n == 0:
        return None, None, False
    pos = bisect.bisect_left(ts_arr, t_utc)
    if pos < n and ts_arr[pos] == t_utc:
        return pos, pos, True
    prev_idx = pos - 1 if pos > 0 else None
    next_idx = pos if pos < n else None
    return prev_idx, next_idx, False


def _find_best_visit(index: TimelineIndex, t_utc: float) -> Optional[VisitInterval]:
    """Find best VisitInterval covering t_utc using prefix-max-end pruning."""
    idx = bisect.bisect_right(index.visit_starts, t_utc) - 1
    best: Optional[VisitInterval] = None
    best_key: Optional[tuple[float, float, float]] = None

    while idx >= 0 and index.visit_prefix_max_ends[idx] >= t_utc:
        v = index.visits[idx]
        if v.start_ts <= t_utc <= v.end_ts:
            key = (-v.probability, v.end_ts - v.start_ts, v.start_ts)
            if best_key is None or key < best_key:
                best = v
                best_key = key
        idx -= 1

    return best


def _interpolate_pair(
    ts_arr: array.array,
    lat_arr: array.array,
    lon_arr: array.array,
    alt_arr: array.array,
    i1: int,
    i2: int,
    t_utc: float,
) -> tuple[float, float, Optional[float], float]:
    """Linearly interpolate lat/lon/alt between indices i1 and i2 with dt<=0 guard."""
    t1 = ts_arr[i1]
    t2 = ts_arr[i2]
    dt = t2 - t1
    if dt <= 0.0:
        alt_val = None if math.isnan(alt_arr[i1]) else alt_arr[i1]
        return lat_arr[i1], lon_arr[i1], alt_val, 0.0

    ratio = (t_utc - t1) / dt
    lat = lat_arr[i1] + (lat_arr[i2] - lat_arr[i1]) * ratio
    lon = interpolate_lon(lon_arr[i1], lon_arr[i2], ratio)

    a1 = alt_arr[i1]
    a2 = alt_arr[i2]
    if not math.isnan(a1) and not math.isnan(a2):
        alt: Optional[float] = a1 + (a2 - a1) * ratio
    else:
        alt = None

    return lat, lon, alt, dt


def match_photo(
    index: TimelineIndex,
    photo: Mapping[str, Any],
    tz_offset_sec: int,
    clock_drift_sec: int,
    max_gap_minutes: float = DEFAULT_MAX_GAP_MINUTES,
    skip_existing_gps: bool = True,
    override_exif_tz: bool = False,
) -> MatchResult:
    """Match a single photo against TimelineIndex using the 3-tier hybrid algorithm."""
    photo_id = str(photo.get("id", ""))
    has_gps = bool(photo.get("has_gps", False))
    capture_cocoa = _parse_finite_float(photo.get("capture_time_cocoa"))

    exif_tz_raw = photo.get("exif_tz_offset_sec")
    exif_tz_val = _parse_finite_float(exif_tz_raw) if exif_tz_raw is not None else None
    effective_tz = (
        tz_offset_sec
        if (override_exif_tz or exif_tz_val is None)
        else int(round(exif_tz_val))
    )

    t_utc: Optional[float] = None
    utc_iso: Optional[str] = None
    if capture_cocoa is not None:
        t_utc = cocoa_to_utc(capture_cocoa, effective_tz, clock_drift_sec)
        utc_iso = format_utc_iso(t_utc)

    # Pre-check 1: Existing GPS protection
    if skip_existing_gps and has_gps:
        return MatchResult(
            id=photo_id,
            tier="SKIPPED_EXISTING_GPS",
            reason=None,
            lat=None,
            lon=None,
            alt=None,
            utc_iso=utc_iso,
            gap_sec=None,
        )

    # Pre-check 2: Missing capture timestamp
    if t_utc is None:
        return MatchResult(
            id=photo_id,
            tier="UNMATCHED",
            reason="NO_CAPTURE_TIME",
            lat=None,
            lon=None,
            alt=None,
            utc_iso=None,
            gap_sec=None,
        )

    # Pre-check 3: Empty timeline
    if index.is_empty:
        return MatchResult(
            id=photo_id,
            tier="UNMATCHED",
            reason="NO_TIMELINE_DATA",
            lat=None,
            lon=None,
            alt=None,
            utc_iso=utc_iso,
            gap_sec=None,
        )

    max_gap_sec = max_gap_minutes * 60.0
    effective_hp_window = min(HIGH_PRECISION_WINDOW_SEC, max_gap_sec)

    # Tier 1: High-precision GPS points
    hp_prev, hp_next, hp_exact = _find_bracketing_indices(index.hp_ts, t_utc)
    if hp_exact and hp_prev is not None:
        alt_val = None if math.isnan(index.hp_alt[hp_prev]) else index.hp_alt[hp_prev]
        return MatchResult(
            id=photo_id,
            tier="TIER1_HIGH_PRECISION",
            reason=None,
            lat=index.hp_lat[hp_prev],
            lon=index.hp_lon[hp_prev],
            alt=alt_val,
            utc_iso=utc_iso,
            gap_sec=0.0,
        )

    d_prev = (t_utc - index.hp_ts[hp_prev]) if hp_prev is not None else math.inf
    d_next = (index.hp_ts[hp_next] - t_utc) if hp_next is not None else math.inf
    prev_ok = d_prev <= effective_hp_window
    next_ok = d_next <= effective_hp_window

    visit_checked = False
    best_visit: Optional[VisitInterval] = None

    if prev_ok and next_ok and hp_prev is not None and hp_next is not None:
        total_span = index.hp_ts[hp_next] - index.hp_ts[hp_prev]
        if total_span <= max_gap_sec:
            lat, lon, alt, dt = _interpolate_pair(
                index.hp_ts, index.hp_lat, index.hp_lon, index.hp_alt, hp_prev, hp_next, t_utc
            )
            return MatchResult(
                id=photo_id,
                tier="TIER1_HIGH_PRECISION",
                reason=None,
                lat=lat,
                lon=lon,
                alt=alt,
                utc_iso=utc_iso,
                gap_sec=round(dt, 6),
            )
        # Rare case where max_gap_minutes < 10 and d_prev + d_next > max_gap_sec:
        # fall through to single-sided nearest snap with visit conflict guard.
        snap_idx = hp_prev if d_prev <= d_next else hp_next
        snap_dist = d_prev if d_prev <= d_next else d_next
        best_visit = _find_best_visit(index, t_utc)
        visit_checked = True
        if best_visit is None or snap_dist <= VISIT_HP_SNAP_OVERRIDE_SEC:
            alt_val = None if math.isnan(index.hp_alt[snap_idx]) else index.hp_alt[snap_idx]
            return MatchResult(
                id=photo_id,
                tier="TIER1_HIGH_PRECISION",
                reason=None,
                lat=index.hp_lat[snap_idx],
                lon=index.hp_lon[snap_idx],
                alt=alt_val,
                utc_iso=utc_iso,
                gap_sec=round(snap_dist, 6),
            )
        return MatchResult(
            id=photo_id,
            tier="TIER2_VISIT",
            reason=None,
            lat=best_visit.lat,
            lon=best_visit.lon,
            alt=None,
            utc_iso=utc_iso,
            gap_sec=0.0,
        )

    if prev_ok or next_ok:
        snap_idx = hp_prev if prev_ok and hp_prev is not None else hp_next
        snap_dist = d_prev if prev_ok else d_next
        assert snap_idx is not None
        best_visit = _find_best_visit(index, t_utc)
        visit_checked = True
        if best_visit is None or snap_dist <= VISIT_HP_SNAP_OVERRIDE_SEC:
            alt_val = None if math.isnan(index.hp_alt[snap_idx]) else index.hp_alt[snap_idx]
            return MatchResult(
                id=photo_id,
                tier="TIER1_HIGH_PRECISION",
                reason=None,
                lat=index.hp_lat[snap_idx],
                lon=index.hp_lon[snap_idx],
                alt=alt_val,
                utc_iso=utc_iso,
                gap_sec=round(snap_dist, 6),
            )
        return MatchResult(
            id=photo_id,
            tier="TIER2_VISIT",
            reason=None,
            lat=best_visit.lat,
            lon=best_visit.lon,
            alt=None,
            utc_iso=utc_iso,
            gap_sec=0.0,
        )

    # Tier 2: Semantic stay/visit interval
    if not visit_checked:
        best_visit = _find_best_visit(index, t_utc)
    if best_visit is not None:
        return MatchResult(
            id=photo_id,
            tier="TIER2_VISIT",
            reason=None,
            lat=best_visit.lat,
            lon=best_visit.lon,
            alt=None,
            utc_iso=utc_iso,
            gap_sec=0.0,
        )

    # Tier 3: Path linear interpolation (strictly no extrapolation)
    p_prev, p_next, p_exact = _find_bracketing_indices(index.path_ts, t_utc)
    if p_exact and p_prev is not None:
        alt_val = None if math.isnan(index.path_alt[p_prev]) else index.path_alt[p_prev]
        return MatchResult(
            id=photo_id,
            tier="TIER3_PATH_INTERP",
            reason=None,
            lat=index.path_lat[p_prev],
            lon=index.path_lon[p_prev],
            alt=alt_val,
            utc_iso=utc_iso,
            gap_sec=0.0,
        )

    if p_prev is None or p_next is None:
        return MatchResult(
            id=photo_id,
            tier="UNMATCHED",
            reason="OUT_OF_RANGE",
            lat=None,
            lon=None,
            alt=None,
            utc_iso=utc_iso,
            gap_sec=None,
        )

    path_dt = index.path_ts[p_next] - index.path_ts[p_prev]
    if path_dt <= max_gap_sec:
        lat, lon, alt, dt = _interpolate_pair(
            index.path_ts, index.path_lat, index.path_lon, index.path_alt, p_prev, p_next, t_utc
        )
        return MatchResult(
            id=photo_id,
            tier="TIER3_PATH_INTERP",
            reason=None,
            lat=lat,
            lon=lon,
            alt=alt,
            utc_iso=utc_iso,
            gap_sec=round(dt, 6),
        )

    return MatchResult(
        id=photo_id,
        tier="UNMATCHED",
        reason="GAP_EXCEEDED",
        lat=None,
        lon=None,
        alt=None,
        utc_iso=utc_iso,
        gap_sec=round(path_dt, 6),
    )


def _validate_and_extract_config(
    request: Mapping[str, Any],
) -> tuple[str, int, int, float, float, bool, bool, list[Mapping[str, Any]]]:
    if not isinstance(request, Mapping):
        raise MatcherError("INVALID_INPUT", "Request payload must be a JSON object.")

    schema_ver = request.get("schema_version", SCHEMA_VERSION)
    if isinstance(schema_ver, bool) or schema_ver != SCHEMA_VERSION:
        raise MatcherError(
            "INVALID_INPUT",
            f"Unsupported schema_version: {schema_ver!r} (expected {SCHEMA_VERSION}).",
        )

    timeline_path = request.get("timeline_path")
    if not isinstance(timeline_path, str) or not timeline_path.strip():
        raise MatcherError("INVALID_INPUT", "Request 'timeline_path' must be a non-empty string.")

    config = request.get("config")
    if config is None:
        config = {}
    if not isinstance(config, Mapping):
        raise MatcherError("INVALID_INPUT", "Request 'config' must be a JSON object.")

    tz_raw = config.get("tz_offset", "+00:00")
    try:
        tz_offset_sec = parse_tz_offset(tz_raw)
    except ValueError as exc:
        raise MatcherError("INVALID_TZ_OFFSET", str(exc)) from exc

    drift_raw = config.get("clock_drift", "")
    if drift_raw is None:
        drift_raw = ""
    try:
        clock_drift_sec = parse_clock_drift(drift_raw)
    except ValueError as exc:
        raise MatcherError("INVALID_CLOCK_DRIFT", str(exc)) from exc

    max_gap_raw = config.get("max_gap_minutes", DEFAULT_MAX_GAP_MINUTES)
    max_gap_minutes = _parse_finite_float(max_gap_raw)
    if max_gap_minutes is None or max_gap_minutes <= 0.0:
        raise MatcherError(
            "INVALID_INPUT",
            f"config.max_gap_minutes must be a positive finite number, got {max_gap_raw!r}.",
        )

    max_acc_raw = config.get("max_accuracy_meters", DEFAULT_MAX_ACCURACY_METERS)
    max_accuracy_meters = _parse_finite_float(max_acc_raw)
    if max_accuracy_meters is None or max_accuracy_meters < 0.0:
        raise MatcherError(
            "INVALID_INPUT",
            f"config.max_accuracy_meters must be a non-negative finite number, got {max_acc_raw!r}.",
        )

    skip_existing_gps = config.get("skip_existing_gps", True)
    if not isinstance(skip_existing_gps, bool):
        raise MatcherError("INVALID_INPUT", "config.skip_existing_gps must be a boolean.")

    override_exif_tz = config.get("override_exif_tz", False)
    if not isinstance(override_exif_tz, bool):
        raise MatcherError("INVALID_INPUT", "config.override_exif_tz must be a boolean.")

    dry_run = config.get("dry_run", False)
    if not isinstance(dry_run, bool):
        raise MatcherError("INVALID_INPUT", "config.dry_run must be a boolean.")

    photos = request.get("photos")
    if not isinstance(photos, list):
        raise MatcherError("INVALID_INPUT", "Request 'photos' must be a JSON array.")
    for i, photo in enumerate(photos):
        if not isinstance(photo, Mapping):
            raise MatcherError("INVALID_INPUT", f"photos[{i}] must be a JSON object.")

    return (
        timeline_path,
        tz_offset_sec,
        clock_drift_sec,
        max_gap_minutes,
        max_accuracy_meters,
        skip_existing_gps,
        override_exif_tz,
        photos,
    )


def process_request(request: Mapping[str, Any]) -> dict[str, Any]:
    """Process an IPC request dictionary and return the response dictionary."""
    (
        timeline_path,
        tz_offset_sec,
        clock_drift_sec,
        max_gap_minutes,
        max_accuracy_meters,
        skip_existing_gps,
        override_exif_tz,
        photos,
    ) = _validate_and_extract_config(request)

    index = detect_and_parse(timeline_path, max_accuracy_meters=max_accuracy_meters)

    results_dicts: list[dict[str, Any]] = []
    matched_samples: list[dict[str, Any]] = []
    other_samples: list[dict[str, Any]] = []

    tier1_count = 0
    tier2_count = 0
    tier3_count = 0
    skipped_gps_count = 0
    unmatched_count = 0

    for photo in photos:
        res = match_photo(
            index=index,
            photo=photo,
            tz_offset_sec=tz_offset_sec,
            clock_drift_sec=clock_drift_sec,
            max_gap_minutes=max_gap_minutes,
            skip_existing_gps=skip_existing_gps,
            override_exif_tz=override_exif_tz,
        )

        if res.tier == "TIER1_HIGH_PRECISION":
            tier1_count += 1
        elif res.tier == "TIER2_VISIT":
            tier2_count += 1
        elif res.tier == "TIER3_PATH_INTERP":
            tier3_count += 1
        elif res.tier == "SKIPPED_EXISTING_GPS":
            skipped_gps_count += 1
        else:
            unmatched_count += 1

        results_dicts.append(
            {
                "id": res.id,
                "tier": res.tier,
                "reason": res.reason,
                "lat": res.lat,
                "lon": res.lon,
                "alt": res.alt,
                "utc_iso": res.utc_iso,
                "gap_sec": res.gap_sec,
            }
        )

        filename = str(photo.get("filename", ""))
        if res.tier in _MATCHED_TIERS:
            if len(matched_samples) < MAX_SAMPLES:
                matched_samples.append(
                    {
                        "id": res.id,
                        "filename": filename,
                        "tier": res.tier,
                        "reason": res.reason,
                        "lat": res.lat,
                        "lon": res.lon,
                        "alt": res.alt,
                        "utc_iso": res.utc_iso,
                        "gap_sec": res.gap_sec,
                    }
                )
        elif len(other_samples) < MAX_SAMPLES:
            other_samples.append(
                {
                    "id": res.id,
                    "filename": filename,
                    "tier": res.tier,
                    "reason": res.reason,
                    "lat": res.lat,
                    "lon": res.lon,
                    "alt": res.alt,
                    "utc_iso": res.utc_iso,
                    "gap_sec": res.gap_sec,
                }
            )

    samples = matched_samples[:MAX_SAMPLES]
    if len(samples) < MAX_SAMPLES:
        samples.extend(other_samples[: MAX_SAMPLES - len(samples)])

    matched_total = tier1_count + tier2_count + tier3_count

    return {
        "schema_version": SCHEMA_VERSION,
        "status": "ok",
        "format_detected": index.format_detected,
        "timeline_stats": {
            "high_precision_points": index.stats.high_precision_points,
            "visits": index.stats.visits,
            "path_points": index.stats.path_points,
            "skipped_segments": index.stats.skipped_segments,
            "ignored_non_location": index.stats.ignored_non_location,
        },
        "summary": {
            "total": len(photos),
            "matched_total": matched_total,
            "tier1_high_precision": tier1_count,
            "tier2_visit": tier2_count,
            "tier3_path_interp": tier3_count,
            "skipped_existing_gps": skipped_gps_count,
            "unmatched": unmatched_count,
        },
        "samples": samples,
        "results": results_dicts,
    }


def build_error_response(error_code: str, error_message: str) -> dict[str, Any]:
    """Build IPC error payload compliant with schema v1."""
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "error",
        "error_code": error_code,
        "error_message": error_message,
    }


def write_json_atomic(output_path: str, payload: Mapping[str, Any]) -> None:
    """Atomically write JSON to output_path via same-directory temp file + os.replace."""
    out_abs = os.path.abspath(output_path)
    out_dir = os.path.dirname(out_abs)
    if out_dir and not os.path.exists(out_dir):
        os.makedirs(out_dir, exist_ok=True)

    tmp_path: Optional[str] = None
    try:
        fd, tmp_path = tempfile.mkstemp(
            prefix=".matcher_out_",
            suffix=".tmp",
            dir=out_dir or ".",
        )
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, out_abs)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="matcher_cli.py",
        description="Offline GPS timeline matcher for TimelineGeotag.lrplugin",
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="Print engine healthcheck token and version, then exit 0",
    )
    parser.add_argument(
        "--input",
        required=False,
        help="Path to UTF-8 IPC input JSON file",
    )
    parser.add_argument(
        "--output",
        required=False,
        help="Path to UTF-8 IPC output JSON file (written atomically)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point. Exit codes: 0=ok, 1=runtime/validation error, 2=CLI arg error."""
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")

    parser = _build_arg_parser()
    try:
        args = parser.parse_args(argv)
        if args.probe:
            sys.stdout.write(f"{BINARY_PROBE_TOKEN}\n{ENGINE_VERSION}\n")
            sys.stdout.flush()
            return 0
        if not args.input or not args.output:
            parser.error("--input and --output are required unless --probe is specified")
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return code

    input_path: str = args.input
    output_path: str = args.output

    try:
        if not os.path.isfile(input_path):
            raise MatcherError("FILE_NOT_FOUND", f"Input JSON file not found: {input_path}")
        try:
            with open(input_path, "r", encoding="utf-8-sig") as f:
                request = json.load(f)
        except UnicodeDecodeError as exc:
            raise MatcherError("INVALID_INPUT", f"Input JSON is not valid UTF-8: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise MatcherError("INVALID_INPUT", f"Invalid input JSON: {exc}") from exc
        except OSError as exc:
            raise MatcherError("INVALID_INPUT", f"Failed to read input JSON: {exc}") from exc

        response = process_request(request)
        write_json_atomic(output_path, response)
        return 0

    except MatcherError as exc:
        err_payload = build_error_response(exc.error_code, exc.error_message)
        try:
            write_json_atomic(output_path, err_payload)
        except OSError as write_exc:
            sys.stderr.write(f"[matcher_cli] Failed to write error output: {write_exc}\n")
        sys.stderr.write(f"[matcher_cli] {exc.error_code}: {exc.error_message}\n")
        return 1

    except Exception as exc:  # pragma: no cover - defensive catch-all for CLI safety
        err_payload = build_error_response("PARSE_ERROR", f"Unexpected error: {exc}")
        try:
            write_json_atomic(output_path, err_payload)
        except OSError as write_exc:
            sys.stderr.write(f"[matcher_cli] Failed to write error output: {write_exc}\n")
        sys.stderr.write(f"[matcher_cli] Unexpected error: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
