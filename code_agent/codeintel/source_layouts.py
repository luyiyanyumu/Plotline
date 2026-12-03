"""Discover and edit source-defined form and list layouts in an owned project."""
from __future__ import annotations

import ast
import os
import re
import stat
import tempfile
import threading
from collections import deque
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.parsers import expat
from xml.sax.saxutils import escape

from code_agent.codeintel.frontend_design import DesignError
from code_agent.codeintel.hashing import sha1_bytes
from code_agent.codeintel.paths import IGNORE_DIRS

_SKIP = IGNORE_DIRS | {"docs", "documentation", "examples", "demo", "fixtures", "tests", "test",
                      "runtime", "uploads", "output", "backup", "backups", "secrets", "credentials", "data"}
_XML_SIZE = 512 * 1024
_SOURCE_BYTES = 24 * 1024 * 1024
_TECH_NAME = re.compile(r"[\w.-]{1,180}\Z")
_reserved = getattr(os.path, "isreserved", lambda p: os.name == "nt" and Path(p).is_reserved())


def _relative(raw: str) -> Path | None:
    raw = raw.replace("\\", "/")
    if (not raw or len(raw) > 2048 or any(ord(c) < 32 for c in raw)
            or any(not p or p.startswith(".") or ":" in p or p.rstrip(" .") != p or _reserved(p)
                   for p in raw.split("/"))):
        return None
    return Path(raw)


def _link(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _read(root: Path, file: Path, limit: int) -> bytes:
    """Only regular files under the project, with no link or junction on the way."""
    try:
        relative = file.relative_to(root)
        current = root
        for part in relative.parts:
            current /= part
            before = current.lstat()
            if _link(before):
                return b""
        if not relative.parts or not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
            return b""
        fd = os.open(file, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as stream:
            actual = os.fstat(stream.fileno())
            if not stat.S_ISREG(actual.st_mode) or not os.path.samestat(before, actual):
                return b""
            data = stream.read(limit + 1)
            return data if len(data) <= limit else b""
    except (OSError, ValueError):
        return b""


def _children(directory: Path, *, folders: bool) -> list[Path]:
    found = []
    try:
        with os.scandir(directory) as entries:
            for entry in islice(entries, 1024):
                if entry.name.startswith(".") or entry.name.lower() in _SKIP:
                    continue
                if folders and not entry.is_dir(follow_symlinks=False):
                    continue
                if not folders and (not entry.name.endswith(".py") or not entry.is_file(follow_symlinks=False)):
                    continue
                if not _link(entry.stat(follow_symlinks=False)):
                    found.append(Path(entry.path))
    except OSError:
        pass
    return sorted(found)


def _manifest(root: Path, module: Path) -> tuple[bool, list[Path]] | None:
    raw = _read(root, module / "__manifest__.py", 96 * 1024)
    if not raw:
        return None
    try:
        tree = ast.parse(raw.decode("utf-8-sig"))
    except (SyntaxError, UnicodeError, RecursionError, ValueError):
        return None
    for expr in tree.body:
        if isinstance(expr, ast.Expr) and isinstance(expr.value, ast.Dict):
            items = {key.value: val for key, val in zip(expr.value.keys, expr.value.values)
                     if isinstance(key, ast.Constant) and isinstance(key.value, str)}
            if getattr(items.get("installable"), "value", True) is False:
                return None
            files = []
            entries = items.get("data")
            if isinstance(entries, (ast.List, ast.Tuple)):
                for item in entries.elts:
                    if isinstance(item, ast.Constant) and isinstance(item.value, str):
                        rel = _relative(item.value)
                        if rel and rel.parts[0] == "views" and rel.suffix.lower() == ".xml":
                            files.append(module / rel)
            return getattr(items.get("application"), "value", False) is True, list(dict.fromkeys(files))[:128]
    return None


def _modules(root: Path, active: Path | None):
    queue = deque([(root, 0)])
    for _ in range(768):
        if not queue:
            break
        directory, depth = queue.popleft()
        manifest = _manifest(root, directory)
        if manifest is not None:
            yield directory, *manifest
        elif depth < 4:
            children = _children(directory, folders=True)
            children.sort(key=lambda p: (not (active and active.is_relative_to(p)),
                                         "addons" not in p.name.lower(), p.name.lower()))
            queue.extend((child, depth + 1) for child in children)


def _document(raw: bytes):
    if not raw:
        return
    try:
        text = raw.decode("utf-8-sig")
        if "\x00" in text or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.IGNORECASE):
            return
        doc = ET.fromstring(text)
    except (UnicodeError, ET.ParseError):
        return
    return doc if doc.tag in {"odoo", "openerp"} else None


def _records(doc):
    if doc is None:
        return
    for node in doc:
        if node.tag == "data":
            yield from node
        else:
            yield node


def _view(record: ET.Element):
    if record.tag != "record" or record.get("model") != "ir.ui.view" or not _TECH_NAME.fullmatch(record.get("id", "")):
        return None
    if record.find("field[@name='inherit_id']") is not None:
        return None
    arch = record.find("field[@name='arch']")
    if arch is None or len(arch) != 1 or arch[0].tag not in {"form", "list", "tree"}:
        return None
    return arch[0]


def _label(value: str | None) -> str:
    return " ".join((value or "").split())[:180]


def _title(arch: ET.Element, record: ET.Element) -> str:
    return _label(arch.get("string") or record.findtext("field[@name='name']") or record.get("id"))


def _project_root(project: dict) -> Path:
    path = Path(project["root_path"])
    if not path.is_dir() or _link(path.lstat()):
        raise DesignError("项目目录已移动或不可用，请重新打开项目", 409)
    return path.resolve()


def discover_layouts(project: dict, active_path: str = "") -> dict:
    root = _project_root(project)
    relative = _relative(active_path)
    active = root / relative if relative else None
    candidates = []
    remaining = _SOURCE_BYTES
    files_read = 0
    modules = sorted(_modules(root, active), key=lambda m: (not (active and active.is_relative_to(m[0])), not m[1], m[0]))
    for module, application, files in modules:
        menu_actions, actions, views = set(), {}, []
        for path in sorted(files, key=lambda p: p != active):
            if remaining <= 0 or files_read >= 512:
                break
            files_read += 1
            raw = _read(root, path, min(_XML_SIZE, remaining))
            remaining -= len(raw)
            rel = path.relative_to(root).as_posix()
            for record in _records(_document(raw)):
                if record.tag == "menuitem" and record.get("action"):
                    menu_actions.add(record.get("action").split(".")[-1])
                if record.tag == "record" and record.get("model") == "ir.actions.act_window":
                    actions[record.get("id", "").split(".")[-1]] = record.findtext("field[@name='res_model']", "")
                arch = _view(record)
                if arch is None:
                    continue
                view = {"id": rel + "#" + record.attrib["id"], "module": module.name, "path": rel,
                        "kind": "form" if arch.tag == "form" else "list", "title": _title(arch, record)}
                readonly = arch.get("edit", "").lower() in {"false", "0"} and arch.get("create", "").lower() in {"false", "0"}
                views.append((record.findtext("field[@name='model']", ""), bool(_label(arch.get("string"))), readonly, view))
                if len(views) >= 512:
                    break
            if len(views) >= 512:
                break
        menu_models = {actions[key] for key in menu_actions if actions.get(key)}
        for model, titled, readonly, view in views:
            priority = (root / view["path"] != active, not (active and active.is_relative_to(module)),
                        not application, model not in menu_models, not titled, view["kind"] != "form", readonly, view["id"])
            candidates.append((priority, view))
        if remaining <= 0 or files_read >= 512 or len(candidates) >= 2048:
            break
    found = [view for _, view in sorted(candidates, key=lambda v: v[0])[:512]]
    return {"views": found, "default_id": found[0]["id"] if found else ""}


def _model_labels(root: Path, module: Path, model: str) -> dict[str, str]:
    if not model or not _TECH_NAME.fullmatch(model):
        return {}
    models = module / "models"
    if not models.is_dir() or _link(models.lstat()):
        return {}
    labels = {}
    remaining = 5 * 1024 * 1024
    for file in _children(models, folders=False)[:96]:
        raw = _read(root, file, min(remaining, _XML_SIZE))
        remaining -= len(raw)
        if model.encode() not in raw:
            continue
        try:
            tree = ast.parse(raw.decode("utf-8-sig"))
        except (SyntaxError, UnicodeError, ValueError, RecursionError):
            continue
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            assignments = {node.targets[0].id: node.value for node in cls.body if isinstance(node, ast.Assign)
                           and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)}
            declared = assignments.get("_name", assignments.get("_inherit"))
            if not isinstance(declared, ast.Constant) or declared.value != model:
                continue
            for key, call in assignments.items():
                if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute)
                        or not isinstance(call.func.value, ast.Name) or call.func.value.id != "fields"):
                    continue
                value = next((kw.value for kw in call.keywords if kw.arg == "string"), None)
                index = {"Many2one": 1, "One2many": 2, "Many2many": 4, "Selection": 1, "Reference": 1}.get(call.func.attr, 0)
                if value is None and len(call.args) > index:
                    value = call.args[index]
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    labels[key] = _label(value.value)
    return labels


def _layout(arch: ET.Element, labels: dict[str, str], displayed: dict) -> list[dict]:
    budget = 512
    def visible(el, **node):
        if el is not arch and el.tag in {"field", "button", "group", "page", "separator"}:
            displayed[el] = node
        return [node]

    def render(el: ET.Element, scope: dict, depth: int) -> list[dict]:
        nonlocal budget
        if depth > 24 or budget <= 0:
            return []
        budget -= 1
        if (any(el.get(k, "").strip().lower() in {"1", "true"} for k in ("invisible", "column_invisible", "password"))
                or el.get("optional") == "hide"):
            return []
        tag = el.tag
        name = el.get("name", "")
        label = _label(el.get("string"))
        if tag == "field":
            if not _TECH_NAME.fullmatch(name):
                return []
            field_label = label or scope.get(name) or name
            for child in el:
                if child.tag in {"tree", "list", "form"}:
                    children = [item for node in child for item in render(node, {}, depth + 1)]
                    return visible(el, type="group" if child.tag == "form" else "list", label=field_label, children=children)
            return visible(el, type="field", label=field_label)
        if tag == "button":
            action = label or _label(el.get("title"))
            return visible(el, type="action", label=action) if action else []
        if tag in {"separator", "h1", "h2", "h3"}:
            text = label or _label(el.text)
            if text:
                return visible(el, type="heading", label=text)
        wrappers = {"form", "sheet", "header", "footer", "div", "span", "h1", "h2", "h3", "table", "tr", "td", "tbody"}
        types = {"group": "group", "notebook": "tabs", "page": "tab", "tree": "list", "list": "list"}
        if tag not in wrappers and tag not in types:
            return []
        children = [item for child in el for item in render(child, scope, depth + 1)]
        if tag in types and children:
            return visible(el, type=types[tag], label=label, children=children)
        return children
    return render(arch, labels, 0)


def _layout_file(project: dict, path: str, view_id: str):
    root = _project_root(project)
    rel = _relative(path)
    prefix = rel.as_posix() + "#" if rel else ""
    if (not rel or rel.suffix != ".xml" or len(rel.parts) > 12 or not view_id.startswith(prefix)
            or not _TECH_NAME.fullmatch(view_id[len(prefix):])):
        raise DesignError("请选择项目已声明的业务视图", 404)
    file = root / rel
    module = next((p.parent for p in file.parents if p != root and p.is_relative_to(root) and p.name == "views"), None)
    module_parts = module.relative_to(root).parts if module else ()
    manifest = (_manifest(root, module) if module and len(module_parts) <= 4
                and not any(part.lower() in _SKIP for part in module_parts) else None)
    if not manifest or file not in manifest[1]:
        raise DesignError("项目未声明此业务视图", 404)
    return root, file, module


_OPEN_TAG = re.compile(rb"""<(?:[^<>"']|"[^"]*"|'[^']*')*>""")
_ATTRIBUTE = re.compile(rb"""\s+([^\s=/>]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


@dataclass
class _Span:
    start: int
    opening_end: int
    end: int = 0


def _source_spans(raw: bytes, document: ET.Element) -> dict[ET.Element, _Span]:
    # ElementTree supplies the accepted structure; Expat locates its exact
    # source bytes, including the BOM, quoting, mixed newlines and comments.
    parser = expat.ParserCreate("UTF-8")
    spans, stack = [], []

    def start(_tag, _attrs):
        offset = parser.CurrentByteIndex
        head = _OPEN_TAG.match(raw, offset)
        if not head:
            raise DesignError("无法定位视图源码")
        span = _Span(offset, head.end())
        stack.append(span)
        spans.append(span)

    def end(_tag):
        span = stack.pop()
        offset = parser.CurrentByteIndex
        span.end = span.opening_end if raw[span.opening_end - 2:span.opening_end] == b"/>" else raw.index(b">", offset) + 1

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(raw, True)
    return dict(zip(document.iter(), spans, strict=True))


class _EditableLayout:
    def __init__(self, raw, root, module, view_id):
        doc = _document(raw)
        xml_id = view_id.rsplit("#", 1)[1]
        matches = [record for record in _records(doc) if record.get("id") == xml_id and _view(record) is not None]
        if len(matches) != 1:
            raise DesignError("业务视图已变更，请重新选择", 404)
        record = matches[0]
        self.model = record.findtext("field[@name='model']", "")
        self.arch = _view(record)
        self.raw = raw
        self.spans = _source_spans(raw, doc)
        self.displayed = {}
        labels = _model_labels(root, module, self.model)
        nodes = _layout(self.arch, labels, self.displayed)
        self.result = {"nodes": nodes, "revision": sha1_bytes(raw)}
        self.by_id = {}
        self.groups = {}
        self.parents = {}
        for el, node in self.displayed.items():
            node_id = f"n{self.spans[el].start}"
            node["nodeId"] = node_id
            self.by_id[node_id] = el
        for parent in self.arch.iter():
            previous = None
            for el in parent:
                self.parents[el] = parent
                # Non-layout XML, comments, mixed text, and different XML
                # parents/kinds are ordering boundaries, even if flattened
                # into what looks like a single row in the visual designer.
                if (el in self.displayed and previous in self.displayed and el.tag == previous.tag
                        and not raw[self.spans[previous].end:self.spans[el].start].strip()):
                    group = self.displayed[previous].get("moveGroup")
                    if not group:
                        group = self.displayed[previous]["nodeId"]
                        self.displayed[previous]["moveGroup"] = group
                        self.groups[group] = [previous]
                    self.displayed[el]["moveGroup"] = group
                    self.groups[group].append(el)
                previous = el

    def export(self, root, module, view_id):
        from .source_layout_styles import read_visual_style

        style = read_visual_style(root, module, view_id)
        result = {**self.result, "visualStyle": style}
        if _TECH_NAME.fullmatch(self.model):
            from .native_odoo_view import native_view
            native = native_view(root, module, view_id.rsplit("#", 1)[1], self.model, self.arch,
                                 {el: key for key, el in self.by_id.items()})
            for node_id, ref in native["sourceMap"].items():
                if "label" in ref:
                    self.displayed[self.by_id[node_id]]["label"] = ref["label"]
            result["native"] = native
        return result

    def apply(self, edits):
        orders = {group: members.copy() for group, members in self.groups.items()}
        renamed = {}
        for edit in edits:
            el = self.by_id.get(edit["node_id"])
            if el is None:
                raise DesignError("所选元素已变更或不支持编辑")
            if "label" in edit:
                label = edit["label"]
                if (not isinstance(label, str) or not label.strip() or len(label) > 180 or
                        re.search(r"[\x00-\x1f\x7f\ud800-\udfff\ufffe\uffff]", label)):
                    raise DesignError("显示名称需为 1 至 180 个可见字符")
                renamed[el] = label.strip()
            elif edit.get("move") in {"up", "down"}:
                members = orders.get(self.displayed[el].get("moveGroup"), [])
                if el not in members:
                    raise DesignError("此元素没有可交换的相邻元素")
                index = members.index(el)
                target = index + (1 if edit["move"] == "down" else -1)
                if target < 0 or target >= len(members):
                    raise DesignError("此元素已经位于分组边缘")
                members[index], members[target] = members[target], members[index]
            else:
                raise DesignError("未知的布局操作")

        substitutions = {}
        for group, order in orders.items():
            substitutions.update((old, new) for old, new in zip(self.groups[group], order) if old is not new)
        touched = set()
        for el in [*renamed, *substitutions]:
            while el is not None and el not in touched:
                touched.add(el)
                el = self.parents.get(el)

        def render(el):
            span = self.spans[el]
            if el not in touched:
                return self.raw[span.start:span.end]
            opening = self.raw[span.start:span.opening_end]
            if el in renamed:
                opening = _replace_label(opening, renamed[el])
            fragments = [opening]
            cursor = span.opening_end
            for child in el:
                slot = self.spans[child]
                fragments.extend((self.raw[cursor:slot.start], render(substitutions.get(child, child))))
                cursor = slot.end
            fragments.append(self.raw[cursor:span.end])
            return b"".join(fragments)

        arch = self.spans[self.arch]
        return self.raw[:arch.start] + render(self.arch) + self.raw[arch.end:]


def _replace_label(opening: bytes, label: str):
    for match in _ATTRIBUTE.finditer(opening):
        if match.group(1) == b"string":
            group = 2 if match.group(2) is not None else 3
            quote = {'"': "&quot;"} if group == 2 else {"'": "&apos;"}
            return opening[:match.start(group)] + escape(label, quote).encode() + opening[match.end(group):]
    position = len(opening) - (2 if opening.endswith(b"/>") else 1)
    value = escape(label, {'"': "&quot;"}).encode()
    position = len(opening[:position].rstrip())
    return opening[:position] + b' string="' + value + b'"' + opening[position:]


def read_layout(project: dict, path: str, view_id: str) -> dict:
    root, file, module = _layout_file(project, path, view_id)
    return _EditableLayout(_read(root, file, _XML_SIZE), root, module, view_id).export(root, module, view_id)


# Layout and visual saves share a module lock: the latter can update the XML
# root and register assets from distinct views in the same module manifest.
_WRITE_LOCKS = [threading.Lock() for _ in range(64)]


def save_layout(project: dict, path: str, view_id: str, revision: str, edits: list[dict], intel=None) -> dict:
    root, file, module = _layout_file(project, path, view_id)
    with _WRITE_LOCKS[hash(module) % len(_WRITE_LOCKS)]:
        raw = _read(root, file, _XML_SIZE)
        if not raw or sha1_bytes(raw) != revision:
            raise DesignError("视图文件已发生变化，请重新载入后再编辑", 409)
        layout = _EditableLayout(raw, root, module, view_id)
        updated = layout.apply(edits)
        if updated == raw:
            return layout.export(root, module, view_id)
        if len(updated) > _XML_SIZE:
            raise DesignError("视图文件超出可编辑大小", 413)
        after = _EditableLayout(updated, root, module, view_id).export(root, module, view_id)
        mode = file.lstat().st_mode
        if not stat.S_IMODE(mode) & 0o222 or not os.access(file, os.W_OK):
            raise DesignError("此视图文件为只读", 403)
        fd, name = tempfile.mkstemp(prefix=".layout-", suffix=".tmp", dir=file.parent)
        temp = Path(name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(updated)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temp, mode)
            _layout_file(project, path, view_id)
            if _read(root, file, _XML_SIZE) != raw:
                raise DesignError("视图文件已发生变化，请重新载入后再编辑", 409)
            os.replace(temp, file)
        finally:
            temp.unlink(missing_ok=True)
        if intel is not None:
            try:
                intel.record_patch(workspace=root, rel=path, session_id="", tool="frontend_design_save",
                                   before=raw.decode(), after=updated.decode(), note="用户保存业务视图布局")
                intel.request_refresh(project)
            except Exception:  # noqa: BLE001 -- the XML write already committed.
                after["warning"] = "布局已保存，工作区改动记录暂时无法刷新。"
        return after
