#!/usr/bin/env python3
"""Comprehensive stdlib unittest suite for python/matcher_cli.py."""

from __future__ import annotations

import gc
import json
import locale
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
PYTHON_DIR = REPO_ROOT / "python"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
MATCHER_SCRIPT = PYTHON_DIR / "matcher_cli.py"

if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

import matcher_cli as mc  # noqa: E402


def _utc_iso_to_cocoa(
    utc_iso: str,
    tz_offset_sec: int = 0,
    clock_drift_sec: int = 0,
) -> float:
    """Inverse of cocoa_to_utc: return camera wall-clock Cocoa seconds for desired UTC."""
    t_utc = mc.parse_iso_timestamp(utc_iso)
    return t_utc - mc.UNIX_EPOCH_OFFSET + tz_offset_sec - clock_drift_sec


class TestTimeAndOffsetMath(unittest.TestCase):
    """Cocoa Epoch (978307200), timezone offsets, and clock drift parsing & math."""

    def test_cocoa_epoch_constant_and_zero_origin(self) -> None:
        self.assertEqual(mc.UNIX_EPOCH_OFFSET, 978307200)
        self.assertEqual(mc.cocoa_to_utc(0.0, 0, 0), 978307200.0)
        self.assertEqual(mc.format_utc_iso(mc.cocoa_to_utc(0.0, 0, 0)), "2001-01-01T00:00:00Z")

    def test_parse_tz_offset_valid_cases(self) -> None:
        cases = {
            "+09:00": 32400,
            "-05:00": -18000,
            "+01:00": 3600,
            "+05:30": 19800,
            "+12:45": 45900,
            "-00:30": -1800,  # Negative zero-hour boundary must preserve minus sign
            "+00:00": 0,
            "-00:00": 0,
            "-12:00": -43200,
            "+14:00": 50400,
            "Z": 0,
            "UTC": 0,
            "UTC+09:00": 32400,
            "UTC-05:00": -18000,
            "+0900": 32400,
            "-0330": -12600,
        }
        for raw, expected in cases.items():
            with self.subTest(tz=raw):
                self.assertEqual(mc.parse_tz_offset(raw), expected)

    def test_parse_tz_offset_rejects_invalid_and_out_of_range(self) -> None:
        invalid = [
            "",
            "   ",
            "09:00",      # Missing sign
            "+9:00",      # Single-digit hour
            "-00:10",     # Invalid minute (must be 00/15/30/45)
            "+09:20",     # Invalid minute
            "-12:15",     # Below UTC-12:00
            "-12:30",     # Below UTC-12:00
            "+14:15",     # Above UTC+14:00
            "+15:00",     # Above UTC+14:00
            "KST",
        ]
        for raw in invalid:
            with self.subTest(tz=raw):
                with self.assertRaises(ValueError):
                    mc.parse_tz_offset(raw)

    def test_parse_clock_drift_valid_and_negative_zero_minute_boundary(self) -> None:
        cases = {
            "": 0,
            "0": 0,
            "+0": 0,
            "-0": 0,
            "00:00": 0,
            "+00:00": 0,
            "-00:00": 0,
            "+02:15": 135,
            "-01:30": -90,
            "-00:30": -30,         # Critical negative-zero-minute boundary
            "+00:30": 30,
            "+01:02:15": 3735,     # HH:MM:SS positive
            "-01:02:15": -3735,    # HH:MM:SS negative
            "-00:00:45": -45,      # HH:MM:SS negative zero-hour zero-minute
            "+24:00:00": 86400,    # Upper bound
            "-24:00:00": -86400,   # Lower bound
            "02:15": 135,          # Unsigned defaults to positive
        }
        for raw, expected in cases.items():
            with self.subTest(drift=raw):
                self.assertEqual(mc.parse_clock_drift(raw), expected)

    def test_parse_clock_drift_rejects_invalid(self) -> None:
        invalid = [
            "02:60",
            "+02:60",
            "-00:60",
            "+01:60:00",
            "+01:00:60",
            "+24:00:01",
            "-24:00:01",
            "123",
            "abc",
            "+12:3",
        ]
        for raw in invalid:
            with self.subTest(drift=raw):
                with self.assertRaises(ValueError):
                    mc.parse_clock_drift(raw)

    def test_cocoa_to_utc_formula_across_timezones_and_drifts(self) -> None:
        # Camera displays 2026-05-01 10:00:00 (wall clock) -> wall Cocoa seconds
        wall_utc_base = mc.parse_iso_timestamp("2026-05-01T10:00:00Z")
        wall_cocoa = wall_utc_base - mc.UNIX_EPOCH_OFFSET

        # KST (+09:00), camera slow by 2m15s (+02:15 -> +135s): actual UTC = 01:02:15Z
        t_utc = mc.cocoa_to_utc(wall_cocoa, mc.parse_tz_offset("+09:00"), mc.parse_clock_drift("+02:15"))
        self.assertEqual(mc.format_utc_iso(t_utc), "2026-05-01T01:02:15Z")

        # EST (-05:00), camera fast by 1m30s (-01:30 -> -90s): actual UTC = 14:58:30Z
        t_utc = mc.cocoa_to_utc(wall_cocoa, mc.parse_tz_offset("-05:00"), mc.parse_clock_drift("-01:30"))
        self.assertEqual(mc.format_utc_iso(t_utc), "2026-05-01T14:58:30Z")

        # CET (+01:00), drift -00:30 (-30s): actual UTC = 08:59:30Z
        t_utc = mc.cocoa_to_utc(wall_cocoa, mc.parse_tz_offset("+01:00"), mc.parse_clock_drift("-00:30"))
        self.assertEqual(mc.format_utc_iso(t_utc), "2026-05-01T08:59:30Z")

        # IST (+05:30), drift +01:02:15 (+3735s): actual UTC = 05:32:15Z
        t_utc = mc.cocoa_to_utc(wall_cocoa, mc.parse_tz_offset("+05:30"), mc.parse_clock_drift("+01:02:15"))
        self.assertEqual(mc.format_utc_iso(t_utc), "2026-05-01T05:32:15Z")

        # CHAST (+12:45), drift 0: actual UTC = 2026-04-30T21:15:00Z
        t_utc = mc.cocoa_to_utc(wall_cocoa, mc.parse_tz_offset("+12:45"), 0)
        self.assertEqual(mc.format_utc_iso(t_utc), "2026-04-30T21:15:00Z")

        # -00:30, drift -00:30: actual UTC = 10:29:30Z
        t_utc = mc.cocoa_to_utc(wall_cocoa, mc.parse_tz_offset("-00:30"), mc.parse_clock_drift("-00:30"))
        self.assertEqual(mc.format_utc_iso(t_utc), "2026-05-01T10:29:30Z")

    def test_parse_iso_timestamp_python39_edge_cases(self) -> None:
        base = mc.parse_iso_timestamp("2026-05-01T01:00:00Z")
        self.assertAlmostEqual(mc.parse_iso_timestamp("2026-05-01T01:00:00.5Z") - base, 0.5, places=6)
        self.assertAlmostEqual(
            mc.parse_iso_timestamp("2026-05-01T01:00:00.123456789Z") - base,
            0.123456,
            places=6,
        )
        self.assertEqual(mc.parse_iso_timestamp("2026-05-01T10:00:00+09:00"), base)
        self.assertEqual(mc.parse_iso_timestamp("2026-05-01T10:00:00+0900"), base)
        # Naive timestamp treated strictly as UTC (no OS timezone bleed)
        self.assertEqual(mc.parse_iso_timestamp("2026-05-01T01:00:00"), base)


class TestExifTimezonePrecedence(unittest.TestCase):
    """Verify exif_tz_offset_sec overrides user tz_offset when present (including 0)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.android_index = mc.detect_and_parse(str(FIXTURES_DIR / "android_timeline.json"))

    def test_exif_tz_overrides_user_tz(self) -> None:
        # Actual UTC 01:30:00Z is inside Visit A (01:00Z..02:00Z).
        # Camera wall clock is 10:30:00 with EXIF +09:00 (32400s), while user selects -05:00 (-18000s).
        cocoa_kst = _utc_iso_to_cocoa("2026-05-01T01:30:00Z", tz_offset_sec=32400)
        res = mc.match_photo(
            self.android_index,
            {
                "id": "exif_kst",
                "capture_time_cocoa": cocoa_kst,
                "exif_tz_offset_sec": 32400,
                "has_gps": False,
            },
            tz_offset_sec=-18000,
            clock_drift_sec=0,
        )
        self.assertEqual(res.tier, "TIER2_VISIT")
        self.assertEqual(res.utc_iso, "2026-05-01T01:30:00Z")
        self.assertAlmostEqual(res.lat, 37.4923, places=6)
        self.assertAlmostEqual(res.lon, 127.0142, places=6)

    def test_exif_tz_zero_is_not_treated_as_missing(self) -> None:
        # Explicit EXIF UTC (0) must override user +09:00 (32400)
        cocoa_utc = _utc_iso_to_cocoa("2026-05-01T01:30:00Z", tz_offset_sec=0)
        res = mc.match_photo(
            self.android_index,
            {
                "id": "exif_utc_zero",
                "capture_time_cocoa": cocoa_utc,
                "exif_tz_offset_sec": 0,
                "has_gps": False,
            },
            tz_offset_sec=32400,
            clock_drift_sec=0,
        )
        self.assertEqual(res.tier, "TIER2_VISIT")
        self.assertEqual(res.utc_iso, "2026-05-01T01:30:00Z")

    def test_missing_exif_tz_falls_back_to_user_tz(self) -> None:
        cocoa_kst = _utc_iso_to_cocoa("2026-05-01T01:30:00Z", tz_offset_sec=32400)
        res = mc.match_photo(
            self.android_index,
            {
                "id": "no_exif_tz",
                "capture_time_cocoa": cocoa_kst,
                "exif_tz_offset_sec": None,
                "has_gps": False,
            },
            tz_offset_sec=32400,
            clock_drift_sec=0,
        )
        self.assertEqual(res.tier, "TIER2_VISIT")
        self.assertEqual(res.utc_iso, "2026-05-01T01:30:00Z")


class TestThreeTierHybridAndBoundaries(unittest.TestCase):
    """3-Tier priority, 60s visit/snap conflict, dateline, altitude, and Tier 4 boundaries."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.android_idx = mc.detect_and_parse(str(FIXTURES_DIR / "android_timeline.json"))
        cls.ios_idx = mc.detect_and_parse(str(FIXTURES_DIR / "ios_location_history.json"))
        cls.gpx_idx = mc.detect_and_parse(str(FIXTURES_DIR / "sample_track.gpx"))

    def test_tier1_raw_signals_linear_interpolation_and_altitude(self) -> None:
        # Midpoint between 00:56:00Z (37.4900, 127.0100, alt 30.0) and 00:58:00Z (37.4910, 127.0120, alt 50.0)
        res = mc.match_photo(
            self.android_idx,
            {"id": "t1_interp", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T00:57:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(res.lat, 37.4905, places=6)
        self.assertAlmostEqual(res.lon, 127.0110, places=6)
        self.assertAlmostEqual(res.alt, 40.0, places=6)
        self.assertAlmostEqual(res.gap_sec, 120.0, places=6)

    def test_tier1_gpx_altitude_interpolation_missing_side_and_negative(self) -> None:
        # Both endpoints have <ele>: 100.0 -> 200.0 => 150.0
        res_both = mc.match_photo(
            self.gpx_idx,
            {"id": "gpx_both", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-03T01:01:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_both.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(res_both.lat, 37.5010, places=6)
        self.assertAlmostEqual(res_both.lon, 127.0020, places=6)
        self.assertAlmostEqual(res_both.alt, 150.0, places=6)

        # Verify <wpt> at 01:00:30Z (lat 37.0000, ele 999) was completely ignored
        res_wpt = mc.match_photo(
            self.gpx_idx,
            {"id": "gpx_wpt", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-03T01:00:30Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_wpt.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(res_wpt.lat, 37.5005, places=6)
        self.assertAlmostEqual(res_wpt.alt, 125.0, places=6)

        # One-sided missing <ele> (01:02Z has 200.0, 01:04Z missing) => conservative None
        res_missing_right = mc.match_photo(
            self.gpx_idx,
            {"id": "gpx_miss_r", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-03T01:03:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_missing_right.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(res_missing_right.lat, 37.5030, places=6)
        self.assertIsNone(res_missing_right.alt)

        # One-sided missing <ele> on left (01:04Z missing, 01:06Z has -42.0) => conservative None
        res_missing_left = mc.match_photo(
            self.gpx_idx,
            {"id": "gpx_miss_l", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-03T01:05:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_missing_left.tier, "TIER1_HIGH_PRECISION")
        self.assertIsNone(res_missing_left.alt)

        # Both endpoints negative <ele> (-42.0 -> -22.0) => -32.0 preserved
        res_neg = mc.match_photo(
            self.gpx_idx,
            {"id": "gpx_neg", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-03T01:07:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_neg.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(res_neg.alt, -32.0, places=6)

    def test_tier1_single_sided_snap_vs_tier2_visit_60s_conflict(self) -> None:
        # High-precision point exists at 01:00:00Z (37.4918, 127.0135, alt 42.5).
        # Visit A covers 01:00:00Z..02:00:00Z (37.4923, 127.0142). No HP point after 01:00:00Z until 10:00:00Z.

        # 30s after HP point (<= 60s) inside visit => Tier 1 snap wins
        res_30s = mc.match_photo(
            self.android_idx,
            {"id": "snap_30", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T01:00:30Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_30s.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(res_30s.lat, 37.4918, places=6)
        self.assertAlmostEqual(res_30s.lon, 127.0135, places=6)
        self.assertAlmostEqual(res_30s.alt, 42.5, places=6)
        self.assertAlmostEqual(res_30s.gap_sec, 30.0, places=6)

        # Exactly 60s after HP point (<= 60s) inside visit => Tier 1 snap wins
        res_60s = mc.match_photo(
            self.android_idx,
            {"id": "snap_60", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T01:01:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_60s.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(res_60s.gap_sec, 60.0, places=6)

        # 61s after HP point (> 60s, still within 300s HP window) inside visit => Tier 2 Visit wins!
        res_61s = mc.match_photo(
            self.android_idx,
            {"id": "visit_61", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T01:01:01Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_61s.tier, "TIER2_VISIT")
        self.assertAlmostEqual(res_61s.lat, 37.4923, places=6)
        self.assertAlmostEqual(res_61s.lon, 127.0142, places=6)
        self.assertIsNone(res_61s.alt)
        self.assertEqual(res_61s.gap_sec, 0.0)

        # 120s BEFORE 00:56:00Z HP point (outside any visit, <= 300s) => Tier 1 single-sided snap allowed
        res_outside = mc.match_photo(
            self.android_idx,
            {"id": "snap_out", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T00:54:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_outside.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(res_outside.lat, 37.4900, places=6)
        self.assertAlmostEqual(res_outside.lon, 127.0100, places=6)
        self.assertAlmostEqual(res_outside.gap_sec, 120.0, places=6)

    def test_tier2_visit_pinning_and_overlapping_probability_precedence(self) -> None:
        # Android overlapping visits: 03:00..04:00 (prob 0.65) vs 03:15..03:45 (prob 0.96)
        res_and = mc.match_photo(
            self.android_idx,
            {"id": "and_ov", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T03:30:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_and.tier, "TIER2_VISIT")
        self.assertAlmostEqual(res_and.lat, 37.5055, places=6)
        self.assertAlmostEqual(res_and.lon, 127.0355, places=6)

        # iOS overlapping visits: 01:00..02:00 (prob "0.92") vs 01:20..01:40 (prob "0.55")
        # Higher probability (0.92) must win even though the 0.55 visit is shorter!
        res_ios = mc.match_photo(
            self.ios_idx,
            {"id": "ios_ov", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-02T01:30:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_ios.tier, "TIER2_VISIT")
        self.assertAlmostEqual(res_ios.lat, 37.5665, places=6)
        self.assertAlmostEqual(res_ios.lon, 126.9780, places=6)

    def test_tier3_timeline_path_interpolation_android_and_ios_relative_offsets(self) -> None:
        # Android timelinePath: midpoint between 02:10Z (37.4940, 127.0160) and 02:20Z (37.4960, 127.0200)
        res_and = mc.match_photo(
            self.android_idx,
            {"id": "and_path", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T02:15:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_and.tier, "TIER3_PATH_INTERP")
        self.assertAlmostEqual(res_and.lat, 37.4950, places=6)
        self.assertAlmostEqual(res_and.lon, 127.0180, places=6)
        self.assertAlmostEqual(res_and.gap_sec, 600.0, places=6)

        # Low-accuracy rawSignal (accuracyMeters=250 at 02:42:00Z) must match as Tier 3, NOT Tier 1
        res_low_acc = mc.match_photo(
            self.android_idx,
            {"id": "low_acc", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T02:42:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_low_acc.tier, "TIER3_PATH_INTERP")
        self.assertAlmostEqual(res_low_acc.lat, 37.5000, places=6)
        self.assertAlmostEqual(res_low_acc.lon, 127.0265, places=6)

        # iOS timelinePath with mixed string/int durationMinutesOffsetFromStartTime:
        # startTime=02:10Z; offset "0" -> (37.5665, 126.9780), offset 10 -> (37.5700, 126.9820)
        res_ios = mc.match_photo(
            self.ios_idx,
            {"id": "ios_path", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-02T02:15:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_ios.tier, "TIER3_PATH_INTERP")
        self.assertAlmostEqual(res_ios.lat, 37.56825, places=6)
        self.assertAlmostEqual(res_ios.lon, 126.9800, places=6)

        # Between offset 10 (02:20Z) and string offset "20" (02:30Z): 02:25Z
        res_ios_2 = mc.match_photo(
            self.ios_idx,
            {"id": "ios_path_2", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-02T02:25:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_ios_2.tier, "TIER3_PATH_INTERP")
        self.assertAlmostEqual(res_ios_2.lat, 37.5720, places=6)
        self.assertAlmostEqual(res_ios_2.lon, 126.9840, places=6)

    def test_dateline_shortest_arc_interpolation(self) -> None:
        # Direct unit tests: must NEVER jump to 0 deg Atlantic!
        mid = mc.interpolate_lon(179.5, -179.5, 0.5)
        self.assertAlmostEqual(abs(mid), 180.0, places=6)

        lon_70 = mc.interpolate_lon(179.5, -179.5, 0.7)
        self.assertAlmostEqual(lon_70, -179.8, places=6)

        lon_rev = mc.interpolate_lon(-179.5, 179.5, 0.3)
        self.assertAlmostEqual(lon_rev, -179.8, places=6)

        # End-to-end on Android rawSignals (10:00Z 179.5 -> 10:02Z -179.5)
        res_and_mid = mc.match_photo(
            self.android_idx,
            {"id": "dl_and_mid", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T10:01:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_and_mid.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(abs(res_and_mid.lon), 180.0, places=6)

        res_and_70 = mc.match_photo(
            self.android_idx,
            {"id": "dl_and_70", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T10:01:24Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_and_70.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(res_and_70.lon, -179.8, places=6)

        # End-to-end on GPX fixture (06:00Z 179.5 -> 06:02Z -179.5)
        res_gpx_70 = mc.match_photo(
            self.gpx_idx,
            {"id": "dl_gpx_70", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-03T06:01:24Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_gpx_70.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(res_gpx_70.lon, -179.8, places=6)
        self.assertAlmostEqual(res_gpx_70.alt, 64.0, places=6)

    def test_tier4_gap_exceeded_out_of_range_no_capture_time_and_empty(self) -> None:
        # GAP_EXCEEDED: 07:00Z lies between 02:50Z and 10:00Z (430 min > 120 min)
        res_gap = mc.match_photo(
            self.android_idx,
            {"id": "gap_ex", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T07:00:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
            max_gap_minutes=120,
        )
        self.assertEqual(res_gap.tier, "UNMATCHED")
        self.assertEqual(res_gap.reason, "GAP_EXCEEDED")
        self.assertIsNone(res_gap.lat)
        self.assertIsNone(res_gap.lon)

        # OUT_OF_RANGE before start (no extrapolation)
        res_before = mc.match_photo(
            self.android_idx,
            {"id": "before", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T00:00:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_before.tier, "UNMATCHED")
        self.assertEqual(res_before.reason, "OUT_OF_RANGE")

        # OUT_OF_RANGE after end (no extrapolation)
        res_after = mc.match_photo(
            self.android_idx,
            {"id": "after", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T12:00:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_after.tier, "UNMATCHED")
        self.assertEqual(res_after.reason, "OUT_OF_RANGE")

        # NO_CAPTURE_TIME
        res_no_time = mc.match_photo(
            self.android_idx,
            {"id": "no_time", "capture_time_cocoa": None},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_no_time.tier, "UNMATCHED")
        self.assertEqual(res_no_time.reason, "NO_CAPTURE_TIME")
        self.assertIsNone(res_no_time.utc_iso)

        # NO_TIMELINE_DATA
        with tempfile.TemporaryDirectory() as tmpdir:
            empty_path = Path(tmpdir) / "empty.json"
            empty_path.write_text(json.dumps({"semanticSegments": [], "rawSignals": []}), encoding="utf-8")
            empty_idx = mc.detect_and_parse(str(empty_path))
            res_empty = mc.match_photo(
                empty_idx,
                {"id": "empty_tl", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T01:30:00Z")},
                tz_offset_sec=0,
                clock_drift_sec=0,
            )
            self.assertEqual(res_empty.tier, "UNMATCHED")
            self.assertEqual(res_empty.reason, "NO_TIMELINE_DATA")


class TestFormatsBomPartialSkipAndDedup(unittest.TestCase):
    """4 formats, UTF-8 BOM, partial skip vs non-location separation, duplicate timestamp dedup."""

    def test_four_formats_detection_and_stats(self) -> None:
        and_idx = mc.detect_and_parse(str(FIXTURES_DIR / "android_timeline.json"))
        self.assertEqual(and_idx.format_detected, "android_timeline")
        self.assertEqual(and_idx.stats.high_precision_points, 5)
        self.assertEqual(and_idx.stats.visits, 3)
        # 1 corrupted visit + 1 reversed startTime > endTime = 2 skipped
        self.assertEqual(and_idx.stats.skipped_segments, 2)
        # 1 timelineMemory + 1 wifiScan = 2 ignored non-location (must NOT inflate skipped_segments)
        self.assertEqual(and_idx.stats.ignored_non_location, 2)

        ios_idx = mc.detect_and_parse(str(FIXTURES_DIR / "ios_location_history.json"))
        self.assertEqual(ios_idx.format_detected, "ios_location_history")
        self.assertEqual(ios_idx.stats.visits, 2)
        self.assertEqual(ios_idx.stats.path_points, 4)
        self.assertEqual(ios_idx.stats.skipped_segments, 0)
        self.assertEqual(ios_idx.stats.ignored_non_location, 1)

        leg_idx = mc.detect_and_parse(str(FIXTURES_DIR / "legacy_records.json"))
        self.assertEqual(leg_idx.format_detected, "legacy_records")
        # 2 high-accuracy (18m, 22m), 4 total path points (including 180m and missing accuracy)
        self.assertEqual(leg_idx.stats.high_precision_points, 2)
        self.assertEqual(leg_idx.stats.path_points, 4)
        self.assertEqual(leg_idx.stats.skipped_segments, 0)

        # Verify legacy negative altitude interpolation (-15.5 -> -5.5) and timestampMs matching
        res_neg_alt = mc.match_photo(
            leg_idx,
            {"id": "leg_neg", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T01:01:00.311728Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_neg_alt.tier, "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(res_neg_alt.alt, -10.5, places=2)

        # Verify legacy timestampMs low/missing accuracy range matches as Tier 3
        res_ms = mc.match_photo(
            leg_idx,
            {"id": "leg_ms", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T02:05:00Z")},
            tz_offset_sec=0,
            clock_drift_sec=0,
        )
        self.assertEqual(res_ms.tier, "TIER3_PATH_INTERP")
        self.assertAlmostEqual(res_ms.lat, 31.567, places=5)
        self.assertAlmostEqual(res_ms.lon, 35.4812, places=5)
        self.assertIsNone(res_ms.alt)  # right endpoint missing altitude

        gpx_idx = mc.detect_and_parse(str(FIXTURES_DIR / "sample_track.gpx"))
        self.assertEqual(gpx_idx.format_detected, "gpx")
        self.assertEqual(gpx_idx.stats.high_precision_points, 7)
        self.assertEqual(gpx_idx.stats.path_points, 7)
        self.assertEqual(gpx_idx.stats.skipped_segments, 0)

    def test_utf8_bom_json_and_gpx_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            bom_json = Path(tmpdir) / "bom_android.json"
            bom_json.write_bytes(b"\xef\xbb\xbf" + (FIXTURES_DIR / "android_timeline.json").read_bytes())
            idx_json = mc.detect_and_parse(str(bom_json))
            self.assertEqual(idx_json.format_detected, "android_timeline")
            self.assertEqual(idx_json.stats.visits, 3)

            bom_gpx = Path(tmpdir) / "bom_track.gpx"
            bom_gpx.write_bytes(b"\xef\xbb\xbf" + (FIXTURES_DIR / "sample_track.gpx").read_bytes())
            idx_gpx = mc.detect_and_parse(str(bom_gpx))
            self.assertEqual(idx_gpx.format_detected, "gpx")
            self.assertEqual(idx_gpx.stats.high_precision_points, 7)

    def test_duplicate_timestamp_dedup_prevents_zero_division(self) -> None:
        payload = {
            "rawSignals": [
                {
                    "position": {
                        "LatLng": "37.5000°, 127.0000°",
                        "accuracyMeters": 45,
                        "altitudeMeters": 10.0,
                        "timestamp": "2026-05-01T01:00:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "37.5555°, 127.1111°",
                        "accuracyMeters": 8,
                        "altitudeMeters": 25.0,
                        "timestamp": "2026-05-01T01:00:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "37.5565°, 127.1121°",
                        "accuracyMeters": 12,
                        "altitudeMeters": 35.0,
                        "timestamp": "2026-05-01T01:01:00Z",
                    }
                },
            ]
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            dup_path = Path(tmpdir) / "dup_ts.json"
            dup_path.write_text(json.dumps(payload), encoding="utf-8")
            idx = mc.detect_and_parse(str(dup_path))
            # Duplicate timestamp collapsed to 1, keeping higher-accuracy (8m) coordinates
            self.assertEqual(idx.stats.high_precision_points, 2)
            self.assertEqual(idx.stats.path_points, 2)

            res = mc.match_photo(
                idx,
                {"id": "dup_exact", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T01:00:00Z")},
                tz_offset_sec=0,
                clock_drift_sec=0,
            )
            self.assertEqual(res.tier, "TIER1_HIGH_PRECISION")
            self.assertAlmostEqual(res.lat, 37.5555, places=6)
            self.assertAlmostEqual(res.lon, 127.1111, places=6)
            self.assertAlmostEqual(res.alt, 25.0, places=6)

        # Direct guard test for dt == 0 in _interpolate_pair
        lat, lon, alt, dt = mc._interpolate_pair(
            idx.hp_ts, idx.hp_lat, idx.hp_lon, idx.hp_alt, 0, 0, idx.hp_ts[0]
        )
        self.assertEqual(dt, 0.0)
        self.assertAlmostEqual(lat, 37.5555, places=6)
        self.assertAlmostEqual(lon, 127.1111, places=6)
        self.assertAlmostEqual(alt, 25.0, places=6)


class TestSkipExistingGpsOption(unittest.TestCase):
    """Verify skip_existing_gps ON/OFF behavior."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.android_idx = mc.detect_and_parse(str(FIXTURES_DIR / "android_timeline.json"))

    def test_skip_existing_gps_on_and_off(self) -> None:
        photo = {
            "id": "existing_gps_photo",
            "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T01:30:00Z"),
            "has_gps": True,
        }
        res_skip = mc.match_photo(
            self.android_idx, photo, tz_offset_sec=0, clock_drift_sec=0, skip_existing_gps=True
        )
        self.assertEqual(res_skip.tier, "SKIPPED_EXISTING_GPS")
        self.assertIsNone(res_skip.reason)
        self.assertIsNone(res_skip.lat)
        self.assertIsNone(res_skip.lon)
        self.assertIsNone(res_skip.alt)

        res_overwrite = mc.match_photo(
            self.android_idx, photo, tz_offset_sec=0, clock_drift_sec=0, skip_existing_gps=False
        )
        self.assertEqual(res_overwrite.tier, "TIER2_VISIT")
        self.assertAlmostEqual(res_overwrite.lat, 37.4923, places=6)
        self.assertAlmostEqual(res_overwrite.lon, 127.0142, places=6)


class TestLocaleCommaAndMalformedCoordDefense(unittest.TestCase):
    """Defend against comma-decimal LC_NUMERIC environments and malformed coordinate strings."""

    def test_comma_decimal_locale_does_not_corrupt_parsing_or_json(self) -> None:
        old_locale = locale.setlocale(locale.LC_NUMERIC)
        candidates = ("de_DE.UTF-8", "fr_FR.UTF-8", "es_ES.UTF-8", "de_DE", "fr_FR")
        try:
            for cand in candidates:
                try:
                    locale.setlocale(locale.LC_NUMERIC, cand)
                    break
                except locale.Error:
                    continue

            req = {
                "schema_version": 1,
                "timeline_path": str(FIXTURES_DIR / "android_timeline.json"),
                "config": {
                    "tz_offset": "+09:00",
                    "clock_drift": "+00:00",
                    "max_gap_minutes": 120,
                    "max_accuracy_meters": 65,
                    "skip_existing_gps": True,
                    "dry_run": True,
                },
                "photos": [
                    {
                        "id": "p_loc",
                        "filename": "LOC_001.DNG",
                        "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T00:57:00Z", tz_offset_sec=32400),
                        "exif_tz_offset_sec": None,
                        "has_gps": False,
                    }
                ],
            }
            resp = mc.process_request(req)
            self.assertEqual(resp["status"], "ok")
            with tempfile.TemporaryDirectory() as tmpdir:
                out_file = Path(tmpdir) / "out.json"
                mc.write_json_atomic(str(out_file), resp)
                raw = out_file.read_text(encoding="utf-8")
                parsed = json.loads(raw)
                self.assertAlmostEqual(parsed["results"][0]["lat"], 37.4905, places=6)
                self.assertAlmostEqual(parsed["results"][0]["lon"], 127.0110, places=6)
                self.assertAlmostEqual(parsed["results"][0]["alt"], 40.0, places=6)
        finally:
            locale.setlocale(locale.LC_NUMERIC, old_locale)

    def test_malformed_and_comma_corrupted_coordinate_strings_rejected_safely(self) -> None:
        bad_inputs = [
            "37,4923, 127,0142",
            "37,4923°, 127,0142°",
            "geo:37,5665,126,9780",
            "91.0, 127.0",
            "-90.1, 127.0",
            "37.5, 180.1",
            "37.5, -181.0",
            "NaN, 127.0",
            "Inf, 127.0",
            "",
            None,
            {"latitude": "37,5", "longitude": "127,0"},
            {"latitude": float("nan"), "longitude": 127.0},
        ]
        for bad in bad_inputs:
            with self.subTest(bad=bad):
                self.assertIsNone(mc.parse_latlng(bad))


class TestCliEndToEndSubprocess(unittest.TestCase):
    """CLI E2E subprocess tests: atomic output, 0 leftover .tmp files, exit codes 0/1/2."""

    def _run_cli(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(MATCHER_SCRIPT), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_cli_exit_0_atomic_output_and_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            in_path = Path(tmpdir) / "in.json"
            out_path = Path(tmpdir) / "out.json"
            req = {
                "schema_version": 1,
                "timeline_path": str(FIXTURES_DIR / "android_timeline.json"),
                "config": {
                    "tz_offset": "+09:00",
                    "clock_drift": "+00:00",
                    "max_gap_minutes": 120,
                    "max_accuracy_meters": 65,
                    "skip_existing_gps": True,
                    "dry_run": True,
                },
                "photos": [
                    {
                        "id": "1",
                        "filename": "IMG_001.CR3",
                        "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T00:57:00Z", 32400),
                        "exif_tz_offset_sec": None,
                        "has_gps": False,
                    },
                    {
                        "id": "2",
                        "filename": "IMG_002.CR3",
                        "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T01:30:00Z", 32400),
                        "exif_tz_offset_sec": None,
                        "has_gps": False,
                    },
                    {
                        "id": "3",
                        "filename": "IMG_003.CR3",
                        "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T02:15:00Z", 32400),
                        "exif_tz_offset_sec": None,
                        "has_gps": False,
                    },
                    {
                        "id": "4",
                        "filename": "IMG_004.CR3",
                        "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T03:30:00Z", 32400),
                        "exif_tz_offset_sec": None,
                        "has_gps": False,
                    },
                    {
                        "id": "5",
                        "filename": "IMG_005.CR3",
                        "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T10:01:24Z", 32400),
                        "exif_tz_offset_sec": None,
                        "has_gps": False,
                    },
                    {
                        "id": "6",
                        "filename": "IMG_006.CR3",
                        "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T01:35:00Z", 32400),
                        "exif_tz_offset_sec": None,
                        "has_gps": True,
                    },
                    {
                        "id": "7",
                        "filename": "IMG_007.CR3",
                        "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T07:00:00Z", 32400),
                        "exif_tz_offset_sec": None,
                        "has_gps": False,
                    },
                ],
            }
            in_path.write_text(json.dumps(req), encoding="utf-8")

            proc = self._run_cli(["--input", str(in_path), "--output", str(out_path)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(out_path.is_file())

            # Atomic output: zero leftover .tmp files in output directory
            leftover_tmps = [p for p in Path(tmpdir).iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftover_tmps, [])

            data = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], 1)
            self.assertEqual(data["status"], "ok")
            self.assertEqual(data["format_detected"], "android_timeline")
            self.assertEqual(data["summary"]["total"], 7)
            self.assertEqual(data["summary"]["matched_total"], 5)
            self.assertEqual(data["summary"]["tier1_high_precision"], 2)
            self.assertEqual(data["summary"]["tier2_visit"], 2)
            self.assertEqual(data["summary"]["tier3_path_interp"], 1)
            self.assertEqual(data["summary"]["skipped_existing_gps"], 1)
            self.assertEqual(data["summary"]["unmatched"], 1)
            self.assertEqual(len(data["samples"]), 5)
            self.assertTrue(all(s["tier"].startswith("TIER") for s in data["samples"]))
            self.assertTrue(all("reason" in s and s["reason"] is None for s in data["samples"]))
            self.assertEqual(len(data["results"]), 7)

    def test_samples_include_reason_for_unmatched_when_fewer_than_five_matched(self) -> None:
        req = {
            "schema_version": 1,
            "timeline_path": str(FIXTURES_DIR / "android_timeline.json"),
            "config": {
                "tz_offset": "+09:00",
                "clock_drift": "+00:00",
                "max_gap_minutes": 120,
                "max_accuracy_meters": 65,
                "skip_existing_gps": True,
                "dry_run": True,
            },
            "photos": [
                {
                    "id": "m1",
                    "filename": "MATCHED.CR3",
                    "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T00:57:00Z", 32400),
                    "exif_tz_offset_sec": None,
                    "has_gps": False,
                },
                {
                    "id": "u_gap",
                    "filename": "GAP.CR3",
                    "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T07:00:00Z", 32400),
                    "exif_tz_offset_sec": None,
                    "has_gps": False,
                },
                {
                    "id": "u_oor",
                    "filename": "OOR.CR3",
                    "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-02T12:00:00Z", 32400),
                    "exif_tz_offset_sec": None,
                    "has_gps": False,
                },
                {
                    "id": "u_notime",
                    "filename": "NOTIME.CR3",
                    "capture_time_cocoa": None,
                    "exif_tz_offset_sec": None,
                    "has_gps": False,
                },
            ],
        }
        data = mc.process_request(req)
        self.assertEqual(data["status"], "ok")
        by_id = {s["id"]: s for s in data["samples"]}
        self.assertEqual(len(by_id), 4)
        self.assertIsNone(by_id["m1"]["reason"])
        self.assertEqual(by_id["u_gap"]["tier"], "UNMATCHED")
        self.assertEqual(by_id["u_gap"]["reason"], "GAP_EXCEEDED")
        self.assertEqual(by_id["u_oor"]["tier"], "UNMATCHED")
        self.assertEqual(by_id["u_oor"]["reason"], "OUT_OF_RANGE")
        self.assertEqual(by_id["u_notime"]["tier"], "UNMATCHED")
        self.assertEqual(by_id["u_notime"]["reason"], "NO_CAPTURE_TIME")

    def test_cli_exit_1_error_codes_and_error_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_json_tl = Path(tmpdir) / "broken.json"
            bad_json_tl.write_text("{not valid json", encoding="utf-8")

            unsupported_tl = Path(tmpdir) / "unsupported.json"
            unsupported_tl.write_text(json.dumps({"unexpected": 123}), encoding="utf-8")

            cases = [
                (
                    "INVALID_CLOCK_DRIFT",
                    {
                        "schema_version": 1,
                        "timeline_path": str(FIXTURES_DIR / "android_timeline.json"),
                        "config": {"tz_offset": "+09:00", "clock_drift": "02:60"},
                        "photos": [],
                    },
                ),
                (
                    "INVALID_TZ_OFFSET",
                    {
                        "schema_version": 1,
                        "timeline_path": str(FIXTURES_DIR / "android_timeline.json"),
                        "config": {"tz_offset": "+09:20", "clock_drift": "+00:00"},
                        "photos": [],
                    },
                ),
                (
                    "FILE_NOT_FOUND",
                    {
                        "schema_version": 1,
                        "timeline_path": str(Path(tmpdir) / "does_not_exist.json"),
                        "config": {"tz_offset": "+09:00", "clock_drift": "+00:00"},
                        "photos": [],
                    },
                ),
                (
                    "PARSE_ERROR",
                    {
                        "schema_version": 1,
                        "timeline_path": str(bad_json_tl),
                        "config": {"tz_offset": "+09:00", "clock_drift": "+00:00"},
                        "photos": [],
                    },
                ),
                (
                    "UNSUPPORTED_FORMAT",
                    {
                        "schema_version": 1,
                        "timeline_path": str(unsupported_tl),
                        "config": {"tz_offset": "+09:00", "clock_drift": "+00:00"},
                        "photos": [],
                    },
                ),
            ]

            for expected_code, req in cases:
                with self.subTest(error_code=expected_code):
                    in_path = Path(tmpdir) / f"in_{expected_code}.json"
                    out_path = Path(tmpdir) / f"out_{expected_code}.json"
                    in_path.write_text(json.dumps(req), encoding="utf-8")

                    proc = self._run_cli(["--input", str(in_path), "--output", str(out_path)])
                    self.assertEqual(proc.returncode, 1)
                    self.assertTrue(out_path.is_file())
                    err_data = json.loads(out_path.read_text(encoding="utf-8"))
                    self.assertEqual(err_data["schema_version"], 1)
                    self.assertEqual(err_data["status"], "error")
                    self.assertEqual(err_data["error_code"], expected_code)
                    self.assertIsInstance(err_data["error_message"], str)
                    self.assertTrue(len(err_data["error_message"]) > 0)

            leftover_tmps = [p for p in Path(tmpdir).iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftover_tmps, [])

    def test_cli_exit_2_on_missing_arguments(self) -> None:
        proc = self._run_cli([])
        self.assertEqual(proc.returncode, 2)


class TestAdversarialEdgeCases(unittest.TestCase):
    """Adversarial regression tests for edge cases, CELL hijacking, override_exif_tz, iOS variants, and special chars."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.android_idx = mc.detect_and_parse(str(FIXTURES_DIR / "android_timeline.json"))

    def _run_cli(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(MATCHER_SCRIPT), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_no_capture_time_and_same_second_burst_photos(self) -> None:
        # 5 burst photos sharing the exact same second + 1 photo with capture_time_cocoa=None
        burst_cocoa = _utc_iso_to_cocoa("2026-05-01T00:57:00Z", tz_offset_sec=32400)
        photos = [
            {
                "id": f"burst_{i}",
                "filename": f"BURST_{i:03d}.CR3",
                "capture_time_cocoa": burst_cocoa,
                "exif_tz_offset_sec": None,
                "has_gps": False,
            }
            for i in range(5)
        ]
        photos.append(
            {
                "id": "missing_ts",
                "filename": "NO_TIME.CR3",
                "capture_time_cocoa": None,
                "exif_tz_offset_sec": None,
                "has_gps": False,
            }
        )

        req = {
            "schema_version": 1,
            "timeline_path": str(FIXTURES_DIR / "android_timeline.json"),
            "config": {
                "tz_offset": "+09:00",
                "clock_drift": "+00:00",
                "max_gap_minutes": 120,
                "max_accuracy_meters": 65,
                "skip_existing_gps": True,
                "dry_run": True,
            },
            "photos": photos,
        }
        resp = mc.process_request(req)
        self.assertEqual(resp["status"], "ok")
        self.assertEqual(resp["summary"]["matched_total"], 5)
        self.assertEqual(resp["summary"]["tier1_high_precision"], 5)
        self.assertEqual(resp["summary"]["unmatched"], 1)

        burst_results = resp["results"][:5]
        first = burst_results[0]
        self.assertEqual(first["tier"], "TIER1_HIGH_PRECISION")
        self.assertAlmostEqual(first["lat"], 37.4905, places=6)
        self.assertAlmostEqual(first["lon"], 127.0110, places=6)
        self.assertAlmostEqual(first["alt"], 40.0, places=6)
        self.assertEqual(first["utc_iso"], "2026-05-01T00:57:00Z")

        # All 5 burst photos must match identically and deterministically
        for res in burst_results[1:]:
            self.assertEqual(res["tier"], first["tier"])
            self.assertEqual(res["lat"], first["lat"])
            self.assertEqual(res["lon"], first["lon"])
            self.assertEqual(res["alt"], first["alt"])
            self.assertEqual(res["utc_iso"], first["utc_iso"])
            self.assertEqual(res["gap_sec"], first["gap_sec"])

        no_time = resp["results"][5]
        self.assertEqual(no_time["id"], "missing_ts")
        self.assertEqual(no_time["tier"], "UNMATCHED")
        self.assertEqual(no_time["reason"], "NO_CAPTURE_TIME")
        self.assertIsNone(no_time["utc_iso"])
        self.assertIsNone(no_time["lat"])
        self.assertIsNone(no_time["lon"])

    def test_duplicate_timestamps_negative_altitude_dateline_and_nan_inf(self) -> None:
        # 1) Duplicate timestamps (t1 == t2), Dead Sea (-420.5m) & underground (-15.0m) negative altitudes,
        #    dateline 179.9 -> -179.9, and NaN/Inf rejection
        payload = {
            "rawSignals": [
                # Duplicate timestamp at 01:00:00Z (Dead Sea -420.5m wins via better accuracy)
                {
                    "position": {
                        "LatLng": "31.5590°, 35.4732°",
                        "accuracyMeters": 30,
                        "altitudeMeters": -400.0,
                        "timestamp": "2026-05-01T01:00:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "31.5590°, 35.4732°",
                        "accuracyMeters": 8,
                        "altitudeMeters": -420.5,
                        "timestamp": "2026-05-01T01:00:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "31.5610°, 35.4752°",
                        "accuracyMeters": 10,
                        "altitudeMeters": -410.5,
                        "timestamp": "2026-05-01T01:02:00Z",
                    }
                },
                # Underground tunnel: -15.0m -> -5.0m
                {
                    "position": {
                        "LatLng": "37.5000°, 127.0000°",
                        "accuracyMeters": 10,
                        "altitudeMeters": -15.0,
                        "timestamp": "2026-05-01T02:00:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "37.5020°, 127.0020°",
                        "accuracyMeters": 10,
                        "altitudeMeters": -5.0,
                        "timestamp": "2026-05-01T02:02:00Z",
                    }
                },
                # Dateline shortest-arc: 179.9 -> -179.9
                {
                    "position": {
                        "LatLng": "16.0000°, 179.9000°",
                        "accuracyMeters": 10,
                        "altitudeMeters": 10.0,
                        "timestamp": "2026-05-01T03:00:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "16.0000°, -179.9000°",
                        "accuracyMeters": 10,
                        "altitudeMeters": 20.0,
                        "timestamp": "2026-05-01T03:02:00Z",
                    }
                },
                # NaN / Inf coordinate & altitude entries
                {
                    "position": {
                        "LatLng": "NaN, 127.0",
                        "accuracyMeters": 10,
                        "timestamp": "2026-05-01T04:00:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "37.5, Inf",
                        "accuracyMeters": 10,
                        "timestamp": "2026-05-01T04:01:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "37.5000°, 127.0000°",
                        "accuracyMeters": 10,
                        "altitudeMeters": "NaN",
                        "timestamp": "2026-05-01T04:02:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "37.5000°, 127.0000°",
                        "accuracyMeters": 10,
                        "altitudeMeters": "-Infinity",
                        "timestampMs": "NaN",
                    }
                },
            ]
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            tl_path = Path(tmpdir) / "adversarial_edge.json"
            tl_path.write_text(json.dumps(payload), encoding="utf-8")
            idx = mc.detect_and_parse(str(tl_path))

            # 3 malformed NaN/Inf coord or timestamp records skipped; NaN altitude record kept with alt=None
            self.assertEqual(idx.stats.skipped_segments, 3)
            self.assertEqual(idx.stats.high_precision_points, 7)

            # Direct dt == 0 guard must never raise ZeroDivisionError
            lat0, lon0, alt0, dt0 = mc._interpolate_pair(
                idx.hp_ts, idx.hp_lat, idx.hp_lon, idx.hp_alt, 0, 0, idx.hp_ts[0]
            )
            self.assertEqual(dt0, 0.0)
            self.assertAlmostEqual(lat0, 31.5590, places=6)
            self.assertAlmostEqual(lon0, 35.4732, places=6)
            self.assertAlmostEqual(alt0, -420.5, places=6)

            # Exact negative Dead Sea altitude (-420.5m)
            res_ds_exact = mc.match_photo(
                idx, {"id": "ds_exact", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T01:00:00Z")}, 0, 0
            )
            self.assertEqual(res_ds_exact.tier, "TIER1_HIGH_PRECISION")
            self.assertAlmostEqual(res_ds_exact.alt, -420.5, places=6)

            # Linearly interpolated negative Dead Sea altitude (-420.5 -> -410.5 => -415.5)
            res_ds_mid = mc.match_photo(
                idx, {"id": "ds_mid", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T01:01:00Z")}, 0, 0
            )
            self.assertEqual(res_ds_mid.tier, "TIER1_HIGH_PRECISION")
            self.assertAlmostEqual(res_ds_mid.alt, -415.5, places=6)

            # Underground exact (-15.0m) & interpolated (-15.0 -> -5.0 => -10.0)
            res_ug_exact = mc.match_photo(
                idx, {"id": "ug_exact", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T02:00:00Z")}, 0, 0
            )
            self.assertAlmostEqual(res_ug_exact.alt, -15.0, places=6)

            res_ug_mid = mc.match_photo(
                idx, {"id": "ug_mid", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T02:01:00Z")}, 0, 0
            )
            self.assertAlmostEqual(res_ug_mid.alt, -10.0, places=6)

            # Dateline 179.9 -> -179.9 shortest arc (direct + end-to-end)
            self.assertAlmostEqual(mc.interpolate_lon(179.9, -179.9, 0.25), 179.95, places=6)
            self.assertAlmostEqual(abs(mc.interpolate_lon(179.9, -179.9, 0.5)), 180.0, places=6)
            self.assertAlmostEqual(mc.interpolate_lon(179.9, -179.9, 0.75), -179.95, places=6)
            self.assertAlmostEqual(mc.interpolate_lon(-179.9, 179.9, 0.25), -179.95, places=6)

            res_dl_25 = mc.match_photo(
                idx, {"id": "dl_25", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T03:00:30Z")}, 0, 0
            )
            self.assertAlmostEqual(res_dl_25.lon, 179.95, places=6)
            res_dl_75 = mc.match_photo(
                idx, {"id": "dl_75", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T03:01:30Z")}, 0, 0
            )
            self.assertAlmostEqual(res_dl_75.lon, -179.95, places=6)

            # NaN altitude record matched with alt=None (never float('nan'))
            res_nan_alt = mc.match_photo(
                idx, {"id": "nan_alt", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T04:02:00Z")}, 0, 0
            )
            self.assertEqual(res_nan_alt.tier, "TIER1_HIGH_PRECISION")
            self.assertIsNone(res_nan_alt.alt)

            # Photo with NaN/Inf capture_time_cocoa rejected cleanly as NO_CAPTURE_TIME
            for bad_ts in (float("nan"), float("inf"), float("-inf"), "NaN", "Inf"):
                res_bad = mc.match_photo(idx, {"id": "bad_ts", "capture_time_cocoa": bad_ts}, 0, 0)
                self.assertEqual(res_bad.tier, "UNMATCHED")
                self.assertEqual(res_bad.reason, "NO_CAPTURE_TIME")

            # Valid strict JSON serialization (allow_nan=False)
            resp = mc.process_request(
                {
                    "schema_version": 1,
                    "timeline_path": str(tl_path),
                    "config": {"tz_offset": "+00:00", "clock_drift": "+00:00"},
                    "photos": [
                        {"id": "p1", "filename": "A.CR3", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T04:02:00Z")},
                        {"id": "p2", "filename": "B.CR3", "capture_time_cocoa": float("nan")},
                    ],
                }
            )
            out_path = Path(tmpdir) / "strict_out.json"
            mc.write_json_atomic(str(out_path), resp)

            def _reject_constant(val: str) -> None:
                raise AssertionError(f"Non-standard JSON constant emitted: {val}")

            parsed = json.loads(out_path.read_text(encoding="utf-8"), parse_constant=_reject_constant)
            self.assertEqual(parsed["status"], "ok")
            self.assertIsNone(parsed["results"][0]["alt"])
            self.assertEqual(parsed["results"][1]["reason"], "NO_CAPTURE_TIME")

            # Directly verify write_json_atomic rejects NaN/Inf (allow_nan=False)
            with self.assertRaises(ValueError):
                mc.write_json_atomic(str(Path(tmpdir) / "nan_fail.json"), {"bad": float("nan")})
            with self.assertRaises(ValueError):
                mc.write_json_atomic(str(Path(tmpdir) / "inf_fail.json"), {"bad": float("inf")})

    def test_android_non_location_raw_signals_and_cell_hijacking_defense(self) -> None:
        # 1) Android rawSignals: wifiScan/activityRecord ignored_non_location (not skipped_segments);
        #    CELL/CELL_TOWER/CELLULAR with accuracyMeters=5 never enter Tier 1 and never hijack Tier 2 Visit;
        #    GPS (15m) beats CELL (5m) on equal timestamp in Tier 3 regardless of order.
        android_payload = {
            "semanticSegments": [
                {
                    "startTime": "2026-05-01T01:00:00Z",
                    "endTime": "2026-05-01T02:00:00Z",
                    "visit": {
                        "topCandidate": {
                            "probability": 0.95,
                            "placeLocation": {"latLng": "37.4923°, 127.0142°"},
                        }
                    },
                }
            ],
            "rawSignals": [
                # Non-location rawSignals (no position)
                {"wifiScan": {"deliveryTime": "2026-05-01T01:10:00Z", "devicesRecords": []}},
                {"activityRecord": {"probableActivities": [{"type": "STILL", "confidence": 0.9}]}},
                # Low-quality CELL / CELL_TOWER / CELLULAR signals inside visit with bogus accuracyMeters=5
                {
                    "position": {
                        "LatLng": "37.9999°, 127.9999°",
                        "accuracyMeters": 5,
                        "source": "CELL",
                        "timestamp": "2026-05-01T01:20:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "37.8888°, 127.8888°",
                        "accuracyMeters": 5,
                        "source": "CELL_TOWER",
                        "timestamp": "2026-05-01T01:30:00Z",
                    }
                },
                {
                    "source": "CELLULAR",
                    "position": {
                        "LatLng": "37.7777°, 127.7777°",
                        "accuracyMeters": 5,
                        "timestamp": "2026-05-01T01:40:00Z",
                    },
                },
                # Equal timestamp outside visit (CELL before GPS): GPS (15m) must beat CELL (5m)
                {
                    "position": {
                        "LatLng": "37.1111°, 127.1111°",
                        "accuracyMeters": 5,
                        "source": "CELL",
                        "timestamp": "2026-05-01T03:00:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "37.5555°, 127.5555°",
                        "accuracyMeters": 15,
                        "source": "GPS",
                        "timestamp": "2026-05-01T03:00:00Z",
                    }
                },
                # Equal timestamp outside visit (GPS before CELL): GPS (15m) still beats CELL (5m)
                {
                    "position": {
                        "LatLng": "37.6666°, 127.6666°",
                        "accuracyMeters": 15,
                        "source": "GPS",
                        "timestamp": "2026-05-01T03:05:00Z",
                    }
                },
                {
                    "position": {
                        "LatLng": "37.2222°, 127.2222°",
                        "accuracyMeters": 5,
                        "source": "CELL",
                        "timestamp": "2026-05-01T03:05:00Z",
                    }
                },
            ],
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            and_path = Path(tmpdir) / "cell_defense.json"
            and_path.write_text(json.dumps(android_payload), encoding="utf-8")

            # Use max_accuracy_meters=10 so GPS(15m) stays in Tier 3 alongside CELL(5m)
            idx_t3 = mc.detect_and_parse(str(and_path), max_accuracy_meters=10.0)
            self.assertEqual(idx_t3.stats.ignored_non_location, 2)
            self.assertEqual(idx_t3.stats.skipped_segments, 0)
            self.assertEqual(idx_t3.stats.high_precision_points, 0)
            self.assertEqual(idx_t3.stats.visits, 1)

            # Even with default max_accuracy_meters=65, CELL(5m) must NOT enter Tier 1
            idx_def = mc.detect_and_parse(str(and_path), max_accuracy_meters=65.0)
            # Only the 2 GPS(15m) points qualify for Tier 1; all 3 CELL/CELL_TOWER/CELLULAR points excluded
            self.assertEqual(idx_def.stats.high_precision_points, 2)

            # Inside visit at exact CELL/CELL_TOWER/CELLULAR timestamps -> TIER2_VISIT MUST win!
            for ts_iso in ("2026-05-01T01:20:00Z", "2026-05-01T01:30:00Z", "2026-05-01T01:40:00Z"):
                with self.subTest(visit_ts=ts_iso):
                    res = mc.match_photo(
                        idx_def,
                        {"id": "v_check", "capture_time_cocoa": _utc_iso_to_cocoa(ts_iso)},
                        tz_offset_sec=0,
                        clock_drift_sec=0,
                    )
                    self.assertEqual(res.tier, "TIER2_VISIT")
                    self.assertAlmostEqual(res.lat, 37.4923, places=6)
                    self.assertAlmostEqual(res.lon, 127.0142, places=6)

            # Outside visit in Tier 3 (idx_t3): GPS(15m) beats CELL(5m) on equal timestamp (both orderings)
            res_eq1 = mc.match_photo(
                idx_t3, {"id": "eq1", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T03:00:00Z")}, 0, 0
            )
            self.assertEqual(res_eq1.tier, "TIER3_PATH_INTERP")
            self.assertAlmostEqual(res_eq1.lat, 37.5555, places=6)
            self.assertAlmostEqual(res_eq1.lon, 127.5555, places=6)

            res_eq2 = mc.match_photo(
                idx_t3, {"id": "eq2", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T03:05:00Z")}, 0, 0
            )
            self.assertEqual(res_eq2.tier, "TIER3_PATH_INTERP")
            self.assertAlmostEqual(res_eq2.lat, 37.6666, places=6)
            self.assertAlmostEqual(res_eq2.lon, 127.6666, places=6)

            # 2) Legacy Records.json locations[] with source="CELL" excluded from Tier 1 and demoted in Tier 3
            legacy_payload = {
                "locations": [
                    {
                        "latitudeE7": 379000000,
                        "longitudeE7": 1279000000,
                        "accuracy": 5,
                        "source": "CELL",
                        "timestamp": "2026-05-01T04:00:00Z",
                    },
                    {
                        "latitudeE7": 375100000,
                        "longitudeE7": 1270200000,
                        "accuracy": 15,
                        "source": "GPS",
                        "timestamp": "2026-05-01T04:00:00Z",
                    },
                    {
                        "latitudeE7": 378000000,
                        "longitudeE7": 1278000000,
                        "accuracy": 5,
                        "source": "CELLULAR",
                        "timestamp": "2026-05-01T04:05:00Z",
                    },
                ]
            }
            leg_path = Path(tmpdir) / "legacy_cell.json"
            leg_path.write_text(json.dumps(legacy_payload), encoding="utf-8")

            leg_idx_def = mc.detect_and_parse(str(leg_path), max_accuracy_meters=65.0)
            self.assertEqual(leg_idx_def.format_detected, "legacy_records")
            # Only the 1 GPS entry enters Tier 1; CELL & CELLULAR with accuracy=5 are excluded
            self.assertEqual(leg_idx_def.stats.high_precision_points, 1)

            leg_idx_t3 = mc.detect_and_parse(str(leg_path), max_accuracy_meters=10.0)
            self.assertEqual(leg_idx_t3.stats.high_precision_points, 0)
            res_leg_eq = mc.match_photo(
                leg_idx_t3, {"id": "leg_eq", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T04:00:00Z")}, 0, 0
            )
            self.assertEqual(res_leg_eq.tier, "TIER3_PATH_INTERP")
            self.assertAlmostEqual(res_leg_eq.lat, 37.5100, places=6)
            self.assertAlmostEqual(res_leg_eq.lon, 127.0200, places=6)

    def test_overseas_override_exif_tz_and_lrc_z_rescue(self) -> None:
        paris_timeline = {
            "semanticSegments": [
                {
                    "startTime": "2026-05-01T11:30:00Z",
                    "endTime": "2026-05-01T12:30:00Z",
                    "visit": {
                        "topCandidate": {
                            "probability": 0.98,
                            "placeLocation": {"latLng": "48.8584°, 2.2945°"},
                        }
                    },
                }
            ]
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            tl_path = Path(tmpdir) / "paris.json"
            tl_path.write_text(json.dumps(paris_timeline), encoding="utf-8")
            idx = mc.detect_and_parse(str(tl_path))

            # Camera wall-clock is 2026-05-01 14:00:00 (Paris CEST +02:00 => actual UTC 12:00:00Z)
            wall_14_cocoa = _utc_iso_to_cocoa("2026-05-01T14:00:00Z", tz_offset_sec=0)

            # Case 1: Wrong embedded OffsetTimeOriginal (+09:00 = 32400s)
            photo_wrong_kst = {
                "id": "wrong_kst",
                "filename": "PARIS_KST.CR3",
                "capture_time_cocoa": wall_14_cocoa,
                "exif_tz_offset_sec": 32400,
                "has_gps": False,
            }
            res_default = mc.match_photo(idx, photo_wrong_kst, tz_offset_sec=7200, clock_drift_sec=0, override_exif_tz=False)
            self.assertEqual(res_default.utc_iso, "2026-05-01T05:00:00Z")
            self.assertEqual(res_default.tier, "UNMATCHED")

            res_override = mc.match_photo(idx, photo_wrong_kst, tz_offset_sec=7200, clock_drift_sec=0, override_exif_tz=True)
            self.assertEqual(res_override.utc_iso, "2026-05-01T12:00:00Z")
            self.assertEqual(res_override.tier, "TIER2_VISIT")
            self.assertAlmostEqual(res_override.lat, 48.8584, places=6)
            self.assertAlmostEqual(res_override.lon, 2.2945, places=6)

            # Case 2: LrC spurious "Z" (exif_tz_offset_sec = 0)
            photo_lrc_z = {
                "id": "lrc_z",
                "filename": "PARIS_Z.CR3",
                "capture_time_cocoa": wall_14_cocoa,
                "exif_tz_offset_sec": 0,
                "has_gps": False,
            }
            res_z_default = mc.match_photo(idx, photo_lrc_z, tz_offset_sec=7200, clock_drift_sec=0, override_exif_tz=False)
            self.assertEqual(res_z_default.utc_iso, "2026-05-01T14:00:00Z")
            self.assertEqual(res_z_default.tier, "UNMATCHED")

            res_z_override = mc.match_photo(idx, photo_lrc_z, tz_offset_sec=7200, clock_drift_sec=0, override_exif_tz=True)
            self.assertEqual(res_z_override.utc_iso, "2026-05-01T12:00:00Z")
            self.assertEqual(res_z_override.tier, "TIER2_VISIT")
            self.assertAlmostEqual(res_z_override.lat, 48.8584, places=6)
            self.assertAlmostEqual(res_z_override.lon, 2.2945, places=6)

            # Case 3: End-to-end process_request with override_exif_tz=True
            resp_ok = mc.process_request(
                {
                    "schema_version": 1,
                    "timeline_path": str(tl_path),
                    "config": {
                        "tz_offset": "+02:00",
                        "clock_drift": "+00:00",
                        "override_exif_tz": True,
                    },
                    "photos": [photo_wrong_kst, photo_lrc_z],
                }
            )
            self.assertEqual(resp_ok["summary"]["tier2_visit"], 2)

            # Case 4: Non-boolean config.override_exif_tz rejected with MatcherError / IPC INVALID_INPUT
            for bad_flag in ("true", "false", 1, 0, None):
                with self.subTest(bad_override_exif_tz=bad_flag):
                    with self.assertRaises(mc.MatcherError) as ctx:
                        mc.process_request(
                            {
                                "schema_version": 1,
                                "timeline_path": str(tl_path),
                                "config": {"tz_offset": "+02:00", "override_exif_tz": bad_flag},
                                "photos": [],
                            }
                        )
                    self.assertEqual(ctx.exception.error_code, "INVALID_INPUT")

            # CLI subprocess verification for non-boolean override_exif_tz ("true")
            in_bad = Path(tmpdir) / "in_bad_override.json"
            out_bad = Path(tmpdir) / "out_bad_override.json"
            in_bad.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "timeline_path": str(tl_path),
                        "config": {"tz_offset": "+02:00", "override_exif_tz": "true"},
                        "photos": [],
                    }
                ),
                encoding="utf-8",
            )
            proc = self._run_cli(["--input", str(in_bad), "--output", str(out_bad)])
            self.assertEqual(proc.returncode, 1)
            err = json.loads(out_bad.read_text(encoding="utf-8"))
            self.assertEqual(err["status"], "error")
            self.assertEqual(err["error_code"], "INVALID_INPUT")

    def test_ios_dual_root_negative_decimal_offsets_place_location_and_corrupted_segments(self) -> None:
        segments = [
            # Visit with placeLocation directly on visit (NO topCandidate)
            {
                "startTime": "2026-05-02T01:00:00Z",
                "endTime": "2026-05-02T02:00:00Z",
                "visit": {
                    "probability": "0.88",
                    "placeLocation": "geo:35.6762,139.6503",
                },
            },
            # timelinePath with negative & decimal string durationMinutesOffsetFromStartTime
            # startTime=03:00:00Z -> "-2.5" = 02:57:30Z, "12.75" = 03:12:45Z
            {
                "startTime": "2026-05-02T03:00:00Z",
                "endTime": "2026-05-02T03:20:00Z",
                "timelinePath": [
                    {"point": "geo:35.6800,139.6600", "durationMinutesOffsetFromStartTime": "-2.5"},
                    {"point": "geo:35.7000,139.6800", "durationMinutesOffsetFromStartTime": "12.75"},
                ],
            },
            # Corrupted segments: non-dict, reversed times, missing coords, malformed timelinePath
            "corrupted_non_dict_segment",
            {
                "startTime": "2026-05-02T05:00:00Z",
                "endTime": "2026-05-02T04:00:00Z",
                "visit": {"placeLocation": "geo:35.0,139.0"},
            },
            {
                "startTime": "2026-05-02T06:00:00Z",
                "endTime": "2026-05-02T06:30:00Z",
                "visit": {"placeLocation": "invalid_coords"},
            },
            {
                "startTime": "2026-05-02T07:00:00Z",
                "endTime": "2026-05-02T07:30:00Z",
                "timelinePath": "not_a_list",
            },
        ]

        variants = [
            ("root_list", segments),
            ("dict_segments", {"segments": segments}),
            ("dict_timelineObjects", {"timelineObjects": segments}),
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            for name, payload in variants:
                with self.subTest(ios_variant=name):
                    p = Path(tmpdir) / f"ios_{name}.json"
                    p.write_text(json.dumps(payload), encoding="utf-8")
                    idx = mc.detect_and_parse(str(p))

                    self.assertEqual(idx.format_detected, "ios_location_history")
                    self.assertEqual(idx.stats.visits, 1)
                    self.assertEqual(idx.stats.path_points, 2)
                    self.assertEqual(idx.stats.skipped_segments, 4)

                    # Match visit without topCandidate
                    res_v = mc.match_photo(
                        idx, {"id": "v", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-02T01:30:00Z")}, 0, 0
                    )
                    self.assertEqual(res_v.tier, "TIER2_VISIT")
                    self.assertAlmostEqual(res_v.lat, 35.6762, places=6)
                    self.assertAlmostEqual(res_v.lon, 139.6503, places=6)

                    # Match exact negative decimal offset "-2.5" -> 02:57:30Z
                    res_neg = mc.match_photo(
                        idx, {"id": "neg", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-02T02:57:30Z")}, 0, 0
                    )
                    self.assertEqual(res_neg.tier, "TIER3_PATH_INTERP")
                    self.assertAlmostEqual(res_neg.lat, 35.6800, places=6)
                    self.assertAlmostEqual(res_neg.lon, 139.6600, places=6)

                    # Match exact decimal offset "12.75" -> 03:12:45Z
                    res_dec = mc.match_photo(
                        idx, {"id": "dec", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-02T03:12:45Z")}, 0, 0
                    )
                    self.assertEqual(res_dec.tier, "TIER3_PATH_INTERP")
                    self.assertAlmostEqual(res_dec.lat, 35.7000, places=6)
                    self.assertAlmostEqual(res_dec.lon, 139.6800, places=6)

                    # Midpoint between 02:57:30Z and 03:12:45Z (span = 915s -> midpoint = +457.5s = 03:05:07.5Z)
                    res_mid = mc.match_photo(
                        idx, {"id": "mid", "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-02T03:05:07.5Z")}, 0, 0
                    )
                    self.assertEqual(res_mid.tier, "TIER3_PATH_INTERP")
                    self.assertAlmostEqual(res_mid.lat, 35.6900, places=6)
                    self.assertAlmostEqual(res_mid.lon, 139.6700, places=6)

    def test_special_chars_paths_filenames_and_json_ipc_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            # Directory and filenames with %1, %s, 100%, quotes '/", Spanish accents, and CJK Unicode
            # (Windows NTFS forbids double quotes '"' in filesystem directory names)
            dir_name = (
                "Dir_100%_%1_%s_ó_í_ñ_'quote'_dbl_서울_東京_台北"
                if os.name == "nt"
                else 'Dir_100%_%1_%s_ó_í_ñ_\'quote\'_"dbl"_서울_東京_台北'
            )
            special_dir = Path(tmpdir) / dir_name
            special_dir.mkdir(parents=True, exist_ok=True)

            tl_path = special_dir / "Cronología_España_100%_ñ.json"
            tl_path.write_text(
                (FIXTURES_DIR / "android_timeline.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )

            in_path = special_dir / 'in_%1_%s_100%_\'ñ\'_강인모.json'
            out_path = special_dir / 'out_%1_%s_100%_\'ñ\'_강인모.json'

            photo_names = [
                "강인모_서울_東京_台北.CR3",
                "Cronología_España_100%_%1_%s_ó_í_ñ.DNG",
                'Photo_\'single\'_"double"_100%.JPG',
            ]
            req = {
                "schema_version": 1,
                "timeline_path": str(tl_path),
                "config": {
                    "tz_offset": "+09:00",
                    "clock_drift": "+00:00",
                    "max_gap_minutes": 120,
                    "max_accuracy_meters": 65,
                    "skip_existing_gps": True,
                    "dry_run": True,
                },
                "photos": [
                    {
                        "id": f"sp_{i}",
                        "filename": fname,
                        "capture_time_cocoa": _utc_iso_to_cocoa("2026-05-01T00:57:00Z", 32400),
                        "exif_tz_offset_sec": None,
                        "has_gps": False,
                    }
                    for i, fname in enumerate(photo_names)
                ],
            }
            in_path.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")

            proc = self._run_cli(["--input", str(in_path), "--output", str(out_path)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(out_path.is_file())

            data = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(data["status"], "ok")
            self.assertEqual(data["summary"]["matched_total"], 3)
            self.assertEqual([s["filename"] for s in data["samples"]], photo_names)
            for r in data["results"]:
                self.assertEqual(r["tier"], "TIER1_HIGH_PRECISION")
                self.assertAlmostEqual(r["lat"], 37.4905, places=6)
                self.assertAlmostEqual(r["lon"], 127.0110, places=6)

            leftover_tmps = [p for p in special_dir.iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftover_tmps, [])


class TestPerformanceAndMemoryBenchmark(unittest.TestCase):
    """100k-point timeline + 3k-photo matching wall-time (<5.0s) and peak memory (<80 MB) benchmark."""

    def test_benchmark_100k_points_3k_photos(self) -> None:
        base_ts = 1746057600.0  # 2025-05-01T00:00:00Z
        num_points = 100_000
        num_photos = 3_000

        photos = [
            {
                "id": str(i),
                "capture_time_cocoa": (base_ts + i * 333.0 + 5.0) - mc.UNIX_EPOCH_OFFSET,
                "exif_tz_offset_sec": None,
                "has_gps": False,
            }
            for i in range(num_photos)
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            tl_path = Path(tmpdir) / "benchmark_100k.json"
            # Stream-write 100,000 points (50k Tier 1 HP + 50k Tier 3 path) to disk
            with open(tl_path, "w", encoding="utf-8") as f:
                f.write('{"locations":[\n')
                for i in range(num_points):
                    acc = 12 if i < 50_000 else 150
                    comma = "," if i < num_points - 1 else ""
                    lat_e7 = 375000000 + (i % 1000) * 1000
                    lon_e7 = 1270000000 + (i % 1000) * 1000
                    alt = 35 + (i % 20)
                    ts_ms = int((base_ts + i * 10.0) * 1000)
                    f.write(
                        f'{{"latitudeE7":{lat_e7},"longitudeE7":{lon_e7},'
                        f'"accuracy":{acc},"altitude":{alt},"timestampMs":"{ts_ms}"}}{comma}\n'
                    )
                f.write("]}\n")

            gc.collect()
            tracemalloc.start()
            try:
                t0 = time.perf_counter()
                idx = mc.detect_and_parse(str(tl_path))
                results = [mc.match_photo(idx, p, 0, 0) for p in photos]
                elapsed_sec = time.perf_counter() - t0
                _, peak_bytes = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()

            peak_mb = peak_bytes / (1024 * 1024)
            t1_count = sum(1 for r in results if r.tier == "TIER1_HIGH_PRECISION")
            t3_count = sum(1 for r in results if r.tier == "TIER3_PATH_INTERP")

            self.assertEqual(idx.stats.high_precision_points, 50_000)
            self.assertEqual(idx.stats.path_points, num_points)
            self.assertEqual(len(results), num_photos)
            self.assertGreater(t1_count, 0)
            self.assertGreater(t3_count, 0)
            self.assertEqual(t1_count + t3_count, num_photos)

            self.assertLess(
                elapsed_sec,
                5.0,
                msg=f"100k-point + 3k-photo benchmark exceeded 5.0s: {elapsed_sec:.3f}s",
            )
            self.assertLess(
                peak_mb,
                80.0,
                msg=f"100k-point + 3k-photo benchmark exceeded 80.0 MB: {peak_mb:.2f} MB",
            )
            print(
                f"\n[BENCHMARK] 100k points + 3k photos: {elapsed_sec:.3f}s, "
                f"peak={peak_mb:.2f} MB (T1={t1_count}, T3={t3_count})"
            )


if __name__ == "__main__":
    unittest.main()
