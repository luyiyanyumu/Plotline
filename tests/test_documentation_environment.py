from __future__ import annotations

import os
from pathlib import Path

import pytest

from code_agent.codeintel.documentation_environment import documentation_environment_fingerprints


def write(root: Path, relative: str, text: str = "") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_tracks_python_distribution_versions_per_family(tmp_path):
    write(tmp_path, "backend/pyproject.toml")
    write(tmp_path, "ui/package.json")
    write(tmp_path, "ui/node_modules/alpha/package.json")
    metadata = write(tmp_path, "backend/.venv/Lib/site-packages/alpha-1.0.dist-info/METADATA", "Version: 1.0")
    paths = ("backend/pyproject.toml", "ui/package.json")
    original = documentation_environment_fingerprints(tmp_path, paths=paths)

    write(tmp_path, "backend/.venv/Lib/site-packages/alpha/__init__.py", "content changes within the same version")
    assert documentation_environment_fingerprints(tmp_path, paths=paths) == original

    metadata.parent.rename(metadata.parent.with_name("alpha-2.0.dist-info"))
    changed = documentation_environment_fingerprints(tmp_path, paths=paths)
    assert changed["python"] != original["python"]
    assert changed["web"] == original["web"]


def test_tracks_explicit_interpreter_virtualenv_and_posix_layout(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    executable = write(tmp_path, "venvs/myenv/bin/python")
    write(tmp_path, "venvs/myenv/lib/python3.13/site-packages/alpha-1.0.dist-info/METADATA")
    assert documentation_environment_fingerprints(project, python_executable=executable) == {}

    write(tmp_path, "venvs/myenv/pyvenv.cfg")
    original = documentation_environment_fingerprints(project, python_executable=executable)
    assert set(original) == {"python"}
    write(tmp_path, "venvs/myenv/lib/python3.13/site-packages/beta-2.0.dist-info/METADATA")
    assert documentation_environment_fingerprints(project, python_executable=executable) != original


def test_tracks_npm_and_pnpm_installed_locks_and_scoped_package_manifests(tmp_path):
    npm = write(tmp_path, "ui/node_modules/.package-lock.json", '{"foo":"1.0"}')
    pnpm = write(tmp_path, "ui/node_modules/.pnpm/lock.yaml", "foo: 1.0")
    manifest = write(tmp_path, "ui/node_modules/@example/foo/package.json", '{"version":"1.0"}')

    def revision():
        return documentation_environment_fingerprints(tmp_path, paths=("ui/package.json",))["web"]

    initial = revision()
    modified = npm.stat().st_mtime_ns
    npm.write_text('{"foo":"2.0"}', encoding="utf-8")
    os.utime(npm, ns=(modified, modified))
    npm_changed = revision()
    assert initial != npm_changed

    pnpm.write_text("foo: 2.0", encoding="utf-8")
    pnpm_changed = revision()
    assert pnpm_changed != npm_changed

    manifest.write_text('{"version":"2.1.0"}', encoding="utf-8")
    package_changed = revision()
    assert package_changed != pnpm_changed
    write(tmp_path, "ui/node_modules/@example/foo/index.js", "throw new Error('unused source');")
    assert revision() == package_changed


def test_never_follows_project_or_package_links_outside_confirmed_environment(tmp_path):
    outside = tmp_path / "outside"
    write(outside, "node_modules/alpha/package.json", '{"version":"1"}')
    write(outside, "site-packages/alpha-1.0.dist-info/METADATA", "Version: 1.0")
    project = tmp_path / "project"
    node_modules = project / "node_modules"
    node_modules.mkdir(parents=True)
    venv_library = project / ".venv" / "Lib"
    venv_library.mkdir(parents=True)
    package_link = node_modules / "alpha"
    try:
        (project / "linked-workspace").symlink_to(outside, target_is_directory=True)
        (venv_library / "site-packages").symlink_to(outside / "site-packages", target_is_directory=True)
        package_link.symlink_to(outside / "node_modules" / "alpha", target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"directory symlinks unavailable: {exc}")

    def revision():
        return documentation_environment_fingerprints(project, paths=("linked-workspace/package.json",))

    original = revision()
    assert set(original) == {"web"}
    write(outside, "node_modules/alpha/package.json", '{"version":"2.0"}')
    write(outside, "site-packages/alpha-2.0.dist-info/METADATA", "Version: 2.0")
    assert revision() == original

    package_link.unlink()
    package_link.symlink_to(outside / "node_modules" / "alpha-2.0", target_is_directory=True)
    assert revision()["web"] != original["web"]
