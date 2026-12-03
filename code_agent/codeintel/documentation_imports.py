"""Source positions to ask a language server about before the ordinary hover scan."""
from __future__ import annotations

import ast
import re

from code_agent.codeintel.java_documentation_imports import java_documentation_imports


_JAVASCRIPT = {"javascript", "javascriptreact", "typescript", "typescriptreact"}
_LINE_END = re.compile(r"\r\n|\r|\n")
_MODULE_TOKEN = re.compile(
    r"(?P<trivia>[\s\ufeff]+|//[^\r\n]*|/\*[\s\S]*?(?:\*/|\Z))"
    r"|(?P<string>\"(?:\\(?:\r\n|[\s\S])|[^\"\\\r\n])*\"|'(?:\\(?:\r\n|[\s\S])|[^'\\\r\n])*')"
    r"|(?P<raw>`[^`]*`)|(?P<name>[\w$\u200c\u200d\u0300-\u036f]+)|(?P<other>[\s\S])"
)


def _width(value: str) -> int:
    return len(value.encode("utf-16-le", errors="surrogatepass")) // 2


def _python_positions(text: str):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, UnicodeError):
        return
    aliases = sorted((alias.lineno, alias.col_offset) for node in ast.walk(tree)
                     if isinstance(node, (ast.Import, ast.ImportFrom))
                     for alias in node.names if alias.name != "*")
    lines = _LINE_END.split(text)
    line = column = byte_offset = 0
    for line_number, offset in aliases:
        if line != line_number:
            line, column, byte_offset = line_number, 0, 0
            encoded = lines[line - 1].encode("utf-8")
        column += _width(encoded[byte_offset:offset].decode("utf-8"))
        byte_offset = offset
        yield {"line": line - 1, "character": column}


def _header_tokens(text: str, start=0):
    for token in _MODULE_TOKEN.finditer(text, start):
        if token.lastgroup != "trivia":
            yield token


def _value(token) -> str:
    return token[0] if token is not None else ""


def _name(token) -> bool:
    return token is not None and token.lastgroup == "name" and not token[0][0].isdigit()


def _quoted(token) -> bool:
    return token is not None and token.lastgroup == "string"


def _after_statement(tokens, token, previous, text):
    if _value(token) == ";":
        return True, next(tokens, None)
    return token is None or bool(_LINE_END.search(text, previous.end(), token.start())), token


def _js_named_bindings(tokens, typescript):
    offsets = []
    member = next(tokens, None)
    while _name(member):
        token = next(tokens, None)
        if typescript and member[0] == "type" and _name(token) and token[0] != "as":
            member, token = token, next(tokens, None)
        offsets.append(member.start())
        if _value(token) == "as":
            alias = next(tokens, None)
            if not _name(alias):
                return [], None
            offsets.append(alias.start())
            token = next(tokens, None)
        if _value(token) != ",":
            member = token
            break
        member = next(tokens, None)
    if _value(member) == "}":
        return offsets, next(tokens, None)
    return [], None


def _js_import(tokens, token, typescript):
    if _quoted(token):
        return [], token
    offsets = []
    if _name(token):
        following = next(tokens, None)
        if typescript and token[0] == "type" and _value(following) not in {"from", ","}:
            token = following
            following = next(tokens, None) if _name(token) else None
        if _name(token):
            offsets.append(token.start())
            if _value(following) == ",":
                token = next(tokens, None)
                if _value(token) not in {"*", "{"}:
                    return [], None
            else:
                token = following
    if _value(token) == "*":
        marker, alias = next(tokens, None), next(tokens, None)
        if _value(marker) != "as" or not _name(alias):
            return [], None
        offsets.append(alias.start())
        token = next(tokens, None)
    elif _value(token) == "{":
        named, token = _js_named_bindings(tokens, typescript)
        offsets.extend(named)
    return (offsets, next(tokens, None)) if _value(token) == "from" else ([], None)


def _js_attributes_end(tokens):
    key = next(tokens, None)
    while _name(key) or _quoted(key):
        if _value(next(tokens, None)) != ":" or not _quoted(next(tokens, None)):
            return None
        key = next(tokens, None)
        if _value(key) != ",":
            break
        key = next(tokens, None)
    return key if _value(key) == "}" else None


def _js_offsets(text: str, typescript: bool):
    # A lexical header keeps false imports inside template literals, JSX and
    # regular expressions out. The regular hover scan still handles later code.
    first = 1 if text.startswith("\ufeff") else 0
    if text.startswith("#!", first):
        end = _LINE_END.search(text, first + 2)
        first = end.end() if end else len(text)
    tokens = _header_tokens(text, first)
    token = next(tokens, None)
    while _quoted(token):
        valid, token = _after_statement(tokens, next(tokens, None), token, text)
        if not valid:
            return
    while _value(token) == "import":
        offsets, source = _js_import(tokens, next(tokens, None), typescript)
        if not _quoted(source):
            return
        token = next(tokens, None)
        last = source
        if _value(token) in {"with", "assert"}:
            opening = next(tokens, None)
            if _value(opening) == "{":
                last = _js_attributes_end(tokens)
                if last is None:
                    return
                token = next(tokens, None)
        valid, token = _after_statement(tokens, token, last, text)
        if not valid:
            return
        if offsets:
            yield from offsets
        else:
            yield source.start() + 1


def _go_path(token) -> bool:
    return token is not None and (token.lastgroup == "raw" or _quoted(token) and token[0].startswith('"'))


def _go_offsets(text: str):
    tokens = _header_tokens(text)
    if _value(next(tokens, None)) != "package":
        return
    package = next(tokens, None)
    if not _name(package):
        return
    valid, token = _after_statement(tokens, next(tokens, None), package, text)
    while valid and _value(token) == "import":
        token = next(tokens, None)
        grouped = _value(token) == "("
        if grouped:
            token = next(tokens, None)
        offsets = []
        while token is not None:
            if _name(token) or token[0] == ".":
                token = next(tokens, None)
            if not _go_path(token):
                break
            offsets.append(token.start() + 1)
            source = token
            token = next(tokens, None)
            if not grouped or _value(token) == ")":
                break
            valid, token = _after_statement(tokens, token, source, text)
            if not valid:
                return
        if (grouped and _value(token) != ")") or (not grouped and not offsets):
            return
        if grouped:
            source, token = token, next(tokens, None)
        valid, token = _after_statement(tokens, token, source, text)
        if valid:
            yield from offsets


def _offset_positions(text: str, offsets):
    line = character = previous = 0
    for offset in offsets:
        gap = _LINE_END.split(text[previous:offset])
        if len(gap) > 1:
            line += len(gap) - 1
            character = 0
        character += _width(gap[-1])
        previous = offset
        yield {"line": line, "character": character}


def documentation_import_positions(language: str, text: str):
    """Yield UTF-16 hover candidates. The language server owns resolution and documentation."""
    if language == "java":
        yield from (entry.position for entry in java_documentation_imports(text))
    elif language == "python":
        yield from _python_positions(text)
    elif language in _JAVASCRIPT:
        yield from _offset_positions(text, _js_offsets(text, language.startswith("typescript")))
    elif language == "go":
        yield from _offset_positions(text, _go_offsets(text))
