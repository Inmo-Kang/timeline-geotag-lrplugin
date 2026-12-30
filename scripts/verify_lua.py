#!/usr/bin/env python3
"""Static verifier and Lua 5.1 syntax/invariant checker for TimelineGeotag.lrplugin.

Python 3.9+ standard library only. Fail-closed (exits with status 1 on any violation).

Checks performed on all TimelineGeotag.lrplugin/*.lua files:
  1. Full Lua 5.1 lexer (strings, long strings, line/block comments) with strict
     bracket ((), {}, []) and control-block (function/if/for/while/do <-> end,
     repeat <-> until) balance verification.
  2. All LOC "$$$/TimelineGeotag/<key>=..." keys and static i18n.t(..., "<key>"...)
     keys must exist in locales/en.json.
  3. GeotagDialog.lua and PluginInfoProvider.lua must use LrView.share(...) for
     form label widths (specifically LrView.share("label_width") in GeotagDialog.lua)
     and must contain zero fixed-pixel `width = <number>` declarations.
  4. Outside LocaleSafeJson.lua, zero direct `tonumber(` calls and zero floating-point
     `string.format` (%f/%e/%g/%a) calls (integer %d/%i/%u/%x/%o/%s/%q allowed).
  5. Zero hallucinated `LrDate.timeToComponents` references, and all `setRawMetadata`
     calls in GeotagDialog.lua (and all plugin Lua files) must only target "gps" or
     "gpsAltitude" keys (single-transaction Undo integrity).
  6. Zero external network module imports or references (`LrHttp`, `LrSocket`)
     enforcing the 100% offline invariant.
  7. Optional `luac -p` bytecode syntax check if `luac` is installed in PATH.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

ALLOWED_METADATA_KEYS: Set[str] = {"gps", "gpsAltitude"}
FORBIDDEN_NETWORK_MODULES: Set[str] = {"LrHttp", "LrSocket"}
LOC_PREFIX = "$$$/TimelineGeotag/"
FLOAT_FORMAT_RE = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?[fFeEgGaA]")
HEX_NUM_RE = re.compile(r"^0[xX][0-9a-fA-F]+")
DEC_NUM_RE = re.compile(r"^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*")

TWO_CHAR_OPS: Set[str] = {"..", "==", "~=", "<=", ">="}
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

    luac_path = shutil.which("luac")
    if luac_path:
        report.append(f"[INFO] Found luac at {luac_path}; running `luac -p` alongside Python verifier.")
    else:
        report.append(
            "[INFO] `luac` not found in PATH; skipping external bytecode check "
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
        loc_errs, loc_count, i18n_count = check_locale_keys(tokens, en_keys)
        total_loc += loc_count
        total_i18n += i18n_count
        file_errors.extend(loc_errs)
        file_errors.extend(check_ui_widths(rel_name, tokens))
        file_errors.extend(check_locale_numeric_safety(rel_name, tokens))
        file_errors.extend(check_lrc_sdk_invariants(rel_name, tokens))
        file_errors.extend(check_offline_invariant(tokens))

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

    if all_ok:
        report.append(
            f"[OK] Verified {len(lua_files)} Lua file(s) "
            f"(LOC keys={total_loc}, static i18n.t keys={total_i18n}, errors=0)."
        )
    else:
        report.append(f"[ERROR] Lua verification failed across {len(lua_files)} file(s).")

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
