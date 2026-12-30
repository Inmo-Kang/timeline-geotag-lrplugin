#!/usr/bin/env python3
r"""Static verifier and LrC Lua 5.1 sandbox/invariant checker for TimelineGeotag.lrplugin.

Python 3.9+ standard library only. Fail-closed (exits with status 1 on any violation).

Checks performed on all TimelineGeotag.lrplugin/*.lua files, TranslatedStrings_*.txt, and SSOT:
  1. Full Lua 5.1 lexer (strings, long strings, line/block comments) rejecting Lua 5.2+
     short-string escapes (\x, \u, \z) and Lua 5.2+/5.3+ operators (&, |, standalone ~,
     <<, >>, //, ::), with strict bracket and control-block balance verification.
  2. Lua 5.2+ syntax/stdlib blocker (goto, table.unpack, bit32, utf8., adjacent << >> // ::).
  3. LrC sandbox forbidden globals blocker (all os.*, io.popen, package.*, debug.*,
     dofile, loadfile, setfenv, getfenv).
  4. Yield-unsafe pcall/_G.pcall/xpcall blocker (excluding LrTasks.pcall) when wrapping
     yielding LrC SDK / runner symbols.
  5. LrDate.timeToUserFormat explicit isGMT boolean check (and isGMT=false in GeotagDialog.lua).
  6. string.gsub / :gsub replacement safety check (preventing unescaped dynamic % hazards).
  7. All LOC "$$$/TimelineGeotag/<key>=..." keys and static i18n.t(..., "<key>"...)
     keys must exist in locales/en.json.
  8. GeotagDialog.lua and PluginInfoProvider.lua must use LrView.share(...) for
     form label widths (specifically LrView.share("label_width") in GeotagDialog.lua)
     and must contain zero fixed-pixel `width = <number>` declarations.
  9. Outside LocaleSafeJson.lua, zero direct `tonumber(` calls and zero floating-point
     `string.format` (%f/%e/%g/%a) calls (integer %d/%i/%u/%x/%o/%s/%q allowed).
 10. Zero hallucinated `LrDate.timeToComponents` references, and all `setRawMetadata`
     calls must only target "gps" or "gpsAltitude" keys (single-transaction Undo integrity).
 11. Zero external network module imports or references (`LrHttp`, `LrSocket`)
     enforcing the 100% offline invariant.
 12. Adobe ZString TranslatedStrings_{en,ko,es,ja,zh_cn,zh_tw}.txt full character-level
     state-machine & key parity verification.
 13. SSOT anti-drift check: python/matcher_cli.py must exist and no duplicate copy may
     exist at TimelineGeotag.lrplugin/python/matcher_cli.py.
 14. PythonRunner.lua hybrid runtime invariants: forbids `xattr -d` / `xattr -dr`
     in string literals (never strip Gatekeeper quarantine in executable code) and
     verifies `resolveBundledBinary`, `buildMatcherCommand`, and `findRuntime` exist.
 15. Info.lua metadata check: verifies `LrPluginInfoUrl` is declared as the expected
     GitHub repository URL string literal.
 16. Optional `luac5.1 -p` / `luac -p` bytecode syntax check (preferring `luac5.1`).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

ALLOWED_METADATA_KEYS: Set[str] = {"gps", "gpsAltitude"}
FORBIDDEN_NETWORK_MODULES: Set[str] = {"LrHttp", "LrSocket"}
EXPECTED_PLUGIN_INFO_URL = "https://github.com/Inmo-Kang/timeline-geotag-lrplugin"
SUPPORTED_LOCALES: Tuple[str, ...] = ("en", "ko", "es", "ja", "zh_cn", "zh_tw")
LOC_PREFIX = "$$$/TimelineGeotag/"
FLOAT_FORMAT_RE = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?[fFeEgGaA]")
HEX_NUM_RE = re.compile(r"^0[xX][0-9a-fA-F]+")
DEC_NUM_RE = re.compile(r"^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*")

TWO_CHAR_OPS: Set[str] = {"..", "==", "~=", "<=", ">="}
FORBIDDEN_TWO_CHAR_OPS: Set[str] = {"<<", ">>", "//", "::"}
FORBIDDEN_SINGLE_CHAR_OPS: Set[str] = {"&", "|", "~"}
FORBIDDEN_SANDBOX_CALLS: Set[str] = {"dofile", "loadfile", "setfenv", "getfenv"}
YIELDING_SDK_SYMBOLS: Set[str] = {
    "getTargetPhotos",
    "getMultipleSelectedOrAllPhotos",
    "batchGetRawMetadata",
    "batchGetFormattedMetadata",
    "withWriteAccessDo",
    "setRawMetadata",
    "execute",
    "presentModalDialog",
    "confirm",
    "message",
    "yield",
    "sleep",
    "runMatcher",
    "findPython",
    "findRuntime",
}
XATTR_DELETE_RE = re.compile(r"\bxattr\s+-[a-zA-Z]*d", re.IGNORECASE)
PYTHON_RUNNER_REQUIRED_SYMBOLS: Tuple[str, ...] = (
    "resolveBundledBinary",
    "buildMatcherCommand",
    "findRuntime",
)
ZSTRING_CARET_ALLOWED: Set[str] = {"^", "n", "r", "t", "[", "]", "{", "}", "'"}
OPEN_TO_CLOSE: Dict[str, str] = {"(": ")", "{": "}", "[": "]"}
CLOSE_TO_OPEN: Dict[str, str] = {")": "(", "}": "{", "]": "["}


@dataclass(frozen=True)
class Token:
    kind: str  # IDENT, NUMBER, STRING, PUNCT
    value: str
    line: int
    col: int


class LexError(Exception):
    def __init__(self, line: int, col: int, message: str) -> None:
        super().__init__(f"line {line}, col {col}: {message}")
        self.line = line
        self.col = col
        self.message = message


def _advance_pos(text: str, start: int, end: int, line: int, col: int) -> Tuple[int, int]:
    """Compute updated (line, col) after consuming text[start:end]."""
    chunk = text[start:end]
    nl_count = chunk.count("\n")
    if nl_count == 0:
        return line, col + (end - start)
    last_nl = chunk.rfind("\n")
    return line + nl_count, len(chunk) - last_nl


def _match_long_bracket_open(src: str, pos: int) -> Optional[Tuple[int, int]]:
    """If src[pos:] starts with `[=*[` return (eq_count, body_start_pos)."""
    n = len(src)
    if pos >= n or src[pos] != "[":
        return None
    i = pos + 1
    while i < n and src[i] == "=":
        i += 1
    if i < n and src[i] == "[":
        return (i - pos - 1, i + 1)
    return None


def _decode_short_string(src: str, pos: int, line: int, col: int) -> Tuple[str, int, int, int]:
    """Parse a Lua 5.1 short quoted string ('...' or "...")."""
    quote = src[pos]
    n = len(src)
    i = pos + 1
    cur_line, cur_col = line, col + 1
    chars: List[str] = []

    simple_escapes = {
        "a": "\a",
        "b": "\b",
        "f": "\f",
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "v": "\v",
        "\\": "\\",
        '"': '"',
        "'": "'",
    }

    while i < n:
        ch = src[i]
        if ch == quote:
            return "".join(chars), i + 1, cur_line, cur_col + 1
        if ch == "\n" or ch == "\r":
            raise LexError(line, col, f"Unterminated string literal ({quote}...{quote})")
        if ch == "\\":
            if i + 1 >= n:
                raise LexError(line, col, "Unterminated escape sequence in string literal")
            nxt = src[i + 1]
            if nxt in ("x", "u", "z"):
                raise LexError(
                    cur_line,
                    cur_col,
                    f"Lua 5.2+/5.3+ string escape '\\{nxt}' is forbidden in Lua 5.1",
                )
            if nxt in simple_escapes:
                chars.append(simple_escapes[nxt])
                i += 2
                cur_col += 2
            elif nxt == "\n":
                chars.append("\n")
                i += 2
                cur_line += 1
                cur_col = 1
            elif nxt == "\r":
                chars.append("\n")
                if i + 2 < n and src[i + 2] == "\n":
                    i += 3
                else:
                    i += 2
                cur_line += 1
                cur_col = 1
            elif nxt.isdigit():
                j = i + 1
                digits = []
                while j < n and len(digits) < 3 and src[j].isdigit():
                    digits.append(src[j])
                    j += 1
                code = int("".join(digits))
                if code > 255:
                    raise LexError(cur_line, cur_col, f"Decimal escape \\{''.join(digits)} out of range")
                chars.append(chr(code))
                cur_col += 1 + len(digits)
                i = j
            else:
                chars.append(nxt)
                i += 2
                cur_col += 2
        else:
            chars.append(ch)
            i += 1
            cur_col += 1

    raise LexError(line, col, f"Unterminated string literal ({quote}...{quote})")


def tokenize_lua(src: str) -> List[Token]:
    """Tokenize Lua 5.1 source code, stripping comments and whitespace."""
    # Tolerate UTF-8 BOM if present
    if src.startswith("\ufeff"):
        src = src[1:]

    tokens: List[Token] = []
    n = len(src)
    pos = 0
    line = 1
    col = 1

    # Skip optional shebang on first line
    if src.startswith("#!"):
        nl = src.find("\n")
        if nl == -1:
            return tokens
        pos = nl + 1
        line = 2
        col = 1

    while pos < n:
        ch = src[pos]

        # Whitespace
        if ch in " \t\r\f\v":
            pos += 1
            col += 1
            continue
        if ch == "\n":
            pos += 1
            line += 1
            col = 1
            continue

        # Comments: --[[...]] or --...
        if ch == "-" and pos + 1 < n and src[pos + 1] == "-":
            long_open = _match_long_bracket_open(src, pos + 2)
            if long_open is not None:
                eq_count, body_start = long_open
                close_delim = "]" + ("=" * eq_count) + "]"
                close_idx = src.find(close_delim, body_start)
                if close_idx == -1:
                    raise LexError(line, col, f"Unterminated long comment --[{'=' * eq_count}[")
                end_pos = close_idx + len(close_delim)
                line, col = _advance_pos(src, pos, end_pos, line, col)
                pos = end_pos
            else:
                nl = src.find("\n", pos + 2)
                if nl == -1:
                    pos = n
                else:
                    line += 1
                    col = 1
                    pos = nl + 1
            continue

        # Long string: [[...]] or [=[...]=]
        if ch == "[":
            long_open = _match_long_bracket_open(src, pos)
            if long_open is not None:
                eq_count, body_start = long_open
                close_delim = "]" + ("=" * eq_count) + "]"
                close_idx = src.find(close_delim, body_start)
                if close_idx == -1:
                    raise LexError(line, col, f"Unterminated long string [{'=' * eq_count}[")
                body = src[body_start:close_idx]
                if body.startswith("\r\n"):
                    body = body[2:]
                elif body.startswith("\n"):
                    body = body[1:]
                tokens.append(Token("STRING", body, line, col))
                end_pos = close_idx + len(close_delim)
                line, col = _advance_pos(src, pos, end_pos, line, col)
                pos = end_pos
                continue

        # Short string: "..." or '...'
        if ch in ('"', "'"):
            val, next_pos, next_line, next_col = _decode_short_string(src, pos, line, col)
            tokens.append(Token("STRING", val, line, col))
            pos, line, col = next_pos, next_line, next_col
            continue

        # Numbers (decimal or hex; dot followed by digit is float, '..' is concat)
        if ch.isdigit() or (ch == "." and pos + 1 < n and src[pos + 1].isdigit()):
            sub = src[pos:]
            m = HEX_NUM_RE.match(sub) or DEC_NUM_RE.match(sub)
            if not m:
                raise LexError(line, col, f"Malformed numeric literal starting at {sub[:12]!r}")
            lexeme = m.group(0)
            tokens.append(Token("NUMBER", lexeme, line, col))
            pos += len(lexeme)
            col += len(lexeme)
            continue

        # Identifiers & keywords
        if ch.isalpha() or ch == "_":
            m = IDENT_RE.match(src[pos:])
            assert m is not None
            lexeme = m.group(0)
            tokens.append(Token("IDENT", lexeme, line, col))
            pos += len(lexeme)
            col += len(lexeme)
            continue

        # Multi-character punctuation / operators
        if src[pos : pos + 3] == "...":
            tokens.append(Token("PUNCT", "...", line, col))
            pos += 3
            col += 3
            continue

        if src[pos : pos + 2] in TWO_CHAR_OPS:
            op = src[pos : pos + 2]
            tokens.append(Token("PUNCT", op, line, col))
            pos += 2
            col += 2
            continue

        if src[pos : pos + 2] in FORBIDDEN_TWO_CHAR_OPS:
            bad_op = src[pos : pos + 2]
            raise LexError(
                line,
                col,
                f"Lua 5.2+/5.3+ operator '{bad_op}' is forbidden in Lua 5.1",
            )

        if ch in FORBIDDEN_SINGLE_CHAR_OPS:
            raise LexError(
                line,
                col,
                f"Lua 5.3+ bitwise operator '{ch}' is forbidden in Lua 5.1",
            )

        # Single-character punctuation / operators
        if ch in "()[]{}.,:;+-*/%^#<>=":
            tokens.append(Token("PUNCT", ch, line, col))
            pos += 1
            col += 1
            continue

        raise LexError(line, col, f"Unexpected character {ch!r}")

    return tokens


def check_balance(tokens: Sequence[Token]) -> List[str]:
    """Verify strict Lua 5.1 bracket and control-block nesting balance."""
    errors: List[str] = []
    # Stack items: (kind, state, line, col)
    # kind in {"(", "{", "[", "function", "if", "elseif", "for", "while", "do", "repeat"}
    stack: List[Tuple[str, str, int, int]] = []

    for idx, tok in enumerate(tokens):
        prev_tok = tokens[idx - 1] if idx > 0 else None
        is_member_name = (
            prev_tok is not None
            and prev_tok.kind == "PUNCT"
            and prev_tok.value in (".", ":")
        )

        if tok.kind == "PUNCT":
            if tok.value in OPEN_TO_CLOSE:
                stack.append((tok.value, "bracket", tok.line, tok.col))
            elif tok.value in CLOSE_TO_OPEN:
                expected_open = CLOSE_TO_OPEN[tok.value]
                if not stack:
                    errors.append(
                        f"line {tok.line}, col {tok.col}: unmatched closing '{tok.value}'"
                    )
                elif stack[-1][0] != expected_open:
                    top_kind, _, top_line, _ = stack[-1]
                    errors.append(
                        f"line {tok.line}, col {tok.col}: mismatched closing '{tok.value}' "
                        f"(expected match for '{top_kind}' opened at line {top_line})"
                    )
                else:
                    stack.pop()
            continue

        if tok.kind != "IDENT" or is_member_name:
            continue

        kw = tok.value
        if kw == "function":
            stack.append(("function", "body", tok.line, tok.col))
        elif kw == "if":
            stack.append(("if", "expect_then", tok.line, tok.col))
        elif kw == "then":
            if not stack or stack[-1][1] != "expect_then":
                errors.append(
                    f"line {tok.line}, col {tok.col}: unexpected 'then' without matching 'if'/'elseif'"
                )
            else:
                _, _, orig_line, orig_col = stack.pop()
                stack.append(("if", "if_body", orig_line, orig_col))
        elif kw == "elseif":
            if not stack or stack[-1][0] != "if" or stack[-1][1] != "if_body":
                errors.append(
                    f"line {tok.line}, col {tok.col}: unexpected 'elseif' outside 'if ... then' block"
                )
            else:
                stack.pop()
                stack.append(("elseif", "expect_then", tok.line, tok.col))
        elif kw == "else":
            if not stack or stack[-1][0] != "if" or stack[-1][1] != "if_body":
                errors.append(
                    f"line {tok.line}, col {tok.col}: unexpected 'else' outside 'if ... then' block"
                )
            else:
                stack.pop()
                stack.append(("if", "else_body", tok.line, tok.col))
        elif kw == "for":
            stack.append(("for", "expect_do", tok.line, tok.col))
        elif kw == "while":
            stack.append(("while", "expect_do", tok.line, tok.col))
        elif kw == "do":
            if stack and stack[-1][0] in ("for", "while") and stack[-1][1] == "expect_do":
                kind, _, orig_line, orig_col = stack.pop()
                stack.append((kind, "body", orig_line, orig_col))
            else:
                stack.append(("do", "body", tok.line, tok.col))
        elif kw == "repeat":
            stack.append(("repeat", "body", tok.line, tok.col))
        elif kw == "until":
            if not stack or stack[-1][0] != "repeat":
                top_desc = (
                    f"'{stack[-1][0]}' from line {stack[-1][2]}" if stack else "nothing"
                )
                errors.append(
                    f"line {tok.line}, col {tok.col}: unexpected 'until' (top of stack is {top_desc})"
                )
            else:
                stack.pop()
        elif kw == "end":
            if not stack:
                errors.append(f"line {tok.line}, col {tok.col}: unmatched 'end'")
            else:
                top_kind, top_state, top_line, _ = stack[-1]
                if top_kind in ("function", "if", "for", "while", "do") and top_state in (
                    "body",
                    "if_body",
                    "else_body",
                ):
                    stack.pop()
                else:
                    errors.append(
                        f"line {tok.line}, col {tok.col}: unexpected 'end' for "
                        f"'{top_kind}' ({top_state}) opened at line {top_line}"
                    )

    for kind, state, open_line, open_col in stack:
        errors.append(
            f"line {open_line}, col {open_col}: unclosed '{kind}' ({state}) at end of file"
        )

    return errors


def _split_call_args(tokens: Sequence[Token], open_paren_idx: int) -> Optional[Tuple[List[List[Token]], int]]:
    """Given index of '(' token, return (list_of_arg_token_lists, close_paren_idx)."""
    n = len(tokens)
    if open_paren_idx >= n or tokens[open_paren_idx].kind != "PUNCT" or tokens[open_paren_idx].value != "(":
        return None
    depth = 1
    args: List[List[Token]] = []
    current: List[Token] = []
    i = open_paren_idx + 1
    while i < n:
        tok = tokens[i]
        if tok.kind == "PUNCT":
            if tok.value in ("(", "{", "["):
                depth += 1
                current.append(tok)
            elif tok.value in (")", "}", "]"):
                depth -= 1
                if depth == 0:
                    if tok.value != ")":
                        return None
                    if current or args:
                        args.append(current)
                    return args, i
                current.append(tok)
            elif tok.value == "," and depth == 1:
                args.append(current)
                current = []
            else:
                current.append(tok)
        else:
            current.append(tok)
        i += 1
    return None


def check_locale_keys(
    tokens: Sequence[Token], en_keys: Set[str]
) -> Tuple[List[str], int, int]:
    """Verify all LOC '$$$/TimelineGeotag/<key>=...' and static i18n.t(..., '<key>') keys."""
    errors: List[str] = []
    loc_checked = 0
    i18n_checked = 0
    n = len(tokens)

    for idx, tok in enumerate(tokens):
        # 1. Check LOC "$$$/..." or LOC("$$$/...")
        if tok.kind == "IDENT" and tok.value == "LOC":
            str_tok: Optional[Token] = None
            if idx + 1 < n and tokens[idx + 1].kind == "STRING":
                str_tok = tokens[idx + 1]
            elif (
                idx + 2 < n
                and tokens[idx + 1].kind == "PUNCT"
                and tokens[idx + 1].value == "("
                and tokens[idx + 2].kind == "STRING"
            ):
                str_tok = tokens[idx + 2]

            if str_tok is not None:
                raw = str_tok.value
                if not raw.startswith(LOC_PREFIX) or "=" not in raw:
                    errors.append(
                        f"line {str_tok.line}: malformed LOC string {raw!r} "
                        f"(expected '{LOC_PREFIX}<key>=<default>')"
                    )
                else:
                    key = raw[len(LOC_PREFIX) :].split("=", 1)[0]
                    loc_checked += 1
                    if key not in en_keys:
                        errors.append(
                            f"line {str_tok.line}: LOC key {key!r} not found in locales/en.json"
                        )

        # 2. Check i18n.t(locale, "<key>", ...)
        if (
            tok.kind == "IDENT"
            and tok.value == "i18n"
            and idx + 3 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value == "."
            and tokens[idx + 2].kind == "IDENT"
            and tokens[idx + 2].value == "t"
            and tokens[idx + 3].kind == "PUNCT"
            and tokens[idx + 3].value == "("
        ):
            parsed = _split_call_args(tokens, idx + 3)
            if parsed is not None:
                args, _ = parsed
                if len(args) >= 2 and len(args[1]) == 1 and args[1][0].kind == "STRING":
                    key_tok = args[1][0]
                    i18n_checked += 1
                    if key_tok.value not in en_keys:
                        errors.append(
                            f"line {key_tok.line}: i18n.t key {key_tok.value!r} not found in locales/en.json"
                        )

    return errors, loc_checked, i18n_checked


def check_ui_widths(filename: str, tokens: Sequence[Token]) -> List[str]:
    """Enforce LrView.share(...) usage and zero fixed pixel `width = <number>` in UI Lua files."""
    if filename not in ("GeotagDialog.lua", "PluginInfoProvider.lua"):
        return []

    errors: List[str] = []
    n = len(tokens)
    share_names: Set[str] = set()

    for idx, tok in enumerate(tokens):
        # Detect LrView.share("...")
        if (
            tok.kind == "IDENT"
            and tok.value == "LrView"
            and idx + 5 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value == "."
            and tokens[idx + 2].kind == "IDENT"
            and tokens[idx + 2].value == "share"
            and tokens[idx + 3].kind == "PUNCT"
            and tokens[idx + 3].value == "("
            and tokens[idx + 4].kind == "STRING"
        ):
            share_names.add(tokens[idx + 4].value)

        # Forbid `width = <number>` (or `width = -<number>`)
        if tok.kind == "IDENT" and tok.value == "width" and idx + 2 < n:
            if tokens[idx + 1].kind == "PUNCT" and tokens[idx + 1].value == "=":
                val_tok = tokens[idx + 2]
                if val_tok.kind == "NUMBER":
                    errors.append(
                        f"line {tok.line}: fixed pixel 'width = {val_tok.value}' is forbidden; "
                        f"use LrView.share(...) or width_in_chars"
                    )
                elif (
                    val_tok.kind == "PUNCT"
                    and val_tok.value == "-"
                    and idx + 3 < n
                    and tokens[idx + 3].kind == "NUMBER"
                ):
                    errors.append(
                        f"line {tok.line}: fixed pixel 'width = -{tokens[idx + 3].value}' is forbidden"
                    )

    if filename == "GeotagDialog.lua":
        if "label_width" not in share_names:
            errors.append(
                "missing required LrView.share(\"label_width\") for locale-safe form label alignment"
            )
    elif filename == "PluginInfoProvider.lua":
        if not any("label_width" in name for name in share_names):
            errors.append(
                "missing required LrView.share(\"...label_width...\") for locale-safe form label alignment"
            )

    return errors


def check_locale_numeric_safety(filename: str, tokens: Sequence[Token]) -> List[str]:
    """Outside LocaleSafeJson.lua, ban direct tonumber() and floating-point string.format()."""
    if filename == "LocaleSafeJson.lua":
        return []

    errors: List[str] = []
    n = len(tokens)

    for idx, tok in enumerate(tokens):
        prev_tok = tokens[idx - 1] if idx > 0 else None
        is_member = (
            prev_tok is not None
            and prev_tok.kind == "PUNCT"
            and prev_tok.value in (".", ":")
        )

        # 1. Ban direct tonumber(...) or _G.tonumber(...)
        if tok.kind == "IDENT" and tok.value == "tonumber":
            if (not is_member) or (
                idx >= 2
                and tokens[idx - 2].kind == "IDENT"
                and tokens[idx - 2].value == "_G"
                and prev_tok is not None
                and prev_tok.value == "."
            ):
                errors.append(
                    f"line {tok.line}: direct 'tonumber' call is forbidden outside LocaleSafeJson.lua; "
                    f"use LocaleSafeJson.safeToNumber()"
                )

        # 2. Ban string.format with floating-point specifiers (%f/%e/%g/%a) or non-literal format
        if (
            tok.kind == "IDENT"
            and tok.value == "string"
            and idx + 3 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value == "."
            and tokens[idx + 2].kind == "IDENT"
            and tokens[idx + 2].value == "format"
            and tokens[idx + 3].kind == "PUNCT"
            and tokens[idx + 3].value == "("
        ):
            parsed = _split_call_args(tokens, idx + 3)
            if parsed is None or not parsed[0]:
                errors.append(f"line {tok.line}: could not parse string.format(...) arguments")
            else:
                fmt_arg = parsed[0][0]
                if len(fmt_arg) == 1 and fmt_arg[0].kind == "STRING":
                    fmt_str = fmt_arg[0].value
                    cleaned = fmt_str.replace("%%", "")
                    m = FLOAT_FORMAT_RE.search(cleaned)
                    if m:
                        errors.append(
                            f"line {tok.line}: floating-point specifier '{m.group(0)}' in "
                            f"string.format() is forbidden outside LocaleSafeJson.lua; "
                            f"use LocaleSafeJson.safeFormatNumber()"
                        )
                else:
                    errors.append(
                        f"line {tok.line}: non-literal format string in string.format() "
                        f"is forbidden outside LocaleSafeJson.lua"
                    )

        # 3. Also guard colon method syntax: ("%.2f"):format(x)
        if (
            tok.kind == "IDENT"
            and tok.value == "format"
            and prev_tok is not None
            and prev_tok.kind == "PUNCT"
            and prev_tok.value == ":"
            and idx + 1 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value == "("
        ):
            errors.append(
                f"line {tok.line}: ':format(...)' method syntax is forbidden outside LocaleSafeJson.lua; "
                f"use integer string.format() or LocaleSafeJson.safeFormatNumber()"
            )

    return errors


def check_lrc_sdk_invariants(filename: str, tokens: Sequence[Token]) -> List[str]:
    """Enforce zero LrDate.timeToComponents and restrict setRawMetadata keys to gps/gpsAltitude."""
    errors: List[str] = []
    n = len(tokens)
    gps_write_count = 0

    for idx, tok in enumerate(tokens):
        # 1. Ban hallucinated LrDate.timeToComponents everywhere
        if tok.kind == "IDENT" and tok.value == "timeToComponents":
            errors.append(
                f"line {tok.line}: hallucinated LrC SDK symbol 'timeToComponents' is forbidden; "
                f"use dateTimeOriginalISO8601 + LrDate.timeFromComponents / LrDate.timeToUserFormat"
            )
        if tok.kind == "STRING" and tok.value == "timeToComponents":
            errors.append(
                f"line {tok.line}: string reference to hallucinated symbol 'timeToComponents' is forbidden"
            )

        # 2. Restrict setRawMetadata keys strictly to "gps" and "gpsAltitude"
        if (
            tok.kind == "IDENT"
            and tok.value == "setRawMetadata"
            and idx + 1 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value == "("
        ):
            prev_tok = tokens[idx - 1] if idx > 0 else None
            is_colon_call = (
                prev_tok is not None
                and prev_tok.kind == "PUNCT"
                and prev_tok.value == ":"
            )
            parsed = _split_call_args(tokens, idx + 1)
            if parsed is None:
                errors.append(f"line {tok.line}: could not parse setRawMetadata(...) call")
                continue
            args, _ = parsed
            key_arg_idx = 0 if is_colon_call else 1
            if len(args) <= key_arg_idx:
                errors.append(f"line {tok.line}: setRawMetadata(...) missing key argument")
                continue
            key_arg = args[key_arg_idx]
            if len(key_arg) != 1 or key_arg[0].kind != "STRING":
                errors.append(
                    f"line {tok.line}: setRawMetadata(...) key must be a static string literal "
                    f"('gps' or 'gpsAltitude')"
                )
            else:
                key_val = key_arg[0].value
                if key_val not in ALLOWED_METADATA_KEYS:
                    errors.append(
                        f"line {tok.line}: forbidden setRawMetadata key {key_val!r} "
                        f"(only {sorted(ALLOWED_METADATA_KEYS)} are permitted to protect LrC Undo)"
                    )
                elif key_val == "gps":
                    gps_write_count += 1

    if filename == "GeotagDialog.lua" and gps_write_count == 0:
        errors.append("expected at least one setRawMetadata(\"gps\", ...) call in GeotagDialog.lua")

    return errors


def check_offline_invariant(tokens: Sequence[Token]) -> List[str]:
    """Ensure zero imports or references to LrHttp / LrSocket."""
    errors: List[str] = []
    for tok in tokens:
        if tok.kind in ("IDENT", "STRING") and tok.value in FORBIDDEN_NETWORK_MODULES:
            errors.append(
                f"line {tok.line}: external network module '{tok.value}' is strictly forbidden "
                f"(100% offline invariant)"
            )
    return errors


def check_python_runner_invariants(filename: str, tokens: Sequence[Token]) -> List[str]:
    """Enforce v1.1.0 hybrid runtime & Gatekeeper security invariants on PythonRunner.lua."""
    if filename != "PythonRunner.lua":
        return []

    errors: List[str] = []
    ident_names: Set[str] = set()

    for tok in tokens:
        if tok.kind == "IDENT":
            ident_names.add(tok.value)
        elif tok.kind == "STRING":
            if (
                "xattr -d" in tok.value.lower()
                or "xattr -dr" in tok.value.lower()
                or XATTR_DELETE_RE.search(tok.value) is not None
            ):
                errors.append(
                    f"line {tok.line}: PythonRunner.lua must NEVER invoke 'xattr -d' / 'xattr -dr' "
                    f"to strip macOS Gatekeeper quarantine attributes (read-only 'xattr -p' only)"
                )

    for sym in PYTHON_RUNNER_REQUIRED_SYMBOLS:
        if sym not in ident_names:
            errors.append(
                f"PythonRunner.lua missing required v1.1.0 hybrid runtime symbol '{sym}'"
            )

    return errors


def check_info_lua_metadata(filename: str, tokens: Sequence[Token]) -> List[str]:
    """Verify Info.lua declares LrPluginInfoUrl with the expected GitHub repository URL."""
    if filename != "Info.lua":
        return []

    errors: List[str] = []
    n = len(tokens)
    found = False

    for idx, tok in enumerate(tokens):
        if tok.kind == "IDENT" and tok.value == "LrPluginInfoUrl":
            prev_tok = tokens[idx - 1] if idx > 0 else None
            if prev_tok is not None and prev_tok.kind == "PUNCT" and prev_tok.value in (".", ":"):
                continue
            if (
                idx + 2 < n
                and tokens[idx + 1].kind == "PUNCT"
                and tokens[idx + 1].value == "="
            ):
                found = True
                val_tok = tokens[idx + 2]
                if val_tok.kind != "STRING" or not val_tok.value.strip():
                    errors.append(
                        f"line {tok.line}: LrPluginInfoUrl must be a non-empty string literal "
                        f"({EXPECTED_PLUGIN_INFO_URL!r})"
                    )
                elif val_tok.value != EXPECTED_PLUGIN_INFO_URL:
                    errors.append(
                        f"line {tok.line}: LrPluginInfoUrl must equal {EXPECTED_PLUGIN_INFO_URL!r}, "
                        f"got {val_tok.value!r}"
                    )

    if not found:
        errors.append(
            f"Info.lua missing required LrPluginInfoUrl = {EXPECTED_PLUGIN_INFO_URL!r}"
        )

    return errors


def _is_global_ident(tokens: Sequence[Token], idx: int) -> bool:
    """Return True if tokens[idx] is a non-member identifier or accessed via _G.<ident>."""
    if idx <= 0:
        return True
    prev_tok = tokens[idx - 1]
    if prev_tok.kind == "PUNCT" and prev_tok.value in (".", ":"):
        return (
            prev_tok.value == "."
            and idx >= 2
            and tokens[idx - 2].kind == "IDENT"
            and tokens[idx - 2].value == "_G"
        )
    return True


def check_lua51_syntax_and_escapes(tokens: Sequence[Token]) -> List[str]:
    """Block Lua 5.2+/5.3+ keywords, stdlib modules, and adjacent multi-char operators."""
    errors: List[str] = []
    n = len(tokens)
    adjacent_pairs = {("<", "<"), (">", ">"), ("/", "/"), (":", ":")}

    for idx, tok in enumerate(tokens):
        # Defense-in-depth: detect adjacent multi-char Lua 5.2/5.3 operators by (line, col)
        if tok.kind == "PUNCT" and idx + 1 < n:
            nxt = tokens[idx + 1]
            if (
                nxt.kind == "PUNCT"
                and nxt.line == tok.line
                and nxt.col == tok.col + len(tok.value)
                and (tok.value, nxt.value) in adjacent_pairs
            ):
                errors.append(
                    f"line {tok.line}, col {tok.col}: Lua 5.2+/5.3+ operator "
                    f"'{tok.value}{nxt.value}' is forbidden in Lua 5.1"
                )

        if tok.kind != "IDENT":
            continue

        prev_tok = tokens[idx - 1] if idx > 0 else None
        is_member = (
            prev_tok is not None
            and prev_tok.kind == "PUNCT"
            and prev_tok.value in (".", ":")
        )

        # 1. Lua 5.2+ `goto` keyword (non-member)
        if tok.value == "goto" and not is_member:
            errors.append(
                f"line {tok.line}: Lua 5.2+ 'goto' statement is forbidden in Lua 5.1"
            )

        # 2. Lua 5.2+ `table.unpack`
        if (
            tok.value == "table"
            and _is_global_ident(tokens, idx)
            and idx + 2 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value == "."
            and tokens[idx + 2].kind == "IDENT"
            and tokens[idx + 2].value == "unpack"
        ):
            errors.append(
                f"line {tok.line}: Lua 5.2+ 'table.unpack' is forbidden in Lua 5.1; use unpack()"
            )

        # 3. Lua 5.2 `bit32` library (non-member or _G.bit32)
        if tok.value == "bit32" and _is_global_ident(tokens, idx):
            errors.append(
                f"line {tok.line}: Lua 5.2 'bit32' library is forbidden in Lua 5.1"
            )

        # 4. Lua 5.3 `utf8.` module access
        if (
            tok.value == "utf8"
            and _is_global_ident(tokens, idx)
            and idx + 1 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value in (".", "[")
        ):
            errors.append(
                f"line {tok.line}: Lua 5.3 'utf8' library is forbidden in Lua 5.1"
            )

    return errors


def check_sandbox_globals(tokens: Sequence[Token]) -> List[str]:
    """Block LrC sandbox-forbidden Lua globals: os.*, io.popen, package.*, debug.*, dofile/loadfile/setfenv/getfenv."""
    errors: List[str] = []
    n = len(tokens)

    for idx, tok in enumerate(tokens):
        if tok.kind != "IDENT":
            continue
        if not _is_global_ident(tokens, idx):
            continue

        # 1. Ban ALL `os` usage (os.*, os[...], and standalone global os reference)
        if tok.value == "os":
            if (
                idx + 2 < n
                and tokens[idx + 1].kind == "PUNCT"
                and tokens[idx + 1].value == "."
                and tokens[idx + 2].kind == "IDENT"
            ):
                errors.append(
                    f"line {tok.line}: LrC sandbox forbids 'os.{tokens[idx + 2].value}'; "
                    f"use LrFileUtils / LrDate / LrPathUtils"
                )
            elif (
                idx + 1 < n
                and tokens[idx + 1].kind == "PUNCT"
                and tokens[idx + 1].value == "["
            ):
                errors.append(
                    f"line {tok.line}: LrC sandbox forbids 'os[...]' access; "
                    f"use LrFileUtils / LrDate / LrPathUtils"
                )
            else:
                errors.append(
                    f"line {tok.line}: LrC sandbox forbids global 'os' reference; "
                    f"use LrFileUtils / LrDate / LrPathUtils"
                )
            continue

        # 2. Ban `io.popen` / `io["popen"]`
        if tok.value == "io":
            if (
                idx + 2 < n
                and tokens[idx + 1].kind == "PUNCT"
                and tokens[idx + 1].value == "."
                and tokens[idx + 2].kind == "IDENT"
                and tokens[idx + 2].value == "popen"
            ):
                errors.append(
                    f"line {tok.line}: LrC sandbox forbids 'io.popen'; use LrTasks.execute()"
                )
            elif (
                idx + 2 < n
                and tokens[idx + 1].kind == "PUNCT"
                and tokens[idx + 1].value == "["
                and tokens[idx + 2].kind == "STRING"
                and tokens[idx + 2].value == "popen"
            ):
                errors.append(
                    f"line {tok.line}: LrC sandbox forbids 'io[\"popen\"]'; use LrTasks.execute()"
                )
            continue

        # 3. Ban `package.*` and `debug.*`
        if tok.value in ("package", "debug"):
            if (
                idx + 1 < n
                and tokens[idx + 1].kind == "PUNCT"
                and tokens[idx + 1].value in (".", "[")
            ):
                errors.append(
                    f"line {tok.line}: LrC sandbox forbids '{tok.value}.*' module access"
                )
            continue

        # 4. Ban `dofile`, `loadfile`, `setfenv`, `getfenv`
        if tok.value in FORBIDDEN_SANDBOX_CALLS:
            errors.append(
                f"line {tok.line}: LrC sandbox forbids global '{tok.value}'"
            )

    return errors


def check_yield_pcall_safety(filename: str, tokens: Sequence[Token]) -> List[str]:
    """Reject standard pcall/_G.pcall/xpcall wrapping yielding LrC SDK symbols (require LrTasks.pcall)."""
    _ = filename
    errors: List[str] = []
    n = len(tokens)

    for idx, tok in enumerate(tokens):
        if tok.kind != "IDENT" or tok.value not in ("pcall", "xpcall"):
            continue
        if idx + 1 >= n or tokens[idx + 1].kind != "PUNCT" or tokens[idx + 1].value != "(":
            continue

        prev_tok = tokens[idx - 1] if idx > 0 else None
        if prev_tok is not None and prev_tok.kind == "PUNCT" and prev_tok.value in (".", ":"):
            # Explicitly exclude LrTasks.pcall(...)
            if (
                prev_tok.value == "."
                and idx >= 2
                and tokens[idx - 2].kind == "IDENT"
                and tokens[idx - 2].value == "LrTasks"
                and tok.value == "pcall"
            ):
                continue
            # Scan _G.pcall(...) and _G.xpcall(...)
            if not (
                prev_tok.value == "."
                and idx >= 2
                and tokens[idx - 2].kind == "IDENT"
                and tokens[idx - 2].value == "_G"
            ):
                continue

        parsed = _split_call_args(tokens, idx + 1)
        if parsed is None:
            errors.append(f"line {tok.line}: could not parse {tok.value}(...) arguments")
            continue

        args, _ = parsed
        seen_syms: Set[str] = set()
        for arg_tokens in args:
            for arg_tok in arg_tokens:
                if (
                    arg_tok.kind == "IDENT"
                    and arg_tok.value in YIELDING_SDK_SYMBOLS
                    and arg_tok.value not in seen_syms
                ):
                    seen_syms.add(arg_tok.value)
                    errors.append(
                        f"line {tok.line}: yield-unsafe '{tok.value}(...)' wraps yielding symbol "
                        f"'{arg_tok.value}' (line {arg_tok.line}); use LrTasks.pcall(...) instead"
                    )

    return errors


def _validate_time_to_user_format_args(
    filename: str, line: int, call_args: List[List[Token]]
) -> List[str]:
    """Validate arguments passed to LrDate.timeToUserFormat(time, format, isGMT)."""
    errors: List[str] = []
    if len(call_args) < 3 or len(call_args[2]) != 1:
        errors.append(
            f"line {line}: LrDate.timeToUserFormat(...) must explicitly pass a boolean "
            f"3rd argument isGMT (true or false)"
        )
        return errors

    is_gmt_tok = call_args[2][0]
    if is_gmt_tok.kind != "IDENT" or is_gmt_tok.value not in ("true", "false"):
        errors.append(
            f"line {line}: LrDate.timeToUserFormat(...) 3rd argument isGMT must be an "
            f"explicit boolean literal ('true' or 'false'), got {is_gmt_tok.value!r}"
        )
        return errors

    if filename == "GeotagDialog.lua" and is_gmt_tok.value != "false":
        errors.append(
            f"line {line}: LrDate.timeToUserFormat(...) in GeotagDialog.lua must pass "
            f"isGMT = false (local wall-clock recovery from dateTimeOriginal), got 'true'"
        )
    return errors


def check_date_time_to_user_format(filename: str, tokens: Sequence[Token]) -> List[str]:
    """Verify every LrDate.timeToUserFormat call explicitly passes boolean isGMT (and false in GeotagDialog.lua)."""
    errors: List[str] = []
    n = len(tokens)

    for idx, tok in enumerate(tokens):
        # Case 1: Direct call `LrDate.timeToUserFormat(...)`
        if (
            tok.kind == "IDENT"
            and tok.value == "LrDate"
            and idx + 3 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value == "."
            and tokens[idx + 2].kind == "IDENT"
            and tokens[idx + 2].value == "timeToUserFormat"
            and tokens[idx + 3].kind == "PUNCT"
            and tokens[idx + 3].value == "("
        ):
            parsed = _split_call_args(tokens, idx + 3)
            if parsed is None:
                errors.append(
                    f"line {tok.line}: could not parse LrDate.timeToUserFormat(...) arguments"
                )
            else:
                errors.extend(_validate_time_to_user_format_args(filename, tok.line, parsed[0]))
            continue

        # Case 2: Protected call `pcall(LrDate.timeToUserFormat, ...)` / `LrTasks.pcall(...)` / `_G.pcall(...)`
        if (
            tok.kind == "IDENT"
            and tok.value == "pcall"
            and idx + 1 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value == "("
        ):
            parsed = _split_call_args(tokens, idx + 1)
            if parsed is None or not parsed[0]:
                continue
            args = parsed[0]
            first_arg = args[0]
            if (
                len(first_arg) == 3
                and first_arg[0].kind == "IDENT"
                and first_arg[0].value == "LrDate"
                and first_arg[1].kind == "PUNCT"
                and first_arg[1].value == "."
                and first_arg[2].kind == "IDENT"
                and first_arg[2].value == "timeToUserFormat"
            ):
                errors.extend(
                    _validate_time_to_user_format_args(filename, tok.line, args[1:])
                )

    return errors


def _is_single_table_literal(expr_tokens: Sequence[Token]) -> bool:
    """Return True iff expr_tokens is a single balanced `{...}` table literal."""
    if len(expr_tokens) < 2:
        return False
    if expr_tokens[0].kind != "PUNCT" or expr_tokens[0].value != "{":
        return False
    if expr_tokens[-1].kind != "PUNCT" or expr_tokens[-1].value != "}":
        return False
    depth = 0
    for i, t in enumerate(expr_tokens):
        if t.kind == "PUNCT":
            if t.value == "{":
                depth += 1
            elif t.value == "}":
                depth -= 1
                if depth == 0 and i != len(expr_tokens) - 1:
                    return False
                if depth < 0:
                    return False
    return depth == 0


def _is_valid_gsub_repl_string(s: str) -> Tuple[bool, Optional[str]]:
    """Verify every '%' in a Lua gsub replacement string is '%%' or '%0'..'%'9."""
    i = 0
    n = len(s)
    while i < n:
        if s[i] == "%":
            if i + 1 >= n:
                return False, "dangling '%' at end of gsub replacement string literal"
            nxt = s[i + 1]
            if nxt == "%" or ("0" <= nxt <= "9"):
                i += 2
                continue
            return False, f"invalid capture sequence '%{nxt}' in gsub replacement string literal"
        i += 1
    return True, None


def _collect_declared_functions(tokens: Sequence[Token]) -> Set[str]:
    """Collect declared local/global function identifier names in a Lua file."""
    declared: Set[str] = set()
    n = len(tokens)
    for idx, tok in enumerate(tokens):
        # `local function <name>(`
        if (
            tok.kind == "IDENT"
            and tok.value == "local"
            and idx + 3 < n
            and tokens[idx + 1].kind == "IDENT"
            and tokens[idx + 1].value == "function"
            and tokens[idx + 2].kind == "IDENT"
            and tokens[idx + 3].kind == "PUNCT"
            and tokens[idx + 3].value == "("
        ):
            declared.add(tokens[idx + 2].value)
            continue

        # `function <name>(` (top-level or local named function, not `function M.foo(`)
        if (
            tok.kind == "IDENT"
            and tok.value == "function"
            and idx + 2 < n
            and tokens[idx + 1].kind == "IDENT"
            and tokens[idx + 2].kind == "PUNCT"
            and tokens[idx + 2].value == "("
        ):
            declared.add(tokens[idx + 1].value)
            continue

        # `<name> = function(` (plain identifier assigned an anonymous function)
        if (
            tok.kind == "IDENT"
            and _is_global_ident(tokens, idx)
            and idx + 3 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value == "="
            and tokens[idx + 2].kind == "IDENT"
            and tokens[idx + 2].value == "function"
            and tokens[idx + 3].kind == "PUNCT"
            and tokens[idx + 3].value == "("
        ):
            declared.add(tokens[idx].value)
    return declared


def check_gsub_safety(tokens: Sequence[Token]) -> List[str]:
    """Ensure every string.gsub / :gsub replacement is safe against unescaped '%' capture crashes."""
    errors: List[str] = []
    declared_funcs = _collect_declared_functions(tokens)
    n = len(tokens)

    for idx, tok in enumerate(tokens):
        open_paren_idx: Optional[int] = None
        repl_arg_idx: int = -1
        call_desc = ""

        # Case 1: string.gsub(s, pat, repl [, n])
        if (
            tok.kind == "IDENT"
            and tok.value == "string"
            and _is_global_ident(tokens, idx)
            and idx + 3 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value == "."
            and tokens[idx + 2].kind == "IDENT"
            and tokens[idx + 2].value == "gsub"
            and tokens[idx + 3].kind == "PUNCT"
            and tokens[idx + 3].value == "("
        ):
            open_paren_idx = idx + 3
            repl_arg_idx = 2
            call_desc = "string.gsub"

        # Case 2: expr:gsub(pat, repl [, n])
        elif (
            tok.kind == "IDENT"
            and tok.value == "gsub"
            and idx > 0
            and tokens[idx - 1].kind == "PUNCT"
            and tokens[idx - 1].value == ":"
            and idx + 1 < n
            and tokens[idx + 1].kind == "PUNCT"
            and tokens[idx + 1].value == "("
        ):
            open_paren_idx = idx + 1
            repl_arg_idx = 1
            call_desc = ":gsub"

        if open_paren_idx is None:
            continue

        parsed = _split_call_args(tokens, open_paren_idx)
        if parsed is None:
            errors.append(f"line {tok.line}: could not parse {call_desc}(...) arguments")
            continue

        args, _ = parsed
        if len(args) <= repl_arg_idx or not args[repl_arg_idx]:
            errors.append(f"line {tok.line}: {call_desc}(...) missing replacement argument")
            continue

        repl = args[repl_arg_idx]

        # (a) inline `function(...) ... end`
        if (
            repl[0].kind == "IDENT"
            and repl[0].value == "function"
            and repl[-1].kind == "IDENT"
            and repl[-1].value == "end"
        ):
            continue

        # (b) declared function identifier in the file
        if len(repl) == 1 and repl[0].kind == "IDENT" and repl[0].value in declared_funcs:
            continue

        # (c) table literal `{...}`
        if _is_single_table_literal(repl):
            continue

        # (d) pre-escaped constant identifier ending in `_REPL`
        if len(repl) == 1 and repl[0].kind == "IDENT" and repl[0].value.endswith("_REPL"):
            continue

        # (e) single STRING literal with valid %% / %0..%9 only
        if len(repl) == 1 and repl[0].kind == "STRING":
            valid_str, reason = _is_valid_gsub_repl_string(repl[0].value)
            if not valid_str:
                errors.append(f"line {tok.line}: unsafe {call_desc}(...) replacement: {reason}")
            continue

        # Otherwise: unsafe dynamic replacement expression
        preview = " ".join(t.value for t in repl[:6])
        errors.append(
            f"line {tok.line}: unsafe dynamic {call_desc}(...) replacement ({preview!r}); "
            f"use a function(...) callback, declared function, table literal, *_REPL constant, "
            f"or validated string literal to prevent Lua '%' capture errors"
        )

    return errors


def verify_translated_strings(plugin_dir: Path, en_keys: Set[str]) -> List[str]:
    """Validate all 6 Adobe ZString TranslatedStrings_*.txt files with a char-level state machine."""
    errors: List[str] = []
    line_prefix = f'"{LOC_PREFIX}'

    for locale in SUPPORTED_LOCALES:
        fname = f"TranslatedStrings_{locale}.txt"
        path = plugin_dir / fname
        if not path.is_file():
            errors.append(f"{fname}: missing required locale file")
            continue

        try:
            raw_bytes = path.read_bytes()
            text = raw_bytes.decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"{fname}: cannot read valid UTF-8: {exc}")
            continue

        if "\r" in text:
            errors.append(f"{fname}: carriage return (\\r) is forbidden in TranslatedStrings files")

        raw_lines = text.split("\n")
        if raw_lines and raw_lines[-1] == "":
            raw_lines.pop()

        seen_keys: Set[str] = set()
        for lineno, line in enumerate(raw_lines, start=1):
            if "\r" in line:
                errors.append(f"{fname}:{lineno}: raw CR (\\r) is forbidden")
                continue
            if "\t" in line:
                errors.append(f"{fname}:{lineno}: raw tab (\\t) is forbidden (use ^t)")
                continue
            if not (line.startswith(line_prefix) and line.endswith('"') and len(line) > len(line_prefix) + 1):
                errors.append(
                    f"{fname}:{lineno}: malformed ZString line (must start with "
                    f"'{line_prefix}' and end with '\"')"
                )
                continue

            inner = line[len(line_prefix) : -1]
            if "=" not in inner:
                errors.append(f"{fname}:{lineno}: missing '=' separator in ZString entry")
                continue

            key, escaped_val = inner.split("=", 1)
            if key in seen_keys:
                errors.append(f"{fname}:{lineno}: duplicate ZString key {key!r}")
            else:
                seen_keys.add(key)

            if key not in en_keys:
                errors.append(f"{fname}:{lineno}: ZString key {key!r} not found in locales/en.json")

            # Character-level state machine over <escaped_value>
            j = 0
            val_len = len(escaped_val)
            while j < val_len:
                ch = escaped_val[j]
                if ch == "\\":
                    if j + 1 >= val_len:
                        errors.append(
                            f"{fname}:{lineno} ({key}): dangling backslash '\\' at end of ZString value"
                        )
                        break
                    nxt = escaped_val[j + 1]
                    if nxt in ("\\", '"'):
                        j += 2
                        continue
                    errors.append(
                        f"{fname}:{lineno} ({key}): invalid backslash escape '\\{nxt}' in ZString "
                        f"(only '\\\\' and '\\\"' are permitted; use ^n/^t instead of C-escapes)"
                    )
                    j += 2
                    continue

                if ch == '"':
                    errors.append(
                        f"{fname}:{lineno} ({key}): unescaped double quote '\"' inside ZString value"
                    )
                    j += 1
                    continue

                if ch == "^":
                    if j + 1 >= val_len:
                        errors.append(
                            f"{fname}:{lineno} ({key}): bare trailing '^' in ZString value (escape as '^^')"
                        )
                        break
                    nxt = escaped_val[j + 1]
                    if nxt in ZSTRING_CARET_ALLOWED:
                        j += 2
                        continue
                    if "0" <= nxt <= "9":
                        errors.append(
                            f"{fname}:{lineno} ({key}): ZString placeholder '^{nxt}' is forbidden "
                            f"(collides with i18n {{name}} interpolation; escape literal '^' as '^^')"
                        )
                    else:
                        errors.append(
                            f"{fname}:{lineno} ({key}): invalid ZString caret escape '^{nxt}' "
                            f"(allowed after '^': ^, n, r, t, [, ], {{, }}, ')"
                        )
                    j += 2
                    continue

                j += 1

        missing_keys = sorted(en_keys - seen_keys)
        if missing_keys:
            errors.append(
                f"{fname}: missing {len(missing_keys)} key(s) from locales/en.json "
                f"(e.g. {missing_keys[:5]})"
            )

    return errors


def verify_matcher_ssot(repo_root: Path) -> List[str]:
    """Enforce single SSOT for python/matcher_cli.py (no duplicate copy in plugin dir)."""
    errors: List[str] = []
    ssot_matcher = repo_root / "python" / "matcher_cli.py"
    dup_matcher = repo_root / "TimelineGeotag.lrplugin" / "python" / "matcher_cli.py"

    if not ssot_matcher.is_file():
        errors.append(
            f"SSOT matcher script missing: expected regular file at {ssot_matcher}"
        )
    if dup_matcher.exists() or dup_matcher.is_symlink():
        errors.append(
            f"SSOT anti-drift violation: duplicate '{dup_matcher}' must NOT exist in repo working tree "
            f"(only python/matcher_cli.py is SSOT; release ZIP bundles it during package_release.sh)"
        )
    return errors


def _detect_luac(repo_root: Path) -> Tuple[Optional[str], bool, str]:
    """Find preferred luac binary (luac5.1 before luac) and check if version is Lua 5.1."""
    candidates: List[str] = []
    luac51_in_path = shutil.which("luac5.1")
    if luac51_in_path:
        candidates.append(luac51_in_path)
    venv_luac51 = repo_root / ".venv-build" / "bin" / "luac5.1"
    if venv_luac51.is_file() and os.access(venv_luac51, os.X_OK):
        venv_str = str(venv_luac51)
        if venv_str not in candidates:
            candidates.append(venv_str)
    generic_luac = shutil.which("luac")
    if generic_luac and generic_luac not in candidates:
        candidates.append(generic_luac)

    for candidate in candidates:
        version_line = ""
        try:
            proc = subprocess.run(
                [candidate, "-v"],
                capture_output=True,
                text=True,
                timeout=5,
                stdin=subprocess.DEVNULL,
                close_fds=True,
            )
            combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
            first_lines = [ln.strip() for ln in combined.splitlines() if ln.strip()]
            version_line = first_lines[0] if first_lines else ""
        except (OSError, subprocess.SubprocessError):
            version_line = ""
        is_lua51 = "5.1" in version_line
        return candidate, is_lua51, version_line

    return None, False, ""


def run_luac_check(luac_path: str, lua_file: Path) -> List[str]:
    """Run `luac -p` syntax validation on a single Lua file."""
    try:
        proc = subprocess.run(
            [luac_path, "-p", str(lua_file)],
            capture_output=True,
            text=True,
            timeout=15,
            stdin=subprocess.DEVNULL,
            close_fds=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [f"luac execution error: {exc}"]

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return [f"luac -p failed (exit {proc.returncode}): {detail}"]
    return []


def verify_repo(repo_root: Path) -> Tuple[bool, List[str]]:
    """Run all static checks on TimelineGeotag.lrplugin/*.lua. Returns (ok, report_lines)."""
    plugin_dir = repo_root / "TimelineGeotag.lrplugin"
    en_locale_path = repo_root / "locales" / "en.json"
    report: List[str] = []

    if not plugin_dir.is_dir():
        return False, [f"[FAIL] Plugin directory not found: {plugin_dir}"]

    if not en_locale_path.is_file():
        return False, [f"[FAIL] Base locale file not found: {en_locale_path}"]

    try:
        en_data = json.loads(en_locale_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, [f"[FAIL] Cannot load {en_locale_path}: {exc}"]

    if not isinstance(en_data, dict) or not en_data:
        return False, [f"[FAIL] {en_locale_path} must be a non-empty JSON object"]

    en_keys: Set[str] = set(en_data.keys())

    lua_files = sorted(plugin_dir.glob("*.lua"))
    if not lua_files:
        return False, [f"[FAIL] No .lua files found in {plugin_dir}"]

    luac_path, luac_is_51, luac_version = _detect_luac(repo_root)
    if luac_path and luac_is_51:
        report.append(
            f"[INFO] Found Lua 5.1 compiler at {luac_path} ({luac_version}); "
            f"running Lua 5.1 bytecode check (`-p`) alongside Python verifier."
        )
    elif luac_path:
        ver_note = f" ({luac_version})" if luac_version else ""
        report.append(
            f"[INFO] Found generic luac at {luac_path}{ver_note} (not Lua 5.1); "
            f"running syntax check (`-p`) alongside built-in Lua 5.1 lexer/verifier."
        )
    else:
        report.append(
            "[INFO] `luac5.1` / `luac` not found in PATH; skipping external bytecode check "
            "and adjudicating via built-in Lua 5.1 lexer/verifier."
        )

    all_ok = True
    total_loc = 0
    total_i18n = 0

    for lua_file in lua_files:
        file_errors: List[str] = []
        rel_name = lua_file.name

        try:
            source = lua_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            all_ok = False
            report.append(f"[FAIL] {rel_name}: cannot read UTF-8 source: {exc}")
            continue

        try:
            tokens = tokenize_lua(source)
        except LexError as exc:
            all_ok = False
            report.append(f"[FAIL] {rel_name}: Lua 5.1 lex error: {exc}")
            continue

        file_errors.extend(check_balance(tokens))
        file_errors.extend(check_lua51_syntax_and_escapes(tokens))
        file_errors.extend(check_sandbox_globals(tokens))
        file_errors.extend(check_yield_pcall_safety(rel_name, tokens))
        file_errors.extend(check_date_time_to_user_format(rel_name, tokens))
        file_errors.extend(check_gsub_safety(tokens))
        loc_errs, loc_count, i18n_count = check_locale_keys(tokens, en_keys)
        total_loc += loc_count
        total_i18n += i18n_count
        file_errors.extend(loc_errs)
        file_errors.extend(check_ui_widths(rel_name, tokens))
        file_errors.extend(check_locale_numeric_safety(rel_name, tokens))
        file_errors.extend(check_lrc_sdk_invariants(rel_name, tokens))
        file_errors.extend(check_offline_invariant(tokens))
        file_errors.extend(check_python_runner_invariants(rel_name, tokens))
        file_errors.extend(check_info_lua_metadata(rel_name, tokens))

        if luac_path:
            file_errors.extend(run_luac_check(luac_path, lua_file))

        if file_errors:
            all_ok = False
            report.append(f"[FAIL] {rel_name} ({len(file_errors)} error(s)):")
            for err in file_errors:
                report.append(f"  - {err}")
        else:
            report.append(
                f"[PASS] {rel_name} (tokens={len(tokens)}, LOC={loc_count}, i18n.t={i18n_count})"
            )

    zstring_errors = verify_translated_strings(plugin_dir, en_keys)
    if zstring_errors:
        all_ok = False
        report.append(f"[FAIL] TranslatedStrings_*.txt ({len(zstring_errors)} error(s)):")
        for err in zstring_errors:
            report.append(f"  - {err}")
    else:
        report.append(
            f"[PASS] TranslatedStrings_*.txt ({len(SUPPORTED_LOCALES)} locales, "
            f"{len(en_keys)} keys each, ZString state-machine verified)"
        )

    ssot_errors = verify_matcher_ssot(repo_root)
    if ssot_errors:
        all_ok = False
        report.append(f"[FAIL] SSOT Anti-Drift ({len(ssot_errors)} error(s)):")
        for err in ssot_errors:
            report.append(f"  - {err}")
    else:
        report.append(
            "[PASS] SSOT Anti-Drift (python/matcher_cli.py single source of truth)"
        )

    if all_ok:
        report.append(
            f"[OK] Verified {len(lua_files)} Lua file(s), {len(SUPPORTED_LOCALES)} ZString file(s), "
            f"and matcher SSOT (LOC keys={total_loc}, static i18n.t keys={total_i18n}, errors=0)."
        )
    else:
        report.append(f"[ERROR] Static verification failed across {len(lua_files)} Lua file(s).")

    return all_ok, report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Static Lua 5.1 syntax and contract verifier for TimelineGeotag.lrplugin."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root directory (defaults to parent of scripts/).",
    )
    args = parser.parse_args(argv)
    ok, lines = verify_repo(args.repo_root.resolve())
    stream = sys.stdout if ok else sys.stderr
    for line in lines:
        print(line, file=stream)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
