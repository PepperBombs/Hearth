"""Safe parser for Markdown notes with optional YAML front matter.

The front matter parser intentionally implements only a small, safe YAML
subset: mappings, sequences, inline lists/maps, quoted and plain scalars and
literal/folded block scalars.  It never evaluates tags, anchors or arbitrary
expressions.  Front matter is untrusted user data.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence


class FrontMatterError(ValueError):
    """Raised when front matter is malformed or outside the safe subset."""


@dataclass(frozen=True)
class MarkdownLink:
    """A link found in Markdown body text."""

    kind: str
    text: str
    target: str


@dataclass(frozen=True)
class ParsedMarkdown:
    """Result of parsing one Markdown document."""

    title: str
    body: str
    front_matter: dict[str, Any]
    tags: tuple[str, ...]
    links: tuple[MarkdownLink, ...]


MAX_FRONT_MATTER_CHARS = 16_384

_INT_RE = re.compile(r"^[+-]?[0-9]+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:[0-9]+\.[0-9]*|\.[0-9]+|[0-9]+[eE][+-]?[0-9]+|[0-9]+\.[0-9]*[eE][+-]?[0-9]+)$")
_HEADING_RE = re.compile(r" {0,3}#{1,6}[ \t]+")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_INLINE_CODE_RE = re.compile(r"(`+)([^`]*?)\1")
_INLINE_LINK_RE = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)(?:[ \t]+(?:\"[^\"]*\"|'[^']*'))?\)")
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|([^\]]+))?\]\]")
_TAG_RE = re.compile(r"(?<!\S)#([^\s#]+)")


def parse_markdown(text: str, *, fallback_title: str = "Untitled") -> ParsedMarkdown:
    """Parse UTF-8 Markdown text into a title, body, front matter, tags and links."""

    title, body, front_matter = parse_document(text, fallback_title=fallback_title)
    tags = extract_tags(body, front_matter)
    links = extract_links(body)
    return ParsedMarkdown(
        title=title,
        body=body,
        front_matter=front_matter,
        tags=tags,
        links=links,
    )


def parse_document(
    text: str, *, fallback_title: str = "Untitled"
) -> tuple[str, str, dict[str, Any]]:
    """Return title, body and front matter without deriving tags or links.

    Scans use this, because link extraction can take quadratic time on hostile
    input and its result is not part of a record.
    """

    if not isinstance(text, str):
        raise FrontMatterError("markdown text must be a string")
    if text.startswith("\ufeff"):
        text = text[1:]
    try:
        front_matter, body = _split_front_matter(text)
    except RecursionError:
        raise FrontMatterError("front matter is nested too deeply") from None
    return _extract_title(front_matter, body, fallback_title), body, front_matter


def _split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines(keepends=True)
    if not lines:
        return {}, ""
    first = lines[0].rstrip("\r\n")
    if first.strip() != "---":
        return {}, text

    closing: int | None = None
    for index in range(1, len(lines)):
        line = lines[index].rstrip("\r\n")
        if line in ("---", "..."):
            closing = index
            break
    if closing is None:
        raise FrontMatterError("unterminated front matter block")

    front_text = "".join(lines[1:closing])
    body = "".join(lines[closing + 1 :])
    if not front_text.strip():
        return {}, body
    if len(front_text) > MAX_FRONT_MATTER_CHARS:
        raise FrontMatterError(f"front matter exceeds {MAX_FRONT_MATTER_CHARS} characters")
    parsed = _parse_yaml_subset(front_text)
    if not isinstance(parsed, dict):
        raise FrontMatterError("front matter must be a mapping")
    return parsed, body


def _strip_inline_comment(value: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    depth = 0
    for index, char in enumerate(value):
        if escaped:
            escaped = False
            continue
        if in_double:
            if char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            if char == "'":
                if index + 1 < len(value) and value[index + 1] == "'":
                    escaped = True
                else:
                    in_single = False
            elif escaped:
                escaped = False
            continue
        if char == '"':
            in_double = True
        elif char == "'":
            in_single = True
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth = max(0, depth - 1)
        elif char == "#" and depth == 0 and (index == 0 or value[index - 1].isspace()):
            return value[:index].rstrip()
    return value.rstrip()


def _parse_yaml_subset(text: str) -> Any:
    raw_lines = text.splitlines()
    lines: list[tuple[int, str, int]] = []
    for line_no, raw in enumerate(raw_lines, 1):
        if "\t" in raw[: len(raw) - len(raw.lstrip(" \t"))]:
            raise FrontMatterError(f"line {line_no}: tabs are not allowed for indentation")
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        content = _strip_inline_comment(raw)
        if not content.strip():
            continue
        indent = len(content) - len(content.lstrip(" "))
        lines.append((indent, content.lstrip(" "), line_no))
    if not lines:
        return {}
    value, next_index = _parse_block(lines, 0, lines[0][0])
    if next_index != len(lines):
        raise FrontMatterError(f"line {lines[next_index][2]}: unexpected indentation")
    return value


def _parse_block(lines: Sequence[tuple[int, str, int]], index: int, indent: int) -> tuple[Any, int]:
    if lines[index][0] != indent:
        raise FrontMatterError(f"line {lines[index][2]}: unexpected indentation")
    if lines[index][1].startswith("-") and (
        len(lines[index][1]) == 1 or lines[index][1][1].isspace()
    ):
        return _parse_sequence(lines, index, indent)
    return _parse_mapping(lines, index, indent)


def _parse_mapping(lines: Sequence[tuple[int, str, int]], index: int, indent: int) -> tuple[dict[str, Any], int]:
    result: dict[str, Any] = {}
    while index < len(lines):
        line_indent, content, line_no = lines[index]
        if line_indent < indent:
            break
        if line_indent > indent:
            raise FrontMatterError(f"line {line_no}: unexpected indentation")
        if content.startswith("-") and (len(content) == 1 or content[1].isspace()):
            raise FrontMatterError(f"line {line_no}: sequence item inside mapping")
        key, rest = _split_key_value(content, line_no)
        if key in result:
            raise FrontMatterError(f"line {line_no}: duplicate key {key!r}")
        if rest == "":
            if index + 1 < len(lines) and lines[index + 1][0] > indent:
                value, index = _parse_block(lines, index + 1, lines[index + 1][0])
            else:
                value = None
                index += 1
        elif rest in ("|", "|-", "|+", ">", ">-", ">+"):
            value, index = _parse_block_scalar(lines, index + 1, indent, rest)
        else:
            value = _parse_value(rest, line_no)
            index += 1
        result[key] = value
    return result, index


def _parse_sequence(lines: Sequence[tuple[int, str, int]], index: int, indent: int) -> tuple[list[Any], int]:
    result: list[Any] = []
    while index < len(lines):
        line_indent, content, line_no = lines[index]
        if line_indent < indent:
            break
        if line_indent > indent:
            raise FrontMatterError(f"line {line_no}: unexpected indentation")
        if not (content.startswith("-") and (len(content) == 1 or content[1].isspace())):
            break
        rest = content[1:].lstrip(" ")
        index += 1
        if rest == "":
            if index < len(lines) and lines[index][0] > indent:
                value, index = _parse_block(lines, index, lines[index][0])
            else:
                value = None
        elif rest in ("|", "|-", "|+", ">", ">-", ">+"):
            value, index = _parse_block_scalar(lines, index, indent, rest)
        else:
            value = _parse_value(rest, line_no)
        result.append(value)
    return result, index


def _split_key_value(content: str, line_no: int) -> tuple[str, str]:
    in_single = False
    in_double = False
    escaped = False
    for index, char in enumerate(content):
        if escaped:
            escaped = False
            continue
        if in_double:
            if char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            if char == "'":
                in_single = False
            continue
        if char == '"':
            in_double = True
        elif char == "'":
            in_single = True
        elif char == ":":
            key_text = content[:index].strip()
            if not key_text:
                raise FrontMatterError(f"line {line_no}: empty mapping key")
            key = _parse_key(key_text, line_no)
            rest = content[index + 1 :].strip()
            return key, rest
    raise FrontMatterError(f"line {line_no}: expected 'key: value'")


def _parse_key(key_text: str, line_no: int) -> str:
    if key_text[0] in ("'", '"'):
        value = _parse_value(key_text, line_no)
        if not isinstance(value, str) or not value:
            raise FrontMatterError(f"line {line_no}: invalid mapping key")
        return value
    if any(char.isspace() for char in key_text):
        raise FrontMatterError(f"line {line_no}: invalid mapping key {key_text!r}")
    return key_text


def _parse_block_scalar(
    lines: Sequence[tuple[int, str, int]], index: int, parent_indent: int, marker: str
) -> tuple[str, int]:
    style = marker[0]
    chomp = marker[1:] if len(marker) > 1 else ""
    collected: list[str] = []
    block_indent: int | None = None
    while index < len(lines):
        line_indent, content, _line_no = lines[index]
        if line_indent <= parent_indent:
            break
        if block_indent is None:
            block_indent = line_indent
        if line_indent < block_indent:
            break
        collected.append(" " * (line_indent - block_indent) + content)
        index += 1
    if style == ">":
        text = " ".join(collected)
    else:
        text = "\n".join(collected)
    if chomp != "-" and collected:
        text += "\n"
    if chomp == "+":
        text += "\n"
    return text, index


def _parse_value(text: str, line_no: int) -> Any:
    value = text.strip()
    if not value:
        return None
    if value.startswith("["):
        if not value.endswith("]"):
            raise FrontMatterError(f"line {line_no}: unterminated inline list")
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_parse_value(part, line_no) for part in _split_top_level(inner, ",", line_no)]
    if value.startswith("{"):
        if not value.endswith("}"):
            raise FrontMatterError(f"line {line_no}: unterminated inline map")
        inner = value[1:-1].strip()
        result: dict[str, Any] = {}
        if not inner:
            return result
        for part in _split_top_level(inner, ",", line_no):
            key, rest = _split_key_value(part, line_no)
            if key in result:
                raise FrontMatterError(f"line {line_no}: duplicate key {key!r}")
            result[key] = _parse_value(rest, line_no) if rest else None
        return result
    if value.startswith('"'):
        if not value.endswith('"') or len(value) == 1:
            raise FrontMatterError(f"line {line_no}: unterminated double-quoted string")
        try:
            parsed = json.loads(value)
        except ValueError as exc:
            raise FrontMatterError(f"line {line_no}: invalid double-quoted string") from exc
        if not isinstance(parsed, str):
            raise FrontMatterError(f"line {line_no}: invalid quoted string")
        return parsed
    if value.startswith("'"):
        if not value.endswith("'") or len(value) == 1:
            raise FrontMatterError(f"line {line_no}: unterminated single-quoted string")
        return value[1:-1].replace("''", "'")
    lowered = value.lower()
    if lowered in ("null", "~"):
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if _INT_RE.match(value):
        try:
            return int(value, 10)
        except ValueError as exc:
            raise FrontMatterError(f"line {line_no}: invalid integer") from exc
    if _FLOAT_RE.match(value):
        try:
            parsed_float = float(value)
        except ValueError as exc:
            raise FrontMatterError(f"line {line_no}: invalid number") from exc
        if not math.isfinite(parsed_float):
            raise FrontMatterError(f"line {line_no}: non-finite number")
        return parsed_float
    if value[0] in ("&", "*", "!"):
        raise FrontMatterError(f"line {line_no}: YAML tags, anchors and aliases are unsupported")
    return value


def _split_top_level(text: str, separator: str, line_no: int) -> list[str]:
    parts: list[str] = []
    start = 0
    depth = 0
    quote: str | None = None
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if quote:
            if quote == '"' and char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in ('"', "'"):
            quote = char
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
            if depth < 0:
                raise FrontMatterError(f"line {line_no}: unbalanced brackets")
        elif char == separator and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    if quote or depth != 0:
        raise FrontMatterError(f"line {line_no}: unbalanced quotes or brackets")
    parts.append(text[start:].strip())
    if any(part == "" for part in parts):
        raise FrontMatterError(f"line {line_no}: empty list or map item")
    return parts


def _strip_code(body: str) -> str:
    lines = body.splitlines(keepends=True)
    output: list[str] = []
    fence: str | None = None
    for line in lines:
        match = _FENCE_RE.match(line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = marker[0] * 3
                output.append("\n" if line.endswith("\n") else "")
                continue
            if line.lstrip(" ").startswith(fence):
                fence = None
                output.append("\n" if line.endswith("\n") else "")
                continue
        if fence is not None:
            output.append("\n" if line.endswith("\n") else "")
        else:
            output.append(line)
    return "".join(output)


def _strip_inline_code(text: str) -> str:
    return _INLINE_CODE_RE.sub(" ", text)


def _extract_title(front_matter: Mapping[str, Any], body: str, fallback_title: str) -> str:
    fm_title = front_matter.get("title")
    if isinstance(fm_title, str) and fm_title.strip():
        return fm_title.strip()
    for line in _strip_code(body).splitlines():
        match = _HEADING_RE.match(line)
        if match:
            # Plain string trimming: a regex for the closing hashes backtracks.
            heading = line[match.end() :].rstrip(" \t").rstrip("#").strip()
            if heading:
                return heading
            break
    return fallback_title


def extract_tags(body: str, front_matter: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    """Collect front matter tags and inline hashtags, preserving first-seen order."""

    tags: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        value = raw.strip()
        if value.startswith("#"):
            value = value[1:]
        # Then the Chinese comma, full stop, semicolon, colon, exclamation and question mark.
        value = value.strip().rstrip(".,;:!?\uff0c\u3002\uff1b\uff1a\uff01\uff1f")
        if not value or value in seen:
            return
        seen.add(value)
        tags.append(value)

    fm = front_matter or {}
    raw_tags = fm.get("tags", fm.get("tag"))
    if isinstance(raw_tags, str):
        for part in re.split(r"[\s,]+", raw_tags):
            if part:
                add(part)
    elif isinstance(raw_tags, Sequence) and not isinstance(raw_tags, (str, bytes)):
        for item in raw_tags:
            if isinstance(item, str):
                add(item)

    cleaned = _strip_inline_code(_strip_code(body))
    for line in cleaned.splitlines():
        if _HEADING_RE.match(line):
            continue
        for match in _TAG_RE.finditer(line):
            add(match.group(1))
    return tuple(tags)


def extract_links(body: str) -> tuple[MarkdownLink, ...]:
    """Extract inline Markdown links/images and wiki links from body text."""

    cleaned = _strip_inline_code(_strip_code(body))
    found: list[tuple[int, MarkdownLink]] = []
    for match in _INLINE_LINK_RE.finditer(cleaned):
        is_image, text, target = match.groups()
        found.append(
            (
                match.start(),
                MarkdownLink(kind="image" if is_image else "markdown", text=text, target=target),
            )
        )
    for match in _WIKILINK_RE.finditer(cleaned):
        target = match.group(1).strip()
        if not target:
            continue
        text = (match.group(2) or target).strip()
        found.append((match.start(), MarkdownLink(kind="wikilink", text=text, target=target)))
    found.sort(key=lambda item: (item[0], item[1].kind, item[1].target))
    return tuple(link for _pos, link in found)
