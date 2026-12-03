"""Build the offline field and label catalog from Odoo Community 19.0.20260908.

Pass an unpacked odoo/addons directory and optionally --locales for an
alternate tree of <addon>/zh_CN.po files. Only model declarations and labels
are exported; the generator never imports the provided Odoo distribution.
"""
from __future__ import annotations

import argparse
import ast
import gzip
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from code_agent.codeintel.native_odoo_view import (
    manifest_dependencies,
    parse_model_source,
)

RELEASE = "19.0.20260908"
DEFAULT_TARGET = ROOT / "code_agent/codeintel/data/odoo19-fields.json.gz"
REFERENCE = re.compile(r"^#: model:(?:ir\.model\.fields,field_description:\w+\.field_(.+)|"
                       r"ir\.model\.fields\.selection,name:\w+\.selection__(.+)|ir\.model,name:\w+\.model_(.+))$")


def translate(path, models):
    aliases = {name.replace(".", "_"): info for name, info in models.items()}
    raw = path.read_text("utf-8-sig")
    for block in raw.split("\n\n"):
        refs = [m.groups() for line in block.splitlines() if (m := REFERENCE.match(line))]
        if not refs or "#, fuzzy" in block:
            continue
        parts = block.partition('\nmsgstr ')[2].splitlines()
        try:
            label = "".join(ast.literal_eval(val) for val in parts if val.startswith('"'))
        except (SyntaxError, ValueError):
            continue
        if not label or len(label) > 180:
            continue
        for field_ref, selection_ref, model_ref in refs:
            bits = (field_ref or selection_ref or model_ref).split("__")
            model = aliases.get(bits[0])
            if not model:
                continue
            if model_ref:
                model["string"] = label
                continue
            if len(bits) < 2 or (field := model["fields"].get(bits[1])) is None:
                continue
            if field_ref:
                field["string"] = label
            elif len(bits) == 3:
                for attr in ("selection", "selection_add"):
                    for row in field.get(attr, []):
                        if str(row[0]).lower() == bits[2]:
                            row[1] = label


def build(addons, locales, target):
    catalog = {}
    for manifest in sorted(addons.glob("*/__manifest__.py")):
        addon = manifest.parent
        if addon.name.startswith("test_"):
            continue
        models = {}
        for directory in ("models", "wizard", "report"):
            for source in sorted((addon / directory).rglob("*.py")):
                for name, parents, fields, label in parse_model_source(source.read_bytes()):
                    model = models.setdefault(name, {"parents": [], "fields": {}})
                    model["parents"].extend(p for p in parents if p not in model["parents"])
                    for key, field in fields.items():
                        model["fields"].setdefault(key, {}).update(field)
                    if label:
                        model["string"] = label
        po = locales / addon.name / "zh_CN.po" if locales else addon / "i18n/zh_CN.po"
        if po.is_file():
            translate(po, models)
        catalog[addon.name] = {"depends": manifest_dependencies(manifest.read_bytes()), "models": models}
    data = {"release": RELEASE, "addons": catalog}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(gzip.compress(json.dumps(data, ensure_ascii=False, sort_keys=True,
                            separators=(",", ":")).encode(), compresslevel=9, mtime=0))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("addons", type=Path)
    parser.add_argument("--locales", type=Path)
    parser.add_argument("--output", type=Path, default=DEFAULT_TARGET)
    args = parser.parse_args()
    build(args.addons, args.locales, args.output)
