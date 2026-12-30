--[[
PythonRunner.lua
Cross-platform (macOS / Windows) Python 3.9+ discovery and safe file-based JSON IPC
runner for TimelineGeotag.lrplugin.

Security & Offline Guarantees:
- Zero external network calls (no HTTP/network modules are imported or invoked).
- User timeline file paths are passed strictly inside UTF-8 in.json, never as CLI args.
- All temporary files (probe/in/out/err) are guaranteed to be removed via
  LrFunctionContext cleanup handlers wrapped in safeCall.
]]

local LrFileUtils = import "LrFileUtils"
local LrFunctionContext = import "LrFunctionContext"
local LrPathUtils = import "LrPathUtils"
local LrTasks = import "LrTasks"
local LrUUID = import "LrUUID"

local LocaleSafeJson = require "LocaleSafeJson"

local M = {}

local PROBE_TOKEN = "TIMELINE_GEOTAG_PY_OK"
local PROBE_CODE = "import sys; print('TIMELINE_GEOTAG_PY_OK' if sys.version_info >= (3, 9) else 'OLD'); print(sys.version.split()[0])"
local STDERR_MAX_LEN = 1000

local WINDOWS_FALLBACK_TEMP_DIRS = {
    "C:\\Users\\Public\\Documents",
    "C:\\Windows\\Temp",
    "C:\\Users\\Public",
    "C:\\ProgramData",
    "C:\\Temp",
}

-- Module-level cache for discovered Python candidate
local cachedPython = nil
local cachedCustomPath = nil

--------------------------------------------------------------------------------
-- Internal Helpers
--------------------------------------------------------------------------------

local function isWindowsPlatform(isWindows)
    if isWindows ~= nil then
        return isWindows == true
    end
    return WIN_ENV == true
end

local function trimString(s)
    if type(s) ~= "string" then
        return ""
    end
    local trimmed = string.match(s, "^%s*(.-)%s*$")
    return trimmed or ""
end

local function safeCall(fn, ...)
    if LrTasks and type(LrTasks.canYield) == "function" and LrTasks.canYield() then
        return LrTasks.pcall(fn, ...)
    end
    return pcall(fn, ...)
end

local function safeDeleteFile(path)
    if not path or path == "" then
        return
    end
    safeCall(LrFileUtils.delete, path)
end

local function writeTextFile(path, content)
    local fh, openErr = io.open(path, "wb")
    if not fh then
        return false, tostring(openErr or "Failed to open file for writing")
    end
    local ok, writeErr = fh:write(content)
    fh:close()
    if not ok then
        return false, tostring(writeErr or "Failed to write file")
    end
    return true, nil
end

local function readTextFile(path)
    if not path or path == "" then
        return nil
    end
    local ok, content = safeCall(LrFileUtils.readFile, path)
    if ok and type(content) == "string" then
        return content
    end
    local fh = io.open(path, "rb")
    if fh then
        local raw = fh:read("*a")
        fh:close()
        if type(raw) == "string" then
            return raw
        end
    end
    return nil
end

local function tryWriteAndVerify(dir, baseName, content)
    local filePath = LrPathUtils.child(dir, baseName)
    local ok, err = writeTextFile(filePath, content)
    if not ok then
        safeDeleteFile(filePath)
        return nil, err
    end
    local readBack = readTextFile(filePath)
    if readBack == nil or readBack ~= content then
        safeDeleteFile(filePath)
        return nil, "Failed to verify round-trip readability of temporary file"
    end
    return filePath, nil
end

-- Create a temp file with io.open and verify round-trip readability; on Windows
-- fall back across static ASCII directories if non-ASCII usernames break ANSI fopen().
local function writeTempFileWithFallback(baseName, content, isWin)
    local primaryDir = LrPathUtils.getStandardFilePath("temp")
    if type(primaryDir) == "string" and primaryDir ~= "" then
        local primaryPath, err = tryWriteAndVerify(primaryDir, baseName, content)
        if primaryPath then
            return primaryDir, primaryPath, nil
        end
        if not isWin then
            return nil, nil, err
        end
    elseif not isWin then
        return nil, nil, "Standard temp directory is unavailable"
    end

    -- Windows ASCII temp fallback (attempt direct write + readback without exists pre-check)
    for i = 1, #WINDOWS_FALLBACK_TEMP_DIRS do
        local fallbackDir = WINDOWS_FALLBACK_TEMP_DIRS[i]
        local fallbackPath = tryWriteAndVerify(fallbackDir, baseName, content)
        if fallbackPath then
            return fallbackDir, fallbackPath, nil
        end
    end

    return nil, nil, "No writable temporary directory available"
end

-- Resolve a temp file path that Lua io.open can read/write (Windows non-ASCII safe)
local function allocateTempProbePath(runId, isWin)
    local baseName = "tg_probe_" .. runId .. ".txt"
    local _, probePath, err = writeTempFileWithFallback(baseName, "", isWin)
    if not probePath then
        return nil, err
    end
    return probePath, nil
end

local function truncateText(str, maxLen)
    local s = trimString(str)
    if #s <= maxLen then
        return s
    end
    if maxLen <= 3 then
        return string.sub(s, 1, maxLen)
    end
    return string.sub(s, 1, maxLen - 3) .. "..."
end

local function formatCandidateDisplay(cand)
    if not cand then
        return ""
    end
    if cand.args and #cand.args > 0 then
        return cand.exe .. " " .. table.concat(cand.args, " ")
    end
    return cand.exe
end

local function buildCandidatePrefix(cand, isWin)
    local parts = { M.shellQuote(cand.exe, isWin) }
    if cand.args then
        for i = 1, #cand.args do
            parts[#parts + 1] = M.shellQuote(cand.args[i], isWin)
        end
    end
    return table.concat(parts, " ")
end

local function wrapPlatformCommand(innerCmd, isWin)
    if isWin then
        -- Wrap the entire command in outer double quotes so cmd.exe /c strips
        -- only the outer pair and preserves all inner quotes safely.
        return '"chcp 65001 >NUL && ' .. innerCmd .. '"'
    end
    return innerCmd
end

--------------------------------------------------------------------------------
-- Public API
--------------------------------------------------------------------------------

function M.shellQuote(arg, isWindows)
    local s = tostring(arg or "")
    local isWin = isWindowsPlatform(isWindows)

    if isWin then
        -- Double backslashes before double quotes, escape double quotes, and
        -- double trailing backslashes so they do not escape the closing quote.
        local escaped = string.gsub(s, '(\\*)"', function(bs)
            return bs .. bs .. '\\"'
        end)
        local finalEscaped = string.gsub(escaped, '(\\+)$', function(bs)
            return bs .. bs
        end)
        return '"' .. finalEscaped .. '"'
    else
        local escaped = string.gsub(s, "'", "'\\''")
        return "'" .. escaped .. "'"
    end
end

function M.resolveMatcherScript()
    local pluginPath = (_PLUGIN and _PLUGIN.path) or ""
    if pluginPath == "" then
        return nil, "Plugin path (_PLUGIN.path) is unavailable"
    end

    local clean = pluginPath
    if LrPathUtils and type(LrPathUtils.standardizePath) == "function" then
        local okStd, stdPath = safeCall(LrPathUtils.standardizePath, pluginPath)
        if okStd and type(stdPath) == "string" and stdPath ~= "" then
            clean = stdPath
        end
    end

    while #clean > 1 and not string.match(clean, "^[A-Za-z]:[/\\]$") do
        local lastCh = string.sub(clean, -1)
        if lastCh == "/" or lastCh == "\\" then
            clean = string.sub(clean, 1, -2)
        else
            break
        end
    end

    local bundledDir = LrPathUtils.child(clean, "python")
    local bundledScript = LrPathUtils.child(bundledDir, "matcher_cli.py")
    if LrFileUtils.exists(bundledScript) == "file" then
        return bundledScript, nil
    end

    local parentDir = LrPathUtils.parent(clean)
    if type(parentDir) == "string" and parentDir ~= "" then
        local devDir = LrPathUtils.child(parentDir, "python")
        local devScript = LrPathUtils.child(devDir, "matcher_cli.py")
        if LrFileUtils.exists(devScript) == "file" then
            return devScript, nil
        end
    end

    return nil, "matcher_cli.py not found in plugin directory or parent repository"
end

function M.getPythonCandidates(prefs)
    local candidates = {}
    local seen = {}

    local function addCandidate(exe, args, checkExists)
        if type(exe) ~= "string" or exe == "" then
            return
        end
        local argList = args or {}
        local key = exe .. "\0" .. table.concat(argList, "\0")
        if seen[key] then
            return
        end
        seen[key] = true
        candidates[#candidates + 1] = {
            exe = exe,
            args = argList,
            checkExists = checkExists == true,
        }
    end

    -- 1st priority: user-configured prefs.pythonPath
    local customPath = ""
    if type(prefs) == "table" and type(prefs.pythonPath) == "string" then
        customPath = trimString(prefs.pythonPath)
    end
    if customPath ~= "" then
        local hasPathSep = (string.find(customPath, "/", 1, true) ~= nil)
            or (string.find(customPath, "\\", 1, true) ~= nil)
        addCandidate(customPath, {}, hasPathSep)
    end

    if WIN_ENV then
        addCandidate("py", { "-3" }, false)
        addCandidate("python3", {}, false)
        addCandidate("python", {}, false)
    else
        -- macOS (MAC_ENV) and POSIX fallback
        addCandidate("/opt/homebrew/bin/python3", {}, true)
        addCandidate("/usr/local/bin/python3", {}, true)
        addCandidate("/Library/Frameworks/Python.framework/Versions/Current/bin/python3", {}, true)
        addCandidate("/usr/bin/python3", {}, true)
        addCandidate("python3", {}, false)
    end

    return candidates
end

function M.clearPythonCache()
    cachedPython = nil
    cachedCustomPath = nil
end

function M.findPython(prefs, forceReprobe)
    local currentCustomPath = ""
    if type(prefs) == "table" and type(prefs.pythonPath) == "string" then
        currentCustomPath = trimString(prefs.pythonPath)
    end

    if not forceReprobe and cachedPython ~= nil and cachedCustomPath == currentCustomPath then
        return cachedPython, nil
    end

    cachedPython = nil
    cachedCustomPath = nil

    local isWin = isWindowsPlatform(nil)
    local candidates = M.getPythonCandidates(prefs)
    local attempts = {}

    local foundCandidate = nil
    local probeFatalErr = nil

    LrFunctionContext.callWithContext("TimelineGeotag.findPython", function(context)
        local activeProbePaths = {}
        context:addCleanupHandler(function()
            for i = 1, #activeProbePaths do
                safeDeleteFile(activeProbePaths[i])
            end
        end)

        for i = 1, #candidates do
            local cand = candidates[i]
            local display = formatCandidateDisplay(cand)

            if cand.checkExists and LrFileUtils.exists(cand.exe) ~= "file" then
                attempts[#attempts + 1] = {
                    candidate = display,
                    skipped = true,
                    reason = "not_found",
                }
            else
                local probePath, allocErr = allocateTempProbePath(LrUUID.generateUUID(), isWin)
                if not probePath then
                    probeFatalErr = allocErr
                    break
                end
                activeProbePaths[#activeProbePaths + 1] = probePath

                local prefix = buildCandidatePrefix(cand, isWin)
                local nullInput = isWin and "NUL" or "/dev/null"
                local innerCmd = prefix
                    .. " -X utf8 -c "
                    .. M.shellQuote(PROBE_CODE, isWin)
                    .. " > "
                    .. M.shellQuote(probePath, isWin)
                    .. " 2>&1 < "
                    .. nullInput
                local cmd = wrapPlatformCommand(innerCmd, isWin)

                local exitCode = LrTasks.execute(cmd)
                local output = readTextFile(probePath) or ""
                safeDeleteFile(probePath)

                local hasToken = (exitCode == 0)
                    and (string.find(output, PROBE_TOKEN, 1, true) ~= nil)

                if hasToken then
                    local version = string.match(output, "(%d+%.%d+%.%d+)")
                    foundCandidate = {
                        exe = cand.exe,
                        args = cand.args,
                        checkExists = cand.checkExists,
                        display = display,
                        version = version,
                    }
                    break
                else
                    attempts[#attempts + 1] = {
                        candidate = display,
                        exit_code = exitCode,
                        output = truncateText(output, 200),
                    }
                end
            end
        end
    end)

    if foundCandidate then
        cachedPython = foundCandidate
        cachedCustomPath = currentCustomPath
        return foundCandidate, nil
    end

    if probeFatalErr then
        return nil, {
            error_code = "TEMP_WRITE_ERROR",
            error_message = "Failed to create temporary probe file: " .. tostring(probeFatalErr),
            attempts = attempts,
        }
    end

    return nil, {
        error_code = "PYTHON_NOT_FOUND",
        error_message = "Python 3.9+ executable was not found.",
        attempts = attempts,
    }
end

function M.runMatcher(payload, prefs)
    local scriptPath, scriptErr = M.resolveMatcherScript()
    if not scriptPath then
        local errRes = {
            status = "error",
            error_code = "SCRIPT_NOT_FOUND",
            error_message = scriptErr or "matcher_cli.py not found",
        }
        return errRes, errRes.error_message
    end

    local pythonInfo, pyErr = M.findPython(prefs, false)
    if not pythonInfo then
        local errRes = {
            status = "error",
            error_code = (pyErr and pyErr.error_code) or "PYTHON_NOT_FOUND",
            error_message = (pyErr and pyErr.error_message) or "Python 3.9+ executable was not found.",
            details = pyErr,
        }
        return errRes, errRes.error_message
    end

    local encodeOk, encodedOrErr = pcall(LocaleSafeJson.encode, payload)
    if not encodeOk then
        local errRes = {
            status = "error",
            error_code = "ENCODE_ERROR",
            error_message = "Failed to serialize matcher input JSON: " .. tostring(encodedOrErr),
        }
        return errRes, errRes.error_message
    end

    local isWin = isWindowsPlatform(nil)
    local finalResult = nil
    local finalErr = nil

    LrFunctionContext.callWithContext("TimelineGeotag.runMatcher", function(context)
        local runId = LrUUID.generateUUID()
        local inPath = nil
        local outPath = nil
        local errPath = nil

        context:addCleanupHandler(function()
            if inPath then
                safeDeleteFile(inPath)
            end
            if outPath then
                safeDeleteFile(outPath)
            end
            if errPath then
                safeDeleteFile(errPath)
            end
        end)

        local tempDir, createdInPath, writeErr = writeTempFileWithFallback(
            "tg_in_" .. runId .. ".json",
            encodedOrErr,
            isWin
        )
        if not createdInPath then
            finalResult = {
                status = "error",
                error_code = "TEMP_WRITE_ERROR",
                error_message = "Failed to write temporary input file: " .. tostring(writeErr),
            }
            finalErr = finalResult.error_message
            return
        end

        inPath = createdInPath
        outPath = LrPathUtils.child(tempDir, "tg_out_" .. runId .. ".json")
        errPath = LrPathUtils.child(tempDir, "tg_err_" .. runId .. ".txt")

        local prefix = buildCandidatePrefix(pythonInfo, isWin)
        local nullDev = isWin and "NUL" or "/dev/null"
        local innerCmd = prefix
            .. " -X utf8 "
            .. M.shellQuote(scriptPath, isWin)
            .. " --input "
            .. M.shellQuote(inPath, isWin)
            .. " --output "
            .. M.shellQuote(outPath, isWin)
            .. " > "
            .. nullDev
            .. " 2> "
            .. M.shellQuote(errPath, isWin)
            .. " < "
            .. nullDev
        local cmd = wrapPlatformCommand(innerCmd, isWin)

        local exitCode = LrTasks.execute(cmd)

        local outText = readTextFile(outPath)
        local errText = readTextFile(errPath)
        local stderrSummary = truncateText(errText or "", STDERR_MAX_LEN)

        if outText and outText ~= "" then
            local decoded, decodeErr = LocaleSafeJson.safeDecode(outText)
            if decodeErr == nil and type(decoded) == "table" then
                if decoded.status == "ok" and exitCode == 0 then
                    finalResult = decoded
                    finalErr = nil
                    return
                elseif decoded.status == "error" then
                    decoded.exit_code = exitCode
                    if stderrSummary ~= "" and not decoded.stderr then
                        decoded.stderr = stderrSummary
                    end
                    if not decoded.error_message or decoded.error_message == "" then
                        decoded.error_message = stderrSummary ~= ""
                            and stderrSummary
                            or ("Python matcher failed with exit code " .. tostring(exitCode))
                    end
                    finalResult = decoded
                    finalErr = decoded.error_message
                    return
                else
                    local msg = "Python matcher returned unexpected status (exit code "
                        .. tostring(exitCode) .. ")"
                    if stderrSummary ~= "" then
                        msg = msg .. ": " .. stderrSummary
                    end
                    finalResult = {
                        status = "error",
                        error_code = "PYTHON_EXIT_ERROR",
                        error_message = msg,
                        exit_code = exitCode,
                        stderr = stderrSummary,
                    }
                    finalErr = msg
                    return
                end
            else
                local msg = "Failed to parse matcher output JSON (exit code "
                    .. tostring(exitCode) .. "): " .. tostring(decodeErr or "non-table output")
                if stderrSummary ~= "" then
                    msg = msg .. " | stderr: " .. stderrSummary
                end
                finalResult = {
                    status = "error",
                    error_code = "OUTPUT_PARSE_ERROR",
                    error_message = msg,
                    exit_code = exitCode,
                    stderr = stderrSummary,
                }
                finalErr = msg
                return
            end
        end

        local msg = "Python matcher produced no output (exit code " .. tostring(exitCode) .. ")"
        if stderrSummary ~= "" then
            msg = msg .. ": " .. stderrSummary
        end
        finalResult = {
            status = "error",
            error_code = "NO_OUTPUT",
            error_message = msg,
            exit_code = exitCode,
            stderr = stderrSummary,
        }
        finalErr = msg
    end)

    return finalResult, finalErr
end

return M
