"""A workspace shares one index, but each embedded checkout owns its ignore rules."""

import os
import shutil
import subprocess

import pytest

from code_agent.codeintel import scanner


def git(root, *args):
    if not shutil.which("git"):
        pytest.skip("Git is unavailable")
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(root), *map(str, args)], check=True, capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)


def write(root, path, content="print('ok')\n"):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


@pytest.mark.parametrize("outer_repo", [False, True])
def test_nested_inventory_prunes_only_ignored_subtrees_before_traversal(tmp_path, monkeypatch, outer_repo):
    workspace = tmp_path / "workspace"
    nas = workspace / "group" / "nas"
    web = workspace / "web"
    plugin = nas / "plugins" / "sample"
    if outer_repo:
        git(workspace, "init", "-q")
    for repo in (nas, web, plugin):
        git(repo, "init", "-q")
    write(nas, ".gitignore", "/testdata/\n*.scratch\n!keep.scratch\n")
    write(nas, "testdata/chunks/abc")
    write(nas, "src/main.py")
    git(nas, "add", "src/main.py")
    write(nas, "src/drop.scratch")
    write(nas, "src/keep.scratch")
    write(web, ".gitignore", "/generated/\n")
    write(web, "generated/page.js")
    write(web, "testdata/demo.py")
    write(plugin, ".gitignore", "/fixtures/\n")
    write(plugin, "fixtures/chunk")
    write(plugin, "module.py")
    write(workspace, "testdata/demo.py")
    pruned = {nas / "testdata", web / "generated", plugin / "fixtures"}
    read_dir = scanner.os.scandir

    def checked_scandir(path):
        assert path not in pruned
        return read_dir(path)

    monkeypatch.setattr(scanner.os, "scandir", checked_scandir)
    assert {entry.rel for entry in scanner.walk_project(workspace).files} == {
        "group/nas/.gitignore", "group/nas/src/main.py", "group/nas/src/keep.scratch",
        "group/nas/plugins/sample/.gitignore", "group/nas/plugins/sample/module.py",
        "web/.gitignore", "web/testdata/demo.py", "testdata/demo.py",
    }


def test_ignored_parent_prunes_embedded_checkouts_and_linked_worktree_uses_own_rules(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    git(workspace, "init", "-q")
    write(workspace, ".gitignore", "/cache/\n")
    hidden = workspace / "cache" / "repo"
    git(hidden, "init", "-q")
    write(hidden, "ignored.py")

    original = tmp_path / "original"
    git(original, "init", "-q")
    write(original, ".gitignore", "/generated/\n")
    write(original, "src.py")
    git(original, "add", ".")
    git(original, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "initial")
    linked = workspace / "linked"
    git(original, "worktree", "add", "-q", "--detach", linked)
    write(linked, "generated/copy.py")
    assert (linked / ".git").is_file()
    queried = []
    inventory = scanner._git_ignored_paths

    def count(directory):
        queried.append(directory)
        return inventory(directory)

    monkeypatch.setattr(scanner, "_git_ignored_paths", count)
    assert {entry.rel for entry in scanner.walk_project(workspace).files} == {
        ".gitignore", "linked/.gitignore", "linked/src.py",
    }
    assert queried == [workspace, linked]
