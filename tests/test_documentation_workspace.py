"""Source inventories support durable, incremental LSP hover invalidation."""
from __future__ import annotations

import os

import pytest

from code_agent.codeintel import documentation_workspace as workspace


def test_scans_editor_text_and_returns_detached_entries(tmp_path):
    path = tmp_path / "example.py"
    path.write_bytes("# 中文注释\r\nvalue = 1\r".encode("gb18030"))
    snapshot = workspace.scan_documentation_workspace(tmp_path)
    entry, = snapshot.files
    assert entry.rel == "example.py" and entry.lang == "python"
    assert snapshot.read_text(entry) == "# 中文注释\nvalue = 1\n"
    assert snapshot.saved_digest("example.py") == workspace.source_digest("# 中文注释\r\nvalue = 1\r")
    entry.rel = "mutated.py"
    assert snapshot.files[0].rel == "example.py"


def test_rescan_reuses_unchanged_file_digests_and_revises_only_related_family(tmp_path, monkeypatch):
    (tmp_path / "main.py").write_text("value = 1\n", encoding="utf-8")
    (tmp_path / "Type.java").write_text("class Type {}\n", encoding="utf-8")
    (tmp_path / "app.ts").write_text("const value = 1\n", encoding="utf-8")
    (tmp_path / "widget.vue").write_text("<script>const value = 1</script>\n", encoding="utf-8")
    first = workspace.scan_documentation_workspace(tmp_path)
    assert first.revision("java") == first.revision("kotlin")
    assert first.revision("vue") == first.revision("typescript")
    assert first.revision("typescript") == first.revision("javascript")
    cold = workspace.scan_documentation_workspace(tmp_path)
    assert first.revision("python") == cold.revision("python")
    assert first.revision("typescript") == cold.revision("typescript")

    reads = []
    original = workspace._read_source

    def tracked(path, stamp):
        reads.append(path.name)
        return original(path, stamp)

    monkeypatch.setattr(workspace, "_read_source", tracked)
    (tmp_path / "app.ts").write_text("const value = 22\n", encoding="utf-8")
    second = workspace.scan_documentation_workspace(tmp_path, first)
    assert reads == ["app.ts"]
    assert second.revision("vue") != first.revision("vue")
    assert second.revision("python") == first.revision("python")
    assert second.revision("java") == first.revision("java")
    assert second.saved_digest("app.ts") != first.saved_digest("app.ts")
    (tmp_path / "app.ts").unlink()
    third = workspace.scan_documentation_workspace(tmp_path, second)
    assert reads == ["app.ts"]
    assert third.saved_digest("app.ts") is None
    assert third.revision("typescript") != second.revision("typescript")


def test_global_manifests_revise_even_families_without_changed_sources(tmp_path):
    (tmp_path / "app.py").write_text("value = 1\n", encoding="utf-8")
    nested = tmp_path / "travel-reimbursement" / "backend"
    nested.mkdir(parents=True)
    manifest = nested / "pom.xml"
    manifest.write_text("<project/>\n", encoding="utf-8")
    first = workspace.scan_documentation_workspace(tmp_path)
    manifest.write_text("<project><version>2</version></project>\n", encoding="utf-8")
    second = workspace.scan_documentation_workspace(tmp_path, first)
    assert second.saved_digest("app.py") == first.saved_digest("app.py")
    assert second.revision("python") != first.revision("python")
    assert second.revision("java") != first.revision("java")


def test_installed_dependency_versions_refresh_their_language_without_source_changes(tmp_path):
    for name in ("use.py", "use.ts", "Use.java"):
        (tmp_path / name).write_text("value", encoding="utf-8")
    package = tmp_path / "node_modules" / "sample"
    package.mkdir(parents=True)
    (package / "package.json").write_text('{"version":"1"}', encoding="utf-8")
    site = tmp_path / ".venv" / "Lib" / "site-packages"
    old_version = site / "sample-1.0.dist-info"
    old_version.mkdir(parents=True)
    first = workspace.scan_documentation_workspace(tmp_path)

    (package / "package.json").write_text('{"version":"2.0"}', encoding="utf-8")
    second = workspace.scan_documentation_workspace(tmp_path, first)
    assert second.revision("typescript") != first.revision("typescript")
    assert second.revision("python") == first.revision("python")

    old_version.rename(site / "sample-2.0.dist-info")
    third = workspace.scan_documentation_workspace(tmp_path, second)
    assert third.revision("python") != second.revision("python")
    assert third.revision("typescript") == second.revision("typescript")
    assert third.revision("java") == first.revision("java")


def test_replacement_between_inventory_and_open_never_reads_stale_source(tmp_path):
    path = tmp_path / "app.py"
    path.write_text("value = 1", encoding="utf-8")
    first = workspace.scan_documentation_workspace(tmp_path)
    original_stat = path.stat()
    replacement = tmp_path / "replacement.py"
    replacement.write_text("value = 2", encoding="utf-8")
    os.utime(replacement, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    replacement.replace(path)
    assert first.read_text(first.files[0]) is None
    second = workspace.scan_documentation_workspace(tmp_path, first)
    assert second.read_text(second.files[0]) == "value = 2"
    assert second.revision("python") != first.revision("python")


def test_skips_sensitive_binary_ignored_and_oversized_files(tmp_path):
    (tmp_path / "source.py").write_text("value = 1", encoding="utf-8")
    (tmp_path / ".env.py").write_text("SECRET_TOKEN=example", encoding="utf-8")
    (tmp_path / "image.py").write_bytes(b"\x00binary")
    (tmp_path / "large.py").write_bytes(b"a" * (workspace.MAX_PARSE_BYTES + 1))
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "package.js").write_text("const value = 1", encoding="utf-8")
    snapshot = workspace.scan_documentation_workspace(tmp_path)
    assert [entry.rel for entry in snapshot.files] == ["source.py"]


def test_does_not_follow_replacement_symlinks_outside_workspace(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    path = root / "source.py"
    path.write_text("value = 1", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("secret = 1", encoding="utf-8")
    first = workspace.scan_documentation_workspace(root)
    path.unlink()
    try:
        path.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"test environment cannot create symbolic links: {exc}")
    assert first.read_text(first.files[0]) is None
    assert not workspace.scan_documentation_workspace(root, first).files
