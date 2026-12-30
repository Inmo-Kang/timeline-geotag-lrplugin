--[[
mock_lrc_sdk.lua
Headless Adobe Lightroom Classic (Lua 5.1) SDK mock and coroutine-based E2E test harness.

Supports dual invocation:
  1. Module interface (e.g., via lupa.lua51):
       local harness = dofile("tests/mock_lrc_sdk.lua")
       local report = harness.run_scenario(scenario_name, plugin_dir, config_json_path, report_json_path, host_exec_fn)
  2. Standalone Lua 5.1 CLI:
       lua5.1 tests/mock_lrc_sdk.lua <scenario_name> <plugin_dir> <config_json_path> <report_json_path>

100% PUC-Rio Lua 5.1 compatible (uses unpack, coroutine trampoline for LrTasks.pcall,
pure-arithmetic civil calendar math with zero OS timezone side effects).
]]

local COCOA_EPOCH_OFFSET = 978307200 -- 2001-01-01T00:00:00Z in Unix seconds
local RELEASES_URL = "https://github.com/Inmo-Kang/timeline-geotag-lrplugin/releases"

--------------------------------------------------------------------------------
-- Pure Lua 5.1 Helpers (No Lua 5.2+/5.3+ features)
--------------------------------------------------------------------------------

local function pack(...)
    return { n = select("#", ...), ... }
end

local function trimString(s)
    if type(s) ~= "string" then
        return ""
    end
    local trimmed = string.match(s, "^%s*(.-)%s*$")
    return trimmed or ""
end

local function normalizePath(p)
    if type(p) ~= "string" then
        return ""
    end
    local out = string.gsub(p, "\\", "/")
    out = string.gsub(out, "/+", "/")
    if #out > 1 and string.sub(out, -1) == "/" then
        out = string.sub(out, 1, -2)
    end
    return out
end

local function joinPath(parent, name)
    local p = normalizePath(parent)
    local n = tostring(name or "")
    n = string.gsub(n, "^/+", "")
    if p == "" then
        return n
    end
    if p == "/" then
        return "/" .. n
    end
    return p .. "/" .. n
end

local function parentPath(path)
    local p = normalizePath(path)
    local dir = string.match(p, "^(.*)/[^/]+$")
    if not dir or dir == "" then
        if string.sub(p, 1, 1) == "/" then
            return "/"
        end
        return ""
    end
    return dir
end

local function readWholeFile(path)
    local fh = io.open(path, "rb")
    if not fh then
        return nil
    end
    local data = fh:read("*a")
    fh:close()
    return data
end

local function writeWholeFile(path, content)
    local fh, err = io.open(path, "wb")
    if not fh then
        return false, tostring(err or "open failed")
    end
    local ok, werr = fh:write(content)
    fh:close()
    if not ok then
        return false, tostring(werr or "write failed")
    end
    return true, nil
end

-- Pure civil-date <-> Unix epoch days (Howard Hinnant algorithm, OS TZ independent)
local function daysFromCivil(y, m, d)
    if m <= 2 then
        y = y - 1
    end
    local era = math.floor(y / 400)
    local yoe = y - era * 400
    local mp = (m > 2) and (m - 3) or (m + 9)
    local doy = math.floor((153 * mp + 2) / 5) + d - 1
    local doe = yoe * 365 + math.floor(yoe / 4) - math.floor(yoe / 100) + doy
    return era * 146097 + doe - 719468
end

local function civilFromDays(z)
    z = z + 719468
    local era = math.floor(z / 146097)
    local doe = z - era * 146097
    local yoe = math.floor(
        (doe - math.floor(doe / 1460) + math.floor(doe / 36524) - math.floor(doe / 146096)) / 365
    )
    local y = yoe + era * 400
    local doy = doe - (365 * yoe + math.floor(yoe / 4) - math.floor(yoe / 100))
    local mp = math.floor((5 * doy + 2) / 153)
    local d = doy - math.floor((153 * mp + 2) / 5) + 1
    local m = (mp < 10) and (mp + 3) or (mp - 9)
    if m <= 2 then
        y = y + 1
    end
    return y, m, d
end

local function formatCocoaTime(cocoaSec, fmt, offsetSec)
    local unixSec = cocoaSec + COCOA_EPOCH_OFFSET + (offsetSec or 0)
    local wholeSec = math.floor(unixSec)
    local days = math.floor(wholeSec / 86400)
    local rem = wholeSec - days * 86400
    local h = math.floor(rem / 3600)
    local mi = math.floor((rem - h * 3600) / 60)
    local s = rem - h * 3600 - mi * 60
    local y, mo, d = civilFromDays(days)

    local map = {
        Y = string.format("%04d", y),
        m = string.format("%02d", mo),
        d = string.format("%02d", d),
        H = string.format("%02d", h),
        M = string.format("%02d", mi),
        S = string.format("%02d", s),
    }
    local result = string.gsub(fmt, "%%([YmdHMS])", function(code)
        return map[code] or ("%" .. code)
    end)
    return result
end

local function cocoaFromUtc(y, mo, d, h, mi, s)
    local unixSec = daysFromCivil(y, mo, d) * 86400 + h * 3600 + mi * 60 + s
    return unixSec - COCOA_EPOCH_OFFSET
end

--------------------------------------------------------------------------------
-- UI View Tree Inspection Helpers
--------------------------------------------------------------------------------

local function walkViewTree(node, visitor)
    if type(node) ~= "table" then
        return
    end
    visitor(node)
    if type(node.spec) == "table" then
        for i = 1, #node.spec do
            walkViewTree(node.spec[i], visitor)
        end
    else
        for i = 1, #node do
            walkViewTree(node[i], visitor)
        end
    end
end

local function findBoundProps(rootNode)
    local found = nil
    walkViewTree(rootNode, function(node)
        if found ~= nil then
            return
        end
        if type(node.spec) == "table" and type(node.spec.bind_to_object) == "table" then
            found = node.spec.bind_to_object
        elseif type(node.bind_to_object) == "table" then
            found = node.bind_to_object
        end
    end)
    return found
end

local function findButtonByTitle(rootNode, targetTitle)
    local found = nil
    walkViewTree(rootNode, function(node)
        if found ~= nil then
            return
        end
        if node.__widget == "push_button" and type(node.spec) == "table" and node.spec.title == targetTitle then
            found = node.spec
        end
    end)
    return found
end

--------------------------------------------------------------------------------
-- Core Scenario Runner
--------------------------------------------------------------------------------

local function run_scenario(scenario_name, plugin_dir, config_json_path, report_json_path, host_exec_fn)
    local cleanPluginDir = normalizePath(plugin_dir)

    -- Save globals & package state so every scenario is isolated
    local savedPackagePath = package.path
    local savedGlobals = {
        import = _G.import,
        LOC = _G.LOC,
        _PLUGIN = _G._PLUGIN,
        MAC_ENV = _G.MAC_ENV,
        WIN_ENV = _G.WIN_ENV,
    }
    local pluginModules = { "LocaleSafeJson", "i18n", "PythonRunner", "PluginInfoProvider" }
    local savedLoaded = {}
    for i = 1, #pluginModules do
        local name = pluginModules[i]
        savedLoaded[name] = package.loaded[name]
        package.loaded[name] = nil
    end

    package.path = cleanPluginDir .. "/?.lua;" .. savedPackagePath
    local LocaleSafeJson = require "LocaleSafeJson"

    local function restoreEnvironment()
        package.path = savedPackagePath
        for i = 1, #pluginModules do
            local name = pluginModules[i]
            package.loaded[name] = savedLoaded[name]
        end
        _G.import = savedGlobals.import
        _G.LOC = savedGlobals.LOC
        _G._PLUGIN = savedGlobals._PLUGIN
        _G.MAC_ENV = savedGlobals.MAC_ENV
        _G.WIN_ENV = savedGlobals.WIN_ENV
    end

    local config = {}
    if type(config_json_path) == "string" and config_json_path ~= "" then
        local rawCfg = readWholeFile(config_json_path)
        if rawCfg and rawCfg ~= "" then
            local decoded, decErr = LocaleSafeJson.safeDecode(rawCfg)
            if decErr == nil and type(decoded) == "table" then
                config = decoded
            end
        end
    end

    local hostTzSec = tonumber(config.host_tz_sec) or 0
    local tempDir = normalizePath(config.temp_dir or "/tmp")
    local photoCount = tonumber(config.photo_count) or 2
    local simulate4KeyFailure = (config.simulate_4key_failure == true)
    local isWinEnv = (config.win_env == true)

    local report = {
        ok = false,
        lua_version = tostring(_VERSION),
        scenario = tostring(scenario_name),
        locales_visited = LocaleSafeJson.emptyArray(),
        reopen_count = 0,
        captured_requests = LocaleSafeJson.emptyArray(),
        write_transactions = 0,
        written_keys = LocaleSafeJson.emptyArray(),
        written_photo_count = 0,
        yield_count = 0,
        engine_mode = LocaleSafeJson.null,
        error = LocaleSafeJson.null,
        releases_command = LocaleSafeJson.null,
        yield_boundary_pcall_error = LocaleSafeJson.null,
        yield_boundary_lrtasks_ok = false,
        fallback_4key_triggered = false,
        confirm_count = 0,
        undo_action_names = LocaleSafeJson.emptyArray(),
        dialogs_messages = LocaleSafeJson.emptyArray(),
        preserved_timeline_path = LocaleSafeJson.null,
        preserved_clock_drift = LocaleSafeJson.null,
    }

    local localesVisitedList = {}
    local capturedRequestsList = {}
    local writtenKeysSet = {}
    local writtenPhotosSet = {}
    local undoActionNamesList = {}
    local dialogsMessagesList = {}

    -- Coroutine task scheduler
    local taskQueue = {}
    local uncaughtTaskErrors = {}
    local uuidCounter = 0
    local currentModalState = nil
    local onPresentModalHandler = nil

    local LrTasks = {}

    function LrTasks.canYield()
        return coroutine.running() ~= nil
    end

    function LrTasks.yield()
        report.yield_count = report.yield_count + 1
        if coroutine.running() ~= nil then
            coroutine.yield("__LR_YIELD__")
        end
    end

    function LrTasks.sleep(_seconds)
        LrTasks.yield()
    end

    function LrTasks.startAsyncTask(fn)
        local co = coroutine.create(fn)
        taskQueue[#taskQueue + 1] = { co = co }
        return co
    end

    -- Real Lua 5.1 child-coroutine trampoline: allows yielding across LrTasks.pcall
    -- without crossing a C-call boundary, while leaving standard pcall untouched.
    function LrTasks.pcall(fn, ...)
        local nargs = select("#", ...)
        local args = { ... }
        local child = coroutine.create(function()
            return fn(unpack(args, 1, nargs))
        end)
        local resumeArgs = {}
        local resumeCount = 0

        while true do
            local res = pack(coroutine.resume(child, unpack(resumeArgs, 1, resumeCount)))
            if not res[1] then
                return false, res[2]
            end
            if coroutine.status(child) == "dead" then
                return unpack(res, 1, res.n)
            end
            if coroutine.running() ~= nil then
                local y = pack(coroutine.yield(unpack(res, 2, res.n)))
                resumeArgs = y
                resumeCount = y.n
            else
                resumeArgs = {}
                resumeCount = 0
            end
        end
    end

    local function captureInputPayloadFromCmd(cmd)
        if type(cmd) ~= "string" then
            return
        end
        if string.find(cmd, "--input", 1, true) == nil then
            return
        end

        if string.find(cmd, "matcher_cli.py", 1, true) ~= nil
            or string.find(cmd, "-X utf8", 1, true) ~= nil
        then
            report.engine_mode = "python"
        else
            report.engine_mode = "binary"
        end

        local inPath = string.match(cmd, "%-%-input%s+'([^']+)'")
            or string.match(cmd, '%-%-input%s+"([^"]+)"')
        if inPath and inPath ~= "" then
            local rawIn = readWholeFile(inPath)
            if rawIn and rawIn ~= "" then
                local decoded, decErr = LocaleSafeJson.safeDecode(rawIn)
                if decErr == nil and type(decoded) == "table" then
                    capturedRequestsList[#capturedRequestsList + 1] = decoded
                end
            end
        end
    end

    function LrTasks.execute(cmd)
        LrTasks.yield()

        -- Never spawn a real desktop browser during PluginInfoProvider URL click tests
        if type(cmd) == "string" and string.find(cmd, RELEASES_URL, 1, true) ~= nil then
            report.releases_command = cmd
            LrTasks.yield()
            return 0
        end

        captureInputPayloadFromCmd(cmd)

        local code
        if type(host_exec_fn) == "function" then
            code = host_exec_fn(cmd)
        else
            code = os.execute(cmd)
            if type(code) == "number" and code >= 256 then
                code = math.floor(code / 256)
            end
        end

        LrTasks.yield()
        return tonumber(code) or 0
    end

    local function drainTasks(maxTicks)
        local limit = maxTicks or 50000
        local ticks = 0
        while #taskQueue > 0 do
            ticks = ticks + 1
            if ticks > limit then
                error("Task scheduler exceeded max ticks (" .. tostring(limit) .. ")")
            end
            local task = table.remove(taskQueue, 1)
            local ok, err = coroutine.resume(task.co)
            if not ok then
                uncaughtTaskErrors[#uncaughtTaskErrors + 1] = tostring(err)
            elseif coroutine.status(task.co) ~= "dead" then
                taskQueue[#taskQueue + 1] = task
            end
        end
    end

    ----------------------------------------------------------------------------
    -- Mocked LrC SDK Modules
    ----------------------------------------------------------------------------

    local LrUUID = {}
    function LrUUID.generateUUID()
        uuidCounter = uuidCounter + 1
        return string.format("00000000-0000-4000-8000-%012d", uuidCounter)
    end

    local LrPathUtils = {}
    function LrPathUtils.getStandardFilePath(which)
        if which == "temp" then
            return tempDir
        end
        return tempDir
    end
    function LrPathUtils.child(parent, name)
        return joinPath(parent, name)
    end
    function LrPathUtils.parent(path)
        return parentPath(path)
    end
    function LrPathUtils.standardizePath(path)
        return normalizePath(path)
    end

    local LrFileUtils = {}
    function LrFileUtils.exists(path)
        if type(path) ~= "string" or path == "" then
            return false
        end
        local fh = io.open(path, "rb")
        if not fh then
            return false
        end
        local chunk, rerr = fh:read(1)
        fh:close()
        if chunk == nil and type(rerr) == "string" then
            if string.find(string.lower(rerr), "director", 1, true) ~= nil then
                return "directory"
            end
        end
        return "file"
    end
    function LrFileUtils.readFile(path)
        return readWholeFile(path)
    end
    function LrFileUtils.delete(path)
        if type(path) ~= "string" or path == "" then
            return false
        end
        local ok = os.remove(path)
        return ok == true
    end

    local LrFunctionContext = {}
    function LrFunctionContext.callWithContext(_name, fn)
        local cleanups = {}
        local ctx = {}
        function ctx:addCleanupHandler(cb)
            if type(cb) == "function" then
                cleanups[#cleanups + 1] = cb
            end
        end

        local ok, r1, r2, r3 = LrTasks.pcall(fn, ctx)
        for i = #cleanups, 1, -1 do
            LrTasks.pcall(cleanups[i], ok, r1)
        end
        if not ok then
            error(r1, 0)
        end
        return r1, r2, r3
    end

    local LrDate = {}
    function LrDate.timeZone()
        return hostTzSec, false
    end
    function LrDate.timeFromComponents(y, mo, d, h, mi, s, tz)
        local tzSec = 0
        if tz == "local" or tz == nil then
            tzSec = hostTzSec
        elseif type(tz) == "number" then
            tzSec = tz
        end
        local unixSec = daysFromCivil(y, mo, d) * 86400 + h * 3600 + mi * 60 + s - tzSec
        return unixSec - COCOA_EPOCH_OFFSET
    end
    function LrDate.timeToUserFormat(cocoaSec, fmt, isGMT)
        if isGMT == true then
            return formatCocoaTime(cocoaSec, fmt, 0)
        end
        return formatCocoaTime(cocoaSec, fmt, hostTzSec)
    end

    local LrBinding = {}
    function LrBinding.makePropertyTable(_context)
        local store = {}
        local observers = {}
        local methods = {}

        function methods:addObserver(key, a, b)
            local cb = nil
            if type(a) == "function" then
                cb = a
            elseif type(b) == "function" then
                cb = function(props, k, val)
                    b(a, props, k, val)
                end
            end
            if cb then
                if not observers[key] then
                    observers[key] = {}
                end
                observers[key][#observers[key] + 1] = cb
            end
        end

        local proxy = {}
        setmetatable(proxy, {
            __index = function(_, k)
                if methods[k] ~= nil then
                    return methods[k]
                end
                return store[k]
            end,
            __newindex = function(self, k, v)
                local old = store[k]
                store[k] = v
                if old ~= v and observers[k] then
                    local list = observers[k]
                    for i = 1, #list do
                        list[i](self, k, v)
                    end
                end
            end,
        })
        return proxy
    end

    local LrView = {}
    function LrView.bind(key)
        return { __binding = key }
    end
    function LrView.share(name)
        return { __share = name }
    end
    function LrView.osFactory()
        local factory = {}
        function factory:control_spacing()
            return 8
        end
        function factory:label_spacing()
            return 6
        end
        local widgets = {
            "column",
            "row",
            "group_box",
            "static_text",
            "edit_field",
            "push_button",
            "popup_menu",
            "checkbox",
            "radio_button",
            "spacer",
            "separator",
        }
        for i = 1, #widgets do
            local wname = widgets[i]
            factory[wname] = function(_self, spec)
                return { __widget = wname, spec = spec or {} }
            end
        end
        return factory
    end

    local sharedPrefs = {
        language = "en",
        pythonPath = "",
        tzOffset = config.camera_tz_offset or "+00:00",
        overrideExifTz = (config.override_exif_tz == true),
        clockDrift = "00:00",
        maxGapMinutes = 120,
        maxAccuracyMeters = 65,
        skipExistingGps = true,
        lastTimelinePath = config.timeline_path or "",
    }
    local LrPrefs = {}
    function LrPrefs.prefsForPlugin()
        return sharedPrefs
    end

    local function createProgressScope(_opts)
        local scope = {}
        function scope:isCanceled()
            return false
        end
        function scope:setPortionComplete(_done, _total)
        end
        function scope:setCaption(_text)
        end
        function scope:done()
        end
        return scope
    end
    local LrProgressScope = setmetatable({}, {
        __call = function(_self, opts)
            return createProgressScope(opts)
        end,
    })

    local LrDialogs = {}
    function LrDialogs.stopModalWithResult(_contents, result)
        if currentModalState then
            currentModalState.stopped = true
            currentModalState.result = result
        end
    end
    function LrDialogs.confirm(message, info, _actionVerb, _cancelVerb)
        report.confirm_count = report.confirm_count + 1
        dialogsMessagesList[#dialogsMessagesList + 1] = {
            kind = "confirm",
            title = tostring(message or ""),
            info = tostring(info or ""),
        }
        return "ok"
    end
    function LrDialogs.message(message, info, style)
        dialogsMessagesList[#dialogsMessagesList + 1] = {
            kind = tostring(style or "info"),
            title = tostring(message or ""),
            info = tostring(info or ""),
        }
    end
    function LrDialogs.runOpenPanel(_args)
        if type(config.timeline_path) == "string" and config.timeline_path ~= "" then
            return { config.timeline_path }
        end
        return nil
    end
    function LrDialogs.presentModalDialog(args)
        local prevModal = currentModalState
        local modalState = {
            stopped = false,
            result = "ok",
            contents = args and args.contents or nil,
        }
        currentModalState = modalState

        local props = findBoundProps(modalState.contents)
        local modalCtx = {
            args = args,
            props = props,
            contents = modalState.contents,
            modalState = modalState,
            findButton = function(title)
                return findButtonByTitle(modalState.contents, title)
            end,
            waitIdle = function()
                local guard = 0
                while (props and props.isBusy) or (#taskQueue > 0) do
                    guard = guard + 1
                    if guard > 10000 then
                        error("modalCtx.waitIdle exceeded guard limit")
                    end
                    LrTasks.yield()
                end
            end,
        }

        if type(onPresentModalHandler) == "function" then
            local ret = onPresentModalHandler(modalCtx)
            if not modalState.stopped and ret ~= nil then
                modalState.result = ret
            end
        end

        local finalResult = modalState.result
        currentModalState = prevModal
        return finalResult
    end

    ----------------------------------------------------------------------------
    -- Mock Catalog & Photos Factory
    ----------------------------------------------------------------------------

    local function createMockPhoto(idNum, filename, rawMeta)
        local photo = {
            localIdentifier = idNum,
            _filename = filename,
            _rawMeta = rawMeta,
            _written = {},
        }
        function photo:setRawMetadata(k, v)
            if k ~= "gps" and k ~= "gpsAltitude" then
                error("Forbidden setRawMetadata key: " .. tostring(k), 0)
            end
            writtenKeysSet[k] = true
            writtenPhotosSet[tostring(self.localIdentifier)] = true
            self._written[k] = v
            self._rawMeta[k] = v
            LrTasks.yield()
        end
        return photo
    end

    local mockPhotos = {}

    if scenario_name == "tz_roundtrip" then
        -- Camera wall-clock 2026-05-03 10:01:00 (e.g. UTC+09:00 -> 01:01:00Z)
        local wallCocoa = cocoaFromUtc(2026, 5, 3, 10, 1, 0)
        -- Photo 1: numeric dateTimeOriginal ONLY (host OS encoded wall clock as UTC - hostTzSec)
        mockPhotos[1] = createMockPhoto(101, "TZ_NUMERIC_01.JPG", {
            dateTimeOriginalISO8601 = nil,
            dateTimeOriginal = wallCocoa - hostTzSec,
            gps = nil,
            isVideo = false,
        })
        -- Photo 2: ISO8601 with explicit +02:00 EXIF offset to test override_exif_tz
        mockPhotos[2] = createMockPhoto(102, "TZ_ISO_02.JPG", {
            dateTimeOriginalISO8601 = "2026-05-03T10:01:00+02:00",
            dateTimeOriginal = wallCocoa - hostTzSec,
            gps = nil,
            isVideo = false,
        })
    elseif scenario_name == "dryrun_and_apply_binary" then
        -- 26 photos spaced 15s apart within tests/fixtures/sample_track.gpx (01:00:00Z .. 01:08:00Z)
        local count = photoCount
        if count < 26 then
            count = 26
        end
        local baseUtcCocoa = cocoaFromUtc(2026, 5, 3, 1, 0, 5)
        for i = 1, count do
            local photoCocoa = baseUtcCocoa + (i - 1) * 15
            local fname = string.format("IMG_%04d.JPG", i)
            if i <= 13 then
                mockPhotos[i] = createMockPhoto(1000 + i, fname, {
                    dateTimeOriginalISO8601 = nil,
                    dateTimeOriginal = photoCocoa - hostTzSec,
                    gps = nil,
                    isVideo = false,
                })
            else
                local isoUtc = formatCocoaTime(photoCocoa, "%Y-%m-%dT%H:%M:%SZ", 0)
                mockPhotos[i] = createMockPhoto(1000 + i, fname, {
                    dateTimeOriginalISO8601 = isoUtc,
                    dateTimeOriginal = photoCocoa - hostTzSec,
                    gps = nil,
                    isVideo = false,
                })
            end
        end
    else
        local baseUtcCocoa = cocoaFromUtc(2026, 5, 3, 1, 1, 0)
        for i = 1, photoCount do
            local photoCocoa = baseUtcCocoa + (i - 1) * 10
            mockPhotos[i] = createMockPhoto(2000 + i, string.format("PHOTO_%02d.JPG", i), {
                dateTimeOriginalISO8601 = nil,
                dateTimeOriginal = photoCocoa - hostTzSec,
                gps = nil,
                isVideo = false,
            })
        end
    end

    local mockCatalog = {}
    function mockCatalog:getTargetPhotos()
        return mockPhotos
    end
    function mockCatalog:getMultipleSelectedOrAllPhotos()
        return mockPhotos
    end
    function mockCatalog:batchGetRawMetadata(photos, keys)
        LrTasks.yield()
        if simulate4KeyFailure then
            for i = 1, #keys do
                if keys[i] == "dateTimeOriginalISO8601" then
                    report.fallback_4key_triggered = true
                    error("Simulated legacy LrC error: unknown raw metadata key dateTimeOriginalISO8601", 0)
                end
            end
        end
        local out = {}
        for i = 1, #photos do
            local p = photos[i]
            local row = {}
            for j = 1, #keys do
                local k = keys[j]
                row[k] = p._rawMeta[k]
            end
            out[p] = row
        end
        return out
    end
    function mockCatalog:batchGetFormattedMetadata(photos, keys)
        LrTasks.yield()
        local out = {}
        for i = 1, #photos do
            local p = photos[i]
            local row = {}
            for j = 1, #keys do
                local k = keys[j]
                if k == "fileName" then
                    row.fileName = p._filename
                end
            end
            out[p] = row
        end
        return out
    end
    function mockCatalog:withWriteAccessDo(actionName, fn, _opts)
        report.write_transactions = report.write_transactions + 1
        undoActionNamesList[#undoActionNamesList + 1] = tostring(actionName or "")
        LrTasks.yield()
        fn()
        LrTasks.yield()
        return "executed"
    end

    local LrApplication = {}
    function LrApplication.activeCatalog()
        return mockCatalog
    end

    local sdkModules = {
        LrApplication = LrApplication,
        LrBinding = LrBinding,
        LrDate = LrDate,
        LrDialogs = LrDialogs,
        LrFileUtils = LrFileUtils,
        LrFunctionContext = LrFunctionContext,
        LrPathUtils = LrPathUtils,
        LrPrefs = LrPrefs,
        LrProgressScope = LrProgressScope,
        LrTasks = LrTasks,
        LrUUID = LrUUID,
        LrView = LrView,
    }

    _G.import = function(modName)
        local mod = sdkModules[modName]
        if not mod then
            error("Mock LrC SDK does not provide module: " .. tostring(modName), 0)
        end
        return mod
    end
    _G.LOC = function(zstr)
        if type(zstr) ~= "string" then
            return tostring(zstr or "")
        end
        local eq = string.find(zstr, "=", 1, true)
        if eq then
            return string.sub(zstr, eq + 1)
        end
        return zstr
    end
    _G._PLUGIN = { path = cleanPluginDir }
    _G.MAC_ENV = not isWinEnv
    _G.WIN_ENV = isWinEnv

    ----------------------------------------------------------------------------
    -- Execute Requested Scenario
    ----------------------------------------------------------------------------

    local okScenario, scenarioErr = pcall(function()
        if _VERSION ~= "Lua 5.1" then
            error("Expected PUC-Rio Lua 5.1 VM, got: " .. tostring(_VERSION), 0)
        end

        local i18n = require "i18n"

        if scenario_name == "yield_boundary_guard" then
            local stdOk, stdErr = nil, nil
            local lrOk, lrVal1, lrVal2 = nil, nil, nil
            local errCatchOk, errCatchMsg = nil, nil

            LrTasks.startAsyncTask(function()
                -- 1) Standard Lua 5.1 pcall MUST fail across coroutine.yield()
                stdOk, stdErr = pcall(function()
                    LrTasks.yield()
                    return "should_not_reach"
                end)

                -- 2) LrTasks.pcall MUST succeed across nested yields and preserve multi-returns
                lrOk, lrVal1, lrVal2 = LrTasks.pcall(function(a, b)
                    LrTasks.yield()
                    local innerOk, innerVal = LrTasks.pcall(function()
                        LrTasks.yield()
                        return a + b
                    end)
                    assert(innerOk == true, "nested LrTasks.pcall failed")
                    LrTasks.yield()
                    return innerVal, "yield_ok"
                end, 19, 23)

                -- 3) LrTasks.pcall MUST also catch genuine Lua errors cleanly after yielding
                errCatchOk, errCatchMsg = LrTasks.pcall(function()
                    LrTasks.yield()
                    error("expected_trampoline_error", 0)
                end)
            end)

            drainTasks()

            if stdOk ~= false then
                error("Standard Lua 5.1 pcall unexpectedly succeeded across yield!", 0)
            end
            report.yield_boundary_pcall_error = tostring(stdErr)

            if lrOk ~= true or lrVal1 ~= 42 or lrVal2 ~= "yield_ok" then
                error(
                    "LrTasks.pcall failed across yield: ok="
                        .. tostring(lrOk)
                        .. ", v1="
                        .. tostring(lrVal1)
                        .. ", v2="
                        .. tostring(lrVal2),
                    0
                )
            end
            if errCatchOk ~= false or string.find(tostring(errCatchMsg), "expected_trampoline_error", 1, true) == nil then
                error("LrTasks.pcall failed to catch error cleanly: " .. tostring(errCatchMsg), 0)
            end
            report.yield_boundary_lrtasks_ok = true
            report.ok = true

        elseif scenario_name == "tz_roundtrip" then
            sharedPrefs.language = "en"
            sharedPrefs.tzOffset = config.camera_tz_offset or "+09:00"
            sharedPrefs.overrideExifTz = (config.override_exif_tz == true)
            sharedPrefs.lastTimelinePath = config.timeline_path or ""

            onPresentModalHandler = function(modalCtx)
                local props = modalCtx.props
                props.timelinePath = config.timeline_path or ""
                props.tzOffset = config.camera_tz_offset or "+09:00"
                props.overrideExifTz = (config.override_exif_tz == true)
                localesVisitedList[#localesVisitedList + 1] = i18n.resolveLocale(props.languagePref)

                local previewBtn = modalCtx.findButton(i18n.t("en", "Dialog/PreviewButton"))
                assert(previewBtn and type(previewBtn.action) == "function", "Preview button not found")
                previewBtn.action()
                modalCtx.waitIdle()
                return "ok"
            end

            dofile(joinPath(cleanPluginDir, "GeotagDialog.lua"))
            drainTasks()

            if #uncaughtTaskErrors > 0 then
                error("Uncaught task errors: " .. table.concat(uncaughtTaskErrors, " | "), 0)
            end
            if #capturedRequestsList == 0 then
                error("tz_roundtrip captured 0 IPC requests", 0)
            end
            report.ok = true

        elseif scenario_name == "reopen_locale_6" then
            local targetLocales = (type(config.locales) == "table" and #config.locales > 0)
                and config.locales
                or { "en", "ko", "es", "ja", "zh_cn", "zh_tw" }

            sharedPrefs.language = targetLocales[1]
            sharedPrefs.lastTimelinePath = ""
            sharedPrefs.clockDrift = "00:00"

            local expectedTimeline = config.timeline_path or "/tmp/preserved_timeline.json"
            local expectedDrift = "+01:30"
            local stepIdx = 0

            onPresentModalHandler = function(modalCtx)
                stepIdx = stepIdx + 1
                local props = modalCtx.props
                local activeLoc = i18n.resolveLocale(props.languagePref)
                localesVisitedList[#localesVisitedList + 1] = activeLoc

                if stepIdx == 1 then
                    -- Mutate user inputs on initial open
                    props.timelinePath = expectedTimeline
                    props.clockDrift = expectedDrift
                else
                    report.reopen_count = report.reopen_count + 1
                    -- Verify user state survived the reopen_locale loop intact
                    if props.timelinePath ~= expectedTimeline then
                        error(
                            "timelinePath lost across locale reopen ("
                                .. activeLoc
                                .. "): got "
                                .. tostring(props.timelinePath),
                            0
                        )
                    end
                    if props.clockDrift ~= expectedDrift then
                        error(
                            "clockDrift lost across locale reopen ("
                                .. activeLoc
                                .. "): got "
                                .. tostring(props.clockDrift),
                            0
                        )
                    end
                end

                report.preserved_timeline_path = tostring(props.timelinePath)
                report.preserved_clock_drift = tostring(props.clockDrift)

                local nextLoc = targetLocales[stepIdx + 1]
                if nextLoc then
                    -- Trigger languagePref observer -> LrDialogs.stopModalWithResult(contents, "reopen_locale")
                    props.languagePref = nextLoc
                    return modalCtx.modalState.result
                end
                return "ok"
            end

            dofile(joinPath(cleanPluginDir, "GeotagDialog.lua"))
            drainTasks()

            if #uncaughtTaskErrors > 0 then
                error("Uncaught task errors: " .. table.concat(uncaughtTaskErrors, " | "), 0)
            end
            report.ok = true

        elseif scenario_name == "dryrun_and_apply_binary" then
            -- First exercise PluginInit.lua to ensure clean Lua 5.1 startup
            dofile(joinPath(cleanPluginDir, "PluginInit.lua"))

            sharedPrefs.language = "en"
            sharedPrefs.pythonPath = ""
            sharedPrefs.tzOffset = config.camera_tz_offset or "+00:00"
            sharedPrefs.overrideExifTz = (config.override_exif_tz == true)
            sharedPrefs.lastTimelinePath = config.timeline_path or ""
            sharedPrefs.skipExistingGps = true

            onPresentModalHandler = function(modalCtx)
                local props = modalCtx.props
                props.timelinePath = config.timeline_path or ""
                props.tzOffset = config.camera_tz_offset or "+00:00"
                localesVisitedList[#localesVisitedList + 1] = i18n.resolveLocale(props.languagePref)

                -- Step 1: Dry-Run Preview via bundled standalone binary
                local previewBtn = modalCtx.findButton(i18n.t("en", "Dialog/PreviewButton"))
                assert(previewBtn and type(previewBtn.action) == "function", "Preview button not found")
                previewBtn.action()
                modalCtx.waitIdle()

                if trimString(props.previewSummaryTotalText) == "" then
                    error("Dry-run preview did not populate previewSummaryTotalText; status=" .. tostring(props.statusText), 0)
                end

                -- Step 2: Apply GPS in single withWriteAccessDo transaction
                local applyBtn = modalCtx.findButton(i18n.t("en", "Dialog/ApplyButton"))
                assert(applyBtn and type(applyBtn.action) == "function", "Apply button not found")
                applyBtn.action()
                modalCtx.waitIdle()

                return "ok"
            end

            dofile(joinPath(cleanPluginDir, "GeotagDialog.lua"))
            drainTasks()

            -- Step 3: Exercise PluginInfoProvider.lua OpenReleasesButton click handler
            local PluginInfoProvider = dofile(joinPath(cleanPluginDir, "PluginInfoProvider.lua"))
            LrFunctionContext.callWithContext("TestPluginInfoProvider", function(ctx)
                local propTbl = LrBinding.makePropertyTable(ctx)
                local sections = PluginInfoProvider.sectionsForTopOfDialog(LrView.osFactory(), propTbl)
                local btnTitle = i18n.t("en", "Prefs/OpenReleasesButton")
                local releasesBtn = findButtonByTitle(sections, btnTitle)
                assert(releasesBtn and type(releasesBtn.action) == "function", "OpenReleasesButton not found in PluginInfoProvider")
                releasesBtn.action()
            end)
            drainTasks()

            if #uncaughtTaskErrors > 0 then
                error("Uncaught task errors: " .. table.concat(uncaughtTaskErrors, " | "), 0)
            end
            report.ok = true

        else
            error("Unknown E2E scenario: " .. tostring(scenario_name), 0)
        end
    end)

    if not okScenario then
        report.ok = false
        report.error = tostring(scenarioErr)
    end

    -- Finalize array fields using LocaleSafeJson.emptyArray() for empty lists
    if #localesVisitedList > 0 then
        report.locales_visited = localesVisitedList
    end
    if #capturedRequestsList > 0 then
        report.captured_requests = capturedRequestsList
    end
    if #undoActionNamesList > 0 then
        report.undo_action_names = undoActionNamesList
    end
    if #dialogsMessagesList > 0 then
        report.dialogs_messages = dialogsMessagesList
    end

    local sortedWrittenKeys = {}
    for k, _ in pairs(writtenKeysSet) do
        sortedWrittenKeys[#sortedWrittenKeys + 1] = k
    end
    table.sort(sortedWrittenKeys)
    if #sortedWrittenKeys > 0 then
        report.written_keys = sortedWrittenKeys
    end

    local writtenCount = 0
    for _, _ in pairs(writtenPhotosSet) do
        writtenCount = writtenCount + 1
    end
    report.written_photo_count = writtenCount

    if type(report_json_path) == "string" and report_json_path ~= "" then
        local encodedReport = LocaleSafeJson.encode(report)
        local wok, werr = writeWholeFile(report_json_path, encodedReport .. "\n")
        if not wok then
            restoreEnvironment()
            error("Failed to write report JSON: " .. tostring(werr), 0)
        end
    end

    restoreEnvironment()
    return report
end

--------------------------------------------------------------------------------
-- Dual Entrypoint: CLI Execution vs Module Return
--------------------------------------------------------------------------------

if type(arg) == "table" and type(arg[1]) == "string" and arg[1] ~= "" then
    local scenario = arg[1]
    local pluginDir = arg[2] or ""
    local cfgPath = arg[3] or ""
    local repPath = arg[4] or ""
    local res = run_scenario(scenario, pluginDir, cfgPath, repPath, nil)
    if not res.ok then
        io.stderr:write("[MOCK_LRC_SDK ERROR] " .. tostring(res.error) .. "\n")
        os.exit(1)
    end
    os.exit(0)
end

return {
    run_scenario = run_scenario,
}
