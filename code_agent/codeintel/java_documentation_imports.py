"""Locate single-type Java imports without resolving the dependency graph."""
from __future__ import annotations

import re
from dataclasses import dataclass
from unicodedata import category


_LINE_END = re.compile(r"\r\n|\r|\n")
_UNICODE_ESCAPE = re.compile(r"\\u+[0-9a-fA-F]{4}")
_START = {"Lu", "Ll", "Lt", "Lm", "Lo", "Nl", "Sc", "Pc"}
_PART = _START | {"Nd", "Mc", "Mn", "Cf"}
_RESERVED = frozenset("""
    abstract assert boolean break byte case catch char class const continue default do double
    else enum extends final finally float for goto if implements import instanceof int interface
    long native new package private protected public return short static strictfp super switch
    synchronized this throw throws transient try void volatile while _ true false null
""".split())
_RESTRICTED_TYPE_NAMES = {"permits", "record", "sealed", "var", "yield"}


@dataclass(frozen=True)
class JavaDocumentationImport:
    name: str
    line: int
    character: int
    end_character: int

    @property
    def position(self) -> dict[str, int]:
        return {"line": self.line, "character": self.character}


@dataclass(frozen=True)
class _Token:
    value: str
    start: int
    end: int


def _ignorable(char: str) -> bool:
    return category(char) == "Cf" or char <= "\x08" or "\x0e" <= char <= "\x1b" or "\x7f" <= char <= "\x9f"


def _quoted_end(text: str, start: int) -> int | None:
    quote = '"""' if text.startswith('"""', start) else text[start]
    i = start + len(quote)
    while i < len(text):
        if text.startswith(quote, i):
            return i + len(quote)
        if len(quote) == 1 and text[i] in "\r\n":
            return None
        i += 2 if text[i] == "\\" else 1
    return None


def _tokens(text: str):
    i = 1 if text.startswith("\ufeff") else 0
    while i < len(text):
        start = i
        char = text[i]
        if char in " \t\f\r\n":
            i += 1
            continue
        if text.startswith("//", i):
            end = _LINE_END.search(text, i + 2)
            i = end.start() if end else len(text)
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                return
            i = end + 2
        elif char in {'"', "'"}:
            i = _quoted_end(text, i)
            if i is None or _UNICODE_ESCAPE.search(text, start, i):
                return
            yield _Token("<literal>", start, i)
            continue
        elif category(char) in _START:
            i += 1
            while i < len(text) and (category(text[i]) in _PART or _ignorable(text[i])):
                i += 1
            value = "".join(c for c in text[start:i] if not _ignorable(c))
            yield _Token(value, start, i)
            continue
        else:
            i += 1
            yield _Token(char, start, i)
            continue
        # Java expands escapes before lexing. A comment that may contain an
        # escaped terminator cannot safely be skipped by this header scanner.
        if _UNICODE_ESCAPE.search(text, start, i):
            return


def _value(token: _Token | None) -> str:
    return token.value if token else ""


def _identifier(token: _Token | None) -> bool:
    value = _value(token)
    return bool(value) and category(value[0]) in _START and value not in _RESERVED


def _qualified_name(tokens, token):
    parts = []
    while _identifier(token):
        parts.append(token)
        token = next(tokens, None)
        if _value(token) != ".":
            return parts, token, False
        token = next(tokens, None)
        if _value(token) == "*":
            return parts, next(tokens, None), True
    return [], None, False


def _single_type_imports(text: str):
    tokens = _tokens(text)
    token = next(tokens, None)
    annotated = _value(token) == "@"
    while _value(token) == "@":
        parts, token, wildcard = _qualified_name(tokens, next(tokens, None))
        if not parts or wildcard:
            return
        if _value(token) == "(":
            depth = 1
            for token in tokens:
                depth += (_value(token) == "(") - (_value(token) == ")")
                if not depth:
                    break
            else:
                return
            token = next(tokens, None)
    if _value(token) == "package":
        parts, token, wildcard = _qualified_name(tokens, next(tokens, None))
        if not parts or wildcard or _value(token) != ";":
            return
        token = next(tokens, None)
    elif annotated:
        return

    while _value(token) == "import":
        token = next(tokens, None)
        static = _value(token) == "static"
        if static:
            token = next(tokens, None)
        parts, token, wildcard = _qualified_name(tokens, token)
        # Java permits module imports as well as a package named "module".
        module = not static and not wildcard and [part.value for part in parts] == ["module"] and _identifier(token)
        if module:
            parts, token, wildcard = _qualified_name(tokens, token)
        if not parts or _value(token) != ";":
            return
        if not (static or wildcard or module) and len(parts) > 1 and parts[-1].value not in _RESTRICTED_TYPE_NAMES:
            yield ".".join(part.value for part in parts), parts[-1]
        token = next(tokens, None)


def _utf16_width(text: str) -> int:
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def _located_imports(text: str):
    line = character = offset = 0
    for name, token in _single_type_imports(text):
        gap = _LINE_END.split(text[offset:token.start])
        if len(gap) > 1:
            line += len(gap) - 1
            character = 0
        character += _utf16_width(gap[-1])
        end = character + _utf16_width(text[token.start:token.end])
        yield JavaDocumentationImport(name, line, character, end)
        character, offset = end, token.end


def java_documentation_imports(text: str) -> tuple[JavaDocumentationImport, ...]:
    return tuple(_located_imports(text))


def java_documentation_import_at(text: str, line: int, character: int) -> JavaDocumentationImport | None:
    for entry in _located_imports(text):
        if (entry.line, entry.character) > (line, character):
            break
        if entry.line == line and character < entry.end_character:
            return entry
    return None
