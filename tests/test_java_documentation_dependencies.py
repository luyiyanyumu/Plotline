from __future__ import annotations

import os
from pathlib import Path

from code_agent.codeintel.java_documentation_dependencies import (
    java_classpath_fingerprint,
    java_module_sources,
)
from code_agent.codeintel.scanner import FileEntry


def create(root: Path, relative: str, data: bytes = b"") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def source(root: Path, relative: str, *, language="java", skipped="") -> FileEntry:
    path = create(root, relative)
    return FileEntry(relative, str(path), 0, 0, language, skipped)


def result(root: Path, *classpath: Path, modules=()):
    return {"projectRoot": root.as_uri(), "classpaths": list(map(str, classpath)),
            "modulepaths": list(map(str, modules))}


def test_uses_nearest_module_manifest_and_prefers_main_sources(tmp_path):
    create(tmp_path, "pom.xml")
    create(tmp_path, "maven/pom.xml")
    create(tmp_path, "eclipse/.classpath")
    entries = [source(tmp_path, name) for name in (
        "maven/src/test/java/LibraryTest.java", "maven/src/main/java/module-info.java",
        "maven/src/main/java/com/example/Library.java", "eclipse/src/Main.java", "src/main/java/Root.java",
    )]
    entries.extend((source(tmp_path, "src/main/java/ASecret.java", skipped="secret"),
                    source(tmp_path, "src/main/java/AOther.java", language="scala"),
                    FileEntry("../Outside.java", "", 0, 0, "java")))
    expected = tuple(tmp_path / entry.rel for entry in (entries[4], entries[3], entries[2]))
    assert java_module_sources(tmp_path, entries) == expected
    assert java_module_sources(tmp_path, reversed(entries)) == expected


def test_detects_gradle_subprojects_configured_in_root_script(tmp_path):
    create(tmp_path, "settings.gradle.kts")
    entries = [source(tmp_path, name) for name in (
        "first/src/main/java/First.java", "first/src/test/java/FirstTest.java", "second/src/test/java/SecondTest.java",
    )]
    assert java_module_sources(tmp_path, entries) == (tmp_path / entries[0].rel, tmp_path / entries[2].rel)


def test_classpath_hashes_resolved_versions_order_and_module_paths(tmp_path):
    first = create(tmp_path, "cache/lib-1.jar")
    second = create(tmp_path, "cache/lib-2.jar")
    shared = create(tmp_path, "cache/transitive-3.jar")
    a = result(tmp_path / "a", first, shared)
    b = result(tmp_path / "b", shared, modules=[second])
    original = java_classpath_fingerprint((a, b))
    assert original == java_classpath_fingerprint((b, a, a))
    assert original != java_classpath_fingerprint((result(tmp_path / "a", shared, first), b))
    assert original != java_classpath_fingerprint((result(tmp_path / "a", second, shared), b))
    assert original != java_classpath_fingerprint((a, result(tmp_path / "b", shared, second)))


def test_archive_and_attachment_changes_but_compilation_does_not_invalidate(tmp_path):
    archive = create(tmp_path, "maven/artifact/1-SNAPSHOT/artifact-1-SNAPSHOT.jar", b"binary")
    output = tmp_path / "target/classes"
    output.mkdir(parents=True)
    reply = result(tmp_path, output, archive)
    original = java_classpath_fingerprint((reply,))
    create(output, "Test.class")
    assert java_classpath_fingerprint((reply,)) == original
    attachment = create(archive.parent, "artifact-1-SNAPSHOT-sources.jar", b"source")
    with_attachment = java_classpath_fingerprint((reply,))
    assert with_attachment != original
    modified = attachment.stat().st_mtime_ns + 5_000_000_000
    os.utime(attachment, ns=(modified, modified))
    assert java_classpath_fingerprint((reply,)) != with_attachment
    attachment.unlink()
    assert java_classpath_fingerprint((reply,)) == original
    archive.write_bytes(b"changed binary")
    assert java_classpath_fingerprint((reply,)) != original


def test_fingerprints_gradle_attachments_from_other_hash_directory(tmp_path):
    version = tmp_path / "cache/modules-2/files-2.1/com.acme/example/1.2"
    archive = create(version, "binaryhash/example-1.2.jar")
    reply = result(tmp_path, archive)
    before = java_classpath_fingerprint((reply,))
    create(version, "javadoc-hash/example-1.2-javadoc.jar")
    assert java_classpath_fingerprint((reply,)) != before


def test_ignores_malformed_replies_and_never_reads_remote_or_archive_contents(tmp_path, monkeypatch):
    archive = create(tmp_path, "lib.jar")
    original_stat = Path.stat
    inspected = []

    def track_stat(path, *args, **kwargs):
        inspected.append(path)
        assert path.parent == tmp_path
        return original_stat(path, *args, **kwargs)

    def forbidden_open(*args, **kwargs):
        raise AssertionError("Classpath fingerprint must not open archives")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", forbidden_open)
        patch.setattr(Path, "stat", track_stat)
        assert java_classpath_fingerprint((None, {}, {"classpaths": "malformed"})) == ""
        assert java_classpath_fingerprint((result(tmp_path),))
        reply = result(tmp_path, archive)
        reply["classpaths"].extend([None, "\x00", "relative.jar", "//server/share/lib.jar", "https://server/lib.jar"])
        assert java_classpath_fingerprint((reply,))
        assert archive in inspected
