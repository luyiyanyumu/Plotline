"""Store the visual inspector's managed CSS as an asset of one Odoo source view."""
from __future__ import annotations

import ast
import base64
import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

from .frontend_design import DesignError
from .hashing import sha1_bytes

# Mirrors STYLE_FIELDS and safeCssValue in web/src/lib/frontendDesignRuntime.js.
_ENUMS = {
    "display": {"none", "contents", "block", "inline", "inline-block", "flow-root", "flex", "inline-flex", "grid",
                "inline-grid", "table", "inline-table", "table-row", "table-cell", "table-column", "table-row-group",
                "table-header-group", "table-footer-group", "list-item"},
    "text-align": {"start", "end", "left", "right", "center", "justify", "match-parent"},
    "flex-direction": {"row", "row-reverse", "column", "column-reverse"},
    "justify-content": {"normal", "stretch", "center", "start", "end", "flex-start", "flex-end",
                        "space-between", "space-around", "space-evenly", "safe center", "unsafe center"},
    "align-items": {"normal", "stretch", "center", "start", "end", "self-start", "self-end",
                    "flex-start", "flex-end", "baseline", "first baseline", "last baseline", "safe center", "unsafe center"},
}
_LENGTHS = {"font-size", "line-height", "width", "height", "padding", "margin", "gap", "border-radius"}
STYLE_PROPERTIES = frozenset(_ENUMS) | _LENGTHS | {
    "color", "background-color", "font-weight", "font-family", "translate", "border", "box-shadow", "opacity",
}
_FONT_NAME = r"""(?:[\w -]+|"[\w -]+"|'[\w -]+')"""
_DANGEROUS = re.compile(r"[{}<>;@\\\x00-\x1f\x7f]|/\*|\*/|!\s*important|(?:javascript|vbscript|data)\s*:", re.IGNORECASE)
_FUNCTION = re.compile(r"([\w-]+)\s*\(")
_SIZE = re.compile(r"(?:\d*\.)?\d+(?:(?:px|em|rem|vh|vw|vmin|vmax|ch|ex|cm|mm|in|pt|pc)\b|%)")


def _safe_value(prop: str, value: str) -> bool:
    if not value or len(value) > 256 or _DANGEROUS.search(value):
        return False
    if any(fn not in {"rgb", "rgba", "hsl", "hsla", "calc", "clamp", "min", "max"}
           for fn in _FUNCTION.findall(value.lower())):
        return False
    depth = 0
    for char in value:
        depth += (char == "(") - (char == ")")
        if not 0 <= depth <= 8:
            return False
    if depth:
        return False
    if prop == "translate":
        parts = value.split()
        return value == "none" or (1 <= len(parts) <= 2 and all(
            re.fullmatch(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)px", axis, re.ASCII) and abs(float(axis[:-2])) <= 1_000_000
            for axis in parts))
    if value in {"inherit", "initial", "unset", "revert", "revert-layer"}:
        return True
    if prop in _ENUMS:
        return value in _ENUMS[prop]
    if prop in {"color", "background-color"}:
        return bool(re.fullmatch(r"#[0-9a-f]{3,4}|#[0-9a-f]{6}|#[0-9a-f]{8}|[a-z]+|(?:rgba?|hsla?)\([0-9.,%+ /a-z-]+\)", value, re.ASCII | re.IGNORECASE))
    if prop == "opacity":
        return bool(re.fullmatch(r"0(?:\.\d+)?|\.\d+|1(?:\.0+)?", value, re.ASCII))
    if prop == "font-weight":
        return value in {"normal", "bold", "bolder", "lighter"} or (
            bool(re.fullmatch(r"[1-9]\d{0,3}", value, re.ASCII)) and int(value) <= 1000)
    if prop == "font-family":
        return bool(re.fullmatch(rf"{_FONT_NAME}(?:\s*,\s*{_FONT_NAME})*", value))
    if prop in {"border", "box-shadow"}:
        return bool(re.fullmatch(r"[a-zA-Z0-9\s#.,()%+-]+", value, re.ASCII))
    length = re.sub(r"\b(?:calc|clamp|min|max)\s*\(", "(", value)
    return bool(re.fullmatch(r"[0-9.\s()+*/,\-]+", _SIZE.sub("0", length), re.ASCII)
                or value in {"auto", "normal", "none", "min-content", "max-content", "fit-content"})


_HEADER = re.compile(r"/\* code-agent-frontend-design:v1 ([A-Za-z0-9+/=]+) \*/\n")
_CSS_LIMIT = 2 * 1024 * 1024
# Native visual selectors are generated from DOM identifiers and local source-field
# attributes. Only consumed tokens are admitted into the actual project stylesheet.
_IDENT = r"(?:[a-zA-Z_\u0080-\uffff-]|\\(?:[0-9a-fA-F]{1,6} ?|[^\w\s]))(?:[\w\u0080-\uffff-]|\\(?:[0-9a-fA-F]{1,6} ?|[^\w\s]))*"
_ATTR = r'\[(?:(?:name|data-name)="[A-Za-z_][A-Za-z0-9_.-]{0,127}"|for\^="[A-Za-z_][A-Za-z0-9_.-]{0,127}")\]'
_TOKEN = re.compile(rf"(?P<type>{_IDENT})|(?P<qual>[.#]{_IDENT}|{_ATTR}|:(?:nth-of-type\([1-9][0-9]{{0,5}}\)|hover|focus-visible|focus|active|disabled|checked))|(?P<join> *> *| +)")


def _selector(value) -> bool:
    if (not isinstance(value, str) or not 0 < len(value) <= 600
            or re.search(r"[{}<;@\x00-\x1f\x7f]|/\*|\*/", value)):
        return False
    if "[" in value and not re.match(r"\.(?:o_form_renderer|o_list_renderer)(?: |$)", value):
        return False
    first, offset = True, 0
    while offset < len(value):
        token = _TOKEN.match(value, offset)
        if not token or (token.lastgroup == "type" and not first) or (token.lastgroup == "join" and first):
            return False
        first = token.lastgroup == "join"
        offset = token.end()
    return not first


def _validate_css(css: str) -> bool:
    """Validate both the editor's reversible metadata and its visible CSS. Return whether it has rules."""
    invalid = "样式不是可编辑的设计器样式，请重新载入"
    match = _HEADER.match(css)
    if len(css) > 512 * 1024 or not match:
        raise DesignError(invalid)
    try:
        info = json.loads(base64.b64decode(match[1], validate=True).decode("utf-8"))
        if (not isinstance(info, dict) or list(info) != ["version", "rules"] or type(info["version"]) is not int
                or info["version"] != 1 or not isinstance(info["rules"], list) or len(info["rules"]) > 256):
            raise ValueError
        blocks = []
        for rule in info["rules"]:
            if not isinstance(rule, dict) or list(rule) != ["selector", "declarations"] or not _selector(rule["selector"]):
                raise ValueError
            declarations = rule["declarations"]
            if not isinstance(declarations, dict) or not declarations:
                raise ValueError
            lines = []
            for key, value in declarations.items():
                if key not in STYLE_PROPERTIES or not isinstance(value, str) or not _safe_value(key, value):
                    raise ValueError
                lines.append(f"  {key}: {value} !important;")
            blocks.append(rule["selector"] + " {\n" + "\n".join(lines) + "\n}")
        canonical_header = base64.b64encode(json.dumps(info, separators=(",", ":"), ensure_ascii=False).encode()).decode()
        if canonical_header != match[1] or css[match.end():] != "\n\n".join(blocks) + "\n":
            raise ValueError
    except (KeyError, UnicodeError, ValueError, TypeError, RecursionError) as exc:
        raise DesignError(invalid) from exc
    return bool(blocks)


def _target(root: Path, module: Path, view_id: str):
    record = view_id.rsplit("#", 1)[1]
    xml_id = record if "." in record else f"{module.name}.{record}"
    scope = "pl-view-" + hashlib.sha256(xml_id.encode()).hexdigest()[:16]
    file = module / "static" / "src" / "css" / (scope + ".css")
    info = {"scope": scope, "path": file.relative_to(root).as_posix(),
            "manifestPath": (module / "__manifest__.py").relative_to(root).as_posix(),
            "css": "", "sha1": "", "protected": False, "reason": ""}
    return file, info


def _snapshot(root: Path, file: Path, limit: int) -> bytes | None:
    from .source_layouts import _link, _read

    current = root
    try:
        for part in file.relative_to(root).parts:
            current /= part
            st = current.lstat()
            if _link(st) or (current != file and not stat.S_ISDIR(st.st_mode)):
                raise DesignError("项目样式路径包含链接或异常目录", 409)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
        raise DesignError("项目样式文件类型或大小不支持编辑", 409)
    if not st.st_size:
        return b""
    raw = _read(root, file, limit)
    if not raw:
        raise DesignError("项目文件无法读取，请重新载入", 409)
    return raw


def _wrap(css: str, scope: str, previous: bytes | None) -> bytes:
    value = (f"@scope (.{scope}) {{\n" + css + "}\n").encode()
    return value.replace(b"\n", b"\r\n") if previous and b"\r\n" in previous else value


def read_visual_style(root: Path, module: Path, view_id: str) -> dict:
    file, info = _target(root, module, view_id)
    try:
        raw = _snapshot(root, file, _CSS_LIMIT + 128)
        if raw is not None:
            info["sha1"] = sha1_bytes(raw)
            content = raw.decode("utf-8").replace("\r\n", "\n")
            prefix = f"@scope (.{info['scope']}) {{\n"
            if not content.startswith(prefix) or not content.endswith("}\n"):
                raise DesignError("视图样式文件含有设计器以外的内容，请检查该文件", 409)
            css = content[len(prefix):-2]
            _validate_css(css)
            info["css"] = css
    except (UnicodeError, DesignError, OSError) as exc:
        info.update(protected=True, reason=str(exc) if isinstance(exc, DesignError) else "无法读取视图样式文件")
    return info


def _manifest_with_asset(raw: bytes, asset: str) -> bytes:
    """Append inside the relevant literal, preserving comments, quoting, BOM and line endings."""
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    source = raw[len(bom):]
    invalid = "无法定位模块清单的静态资源列表，请检查 __manifest__.py"
    try:
        doc = ast.parse(source.decode("utf-8"))
        manifests = [entry.value for entry in doc.body if isinstance(entry, ast.Expr) and isinstance(entry.value, ast.Dict)]
        if len(manifests) != 1:
            raise ValueError
        manifest = manifests[0]

        def lookup(mapping, key):
            if not isinstance(mapping, ast.Dict):
                raise TypeError
            values = [v for k, v in zip(mapping.keys, mapping.values)
                      if isinstance(k, ast.Constant) and k.value == key]
            if len(values) > 1 or any(k is None for k in mapping.keys):
                raise ValueError
            return next(iter(values), None)

        bundle_name = "web.assets_backend"
        bundles = lookup(manifest, "assets")
        bundle = lookup(bundles, bundle_name) if bundles is not None else None
        quoted = repr(asset).encode()
        if bundle is not None:
            if not isinstance(bundle, (ast.List, ast.Tuple)):
                raise ValueError
            if any(isinstance(item, ast.Constant) and item.value == asset for item in bundle.elts):
                return raw
            container, addition = bundle, quoted
        elif bundles is not None:
            container, addition = bundles, b"'web.assets_backend': [" + quoted + b"]"
        else:
            container, addition = manifest, b"'assets': {'web.assets_backend': [" + quoted + b"]}"

        lines = source.splitlines(keepends=True)
        starts = [0]
        for line in lines:
            starts.append(starts[-1] + len(line))
        close = starts[container.end_lineno - 1] + container.end_col_offset - 1
        if source[close:close + 1] not in (b"}", b"]", b")"):
            raise ValueError
        children = container.values if isinstance(container, ast.Dict) else container.elts
        last = children[-1] if children else None
        previous = starts[last.end_lineno - 1] + last.end_col_offset if last else close
        tail = re.sub(rb"#[^\r\n]*", b"", source[previous:close]).strip()
        if tail not in (b"", b","):
            raise ValueError
        line_start = starts[container.end_lineno - 1]
        indent = source[line_start:close]
        if not indent.strip():
            eol = b"\r\n" if b"\r\n" in source else b"\n"
            item_indent = indent + b"    "
            first = (container.keys if isinstance(container, ast.Dict) else children)
            if first:
                existing_indent = lines[first[0].lineno - 1][:first[0].col_offset]
                if existing_indent and not existing_indent.strip():
                    item_indent = existing_indent
            position, inserted = line_start, item_indent + addition + b"," + eol
        else:
            position, inserted = close, (b" " if children else b"") + addition + b","
        modified = source[:position] + inserted + source[position:]
        if last and not tail:
            modified = modified[:previous] + b"," + modified[previous:]
        # Ensure insertion preserved the surrounding Python literal and made
        # precisely the intended registration before using it in the project.
        after = ast.parse(modified.decode("utf-8"))
        saved = next(node.value for node in after.body if isinstance(node, ast.Expr) and isinstance(node.value, ast.Dict))
        entries = lookup(lookup(saved, "assets"), bundle_name)
        if not isinstance(entries, (ast.Tuple, ast.List)) or not any(
                isinstance(item, ast.Constant) and item.value == asset for item in entries.elts):
            raise ValueError
        return bom + modified
    except (ValueError, TypeError, UnicodeError, SyntaxError, RecursionError, AttributeError) as exc:
        raise DesignError(invalid, 409) from exc


def _add_scope(layout, scope: str) -> bytes:
    from .source_layouts import _ATTRIBUTE

    if scope in layout.arch.get("class", "").split():
        return layout.raw
    span = layout.spans[layout.arch]
    opening = layout.raw[span.start:span.opening_end]
    for match in _ATTRIBUTE.finditer(opening):
        if match.group(1) == b"class":
            group = 2 if match.group(2) is not None else 3
            position = span.start + match.end(group)
            insertion = (b" " if match[group] else b"") + scope.encode()
            break
    else:
        end = len(opening) - (2 if opening.endswith(b"/>") else 1)
        position = span.start + len(opening[:end].rstrip())
        insertion = b' class="' + scope.encode() + b'"'
    return layout.raw[:position] + insertion + layout.raw[position:]


def _stage(file: Path, value: bytes, mode=None) -> Path:
    fd, name = tempfile.mkstemp(prefix=".plotline-", suffix=".tmp", dir=file.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        return tmp
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _commit(root: Path, changes: dict[Path, tuple[bytes | None, bytes]], new_asset_mode: int) -> None:
    """Stage all edits first. If a later replacement fails, restore only files still matching our write."""
    changed = {f: (before, after) for f, (before, after) in changes.items() if before != after}
    temps, backups, dirs, written = {}, {}, [], []
    stale = "项目文件已发生变化，请重新载入后保存样式"
    try:
        for file, (before, after) in changed.items():
            if _snapshot(root, file, _CSS_LIMIT + 128) != before:
                raise DesignError(stale, 409)
            mode = file.stat().st_mode if before is not None else None
            if mode is not None and (not stat.S_IMODE(mode) & 0o222 or not os.access(file, os.W_OK)):
                raise DesignError("视图、清单或样式文件为只读", 403)
            for folder in reversed(file.parents):
                if folder.is_relative_to(root) and not folder.exists():
                    folder.mkdir()
                    dirs.append(folder)
            temps[file] = _stage(file, after, mode if mode is not None else new_asset_mode)
            if before is not None:
                backups[file] = _stage(file, before, mode)
        for file, (before, after) in changes.items():
            if _snapshot(root, file, _CSS_LIMIT + 128) != before:
                raise DesignError(stale, 409)
        for file, (before, after) in changed.items():
            if _snapshot(root, file, _CSS_LIMIT + 128) != before:
                raise DesignError(stale, 409)
            if before is None:
                # Publish a new asset without replacing a concurrently created file.
                if os.name == "nt":
                    os.rename(temps[file], file)
                else:
                    os.link(temps[file], file)
            else:
                os.replace(temps[file], file)
            written.append(file)
    except BaseException:
        for file in reversed(written):
            if _snapshot(root, file, _CSS_LIMIT + 128) == changed[file][1]:
                if file in backups:
                    os.replace(backups[file], file)
                else:
                    file.unlink()
        raise
    finally:
        for tmp in (*temps.values(), *backups.values()):
            tmp.unlink(missing_ok=True)
        for directory in reversed(dirs):
            try:
                directory.rmdir()
            except OSError:
                pass


def save_visual_style(project: dict, path: str, view_id: str, revision: str, css: str,
                      expected_sha1: str, intel=None) -> dict:
    from .source_layouts import (
        _WRITE_LOCKS,
        _XML_SIZE,
        _EditableLayout,
        _layout_file,
        _read,
    )

    has_rules = _validate_css(css)
    root, file, module = _layout_file(project, path, view_id)
    manifest = module / "__manifest__.py"
    with _WRITE_LOCKS[hash(module) % len(_WRITE_LOCKS)]:
        xml = _read(root, file, _XML_SIZE)
        if not xml or sha1_bytes(xml) != revision:
            raise DesignError("视图已发生变化，请重新载入后保存样式", 409)
        layout = _EditableLayout(xml, root, module, view_id)
        asset, info = _target(root, module, view_id)
        before = _snapshot(root, asset, _CSS_LIMIT + 128)
        current = read_visual_style(root, module, view_id)
        if current["protected"]:
            raise DesignError(current["reason"], 409)
        if expected_sha1 != (sha1_bytes(before) if before is not None else "") or expected_sha1 != current["sha1"]:
            raise DesignError("视图样式已发生变化，请重新载入后保存", 409)
        if not has_rules and before is None:
            return {**layout.export(root, module, view_id), "changed_paths": []}
        original_manifest = _read(root, manifest, 96 * 1024)
        registered = _manifest_with_asset(original_manifest, asset.relative_to(module.parent).as_posix())
        updated = _add_scope(layout, info["scope"])
        if len(registered) > 96 * 1024 or len(updated) > _XML_SIZE:
            raise DesignError("模块清单或视图文件超出可编辑大小", 413)
        after_layout = _EditableLayout(updated, root, module, view_id) if updated != xml else layout
        result = after_layout.export(root, module, view_id)
        native_arch = result.get("native", {}).get("arch")
        if native_arch and info["scope"] not in ET.fromstring(native_arch).get("class", "").split():
            raise DesignError("项目继承视图覆盖了该视图的样式类，请检查根节点的 class", 409)
        saved_asset = _wrap(css, info["scope"], before)
        changes = {asset: (before, saved_asset), file: (xml, updated),
                   manifest: (original_manifest, registered)}
        _commit(root, changes, stat.S_IMODE(manifest.stat().st_mode) & 0o666)
        result["visualStyle"] = {**info, "css": css, "sha1": sha1_bytes(saved_asset)}
        result["changed_paths"] = [f.relative_to(root).as_posix() for f, (old, new) in changes.items() if old != new]
        if intel is not None and result["changed_paths"]:
            try:
                for f, (old, new) in changes.items():
                    if old != new:
                        intel.record_patch(workspace=root, rel=f.relative_to(root).as_posix(), session_id="",
                                           tool="frontend_design_save", before=(old or b"").decode("utf-8"),
                                           after=new.decode("utf-8"), note="用户保存业务视图样式")
                intel.request_refresh(project)
            except Exception:  # noqa: BLE001 -- the project files already committed.
                result["warning"] = "样式已保存，工作区改动记录暂时无法刷新。"
        return result


