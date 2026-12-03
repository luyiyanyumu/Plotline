"""Build Plotline's isolated Odoo 19 browser assets from the pinned official release.

Requires Python 3.12+, libsass, lxml, zstandard and the web workspace's esbuild.
The positional argument is the upstream Debian package. No Odoo server is used.
"""

import argparse
import ast
import base64
import glob
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import sass
import zstandard
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "web/public/third-party/odoo-19"
VERSION = "19.0.20260908"
SHA256 = "6e643c947355fdf231a180bd51116a1d39de6eff434410122d55799c336f14dc"
COMPILER_SHA256 = "2a178fd5f3750fc86f015b34a0346e803ac43c99b4a299873fd0a77323d3a437"
UPSTREAM = f"https://nightly.odoo.com/19.0/nightly/deb/odoo_{VERSION}_all.deb"
ASSET_ADDONS = {"base", "web", "mail", "bus", "base_setup", "web_tour", "html_editor", "iap", "uom"}
EXTENSIONS = {".js", ".xml", ".css", ".scss"}
PREFACE = f"/*! Odoo Community {VERSION}, Odoo S.A. and contributors; see COPYRIGHT.txt */\n"


def unpack(package, cache):
    with package.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA256:
            raise ValueError(f"Expected {UPSTREAM} with SHA-256 {SHA256}")
    stamp = cache / "frontend-source.sha256"
    extraction_key = SHA256 + ":" + ",".join(sorted(ASSET_ADDONS))
    if stamp.is_file() and stamp.read_text().strip() == extraction_key:
        return
    cache.mkdir(parents=True, exist_ok=True)
    prefix = "usr/lib/python3/dist-packages/odoo/"
    with package.open("rb") as f:
        if f.read(8) != b"!<arch>\n":
            raise ValueError("Invalid Debian package")
        while header := f.read(60):
            size = int(header[48:58])
            if header[:16].rstrip(b" /") == b"data.tar.zst":
                break
            f.seek(size + size % 2, 1)
        else:
            raise ValueError("Missing data.tar.zst")
        with (
            zstandard.ZstdDecompressor().stream_reader(f) as reader,
            tarfile.open(fileobj=reader, mode="r|") as archive,
        ):
            for member in archive:
                name = member.name.removeprefix("./")
                if not member.isfile() or ".." in name.split("/"):
                    continue
                if name == "usr/share/doc/odoo/copyright":
                    destination = cache / "copyright.txt"
                elif name.startswith(prefix):
                    relative = name[len(prefix):]
                    parts = relative.split("/")
                    wanted_addon = (
                        len(parts) >= 3 and parts[0] == "addons"
                        and (parts[2] == "__manifest__.py" or (
                            parts[1] in ASSET_ADDONS and
                            (parts[2] == "static" or relative.endswith("/i18n/zh_CN.po"))
                        ))
                    )
                    if relative != "tools/js_transpiler.py" and not wanted_addon:
                        continue
                    destination = cache / "odoo" / relative
                else:
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with destination.open("wb") as output:
                    shutil.copyfileobj(archive.extractfile(member), output)
    stamp.write_text(extraction_key)


def resolve_assets(addons):
    manifests = {}

    def visit(name):
        if name in manifests:
            return
        manifest = ast.literal_eval((addons / name / "__manifest__.py").read_text("utf-8"))
        for dependency in manifest.get("depends", []):
            visit(dependency)
        manifests[name] = manifest

    visit("mail")
    visit("uom")
    paths = []

    def expand(pattern):
        return sorted(
            (p for p in glob.iglob(pattern, root_dir=addons, recursive=True)
             if Path(p).suffix in EXTENSIONS and (addons / p).is_file()),
            key=lambda p: Path(p).as_posix(),
        )

    def include(bundle):
        beginning = len(paths)
        for manifest in manifests.values():
            for entry in manifest.get("assets", {}).get(bundle, []):
                if isinstance(entry, str):
                    entry = ("append", entry)
                action, *args = entry
                if action == "include":
                    include(args[0])
                    continue
                items = [Path(p).as_posix() for p in expand(args[-1])]
                if action == "remove":
                    removed = set(items)
                    paths[:] = [p for p in paths if p not in removed]
                    continue
                index = beginning if action == "prepend" else len(paths)
                if action in {"before", "after", "replace"}:
                    target = args[0]
                    if target not in paths:
                        continue
                    index = paths.index(target) + (action == "after")
                    if action == "replace":
                        paths.remove(target)
                paths[index:index] = [item for item in items if item not in paths]

    include("web.assets_backend")
    return paths


def build_js(cache, addons, paths, output):
    # Use the release's compiler without importing its Python server runtime.
    class OrderedSet(dict):
        def add(self, item):
            self[item] = None

    namespace = {"OrderedSet": OrderedSet}
    compiler_bytes = (cache / "odoo/tools/js_transpiler.py").read_bytes()
    if hashlib.sha256(compiler_bytes).hexdigest() != COMPILER_SHA256:
        raise ValueError("The cached transpiler differs from the pinned Odoo release")
    compiler = compiler_bytes.decode("utf-8").replace("from odoo.tools.misc import OrderedSet", "")
    # Only the hash-verified release compiler is evaluated, with its server import
    # replaced by the insertion-ordered set it uses to collect module dependencies.
    exec(compiler, namespace)  # noqa: S102
    sources = []
    fields = []
    for path in paths:
        if not path.endswith(".js"):
            continue
        source = (addons / path).read_text("utf-8-sig")
        url = "/" + path
        if namespace["is_odoo_module"](url, source):
            if path.startswith(("web/static/src/views/fields/", "uom/static/src/components/")) and re.search(
                r"""category\(["']fields["']\)""", source
            ):
                fields.append(namespace["url_to_module_path"](url))
            source = namespace["transpile_javascript"](url, source)
        sources.append(source)
        if path == "web/static/src/module_loader.js":
            sources.append("odoo.define = (name, deps, fn) => odoo.loader.define(name, deps, fn, true);")
    sources.append((Path(__file__).parent / "odoo-browser-loader.js").read_text("utf-8"))
    sources.append(f"{json.dumps(fields)}.forEach(PlotlineOdooLoad);")
    # The html_editor add-on replaces the web core's basic HTML field and must
    # register after it, just as it does in the upstream backend bundle.
    extensions = [
        "@mail/views/web/fields/many2one_avatar_user_field/many2one_avatar_user_field",
        "@mail/views/web/fields/many2one_avatar_user_field/kanban_many2one_avatar_user_field",
        "@html_editor/fields/html_field",
    ]
    sources.append(f"{json.dumps(extensions)}.forEach(PlotlineOdooLoad);")
    raw = cache / "odoo-browser.js"
    # Owl's classic script initializes this.owl. An explicit script-global this
    # also preserves the UMD libraries' semantics inside a type:module workspace.
    raw.write_text("(function(){\n" + "\n;\n".join(sources) +
                   "\nglobalThis.luxon = luxon;\n}).call(globalThis);", encoding="utf-8")
    binary = ("esbuild.exe" if os.name == "nt" else "bin/esbuild")
    candidates = list((ROOT / "web/node_modules/@esbuild").glob("*/" + binary))
    executable = next((p for p in candidates if p.is_file()), None) or shutil.which("esbuild")
    if not executable:
        raise RuntimeError("Install the web workspace's esbuild to build Odoo assets")
    subprocess.run([executable, str(raw), "--minify", "--keep-names", "--legal-comments=inline",
                    "--banner:js=" + PREFACE.strip(), "--outfile=" + str(output / "runtime.js")], check=True)


def build_templates(addons, paths, output):
    parser = etree.XMLParser(remove_comments=True, resolve_entities=False, no_network=True)
    result = [PREFACE, "(() => { const {registerTemplate,registerTemplateExtension} = PlotlineOdooLoad('@web/core/templates');"]
    for path in paths:
        if not path.endswith(".xml"):
            continue
        root = etree.parse(str(addons / path), parser).getroot()
        for template in ([root] if root.get("t-name") or root.get("t-inherit") else root):
            if not isinstance(template.tag, str):
                continue
            extension = template.get("t-inherit-mode") == "extension"
            name = template.get("t-inherit" if extension else "t-name")
            if not name:
                raise ValueError(f"Missing template name in {path}")
            template.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            xml = etree.tostring(template, encoding="unicode", with_tail=False)
            args = ",".join(json.dumps(v, ensure_ascii=False) for v in (name, "/" + path, xml))
            result.append(f"registerTemplate{'Extension' if extension else ''}({args});")
    result.append("})();")
    (output / "templates.js").write_text("\n".join(result), encoding="utf-8", newline="\n")


def build_css(addons, paths, output):
    rewrite_url = re.compile(r"""(?<!")url\s*\(\s*('|"|)(?!'|"|/|https?://|data:|#{str)""")
    sources = []
    for path in paths:
        if not path.endswith((".scss", ".css")):
            continue
        source = (addons / path).read_text("utf-8-sig")
        folder = "/" + posixpath.dirname(path)
        source = rewrite_url.sub(r"url(\1" + folder + "/", source)
        sources.append(source)
    bootstrap = addons / "web/static/lib/bootstrap/scss"
    css = sass.compile(string="\n".join(sources), include_paths=[str(bootstrap), str(addons)],
                       precision=8, output_style="compressed")

    def inline_url(match):
        path = posixpath.normpath(match[2].split("?", 1)[0].split("#", 1)[0])
        file = (addons / path.lstrip("/")).resolve()
        if not file.is_relative_to(addons.resolve()) or not file.is_file():
            return match[0]
        mime = {
            ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf",
            ".eot": "application/vnd.ms-fontobject", ".svg": "image/svg+xml",
            ".png": "image/png", ".gif": "image/gif", ".jpg": "image/jpeg",
        }.get(file.suffix.lower(), "application/octet-stream")
        encoded = base64.b64encode(file.read_bytes()).decode()
        return f'url("data:{mime};base64,{encoded}")'

    css = re.sub(r"""url\((['"]?)(/[^'")]+)\1\)""", inline_url, css)
    (output / "runtime.css").write_text(PREFACE + css, encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deb", type=Path)
    parser.add_argument("--cache", type=Path, default=ROOT / ".tmp/odoo-original-assets")
    parser.add_argument("--output", type=Path, default=PUBLIC)
    args = parser.parse_args()
    unpack(args.deb, args.cache)
    addons = args.cache / "odoo/addons"
    paths = resolve_assets(addons)
    args.output.mkdir(parents=True, exist_ok=True)
    build_js(args.cache, addons, paths, args.output)
    build_templates(addons, paths, args.output)
    build_css(addons, paths, args.output)
    shutil.copyfile(addons / "base/static/img/avatar.png", args.output / "avatar.png")
    notices = [
        args.cache / "copyright.txt",
        addons / "web/static/lib/bootstrap/LICENSE",
        addons / "web/static/lib/odoo_ui_icons/LICENSE.md",
    ]
    (args.output / "COPYRIGHT.txt").write_text(
        "\n\n".join(p.read_text("utf-8") for p in notices), encoding="utf-8", newline="\n"
    )
    if args.output.resolve() != PUBLIC.resolve():
        for name in ("LICENSE.txt", "SOURCE.txt"):
            shutil.copyfile(PUBLIC / name, args.output / name)
    subprocess.run([sys.executable, str(Path(__file__).with_name("build_odoo_browser_translations.py")),
                    "--addons", str(addons), "--output", str(args.output / "zh_CN.js")], check=True)


if __name__ == "__main__":
    main()
