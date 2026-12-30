--[[
PluginInit.lua
Initializes default plugin preferences on Lightroom Classic startup without
overwriting existing user-configured values.
]]

local LrPrefs = import "LrPrefs"

local prefs = LrPrefs.prefsForPlugin()

if prefs.language == nil then
    prefs.language = "auto"
end

if prefs.pythonPath == nil then
    prefs.pythonPath = ""
end

-- Empty string indicates runtime auto-mapping from OS LrDate.timeZone()
if prefs.tzOffset == nil then
    prefs.tzOffset = ""
end

if prefs.clockDrift == nil then
    prefs.clockDrift = "00:00"
end

if prefs.maxGapMinutes == nil then
    prefs.maxGapMinutes = 120
end

if prefs.maxAccuracyMeters == nil then
    prefs.maxAccuracyMeters = 65
end

if prefs.skipExistingGps == nil then
    prefs.skipExistingGps = true
end

if prefs.overrideExifTz == nil then
    prefs.overrideExifTz = false
end

if prefs.lastTimelinePath == nil then
    prefs.lastTimelinePath = ""
end
