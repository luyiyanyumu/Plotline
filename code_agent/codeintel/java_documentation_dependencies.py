"""Identify the resolved Java libraries that supply workspace documentation."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:
    from code_agent.codeintel.scanner import FileEntry


MAX_JAVA_MODULES = 64
MAX_CLASSPATH_ENTRIES = 4096
MAX_GRADLE_ARTIFACT_DIRS = 64
_GRADLE_MANIFESTS = ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")
_MODULE_MANIFESTS = ("pom.xml", ".classpath", ".project", *_GRADLE_MANIFESTS)


def java_module_sources(root: Path, entries: Iterable[FileEntry]) -> tuple[Path, ...]:
    """Choose one existing inventory source per discovered Maven/Gradle/JDT module."""
    directory_modules: dict[Path, tuple[Path, bool]] = {}
    representatives: dict[Path, tuple[int, Path]] = {}
    for entry in entries:
        if entry.lang != "java" or entry.skipped:
            continue
        relative = Path(entry.rel)
        if relative.anchor or ".." in relative.parts or relative.suffix.lower() != ".java":
            continue
        source = root / relative
        checked = []
        for parent in source.parents:
            if parent in directory_modules:
                module, gradle = directory_modules[parent]
                break
            checked.append(parent)
            manifests = {name for name in _MODULE_MANIFESTS if _file_stamp(parent / name, follow_symlinks=False)}
            if manifests or parent == root:
                module, gradle = parent, bool(manifests.intersection(_GRADLE_MANIFESTS))
                break
        for parent in checked:
            directory_modules[parent] = (module, gradle)

        priority = 1
        parts = source.relative_to(module).parts
        for index in range(len(parts) - 3):
            if parts[index] == "src" and parts[index + 2] == "java":
                # Gradle can configure subprojects entirely in the root script.
                if gradle:
                    module = module.joinpath(*parts[:index])
                priority = 0 if parts[index + 1] == "main" else 2
                break
        if source.name in ("module-info.java", "package-info.java"):
            priority += 3
        candidate = (priority, source)
        if module not in representatives or candidate < representatives[module]:
            representatives[module] = candidate
    return tuple(representatives[module][1] for module in sorted(representatives)[:MAX_JAVA_MODULES])


def _file_stamp(path: Path, *, follow_symlinks=True) -> tuple[int, int, int, int] | None:
    try:
        info = path.stat(follow_symlinks=follow_symlinks)
    except (OSError, ValueError):
        return None
    if stat.S_ISREG(info.st_mode):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    return None


def _attachment_folders(archive: Path) -> tuple[Path, ...]:
    # Maven and unmanaged jars generally keep attachments beside the binary.
    # Gradle's module cache places each variant in its own hash directory.
    folders = {archive.parent}
    if tuple(archive.parts[-7:-5]) == ("modules-2", "files-2.1"):
        try:
            folders.update(islice(archive.parent.parent.iterdir(), MAX_GRADLE_ARTIFACT_DIRS))
        except OSError:
            pass
    return tuple(sorted(folders))


def _archive_revision(archive: Path):
    attachments = []
    for directory in _attachment_folders(archive):
        for classifier in ("sources", "javadoc"):
            attachment = directory / f"{archive.stem}-{classifier}.jar"
            stamp = _file_stamp(attachment)
            if stamp is not None:
                attachments.append((str(attachment), stamp))
    return _file_stamp(archive), attachments


def java_classpath_fingerprint(classpaths: Iterable[dict]) -> str:
    """Fingerprint JDT's ordered resolved paths, using only local archive metadata.

    Preserve JDT's selection order because duplicate classes can be shadowed.
    Output directories contribute their paths, without invalidating on a build.
    """
    modules = set()
    archives = {}
    for reply in islice(classpaths, MAX_JAVA_MODULES):
        if not isinstance(reply, dict):
            continue
        root = reply.get("projectRoot", "")
        paths = (reply.get("classpaths"), reply.get("modulepaths", []))
        if (not isinstance(root, str) or len(root) > 32768 or "\x00" in root
                or not all(isinstance(group, list) for group in paths)):
            continue
        groups = []
        for group in paths:
            ordered = []
            for value in group[:MAX_CLASSPATH_ENTRIES]:
                if not isinstance(value, str) or not value or len(value) > 32768 or "\x00" in value:
                    continue
                path = Path(value)
                key = os.path.normcase(str(path))
                metadata = None
                if (path.is_absolute() and not value.startswith(("//", "\\\\"))
                        and path.suffix.lower() in (".jar", ".zip")):
                    if key not in archives:
                        archives[key] = _archive_revision(path)
                    metadata = archives[key]
                ordered.append((key, metadata))
            groups.append((len(group) > MAX_CLASSPATH_ENTRIES, ordered))
        payload = json.dumps([root, groups], separators=(",", ":")).encode("ascii")
        modules.add(hashlib.sha256(payload).digest())
    if not modules:
        return ""
    digest = hashlib.sha256()
    for module in sorted(modules):
        digest.update(module)
    return digest.hexdigest()
