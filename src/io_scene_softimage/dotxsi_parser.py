# SPDX-License-Identifier: GPL-3.0-or-later
"""Fast structural parser for text dotXSI files.

The parser only looks at the structure of the file (braces, quoted strings and comments) with one
C-speed regular expression scan. Every template keeps the character spans of its own values; the values
are split into tokens only when a converter asks for them, and large numeric arrays are converted with
NumPy in one call. A 30 MB animation file therefore costs a single regex pass plus the arrays that are
actually used.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import struct
from typing import Iterator
import zlib

import numpy as np


class DotXSIError(ValueError):
    """Raised when a dotXSI file cannot be decoded safely."""


@dataclass(frozen=True)
class Header:
    version: str
    encoding: str
    float_bits: int
    raw: str


_HEADER = re.compile(
    rb"^(?:\xef\xbb\xbf)?xsi\s+([0-9]{4})(txt|bin)\s+([0-9]{4})\s*$",
    re.IGNORECASE,
)
# A binary body may follow the header directly, without a line break.
_BINARY_HEADER = re.compile(rb"^(?:\xef\xbb\xbf)?xsi\s+[0-9]{4}bin\s+[0-9]{4}", re.IGNORECASE)
_LINE_BREAK = re.compile(rb"\r\n|\n|\r")
_LINE_BREAK_TEXT = re.compile(r"\r\n|\n|\r")
MAX_DECOMPRESSED = 1 << 30
_HEADER_TEXT = re.compile(r"xsi\s+([0-9]{4})(txt|bin)\s+([0-9]{4})\s*", re.IGNORECASE)
CFB_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# Structural scan: strings (skipped as a whole so braces inside them do not count), comments that start
# a token, and braces. Paths are written with single backslashes and no escapes, so a string ends at
# the next double quote.
_STRUCT = re.compile(
    r'"[^"]*"'
    r"|(?<![^\s{};,])(?://|\#)[^\r\n]*"
    r"|/\*.*?\*/"
    r"|[{}]",
    re.DOTALL,
)
# A template header at the end of the text before "{": an identifier, optionally followed by a name.
# The two must be separated by whitespace only (values are always separated by ',' or ';').
_HEADER_TAIL = re.compile(
    r'(?:(?<=[\s,;{}])|^)(?P<template>[A-Za-z_][A-Za-z0-9_]*)'
    r'(?:[ \t\r\n]+(?P<name>"[^"]*"|[^\s,;{}"]+))?[ \t\r\n]*\Z'
)
_VALUE_TOKEN = re.compile(r'"([^"]*)"|([^\s,;"]+)')
_SEPARATORS = str.maketrans({",": " ", ";": " "})
_ONLY_SEPARATORS = re.compile(r"[\s,;]*\Z")


class QuotedStr(str):
    """A token that was written between double quotes; never converted to a number."""

    __slots__ = ()


class Element:
    """One template instance. `values` holds its own values (children excluded)."""

    __slots__ = ("template", "name", "children", "pos", "_source", "_spans", "_tokens", "_values")

    def __init__(self, template: str, name: str, source: "_Source", pos: int):
        self.template = template
        self.name = name
        self.children: list[Element] = []
        self.pos = pos
        self._source = source
        self._spans: list[tuple[int, int]] = []
        self._tokens: list[str] | None = None
        self._values: list[object] | None = None

    def __repr__(self) -> str:
        return f"<Element {self.template} {self.name!r} line {self.line}>"

    @property
    def line(self) -> int:
        return self._source.line_of(self.pos)

    @property
    def tokens(self) -> list[str]:
        """Raw value tokens (quoted tokens are QuotedStr without their quotes)."""
        if self._tokens is None:
            text = self._source.text
            out: list[str] = []
            for start, end in self._spans:
                chunk = text[start:end]
                if '"' in chunk:
                    for quoted, atom in _VALUE_TOKEN.findall(chunk):
                        out.append(atom if atom else QuotedStr(quoted))
                else:
                    out.extend(chunk.translate(_SEPARATORS).split())
            self._tokens = out
        return self._tokens

    @property
    def values(self) -> list[object]:
        """Tokens converted to int, float or str."""
        if self._values is None:
            self._values = [_convert_token(token) for token in self.tokens]
        return self._values

    def child(self, *templates: str) -> "Element | None":
        wanted = set(templates)
        return next((item for item in self.children if item.template in wanted), None)

    def children_of(self, *templates: str) -> list["Element"]:
        wanted = set(templates)
        return [item for item in self.children if item.template in wanted]

    def descendants(self, *templates: str) -> Iterator["Element"]:
        wanted = set(templates)
        for child in self.children:
            if child.template in wanted:
                yield child
            yield from child.descendants(*templates)

    # ------------------------------------------------------------------ numeric access
    def floats(self, start: int, count: int, what: str = "value") -> np.ndarray:
        """`count` float64 values starting at token `start`."""
        tokens = self.tokens
        if start < 0 or count < 0 or start + count > len(tokens):
            raise DotXSIError(
                f"{what} in {self.template} at line {self.line} is truncated: needs {count} "
                f"values from position {start}, only {max(0, len(tokens) - start)} remain."
            )
        chunk = tokens[start:start + count]
        try:
            array = np.array(chunk, dtype=np.float64)
        except ValueError:
            array = np.array([_float_token(token, self, what) for token in chunk], dtype=np.float64)
        if count and not np.isfinite(array).all():
            raise DotXSIError(f"{what} in {self.template} at line {self.line} is not finite.")
        return array

    def ints(self, start: int, count: int, what: str = "index") -> np.ndarray:
        """`count` integer values (int64) starting at token `start`."""
        array = self.floats(start, count, what)
        as_int = array.astype(np.int64)
        if count and not np.array_equal(as_int, array):
            raise DotXSIError(f"{what} in {self.template} at line {self.line} is not an integer.")
        return as_int

    def number(self, index: int, what: str = "value") -> float:
        tokens = self.tokens
        if index >= len(tokens):
            raise DotXSIError(f"{what} in {self.template} at line {self.line} is missing.")
        return _float_token(tokens[index], self, what)

    def integer(self, index: int, what: str = "value") -> int:
        value = self.number(index, what)
        if not float(value).is_integer():
            raise DotXSIError(
                f"{what} in {self.template} at line {self.line} is not an integer: {value!r}."
            )
        return int(value)


def _convert_token(token: str) -> object:
    if isinstance(token, QuotedStr):
        return str(token)
    try:
        return int(token)
    except ValueError:
        pass
    try:
        return float(token)
    except ValueError:
        pass
    if "d" in token or "D" in token:
        try:
            return float(token.replace("D", "E").replace("d", "e"))
        except ValueError:
            pass
    return token


def _float_token(token: str, element: Element, what: str) -> float:
    if not isinstance(token, QuotedStr):
        try:
            value = float(token)
        except ValueError:
            try:
                value = float(token.replace("D", "E").replace("d", "e"))
            except ValueError:
                value = None
        if value is not None and value == value and abs(value) != float("inf"):
            return value
    raise DotXSIError(
        f"{what} in {element.template} at line {element.line} is not a finite number: {token!r}."
    )


class _Source:
    __slots__ = ("text", "line_offset", "_newlines")

    def __init__(self, text: str, line_offset: int):
        self.text = text
        self.line_offset = line_offset
        self._newlines: np.ndarray | None = None

    def line_of(self, pos: int) -> int:
        if self._newlines is None:
            self._newlines = np.array(
                [m.start() for m in re.finditer("\n", self.text)], dtype=np.int64
            )
        return int(np.searchsorted(self._newlines, pos, side="right")) + 1 + self.line_offset


def parse(text: str, line_offset: int = 0) -> list[Element]:
    """Parse the body of a dotXSI file (everything after the header line)."""
    return list(iter_elements(text, line_offset))


def iter_elements(text: str, line_offset: int = 0) -> Iterator[Element]:
    source = _Source(text, line_offset)
    stack: list[Element] = []
    segment = 0
    for match in _STRUCT.finditer(text):
        char = text[match.start()]
        if char == '"':
            continue
        start = match.start()
        if char != "{" and char != "}":
            # A comment ends the current value segment.
            _add_span(stack, source, segment, start)
            segment = match.end()
            continue
        if char == "{":
            tail_start = max(segment, start - 1024)
            header = _HEADER_TAIL.search(text, tail_start, start)
            if header is None and stack and _ends_value(text, segment, start):
                # A block without a template name (dotXSI 3.5 wraps material ports in one).
                _add_span(stack, source, segment, start)
                element = Element("", "", source, start)
                stack[-1].children.append(element)
                stack.append(element)
                segment = match.end()
                continue
            if header is None:
                raise DotXSIError(
                    f"Expected a template name before '{{' at line {source.line_of(start)}."
                )
            _add_span(stack, source, segment, header.start())
            name = header.group("name") or ""
            if name.startswith('"'):
                name = name[1:-1]
            element = Element(header.group("template"), name, source, header.start())
            if stack:
                stack[-1].children.append(element)
            stack.append(element)
            segment = match.end()
            continue
        # "}"
        if not stack:
            raise DotXSIError(f"Unexpected '}}' at line {source.line_of(start)}.")
        _add_span(stack, source, segment, start)
        element = stack.pop()
        segment = match.end()
        if not stack:
            yield element
    if stack:
        raise DotXSIError(
            f"Unclosed {stack[0].template or 'unnamed'} block starting at line {stack[0].line}."
        )
    _add_span(stack, source, segment, len(text))


def _ends_value(text: str, segment: int, start: int) -> bool:
    """Whether the text before a "{" ends with a separator (or is empty), so that no value or template
    name belongs to the brace."""
    before = text[segment:start].rstrip()
    return not before or before[-1] in ",;"


def _add_span(stack: list[Element], source: _Source, start: int, end: int) -> None:
    if start >= end:
        return
    if stack:
        stack[-1]._spans.append((start, end))
        return
    if not _ONLY_SEPARATORS.match(source.text, start, end):
        fragment = source.text[start:end].strip()[:32]
        raise DotXSIError(
            f"Expected a template at line {source.line_of(start)}; found {fragment!r}."
        )


# ---------------------------------------------------------------------- header / file access
def read_header(path) -> Header:
    with open(path, "rb") as stream:
        return header_from_line(split_header(stream.read(256))[0])


def split_header(data: bytes) -> tuple[bytes, bytes | None]:
    """The header line and the body that follows it (None when the file ends with the header)."""
    binary = _BINARY_HEADER.match(data)
    if binary is not None:
        return binary.group(0), data[binary.end():]
    line_break = _LINE_BREAK.search(data)
    if line_break is None:
        return data, None
    return data[:line_break.start()], data[line_break.end():]


def header_from_line(first: bytes) -> Header:
    match = _HEADER.match(first)
    if not match:
        if first.startswith(CFB_SIGNATURE):
            raise DotXSIError("This is a native Softimage scene; import it as .scn or .emdl.")
        shown = first[:64].decode("ascii", "replace")
        raise DotXSIError(f"Not a recognized dotXSI header: {shown!r}")
    return Header(
        version=match.group(1).decode("ascii"),
        encoding=match.group(2).decode("ascii").lower(),
        float_bits=int(match.group(3)),
        raw=first.decode("ascii", "replace"),
    )


def split_text(text: str) -> tuple[Header, str]:
    """Header and body of dotXSI text held in memory."""
    parts = _LINE_BREAK_TEXT.split(text.lstrip("\ufeff"), maxsplit=1)
    match = _HEADER_TEXT.fullmatch(parts[0])
    if not match:
        raise DotXSIError(f"Not a recognized dotXSI header: {parts[0][:64]!r}")
    if match.group(2).lower() == "bin":
        raise DotXSIError(BINARY_UNSUPPORTED)
    if len(parts) < 2:
        raise DotXSIError("The dotXSI text contains a header but no body.")
    return Header(match.group(1), "txt", int(match.group(3)), parts[0]), _unix_lines(parts[1])


def decode_body(data: bytes, warnings: list[str]) -> str:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        warnings.append("The file is not UTF-8; decoded it as Windows-1252.")
        text = data.decode("cp1252", "replace")
    return _unix_lines(text)


def _unix_lines(text: str) -> str:
    """Line numbers in messages count "\\n"; files with bare "\\r" line ends have none."""
    return text if "\n" in text else text.replace("\r", "\n")


# ---------------------------------------------------------------------- binary bodies
BINARY_UNSUPPORTED = (
    "This binary dotXSI file is not supported (only bodies that are zlib-compressed text can be read). "
    "Re-export the file from Softimage as ASCII text."
)


def decompress_body(body: bytes) -> bytes:
    """Text of a binary dotXSI body. Only zlib-compressed text is understood: whole streams, and chunks
    that start with their compressed size (and, in either order, their uncompressed size)."""
    trimmed = body.lstrip(b" \t")
    for candidate in dict.fromkeys((body, trimmed, trimmed.lstrip(b"\r\n"))):
        for prefix in (0, 4):              # an optional uint32 size may precede the stream
            text = _inflate_streams(candidate[prefix:])
            if text is None:
                continue
            return _checked_text(text)
        for header, size_index in (("<II", 1), ("<II", 0), ("<I", 0)):
            text = _inflate_chunks(candidate, header, size_index)
            if text is not None:
                return _checked_text(text)
    raise DotXSIError(BINARY_UNSUPPORTED)


def _checked_text(text: bytes) -> bytes:
    text = text.rstrip(b"\x00")
    if not text or b"\x00" in text:
        raise DotXSIError(BINARY_UNSUPPORTED)
    return text


def _is_zlib(data: bytes) -> bool:
    return len(data) > 2 and data[0] & 0x0F == 8 and data[0] >> 4 <= 7 and (data[0] << 8 | data[1]) % 31 == 0


def _inflate(data: bytes, room: int) -> tuple[bytes, bytes] | None:
    """(output, unused input) of the zlib stream at the start of `data`, or None."""
    if not _is_zlib(data):
        return None
    stream = zlib.decompressobj()
    try:
        output = stream.decompress(data, max(1, room))
    except zlib.error:
        return None
    if not stream.eof:
        if stream.unconsumed_tail:
            raise DotXSIError("The compressed dotXSI body is too large to import.")
        return None
    return output, stream.unused_data


def _inflate_streams(data: bytes) -> bytes | None:
    out = bytearray()
    while data:
        result = _inflate(data, MAX_DECOMPRESSED - len(out))
        if result is None:
            return None
        out += result[0]
        data = result[1]
    return bytes(out) or None


def _inflate_chunks(data: bytes, header: str, size_index: int) -> bytes | None:
    out = bytearray()
    header_size = struct.calcsize(header)
    position = 0
    while position < len(data):
        if position + header_size > len(data):
            return None
        size = struct.unpack_from(header, data, position)[size_index]
        position += header_size
        if size <= 0 or position + size > len(data):
            return None
        result = _inflate(data[position:position + size], MAX_DECOMPRESSED - len(out))
        if result is None or result[1]:
            return None
        out += result[0]
        position += size
    return bytes(out) or None
