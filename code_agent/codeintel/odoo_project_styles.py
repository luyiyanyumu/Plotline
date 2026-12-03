"""Project-declared, local styles for the native offline view frame."""
from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from pathlib import Path


def _literal(path: Path, root: Path, variable: str | None = None):
    from code_agent.codeintel.source_layouts import _read

    try:
        tree = ast.parse(_read(root, path, 128 * 1024).decode("utf-8-sig"))
        for item in tree.body:
            if variable is None and isinstance(item, ast.Expr) and isinstance(item.value, ast.Dict):
                return ast.literal_eval(item.value)
            if variable and isinstance(item, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == variable for target in item.targets
            ):
                return ast.literal_eval(item.value)
    except (ValueError, TypeError, SyntaxError, UnicodeError, RecursionError):
        pass
    return None


def read_project_styles(root: Path, directories: Iterable[Path]) -> tuple[list[dict], list[str]]:
    from code_agent.codeintel.source_layouts import _read, _relative

    styles, warnings = [], []
    remaining = 768 * 1024
    loaded = set()
    has_addon_scripts = False
    for directory in directories:
        manifest = _literal(directory / "__manifest__.py", root)
        bundles = manifest.get("assets") if isinstance(manifest, dict) else None
        if not isinstance(bundles, dict):
            continue
        for bundle in ("web.assets_backend", "web.assets_web"):
            assets = bundles.get(bundle, [])
            for entry in assets if isinstance(assets, (list, tuple)) else []:
                if isinstance(entry, str) and entry.endswith(".js"):
                    has_addon_scripts = True
                if not isinstance(entry, str) or not entry.endswith((".css", ".scss")):
                    continue
                relative = _relative(entry)
                if not relative or len(relative.parts) < 3 or relative.parts[:2] != (directory.name, "static"):
                    continue
                resource = directory.joinpath(*relative.parts[1:])
                # The design inspector loads these per-view assets separately
                # so undo/removing a rule can restore the original project style.
                if (relative.parts[1:-1] == ("static", "src", "css")
                        and re.fullmatch(r"pl-view-[0-9a-f]{16}\.css", relative.name)):
                    continue
                if resource in loaded:
                    continue
                loaded.add(resource)
                if not remaining or len(styles) >= 48:
                    return styles, warnings + ["部分项目样式超过本地预览大小限制。"]
                raw = _read(root, resource, min(192 * 1024, remaining))
                try:
                    css = raw.decode("utf-8-sig")
                except UnicodeError:
                    css = ""
                # Chromium supports the standard nested selectors used by
                # these addons. Sass programs with compile-time dependencies
                # and imports/URLs require their compiled offline stylesheet.
                source = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
                if not css or re.search(r"\$[\w-]+|#\{|@(?:import|use|forward|mixin|include|extend|if|for|each|function|return)\b|\burl\s*\(", source, re.IGNORECASE):
                    warnings.append("未载入需预编译或引用额外资源的样式：" + entry)
                    continue
                remaining -= len(raw)
                styles.append({"path": resource.relative_to(root).as_posix(), "css": css})
    if has_addon_scripts:
        warnings.append("项目还声明了自定义前端脚本。依赖这些脚本的交互只会在完整项目中运行。")
    return styles, warnings
