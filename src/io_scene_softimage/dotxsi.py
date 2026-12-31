# SPDX-License-Identifier: GPL-3.0-or-later
"""Reader for text and zlib-compressed binary (bin) dotXSI 3.x–6.0 files."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
import re
import struct
from typing import Iterable, Iterator, Sequence
import zlib

from .model import (
    AnimationCurve,
    Camera,
    Light,
    Material,
    Mesh,
    PolymatricksOp,
    Scene,
    SceneObject,
    Transform,
)


class DotXSIError(ValueError):
    """Raised when a dotXSI file cannot be decoded safely."""


@dataclass(frozen=True)
class Header:
    version: str
    encoding: str
    float_bits: int
    raw: str


@dataclass(frozen=True)
class Token:
    kind: str
    value: object
    line: int
    column: int


@dataclass
class Element:
    template: str
    name: str = ""
    values: list[object] = field(default_factory=list)
    children: list["Element"] = field(default_factory=list)
    line: int = 0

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


_HEADER = re.compile(
    rb"^(?:\xef\xbb\xbf)?xsi\s+([0-9]{4})(txt|bin)\s+([0-9]{4})\s*$",
    re.IGNORECASE,
)
_HEADER_PREFIX = re.compile(
    rb"^(?:\xef\xbb\xbf)?xsi\s+([0-9]{4})(txt|bin)\s+([0-9]{4})",
    re.IGNORECASE,
)
_TOKEN = re.compile(
    r"""
    (?P<SPACE>\s+)
  | (?P<COMMENT>//[^\r\n]*|\#[^\r\n]*|/\*.*?\*/)
  | (?P<STRING>"(?:\\.|[^"\\])*")
  | (?P<LBRACE>\{)
  | (?P<RBRACE>\})
  | (?P<SEP>[,;])
  | (?P<ATOM>[^\s{},;"]+)
    """,
    re.VERBOSE | re.DOTALL,
)
_INTEGER = re.compile(r"^[+-]?\d+$")
_NUMBER = re.compile(
    r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eEdD][+-]?\d+)?$"
)


def _header_from_match(match: re.Match[bytes], raw_bytes: bytes) -> Header:
    encoding = match.group(2).decode("ascii").lower()
    bits = int(match.group(3))
    return Header(
        version=match.group(1).decode("ascii"),
        encoding=encoding,
        float_bits=bits,
        raw=raw_bytes.decode("ascii", "replace"),
    )


def _parse_header_line(first: bytes) -> Header:
    match = _HEADER.match(first)
    if not match:
        if first.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise DotXSIError("This is a native Softimage scene; import it as .scn or .emdl.")
        shown = first.decode("ascii", "replace")
        raise DotXSIError(f"Not a recognized dotXSI header: {shown!r}")
    return _header_from_match(match, first)


def read_header(path: str | Path) -> Header:
    with open(path, "rb") as stream:
        raw_first = stream.read(256)
    prefix = _HEADER_PREFIX.match(raw_first)
    if prefix and prefix.group(2).lower() == b"bin":
        return _header_from_match(prefix, prefix.group(0))
    first = re.split(rb"\r\n|\n|\r", raw_first, maxsplit=1)[0]
    return _parse_header_line(first)


def _is_zlib_header(data: bytes, offset: int = 0) -> bool:
    if offset + 2 > len(data):
        return False
    cmf = data[offset]
    flg = data[offset + 1]
    if (cmf & 0x0F) != 8 or (cmf >> 4) > 7:
        return False
    return ((cmf << 8) | flg) % 31 == 0


def _try_decode_zlib_body(buf: bytes) -> bytes | None:
    if not buf:
        return None
    # 1. Whole-stream raw zlib (or concatenated zlib streams)
    if _is_zlib_header(buf, 0):
        pos = 0
        out = bytearray()
        ok = True
        while pos < len(buf):
            if not _is_zlib_header(buf, pos):
                ok = False
                break
            try:
                decomp = zlib.decompressobj()
                out.extend(decomp.decompress(buf[pos:]))
                out.extend(decomp.flush())
                if not decomp.eof:
                    ok = False
                    break
                consumed = len(buf) - pos - len(decomp.unused_data)
                if consumed <= 0:
                    ok = False
                    break
                pos += consumed
            except zlib.error:
                ok = False
                break
        if ok and out:
            return bytes(out)

    # 2. 4-byte uncompressed-size prefix + whole-stream zlib
    if len(buf) > 6 and _is_zlib_header(buf, 4):
        expected = struct.unpack_from("<I", buf, 0)[0]
        try:
            out = zlib.decompress(buf[4:])
            if out and (expected == 0 or len(out) == expected):
                return out
        except zlib.error:
            pass

    # 3. Chunked 8-byte headers: (u32 a, u32 b) with either (uncomp, comp) or (comp, uncomp)
    for order_mode in ("uncomp_first", "comp_first"):
        pos = 0
        out = bytearray()
        ok = True
        while pos < len(buf):
            if pos + 8 > len(buf):
                ok = False
                break
            a, b = struct.unpack_from("<II", buf, pos)
            comp_len, uncomp_len = (b, a) if order_mode == "uncomp_first" else (a, b)
            if comp_len <= 0 or pos + 8 + comp_len > len(buf) or not _is_zlib_header(buf, pos + 8):
                ok = False
                break
            try:
                chunk = zlib.decompress(buf[pos + 8 : pos + 8 + comp_len])
            except zlib.error:
                ok = False
                break
            if uncomp_len > 0 and len(chunk) != uncomp_len:
                ok = False
                break
            out.extend(chunk)
            pos += 8 + comp_len
        if ok and pos == len(buf) and out:
            return bytes(out)

    # 4. Chunked 4-byte headers: (u32 comp_len)
    pos = 0
    out = bytearray()
    ok = True
    while pos < len(buf):
        if pos + 4 > len(buf):
            ok = False
            break
        comp_len = struct.unpack_from("<I", buf, pos)[0]
        if comp_len <= 0 or pos + 4 + comp_len > len(buf) or not _is_zlib_header(buf, pos + 4):
            ok = False
            break
        try:
            chunk = zlib.decompress(buf[pos + 4 : pos + 4 + comp_len])
        except zlib.error:
            ok = False
            break
        out.extend(chunk)
        pos += 4 + comp_len
    if ok and pos == len(buf) and out:
        return bytes(out)
    return None


def _decompress_binary_body(body: bytes, _version: str = "") -> bytes:
    candidates = [body]
    trimmed = body.lstrip(b" \t")
    if trimmed != body:
        candidates.append(trimmed)
    for prefix in (b"\r\n", b"\n", b"\r"):
        if trimmed.startswith(prefix):
            candidates.append(trimmed[len(prefix) :])
    for candidate in candidates:
        decoded = _try_decode_zlib_body(candidate)
        if decoded is not None:
            cleaned = decoded.rstrip(b"\x00")
            if b"\x00" not in cleaned and cleaned:
                return cleaned
    raise DotXSIError(
        "Could not decompress binary dotXSI payload (file may be encrypted, corrupted, "
        "or an unsupported binary variant). Re-export the file from Softimage as ASCII text."
    )


def _decode_body_text(body: bytes, warnings: list[str]) -> str:
    try:
        return body.decode("utf-8-sig")
    except UnicodeDecodeError:
        warnings.append("The file is not UTF-8; decoded it as Windows-1252.")
        return body.decode("cp1252", errors="replace")


def load_bytes(data: bytes, source_path: str = "<memory>") -> Scene:
    source = Path(source_path)
    prefix = _HEADER_PREFIX.match(data)
    if prefix and prefix.group(2).lower() == b"bin":
        header = _header_from_match(prefix, prefix.group(0))
        warnings: list[str] = []
        raw_body = _decompress_binary_body(data[prefix.end() :], header.version)
        text = _decode_body_text(raw_body, warnings)
        elements = _Parser(_tokens(text, line_offset=1)).iter_elements()
        return _convert(source, header, elements, warnings)

    break_match = re.search(rb"\r\n|\n|\r", data)
    if break_match is None:
        _parse_header_line(data.rstrip(b"\r\n"))
        raise DotXSIError("The dotXSI file contains a header but no body.")
    header = _parse_header_line(data[: break_match.start()])
    warnings = []
    text = _decode_body_text(data[break_match.end() :], warnings)
    elements = _Parser(_tokens(text, line_offset=1)).iter_elements()
    return _convert(source, header, elements, warnings)


def load(path: str | Path) -> Scene:
    source = Path(path)
    return load_bytes(source.read_bytes(), str(source))


def loads(text: str, source_path: str = "<memory>") -> Scene:
    stripped = text.lstrip("\ufeff")
    parts = re.split(r"\r\n|\n|\r", stripped, maxsplit=1)
    first = parts[0]
    header = _parse_header_line(first.encode("ascii", "replace"))
    if header.encoding == "bin":
        return load_bytes(stripped.encode("latin-1", "replace"), source_path)
    if len(parts) < 2:
        raise DotXSIError("The dotXSI text contains a header but no body.")
    return _convert(
        Path(source_path),
        header,
        _Parser(_tokens(parts[1], line_offset=1)).iter_elements(),
        [],
    )


def _decode_string(raw: str) -> str:
    body = raw[1:-1]
    output: list[str] = []
    index = 0
    escapes = {'"': '"', "\\": "\\"}
    while index < len(body):
        char = body[index]
        if char == "\\" and index + 1 < len(body):
            following = body[index + 1]
            if following in escapes:
                output.append(escapes[following])
            else:
                output.extend(("\\", following))
            index += 2
            continue
        output.append(char)
        index += 1
    return "".join(output)


def _atom(raw: str) -> object:
    if _INTEGER.fullmatch(raw):
        return int(raw)
    if _NUMBER.fullmatch(raw):
        return float(raw.replace("D", "E").replace("d", "e"))
    return raw


def _tokens(text: str, line_offset: int = 0) -> Iterator[Token]:
    position = 0
    line = 1 + line_offset
    column = 1
    for match in _TOKEN.finditer(text):
        if match.start() != position:
            fragment = text[position : match.start()]
            raise DotXSIError(
                f"Unexpected text at line {line}, column {column}: {fragment[:32]!r}"
            )
        kind = match.lastgroup or ""
        raw = match.group()
        token_line, token_column = line, column
        newlines = raw.count("\n")
        if newlines:
            line += newlines
            column = len(raw) - raw.rfind("\n")
        else:
            column += len(raw)
        position = match.end()
        if kind in {"SPACE", "COMMENT"}:
            continue
        value: object
        if kind == "STRING":
            value = _decode_string(raw)
        elif kind == "ATOM":
            value = _atom(raw)
        else:
            value = raw
        yield Token(kind, value, token_line, token_column)
    if position != len(text):
        raise DotXSIError(
            f"Unexpected text at line {line}, column {column}: {text[position:position + 32]!r}"
        )
    yield Token("EOF", "", line, column)


class _Parser:
    def __init__(self, tokens: Iterator[Token]):
        self._tokens = tokens
        self._lookahead: list[Token] = []

    def _peek(self, offset: int = 0) -> Token:
        while len(self._lookahead) <= offset:
            self._lookahead.append(next(self._tokens))
        return self._lookahead[offset]

    def _take(self) -> Token:
        token = self._peek()
        self._lookahead.pop(0)
        return token

    def parse(self) -> list[Element]:
        return list(self.iter_elements())

    def iter_elements(self) -> Iterator[Element]:
        while self._peek().kind != "EOF":
            if self._peek().kind == "SEP":
                self._take()
                continue
            if not self._element_start():
                token = self._peek()
                raise DotXSIError(
                    f"Expected a template at line {token.line}, column {token.column}; "
                    f"found {token.value!r}."
                )
            yield self._element()

    def _element_start(self) -> bool:
        if self._peek().kind != "ATOM":
            return False
        if self._peek(1).kind == "LBRACE":
            return True
        return (
            self._peek(1).kind in {"ATOM", "STRING"}
            and self._peek(2).kind == "LBRACE"
        )

    def _element(self) -> Element:
        template = self._take()
        name = ""
        if self._peek().kind != "LBRACE":
            name = str(self._take().value)
        opening = self._take()
        if opening.kind != "LBRACE":
            raise DotXSIError(
                f"Expected '{{' after {template.value!r} at line {template.line}."
            )
        element = Element(str(template.value), name, line=template.line)
        return self._parse_body(element)

    def _parse_body(self, element: Element) -> Element:
        while True:
            token = self._peek()
            if token.kind == "EOF":
                raise DotXSIError(
                    f"Unclosed {element.template or '<anonymous>'} block starting at line {element.line}."
                )
            if token.kind == "RBRACE":
                self._take()
                return element
            if token.kind == "SEP":
                self._take()
                continue
            if token.kind == "LBRACE":
                opening = self._take()
                element.children.append(
                    self._parse_body(Element("", "", line=opening.line))
                )
                continue
            if self._element_start():
                element.children.append(self._element())
                continue
            if token.kind in {"ATOM", "STRING"}:
                element.values.append(self._take().value)
                continue
            raise DotXSIError(
                f"Unexpected {token.value!r} at line {token.line}, column {token.column}."
            )


def _convert(
    source: Path,
    header: Header,
    elements: Iterable[Element],
    warnings: list[str],
) -> Scene:
    scene = Scene(
        source_path=str(source),
        format_version=header.version,
        encoding=header.encoding,
        float_bits=header.float_bits,
        warnings=warnings,
    )
    envelopes: list[Element] = []
    unassigned_curves: list[AnimationCurve] = []
    for element in elements:
        template = element.template
        if template == "SI_FileInfo":
            labels = ("project", "user", "created", "application")
            scene.metadata.update(zip(labels, element.values))
        elif template == "SI_Scene":
            scene.name = _clean_name(element.name) or scene.name
            values = element.values
            if values and isinstance(values[0], str) and values[0].upper() == "FRAMES":
                values = values[1:]
            if len(values) >= 3:
                scene.frame_start = _float(values[0], element, "scene start")
                scene.frame_end = _float(values[1], element, "scene end")
                scene.frame_rate = _float(values[2], element, "scene frame rate")
        elif template == "SI_CoordinateSystem":
            if len(element.values) >= 6:
                scene.coordinate_system = tuple(
                    _int(value, element, "coordinate system")
                    for value in element.values[:6]
                )
        elif template == "SI_MaterialLibrary":
            _read_material_library(scene, element)
        elif template == "XSI_ImageLibrary":
            _read_image_library(scene, element)
        elif template in {"SI_Model", "XSI_Model"}:
            obj, curves = _read_model(scene, element)
            scene.objects.append(obj)
            unassigned_curves.extend(curves)
        elif template == "Frame":
            scene.objects.append(_read_frame(scene, element))
        elif template in {"SI_Light", "XSI_Light"}:
            scene.objects.append(_read_light_object(element))
        elif template in {"SI_Camera", "XSI_Camera"}:
            scene.objects.append(_read_camera_object(element))
        elif template == "SI_EnvelopeList":
            envelopes.extend(element.children_of("SI_Envelope"))
        elif template == "SI_Envelope":
            envelopes.append(element)
        elif template == "SI_FCurve":
            unassigned_curves.append(_read_fcurve(element))
    _assign_curves(scene, unassigned_curves)
    _assign_envelopes(scene, envelopes)
    return scene


def _read_material_library(scene: Scene, library: Element) -> None:
    for element in library.children_of("XSI_Material", "SI_Material"):
        material = _read_material(element)
        scene.materials[material.name] = material


def _material_ports(element: Element) -> dict[str, str]:
    ports: dict[str, str] = {}
    sources: list[list[object]] = [element.values]
    for child in element.children:
        if not child.template:
            sources.append(child.values)
    for values in sources:
        index = (
            1
            if values
            and isinstance(values[0], int)
            and not isinstance(values[0], bool)
            else 0
        )
        while index + 1 < len(values):
            port = values[index]
            target = values[index + 1]
            if isinstance(port, str) and isinstance(target, str) and port:
                ports.setdefault(port.lower(), target)
            index += 2
    return ports


def _shader_progid(shader: Element) -> str:
    if shader.values and isinstance(shader.values[0], str):
        return shader.values[0].lower()
    return ""


def _read_material(element: Element) -> Material:
    if element.template == "SI_Material" and element.child("XSI_Shader") is None:
        return _read_si_material(element)
    shaders = element.children_of("XSI_Shader")
    ports = _material_ports(element)
    surface_name = ports.get("surface", "")
    shader = (
        next((s for s in shaders if s.name == surface_name), None)
        if surface_name
        else None
    )
    if shader is None:
        shader = next(
            (
                s
                for s in shaders
                if "material-" in _shader_progid(s) or "oglshade" in _shader_progid(s)
            ),
            None,
        )
    if shader is None:
        helper_words = (
            "image",
            "texture",
            "bump",
            "ogldraw",
            "ogl13draw",
            "ogl13texture",
            "oglt2d",
            "cgprogram",
        )
        shader = next(
            (
                s
                for s in shaders
                if not any(
                    word in s.name.lower() or word in _shader_progid(s)
                    for word in helper_words
                )
            ),
            element.child("XSI_Shader"),
        )
    params = _shader_parameters(shader) if shader else {}
    diffuse = _color(params, "diffuse", (0.8, 0.8, 0.8, 1.0))
    if shader and "constant" in _shader_progid(shader):
        diffuse = _color(params, "color", diffuse)
    specular = _color(params, "specular", (0.5, 0.5, 0.5, 1.0))[:3]
    shiny = _number(params.get("shiny", params.get("shininess")))
    roughness = (
        math.sqrt(2.0 / (shiny + 2.0))
        if shiny is not None and shiny > -2.0
        else _number(params.get("roughness"), 0.5)
    )
    transparency = _color(params, "transparency", (0.0, 0.0, 0.0, 0.0))
    refract_inuse = params.get("refract_inuse", params.get("trans_inuse"))
    if refract_inuse in (0, False):
        alpha = 1.0
    else:
        alpha = max(0.0, min(1.0, 1.0 - max(transparency[:3])))
    emission = _color(
        params,
        "incandescence",
        _color(params, "emissive", (0.0, 0.0, 0.0, 1.0)),
    )[:3]
    emission_strength = _number(
        params.get("inc_inten"),
        1.0 if max(emission) > 0.0 else 0.0,
    )
    image_entries: list[tuple[Element, str, str]] = []
    for image_shader in shaders:
        for pname, ref in _shader_image_params(image_shader):
            image_entries.append((image_shader, pname, ref))

    def _classify(entry: tuple[Element, str, str]) -> str:
        sh, pname, ref = entry
        combined = f"{pname} {sh.name.lower()} {ref.lower()}"
        if "normal" in combined or "bump" in combined or "norm_" in combined or "_norm" in combined:
            return "normal"
        if "spec" in combined:
            return "specular"
        return "diffuse"

    normal_image = next(
        (ref for entry in image_entries if _classify(entry) == "normal" for _sh, _pn, ref in (entry,)),
        None,
    )
    specular_image = next(
        (ref for entry in image_entries if _classify(entry) == "specular" for _sh, _pn, ref in (entry,)),
        None,
    )
    diffuse_entry = next(
        (entry for entry in image_entries if _classify(entry) == "diffuse"),
        image_entries[0] if image_entries else None,
    )
    image = diffuse_entry[2] if diffuse_entry else None
    uv_map: str | None = None
    if diffuse_entry is not None:
        diff_params = _shader_parameters(diffuse_entry[0])
        for key in ("tspace_id", "tspace_id1"):
            candidate_uv = diff_params.get(key)
            if isinstance(candidate_uv, str) and candidate_uv:
                uv_map = candidate_uv
                break
    return Material(
        name=element.name or "Material",
        shader=shader.name if shader else "",
        diffuse=diffuse,
        specular=specular,
        roughness=max(0.0, min(1.0, float(roughness))),
        metallic=max(0.0, min(1.0, _number(params.get("metallic"), 0.0))),
        alpha=alpha,
        emission=emission,
        emission_strength=float(emission_strength),
        image=image,
        uv_map=uv_map,
        normal_image=normal_image,
        specular_image=specular_image,
        parameters=params,
    )


def _read_si_material(element: Element) -> Material:
    values = element.values
    diffuse = (
        max(0.0, min(1.0, float(_number(values[0], 0.8)))),
        max(0.0, min(1.0, float(_number(values[1], 0.8)))),
        max(0.0, min(1.0, float(_number(values[2], 0.8)))),
        max(0.0, min(1.0, float(_number(values[3], 1.0)))),
    ) if len(values) >= 4 else (0.8, 0.8, 0.8, 1.0)
    power = _number(values[4]) if len(values) >= 5 else None
    roughness = (
        math.sqrt(2.0 / (power + 2.0))
        if power is not None and power > -2.0
        else 0.5
    )
    specular = (
        float(_number(values[5], 0.5)),
        float(_number(values[6], 0.5)),
        float(_number(values[7], 0.5)),
    ) if len(values) >= 8 else (0.5, 0.5, 0.5)
    emission = (
        float(_number(values[8], 0.0)),
        float(_number(values[9], 0.0)),
        float(_number(values[10], 0.0)),
    ) if len(values) >= 11 else (0.0, 0.0, 0.0)
    emission_strength = 1.0 if max(emission) > 0.0 else 0.0
    image = None
    tex2d = element.child("SI_Texture2D")
    if tex2d:
        image = next(
            (
                value
                for value in tex2d.values
                if isinstance(value, str) and value and value.upper() not in _PARAM_TYPES
            ),
            None,
        )
    return Material(
        name=element.name or "Material",
        shader="SI_Material",
        diffuse=diffuse,
        specular=specular,
        roughness=max(0.0, min(1.0, float(roughness))),
        metallic=0.0,
        alpha=diffuse[3],
        emission=emission,
        emission_strength=emission_strength,
        image=image,
    )


_PARAM_TYPES = {
    "BOOLEAN",
    "BYTE",
    "INTEGER",
    "LONG",
    "FLOAT",
    "DOUBLE",
    "STRING",
    "COLOR",
    "VECTOR",
    "IMAGE",
}


def _iter_shader_triples(shader: Element | None) -> Iterator[tuple[str, str, object]]:
    if shader is None:
        return
    values = shader.values
    if not values:
        return
    index = 0
    if isinstance(values[0], str) and values[0].upper() not in _PARAM_TYPES:
        second_is_type = (
            len(values) >= 2
            and isinstance(values[1], str)
            and values[1].upper() in _PARAM_TYPES
        )
        third_is_type_of_first = (
            len(values) == 3
            and isinstance(values[2], str)
            and values[2].upper() in _PARAM_TYPES
        )
        if not second_is_type and not third_is_type_of_first:
            index = 1
            while (
                index < len(values)
                and isinstance(values[index], int)
                and not isinstance(values[index], bool)
            ):
                index += 1
    while index <= len(values) - 3:
        name, middle, last = values[index : index + 3]
        if not isinstance(name, str):
            index += 1
            continue
        middle_type = isinstance(middle, str) and middle.upper() in _PARAM_TYPES
        last_type = isinstance(last, str) and last.upper() in _PARAM_TYPES
        if middle_type:
            yield name, str(middle).upper(), last
            index += 3
        elif last_type:
            yield name, str(last).upper(), middle
            index += 3
        else:
            index += 1


def _shader_parameters(shader: Element | None) -> dict[str, object]:
    params: dict[str, object] = {}
    for name, _ptype, value in _iter_shader_triples(shader):
        params.setdefault(name.lower(), value)
    return params


def _shader_image_params(shader: Element | None) -> list[tuple[str, str]]:
    images: list[tuple[str, str]] = []
    for name, ptype, value in _iter_shader_triples(shader):
        if ptype == "IMAGE" and isinstance(value, str) and value:
            images.append((name.lower(), value))
    return images


def _read_image_library(scene: Scene, library: Element) -> None:
    for image in library.children_of("XSI_Image", "SI_Image"):
        filename = next(
            (
                value
                for value in image.values
                if isinstance(value, str)
                and value
                and not value.upper() in _PARAM_TYPES
            ),
            None,
        )
        if filename:
            scene.images[image.name] = filename


def _infer_rotate_axis(element: Element) -> str | None:
    vals = element.values
    if len(vals) >= 3 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals[:3]):
        x, y, z = float(vals[0]), float(vals[1]), float(vals[2])
        if abs(x) > 0.5 and abs(y) < 0.1 and abs(z) < 0.1:
            return "X"
        if abs(y) > 0.5 and abs(x) < 0.1 and abs(z) < 0.1:
            return "Y"
        if abs(z) > 0.5 and abs(x) < 0.1 and abs(y) < 0.1:
            return "Z"
    upper_name = element.name.upper()
    if upper_name.endswith("X"):
        return "X"
    if upper_name.endswith("Y"):
        return "Y"
    if upper_name.endswith("Z"):
        return "Z"
    return None


def _iter_own_fcurves(
    element: Element,
    axis_hint: str | None = None,
    action_name: str = "",
) -> Iterator[tuple[Element, str | None, str]]:
    for child in element.children:
        if child.template in {"SI_Model", "XSI_Model"}:
            continue
        if child.template == "XSI_Mixer":
            actions = child.children_of("XSI_Action")
            for idx, action in enumerate(actions):
                clip_name = action.name or f"Action_{idx + 1}"
                yield from _iter_own_fcurves(action, axis_hint, clip_name)
            for sub in child.children:
                if sub.template == "SI_FCurve":
                    yield sub, axis_hint, action_name
        elif child.template == "XSI_Rotate":
            rot_axis = _infer_rotate_axis(child) or axis_hint
            yield from _iter_own_fcurves(child, rot_axis, action_name)
        elif child.template == "XSI_Translate" and child.name.lower() == "translate":
            yield from _iter_own_fcurves(child, "TRANSLATE", action_name)
        elif child.template == "XSI_Scale" and child.name.lower() == "scale":
            yield from _iter_own_fcurves(child, "SCALE", action_name)
        elif child.template == "SI_FCurve":
            yield child, axis_hint, action_name
        else:
            yield from _iter_own_fcurves(child, axis_hint, action_name)


def _read_model(
    scene: Scene, element: Element
) -> tuple[SceneObject, list[AnimationCurve]]:
    obj = SceneObject(
        name=_clean_name(element.name) or "Model",
        source_template=element.template,
    )
    curves: list[AnimationCurve] = []
    for child in element.children:
        template = child.template
        if template == "SI_Transform":
            transform = _read_transform(child)
            if "BASEPOSE" in child.name.upper():
                obj.base_pose = transform
            else:
                obj.transform = transform
        elif template == "XSI_Transform":
            obj.transform = _read_transform(child)
        elif template == "XSI_BasePose":
            obj.base_pose = _read_transform(child)
        elif template == "SI_Visibility" and child.values:
            obj.visible = bool(_int(child.values[0], child, "visibility"))
        elif template == "SI_GlobalMaterial" and child.values:
            obj.material = str(child.values[0])
        elif template in {"SI_Mesh", "XSI_Mesh"}:
            obj.kind = "MESH"
            obj.mesh = _read_mesh(scene, child)
        elif template in {"SI_Camera", "XSI_Camera"}:
            obj.kind = "CAMERA"
            obj.camera = _read_camera(child)
            if not element.name and child.name:
                obj.name = _clean_name(child.name)
        elif template in {"SI_Light", "XSI_Light"}:
            obj.kind = "LIGHT"
            obj.light = _read_light(child)
            if not element.name and child.name:
                obj.name = _clean_name(child.name)
        elif template in {"SI_IK_Root", "SI_IK_Joint", "SI_IK_Effector"}:
            obj.kind = "BONE"
            if template == "SI_IK_Joint" and len(child.values) > 1:
                obj.bone_length = _float(child.values[1], child, "bone length")
        elif template in {"SI_Model", "XSI_Model"}:
            nested, nested_curves = _read_model(scene, child)
            obj.children.append(nested)
            curves.extend(nested_curves)
    for fcurve, axis_hint, action_name in _iter_own_fcurves(element):
        curve = _read_fcurve(fcurve, axis_hint=axis_hint, action_name=action_name)
        if not curve.target or _same_name(curve.target, obj.name):
            obj.animation.append(curve)
        else:
            curves.append(curve)
    if obj.kind == "EMPTY" and not element.name:
        null = element.child("SI_Null")
        if null and null.name:
            obj.name = _clean_name(null.name)
    return obj, curves


def _read_transform(element: Element) -> Transform:
    values = element.values
    if element.template == "XSI_Transform":
        if len(values) < 10:
            raise DotXSIError(
                f"XSI_Transform at line {element.line} has {len(values)} values; expected at least 10."
            )
        order = _rotation_order(values[6])
        polymatricks: list[PolymatricksOp] = []
        poly = element.child("XSI_Polymatricks")
        if poly is not None:
            for op in poly.children:
                if op.template == "XSI_Translate" and len(op.values) >= 3:
                    polymatricks.append(
                        PolymatricksOp("TRANSLATE", op.name, _vec3(op.values, 0, op, "translate"))
                    )
                elif op.template == "XSI_Rotate" and len(op.values) >= 4:
                    polymatricks.append(
                        PolymatricksOp(
                            "ROTATE",
                            op.name,
                            (
                                _float(op.values[0], op, "rotate axis x"),
                                _float(op.values[1], op, "rotate axis y"),
                                _float(op.values[2], op, "rotate axis z"),
                                _float(op.values[3], op, "rotate angle"),
                            ),
                        )
                    )
                elif op.template == "XSI_Scale" and len(op.values) >= 3:
                    polymatricks.append(
                        PolymatricksOp("SCALE", op.name, _vec3(op.values, 0, op, "scale"))
                    )
        return Transform(
            position=_vec3(values, 0, element, "position"),
            rotation=_vec3(values, 3, element, "rotation"),
            scale=_vec3(values, 7, element, "scale"),
            rotation_order=order,
            polymatricks=polymatricks,
        )
    if element.template == "XSI_BasePose":
        if len(values) < 9:
            raise DotXSIError(
                f"XSI_BasePose at line {element.line} has {len(values)} values; expected 9."
            )
        return Transform(
            position=_vec3(values, 0, element, "position"),
            rotation=_vec3(values, 3, element, "rotation"),
            scale=_vec3(values, 6, element, "scale"),
        )
    if len(values) < 9:
        raise DotXSIError(
            f"SI_Transform at line {element.line} has {len(values)} values; expected 9."
        )
    return Transform(
        scale=_vec3(values, 0, element, "scale"),
        rotation=_vec3(values, 3, element, "rotation"),
        position=_vec3(values, 6, element, "position"),
    )


def _rotation_order(value: object) -> str:
    if isinstance(value, str):
        normalized = value.upper().replace("-", "")
        if normalized in {"XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX"}:
            return normalized
    if isinstance(value, (int, float)):
        return ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX")[int(value) % 6]
    return "XYZ"


def _face_normal(
    points: Sequence[tuple[float, float, float]],
    polygon: Sequence[int],
) -> tuple[float, float, float]:
    nx = ny = nz = 0.0
    count = len(polygon)
    for i in range(count):
        x1, y1, z1 = points[polygon[i]]
        x2, y2, z2 = points[polygon[(i + 1) % count]]
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length < 1e-12:
        return (0.0, 0.0, 1.0)
    return (nx / length, ny / length, nz / length)


def _pad_corner_normals(mesh: Mesh, target_corners: int) -> None:
    if len(mesh.corner_normals) >= target_corners:
        return
    offset = 0
    for polygon in mesh.polygons:
        poly_len = len(polygon)
        poly_end = min(offset + poly_len, target_corners)
        if len(mesh.corner_normals) < poly_end:
            normal = _face_normal(mesh.points, polygon)
            missing = poly_end - max(offset, len(mesh.corner_normals))
            mesh.corner_normals.extend([normal] * missing)
        offset += poly_len
        if offset >= target_corners:
            break


def _read_mesh(scene: Scene, element: Element) -> Mesh:
    shape = element.child("SI_Shape")
    if shape and len(shape.values) >= 2 and isinstance(shape.values[1], str):
        if shape.values[1].upper() == "INDEXED":
            scene.warnings.append(
                f"{_clean_name(element.name) or 'Mesh'}: SI_Shape INDEXED mode is not fully supported."
            )
    layers = _read_shape(shape) if shape else {}
    named_attrs: dict[str, tuple[str, str, list[tuple[float, ...]]]] = {}
    if not shape:
        xsi_shape = element.child("XSI_Shape")
        if xsi_shape:
            xsi_layers, named_attrs = _read_xsi_shape(xsi_shape)
            layers.update(xsi_layers)
    positions = layers.get("POSITION", [])
    mesh = Mesh(points=[_as_vec3(value) for value in positions])
    vertex_pos_map = _read_vertex_pos_map(element)
    geometry_lists = element.children_of(
        "SI_PolygonList",
        "XSI_PolygonList",
        "SI_TriangleList",
        "XSI_TriangleList",
    )
    for geo_list in geometry_lists:
        _append_polygon_list(
            scene,
            mesh,
            layers,
            geo_list,
            named_attrs=named_attrs,
            vertex_pos_map=vertex_pos_map,
        )
    if element.children_of("SI_TriStripList", "XSI_TriStripList"):
        scene.warnings.append(
            f"{_clean_name(element.name) or 'Mesh'}: SI_TriStripList / XSI_TriStripList is not supported."
        )
    total_corners = sum(len(polygon) for polygon in mesh.polygons)
    if mesh.corner_normals and len(mesh.corner_normals) < total_corners:
        _pad_corner_normals(mesh, total_corners)
    for values in mesh.uv_layers.values():
        if values and len(values) < total_corners:
            values.extend([(0.0, 0.0)] * (total_corners - len(values)))
    for values in mesh.color_layers.values():
        if values and len(values) < total_corners:
            values.extend([(1.0, 1.0, 1.0, 1.0)] * (total_corners - len(values)))
    if not mesh.points:
        scene.warnings.append(
            f"{_clean_name(element.name) or 'Mesh'}: no POSITION array was decoded."
        )
    return mesh


def _read_vertex_pos_map(element: Element) -> list[int] | None:
    vertex_list = element.child("XSI_VertexList")
    if not vertex_list:
        return None
    values = vertex_list.values
    if len(values) < 3 or not (isinstance(values[0], int) and not isinstance(values[0], bool)):
        return None
    nb_attrs = _int(values[0], vertex_list, "vertex attribute count")
    if nb_attrs < 1 or len(values) < 2 + nb_attrs:
        return None
    attr_names = [str(v) for v in values[1 : 1 + nb_attrs]]
    vcount = _int(values[1 + nb_attrs], vertex_list, "vertex count")
    cursor = 2 + nb_attrs
    if cursor + vcount * nb_attrs > len(values):
        return None
    pos_col = next((i for i, name in enumerate(attr_names) if name.lower() == "position"), 0)
    return [
        _int(values[cursor + i * nb_attrs + pos_col], vertex_list, "vertex position index")
        for i in range(vcount)
    ]


_LAYER_ARITY = {
    "POSITION": 3,
    "NORMAL": 3,
    "TANGENT": 3,
    "BINORMAL": 3,
    "COLOR": 4,
}


def _semantic_arity(semantic: str) -> int:
    upper = semantic.upper()
    if upper.startswith("TEX_COORD") or upper.startswith("UV"):
        return 2
    for key, arity in _LAYER_ARITY.items():
        if upper.startswith(key):
            return arity
    return 1


def _read_shape(element: Element) -> dict[str, list[tuple[float, ...]]]:
    values = element.values
    if len(values) < 2:
        return {}
    count = _int(values[0], element, "shape array count")
    cursor = 2
    layers: dict[str, list[tuple[float, ...]]] = {}
    for _ in range(count):
        if cursor + 1 >= len(values):
            raise DotXSIError(
                f"SI_Shape at line {element.line} ends before all {count} arrays."
            )
        entries = _int(values[cursor], element, "shape entry count")
        semantic = str(values[cursor + 1])
        cursor += 2
        if (
            semantic.upper().startswith("TEX_COORD")
            and cursor < len(values)
            and isinstance(values[cursor], str)
        ):
            cursor += 1
        arity = _semantic_arity(semantic)
        required = entries * arity
        if cursor + required > len(values):
            raise DotXSIError(
                f"{semantic} array at line {element.line} needs {required} scalars; "
                f"only {len(values) - cursor} remain."
            )
        flat = [
            _float(value, element, f"{semantic} value")
            for value in values[cursor : cursor + required]
        ]
        cursor += required
        layers[semantic.upper()] = [
            tuple(flat[index : index + arity])
            for index in range(0, len(flat), arity)
        ]
    return layers


def _read_xsi_shape(
    element: Element,
) -> tuple[
    dict[str, list[tuple[float, ...]]],
    dict[str, tuple[str, str, list[tuple[float, ...]]]],
]:
    layers: dict[str, list[tuple[float, ...]]] = {}
    named_attrs: dict[str, tuple[str, str, list[tuple[float, ...]]]] = {}
    for attr_list in element.children_of("XSI_SubComponentAttributeList"):
        values = attr_list.values
        if len(values) < 3:
            continue
        semantic = str(values[0]).upper()
        type_str = str(values[1]).upper()
        digit_match = re.search(r"(\d+)$", type_str)
        arity = (
            int(digit_match.group(1))
            if digit_match and 1 <= int(digit_match.group(1)) <= 4
            else _semantic_arity(semantic)
        )
        count = _int(values[2], attr_list, "attribute entry count")
        required = count * arity
        if 3 + required > len(values):
            raise DotXSIError(
                f"{semantic} attribute array at line {attr_list.line} needs {required} scalars; "
                f"only {len(values) - 3} remain."
            )
        flat = [
            _float(value, attr_list, semantic)
            for value in values[3 : 3 + required]
        ]
        data = [
            tuple(flat[index : index + arity])
            for index in range(0, len(flat), arity)
        ]
        layers.setdefault(semantic, data)
        display_name = attr_list.name or semantic
        named_attrs[display_name.casefold()] = (semantic, display_name, data)
        named_attrs.setdefault(semantic.casefold(), (semantic, display_name, data))
    for vertex_list in element.children_of("XSI_VertexList"):
        values = vertex_list.values
        if len(values) < 2 or not isinstance(values[0], str):
            continue
        semantics = values[0].split("|")
        count = _int(values[1], vertex_list, "vertex count")
        cursor = 2
        for semantic in semantics:
            arity = _semantic_arity(semantic)
            required = count * arity
            if cursor + required > len(values):
                break
            flat = [
                _float(value, vertex_list, semantic)
                for value in values[cursor : cursor + required]
            ]
            data = [
                tuple(flat[index : index + arity])
                for index in range(0, len(flat), arity)
            ]
            layers[semantic.upper()] = data
            named_attrs.setdefault(semantic.casefold(), (semantic.upper(), semantic, data))
            cursor += required
    return layers, named_attrs


def _append_corner_attribute(
    scene: Scene,
    mesh: Mesh,
    semantic: str,
    display_name: str,
    source: list[tuple[float, ...]] | None,
    indices: list[int],
    corners_before: int,
    element: Element,
) -> None:
    if not source or any(index < 0 or index >= len(source) for index in indices):
        scene.warnings.append(
            f"{element.name or 'PolygonList'}: {display_name} indices could not be resolved."
        )
        return
    corners_data = [source[index] for index in indices]
    upper = semantic.upper()
    if upper.startswith("NORMAL"):
        if len(mesh.corner_normals) < corners_before:
            _pad_corner_normals(mesh, corners_before)
        mesh.corner_normals.extend(_as_vec3(value) for value in corners_data)
    elif upper.startswith("TEX_COORD") or upper.startswith("TEXCOORD") or upper.startswith("UV"):
        name = re.sub(r"^TEX_COORD_?", "", display_name, flags=re.IGNORECASE) or "UVMap"
        uv_layer = mesh.uv_layers.setdefault(name, [])
        if len(uv_layer) < corners_before:
            uv_layer.extend([(0.0, 0.0)] * (corners_before - len(uv_layer)))
        uv_layer.extend(_as_vec2(value) for value in corners_data)
    elif upper.startswith("COLOR"):
        color_layer = mesh.color_layers.setdefault(display_name, [])
        if len(color_layer) < corners_before:
            color_layer.extend(
                [(1.0, 1.0, 1.0, 1.0)] * (corners_before - len(color_layer))
            )
        color_layer.extend(_as_vec4(value) for value in corners_data)


def _append_interleaved_list(
    scene: Scene,
    mesh: Mesh,
    layers: dict[str, list[tuple[float, ...]]],
    named_attrs: dict[str, tuple[str, str, list[tuple[float, ...]]]],
    vertex_pos_map: list[int] | None,
    element: Element,
    is_triangles: bool,
) -> None:
    values = element.values
    nb_attrs = _int(values[0], element, "attribute count")
    header_len = (3 if is_triangles else 4) + nb_attrs
    if nb_attrs < 0 or len(values) < header_len:
        raise DotXSIError(
            f"{element.template} at line {element.line} has fewer header values than declared."
        )
    attr_names = [str(values[1 + i]) for i in range(nb_attrs)]
    material = str(values[1 + nb_attrs])
    if is_triangles:
        polygon_count = _int(values[2 + nb_attrs], element, "triangle count")
        cursor = 3 + nb_attrs
    else:
        _corners = _int(values[2 + nb_attrs], element, "polygon node count")
        polygon_count = _int(values[3 + nb_attrs], element, "polygon count")
        cursor = 4 + nb_attrs
    stride = 1 + nb_attrs
    attr_indices: list[list[int]] = [[] for _ in range(nb_attrs)]
    corners_before = sum(len(polygon) for polygon in mesh.polygons)
    for _ in range(polygon_count):
        if is_triangles:
            size = 3
        else:
            if cursor >= len(values):
                raise DotXSIError(f"Polygon list at line {element.line} is truncated.")
            size = _int(values[cursor], element, "polygon size")
            cursor += 1
        if cursor + size * stride > len(values):
            raise DotXSIError(f"Polygon list at line {element.line} is truncated.")
        polygon: list[int] = []
        for _corner in range(size):
            v_idx = _int(values[cursor], element, "point index")
            if vertex_pos_map is not None:
                if v_idx < 0 or v_idx >= len(vertex_pos_map):
                    raise DotXSIError(
                        f"Polygon list at line {element.line} references vertex {v_idx} outside "
                        f"0..{max(len(vertex_pos_map) - 1, 0)}."
                    )
                v_idx = vertex_pos_map[v_idx]
            if v_idx < 0 or v_idx >= len(mesh.points):
                raise DotXSIError(
                    f"Polygon list at line {element.line} references a point outside "
                    f"0..{max(len(mesh.points) - 1, 0)}."
                )
            polygon.append(v_idx)
            for attr_idx in range(nb_attrs):
                attr_indices[attr_idx].append(
                    _int(values[cursor + 1 + attr_idx], element, f"{attr_names[attr_idx]} index")
                )
            cursor += stride
        mesh.polygons.append(polygon)
        mesh.face_materials.append(material)
    for attr_name, indices in zip(attr_names, attr_indices):
        resolved = named_attrs.get(attr_name.casefold())
        if resolved is not None:
            semantic, display_name, source = resolved
        else:
            semantic = attr_name.upper()
            display_name = attr_name
            source = layers.get(semantic)
        _append_corner_attribute(
            scene,
            mesh,
            semantic,
            display_name,
            source,
            indices,
            corners_before,
            element,
        )


def _append_polygon_list(
    scene: Scene,
    mesh: Mesh,
    layers: dict[str, list[tuple[float, ...]]],
    element: Element,
    *,
    named_attrs: dict[str, tuple[str, str, list[tuple[float, ...]]]] | None = None,
    vertex_pos_map: list[int] | None = None,
) -> None:
    values = element.values
    if (
        element.template == "XSI_PolygonList"
        and len(values) >= 4
        and isinstance(values[0], int)
        and not isinstance(values[0], bool)
    ):
        _append_interleaved_list(
            scene,
            mesh,
            layers,
            named_attrs or {},
            vertex_pos_map,
            element,
            is_triangles=False,
        )
        return
    if (
        element.template == "XSI_TriangleList"
        and len(values) >= 4
        and isinstance(values[0], int)
        and not isinstance(values[0], bool)
        and len(values) > 3 + values[0]
        and isinstance(values[1], str)
        and isinstance(values[1 + values[0]], str)
    ):
        _append_interleaved_list(
            scene,
            mesh,
            layers,
            named_attrs or {},
            vertex_pos_map,
            element,
            is_triangles=True,
        )
        return
    if element.template in {"SI_TriangleList", "XSI_TriangleList"}:
        if len(values) < 3:
            raise DotXSIError(
                f"{element.template} at line {element.line} has fewer than three header values."
            )
        if element.template == "SI_TriangleList" or (
            isinstance(values[0], int) and not isinstance(values[0], bool)
        ):
            tri_count = _int(values[0], element, "triangle count")
            information = str(values[1])
            material = str(values[2])
        else:
            information = str(values[0])
            material = str(values[1])
            tri_count = _int(values[2], element, "triangle count")
        cursor = 3
        corners = tri_count * 3
        if cursor + corners > len(values):
            raise DotXSIError(f"Triangle list at line {element.line} is truncated.")
        sizes = [3] * tri_count
    elif element.template == "XSI_PolygonList":
        if len(values) < 4:
            raise DotXSIError(
                f"XSI_PolygonList at line {element.line} has fewer than four header values."
            )
        information = str(values[0])
        material = str(values[1])
        corners = _int(values[2], element, "polygon node count")
        polygon_count = _int(values[3], element, "polygon count")
        cursor = 4
        if cursor + polygon_count + corners > len(values):
            raise DotXSIError(f"Polygon list at line {element.line} is truncated.")
        sizes = [
            _int(value, element, "polygon size")
            for value in values[cursor : cursor + polygon_count]
        ]
        cursor += polygon_count
        if sum(sizes) != corners:
            raise DotXSIError(
                f"Polygon list at line {element.line} declares {corners} nodes, "
                f"but polygon sizes sum to {sum(sizes)}."
            )
    else:
        if len(values) < 4:
            raise DotXSIError(
                f"SI_PolygonList at line {element.line} has fewer than four header values."
            )
        polygon_count = _int(values[0], element, "polygon count")
        information = str(values[1])
        material = str(values[2])
        corners = _int(values[3], element, "polygon node count")
        cursor = 4
        if cursor + polygon_count + corners > len(values):
            raise DotXSIError(f"Polygon list at line {element.line} is truncated.")
        sizes = [
            _int(value, element, "polygon size")
            for value in values[cursor : cursor + polygon_count]
        ]
        cursor += polygon_count
        if sum(sizes) != corners:
            raise DotXSIError(
                f"Polygon list at line {element.line} declares {corners} nodes, "
                f"but polygon sizes sum to {sum(sizes)}."
            )
    point_indices = [
        _int(value, element, "point index")
        for value in values[cursor : cursor + corners]
    ]
    cursor += corners
    corners_before = sum(len(polygon) for polygon in mesh.polygons)
    start = 0
    for size in sizes:
        polygon = point_indices[start : start + size]
        if any(index < 0 or index >= len(mesh.points) for index in polygon):
            raise DotXSIError(
                f"Polygon list at line {element.line} references a point outside "
                f"0..{max(len(mesh.points) - 1, 0)}."
            )
        mesh.polygons.append(polygon)
        mesh.face_materials.append(material)
        start += size
    for semantic in filter(None, information.split("|")):
        if cursor + corners > len(values):
            scene.warnings.append(
                f"{element.name or 'PolygonList'}: missing {semantic} corner indices."
            )
            break
        indices = [
            _int(value, element, f"{semantic} index")
            for value in values[cursor : cursor + corners]
        ]
        cursor += corners
        source = layers.get(semantic.upper())
        _append_corner_attribute(
            scene,
            mesh,
            semantic,
            semantic,
            source,
            indices,
            corners_before,
            element,
        )


def _read_camera_object(element: Element) -> SceneObject:
    return SceneObject(
        name=_clean_name(element.name) or "Camera",
        kind="CAMERA",
        camera=_read_camera(element),
        source_template=element.template,
    )


def _read_camera(element: Element) -> Camera:
    values = element.values
    if element.template == "XSI_Camera":
        if len(values) < 9:
            raise DotXSIError(
                f"XSI_Camera at line {element.line} has {len(values)} values; expected at least 9."
            )
        fov = _float(values[2], element, "camera field of view")
        if 0.0 < fov <= math.pi and element.child("XSI_CameraFocalLength") is not None:
            fov = math.degrees(fov)
        return Camera(
            aspect=_float(values[1], element, "camera aspect"),
            field_of_view=fov,
            fov_type="VERTICAL" if _int(values[3], element, "camera fov type") == 0 else "HORIZONTAL",
            projection="ORTHO" if _int(values[4], element, "camera projection") == 0 else "PERSP",
            ortho_height=_float(values[5], element, "camera ortho height"),
            near=_float(values[7], element, "camera near plane"),
            far=_float(values[8], element, "camera far plane"),
        )
    if len(values) < 10:
        raise DotXSIError(
            f"SI_Camera at line {element.line} has {len(values)} values; expected 10."
        )
    return Camera(
        position=_vec3(values, 0, element, "camera position"),
        target=_vec3(values, 3, element, "camera interest"),
        roll=_float(values[6], element, "camera roll"),
        field_of_view=_float(values[7], element, "camera field of view"),
        near=_float(values[8], element, "camera near plane"),
        far=_float(values[9], element, "camera far plane"),
    )


def _read_light_object(element: Element) -> SceneObject:
    return SceneObject(
        name=_clean_name(element.name) or "Light",
        kind="LIGHT",
        light=_read_light(element),
        source_template=element.template,
    )


def _read_light(element: Element) -> Light:
    values = element.values
    if len(values) < 7:
        raise DotXSIError(
            f"SI_Light at line {element.line} has {len(values)} values; expected at least 7."
        )
    type_index = _int(values[0], element, "light type")
    kinds = {0: "POINT", 1: "SUN", 2: "SPOT", 3: "SUN"}
    light = Light(
        kind=kinds.get(type_index, "POINT"),
        color=_vec3(values, 1, element, "light color"),
        position=_vec3(values, 4, element, "light position"),
    )
    if len(values) >= 10:
        light.target = _vec3(values, 7, element, "light interest")
    if len(values) >= 11:
        light.cone_angle = _float(values[10], element, "light cone")
    if len(values) >= 12:
        light.spread_angle = _float(values[11], element, "light spread")
    info = element.child("SI_LightInfo")
    if info and len(info.values) >= 9:
        light.intensity = _float(info.values[8], info, "light intensity")
    return light


def _read_fcurve(
    element: Element,
    axis_hint: str | None = None,
    action_name: str = "",
) -> AnimationCurve:
    values = element.values
    if len(values) < 6:
        raise DotXSIError(
            f"SI_FCurve at line {element.line} has {len(values)} values; expected at least 6."
        )
    target = _clean_name(str(values[0]))
    channel = str(values[1])
    if target in {"", "0", "1"}:
        kine_match = re.search(r"\.kine\.", channel, re.IGNORECASE)
        if kine_match:
            target = _clean_name(channel[: kine_match.start()])
            channel = "kine." + channel[kine_match.end() :]
    if axis_hint in {"X", "Y", "Z"} and channel.lower() == "angle":
        channel = f"ROTATION-{axis_hint}"
    elif axis_hint in {"TRANSLATE", "SCALE"} and channel.upper() in {"X", "Y", "Z"}:
        prefix = "TRANSLATION" if axis_hint == "TRANSLATE" else "SCALING"
        channel = f"{prefix}-{channel.upper()}"
    interpolation = str(values[2])
    declared = _int(values[4], element, "values per key")
    key_count = _int(values[5], element, "key count")
    if key_count < 0:
        raise DotXSIError(
            f"SI_FCurve at line {element.line} declares a negative key count: {key_count}."
        )
    remaining = len(values) - 6
    if key_count == 0:
        values_per_key = max(2, declared)
    elif declared >= 2 and key_count * declared == remaining:
        values_per_key = declared
    elif declared >= 1 and key_count * (declared + 1) == remaining:
        values_per_key = declared + 1
    else:
        values_per_key = max(2, declared)
    required = key_count * values_per_key
    if len(values) < 6 + required:
        raise DotXSIError(
            f"SI_FCurve at line {element.line} declares {key_count} keys of "
            f"{values_per_key} values, but its key array is truncated."
        )
    flat = [
        _float(value, element, "animation key")
        for value in values[6 : 6 + required]
    ]
    keys = [
        tuple(flat[index : index + values_per_key])
        for index in range(0, len(flat), values_per_key)
    ]
    extrapolation = _read_extrapolation(element.child("XSI_Extrapolation", "SI_Extrapolation"))
    return AnimationCurve(
        target,
        channel,
        interpolation,
        keys,
        action=action_name,
        extrapolation=extrapolation,
    )


def _read_extrapolation(element: Element | None) -> str:
    if element is None or not element.values:
        return ""
    val = element.values[0]
    if isinstance(val, str):
        upper = val.upper()
        if "CYCLE_RELATIVE" in upper or "OFFSET" in upper:
            return "CYCLE_OFFSET"
        if "CYCLE" in upper or "REPEAT" in upper:
            return "CYCLE"
        if "OSCILLATE" in upper or "SHUTTLE" in upper or "MIRROR" in upper:
            return "OSCILLATE"
        if "HOLD" in upper or "CONSTANT" in upper:
            return "HOLD"
        return ""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return {0: "HOLD", 1: "HOLD", 3: "CYCLE", 4: "CYCLE_OFFSET", 5: "OSCILLATE"}.get(
            int(val), ""
        )
    return ""


def _assign_curves(scene: Scene, curves: list[AnimationCurve]) -> None:
    objects = list(scene.walk())
    for curve in curves:
        target = next(
            (obj for obj in objects if _same_name(obj.name, curve.target)),
            None,
        )
        if target is None:
            scene.warnings.append(
                f"Animation target {curve.target!r} was not found; skipped {curve.channel}."
            )
        else:
            target.animation.append(curve)


def _assign_envelopes(scene: Scene, envelopes: list[Element]) -> None:
    objects = list(scene.walk())
    by_target: dict[int, tuple[SceneObject, list[tuple[str, list[tuple[int, float]]]]]] = {}
    for envelope in envelopes:
        values = envelope.values
        if len(values) < 3:
            scene.warnings.append(
                f"SI_Envelope at line {envelope.line} has fewer than three header values."
            )
            continue
        target_name = _clean_name(str(values[0]) or envelope.name)
        deformer = _clean_name(str(values[1]))
        count = _int(values[2], envelope, "envelope weight count")
        if len(values) < 3 + count * 2:
            raise DotXSIError(
                f"SI_Envelope at line {envelope.line} declares {count} weights, "
                "but its weight array is truncated."
            )
        target = next(
            (
                obj
                for obj in objects
                if obj.mesh is not None and _same_name(obj.name, target_name)
            ),
            None,
        )
        if target is None:
            scene.warnings.append(
                f"Envelope target {target_name!r} was not found."
            )
            continue
        raw_weights: list[tuple[int, float]] = []
        for index in range(count):
            vertex = _int(values[3 + index * 2], envelope, "envelope vertex")
            weight = _float(values[4 + index * 2], envelope, "envelope weight")
            if 0 <= vertex < len(target.mesh.points):
                raw_weights.append((vertex, weight))
        entry = by_target.setdefault(id(target), (target, []))
        entry[1].append((deformer, raw_weights))
    for target, mesh_envelopes in by_target.values():
        assert target.mesh is not None
        uses_percent = any(w > 1.0 for _, raw in mesh_envelopes for _, w in raw)
        scale = 0.01 if uses_percent else 1.0
        for deformer, raw in mesh_envelopes:
            weights = [
                (vertex, max(0.0, min(1.0, weight * scale)))
                for vertex, weight in raw
            ]
            target.mesh.envelope_weights.setdefault(deformer, []).extend(weights)


def _read_frame(scene: Scene, element: Element) -> SceneObject:
    obj = SceneObject(
        name=_clean_name(element.name) or "Frame",
        source_template=element.template,
    )
    for child in element.children:
        if child.template == "FrameTransformMatrix" and len(child.values) >= 16:
            obj.transform = Transform(
                matrix=tuple(
                    _float(value, child, "frame transform matrix")
                    for value in child.values[:16]
                )
            )
        elif child.template == "Mesh":
            obj.kind = "MESH"
            obj.mesh = _read_legacy_mesh(scene, child, obj.name)
        elif child.template == "Frame":
            obj.children.append(_read_frame(scene, child))
    return obj


def _read_legacy_face_indices(
    values: Sequence[object],
    cursor: int,
    face_count: int,
    polygons: Sequence[Sequence[int]],
    element: Element,
    label: str,
) -> list[list[int]]:
    faces: list[list[int]] = []
    for face_idx in range(face_count):
        if cursor >= len(values):
            raise DotXSIError(f"{label} at line {element.line} is truncated.")
        expected_len = len(polygons[face_idx]) if face_idx < len(polygons) else None
        if (
            expected_len is not None
            and cursor + 1 < len(values)
            and values[cursor] == face_idx
            and values[cursor + 1] == expected_len
        ):
            cursor += 1
        size = _int(values[cursor], element, f"{label} face size")
        cursor += 1
        if cursor + size > len(values):
            raise DotXSIError(f"{label} at line {element.line} is truncated.")
        faces.append(
            [_int(values[cursor + k], element, f"{label} index") for k in range(size)]
        )
        cursor += size
    return faces


def _read_legacy_mesh(scene: Scene, element: Element, mesh_name: str) -> Mesh:
    values = element.values
    if not values:
        return Mesh()
    nverts = _int(values[0], element, "mesh vertex count")
    cursor = 1
    if cursor + nverts * 3 > len(values):
        raise DotXSIError(f"Mesh at line {element.line} has truncated vertices.")
    points = [
        (
            _float(values[cursor + i * 3], element, "vertex x"),
            _float(values[cursor + i * 3 + 1], element, "vertex y"),
            _float(values[cursor + i * 3 + 2], element, "vertex z"),
        )
        for i in range(nverts)
    ]
    cursor += nverts * 3
    mesh = Mesh(points=points)
    if cursor < len(values):
        nfaces = _int(values[cursor], element, "mesh face count")
        cursor += 1
        for _ in range(nfaces):
            if cursor >= len(values):
                raise DotXSIError(f"Mesh at line {element.line} has truncated faces.")
            size = _int(values[cursor], element, "face size")
            cursor += 1
            if cursor + size > len(values):
                raise DotXSIError(f"Mesh at line {element.line} has truncated face indices.")
            poly = [_int(values[cursor + k], element, "face vertex") for k in range(size)]
            if any(idx < 0 or idx >= nverts for idx in poly):
                raise DotXSIError(
                    f"Mesh at line {element.line} references vertex outside 0..{max(nverts - 1, 0)}."
                )
            mesh.polygons.append(poly)
            cursor += size
    mat_list = element.child("MeshMaterialList")
    if mat_list and len(mat_list.values) >= 2:
        nmats = _int(mat_list.values[0], mat_list, "material count")
        nface_mats = _int(mat_list.values[1], mat_list, "face material count")
        face_mat_indices = [
            _int(v, mat_list, "face material index")
            for v in mat_list.values[2 : 2 + nface_mats]
        ]
        mat_children = mat_list.children_of("SI_Material", "XSI_Material", "Material")
        mat_names: list[str] = []
        for idx, mat_elem in enumerate(mat_children):
            mat = _read_material(mat_elem)
            if not mat_elem.name:
                mat.name = f"{mesh_name}_Mat{idx}"
            scene.materials[mat.name] = mat
            mat_names.append(mat.name)
        if mat_names and mesh.polygons:
            if len(face_mat_indices) == 1:
                idx = face_mat_indices[0]
                if 0 <= idx < len(mat_names):
                    mesh.face_materials = [mat_names[idx]] * len(mesh.polygons)
            else:
                for face_idx in range(len(mesh.polygons)):
                    idx = face_mat_indices[face_idx] if face_idx < len(face_mat_indices) else 0
                    mesh.face_materials.append(
                        mat_names[idx] if 0 <= idx < len(mat_names) else ""
                    )
        elif nmats == 0:
            mesh.face_materials = []
    normals_elem = element.child("SI_MeshNormals", "MeshNormals")
    if normals_elem and normals_elem.values:
        nvals = normals_elem.values
        nnorms = _int(nvals[0], normals_elem, "normal count")
        ncursor = 1
        if ncursor + nnorms * 3 <= len(nvals):
            norms = [
                (
                    _float(nvals[ncursor + i * 3], normals_elem, "normal x"),
                    _float(nvals[ncursor + i * 3 + 1], normals_elem, "normal y"),
                    _float(nvals[ncursor + i * 3 + 2], normals_elem, "normal z"),
                )
                for i in range(nnorms)
            ]
            ncursor += nnorms * 3
            if ncursor < len(nvals):
                nface_norms = _int(nvals[ncursor], normals_elem, "face normal count")
                ncursor += 1
                face_norm_indices = _read_legacy_face_indices(
                    nvals, ncursor, nface_norms, mesh.polygons, normals_elem, "mesh normals"
                )
                for poly_normals in face_norm_indices:
                    for idx in poly_normals:
                        mesh.corner_normals.append(
                            norms[idx] if 0 <= idx < len(norms) else (0.0, 0.0, 1.0)
                        )
    uv_elem = element.child("SI_MeshTextureCoords", "MeshTextureCoords")
    if uv_elem and uv_elem.values:
        uvals = uv_elem.values
        nuvs = _int(uvals[0], uv_elem, "texture coord count")
        ucursor = 1
        if ucursor + nuvs * 2 <= len(uvals):
            uvs = [
                (
                    _float(uvals[ucursor + i * 2], uv_elem, "u"),
                    _float(uvals[ucursor + i * 2 + 1], uv_elem, "v"),
                )
                for i in range(nuvs)
            ]
            ucursor += nuvs * 2
            if ucursor < len(uvals):
                nface_uvs = _int(uvals[ucursor], uv_elem, "face uv count")
                ucursor += 1
                face_uv_indices = _read_legacy_face_indices(
                    uvals, ucursor, nface_uvs, mesh.polygons, uv_elem, "mesh uvs"
                )
                mesh.uv_layers["UVMap"] = [
                    uvs[idx] if 0 <= idx < len(uvs) else (0.0, 0.0)
                    for poly_uvs in face_uv_indices
                    for idx in poly_uvs
                ]
            elif nuvs == len(mesh.points) and mesh.polygons:
                mesh.uv_layers["UVMap"] = [
                    uvs[v_idx] for poly in mesh.polygons for v_idx in poly
                ]
    return mesh


def _color(
    params: dict[str, object],
    prefix: str,
    default: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    values = []
    lower_prefix = prefix.lower()
    for channel, fallback in zip(("red", "green", "blue", "alpha"), default):
        values.append(_number(params.get(f"{lower_prefix}.{channel}"), fallback))
    return tuple(float(value) for value in values)  # type: ignore[return-value]


def _number(value: object, default: float | None = None) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return default


def _float(value: object, element: Element, field_name: str) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        result = float(value)
        if math.isfinite(result):
            return result
    raise DotXSIError(
        f"{field_name} in {element.template} at line {element.line} is not a finite number: {value!r}."
    )


def _int(value: object, element: Element, field_name: str) -> int:
    result = _float(value, element, field_name)
    if not result.is_integer():
        raise DotXSIError(
            f"{field_name} in {element.template} at line {element.line} is not an integer: {value!r}."
        )
    return int(result)


def _vec3(
    values: Sequence[object],
    start: int,
    element: Element,
    field_name: str,
) -> tuple[float, float, float]:
    if start + 3 > len(values):
        raise DotXSIError(
            f"{field_name} in {element.template} at line {element.line} is truncated."
        )
    return tuple(
        _float(value, element, field_name) for value in values[start : start + 3]
    )  # type: ignore[return-value]


def _as_vec2(value: Sequence[float]) -> tuple[float, float]:
    return (float(value[0]), float(value[1]))


def _as_vec3(value: Sequence[float]) -> tuple[float, float, float]:
    return (float(value[0]), float(value[1]), float(value[2]))


def _as_vec4(value: Sequence[float]) -> tuple[float, float, float, float]:
    padded = tuple(value) + (1.0, 1.0, 1.0, 1.0)
    return tuple(float(item) for item in padded[:4])  # type: ignore[return-value]


def _clean_name(name: str) -> str:
    value = name.strip().strip('"')
    prefixes = (
        "MDL-",
        "MSH-",
        "SHP-",
        "SRT-",
        "BASEPOSE-",
        "CAM-",
        "LGT-",
        "FRM-",
    )
    for prefix in prefixes:
        if value.upper().startswith(prefix):
            return value[len(prefix) :]
    return value


def _same_name(left: str, right: str) -> bool:
    a, b = _clean_name(left), _clean_name(right)
    return a.casefold() == b.casefold() or a.rsplit(".", 1)[-1].casefold() == b.rsplit(".", 1)[-1].casefold()
