"""Build the relocatable Windows x64 application payload for the Rust desktop EXE."""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from bisect import bisect_left
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = "rust-agent/plotline-engine.exe"
CRT = {"msvcp140.dll", "msvcp140_codecvt_ids.dll", "vcruntime140.dll", "vcruntime140_1.dll"}
RUNTIME_DIRS = {"python", "node", "webview2", "git", "java", "jdtls", "lombok", "language-servers"}
RUNTIME_RECEIPTS = {"runtimes/language-tools.json", "runtimes/language-build.json", "runtimes/java-tools.json"}
LANGUAGE_MANIFEST = {
    "java": "runtimes/java/bin/java.exe", "jdtls": "runtimes/jdtls",
    "lombok": "runtimes/lombok/lombok.jar", "languageTools": "runtimes/language-tools.json",
}
SKIP_DIRS = {
    ".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache",
    "logs", "transcripts", "tool_results",
}
PRIVATE_SUFFIXES = (".pyc", ".pyo", ".log", ".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3",
                   ".pfx", ".p12", ".key")


def public_path(name: str, *, runtime: bool = False) -> bool:
    parts = name.lower().split("/")
    excluded = SKIP_DIRS
    if runtime and parts[:2] in (["runtimes", "node"], ["runtimes", "language-servers"]):
        # Node language servers and the shipped package manager have their own pinned dependencies.
        excluded = excluded - {"node_modules"}
    return (
        not any(p in excluded or p in {"", ".", ".."} or p.startswith(".env") for p in parts)
        and not any(c in name for c in (":", "\\", "\0"))
        and not parts[-1].endswith(PRIVATE_SUFFIXES)
    )


def runtime_file(name: str) -> bool:
    if not public_path(name, runtime=True):
        return False
    if name in CRT or name in RUNTIME_RECEIPTS:
        return True
    parts = name.split("/")
    if len(parts) < 3 or parts[0] != "runtimes" or parts[1] not in RUNTIME_DIRS:
        return False
    if parts[1] == "python":
        if parts[2] in {"Scripts", "__install__.json", "python313._pth"}:
            return False
        if parts[2:4] == ["Lib", "site-packages"] and len(parts) > 4:
            return not (parts[4] == "code_agent" or parts[4].startswith("code_agent-")
                        or parts[4].lower() in {"bin", "scripts"} or parts[-1] == "direct_url.json")
    return True


def link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0)
                                     & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def tree(root: Path, directory: Path, *, runtime: bool = False):
    if not directory.is_dir() or link(directory):
        raise ValueError(f"Missing or linked payload directory: {directory}")
    for base, dirs, files in os.walk(directory):
        base = Path(base)
        dirs[:] = [d for d in dirs if public_path((base / d).relative_to(root).as_posix(), runtime=runtime)]
        for name in [*dirs, *files]:
            candidate = base / name
            if link(candidate):
                raise ValueError(f"Linked payload input: {candidate}")
        for leaf in files:
            path = base / leaf
            name = path.relative_to(root).as_posix()
            if public_path(name, runtime=runtime):
                yield name, path


def runtime_inputs(source: Path, stack: ExitStack):
    if source.is_file():
        archive = stack.enter_context(zipfile.ZipFile(source))
        selected = {}
        for entry in archive.infolist():
            if not entry.is_dir() and runtime_file(entry.filename):
                if entry.filename in selected or stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError(f"Duplicate or linked runtime input: {entry.filename}")
                selected[entry.filename] = entry
        metadata = json.loads(archive.read("desktop-runtime.json").decode("utf-8-sig"))
        return selected, metadata, archive

    metadata = json.loads((source / "desktop-runtime.json").read_text(encoding="utf-8-sig"))
    inventory = source / "installation-manifest.json"
    if inventory.is_file():
        # Only distribution-owned files from the installer inventory can be included.
        paths = json.loads(inventory.read_text(encoding="utf-8-sig"))["files"]
        selected = {}
        for name in paths:
            if not runtime_file(name):
                continue
            path = source / name
            if not path.is_file() or link(path) or path.resolve() != path:
                raise ValueError(f"Missing or linked installed runtime input: {name}")
            selected[name] = path
    else:
        # A fresh staging tree from build-windows-payload.ps1 has no installed manifest.
        selected = {name: source / name for name in CRT | RUNTIME_RECEIPTS}
        for name in RUNTIME_DIRS:
            selected.update((n, p) for n, p in tree(source, source / "runtimes" / name, runtime=True)
                            if runtime_file(n))
    return selected, metadata, None


def notice_files(directory: Path):
    return sorted(p for p in directory.glob("*") if p.is_file()
                  and p.name.lower().startswith(("license", "licence", "copying", "notice", "unlicense")))


def licenses():
    # Cargo metadata resolves the actual locked crate sources. It never downloads anything.
    result = subprocess.check_output(
        ["cargo", "metadata", "--format-version=1", "--locked", "--offline"],
        cwd=ROOT / "rust-agent", encoding="utf-8",
    )
    for package in json.loads(result)["packages"]:
        if not package["source"]:
            continue
        notices = notice_files(Path(package["manifest_path"]).parent)
        if not notices:
            raise ValueError(f"Missing notices for {package['name']} {package['version']}")
        for path in notices:
            yield f"licenses/rust/{package['name']}-{package['version']}/{path.name}", path
    sysroot = Path(subprocess.check_output(["rustc", "--print", "sysroot"], encoding="utf-8").strip())
    docs = sysroot / "share/doc/rust"
    yield "licenses/rust/standard-library/COPYRIGHT-library.html", docs / "COPYRIGHT-library.html"
    for path in (docs / "licenses").glob("*.txt"):
        yield "licenses/rust/standard-library/licenses/" + path.name, path
    web = ROOT / "web"
    lock = json.loads((web / "package-lock.json").read_text(encoding="utf-8"))
    for directory, package in lock["packages"].items():
        if not directory or package.get("dev") or package.get("optional"):
            continue
        notices = notice_files(web / directory)
        if not notices:
            raise ValueError(f"Missing frontend dependency notices for {directory}")
        label = directory.removeprefix("node_modules/").replace("/node_modules/", "/deps/")
        for path in notices:
            yield f"licenses/web/{label}/{path.name}", path


def application_inputs():
    for name, path in tree(ROOT, ROOT / "code_agent"):
        if name.startswith("code_agent/harness/node/"):
            # Rust is the sole packaged engine. The Python bridge remains in code_agent/harness.
            continue
        if (name.endswith(".py") or name.startswith("code_agent/skills/") and name.endswith(".md")
                or name == "code_agent/codeintel/data/odoo19-fields.json.gz"):
            yield name, path
    for name, path in tree(ROOT, ROOT / "web/dist"):
        if not name.endswith(".map"):
            yield name, path
    yield from tree(ROOT, ROOT / "npm/launcher-ui")
    for directory in ("npm", "bin"):
        for path in (ROOT / directory).glob("*.mjs"):
            yield path.relative_to(ROOT).as_posix(), path
    for name in (
        "package.json", "pyproject.toml", "npm/launcher-process.ps1",
        "scripts/launcher_process.py", "scripts/backend_idle_check.py",
        "desktop/launcher/LICENSE-WebView2.txt", "desktop/launcher/NOTICE-WebView2.txt",
    ):
        yield name, ROOT / name
    yield ENGINE, ROOT / "rust-agent/target/release/plotline-engine.exe"


def json_file(data) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()


def precompile_backend(entries, archive, stage: Path):
    # Use the shipped interpreter so its bytecode format matches the installed runtime.
    # Only generate caches from the exact sources selected for this release.
    sources = ("code_agent/", "runtimes/python/Lib/site-packages/")
    for name, item in entries.items():
        path = Path(name)
        compiler_file = (path.parent.as_posix() == "runtimes/python" and
                         (path.suffix in {".dll", ".pyd", ".zip"} or path.name == "python.exe"))
        if not (compiler_file or name.endswith(".py") and name.startswith(sources)):
            continue
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(item, zipfile.ZipInfo):
            with archive.open(item) as reader, target.open("wb") as writer:
                shutil.copyfileobj(reader, writer)
        else:
            shutil.copyfile(item, target)

    subprocess.run(
        [stage / "runtimes/python/python.exe", "-I", "-S", "-B", "-m", "compileall",
         "-q", "--invalidation-mode", "checked-hash", "-s", str(stage),
         *(stage / directory for directory in sources)],
        cwd=stage, check=True,
    )
    return {path.relative_to(stage).as_posix(): path for path in stage.rglob("*.pyc")}


def verify_language_inputs(entries, runtime, archive):
    if any(runtime.get(key) != path for key, path in LANGUAGE_MANIFEST.items()):
        raise ValueError("Supply a full Windows runtime that declares Java and the bundled language registry.")

    def read(name):
        item = entries.get(name)
        if item is None:
            raise ValueError(f"Missing language release file: {name}")
        return archive.read(item) if isinstance(item, zipfile.ZipInfo) else item.read_bytes()

    registry = read(LANGUAGE_MANIFEST["languageTools"])
    receipt = json.loads(read("runtimes/language-build.json").decode("utf-8-sig"))
    servers = json.loads(registry.decode("utf-8-sig"))["servers"]
    ids = {server["id"] for server in servers}
    if (hashlib.sha256(registry).hexdigest() != receipt["registrySha256"]
            or len(ids) != len(servers) or len(ids) != 27 or "markdown" not in ids
            or ids != set(receipt["servers"])):
        raise ValueError("Expected the complete pinned non-Java language registry and matching build receipt.")

    members = sorted(entries)

    def require(path, *, directory=False):
        prefix = path + "/"
        index = bisect_left(members, prefix)
        if path not in entries and not (directory and index < len(members) and members[index].startswith(prefix)):
            raise ValueError(f"Missing bundled language dependency: {path}")

    def check_templates(template):
        if isinstance(template, list):
            for item in template:
                check_templates(item)
        elif isinstance(template, dict):
            for key, value in template.items():
                if key == "path" and isinstance(value, str):
                    require(value, directory=True)
                elif key == "paths" and isinstance(value, list):
                    for path in value:
                        require(path, directory=True)
                else:
                    check_templates(value)

    java_files = json.loads(read("runtimes/java-tools.json").decode("utf-8-sig"))["files"]
    for name in java_files:
        require("runtimes/" + name)
    for server in servers:
        require(server["command"])
        for path in server.get("requiredFiles", []):
            require(path)
        for path in server.get("requiredDirectories", []):
            require(path, directory=True)
        check_templates(server)


def copy_zip_members(source, target, selected):
    """Transfer exact local ZIP records and let zipfile rebuild the ZIP64 index.

    A clean official archive already contains several GB of compressed SDKs.
    Merge adjacent retained entries into a single streamed byte range. Excluded
    records (e.g. the old Python package) are never copied into the new file.
    zipfile has no public compressed-copy operation; keep its three writer
    bookkeeping fields together here. The completed ZIP is CRC-checked below.
    """
    from copy import copy

    original = sorted(source.infolist(), key=lambda item: item.header_offset)
    run_begin = None
    for index, item in enumerate(original):
        if item.filename not in selected:
            continue
        if item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED):
            raise ValueError(f"Unsupported source ZIP member: {item.filename}")
        if run_begin is None:
            run_begin = item.header_offset
            target_begin = target.fp.tell()
        new = copy(item)
        new.header_offset = target_begin + item.header_offset - run_begin
        target.filelist.append(new)
        target.NameToInfo[new.filename] = new
        following = original[index + 1] if index + 1 < len(original) else None
        if following is not None and following.filename in selected:
            continue
        end = following.header_offset if following is not None else source.start_dir
        remaining = end - run_begin
        source.fp.seek(run_begin)
        while remaining:
            chunk = source.fp.read(min(4 * 1024 * 1024, remaining))
            if not chunk:
                raise ValueError("Incomplete source ZIP record")
            target.fp.write(chunk)
            remaining -= len(chunk)
        target.start_dir = target.fp.tell()
        run_begin = None


def build(source: Path, destination: Path, *, installed_binaries: Path | None = None, release_version: str | None = None):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source == destination or source.is_dir() and destination.is_relative_to(source):
        raise ValueError("The output archive must be outside the supplied runtime.")
    with ExitStack() as stack:
        entries, runtime, archive = runtime_inputs(source, stack)
        verify_language_inputs(entries, runtime, archive)
        package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        version = release_version or package["version"]
        if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?", version):
            raise ValueError("Invalid Rust desktop release version.")
        current = dict(application_inputs())
        if installed_binaries is not None:
            for name in ("Plotline Rust.exe", "Plotline Rust Uninstall.exe"):
                current[name] = installed_binaries / name
            icon = installed_binaries / "installer.ico"
            if not icon.is_file() or link(icon):
                raise ValueError(f"Missing or linked installer icon: {icon}")
            current[f"desktop/icons/plotline-{hashlib.sha256(icon.read_bytes()).hexdigest()}.ico"] = icon
        # The service identity describes this release's actual sources, frontend, and engine.
        digest = hashlib.sha256()
        for name, path in sorted(current.items()):
            if link(path):
                raise ValueError(f"Linked application input: {path}")
            data = path.read_bytes()
            if name == "package.json" and version != package["version"]:
                data = json_file({**package, "version": version})
                current[name] = data
            digest.update(name.encode() + b"\0" + data + b"\0")
        current["npm/release.json"] = json_file({"version": version, "payloadHash": digest.hexdigest()})
        current["desktop-runtime.json"] = json_file({
            "schemaVersion": 1, "version": version, "rustHarness": ENGINE,
            "node": "runtimes/node/node.exe", "python": "runtimes/python/python.exe",
            "webview2": "runtimes/webview2", "git": "runtimes/git/cmd/git.exe",
            "runtimeVersions": runtime["runtimeVersions"], **LANGUAGE_MANIFEST,
        })
        # -I plus this file puts current application sources ahead of all dependency wheels.
        current["runtimes/python/python313._pth"] = b"python313.zip\r\n.\r\n..\\..\r\nLib\\site-packages\r\nimport site\r\n"
        entries.update(current)
        if installed_binaries is not None:
            stage = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=destination.parent)))
            entries.update(precompile_backend(entries, archive, stage))
        entries.update(licenses())
        for name in (*CRT, "runtimes/webview2/msedgewebview2.exe", "runtimes/git/cmd/git.exe",
                     "runtimes/python/python313.zip", "runtimes/python/python.exe", "runtimes/node/node.exe",
                     "web/dist/index.html", "code_agent/harness/runtime.py", "code_agent/server.py"):
            if name not in entries:
                raise ValueError(f"Missing required payload file: {name}")
        if len({name.casefold() for name in entries}) != len(entries):
            raise ValueError("Duplicate Windows names in payload")
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".zip.tmp", delete=False) as scratch:
            temp = Path(scratch.name)
        try:
            with zipfile.ZipFile(temp, "w", allowZip64=True) as out:
                if archive is not None:
                    copy_zip_members(archive, out, {name for name, item in entries.items()
                                                    if isinstance(item, zipfile.ZipInfo)})
                for name, item in sorted(entries.items()):
                    if isinstance(item, zipfile.ZipInfo):
                        continue
                    info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = 0o100644 << 16
                    if isinstance(item, bytes):
                        out.writestr(info, item)
                    else:
                        with item.open("rb") as reader, out.open(info, "w") as target:
                            shutil.copyfileobj(reader, target, length=1024 * 1024)
            with zipfile.ZipFile(temp) as check:
                corrupt = check.testzip()
                if corrupt is not None:
                    raise ValueError(f"Corrupt payload entry: {corrupt}")
            temp.replace(destination)
        finally:
            temp.unlink(missing_ok=True)
    print(f"{len(entries)} files, {destination.stat().st_size:,} bytes: {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Destination payload ZIP")
    parser.add_argument("--runtime-root", type=Path,
                        default=Path(os.environ.get("LOCALAPPDATA", ".")) / "Programs" / "Code-agent",
                        help="Clean bundled desktop runtime tree or its original payload ZIP")
    parser.add_argument("--installed-binaries", type=Path, help="Directory containing the installed launcher, uninstaller and icon")
    parser.add_argument("--release-version", help="Release version for the bundled runtime and package metadata")
    args = parser.parse_args()
    build(args.runtime_root.resolve(), args.output.resolve(),
          installed_binaries=args.installed_binaries.resolve() if args.installed_binaries else None,
          release_version=args.release_version)
