"""Content revisions for the sources a workspace can prewarm in the background."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from code_agent.codeintel.documentation_imports import documentation_import_positions
from code_agent.codeintel.scanner import MAX_PARSE_BYTES, FileEntry, walk_project
from code_agent.codeintel.text_encoding import decode_text


_FAMILIES = {
    **dict.fromkeys(("javascript", "javascriptreact", "typescript", "typescriptreact", "vue", "svelte",
                     "html", "css", "scss", "less", "json"), "web"),
    **dict.fromkeys(("java", "kotlin", "scala", "groovy"), "jvm"),
    **dict.fromkeys(("c", "cpp", "objective-c", "objective-cpp"), "c-family"),
    **dict.fromkeys(("csharp", "fsharp", "vb"), "dotnet"),
}


def source_digest(text: str) -> str:
    """Use the same universal newlines as workspace documents opened in the editor."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8", errors="surrogatepass")).hexdigest()


def documentation_family(language: str) -> str:
    """Languages whose local sources can affect each other's LSP results."""
    return _FAMILIES.get(language, language)


def _family_revision(family: str, dependencies: str, truncated: bool, sources) -> str:
    payload = json.dumps(["workspace-v1", family, dependencies, truncated, sources], separators=(",", ":"))
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    # File identity and nanosecond times catch atomic replacements and fast saves.
    # On Windows stat and fstat can report different meanings for st_ctime.
    extra = getattr(info, "st_birthtime_ns", 0) if os.name == "nt" else info.st_ctime_ns
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, extra


def _regular_source(root: Path, relative: str) -> tuple[Path, os.stat_result] | None:
    path = root / relative
    try:
        if path == root or not path.is_relative_to(root) or path.resolve(strict=True) != path:
            return None
        info = path.stat(follow_symlinks=False)
    except (OSError, RuntimeError):
        return None
    if stat.S_ISREG(info.st_mode) and info.st_size <= MAX_PARSE_BYTES:
        return path, info
    return None


def _read_source(path: Path, stamp: tuple[int, ...]) -> str | None:
    try:
        with path.open("rb") as stream:
            if _stamp(os.fstat(stream.fileno())) != stamp:
                return None
            data = stream.read(MAX_PARSE_BYTES + 1)
            if (_stamp(os.fstat(stream.fileno())) != stamp or path.resolve(strict=True) != path
                    or _stamp(path.stat(follow_symlinks=False)) != stamp):
                return None
    except (OSError, RuntimeError):
        return None
    if len(data) > MAX_PARSE_BYTES or b"\x00" in data:
        return None
    return decode_text(data, is_log=path.suffix.lower() == ".log").text


@dataclass(frozen=True)
class _SourceRevision:
    stamp: tuple[int, ...]
    digest: str
    has_imports: bool = False


@dataclass(frozen=True)
class DocumentationWorkspace:
    root: Path
    truncated: bool
    _entries: tuple[tuple[str, str, int, float, str], ...]
    _sources: Mapping[str, _SourceRevision]
    _revisions: Mapping[str, str]
    _dependencies: str
    dependency_inputs: Mapping[str, str]
    _environments: Mapping[str, str]

    @property
    def files(self) -> tuple[FileEntry, ...]:
        return tuple(FileEntry(*entry) for entry in self._entries)

    def revision(self, language: str) -> str:
        family = documentation_family(language)
        return self._revisions.get(family) or _family_revision(family, self._dependencies, self.truncated, ())

    def saved_digest(self, rel: str) -> str | None:
        source = self._sources.get(os.path.normcase(rel))
        return source.digest if source is not None else None

    def environment_revision(self, language: str) -> str:
        return self._environments.get(documentation_family(language), "")

    def has_imports(self, rel: str) -> bool:
        source = self._sources.get(os.path.normcase(rel))
        return source is not None and source.has_imports

    def read_text(self, entry: FileEntry) -> str | None:
        """Read the exact inventory revision, or let the next scan pick up a change."""
        source = self._sources.get(os.path.normcase(entry.rel))
        current = _regular_source(self.root, entry.rel)
        if source is None or current is None or _stamp(current[1]) != source.stamp:
            return None
        text = _read_source(current[0], source.stamp)
        return text if text is not None and source_digest(text) == source.digest else None


def scan_documentation_workspace(root: Path, previous: DocumentationWorkspace | None = None) -> DocumentationWorkspace:
    """Walk in the worker, reading only new or changed eligible source files."""
    # The prewarmer also uses source_digest for live editor text.
    from code_agent.codeintel.documentation_environment import documentation_environment_fingerprints
    from code_agent.codeintel.documentation_prewarm import dependency_inputs, dependency_inputs_fingerprint

    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(root)
    inventory = walk_project(root)
    previous_sources = previous._sources if previous is not None and previous.root == root else {}
    files = []
    sources = {}
    families = defaultdict(list)
    for entry in sorted(inventory.files, key=lambda value: (value.lang, value.rel)):
        if entry.skipped:
            continue
        current = _regular_source(root, entry.rel)
        if current is None:
            continue
        path, info = current
        key = os.path.normcase(entry.rel)
        stamp = _stamp(info)
        source = previous_sources.get(key)
        if source is None or source.stamp != stamp:
            text = _read_source(path, stamp)
            if text is None:
                continue
            source = _SourceRevision(stamp, source_digest(text),
                                     next(iter(documentation_import_positions(entry.lang, text)), None) is not None)
        files.append((entry.rel, str(path), info.st_size, info.st_mtime, entry.lang))
        sources[key] = source
        families[documentation_family(entry.lang)].append((entry.rel, source.digest))

    inputs = dependency_inputs(root, paths=(entry.rel for entry in inventory.files if not entry.skipped))
    dependencies = dependency_inputs_fingerprint(inputs)
    environments = documentation_environment_fingerprints(root, paths=inputs)
    revisions = {family: _family_revision(family, dependencies + environments.get(family, ""), inventory.truncated, values)
                 for family, values in families.items()}
    return DocumentationWorkspace(root, inventory.truncated, tuple(files), MappingProxyType(sources),
                                  MappingProxyType(revisions), dependencies, MappingProxyType(inputs),
                                  MappingProxyType(environments))
