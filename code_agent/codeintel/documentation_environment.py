"""Bounded installed-dependency revisions for Python and the web language family.

Project manifests are tracked separately. These hints notice installs that leave
those manifests alone. They use local installation metadata and do not invoke a
package manager, inspect package source files, or resolve package links.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
from itertools import islice
from pathlib import Path
from typing import Iterable


_PYTHON_MANIFESTS = {
    "pyproject.toml", "Pipfile", "Pipfile.lock", "poetry.lock", "pdm.lock", "setup.cfg", "setup.py", "uv.lock",
}
_WEB_MANIFESTS = {
    "package.json", "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "pnpm-workspace.yaml",
    "yarn.lock", "bun.lock", "bun.lockb", "deno.json", "deno.jsonc", "deno.lock",
}
_MAX_PROJECT_DIRS = 64
_MAX_PACKAGES = 4096
_MAX_LOCK_BYTES = 4 * 1024 * 1024


def _local_stat(path: Path, *, directory=False) -> os.stat_result | None:
    try:
        info = path.stat(follow_symlinks=False)
    except (OSError, ValueError):
        return None
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return None
    matches = stat.S_ISDIR if directory else stat.S_ISREG
    return info if matches(info.st_mode) else None


def _stamp(info: os.stat_result | None):
    if info is not None:
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    return None


def _local_directory(root: Path, directory: Path) -> bool:
    if not directory.is_relative_to(root):
        return False
    path = root
    if _local_stat(path, directory=True) is None:
        return False
    for part in directory.relative_to(root).parts:
        path /= part
        if _local_stat(path, directory=True) is None:
            return False
    return True


def _children(path: Path, limit: int):
    try:
        with os.scandir(path) as entries:
            return sorted(islice(entries, limit), key=lambda entry: entry.name)
    except OSError:
        return []


def _project_directories(root: Path, paths: Iterable[str]):
    python, web = {root}, {root}
    for value in paths:
        relative = Path(value)
        if relative.anchor or ".." in relative.parts:
            continue
        name = relative.name
        directory = root / relative.parent
        if (name in _PYTHON_MANIFESTS or
                (name.startswith(("requirements", "constraints")) and relative.suffix in {".txt", ".in"})):
            python.add(directory)
        if name in _WEB_MANIFESTS:
            web.add(directory)
    return sorted(python)[:_MAX_PROJECT_DIRS], sorted(web)[:_MAX_PROJECT_DIRS]


def _python_sites(projects: Iterable[Path], root: Path, executable: Path | str | None):
    environments = set()
    for project in projects:
        if _local_directory(root, project):
            environments.update(project / name for name in (".venv", "venv", "env")
                                if _local_stat(project / name, directory=True) is not None)
    if executable is not None:
        # Keep a venv's own location even when bin/python points at the base
        # interpreter. A configured system interpreter does not trigger a scan.
        path = Path(executable)
        environment = path.parent.parent
        if (path.is_absolute() and not str(path).startswith(("//", "\\\\")) and ".." not in path.parts
                and path.parent.name.lower() in {"bin", "scripts"}
                and _local_directory(Path(environment.anchor), environment)
                and _local_stat(environment / "pyvenv.cfg") is not None):
            environments.add(environment)

    for environment in sorted(environments):
        for library in sorted({environment / "Lib", environment / "lib", environment / "lib64"}):
            if _local_stat(library, directory=True) is None:
                continue
            direct = library / "site-packages"
            if _local_stat(direct, directory=True) is not None:
                yield direct
            for version in _children(library, 32):
                if version.name.startswith("python") and _local_stat(Path(version.path), directory=True) is not None:
                    nested = Path(version.path) / "site-packages"
                    if _local_stat(nested, directory=True) is not None:
                        yield nested


def _python_packages(sites: Iterable[Path]):
    for site in sites:
        packages = []
        for entry in _children(site, _MAX_PACKAGES * 2):
            if not entry.name.endswith((".dist-info", ".egg-info")):
                continue
            path = Path(entry.path)
            if _local_stat(path, directory=True) is not None:
                filename = "METADATA" if entry.name.endswith(".dist-info") else "PKG-INFO"
                packages.append((entry.name, _stamp(_local_stat(path / filename))))
            elif entry.name.endswith(".egg-info") and (info := _local_stat(path)) is not None:
                packages.append((entry.name, _stamp(info)))
        yield str(site), packages


def _lock_revision(path: Path, byte_limit: int):
    info = _local_stat(path)
    if info is None:
        return None, 0
    stamp = _stamp(info)
    if not 0 < info.st_size <= byte_limit:
        return (stamp, None), 0
    try:
        with path.open("rb") as handle:
            if _stamp(os.fstat(handle.fileno())) != stamp:
                return (stamp, None), 0
            data = handle.read(info.st_size)
            if len(data) == info.st_size and _stamp(_local_stat(path)) == stamp:
                return (stamp, hashlib.sha256(data).hexdigest()), len(data)
    except OSError:
        pass
    return (stamp, None), 0


def _node_package(entry: os.DirEntry):
    path = Path(entry.path)
    if entry.is_symlink():
        # pnpm links encode the selected version in the target. Keep the link
        # text only so workspaces and links outside this install stay isolated.
        try:
            return os.readlink(path)
        except OSError:
            return None
    if _local_stat(path, directory=True) is not None:
        return _stamp(_local_stat(path / "package.json"))
    return None


def _node_packages(modules: Path):
    packages = []
    for entry in _children(modules, _MAX_PACKAGES):
        if entry.name.startswith("."):
            continue
        scope = Path(entry.path)
        if entry.name.startswith("@") and _local_stat(scope, directory=True) is not None:
            for child in _children(scope, _MAX_PACKAGES - len(packages)):
                if not child.name.startswith("."):
                    packages.append((f"{entry.name}/{child.name}", _node_package(child)))
        else:
            packages.append((entry.name, _node_package(entry)))
        if len(packages) >= _MAX_PACKAGES:
            break
    return packages


def _node_installs(projects: Iterable[Path], root: Path):
    byte_limit = _MAX_LOCK_BYTES
    for project in projects:
        modules = project / "node_modules"
        if not _local_directory(root, modules):
            continue
        locks = [modules / name for name in (".package-lock.json", ".yarn-integrity", ".yarn-state.yml")]
        if _local_stat(modules / ".pnpm", directory=True) is not None:
            locks.append(modules / ".pnpm" / "lock.yaml")
        revisions = []
        for path in locks:
            revision, read = _lock_revision(path, byte_limit)
            byte_limit -= read
            revisions.append(revision)
        yield str(modules), revisions, _node_packages(modules)


def documentation_environment_fingerprints(root: Path, *, paths: Iterable[str] = (),
                                            python_executable: Path | str | None = None) -> dict[str, str]:
    """Return installed dependency revisions by documentation family."""
    python, web = _project_directories(root, paths)
    revisions = {}
    for family, values in (("python", _python_packages(_python_sites(python, root, python_executable))),
                           ("web", _node_installs(web, root))):
        digest = hashlib.sha256(b"documentation-environment-v1\n")
        for value in values:
            digest.update(json.dumps(value, separators=(",", ":")).encode("ascii"))
            digest.update(b"\n")
            revisions[family] = digest.hexdigest()
    return revisions
