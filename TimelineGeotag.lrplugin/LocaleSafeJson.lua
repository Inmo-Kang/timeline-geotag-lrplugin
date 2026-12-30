--[[
LocaleSafeJson.lua
Lightroom Classic (Lua 5.1) pure-Lua JSON encoder/decoder with complete LC_NUMERIC
decimal-separator protection and pure-arithmetic UTF-8 / UTF-16 surrogate decoding.

Zero external dependencies. 100% Lua 5.1 compatible (no bitwise operators, no bit32,
no utf8 library).
]]

local M = {}

-- Detect the OS/C-runtime decimal separator at module load time ("." or ",")
local OS_DEC_SEP = string.match(tostring(1.5), "^1(.)5$") or "."

-- Escape Lua pattern metacharacters in a literal string
local function escapePattern(str)
    if type(str) ~= "string" then
        return ""
    end
    local escaped = string.gsub(str, "([%^%$%(%)%%%.%[%]%*%+%-%?])", "%%%1")
    return escaped
end

local OS_DEC_SEP_PATTERN = escapePattern(OS_DEC_SEP)
local OS_DEC_SEP_REPL = string.gsub(OS_DEC_SEP, "%%", "%%%%")

-- Unique sentinel metatable for explicit empty JSON arrays ("[]")
local EMPTY_ARRAY_MT = {
    __timeline_geotag_empty_array = true,
}

-- Optional sentinel for explicit JSON null inside tables during encoding
local NULL_MT = {
    __timeline_geotag_null = true,
}
M.null = setmetatable({}, NULL_MT)

-- UTF-8 replacement character U+FFFD (EF BF BD)
local UTF8_REPLACEMENT = string.char(239, 191, 189)

local MAX_DEPTH = 128

--------------------------------------------------------------------------------
-- Public Locale-Safe Helpers
--------------------------------------------------------------------------------

function M.detectDecimalSeparator()
    return OS_DEC_SEP
end

function M.escapePattern(str)
    return escapePattern(str)
end

function M.emptyArray()
    return setmetatable({}, EMPTY_ARRAY_MT)
end

local function isFiniteNumber(num)
    return type(num) == "number"
        and num == num
        and num ~= math.huge
        and num ~= -math.huge
end

-- Validate strict JSON-style number syntax (rejects commas, hex, NaN/Inf, trailing dot)
-- When strictJson is true, enforces RFC 8259 (no leading "+", no leading zero like "01").
local function isValidNumberString(s, strictJson)
    local len = #s
    if len == 0 then
        return false
    end

    -- Explicitly reject commas (e.g. "1,5" or "1,000.5")
    if string.find(s, ",", 1, true) ~= nil then
        return false
    end

    local pos = 1
    local first = string.sub(s, 1, 1)
    if first == "-" then
        pos = 2
    elseif first == "+" then
        if strictJson then
            return false
        end
        pos = 2
    end

    if pos > len then
        return false
    end

    -- Integer digits
    local intStart = pos
    local _, intEnd = string.find(s, "^%d+", pos)
    if not intEnd then
        return false
    end

    if strictJson then
        local intLen = intEnd - intStart + 1
        if intLen > 1 and string.sub(s, intStart, intStart) == "0" then
            return false
        end
    end

    pos = intEnd + 1

    -- Optional fractional part: "." followed by 1+ digits
    if pos <= len and string.sub(s, pos, pos) == "." then
        local _, fracEnd = string.find(s, "^%d+", pos + 1)
        if not fracEnd then
            return false
        end
        pos = fracEnd + 1
    end

    -- Optional exponent part: ("e"|"E") ["+"|"-"] 1+ digits
    if pos <= len then
        local expCh = string.sub(s, pos, pos)
        if expCh == "e" or expCh == "E" then
            pos = pos + 1
            if pos <= len then
                local signCh = string.sub(s, pos, pos)
                if signCh == "+" or signCh == "-" then
                    pos = pos + 1
                end
            end
            local _, expEnd = string.find(s, "^%d+", pos)
            if not expEnd then
                return false
            end
            pos = expEnd + 1
        end
    end

    return pos == len + 1
end

local function convertValidNumberString(s)
    local norm = s
    if OS_DEC_SEP ~= "." then
        -- MUST capture into a single local variable so gsub's 2nd return value
        -- is never passed as the 'base' parameter to tonumber() in Lua 5.1.
        local replaced = string.gsub(s, "%.", OS_DEC_SEP_REPL)
        norm = replaced
    end
    local n = tonumber(norm)
    if not isFiniteNumber(n) then
        return nil
    end
    return n
end

function M.safeToNumber(val)
    if type(val) == "number" then
        if isFiniteNumber(val) then
            return val
        end
        return nil
    end
    if type(val) ~= "string" then
        return nil
    end
    local s = string.match(val, "^%s*(.-)%s*$")
    if not s or s == "" then
        return nil
    end
    if not isValidNumberString(s, false) then
        return nil
    end
    return convertValidNumberString(s)
end

function M.safeFormatNumber(num, decimals)
    if not isFiniteNumber(num) then
        error("Non-finite number")
    end

    -- Normalize negative zero to positive zero for clean JSON output
    if num == 0 then
        num = 0
    end

    local raw
    if decimals ~= nil then
        if type(decimals) ~= "number"
            or decimals ~= math.floor(decimals)
            or decimals < 0
            or decimals > 20
        then
            error("Invalid decimals argument")
        end
        local fmt = string.format("%%.%df", decimals)
        raw = string.format(fmt, num)
    else
        -- Format exact integers cleanly without decimal point; use %.15g for floats
        if num == math.floor(num) and math.abs(num) < 1e15 then
            raw = string.format("%.0f", num)
        else
            raw = string.format("%.15g", num)
        end
    end

    if OS_DEC_SEP ~= "." then
        local normalized = string.gsub(raw, OS_DEC_SEP_PATTERN, ".")
        return normalized
    end
    return raw
end

--------------------------------------------------------------------------------
-- Pure-Arithmetic UTF-8 & Hex Helpers (Lua 5.1 safe)
--------------------------------------------------------------------------------

-- Encode a Unicode codepoint (0..0x10FFFF) to a UTF-8 byte sequence using pure arithmetic
local function encodeCodepoint(cp)
    if type(cp) ~= "number" or cp < 0 or cp > 1114111 or (cp >= 55296 and cp <= 57343) then
        return UTF8_REPLACEMENT
    end

    if cp <= 127 then
        return string.char(cp)
    elseif cp <= 2047 then
        local b1 = 192 + math.floor(cp / 64)
        local b2 = 128 + (cp % 64)
        return string.char(b1, b2)
    elseif cp <= 65535 then
        local b1 = 224 + math.floor(cp / 4096)
        local b2 = 128 + (math.floor(cp / 64) % 64)
        local b3 = 128 + (cp % 64)
        return string.char(b1, b2, b3)
    else
        local b1 = 240 + math.floor(cp / 262144)
        local b2 = 128 + (math.floor(cp / 4096) % 64)
        local b3 = 128 + (math.floor(cp / 64) % 64)
        local b4 = 128 + (cp % 64)
        return string.char(b1, b2, b3, b4)
    end
end

local function parseHexDigit(byte)
    if byte >= 48 and byte <= 57 then       -- '0'..'9'
        return byte - 48
    elseif byte >= 65 and byte <= 70 then   -- 'A'..'F'
        return byte - 55
    elseif byte >= 97 and byte <= 102 then  -- 'a'..'f'
        return byte - 87
    end
    return nil
end

local function parseHex4(str, startPos)
    if startPos + 3 > #str then
        return nil
    end
    local b1, b2, b3, b4 = string.byte(str, startPos, startPos + 3)
    local d1 = parseHexDigit(b1)
    local d2 = parseHexDigit(b2)
    local d3 = parseHexDigit(b3)
    local d4 = parseHexDigit(b4)
    if not (d1 and d2 and d3 and d4) then
        return nil
    end
    return d1 * 4096 + d2 * 256 + d3 * 16 + d4
end

--------------------------------------------------------------------------------
-- JSON Encoder
--------------------------------------------------------------------------------

local ESCAPE_MAP = {
    ['"'] = '\\"',
    ['\\'] = '\\\\',
    ['\b'] = '\\b',
    ['\f'] = '\\f',
    ['\n'] = '\\n',
    ['\r'] = '\\r',
    ['\t'] = '\\t',
}

local function escapeChar(ch)
    local mapped = ESCAPE_MAP[ch]
    if mapped then
        return mapped
    end
    return string.format("\\u%04x", string.byte(ch))
end

local function encodeString(str)
    -- %z matches NUL (0x00) in Lua 5.1; \1-\31 matches bytes 0x01..0x1F
    local escaped = string.gsub(str, '[%z\1-\31\\"]', escapeChar)
    return '"' .. escaped .. '"'
end

local function encodeValue(val, seen, depth)
    if depth > MAX_DEPTH then
        error("JSON encode error: maximum nesting depth exceeded")
    end

    local t = type(val)
    if val == nil or val == M.null then
        return "null"
    elseif t == "boolean" then
        return val and "true" or "false"
    elseif t == "number" then
        return M.safeFormatNumber(val)
    elseif t == "string" then
        return encodeString(val)
    elseif t == "table" then
        if getmetatable(val) == NULL_MT then
            return "null"
        end
        if seen[val] then
            error("JSON encode error: circular table reference")
        end

        if getmetatable(val) == EMPTY_ARRAY_MT and next(val) == nil then
            return "[]"
        end

        local count = 0
        local maxIdx = 0
        local isArray = true

        for k, _ in pairs(val) do
            count = count + 1
            if type(k) ~= "number" or k <= 0 or k ~= math.floor(k) then
                isArray = false
            elseif k > maxIdx then
                maxIdx = k
            end
        end

        if count == 0 then
            return "{}"
        end

        seen[val] = true
        local result

        if isArray and maxIdx == count then
            local items = {}
            for i = 1, count do
                items[i] = encodeValue(val[i], seen, depth + 1)
            end
            result = "[" .. table.concat(items, ",") .. "]"
        else
            local keys = {}
            local keyCount = 0
            for k, _ in pairs(val) do
                if type(k) ~= "string" then
                    seen[val] = nil
                    error("JSON encode error: object keys must be strings, got " .. type(k))
                end
                keyCount = keyCount + 1
                keys[keyCount] = k
            end
            table.sort(keys)

            local pairsOut = {}
            for i = 1, keyCount do
                local k = keys[i]
                pairsOut[i] = encodeString(k) .. ":" .. encodeValue(val[k], seen, depth + 1)
            end
            result = "{" .. table.concat(pairsOut, ",") .. "}"
        end

        seen[val] = nil
        return result
    else
        error("JSON encode error: unsupported value type '" .. t .. "'")
    end
end

function M.encode(value)
    return encodeValue(value, {}, 0)
end

--------------------------------------------------------------------------------
-- JSON Decoder
--------------------------------------------------------------------------------

local DECODE_ESCAPES = {
    ['"'] = '"',
    ['\\'] = '\\',
    ['/'] = '/',
    ['b'] = '\b',
    ['f'] = '\f',
    ['n'] = '\n',
    ['r'] = '\r',
    ['t'] = '\t',
}

local function decodeError(pos, msg)
    error("JSON decode error at position " .. tostring(pos) .. ": " .. msg)
end

local function skipWhitespace(str, pos)
    local _, endPos = string.find(str, "^[ \t\r\n]+", pos)
    if endPos then
        return endPos + 1
    end
    return pos
end

local parseValue

local function parseString(str, pos)
    -- Current char at pos is '"'
    local len = #str
    local i = pos + 1
    local parts = {}
    local partCount = 0

    while i <= len do
        local specialPos = string.find(str, '["\\%z\1-\31]', i)
        if not specialPos then
            decodeError(pos, "unterminated string")
        end

        if specialPos > i then
            partCount = partCount + 1
            parts[partCount] = string.sub(str, i, specialPos - 1)
        end

        local ch = string.sub(str, specialPos, specialPos)
        if ch == '"' then
            return table.concat(parts), specialPos + 1
        elseif ch == "\\" then
            local escPos = specialPos + 1
            if escPos > len then
                decodeError(specialPos, "unterminated escape sequence")
            end
            local esc = string.sub(str, escPos, escPos)
            local mapped = DECODE_ESCAPES[esc]
            if mapped then
                partCount = partCount + 1
                parts[partCount] = mapped
                i = escPos + 1
            elseif esc == "u" then
                local code1 = parseHex4(str, escPos + 1)
                if not code1 then
                    decodeError(specialPos, "invalid \\uXXXX escape sequence")
                end
                local nextPos = escPos + 5

                if code1 >= 55296 and code1 <= 56319 then
                    -- High surrogate (0xD800..0xDBFF): look ahead for valid low surrogate
                    if string.sub(str, nextPos, nextPos + 1) == "\\u" then
                        local code2 = parseHex4(str, nextPos + 2)
                        if code2 and code2 >= 56320 and code2 <= 57343 then
                            local cp = 65536 + (code1 - 55296) * 1024 + (code2 - 56320)
                            partCount = partCount + 1
                            parts[partCount] = encodeCodepoint(cp)
                            i = nextPos + 6
                        else
                            -- Unpaired high surrogate; leave following \u for next iteration
                            partCount = partCount + 1
                            parts[partCount] = UTF8_REPLACEMENT
                            i = nextPos
                        end
                    else
                        partCount = partCount + 1
                        parts[partCount] = UTF8_REPLACEMENT
                        i = nextPos
                    end
                elseif code1 >= 56320 and code1 <= 57343 then
                    -- Unpaired low surrogate (0xDC00..0xDFFF)
                    partCount = partCount + 1
                    parts[partCount] = UTF8_REPLACEMENT
                    i = nextPos
                else
                    partCount = partCount + 1
                    parts[partCount] = encodeCodepoint(code1)
                    i = nextPos
                end
            else
                decodeError(specialPos, "invalid escape character '\\" .. esc .. "'")
            end
        else
            decodeError(specialPos, "unescaped control character in string")
        end
    end

    decodeError(pos, "unterminated string")
end

local function parseNumber(str, pos)
    local _, endPos = string.find(str, "^[%-0-9%.eE%+]+", pos)
    if not endPos then
        decodeError(pos, "invalid number")
    end
    local token = string.sub(str, pos, endPos)
    if not isValidNumberString(token, true) then
        decodeError(pos, "invalid JSON number '" .. token .. "'")
    end
    local num = convertValidNumberString(token)
    if num == nil then
        decodeError(pos, "number out of range '" .. token .. "'")
    end
    return num, endPos + 1
end

local function parseArray(str, pos, depth)
    local arr = {}
    local len = #str
    local i = skipWhitespace(str, pos + 1)

    if i <= len and string.sub(str, i, i) == "]" then
        return arr, i + 1
    end

    local idx = 0
    while i <= len do
        local val
        val, i = parseValue(str, i, depth + 1)
        idx = idx + 1
        arr[idx] = val

        i = skipWhitespace(str, i)
        if i > len then
            decodeError(pos, "unterminated array")
        end
        local ch = string.sub(str, i, i)
        if ch == "]" then
            return arr, i + 1
        elseif ch == "," then
            i = skipWhitespace(str, i + 1)
        else
            decodeError(i, "expected ',' or ']' in array")
        end
    end

    decodeError(pos, "unterminated array")
end

local function parseObject(str, pos, depth)
    local obj = {}
    local len = #str
    local i = skipWhitespace(str, pos + 1)

    if i <= len and string.sub(str, i, i) == "}" then
        return obj, i + 1
    end

    while i <= len do
        if string.sub(str, i, i) ~= '"' then
            decodeError(i, "expected string key in object")
        end
        local key
        key, i = parseString(str, i)

        i = skipWhitespace(str, i)
        if i > len or string.sub(str, i, i) ~= ":" then
            decodeError(i, "expected ':' after object key")
        end

        i = skipWhitespace(str, i + 1)
        local val
        val, i = parseValue(str, i, depth + 1)
        obj[key] = val

        i = skipWhitespace(str, i)
        if i > len then
            decodeError(pos, "unterminated object")
        end
        local ch = string.sub(str, i, i)
        if ch == "}" then
            return obj, i + 1
        elseif ch == "," then
            i = skipWhitespace(str, i + 1)
        else
            decodeError(i, "expected ',' or '}' in object")
        end
    end

    decodeError(pos, "unterminated object")
end

parseValue = function(str, pos, depth)
    if depth > MAX_DEPTH then
        decodeError(pos, "maximum nesting depth exceeded")
    end

    pos = skipWhitespace(str, pos)
    if pos > #str then
        decodeError(pos, "unexpected end of JSON input")
    end

    local ch = string.sub(str, pos, pos)
    if ch == '"' then
        return parseString(str, pos)
    elseif ch == "{" then
        return parseObject(str, pos, depth)
    elseif ch == "[" then
        return parseArray(str, pos, depth)
    elseif ch == "t" then
        if string.sub(str, pos, pos + 3) == "true" then
            return true, pos + 4
        end
        decodeError(pos, "invalid literal")
    elseif ch == "f" then
        if string.sub(str, pos, pos + 4) == "false" then
            return false, pos + 5
        end
        decodeError(pos, "invalid literal")
    elseif ch == "n" then
        if string.sub(str, pos, pos + 3) == "null" then
            return nil, pos + 4
        end
        decodeError(pos, "invalid literal")
    elseif ch == "-" or (ch >= "0" and ch <= "9") then
        return parseNumber(str, pos)
    else
        decodeError(pos, "unexpected character '" .. ch .. "'")
    end
end

function M.decode(str)
    if type(str) ~= "string" then
        error("JSON decode error: expected string input, got " .. type(str))
    end

    local startPos = 1
    -- Tolerate leading UTF-8 BOM (EF BB BF)
    if string.sub(str, 1, 3) == string.char(239, 187, 191) then
        startPos = 4
    end

    local val, nextPos = parseValue(str, startPos, 0)
    nextPos = skipWhitespace(str, nextPos)
    if nextPos <= #str then
        decodeError(nextPos, "trailing characters after JSON value")
    end
    return val
end

function M.safeDecode(str)
    local ok, result = pcall(M.decode, str)
    if ok then
        return result, nil
    end
    return nil, tostring(result)
end

return M
