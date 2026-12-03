"""Prepare Odoo view architecture and synthetic model records without an ORM connection."""
from __future__ import annotations

import ast
import copy
import gzip
import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET

from .source_layouts import (
    _TECH_NAME,
    _XML_SIZE,
    _children,
    _document,
    _label,
    _link,
    _modules,
    _read,
    _records,
)

_BASIC_TYPES = {
    "Boolean": "boolean", "Integer": "integer", "Float": "float", "Monetary": "monetary",
    "Char": "char", "Text": "text", "Html": "html", "Date": "date", "Datetime": "datetime",
    "Selection": "selection", "Reference": "reference", "Binary": "binary", "Image": "binary",
    "Many2one": "many2one", "One2many": "one2many", "Many2many": "many2many", "Json": "json",
    "Many2oneReference": "many2one_reference", "Properties": "properties",
}
_LABEL_POSITION = {"many2one": 1, "one2many": 2, "many2many": 4, "selection": 1, "reference": 1}
_BUILTIN = {"id": {"type": "integer", "string": "ID"}, "display_name": {"type": "char", "string": "显示名称"}}
_AUDIT_FIELDS = {
    "create_date": {"type": "datetime", "string": "创建时间", "readonly": True},
    "write_date": {"type": "datetime", "string": "最后更新时间", "readonly": True},
    "create_uid": {"type": "many2one", "relation": "res.users", "string": "创建人", "readonly": True},
    "write_uid": {"type": "many2one", "relation": "res.users", "string": "最后更新人", "readonly": True},
}
_MODEL_LIMIT = 768
RUNTIME_VERSION = "19.0.20260908"


def _literal(expr, constants):
    if isinstance(expr, ast.Name):
        return constants.get(expr.id)
    if isinstance(expr, ast.Constant):
        return expr.value if isinstance(expr.value, (str, int, bool)) else None
    if isinstance(expr, (ast.List, ast.Tuple)) and len(expr.elts) <= 180:
        return [_literal(node, constants) for node in expr.elts]
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "_" and len(expr.args) == 1:
        return _literal(expr.args[0], constants)
    return None


def _assignments(body):
    for node in body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            yield node.targets[0].id, node.value


def _valid(name):
    return isinstance(name, str) and bool(_TECH_NAME.fullmatch(name))


def _choices(value):
    if not isinstance(value, list):
        return []
    return [[row[0], _label(row[1])] for row in value if isinstance(row, list) and len(row) == 2
            and isinstance(row[0], (int, str)) and isinstance(row[1], str)]


def _field(call, constants):
    if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute)
            or not isinstance(call.func.value, ast.Name) or call.func.value.id != "fields"):
        return {}
    typ = _BASIC_TYPES.get(call.func.attr)
    if not typ:
        return {}
    kwargs = {kw.arg: _literal(kw.value, constants) for kw in call.keywords}
    args = [_literal(arg, constants) for arg in call.args[:5]]
    def get(name, idx):
        return kwargs.get(name, args[idx] if len(args) > idx else None)
    result = {"type": typ}
    label = get("string", _LABEL_POSITION.get(typ, 0))
    if isinstance(label, str):
        result["string"] = _label(label)
    for k in ("readonly", "required"):
        if isinstance(kwargs.get(k), bool):
            result[k] = kwargs[k]
    if typ in {"many2one", "one2many", "many2many"}:
        relation = get("comodel_name", 0)
        if _valid(relation):
            result["relation"] = relation
    if typ == "one2many" and _valid(get("inverse_name", 1)):
        result["relation_field"] = get("inverse_name", 1)
    if typ in {"selection", "reference"}:
        choices = _choices(get("selection", 0))
        if choices:
            result["selection"] = choices
        extra = _choices(kwargs.get("selection_add"))
        if extra:
            result["selection_add"] = extra
    for key in ("related", "currency_field"):
        if _valid(kwargs.get(key)):
            result[key] = kwargs[key]
    return result


def parse_model_source(raw: bytes):
    """Read declarations only. User models, imports, defaults and expressions never run."""
    if b"fields." not in raw and b"_inherit" not in raw:
        return []
    try:
        tree = ast.parse(raw.decode("utf-8-sig"))
    except (SyntaxError, UnicodeError, ValueError, RecursionError):
        return []
    constants = {key: _literal(expr, {}) for key, expr in _assignments(tree.body)}
    models = []
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        values = dict(_assignments(cls.body))
        local = dict(constants)
        for name, expr in values.items():
            if name.isupper():
                local[name] = _literal(expr, local)
        inherited = _literal(values.get("_inherit"), local)
        parents = [inherited] if _valid(inherited) else ([m for m in inherited if _valid(m)] if isinstance(inherited, list) else [])
        name = _literal(values.get("_name"), local) or (parents[0] if parents else "")
        if not _valid(name):
            continue
        delegated = values.get("_inherits")
        if isinstance(delegated, ast.Dict):
            parents.extend(key.value for key in delegated.keys if isinstance(key, ast.Constant) and _valid(key.value))
        fields = {key: field for key, expr in values.items() if not key.startswith("_") and (field := _field(expr, local))}
        description = _literal(values.get("_description"), local)
        models.append((name, [m for m in parents if m != name], fields, _label(description) if isinstance(description, str) else ""))
    return models


@lru_cache(maxsize=512)
def _local_models(root, path, stat_key):
    return parse_model_source(_read(root, path, _XML_SIZE))


@lru_cache(maxsize=1)
def _core():
    data = Path(__file__).parent / "data" / "odoo19-fields.json.gz"
    if data.is_file():
        with gzip.open(data, "rt", encoding="utf-8") as file:
            return json.load(file)["addons"]
    return {}


def _manifest_value(raw, key):
    try:
        tree = ast.parse(raw.decode("utf-8-sig"))
        for expr in tree.body:
            if isinstance(expr, ast.Expr) and isinstance(expr.value, ast.Dict):
                for field, val in zip(expr.value.keys, expr.value.values):
                    if isinstance(field, ast.Constant) and field.value == key:
                        return _literal(val, {})
    except (SyntaxError, UnicodeError, ValueError, RecursionError):
        pass
    return None


def manifest_dependencies(raw):
    value = _manifest_value(raw, "depends")
    return [v for v in value if _valid(v)] if isinstance(value, list) else []


def _version(root, module):
    version = _manifest_value(_read(root, module / "__manifest__.py", 96 * 1024), "version")
    # Official addons frequently declare just "1.0". Only the conventional
    # 17.0.x/18.0.x/... release prefix is usable as a framework constraint.
    match = re.fullmatch(r"(1[0-9]|[2-9][0-9])\.0(?:\.\d+)*", version) if isinstance(version, str) else None
    return int(match[1]) if match else None


def _project_modules(root, module):
    from .odoo_project_styles import _literal as read_literal

    candidates = {}
    for entry in _modules(root, module):
        if entry[0] == module or entry[0].name not in candidates:
            candidates[entry[0].name] = entry
    enabled = read_literal(root / "scripts/simulation/entrypoint.py", root, "MODULES")
    selected = enabled.split(",") if isinstance(enabled, str) else []
    ordered, seen = [], set()
    def include(name):
        if name in seen or name not in candidates:
            return
        seen.add(name)
        entry = candidates[name]
        for dep in manifest_dependencies(_read(root, entry[0] / "__manifest__.py", 96 * 1024)):
            include(dep)
        ordered.append(entry)
    include(module.name)
    for addon in selected:
        include(addon.strip())
    return ordered


@lru_cache(maxsize=8)
def _core_models(dependencies):
    catalog = _core()
    seen, models = set(), {}
    def load(addon):
        if addon in seen or addon not in catalog:
            return
        seen.add(addon)
        source = catalog[addon]
        for dep in source["depends"]:
            load(dep)
        for name, data in source["models"].items():
            model = models.setdefault(name, {"fields": {}, "parents": []})
            model["parents"].extend(p for p in data.get("parents", []) if p not in model["parents"])
            _merge_fields(model["fields"], data.get("fields", {}))
            if data.get("string"):
                model["string"] = data["string"]
    for addon in dependencies:
        load(addon)
    return models


def _merge_fields(existing, additions):
    for name, src in additions.items():
        previous = existing.get(name, {})
        field = {**previous, **src}
        extra = dict(previous.get("selection_add", []))
        extra.update(src.get("selection_add", []))
        if extra:
            if "selection" in field:
                choices = dict(field["selection"])
                choices.update(extra)
                field["selection"] = list(map(list, choices.items()))
                field.pop("selection_add", None)
            else:
                field["selection_add"] = list(map(list, extra.items()))
        existing[name] = field


class _Models:
    def __init__(self, root, addons):
        self.models = {}
        deps = ["base", "web"]
        for module, _, _ in addons:
            deps.extend(manifest_dependencies(_read(root, module / "__manifest__.py", 96 * 1024)))
            deps.append(module.name)
        self.standard = _core_models(tuple(dict.fromkeys(deps)))
        remaining = 24 * 1024 * 1024
        scanned = 0
        for module, _, _views in addons:
            for directory in (module / "models", module / "wizard"):
                if not directory.is_dir() or _link(directory.lstat()):
                    continue
                for path in _children(directory, folders=False):
                    try:
                        meta = path.lstat()
                        if _link(meta) or meta.st_size > _XML_SIZE:
                            continue
                        remaining -= meta.st_size
                        scanned += 1
                        if remaining < 0 or scanned > _MODEL_LIMIT:
                            return
                        chunks = _local_models(root, path, (meta.st_mtime_ns, meta.st_ctime_ns, meta.st_size))
                    except OSError:
                        continue
                    for name, parents, fields, description in chunks:
                        model = self.models.setdefault(name, {"parents": [], "fields": {}, "string": ""})
                        model["parents"].extend(p for p in parents if p not in model["parents"])
                        _merge_fields(model["fields"], fields)
                        if description:
                            model["string"] = description

    def description(self, model):
        return self.models.get(model, {}).get("string") or self.standard.get(model, {}).get("string") or "单据"

    def inherits(self, model, mixin):
        pending, visited = [model], set()
        while pending:
            name = pending.pop()
            if name == mixin:
                return True
            if name not in visited:
                visited.add(name)
                pending.extend(self.standard.get(name, {}).get("parents", []))
                pending.extend(self.models.get(name, {}).get("parents", []))
        return False

    def lookup(self, model, field, visited=frozenset()):
        key = (model, field)
        if key in visited or len(visited) >= 12:
            return {}
        visited = visited | {key}
        native, custom = self.standard.get(model, {}), self.models.get(model, {})
        found = {}
        for parent in [*native.get("parents", []), *custom.get("parents", [])]:
            found.update(self.lookup(parent, field, visited))
        found_fields = {field: found}
        _merge_fields(found_fields, {field: native.get("fields", {}).get(field, {})})
        _merge_fields(found_fields, {field: custom.get("fields", {}).get(field, {})})
        found = found_fields[field]
        if (related := found.get("related")) and "relation" not in found:
            current, resolved = model, {}
            for part in related.split("."):
                resolved = self.lookup(current, part, visited)
                current = resolved.get("relation", "")
            found = {**resolved, **found}
        return found or _AUDIT_FIELDS.get(field, {})


def _view_index(root, addons):
    extensions, primary = defaultdict(list), defaultdict(list)
    bytes_left = 24 * 1024 * 1024
    for module, _, paths in addons:
        for path in paths:
            raw = _read(root, path, min(_XML_SIZE, bytes_left))
            bytes_left -= len(raw)
            if bytes_left <= 0:
                return extensions, primary
            for record in _records(_document(raw)):
                if record.tag != "record" or record.get("model") != "ir.ui.view":
                    continue
                inherited, arch = record.find("field[@name='inherit_id']"), record.find("field[@name='arch']")
                if arch is None or not len(arch) or not _valid(record.get("id")):
                    continue
                active = record.find("field[@name='active']")
                if active is not None and (active.get("eval") or active.text or "").lower() in {"false", "0"}:
                    continue
                priority = record.find("field[@name='priority']")
                priority = (priority.get("eval") or priority.text or "").strip() if priority is not None else ""
                rank = int(priority) if re.fullmatch(r"-?\d{1,4}", priority) else 16
                prefix = module.name + "."
                uid = record.get("id")
                uid = uid if "." in uid else prefix + uid
                if inherited is None:
                    model = record.findtext("field[@name='model']", "")
                    kind = arch[0].tag
                    if len(arch) == 1 and kind in {"list", "tree", "form"} and _valid(model):
                        primary[model, "list" if kind == "tree" else kind].append((rank, uid, arch[0]))
                elif (record.findtext("field[@name='mode']", "") != "primary" and _valid(ref := inherited.get("ref"))):
                    extensions[ref if "." in ref else prefix + ref].append((rank, uid, arch))
    return extensions, primary


def _locate(root, spec):
    if spec.tag == "xpath":
        expr = (spec.get("expr") or "").strip()
        if expr.startswith("//"):
            expr = "." + expr
        elif expr == "/" + root.tag:
            return root
        elif expr.startswith("/" + root.tag + "/"):
            expr = "./" + expr[len(root.tag) + 2:]
        try:
            return root.find(expr)
        except (KeyError, SyntaxError, TypeError, ValueError):
            return None
    for node in root.iter(spec.tag):
        if spec.tag == "field" and node.get("name") == spec.get("name"):
            return node
        if spec.tag != "field" and all(node.get(k) == v for k, v in spec.attrib.items() if k not in {"position", "version"}):
            return node
    return None


def _apply_extension(root, specs, bound):
    for spec in specs:
        if spec.tag == "data":
            if not _apply_extension(root, spec, bound):
                return False
            continue
        target = _locate(root, spec)
        if target is None or any(el.get("position") == "move" for el in spec.iter()):
            return False
        position = spec.get("position", "inside")
        if position == "attributes":
            for attr in spec:
                key = attr.get("name", "")
                if attr.tag != "attribute" or not key or not _valid(key):
                    return False
                if "add" in attr.attrib or "remove" in attr.attrib:
                    separator = attr.get("separator", ",")
                    if not separator:
                        return False
                    values = [v.strip() for v in target.get(key, "").split(separator) if v.strip()]
                    values = [v for v in values if v not in (attr.get("remove") or "").split(separator)]
                    values.extend(v.strip() for v in (attr.get("add") or "").split(separator) if v.strip())
                    target.set(key, separator.join(values))
                elif attr.text is not None:
                    target.set(key, attr.text.strip())
                else:
                    target.attrib.pop(key, None)
                if key == "string":
                    bound.pop(target, None)
            continue
        children = [copy.deepcopy(child) for child in spec]
        if position == "inside":
            target.extend(children)
            continue
        if position not in {"before", "after", "replace"} or target is root:
            return False
        if position == "replace" and any(el.text and "$0" in el.text for el in spec.iter()):
            return False
        parent = next((node for node in root.iter() if target in node), None)
        if parent is None:
            return False
        index = list(parent).index(target) + int(position == "after")
        if position == "replace":
            parent.remove(target)
        parent[index:index] = children
    return True


def _bounded_arch(root):
    pending = [(root, 0)]
    count = 0
    while pending:
        node, depth = pending.pop()
        count += 1
        if depth > 64 or count > 8192:
            return False
        pending.extend((child, depth + 1) for child in node)
    return True


def _combine(arch, bound, extensions, uid, warnings):
    visited = set()
    def apply(ref):
        nonlocal arch, bound
        if ref in visited or len(visited) >= 64:
            return
        visited.add(ref)
        for _priority, name, specs in sorted(extensions.get(ref, []), key=lambda item: item[:2]):
            if name in visited:
                continue
            # Keep a patch atomic if its XPath needs server-side facilities.
            candidate = copy.deepcopy(arch)
            new_bound = {new: bound[old] for old, new in zip(arch.iter(), candidate.iter()) if old in bound}
            if _bounded_arch(specs) and _apply_extension(candidate, specs, new_bound) and _bounded_arch(candidate):
                arch, bound = candidate, new_bound
                apply(name)
            else:
                warnings.add("未能在离线预览中合并继承视图 " + name)
    apply(uid)
    return arch, bound


def _sanitize(root, warnings):
    # These are declarative form/list architectures. Project JS and active HTML
    # never participate in native preview; the runtime and its widgets are bundled.
    unsafe = {"script", "style", "iframe", "frame", "object", "embed", "img", "link", "meta", "base", "svg", "math", "audio", "video"}
    for node in list(root.iter()):
        for child in list(node):
            if child.tag.lower() in unsafe or "}" in child.tag:
                node.remove(child)
                warnings.add("页面中的外部资源或可执行内容已省略")
        for key, value in list(node.attrib.items()):
            if (key.lower().startswith(("on", "t-", "data-")) or key.lower() in {"src", "href", "srcdoc", "formaction", "action"}
                    or (key == "style" and re.search(r"url\s*\(|@import|expression\s*\(", value, re.IGNORECASE))):
                node.attrib.pop(key)
                warnings.add("页面中的外部资源或可执行内容已省略")
    for node in root.iter("tree"):
        node.tag = "list"
        warnings.add("源码使用旧版 tree 节点，已按 Odoo 19 列表视图显示")


def _modifier_fields(view, model, registry, ancestors=()):
    # ir.ui.view._add_missing_fields does this on the Odoo server before the
    # frontend reads the architecture. These nodes are confined to the preview.
    present, needed = set(), set()
    scopes = (needed, *ancestors)
    pending = [view]
    while pending:
        node = pending.pop()
        name = node.get("name", "")
        if node.tag == "field":
            present.add(name)
        for attr, expression in node.attrib.items():
            if (attr not in {"invisible", "column_invisible", "readonly", "required", "context", "domain", "filename"}
                    and not attr.startswith("decoration-")):
                continue
            try:
                expr = ast.parse(expression, mode="eval")
            except (SyntaxError, ValueError, RecursionError):
                continue
            for token in ast.walk(expr):
                if isinstance(token, ast.Name):
                    needed.add(token.id)
                elif isinstance(token, ast.Attribute) and token.attr != "parent":
                    base, level = token.value, 1
                    while isinstance(base, ast.Attribute) and base.attr == "parent":
                        base, level = base.value, level + 1
                    if isinstance(base, ast.Name) and base.id == "parent" and level < len(scopes):
                        scopes[level].add(token.attr)
        for child in node:
            if node.tag == "field" and child.tag in {"list", "form", "kanban"}:
                if related := registry.lookup(model, name).get("relation"):
                    _modifier_fields(child, related, registry, scopes)
            else:
                pending.append(child)
    hide = "column_invisible" if view.tag == "list" else "invisible"
    for name in sorted(needed - present):
        if name != "id" and registry.lookup(model, name):
            ET.SubElement(view, "field", {"name": name, hide: "True", "readonly": "True"})


def _schema(arch, model, registry, warnings, schemas=None):
    if schemas is None:
        schemas = {}
    def ensure_model(m):
        return schemas.setdefault(m, {k: dict(v) for k, v in _BUILTIN.items()})
    def register(m, name, node=None):
        schema = ensure_model(m)
        if name in schema:
            return schema[name]
        field = registry.lookup(m, name)
        if not field:
            typ, target = "char", ""
            if node is not None and any(child.tag in {"list", "tree", "form", "kanban"} for child in node):
                typ, target = "one2many", m + "." + name
            elif name.endswith("_id"):
                typ, target = "many2one", m + "." + name
            elif node is not None and node.get("widget") == "statusbar":
                typ = "selection"
            field = {"type": typ}
            if target:
                field["relation"] = target
            warnings.add("部分字段使用模拟类型（项目源码未完整声明）")
        field = {k: v for k, v in field.items() if k not in {"related", "selection_add"}}
        field.setdefault("string", name.replace("_", " ").capitalize())
        if field["type"] == "selection" and not field.get("selection"):
            values = [v.strip() for v in ((node.get("statusbar_visible") if node is not None else "") or "").split(",") if v.strip()]
            field["selection"] = [[v, v] for v in values] or [["sample", "示例状态"]]
            warnings.add("动态选项使用模拟值")
        if field["type"] in {"many2one", "one2many", "many2many"}:
            if not field.get("relation"):
                field["relation"] = m + "." + name
                warnings.add("部分关联使用模拟模型（源码未完整声明）")
            rel = ensure_model(field["relation"])
            if field["type"] == "one2many":
                inverse = field.setdefault("relation_field", "preview_parent_id")
                rel.setdefault(inverse, {"type": "many2one", "string": "关联单据", "relation": m})
        schema[name] = field
        return field
    def walk(node, m, depth=0):
        if depth > 40:
            return
        dest = m
        if node.tag == "field" and _valid(name := node.get("name")):
            field = register(m, name, node)
            dest = field.get("relation") or m
            if field["type"] == "monetary":
                currency = field.get("currency_field", "currency_id")
                if _valid(currency):
                    schema = ensure_model(m)
                    schema.setdefault(currency, {"type": "many2one", "relation": "res.currency", "string": "货币"})
                    ensure_model("res.currency")
        for child in node:
            walk(child, dest, depth + 1)
    ensure_model(model)
    walk(arch, model)
    return schemas


def _demo_data(schemas, registry):
    records = {}
    def value(model, name, field, i):
        kind = field["type"]
        if name == "id":
            return i
        if name == "display_name":
            return f"模拟{registry.description(model)} {i:02}"
        if kind == "many2one":
            return i
        if kind == "one2many":
            return [i]
        if kind == "many2many":
            return [1, 2]
        if kind == "selection":
            return field["selection"][(i - 1) % len(field["selection"])][0]
        if kind == "integer":
            return 2 + i
        if kind in {"monetary", "float"}:
            return 12.5 + i
        if kind == "date":
            return f"2026-01-{i:02}"
        if kind == "datetime":
            return f"2026-01-{i:02} 09:30:00"
        if kind == "boolean":
            return i == 1
        if kind in {"char", "text", "html"}:
            return f"模拟{field['string']} {i:02}"
        return False
    for m, fields in schemas.items():
        records[m] = [{name: value(m, name, field, i) for name, field in fields.items()} for i in (1, 2)]
    return records


def _view_refs(node):
    try:
        context = ast.parse(node.get("context", "{}"), mode="eval").body
        if isinstance(context, ast.Dict):
            return {key.value.removesuffix("_view_ref"): val.value for key, val in zip(context.keys, context.values)
                    if isinstance(key, ast.Constant) and key.value in {"form_view_ref", "list_view_ref"}
                    and isinstance(val, ast.Constant) and _valid(val.value)}
    except (SyntaxError, ValueError, RecursionError):
        pass
    return {}


def _subviews(arch, model, fields, registry, extensions, primary, warnings):
    # Only include related views that the main form actually asks Odoo to load.
    # The other files' controls have no writable source IDs in this document.
    result, loaded = {}, {}
    pending = [(arch, model)]
    while pending:
        node, scope = pending.pop()
        field = fields.get(scope, {}).get(node.get("name"), {}) if node.tag == "field" else {}
        related = field.get("relation")
        pending.extend((child, related or scope) for child in reversed(node))
        if (not related or field.get("type") not in {"many2many", "one2many"}
                or node.get("invisible") in {"True", "1"}
                or node.get("widget") in {"many2many_tags", "many2many_binary", "many2many_checkboxes", "many2many_avatar_user"}):
            continue
        refs = _view_refs(node)
        kinds = dict.fromkeys([*node.get("mode", "list").split(","), *refs])
        for kind in kinds:
            if kind not in {"list", "form"} or node.find(kind) is not None:
                continue
            options = primary.get((related, kind), [])
            ref = refs.get(kind)
            if ref:
                options = [item for item in options if item[1] == ref]
                if not options:
                    warnings.add("本地未找到关联视图 " + ref)
            if not options:
                continue
            # Equal-priority views keep manifest/document order, corresponding
            # to their normal order of creation in a new database.
            _, uid, source = min(options, key=lambda entry: entry[0])
            if uid not in loaded:
                if len(loaded) >= 24 or not _bounded_arch(source):
                    warnings.add("部分关联视图超出本地预览范围")
                    continue
                view, _ = _combine(copy.deepcopy(source), {}, extensions, uid, warnings)
                _sanitize(view, warnings)
                _modifier_fields(view, related, registry)
                _schema(view, related, registry, warnings, fields)
                loaded[uid] = {"id": len(loaded) + 1, "arch": ET.tostring(view, encoding="unicode")}
                pending.append((view, related))
            result.setdefault(related, {})[ref or kind] = loaded[uid]
    return result


def native_view(root, module, xml_id, model, original_arch, source_ids):
    warnings = set()
    major = _version(root, module)
    runtime = {"runtimeVersion": RUNTIME_VERSION, "projectMajor": major}
    unavailable = ""
    if major is not None and major != 19:
        unavailable = f"该模块声明使用 Odoo {major}，本机已打包的视图渲染器为 Odoo 19。"
    elif not _bounded_arch(original_arch):
        unavailable = "该视图的大小或嵌套深度超出本地渲染范围。"
    if unavailable:
        return {**runtime, "unavailableReason": unavailable,
                "kind": "form" if original_arch.tag == "form" else "list", "model": model,
                "arch": "", "fields": {}, "records": {}, "sourceMap": {}, "projectStyles": [], "warnings": []}
    if major is None:
        warnings.add("模块清单未指明 Odoo 主版本，当前按本机 Odoo 19 预览")
    addons = _project_modules(root, module)
    arch = copy.deepcopy(original_arch)
    bound = {new: source_ids[old] for old, new in zip(original_arch.iter(), arch.iter()) if old in source_ids}
    uid = xml_id if "." in xml_id else module.name + "." + xml_id
    extensions, primary = _view_index(root, addons)
    arch, bound = _combine(arch, bound, extensions, uid, warnings)
    _sanitize(arch, warnings)
    registry = _Models(root, addons)
    _modifier_fields(arch, model, registry)
    fields = _schema(arch, model, registry, warnings)
    subviews = _subviews(arch, model, fields, registry, extensions, primary, warnings)
    mapping = {}
    def collect(el, path, scope):
        name = el.get("name", "")
        field = fields.get(scope, {}).get(name, {}) if el.tag == "field" else {}
        if el in bound:
            ref = {"path": path, "tag": el.tag, "name": name}
            if field and not el.get("string") and (label := registry.lookup(scope, name).get("string")):
                ref["label"] = label
            mapping[bound[el]] = ref
        for index, child in enumerate(el):
            collect(child, [*path, index], field.get("relation") or scope)
    collect(arch, [], model)
    from .odoo_project_styles import read_project_styles
    styles, style_warnings = read_project_styles(root, (entry[0] for entry in addons))
    warnings.update(style_warnings)
    return {**runtime, "arch": ET.tostring(arch, encoding="unicode"), "kind": "form" if arch.tag == "form" else "list", "model": model,
            "hasActivities": registry.inherits(model, "mail.activity.mixin"), "subviews": subviews,
            "fields": fields, "records": _demo_data(fields, registry), "sourceMap": mapping, "projectStyles": styles, "warnings": sorted(warnings)}
