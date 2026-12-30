--[[
PluginInfoProvider.lua
Lightroom Classic Plug-in Manager settings section for TimelineGeotag.lrplugin.
Provides interface language selection, manual Python 3.9+ path override,
connection test, reset-to-auto, and offline execution notice.
]]

local LrDialogs = import "LrDialogs"
local LrPrefs = import "LrPrefs"
local LrTasks = import "LrTasks"
local LrView = import "LrView"

local i18n = require "i18n"
local PythonRunner = require "PythonRunner"

local bind = LrView.bind
local RELEASES_URL = "https://github.com/Inmo-Kang/timeline-geotag-lrplugin/releases"

local function trimString(s)
    if type(s) ~= "string" then
        return ""
    end
    local trimmed = string.match(s, "^%s*(.-)%s*$")
    return trimmed or ""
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

local PluginInfoProvider = {}

function PluginInfoProvider.sectionsForTopOfDialog(viewFactory, propertyTable)
    local prefs = LrPrefs.prefsForPlugin()

    local initialLang = (type(prefs.language) == "string" and prefs.language ~= "")
        and prefs.language
        or "auto"
    local initialPyPath = (type(prefs.pythonPath) == "string") and prefs.pythonPath or ""

    local locale = i18n.resolveLocale(initialLang)

    propertyTable.tgLanguage = initialLang
    propertyTable.tgPythonPath = initialPyPath
    propertyTable.tgPythonStatus = i18n.t(locale, "Prefs/PythonStatusIdle")
    propertyTable.tgNotTesting = true

    propertyTable:addObserver("tgLanguage", function(properties, key, newValue)
        if type(newValue) == "string" and newValue ~= "" then
            prefs.language = newValue
        end
    end)

    propertyTable:addObserver("tgPythonPath", function(properties, key, newValue)
        local cleaned = trimString(newValue)
        prefs.pythonPath = cleaned
        PythonRunner.clearPythonCache()
    end)

    local function currentLocale()
        return i18n.resolveLocale(prefs.language)
    end

    local function onBrowsePython()
        local curLoc = currentLocale()
        local chosen = LrDialogs.runOpenPanel({
            title = i18n.t(curLoc, "Prefs/PythonPathLabel"),
            canChooseFiles = true,
            canChooseDirectories = false,
            allowsMultipleSelection = false,
        })
        if type(chosen) == "table" and chosen[1] and chosen[1] ~= "" then
            propertyTable.tgPythonPath = chosen[1]
            prefs.pythonPath = chosen[1]
            PythonRunner.clearPythonCache()
        end
    end

    local function safeSetProperty(key, value)
        LrTasks.pcall(function()
            propertyTable[key] = value
        end)
    end

    local function onTestPython()
        if not propertyTable.tgNotTesting then
            return
        end
        propertyTable.tgNotTesting = false

        LrTasks.startAsyncTask(function()
            local curLoc = currentLocale()
            local okRun, runErr = LrTasks.pcall(function()
                local rawPath = ""
                LrTasks.pcall(function()
                    rawPath = trimString(propertyTable.tgPythonPath)
                end)
                prefs.pythonPath = rawPath
                local rtInfo, rtErr = PythonRunner.findRuntime(prefs, true, nil)
                if rtInfo then
                    local displayPath = rtInfo.display or rtInfo.exe or ""
                    local ver = (type(rtInfo.version) == "string" and rtInfo.version ~= "")
                        and rtInfo.version
                        or "?"
                    local statusText
                    if rtInfo.mode == "binary" then
                        if rtInfo.source == "bundled" then
                            statusText = i18n.t(curLoc, "Prefs/EngineStatusBinaryBundled", {
                                version = ver,
                                path = displayPath,
                            })
                        else
                            statusText = i18n.t(curLoc, "Prefs/EngineStatusBinaryCustom", {
                                version = ver,
                                path = displayPath,
                            })
                        end
                    elseif rtInfo.source == "custom" then
                        statusText = i18n.t(curLoc, "Prefs/EngineStatusPythonCustom", {
                            version = ver,
                            path = displayPath,
                        })
                    else
                        statusText = i18n.t(curLoc, "Prefs/EngineStatusPythonAuto", {
                            version = ver,
                            path = displayPath,
                        })
                    end

                    if type(rtInfo.fallbackReason) == "table" then
                        local fbCode = rtInfo.fallbackReason.code
                        local fbPath = (type(rtInfo.fallbackReason.path) == "string")
                            and rtInfo.fallbackReason.path
                            or ""
                        if fbCode == "BINARY_QUARANTINED" then
                            statusText = statusText .. "\n" .. i18n.t(curLoc, "Prefs/EngineFallbackQuarantined", {
                                path = fbPath,
                            })
                        elseif fbCode == "BINARY_PERMISSION_DENIED" then
                            statusText = statusText .. "\n" .. i18n.t(curLoc, "Prefs/EngineFallbackPermission", {
                                path = fbPath,
                            })
                        end
                    end

                    safeSetProperty("tgPythonStatus", statusText)
                else
                    local errCode = (type(rtErr) == "table" and type(rtErr.error_code) == "string")
                        and rtErr.error_code
                        or ""
                    local errPath = (type(rtErr) == "table" and type(rtErr.path) == "string")
                        and rtErr.path
                        or ""
                    if errCode == "BINARY_QUARANTINED" then
                        safeSetProperty("tgPythonStatus", i18n.t(curLoc, "Error/BinaryQuarantined", {
                            path = errPath,
                        }))
                    elseif errCode == "BINARY_PERMISSION_DENIED" then
                        safeSetProperty("tgPythonStatus", i18n.t(curLoc, "Error/BinaryPermissionDenied", {
                            path = errPath,
                        }))
                    else
                        local detail = (type(rtErr) == "table" and type(rtErr.error_message) == "string" and rtErr.error_message ~= "")
                            and rtErr.error_message
                            or i18n.t(curLoc, "Error/PythonNotFound")
                        safeSetProperty("tgPythonStatus", i18n.t(curLoc, "Prefs/PythonStatusFail", {
                            detail = detail,
                        }))
                    end
                end
            end)
            if not okRun then
                safeSetProperty("tgPythonStatus", i18n.t(curLoc, "Prefs/PythonStatusFail", {
                    detail = tostring(runErr),
                }))
            end
            safeSetProperty("tgNotTesting", true)
        end)
    end

    local function onResetPython()
        local curLoc = currentLocale()
        propertyTable.tgPythonPath = ""
        prefs.pythonPath = ""
        PythonRunner.clearPythonCache()
        propertyTable.tgPythonStatus = i18n.t(curLoc, "Prefs/PythonStatusIdle")
    end

    local function onOpenReleasesPage()
        LrTasks.startAsyncTask(function()
            local cmd
            if WIN_ENV then
                cmd = 'cmd /c start "" "' .. RELEASES_URL .. '" < NUL'
            else
                cmd = 'open "' .. RELEASES_URL .. '" < /dev/null > /dev/null 2>&1'
            end
            local ok, code = LrTasks.pcall(LrTasks.execute, cmd)
            if (not ok) or (type(code) == "number" and code ~= 0) then
                safeSetProperty("tgPythonStatus", RELEASES_URL)
            end
        end)
    end

    return {
        {
            title = i18n.t(locale, "Prefs/SectionTitle"),
            bind_to_object = propertyTable,

            viewFactory:row {
                spacing = viewFactory:label_spacing(),
                viewFactory:static_text {
                    title = i18n.t(locale, "Prefs/LanguageLabel"),
                    width = LrView.share("prefs_label_width"),
                    alignment = "right",
                },
                viewFactory:popup_menu {
                    value = bind("tgLanguage"),
                    items = buildLanguageItems(locale),
                    enabled = bind("tgNotTesting"),
                },
            },

            viewFactory:row {
                spacing = viewFactory:label_spacing(),
                viewFactory:static_text {
                    title = "",
                    width = LrView.share("prefs_label_width"),
                },
                viewFactory:static_text {
                    title = i18n.t(locale, "Prefs/LanguageHelp"),
                    font = "<system/small>",
                    fill_horizontal = 1,
                    width_in_chars = 52,
                    height_in_lines = 2,
                },
            },

            viewFactory:row {
                spacing = viewFactory:label_spacing(),
                viewFactory:static_text {
                    title = i18n.t(locale, "Prefs/PythonPathLabel"),
                    width = LrView.share("prefs_label_width"),
                    alignment = "right",
                },
                viewFactory:edit_field {
                    value = bind("tgPythonPath"),
                    width_in_chars = 36,
                    fill_horizontal = 1,
                    immediate = true,
                    tooltip = i18n.t(locale, "Prefs/PythonPathPlaceholder"),
                    enabled = bind("tgNotTesting"),
                },
                viewFactory:push_button {
                    title = i18n.t(locale, "Prefs/BrowseButton"),
                    enabled = bind("tgNotTesting"),
                    action = onBrowsePython,
                },
            },

            viewFactory:row {
                spacing = viewFactory:label_spacing(),
                viewFactory:static_text {
                    title = "",
                    width = LrView.share("prefs_label_width"),
                },
                viewFactory:push_button {
                    title = i18n.t(locale, "Prefs/TestPythonButton"),
                    enabled = bind("tgNotTesting"),
                    action = onTestPython,
                },
                viewFactory:push_button {
                    title = i18n.t(locale, "Prefs/ResetPythonButton"),
                    enabled = bind("tgNotTesting"),
                    action = onResetPython,
                },
            },

            viewFactory:row {
                spacing = viewFactory:label_spacing(),
                viewFactory:static_text {
                    title = "",
                    width = LrView.share("prefs_label_width"),
                },
                viewFactory:static_text {
                    title = bind("tgPythonStatus"),
                    font = "<system/small>",
                    fill_horizontal = 1,
                    width_in_chars = 52,
                    height_in_lines = 5,
                },
            },

            viewFactory:row {
                spacing = viewFactory:label_spacing(),
                viewFactory:static_text {
                    title = "",
                    width = LrView.share("prefs_label_width"),
                },
                viewFactory:static_text {
                    title = i18n.t(locale, "Prefs/PythonPathHelp"),
                    font = "<system/small>",
                    fill_horizontal = 1,
                    width_in_chars = 52,
                    height_in_lines = 2,
                },
            },

            viewFactory:separator {
                fill_horizontal = 1,
            },

            viewFactory:row {
                spacing = viewFactory:label_spacing(),
                viewFactory:static_text {
                    title = "",
                    width = LrView.share("prefs_label_width"),
                },
                viewFactory:push_button {
                    title = i18n.t(locale, "Prefs/OpenReleasesButton"),
                    action = onOpenReleasesPage,
                },
            },

            viewFactory:row {
                spacing = viewFactory:label_spacing(),
                viewFactory:static_text {
                    title = "",
                    width = LrView.share("prefs_label_width"),
                },
                viewFactory:static_text {
                    title = i18n.t(locale, "Prefs/OfflineNotice"),
                    font = "<system/small/bold>",
                    fill_horizontal = 1,
                    width_in_chars = 52,
                    height_in_lines = 2,
                },
            },
        },
    }
end

return PluginInfoProvider
