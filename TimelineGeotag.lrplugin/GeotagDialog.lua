--[[
GeotagDialog.lua
Main Library menu dialog and catalog GPS write transaction coordinator for
TimelineGeotag.lrplugin.

Key Guarantees:
- 100% offline execution via PythonRunner.runMatcher (zero network calls).
- Safe wall-clock Cocoa epoch extraction from dateTimeOriginalISO8601 (1st priority)
  and dateTimeOriginal + LrDate.timeToUserFormat fallback (2nd priority).
- Complete LC_NUMERIC protection via LocaleSafeJson.safeToNumber / safeFormatNumber.
- Full runtime language switching preserving all dialog inputs and preview state.
- Single atomic catalog:withWriteAccessDo transaction writing only "gps" and
  "gpsAltitude" raw metadata keys.
]]

local LrApplication = import "LrApplication"
local LrBinding = import "LrBinding"
local LrDate = import "LrDate"
local LrDialogs = import "LrDialogs"
local LrFileUtils = import "LrFileUtils"
local LrFunctionContext = import "LrFunctionContext"
local LrPrefs = import "LrPrefs"
local LrProgressScope = import "LrProgressScope"
local LrTasks = import "LrTasks"
local LrView = import "LrView"

local i18n = require "i18n"
local LocaleSafeJson = require "LocaleSafeJson"
local PythonRunner = require "PythonRunner"

local bind = LrView.bind

--------------------------------------------------------------------------------
-- Constants: 38 Standard UTC Timezone Offsets (UTC-12:00 .. UTC+14:00)
--------------------------------------------------------------------------------

local TIMEZONE_OFFSETS = {
    { value = "-12:00", title = "UTC-12:00", seconds = -43200 },
    { value = "-11:00", title = "UTC-11:00", seconds = -39600 },
    { value = "-10:00", title = "UTC-10:00", seconds = -36000 },
    { value = "-09:30", title = "UTC-09:30", seconds = -34200 },
    { value = "-09:00", title = "UTC-09:00", seconds = -32400 },
    { value = "-08:00", title = "UTC-08:00", seconds = -28800 },
    { value = "-07:00", title = "UTC-07:00", seconds = -25200 },
    { value = "-06:00", title = "UTC-06:00", seconds = -21600 },
    { value = "-05:00", title = "UTC-05:00", seconds = -18000 },
    { value = "-04:00", title = "UTC-04:00", seconds = -14400 },
    { value = "-03:30", title = "UTC-03:30", seconds = -12600 },
    { value = "-03:00", title = "UTC-03:00", seconds = -10800 },
    { value = "-02:00", title = "UTC-02:00", seconds = -7200 },
    { value = "-01:00", title = "UTC-01:00", seconds = -3600 },
    { value = "+00:00", title = "UTC+00:00", seconds = 0 },
    { value = "+01:00", title = "UTC+01:00", seconds = 3600 },
    { value = "+02:00", title = "UTC+02:00", seconds = 7200 },
    { value = "+03:00", title = "UTC+03:00", seconds = 10800 },
    { value = "+03:30", title = "UTC+03:30", seconds = 12600 },
    { value = "+04:00", title = "UTC+04:00", seconds = 14400 },
    { value = "+04:30", title = "UTC+04:30", seconds = 16200 },
    { value = "+05:00", title = "UTC+05:00", seconds = 18000 },
    { value = "+05:30", title = "UTC+05:30", seconds = 19800 },
    { value = "+05:45", title = "UTC+05:45", seconds = 20700 },
    { value = "+06:00", title = "UTC+06:00", seconds = 21600 },
    { value = "+06:30", title = "UTC+06:30", seconds = 23400 },
    { value = "+07:00", title = "UTC+07:00", seconds = 25200 },
    { value = "+08:00", title = "UTC+08:00", seconds = 28800 },
    { value = "+08:45", title = "UTC+08:45", seconds = 31500 },
    { value = "+09:00", title = "UTC+09:00", seconds = 32400 },
    { value = "+09:30", title = "UTC+09:30", seconds = 34200 },
    { value = "+10:00", title = "UTC+10:00", seconds = 36000 },
    { value = "+10:30", title = "UTC+10:30", seconds = 37800 },
    { value = "+11:00", title = "UTC+11:00", seconds = 39600 },
    { value = "+12:00", title = "UTC+12:00", seconds = 43200 },
    { value = "+12:45", title = "UTC+12:45", seconds = 45900 },
    { value = "+13:00", title = "UTC+13:00", seconds = 46800 },
    { value = "+14:00", title = "UTC+14:00", seconds = 50400 },
}

local TIMEZONE_VALUE_SET = {}
local TIMEZONE_POPUP_ITEMS = {}
for i = 1, #TIMEZONE_OFFSETS do
    local entry = TIMEZONE_OFFSETS[i]
    TIMEZONE_VALUE_SET[entry.value] = true
    TIMEZONE_POPUP_ITEMS[i] = {
        title = entry.title,
        value = entry.value,
    }
end

local MATCHED_TIERS = {
    TIER1_HIGH_PRECISION = true,
    TIER2_VISIT = true,
    TIER3_PATH_INTERP = true,
}

local FORMAT_KEYS = {
    android_timeline = "Dialog/FormatAndroid",
    ios_location_history = "Dialog/FormatIos",
    legacy_records = "Dialog/FormatLegacy",
    gpx = "Dialog/FormatGpx",
}

local TIER_KEYS = {
    TIER1_HIGH_PRECISION = "Tier/TIER1_HIGH_PRECISION",
    TIER2_VISIT = "Tier/TIER2_VISIT",
    TIER3_PATH_INTERP = "Tier/TIER3_PATH_INTERP",
    SKIPPED_EXISTING_GPS = "Tier/SKIPPED_EXISTING_GPS",
    UNMATCHED = "Tier/UNMATCHED",
}

local REASON_KEYS = {
    GAP_EXCEEDED = "Tier/Reason_GAP_EXCEEDED",
    NO_CAPTURE_TIME = "Tier/Reason_NO_CAPTURE_TIME",
    NO_TIMELINE_DATA = "Tier/Reason_NO_TIMELINE_DATA",
    OUT_OF_RANGE = "Tier/Reason_OUT_OF_RANGE",
}

local WRITE_YIELD_INTERVAL = 25
local WRITE_CAPTION_INTERVAL = 20

--------------------------------------------------------------------------------
-- General Helpers (Locale-Safe, Zero Direct tonumber / Float Format)
--------------------------------------------------------------------------------

local function trimString(s)
    if type(s) ~= "string" then
        return ""
    end
    local trimmed = string.match(s, "^%s*(.-)%s*$")
    return trimmed or ""
end

local function isFiniteNumber(n)
    return type(n) == "number"
        and n == n
        and n ~= math.huge
        and n ~= -math.huge
end

local function parseUserNumber(rawVal)
    if type(rawVal) == "number" then
        if isFiniteNumber(rawVal) then
            return rawVal
        end
        return nil
    end
    if type(rawVal) ~= "string" then
        return nil
    end
    local s = trimString(rawVal)
    if s == "" then
        return nil
    end
    -- Normalize comma decimal input (e.g. European "120,5") before safe parsing
    local normalized = string.gsub(s, ",", ".")
    return LocaleSafeJson.safeToNumber(normalized)
end

local function detectDefaultTimezoneOffset()
    local ok, offsetSec = pcall(LrDate.timeZone)
    if not ok or not isFiniteNumber(offsetSec) then
        return "+00:00"
    end
    local bestValue = "+00:00"
    local bestDiff = math.huge
    for i = 1, #TIMEZONE_OFFSETS do
        local entry = TIMEZONE_OFFSETS[i]
        local diff = math.abs(entry.seconds - offsetSec)
        if diff < bestDiff then
            bestDiff = diff
            bestValue = entry.value
        end
    end
    return bestValue
end

local function buildLanguageItems(locale)
    local items = {}
    for i = 1, #i18n.LANGUAGE_OPTIONS do
        local opt = i18n.LANGUAGE_OPTIONS[i]
        local title = opt.title
        if opt.value == "auto" then
            title = i18n.t(locale, "Prefs/LanguageAuto")
        end
        items[#items + 1] = {
            title = title,
            value = opt.value,
        }
    end
    return items
end

-- Validate camera clock drift string matching python/matcher_cli.py contract
local function validateClockDrift(rawStr)
    local s = trimString(rawStr)
    if s == "" or s == "0" or s == "+0" or s == "-0" then
        return true, "00:00"
    end

    local signStr, hStr, mStr, sStr = string.match(s, "^([+-]?)(%d+):(%d%d):(%d%d)$")
    if hStr and mStr and sStr then
        if #hStr < 1 or #hStr > 2 then
            return false, nil
        end
        local hh = LocaleSafeJson.safeToNumber(hStr)
        local mm = LocaleSafeJson.safeToNumber(mStr)
        local ss = LocaleSafeJson.safeToNumber(sStr)
        if not (hh and mm and ss) or mm >= 60 or ss >= 60 then
            return false, nil
        end
        local total = hh * 3600 + mm * 60 + ss
        if total > 86400 then
            return false, nil
        end
        local prefix = (signStr == "-" or signStr == "+") and signStr or ""
        return true, prefix .. hStr .. ":" .. mStr .. ":" .. sStr
    end

    local mSign, minStr, secStr = string.match(s, "^([+-]?)(%d+):(%d%d)$")
    if minStr and secStr then
        if #minStr < 1 or #minStr > 4 then
            return false, nil
        end
        local mm = LocaleSafeJson.safeToNumber(minStr)
        local ss = LocaleSafeJson.safeToNumber(secStr)
        if not (mm and ss) or ss >= 60 then
            return false, nil
        end
        local total = mm * 60 + ss
        if total > 86400 then
            return false, nil
        end
        local prefix = (mSign == "-" or mSign == "+") and mSign or ""
        return true, prefix .. minStr .. ":" .. secStr
    end

    return false, nil
end

local function computeFingerprint(data)
    return table.concat({
        trimString(data.timelinePath),
        tostring(data.scope or ""),
        tostring(data.tzOffset or ""),
        tostring(data.overrideExifTz == true),
        trimString(data.clockDrift),
        trimString(tostring(data.maxGapMinutes or "")),
        trimString(tostring(data.maxAccuracyMeters or "")),
        tostring(data.skipExistingGps == true),
    }, "\31")
end

--------------------------------------------------------------------------------
-- Photo Capture Time & Metadata Extraction (Section 1.1)
--------------------------------------------------------------------------------

local function hasValidGps(gps)
    return type(gps) == "table"
        and type(gps.latitude) == "number"
        and type(gps.longitude) == "number"
        and gps.latitude == gps.latitude
        and gps.longitude == gps.longitude
end

-- Extract wall-clock Cocoa seconds, optional EXIF tz offset (seconds), and
-- wall-clock display string ("YYYY-MM-DD HH:MM:SS").
local function extractCaptureTime(meta)
    if type(meta) ~= "table" then
        return nil, nil, nil
    end

    -- Priority 1: dateTimeOriginalISO8601 (OS timezone & DST isolated)
    local iso = meta.dateTimeOriginalISO8601
    if type(iso) == "string" and iso ~= "" then
        local trimmedIso = trimString(iso)
        local yS, moS, dS, hS, miS, sS, fracS, tzPart = string.match(
            trimmedIso,
            "^(%d%d%d%d)%-(%d%d)%-(%d%d)[T ](%d%d):(%d%d):(%d%d)(%.?%d*)(.*)$"
        )
        if yS then
            local y = LocaleSafeJson.safeToNumber(yS)
            local mo = LocaleSafeJson.safeToNumber(moS)
            local d = LocaleSafeJson.safeToNumber(dS)
            local h = LocaleSafeJson.safeToNumber(hS)
            local mi = LocaleSafeJson.safeToNumber(miS)
            local s = LocaleSafeJson.safeToNumber(sS)
            if y and mo and d and h and mi and s then
                local frac = 0
                if type(fracS) == "string" and #fracS > 1 and string.sub(fracS, 1, 1) == "." then
                    local parsedFrac = LocaleSafeJson.safeToNumber("0" .. fracS)
                    if parsedFrac then
                        frac = parsedFrac
                    end
                end

                local okTime, baseCocoa = pcall(LrDate.timeFromComponents, y, mo, d, h, mi, s, 0)
                if okTime and isFiniteNumber(baseCocoa) then
                    local wallCocoa = baseCocoa + frac
                    local exifTzSec = nil
                    local tzClean = trimString(tzPart or "")
                    if tzClean == "Z" or tzClean == "z" then
                        exifTzSec = 0
                    elseif tzClean ~= "" then
                        local tzSign, tzHS, tzMS = string.match(tzClean, "^([+-])(%d%d):?(%d%d)$")
                        if tzSign and tzHS and tzMS then
                            local tzh = LocaleSafeJson.safeToNumber(tzHS)
                            local tzm = LocaleSafeJson.safeToNumber(tzMS)
                            if tzh and tzm and tzh <= 23 and tzm <= 59 then
                                local sign = (tzSign == "-") and -1 or 1
                                exifTzSec = sign * (tzh * 3600 + tzm * 60)
                            end
                        end
                    end

                    local display = string.format("%04d-%02d-%02d %02d:%02d:%02d", y, mo, d, h, mi, s)
                    return wallCocoa, exifTzSec, display
                end
            end
        end
    end

    -- Priority 2: numeric dateTimeOriginal via LrDate.timeToUserFormat wall-clock fallback.
    -- LrC encodes EXIF dateTimeOriginal using the host OS local timezone into Cocoa UTC seconds,
    -- so isGMT = false is the exact mathematical inverse that recovers the camera wall-clock
    -- string and cancels the host OS offset before timeFromComponents(..., 0).
    local rawTime = meta.dateTimeOriginal
    if isFiniteNumber(rawTime) then
        local okFmt, wallStr = pcall(LrDate.timeToUserFormat, rawTime, "%Y-%m-%d %H:%M:%S", false)
        if okFmt and type(wallStr) == "string" then
            local yS, moS, dS, hS, miS, sS = string.match(
                wallStr,
                "^(%d%d%d%d)%-(%d%d)%-(%d%d) (%d%d):(%d%d):(%d%d)$"
            )
            if yS then
                local y = LocaleSafeJson.safeToNumber(yS)
                local mo = LocaleSafeJson.safeToNumber(moS)
                local d = LocaleSafeJson.safeToNumber(dS)
                local h = LocaleSafeJson.safeToNumber(hS)
                local mi = LocaleSafeJson.safeToNumber(miS)
                local s = LocaleSafeJson.safeToNumber(sS)
                if y and mo and d and h and mi and s then
                    local frac = rawTime - math.floor(rawTime)
                    local okTime, baseCocoa = pcall(LrDate.timeFromComponents, y, mo, d, h, mi, s, 0)
                    if okTime and isFiniteNumber(baseCocoa) then
                        return baseCocoa + frac, nil, wallStr
                    end
                end
            end
        end
    end

    return nil, nil, nil
end

local function buildScopeInfo(photoList, rawMetaMap, fmtMetaMap)
    local stillPhotos = {}
    local photoById = {}
    local filenameById = {}
    local recordById = {}
    local videoCount = 0
    local existingGpsCount = 0
    local minCocoa = nil
    local maxCocoa = nil
    local minDisplay = nil
    local maxDisplay = nil

    for i = 1, #photoList do
        local photo = photoList[i]
        local meta = rawMetaMap[photo] or {}
        if meta.isVideo == true then
            videoCount = videoCount + 1
        else
            local idStr = tostring(photo.localIdentifier)
            local fmtMeta = fmtMetaMap[photo] or {}
            local filename = (type(fmtMeta.fileName) == "string" and fmtMeta.fileName ~= "")
                and fmtMeta.fileName
                or idStr
            local wallCocoa, exifTzSec, wallDisplay = extractCaptureTime(meta)
            local hasGps = hasValidGps(meta.gps)

            if hasGps then
                existingGpsCount = existingGpsCount + 1
            end

            if wallCocoa ~= nil and wallDisplay ~= nil then
                if minCocoa == nil or wallCocoa < minCocoa then
                    minCocoa = wallCocoa
                    minDisplay = wallDisplay
                end
                if maxCocoa == nil or wallCocoa > maxCocoa then
                    maxCocoa = wallCocoa
                    maxDisplay = wallDisplay
                end
            end

            local rec = {
                id = idStr,
                filename = filename,
                capture_time_cocoa = wallCocoa,
                exif_tz_offset_sec = exifTzSec,
                has_gps = hasGps,
            }
            stillPhotos[#stillPhotos + 1] = rec
            photoById[idStr] = photo
            filenameById[idStr] = filename
            recordById[idStr] = rec
        end
    end

    return {
        rawTotalCount = #photoList,
        stillPhotos = stillPhotos,
        stillCount = #stillPhotos,
        videoCount = videoCount,
        existingGpsCount = existingGpsCount,
        minDisplay = minDisplay,
        maxDisplay = maxDisplay,
        photoById = photoById,
        filenameById = filenameById,
        recordById = recordById,
    }
end

local function recountExistingGps(scopeInfo)
    local count = 0
    for i = 1, #scopeInfo.stillPhotos do
        if scopeInfo.stillPhotos[i].has_gps then
            count = count + 1
        end
    end
    scopeInfo.existingGpsCount = count
end

local function buildPhotosPayload(scopeInfo)
    if scopeInfo.stillCount == 0 then
        return LocaleSafeJson.emptyArray()
    end

    local items = {}
    for i = 1, scopeInfo.stillCount do
        local rec = scopeInfo.stillPhotos[i]
        items[i] = {
            id = rec.id,
            filename = rec.filename,
            capture_time_cocoa = (rec.capture_time_cocoa ~= nil)
                and rec.capture_time_cocoa
                or LocaleSafeJson.null,
            exif_tz_offset_sec = (rec.exif_tz_offset_sec ~= nil)
                and rec.exif_tz_offset_sec
                or LocaleSafeJson.null,
            has_gps = rec.has_gps == true,
        }
    end
    return items
end

--------------------------------------------------------------------------------
-- Localized Formatting Helpers
--------------------------------------------------------------------------------

local function formatScopeSummaryText(locale, scopeInfo)
    if scopeInfo.videoCount > 0 then
        return i18n.t(locale, "Dialog/PhotoSummary", {
            photos = scopeInfo.stillCount,
            videos = scopeInfo.videoCount,
        })
    end
    return i18n.t(locale, "Dialog/PhotoSummaryNoVideos", {
        photos = scopeInfo.stillCount,
    })
end

local function formatCaptureRangeText(locale, scopeInfo)
    if scopeInfo.minDisplay and scopeInfo.maxDisplay then
        return i18n.t(locale, "Dialog/CaptureRangeValue", {
            start = scopeInfo.minDisplay,
            ["end"] = scopeInfo.maxDisplay,
        })
    end
    return i18n.t(locale, "Dialog/CaptureRangeUnknown")
end

local function formatExistingGpsText(locale, scopeInfo)
    return i18n.t(locale, "Dialog/ExistingGpsCount", {
        count = scopeInfo.existingGpsCount,
    })
end

local function formatVideoNoteText(locale, scopeInfo)
    if scopeInfo.videoCount > 0 then
        return i18n.t(locale, "Dialog/VideoExcludedNote", {
            count = scopeInfo.videoCount,
        })
    end
    return ""
end

local function formatSampleLine(locale, sample)
    local fname = tostring(sample.filename or sample.id or "")
    local tierCode = tostring(sample.tier or "UNMATCHED")
    local tierKey = TIER_KEYS[tierCode] or "Tier/UNMATCHED"
    local tierLabel = i18n.t(locale, tierKey)

    if MATCHED_TIERS[tierCode] and isFiniteNumber(sample.lat) and isFiniteNumber(sample.lon) then
        local latStr = LocaleSafeJson.safeFormatNumber(sample.lat, 6)
        local lonStr = LocaleSafeJson.safeFormatNumber(sample.lon, 6)
        local utcStr = tostring(sample.utc_iso or "")
        if isFiniteNumber(sample.alt) then
            local altStr = LocaleSafeJson.safeFormatNumber(sample.alt, 1)
            return i18n.t(locale, "Dialog/SampleLineMatchedAlt", {
                filename = fname,
                tier = tierLabel,
                lat = latStr,
                lon = lonStr,
                alt = altStr,
                utc = utcStr,
            })
        end
        return i18n.t(locale, "Dialog/SampleLineMatched", {
            filename = fname,
            tier = tierLabel,
            lat = latStr,
            lon = lonStr,
            utc = utcStr,
        })
    elseif tierCode == "SKIPPED_EXISTING_GPS" then
        return i18n.t(locale, "Dialog/SampleLineSkipped", {
            filename = fname,
            tier = tierLabel,
        })
    else
        local reasonCode = sample.reason
        local reasonKey = (type(reasonCode) == "string") and REASON_KEYS[reasonCode] or nil
        local reasonLabel = reasonKey and i18n.t(locale, reasonKey) or tostring(reasonCode or "")
        return i18n.t(locale, "Dialog/SampleLineUnmatched", {
            filename = fname,
            tier = tierLabel,
            reason = reasonLabel,
        })
    end
end

local function renderPreviewFields(locale, state, props)
    local res = state.lastPreviewResult
    if type(res) ~= "table" then
        props.previewFormatText = ""
        props.previewTimelineStatsText = ""
        props.previewSummaryTotalText = ""
        props.previewSummaryTierText = ""
        props.previewSamplesText = ""
        if state.previewIsStale then
            props.previewNoticeText = i18n.t(locale, "Dialog/PreviewStaleNotice")
        else
            props.previewNoticeText = i18n.t(locale, "Dialog/NoPreviewYet")
        end
        return
    end

    local fmtCode = tostring(res.format_detected or "")
    local fmtKey = FORMAT_KEYS[fmtCode] or "Dialog/FormatUnknown"
    props.previewFormatText = i18n.t(locale, "Dialog/FormatDetectedLabel")
        .. " "
        .. i18n.t(locale, fmtKey)

    local tStats = res.timeline_stats or {}
    props.previewTimelineStatsText = i18n.t(locale, "Dialog/TimelineStats", {
        hp = tStats.high_precision_points or 0,
        visits = tStats.visits or 0,
        path = tStats.path_points or 0,
        skipped = tStats.skipped_segments or 0,
    })

    local summary = res.summary or {}
    props.previewSummaryTotalText = i18n.t(locale, "Dialog/SummaryTotal", {
        total = summary.total or 0,
        matched = summary.matched_total or 0,
        skipped = summary.skipped_existing_gps or 0,
        unmatched = summary.unmatched or 0,
    })

    props.previewSummaryTierText = i18n.t(locale, "Dialog/SummaryByTier", {
        t1 = summary.tier1_high_precision or 0,
        t2 = summary.tier2_visit or 0,
        t3 = summary.tier3_path_interp or 0,
    })

    local lines = {}
    local samples = res.samples
    if type(samples) == "table" and #samples > 0 then
        local limit = #samples
        if limit > 5 then
            limit = 5
        end
        for i = 1, limit do
            lines[i] = formatSampleLine(locale, samples[i])
        end
    end
    props.previewSamplesText = table.concat(lines, "\n")

    if state.previewIsStale then
        props.previewNoticeText = i18n.t(locale, "Dialog/PreviewStaleNotice")
    else
        props.previewNoticeText = ""
    end
end

local function translateEngineError(locale, result, errMsg, state)
    local code = (type(result) == "table" and type(result.error_code) == "string")
        and result.error_code
        or ""
    local detail = (type(result) == "table" and type(result.error_message) == "string" and result.error_message ~= "")
        and result.error_message
        or tostring(errMsg or "")
    local errPath = (type(result) == "table" and type(result.path) == "string" and result.path ~= "" and result.path)
        or (type(result) == "table" and type(result.details) == "table" and type(result.details.path) == "string" and result.details.path)
        or ""

    if code == "BINARY_QUARANTINED" then
        return i18n.t(locale, "Error/BinaryQuarantined", { path = errPath })
    elseif code == "BINARY_PERMISSION_DENIED" then
        return i18n.t(locale, "Error/BinaryPermissionDenied", { path = errPath })
    elseif code == "SCRIPT_NOT_FOUND" then
        return i18n.t(locale, "Error/MatcherScriptMissing")
    elseif code == "PYTHON_NOT_FOUND" then
        return i18n.t(locale, "Error/PythonNotFound")
    elseif code == "TEMP_WRITE_ERROR" then
        return i18n.t(locale, "Error/TempFileError")
    elseif code == "INVALID_CLOCK_DRIFT" then
        return i18n.t(locale, "Error/InvalidClockDrift", { value = tostring(state.clockDrift or "") })
    elseif code == "INVALID_TZ_OFFSET" then
        return i18n.t(locale, "Error/InvalidTzOffset", { value = tostring(state.tzOffset or "") })
    elseif code == "FILE_NOT_FOUND" then
        return i18n.t(locale, "Error/FileNotFound", { path = tostring(state.timelinePath or "") })
    elseif code == "UNSUPPORTED_FORMAT" then
        return i18n.t(locale, "Error/UnsupportedFormat")
    elseif code == "PARSE_ERROR" then
        return i18n.t(locale, "Error/ParseError", { detail = detail })
    elseif code == "INVALID_INPUT" or code == "ENCODE_ERROR" then
        return i18n.t(locale, "Error/InvalidInput", { detail = detail })
    elseif code == "OUTPUT_PARSE_ERROR" or code == "NO_OUTPUT" then
        return i18n.t(locale, "Error/InvalidEngineOutput", { detail = detail })
    elseif code == "PYTHON_EXIT_ERROR" then
        local exitCode = (type(result) == "table" and result.exit_code ~= nil)
            and tostring(result.exit_code)
            or "1"
        return i18n.t(locale, "Error/EngineExecutionFailed", {
            code = exitCode,
            detail = detail,
        })
    end

    return i18n.t(locale, "Error/Unknown", { detail = detail })
end

--------------------------------------------------------------------------------
-- Export Guide Modal Dialog
--------------------------------------------------------------------------------

local function showExportGuideDialog(locale)
    local f = LrView.osFactory()
    local contents = f:column {
        spacing = f:control_spacing(),
        fill_horizontal = 1,

        f:static_text {
            title = i18n.t(locale, "Guide/Notice"),
            width_in_chars = 66,
            height_in_lines = 4,
            fill_horizontal = 1,
        },

        f:group_box {
            title = i18n.t(locale, "Guide/AndroidTitle"),
            fill_horizontal = 1,
            f:static_text {
                title = i18n.t(locale, "Guide/AndroidPath"),
                width_in_chars = 64,
                height_in_lines = 4,
                fill_horizontal = 1,
            },
        },

        f:group_box {
            title = i18n.t(locale, "Guide/IosTitle"),
            fill_horizontal = 1,
            f:static_text {
                title = i18n.t(locale, "Guide/IosPath"),
                width_in_chars = 64,
                height_in_lines = 4,
                fill_horizontal = 1,
            },
        },

        f:group_box {
            title = i18n.t(locale, "Guide/LegacyGpxTitle"),
            fill_horizontal = 1,
            f:static_text {
                title = i18n.t(locale, "Guide/LegacyGpxPath"),
                width_in_chars = 64,
                height_in_lines = 3,
                fill_horizontal = 1,
            },
        },
    }

    LrDialogs.presentModalDialog({
        title = i18n.t(locale, "Guide/Title"),
        contents = contents,
        actionVerb = i18n.t(locale, "Dialog/CloseButton"),
        cancelVerb = "< exclude >",
    })
end

--------------------------------------------------------------------------------
-- Main Dialog Presentation (Supports Instant Locale Reopen Loop)
--------------------------------------------------------------------------------

local function presentSingleDialog(state, scopes, catalog, prefs)
    local locale = i18n.resolveLocale(state.languagePref)
    local dialogResult = nil

    LrFunctionContext.callWithContext("TimelineGeotag.DialogSession", function(dlgContext)
        local dialogClosed = false
        dlgContext:addCleanupHandler(function()
            dialogClosed = true
        end)

        local f = LrView.osFactory()
        local props = LrBinding.makePropertyTable(dlgContext)

        props.languagePref = state.languagePref
        props.scope = state.scope
        props.timelinePath = state.timelinePath
        props.tzOffset = state.tzOffset
        props.overrideExifTz = state.overrideExifTz
        props.clockDrift = state.clockDrift
        props.maxGapMinutes = state.maxGapMinutes
        props.maxAccuracyMeters = state.maxAccuracyMeters
        props.skipExistingGps = state.skipExistingGps

        props.isBusy = false
        props.notBusy = true

        props.statusText = state.statusText or i18n.t(locale, "Status/Ready")
        props.scopeSummaryText = ""
        props.captureRangeText = ""
        props.existingGpsText = ""
        props.videoNoteText = ""

        props.previewNoticeText = ""
        props.previewFormatText = ""
        props.previewTimelineStatsText = ""
        props.previewSummaryTotalText = ""
        props.previewSummaryTierText = ""
        props.previewSamplesText = ""

        local function getActiveScopeInfo()
            if props.scope == "all" then
                return scopes.all
            end
            return scopes.selected
        end

        local function setBusy(busy)
            props.isBusy = busy == true
            props.notBusy = not (busy == true)
        end

        local function refreshScopeDisplay()
            local info = getActiveScopeInfo()
            props.scopeSummaryText = formatScopeSummaryText(locale, info)
            props.captureRangeText = formatCaptureRangeText(locale, info)
            props.existingGpsText = formatExistingGpsText(locale, info)
            props.videoNoteText = formatVideoNoteText(locale, info)
        end

        local function syncStateAndCheckStale()
            state.scope = props.scope
            state.timelinePath = props.timelinePath
            state.tzOffset = props.tzOffset
            state.overrideExifTz = props.overrideExifTz
            state.clockDrift = props.clockDrift
            state.maxGapMinutes = props.maxGapMinutes
            state.maxAccuracyMeters = props.maxAccuracyMeters
            state.skipExistingGps = props.skipExistingGps

            if state.lastPreviewFingerprint ~= nil then
                local currentFp = computeFingerprint(props)
                if currentFp ~= state.lastPreviewFingerprint then
                    state.lastPreviewResult = nil
                    state.lastPreviewFingerprint = nil
                    state.previewIsStale = true
                    renderPreviewFields(locale, state, props)
                end
            end
        end

        refreshScopeDisplay()
        renderPreviewFields(locale, state, props)

        -- Observe parameter changes to keep state synced and invalidate stale preview
        local paramKeys = {
            "scope",
            "timelinePath",
            "tzOffset",
            "overrideExifTz",
            "clockDrift",
            "maxGapMinutes",
            "maxAccuracyMeters",
            "skipExistingGps",
        }
        for i = 1, #paramKeys do
            local watchKey = paramKeys[i]
            props:addObserver(watchKey, function()
                if watchKey == "scope" then
                    refreshScopeDisplay()
                end
                syncStateAndCheckStale()
            end)
        end

        local function validateInputsAndPersist()
            local pathStr = trimString(props.timelinePath)
            if pathStr == "" then
                return nil, i18n.t(locale, "Error/NoTimelineFile")
            end
            if LrFileUtils.exists(pathStr) ~= "file" then
                return nil, i18n.t(locale, "Error/FileNotFound", { path = pathStr })
            end

            local scopeInfo = getActiveScopeInfo()
            if scopeInfo.stillCount == 0 then
                return nil, i18n.t(locale, "Error/OnlyVideosSelected")
            end

            local tzStr = tostring(props.tzOffset or "")
            if not TIMEZONE_VALUE_SET[tzStr] then
                return nil, i18n.t(locale, "Error/InvalidTzOffset", { value = tzStr })
            end

            local driftOk, normalizedDrift = validateClockDrift(props.clockDrift)
            if not driftOk then
                return nil, i18n.t(locale, "Error/InvalidClockDrift", {
                    value = tostring(props.clockDrift or ""),
                })
            end

            local gapNum = parseUserNumber(props.maxGapMinutes)
            if not gapNum or gapNum < 1 or gapNum > 1440 then
                return nil, i18n.t(locale, "Error/InvalidMaxGap")
            end

            local accNum = parseUserNumber(props.maxAccuracyMeters)
            if not accNum or accNum < 1 or accNum > 1000 then
                return nil, i18n.t(locale, "Error/InvalidMaxAccuracy")
            end

            -- Persist validated preferences for future sessions
            prefs.lastTimelinePath = pathStr
            prefs.tzOffset = tzStr
            prefs.overrideExifTz = props.overrideExifTz == true
            prefs.clockDrift = normalizedDrift
            prefs.maxGapMinutes = gapNum
            prefs.maxAccuracyMeters = accNum
            prefs.skipExistingGps = props.skipExistingGps == true

            return {
                timelinePath = pathStr,
                scopeInfo = scopeInfo,
                tzOffset = tzStr,
                overrideExifTz = props.overrideExifTz == true,
                clockDrift = normalizedDrift,
                maxGapMinutes = gapNum,
                maxAccuracyMeters = accNum,
                skipExistingGps = props.skipExistingGps == true,
                fingerprint = computeFingerprint(props),
            }, nil
        end

        local function buildRequestPayload(validated, dryRunFlag)
            return {
                schema_version = 1,
                timeline_path = validated.timelinePath,
                config = {
                    tz_offset = validated.tzOffset,
                    override_exif_tz = validated.overrideExifTz == true,
                    clock_drift = validated.clockDrift,
                    max_gap_minutes = validated.maxGapMinutes,
                    max_accuracy_meters = validated.maxAccuracyMeters,
                    skip_existing_gps = validated.skipExistingGps,
                    dry_run = dryRunFlag == true,
                },
                photos = buildPhotosPayload(validated.scopeInfo),
            }
        end

        local function onBrowseTimelineFile()
            if props.isBusy then
                return
            end
            local chosen = LrDialogs.runOpenPanel({
                title = i18n.t(locale, "Dialog/FileDialogTitle"),
                canChooseFiles = true,
                canChooseDirectories = false,
                allowsMultipleSelection = false,
                fileTypes = { "json", "gpx" },
            })
            if type(chosen) == "table" and chosen[1] and chosen[1] ~= "" then
                props.timelinePath = chosen[1]
            end
        end

        local function onPreviewAction()
            if props.isBusy or dialogClosed then
                return
            end
            setBusy(true)
            props.statusText = i18n.t(locale, "Status/RunningPreview")
            state.statusText = props.statusText

            LrTasks.startAsyncTask(function()
                local okTask, taskErr = LrTasks.pcall(function()
                    if dialogClosed then
                        return
                    end
                    local validated, valErr = validateInputsAndPersist()
                    if dialogClosed then
                        return
                    end
                    if not validated then
                        props.statusText = valErr
                        state.statusText = valErr
                        LrDialogs.message(i18n.t(locale, "Error/Title"), valErr, "warning")
                        return
                    end

                    local payload = buildRequestPayload(validated, true)
                    local result, runErr = PythonRunner.runMatcher(payload, prefs)
                    if dialogClosed then
                        return
                    end
                    if type(result) ~= "table" or result.status ~= "ok" then
                        local msg = translateEngineError(locale, result, runErr, state)
                        props.statusText = msg
                        state.statusText = msg
                        LrDialogs.message(i18n.t(locale, "Error/Title"), msg, "critical")
                        return
                    end

                    state.lastPreviewResult = result
                    state.lastPreviewFingerprint = validated.fingerprint
                    state.previewIsStale = false
                    renderPreviewFields(locale, state, props)

                    local summary = result.summary or {}
                    local matchedTotal = summary.matched_total or 0
                    local totalCount = summary.total or 0
                    if matchedTotal > 0 then
                        props.statusText = i18n.t(locale, "Status/PreviewComplete", {
                            matched = matchedTotal,
                            total = totalCount,
                        })
                    else
                        props.statusText = i18n.t(locale, "Status/PreviewZeroMatched")
                    end
                    state.statusText = props.statusText
                end)

                if not okTask and not dialogClosed then
                    local msg = i18n.t(locale, "Error/Unknown", { detail = tostring(taskErr) })
                    props.statusText = msg
                    state.statusText = msg
                    LrDialogs.message(i18n.t(locale, "Error/Title"), msg, "critical")
                end
                if not dialogClosed then
                    setBusy(false)
                end
            end)
        end

        local function onApplyAction()
            if props.isBusy or dialogClosed then
                return
            end
            setBusy(true)
            props.statusText = i18n.t(locale, "Status/RunningApply")
            state.statusText = props.statusText

            LrTasks.startAsyncTask(function()
                local okTask, taskErr = LrTasks.pcall(function()
                    if dialogClosed then
                        return
                    end
                    local validated, valErr = validateInputsAndPersist()
                    if dialogClosed then
                        return
                    end
                    if not validated then
                        props.statusText = valErr
                        state.statusText = valErr
                        LrDialogs.message(i18n.t(locale, "Error/Title"), valErr, "warning")
                        return
                    end

                    local result = nil
                    if type(state.lastPreviewResult) == "table"
                        and state.lastPreviewFingerprint == validated.fingerprint
                    then
                        result = state.lastPreviewResult
                    else
                        local payload = buildRequestPayload(validated, false)
                        local runRes, runErr = PythonRunner.runMatcher(payload, prefs)
                        if dialogClosed then
                            return
                        end
                        if type(runRes) ~= "table" or runRes.status ~= "ok" then
                            local msg = translateEngineError(locale, runRes, runErr, state)
                            props.statusText = msg
                            state.statusText = msg
                            LrDialogs.message(i18n.t(locale, "Error/Title"), msg, "critical")
                            return
                        end
                        result = runRes
                        state.lastPreviewResult = result
                        state.lastPreviewFingerprint = validated.fingerprint
                        state.previewIsStale = false
                        renderPreviewFields(locale, state, props)
                    end

                    local scopeInfo = validated.scopeInfo
                    local rawResults = type(result.results) == "table" and result.results or {}
                    local writable = {}
                    for i = 1, #rawResults do
                        local m = rawResults[i]
                        if type(m) == "table"
                            and MATCHED_TIERS[m.tier]
                            and isFiniteNumber(m.lat)
                            and isFiniteNumber(m.lon)
                        then
                            local idStr = tostring(m.id or "")
                            local photo = scopeInfo.photoById[idStr]
                            if photo then
                                writable[#writable + 1] = {
                                    id = idStr,
                                    photo = photo,
                                    filename = scopeInfo.filenameById[idStr] or idStr,
                                    lat = m.lat,
                                    lon = m.lon,
                                    alt = isFiniteNumber(m.alt) and m.alt or nil,
                                }
                            end
                        end
                    end

                    if dialogClosed then
                        return
                    end

                    if #writable == 0 then
                        local msg = i18n.t(locale, "Status/ApplyNothingToWrite")
                        props.statusText = msg
                        state.statusText = msg
                        LrDialogs.message(i18n.t(locale, "Dialog/ConfirmApplyTitle"), msg, "info")
                        return
                    end

                    local confirmChoice = LrDialogs.confirm(
                        i18n.t(locale, "Dialog/ConfirmApplyTitle"),
                        i18n.t(locale, "Dialog/ConfirmApplyMessage", { count = #writable }),
                        i18n.t(locale, "Dialog/OkButton"),
                        i18n.t(locale, "Dialog/CancelButton")
                    )
                    if dialogClosed then
                        return
                    end
                    if confirmChoice ~= "ok" then
                        props.statusText = i18n.t(locale, "Status/Ready")
                        state.statusText = props.statusText
                        return
                    end

                    local undoActionName = i18n.t(locale, "Dialog/UndoActionName", {
                        count = #writable,
                    })

                    local appliedCount = 0
                    local failedCount = 0
                    local wasCanceled = false
                    local writtenIds = {}
                    local writeResult = nil

                    LrFunctionContext.callWithContext("TimelineGeotag.ApplyProgress", function(progressCtx)
                        local progressScope = LrProgressScope({
                            title = i18n.t(locale, "Dialog/ProgressTitle"),
                            functionContext = progressCtx,
                        })

                        local total = #writable
                        writeResult = catalog:withWriteAccessDo(undoActionName, function()
                            for i = 1, total do
                                if progressScope:isCanceled() then
                                    wasCanceled = true
                                    break
                                end

                                local entry = writable[i]
                                progressScope:setPortionComplete(i - 1, total)
                                if i == 1 or i == total or (i % WRITE_CAPTION_INTERVAL == 0) then
                                    progressScope:setCaption(i18n.t(locale, "Dialog/ProgressCaption", {
                                        current = i,
                                        total = total,
                                        filename = entry.filename,
                                    }))
                                end

                                local okGps = LrTasks.pcall(function()
                                    entry.photo:setRawMetadata("gps", {
                                        latitude = entry.lat,
                                        longitude = entry.lon,
                                    })
                                end)

                                if okGps then
                                    if entry.alt ~= nil then
                                        LrTasks.pcall(function()
                                            entry.photo:setRawMetadata("gpsAltitude", entry.alt)
                                        end)
                                    end
                                    appliedCount = appliedCount + 1
                                    writtenIds[entry.id] = true
                                else
                                    failedCount = failedCount + 1
                                end

                                progressScope:setPortionComplete(i, total)
                                if i % WRITE_YIELD_INTERVAL == 0 then
                                    LrTasks.yield()
                                end
                            end
                        end, { timeout = 30 })

                        progressScope:done()
                    end)

                    if dialogClosed then
                        return
                    end

                    if writeResult ~= "executed" then
                        local errText = i18n.t(locale, "Error/CatalogWriteAborted", {
                            result = tostring(writeResult),
                        })
                        props.statusText = errText
                        state.statusText = errText
                        LrDialogs.message(i18n.t(locale, "Error/Title"), errText, "critical")
                        return
                    end

                    -- Reflect newly written GPS state in both scopes and invalidate cache
                    if appliedCount > 0 then
                        for idStr, _ in pairs(writtenIds) do
                            local recSel = scopes.selected.recordById[idStr]
                            if recSel then
                                recSel.has_gps = true
                            end
                            local recAll = scopes.all.recordById[idStr]
                            if recAll then
                                recAll.has_gps = true
                            end
                        end
                        recountExistingGps(scopes.selected)
                        recountExistingGps(scopes.all)
                        refreshScopeDisplay()
                        state.lastPreviewResult = nil
                        state.lastPreviewFingerprint = nil
                        state.previewIsStale = false
                    end

                    local summary = result.summary or {}
                    local skippedCount = summary.skipped_existing_gps or 0
                    local unmatchedCount = summary.unmatched or 0

                    if wasCanceled then
                        local msg = i18n.t(locale, "Status/ApplyCanceled", {
                            applied = appliedCount,
                        })
                        props.statusText = msg
                        state.statusText = msg
                        LrDialogs.message(i18n.t(locale, "Dialog/ConfirmApplyTitle"), msg, "info")
                    elseif failedCount > 0 then
                        local msg = i18n.t(locale, "Status/ApplyCompleteWithErrors", {
                            applied = appliedCount,
                            failed = failedCount,
                            skipped = skippedCount,
                            unmatched = unmatchedCount,
                        })
                        props.statusText = msg
                        state.statusText = msg
                        LrDialogs.message(i18n.t(locale, "Dialog/ConfirmApplyTitle"), msg, "warning")
                    else
                        local msg = i18n.t(locale, "Status/ApplyComplete", {
                            applied = appliedCount,
                            skipped = skippedCount,
                            unmatched = unmatchedCount,
                        })
                        props.statusText = msg
                        state.statusText = msg
                        LrDialogs.message(i18n.t(locale, "Dialog/ConfirmApplyTitle"), msg, "info")
                    end
                end)

                if not okTask and not dialogClosed then
                    local msg = i18n.t(locale, "Error/Unknown", { detail = tostring(taskErr) })
                    props.statusText = msg
                    state.statusText = msg
                    LrDialogs.message(i18n.t(locale, "Error/Title"), msg, "critical")
                end
                if not dialogClosed then
                    setBusy(false)
                end
            end)
        end

        -- Build Scope Section rows
        local scopeSectionRows = {
            title = i18n.t(locale, "Dialog/ScopeSectionTitle"),
            fill_horizontal = 1,
            spacing = f:control_spacing(),
        }

        if scopes.showScopeSelector then
            scopeSectionRows[#scopeSectionRows + 1] = f:row {
                spacing = f:label_spacing(),
                f:static_text {
                    title = i18n.t(locale, "Dialog/ScopeLabel"),
                    width = LrView.share("label_width"),
                    alignment = "right",
                },
                f:column {
                    spacing = f:control_spacing() / 2,
                    f:radio_button {
                        title = i18n.t(locale, "Dialog/ScopeSelected", {
                            count = scopes.selected.rawTotalCount,
                        }),
                        value = bind("scope"),
                        checked_value = "selected",
                        enabled = bind("notBusy"),
                    },
                    f:radio_button {
                        title = i18n.t(locale, "Dialog/ScopeAllVisible", {
                            count = scopes.all.rawTotalCount,
                        }),
                        value = bind("scope"),
                        checked_value = "all",
                        enabled = bind("notBusy"),
                    },
                },
            }
        end

        scopeSectionRows[#scopeSectionRows + 1] = f:row {
            spacing = f:label_spacing(),
            f:static_text {
                title = scopes.showScopeSelector and "" or i18n.t(locale, "Dialog/ScopeLabel"),
                width = LrView.share("label_width"),
                alignment = "right",
            },
            f:static_text {
                title = bind("scopeSummaryText"),
                fill_horizontal = 1,
                width_in_chars = 56,
            },
        }

        scopeSectionRows[#scopeSectionRows + 1] = f:row {
            spacing = f:label_spacing(),
            f:static_text {
                title = i18n.t(locale, "Dialog/CaptureRangeLabel"),
                width = LrView.share("label_width"),
                alignment = "right",
            },
            f:static_text {
                title = bind("captureRangeText"),
                fill_horizontal = 1,
                width_in_chars = 56,
            },
        }

        scopeSectionRows[#scopeSectionRows + 1] = f:row {
            spacing = f:label_spacing(),
            f:static_text {
                title = "",
                width = LrView.share("label_width"),
            },
            f:static_text {
                title = bind("existingGpsText"),
                font = "<system/small>",
                fill_horizontal = 1,
                width_in_chars = 56,
            },
        }

        if scopes.hasAnyVideos then
            scopeSectionRows[#scopeSectionRows + 1] = f:row {
                spacing = f:label_spacing(),
                f:static_text {
                    title = "",
                    width = LrView.share("label_width"),
                },
                f:static_text {
                    title = bind("videoNoteText"),
                    font = "<system/small>",
                    fill_horizontal = 1,
                    width_in_chars = 56,
                },
            }
        end

        local contents = f:column {
            bind_to_object = props,
            spacing = f:control_spacing(),
            fill_horizontal = 1,

            -- Top Language Selector Bar
            f:row {
                spacing = f:label_spacing(),
                fill_horizontal = 1,
                f:static_text {
                    title = i18n.t(locale, "Dialog/LanguageLabel"),
                    width = LrView.share("label_width"),
                    alignment = "right",
                },
                f:popup_menu {
                    value = bind("languagePref"),
                    items = buildLanguageItems(locale),
                    enabled = bind("notBusy"),
                },
                f:spacer {
                    fill_horizontal = 1,
                },
                f:push_button {
                    title = i18n.t(locale, "Dialog/ExportGuideButton"),
                    enabled = bind("notBusy"),
                    action = function()
                        showExportGuideDialog(locale)
                    end,
                },
            },

            -- 1. Target Photos Section
            f:group_box(scopeSectionRows),

            -- 2. Timeline / GPX File Section
            f:group_box {
                title = i18n.t(locale, "Dialog/FileSectionTitle"),
                fill_horizontal = 1,
                spacing = f:control_spacing(),

                f:row {
                    spacing = f:label_spacing(),
                    f:static_text {
                        title = i18n.t(locale, "Dialog/FileLabel"),
                        width = LrView.share("label_width"),
                        alignment = "right",
                    },
                    f:edit_field {
                        value = bind("timelinePath"),
                        width_in_chars = 40,
                        fill_horizontal = 1,
                        immediate = true,
                        tooltip = i18n.t(locale, "Dialog/FilePlaceholder"),
                        enabled = bind("notBusy"),
                    },
                    f:push_button {
                        title = i18n.t(locale, "Dialog/BrowseFileButton"),
                        enabled = bind("notBusy"),
                        action = onBrowseTimelineFile,
                    },
                },

                f:row {
                    spacing = f:label_spacing(),
                    f:static_text {
                        title = "",
                        width = LrView.share("label_width"),
                    },
                    f:static_text {
                        title = i18n.t(locale, "Dialog/FileFormatHint"),
                        font = "<system/small>",
                        fill_horizontal = 1,
                        width_in_chars = 56,
                        height_in_lines = 2,
                    },
                },
            },

            -- 3. Time Calibration & Matching Options Section
            f:group_box {
                title = i18n.t(locale, "Dialog/SettingsSectionTitle"),
                fill_horizontal = 1,
                spacing = f:control_spacing(),

                f:row {
                    spacing = f:label_spacing(),
                    f:static_text {
                        title = i18n.t(locale, "Dialog/TimezoneLabel"),
                        width = LrView.share("label_width"),
                        alignment = "right",
                    },
                    f:popup_menu {
                        value = bind("tzOffset"),
                        items = TIMEZONE_POPUP_ITEMS,
                        enabled = bind("notBusy"),
                    },
                },

                f:row {
                    spacing = f:label_spacing(),
                    f:static_text {
                        title = "",
                        width = LrView.share("label_width"),
                    },
                    f:static_text {
                        title = i18n.t(locale, "Dialog/TimezoneHelp"),
                        font = "<system/small>",
                        fill_horizontal = 1,
                        width_in_chars = 56,
                        height_in_lines = 2,
                    },
                },

                f:row {
                    spacing = f:label_spacing(),
                    f:static_text {
                        title = i18n.t(locale, "Dialog/OverrideExifTzLabel"),
                        width = LrView.share("label_width"),
                        alignment = "right",
                    },
                    f:checkbox {
                        title = i18n.t(locale, "Dialog/OverrideExifTzCheckbox"),
                        value = bind("overrideExifTz"),
                        enabled = bind("notBusy"),
                    },
                },

                f:row {
                    spacing = f:label_spacing(),
                    f:static_text {
                        title = "",
                        width = LrView.share("label_width"),
                    },
                    f:static_text {
                        title = i18n.t(locale, "Dialog/OverrideExifTzHelp"),
                        font = "<system/small>",
                        fill_horizontal = 1,
                        width_in_chars = 56,
                        height_in_lines = 2,
                    },
                },

                f:row {
                    spacing = f:label_spacing(),
                    f:static_text {
                        title = i18n.t(locale, "Dialog/ClockDriftLabel"),
                        width = LrView.share("label_width"),
                        alignment = "right",
                    },
                    f:edit_field {
                        value = bind("clockDrift"),
                        width_in_chars = 12,
                        immediate = true,
                        tooltip = i18n.t(locale, "Dialog/ClockDriftPlaceholder"),
                        enabled = bind("notBusy"),
                    },
                },

                f:row {
                    spacing = f:label_spacing(),
                    f:static_text {
                        title = "",
                        width = LrView.share("label_width"),
                    },
                    f:static_text {
                        title = i18n.t(locale, "Dialog/ClockDriftHelp"),
                        font = "<system/small>",
                        fill_horizontal = 1,
                        width_in_chars = 56,
                        height_in_lines = 2,
                    },
                },

                f:row {
                    spacing = f:label_spacing(),
                    f:static_text {
                        title = i18n.t(locale, "Dialog/MaxGapLabel"),
                        width = LrView.share("label_width"),
                        alignment = "right",
                    },
                    f:edit_field {
                        value = bind("maxGapMinutes"),
                        width_in_chars = 10,
                        immediate = true,
                        enabled = bind("notBusy"),
                    },
                    f:static_text {
                        title = i18n.t(locale, "Dialog/MaxGapHelp"),
                        font = "<system/small>",
                        fill_horizontal = 1,
                        width_in_chars = 44,
                        height_in_lines = 2,
                    },
                },

                f:row {
                    spacing = f:label_spacing(),
                    f:static_text {
                        title = i18n.t(locale, "Dialog/MaxAccuracyLabel"),
                        width = LrView.share("label_width"),
                        alignment = "right",
                    },
                    f:edit_field {
                        value = bind("maxAccuracyMeters"),
                        width_in_chars = 10,
                        immediate = true,
                        enabled = bind("notBusy"),
                    },
                    f:static_text {
                        title = i18n.t(locale, "Dialog/MaxAccuracyHelp"),
                        font = "<system/small>",
                        fill_horizontal = 1,
                        width_in_chars = 44,
                        height_in_lines = 2,
                    },
                },

                f:row {
                    spacing = f:label_spacing(),
                    f:static_text {
                        title = i18n.t(locale, "Dialog/SkipExistingGpsLabel"),
                        width = LrView.share("label_width"),
                        alignment = "right",
                    },
                    f:checkbox {
                        title = i18n.t(locale, "Dialog/SkipExistingGpsCheckbox"),
                        value = bind("skipExistingGps"),
                        enabled = bind("notBusy"),
                    },
                },
            },

            -- 4. Matching Preview (Dry-Run) & Execution Actions
            f:group_box {
                title = i18n.t(locale, "Dialog/PreviewSectionTitle"),
                fill_horizontal = 1,
                spacing = f:control_spacing(),

                f:row {
                    spacing = f:control_spacing(),
                    f:push_button {
                        title = i18n.t(locale, "Dialog/PreviewButton"),
                        width = LrView.share("action_button_width"),
                        enabled = bind("notBusy"),
                        action = onPreviewAction,
                    },
                    f:push_button {
                        title = i18n.t(locale, "Dialog/ApplyButton"),
                        width = LrView.share("action_button_width"),
                        enabled = bind("notBusy"),
                        action = onApplyAction,
                    },
                },

                f:static_text {
                    title = bind("previewNoticeText"),
                    font = "<system/small>",
                    fill_horizontal = 1,
                    width_in_chars = 68,
                    height_in_lines = 2,
                },

                f:static_text {
                    title = bind("previewFormatText"),
                    font = "<system/small/bold>",
                    fill_horizontal = 1,
                    width_in_chars = 68,
                },

                f:static_text {
                    title = bind("previewTimelineStatsText"),
                    font = "<system/small>",
                    fill_horizontal = 1,
                    width_in_chars = 68,
                },

                f:static_text {
                    title = bind("previewSummaryTotalText"),
                    font = "<system/small/bold>",
                    fill_horizontal = 1,
                    width_in_chars = 68,
                },

                f:static_text {
                    title = bind("previewSummaryTierText"),
                    font = "<system/small>",
                    fill_horizontal = 1,
                    width_in_chars = 68,
                },

                f:static_text {
                    title = i18n.t(locale, "Dialog/SamplesHeader"),
                    font = "<system/small/bold>",
                    fill_horizontal = 1,
                    width_in_chars = 68,
                },

                f:static_text {
                    title = bind("previewSamplesText"),
                    font = "<system/small>",
                    fill_horizontal = 1,
                    width_in_chars = 68,
                    height_in_lines = 6,
                },
            },

            -- Bottom Status Line
            f:static_text {
                title = bind("statusText"),
                font = "<system/small/bold>",
                fill_horizontal = 1,
                width_in_chars = 68,
                height_in_lines = 2,
            },
        }

        -- Instant runtime language switching preserving all inputs and preview cache
        props:addObserver("languagePref", function(properties, key, newValue)
            if properties.isBusy then
                return
            end
            if type(newValue) == "string" and newValue ~= "" and newValue ~= state.languagePref then
                state.languagePref = newValue
                prefs.language = newValue
                state.statusText = nil
                LrDialogs.stopModalWithResult(contents, "reopen_locale")
            end
        end)

        dialogResult = LrDialogs.presentModalDialog({
            title = i18n.t(locale, "Dialog/Title"),
            contents = contents,
            actionVerb = i18n.t(locale, "Dialog/CloseButton"),
            cancelVerb = "< exclude >",
            actionBinding = {
                enabled = {
                    bind_to_object = props,
                    key = "notBusy",
                },
            },
        })
    end)

    return dialogResult
end

--------------------------------------------------------------------------------
-- Top-Level Entry Point (Async Task)
--------------------------------------------------------------------------------

local function fetchRawMetadataSafe(catalog, unionPhotos)
    local ok, res = LrTasks.pcall(function()
        return catalog:batchGetRawMetadata(
            unionPhotos,
            { "dateTimeOriginalISO8601", "dateTimeOriginal", "gps", "isVideo" }
        )
    end)
    if ok and type(res) == "table" then
        return res
    end
    return catalog:batchGetRawMetadata(
        unionPhotos,
        { "dateTimeOriginal", "gps", "isVideo" }
    )
end

local function runGeotagDialog()
    local prefs = LrPrefs.prefsForPlugin()
    local langPref = (type(prefs.language) == "string" and prefs.language ~= "")
        and prefs.language
        or "auto"
    local initialLocale = i18n.resolveLocale(langPref)

    local okMain, mainErr = LrTasks.pcall(function()
        local catalog = LrApplication.activeCatalog()
        local selectedPhotos = catalog:getTargetPhotos() or {}
        local allPhotos = catalog:getMultipleSelectedOrAllPhotos() or {}

        if #selectedPhotos == 0 and #allPhotos == 0 then
            LrDialogs.message(
                i18n.t(initialLocale, "Error/Title"),
                i18n.t(initialLocale, "Error/NoPhotosAvailable"),
                "warning"
            )
            return
        end

        if #allPhotos == 0 then
            allPhotos = selectedPhotos
        end

        -- Build deduplicated union list for a single batch metadata query
        local unionPhotos = {}
        local seenIds = {}
        local function appendUnique(list)
            for i = 1, #list do
                local p = list[i]
                local idStr = tostring(p.localIdentifier)
                if not seenIds[idStr] then
                    seenIds[idStr] = true
                    unionPhotos[#unionPhotos + 1] = p
                end
            end
        end
        appendUnique(allPhotos)
        appendUnique(selectedPhotos)

        local rawMetaMap = fetchRawMetadataSafe(catalog, unionPhotos)
        local fmtMetaMap = catalog:batchGetFormattedMetadata(
            unionPhotos,
            { "fileName" }
        )

        local selectedScope = buildScopeInfo(selectedPhotos, rawMetaMap, fmtMetaMap)
        local allScope = buildScopeInfo(allPhotos, rawMetaMap, fmtMetaMap)

        -- If every photo in the view is a video, alert and exit immediately
        if selectedScope.stillCount == 0 and allScope.stillCount == 0 then
            LrDialogs.message(
                i18n.t(initialLocale, "Error/Title"),
                i18n.t(initialLocale, "Error/OnlyVideosSelected"),
                "warning"
            )
            return
        end

        local showScopeSelector = (#selectedPhotos > 0) and (#selectedPhotos < #allPhotos)
        local initialScope = (#selectedPhotos > 0) and "selected" or "all"

        local scopes = {
            selected = selectedScope,
            all = allScope,
            showScopeSelector = showScopeSelector,
            hasAnyVideos = (selectedScope.videoCount > 0) or (allScope.videoCount > 0),
        }

        local savedTz = (type(prefs.tzOffset) == "string" and TIMEZONE_VALUE_SET[prefs.tzOffset])
            and prefs.tzOffset
            or detectDefaultTimezoneOffset()

        local savedGap = LocaleSafeJson.safeToNumber(prefs.maxGapMinutes) or 120
        local savedAcc = LocaleSafeJson.safeToNumber(prefs.maxAccuracyMeters) or 65
        local savedDrift = (type(prefs.clockDrift) == "string" and prefs.clockDrift ~= "")
            and prefs.clockDrift
            or "00:00"
        local savedSkipGps = true
        if prefs.skipExistingGps ~= nil then
            savedSkipGps = prefs.skipExistingGps == true
        end
        local savedOverrideExifTz = (prefs.overrideExifTz == true)

        local state = {
            languagePref = langPref,
            scope = initialScope,
            timelinePath = (type(prefs.lastTimelinePath) == "string") and prefs.lastTimelinePath or "",
            tzOffset = savedTz,
            overrideExifTz = savedOverrideExifTz,
            clockDrift = savedDrift,
            maxGapMinutes = LocaleSafeJson.safeFormatNumber(savedGap),
            maxAccuracyMeters = LocaleSafeJson.safeFormatNumber(savedAcc),
            skipExistingGps = savedSkipGps,
            lastPreviewResult = nil,
            lastPreviewFingerprint = nil,
            previewIsStale = false,
            statusText = nil,
        }

        local running = true
        while running do
            local modalResult = presentSingleDialog(state, scopes, catalog, prefs)
            if modalResult == "reopen_locale" then
                running = true
            else
                running = false
            end
        end
    end)

    if not okMain then
        LrDialogs.message(
            i18n.t(initialLocale, "Error/Title"),
            i18n.t(initialLocale, "Error/Unknown", { detail = tostring(mainErr) }),
            "critical"
        )
    end
end

LrTasks.startAsyncTask(runGeotagDialog)
