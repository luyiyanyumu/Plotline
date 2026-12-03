"""Branch management is exercised against isolated real repositories and local remotes."""

from __future__ import annotations

import asyncio
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from code_agent.api.app import create_app
from code_agent.api.code_api import git_overview
from code_agent.agent.project_team import TeamError
from code_agent.jobs.registry import Job
from code_agent.codeintel.git_branches import (
    GitBranchError, branch_catalog, branch_operation, checkout_branch,
    git_write_lock, redact_git_output,
)
from code_agent.codeintel.vcs import parse_status_v2


def git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


def commit(root: Path, path: str, content: str) -> str:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(root, "add", "--", path)
    git(root, "commit", "-qm", path)
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Branch fixture")
    git(root, "config", "user.email", "branch@fixture.invalid")
    git(root, "config", "commit.gpgsign", "false")
    commit(root, "base.txt", "base\n")
    return root


@pytest.fixture
def remote(repo, tmp_path):
    root = tmp_path / "remote.git"
    root.mkdir()
    git(root, "init", "--bare", "-b", "main")
    git(repo, "remote", "add", "origin", str(root))
    git(repo, "push", "-u", "origin", "main")
    return root


@pytest.fixture
def api(agent_home, repo, monkeypatch):
    monkeypatch.setenv("CODE_AGENT_CODE_WATCH", "0")
    async def no_embedding_probe():
        return {"found": False}
    monkeypatch.setattr("code_agent.retrieval.embed.autodetect_local", no_embedding_probe)
    with TestClient(create_app(provider_name="offline")) as client:
        token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"}).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        project = client.post("/api/v1/code/projects", json={"mode": "open", "path": str(repo)}).json()
        yield client, f"/api/v1/code/projects/{project['id']}/git"


def test_catalog_creation_rename_and_safe_delete(api, repo):
    client, url = api
    before = client.get(url).json()
    catalog = client.get(url + "/branches").json()
    assert catalog["current"] == "main" and not catalog["detached"]
    assert catalog["branches"][0]["current"] is True
    assert catalog["branches"][0]["merged"] is True
    assert len(catalog["head"]) == 40
    created = client.post(url + "/branch", json={"action": "create", "name": "feature/报价", "expected_branch": "main", "expected_head": before["head_sha"]}).json()
    assert created["ok"] and created["branch"] == "feature/报价"
    assert git(repo, "rev-parse", "HEAD") == before["head_sha"]
    renamed = client.post(url + "/branch", json={"action": "rename", "name": "feature/报价", "new_name": "feature/prices"}).json()
    assert renamed["ok"] and renamed["branch"] == "feature/prices"
    refused = client.post(url + "/branch", json={"action": "delete", "name": "feature/prices"})
    assert refused.status_code == 409 and "当前" in refused.json()["detail"]
    switched = client.post(url + "/checkout", json={"branch": "main"}).json()
    assert switched["ok"] and switched["branch"] == "main"
    deleted = client.post(url + "/branch", json={"action": "delete", "name": "feature/prices"}).json()
    assert deleted["ok"]
    assert [row["name"] for row in client.get(url + "/branches").json()["branches"]] == ["main"]


def test_live_legacy_runtime_and_background_jobs_block_worktree_changes(api, repo):
    client, url = api
    manager = client.app.state.sessions
    sid = "legacy-runtime-without-project-metadata"
    job = Job(id="background-fixture", session_id=sid, kind="shell", label="fixture")
    runtime = SimpleNamespace(workspace=repo, busy=True, jobs=SimpleNamespace(list=lambda _: []))
    manager._runtimes[sid] = runtime
    try:
        blocked = client.post(url + "/branch", json={"action": "create", "name": "feature/busy"})
        assert blocked.status_code == 409 and "后台作业" in blocked.json()["detail"]
        runtime.busy = False
        runtime.jobs.list = lambda _: [job]
        blocked = client.post(url + "/checkout", json={"branch": "main"})
        assert blocked.status_code == 409 and "后台作业" in blocked.json()["detail"]
        assert [row["name"] for row in client.get(url + "/branches").json()["branches"]] == ["main"]
        job.status = "done"
        allowed = client.post(url + "/branch", json={"action": "create", "name": "feature/settled", "switch": False})
        assert allowed.status_code == 200 and allowed.json()["ok"]
    finally:
        manager._runtimes.pop(sid, None)


def test_main_tree_reservation_blocks_agent_start_and_releases_on_error(api, repo, monkeypatch):
    client, url = api
    team = client.app.state.sessions.agent_team
    project_id = url.split("/")[-2]
    key = (project_id, "main")
    real_checkout = checkout_branch
    observed = []

    async def inspect_reservation(root, body):
        assert key in team._task_operations
        await asyncio.sleep(0)
        # The actual dispatch/direct-run workspace fence must remain active
        # across awaits, not just at the initial busy snapshot.
        with pytest.raises(TeamError, match="不能执行"):
            team._validate_workspace(SimpleNamespace(), {"project_id": project_id, "tree_id": "main"})
        observed.append(True)
        return await real_checkout(root, body)

    monkeypatch.setattr("code_agent.api.code_api.checkout_branch", inspect_reservation)
    invalid = client.post(url + "/checkout", json={"branch": "missing"})
    assert invalid.status_code == 422 and key not in team._task_operations
    valid = client.post(url + "/checkout", json={"branch": "main"})
    assert valid.status_code == 200 and valid.json()["ok"]
    assert len(observed) == 2 and key not in team._task_operations


@pytest.mark.parametrize("name", ["--orphan", "bad name", "../outside", "main~1", "@{-1}", "HEAD", "name\nmore", "feature..x"])
def test_invalid_names_never_mutate_refs(repo, name):
    before = git(repo, "show-ref")
    with pytest.raises(GitBranchError):
        asyncio.run(branch_operation(repo, {"action": "create", "name": name}))
    assert git(repo, "show-ref") == before


def test_sources_are_existing_branches_and_checkout_never_accepts_a_path(repo):
    for body in ({"action": "create", "name": "safe", "start_point": "main~0"},
                 {"action": "merge", "name": "--abort"}, {"action": "create", "name": "safe", "switch": "false"}):
        with pytest.raises(GitBranchError):
            asyncio.run(branch_operation(repo, body))
    with pytest.raises(GitBranchError):
        asyncio.run(checkout_branch(repo, {"branch": "base.txt"}))
    assert git(repo, "branch", "--show-current") == "main"


def test_dirty_and_stale_guards_preserve_worktree(api, repo):
    client, url = api
    state = client.get(url).json()
    (repo / "new.txt").write_text("unsaved on disk", encoding="utf-8")
    blocked = client.post(url + "/branch", json={"action": "create", "name": "feature/a"})
    assert blocked.status_code == 409 and "未提交" in blocked.json()["detail"]
    created = client.post(url + "/branch", json={"action": "create", "name": "feature/a", "switch": False}).json()
    assert created["ok"] and created["branch"] == "main"
    blocked = client.post(url + "/checkout", json={"branch": "feature/a"})
    assert blocked.status_code == 409
    commit(repo, "new.txt", "saved")
    stale = client.post(url + "/checkout", json={"branch": "feature/a", "expected_head": state["head"]})
    assert stale.status_code == 409 and "提交已变化" in stale.json()["detail"]
    stale = client.post(url + "/checkout", json={"branch": "feature/a", "expected_branch": "other"})
    assert stale.status_code == 409
    assert git(repo, "branch", "--show-current") == "main"


def test_remote_tracking_branch_and_explicit_remote_start(api, repo, remote):
    client, url = api
    git(repo, "push", "origin", "main:feature/remote")
    catalog = client.get(url + "/branches").json()
    assert any(row["name"] == "origin/feature/remote" and row["branch"] == "feature/remote" for row in catalog["remote_branches"])
    created = client.post(url + "/branch", json={"action": "create", "name": "feature/copy", "start_point": "origin/feature/remote", "switch": False}).json()
    assert created["ok"] and created["branch"] == "main"
    result = client.post(url + "/checkout", json={"branch": "origin/feature/remote", "remote": True}).json()
    assert result["ok"] and result["branch"] == "feature/remote"
    assert result["upstream"] == "origin/feature/remote"
    duplicate = client.post(url + "/checkout", json={"branch": "origin/feature/remote", "remote": True})
    assert duplicate.status_code == 409 and "已存在" in duplicate.json()["detail"]


def test_unmerged_branch_and_other_worktree_cannot_be_deleted(repo, tmp_path):
    git(repo, "switch", "-c", "feature/new")
    commit(repo, "feature.txt", "feature")
    git(repo, "switch", "main")
    with pytest.raises(GitBranchError, match="未合并"):
        asyncio.run(branch_operation(repo, {"action": "delete", "name": "feature/new"}))
    git(repo, "branch", "worktree-branch")
    git(repo, "worktree", "add", str(tmp_path / "linked-worktree"), "worktree-branch")
    for operation in ({"action": "delete", "name": "worktree-branch"}, {"action": "rename", "name": "worktree-branch", "new_name": "renamed"}):
        with pytest.raises(GitBranchError, match="工作树"):
            asyncio.run(branch_operation(repo, operation))
    with pytest.raises(GitBranchError, match="工作树"):
        asyncio.run(checkout_branch(repo, {"branch": "worktree-branch"}))


def divergence(repo, remote, tmp_path, *, conflict=False):
    other = tmp_path / "other"
    git(tmp_path, "clone", str(remote), str(other))
    git(other, "config", "user.name", "Remote fixture")
    git(other, "config", "user.email", "remote@fixture.invalid")
    git(other, "config", "commit.gpgsign", "false")
    local_head = commit(repo, "base.txt" if conflict else "local.txt", "local change\n")
    remote_head = commit(other, "base.txt" if conflict else "remote.txt", "remote change\n")
    git(other, "push", "origin", "main")
    git(repo, "fetch", "origin")
    return local_head, remote_head


def test_diverged_merge_preserves_both_histories(api, repo, remote, tmp_path):
    client, url = api
    local_head, remote_head = divergence(repo, remote, tmp_path)
    state = client.get(url).json()
    assert state["ahead"] == state["behind"] == 1
    result = client.post(url + "/branch", json={"action": "merge", "name": "origin/main", "expected_head": local_head, "expected_branch": "main"}).json()
    assert result["ok"] and not result["merge_in_progress"] and not result["conflicts"]
    assert result["behind"] == 0 and result["ahead"] == 2
    assert set(git(repo, "show", "-s", "--format=%P", "HEAD").split()) == {local_head, remote_head}
    assert (repo / "local.txt").exists() and (repo / "remote.txt").exists()


def test_conflict_remains_visible_and_abort_restores_original_tree(api, repo, remote, tmp_path):
    client, url = api
    local_head, _ = divergence(repo, remote, tmp_path, conflict=True)
    result = client.post(url + "/branch", json={"action": "merge", "name": "origin/main"}).json()
    assert not result["ok"] and result["error_code"] == "merge_conflict"
    assert result["conflicts"] == ["base.txt"] and result["merge_in_progress"]
    assert client.get(url + "/branches").json()["merge_in_progress"]
    blocked = client.post(url + "/branch", json={"action": "create", "name": "feature/no"})
    assert blocked.status_code == 409
    aborted = client.post(url + "/branch", json={"action": "abort-merge", "expected_head": local_head}).json()
    assert aborted["ok"] and not aborted["merge_in_progress"] and not aborted["dirty"]
    assert git(repo, "rev-parse", "HEAD") == local_head
    assert (repo / "base.txt").read_text(encoding="utf-8") == "local change\n"


def test_pull_and_push_failures_explain_divergence_and_return_state(api, repo, remote, tmp_path):
    client, url = api
    divergence(repo, remote, tmp_path)
    pull = client.post(url + "/action", json={"action": "pull"}).json()
    assert not pull["ok"] and pull["error_code"] == "branch_diverged"
    assert pull["ahead"] == pull["behind"] == 1
    push = client.post(url + "/action", json={"action": "push", "branch": "main"}).json()
    assert not push["ok"] and push["error_code"] == "remote_ahead"
    assert push["branch"] == "main" and "合并" in push["message"]


def test_conflicts_require_explicit_resolution_before_commit(api, repo, remote, tmp_path):
    client, url = api
    divergence(repo, remote, tmp_path, conflict=True)
    client.post(url + "/branch", json={"action": "merge", "name": "origin/main"})
    assert client.post(url + "/commit", json={"message": "do not commit markers"}).status_code == 409
    assert client.post(url + "/branch", json={"action": "resolve", "files": ["base.txt"]}).status_code == 409
    assert client.post(url + "/branch", json={"action": "resolve", "files": ["../outside"]}).status_code == 422
    (repo / "base.txt").write_text("local change\nremote change \n", encoding="utf-8")
    resolved = client.post(url + "/branch", json={"action": "resolve", "files": ["base.txt"]}).json()
    assert resolved["ok"] and resolved["merge_in_progress"] and resolved["conflicts"] == []
    assert resolved["worktree_changed"] is False
    merged = client.post(url + "/commit", json={"message": "resolve merge"}).json()
    assert merged["ok"] and not merged["merge_in_progress"]
    assert len(git(repo, "show", "-s", "--format=%P", "HEAD").split()) == 2


def test_stash_includes_untracked_files_so_switch_can_continue(api, repo):
    client, url = api
    (repo / "untracked.txt").write_text("keep me", encoding="utf-8")
    result = client.post(url + "/action", json={"action": "stash"}).json()
    assert result["ok"] and not result["dirty"] and not (repo / "untracked.txt").exists()
    assert git(repo, "show", "stash@{0}^3:untracked.txt") == "keep me"


def test_concurrent_branch_writes_recheck_expected_branch_under_lock(api, repo):
    client, url = api
    def create(name):
        return client.post(url + "/branch", json={"action": "create", "name": name, "expected_branch": "main"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, ["feature/one", "feature/two"]))
    assert sorted(response.status_code for response in results) == [200, 409]
    assert len(client.get(url + "/branches").json()["branches"]) == 2


def test_url_credentials_are_redacted_in_ui_diagnostics():
    message = "fatal: https://alice:secret@example.invalid/repo.git?token=secret&branch=main"
    safe = redact_git_output(message)
    assert "alice" not in safe and "secret" not in safe
    assert "example.invalid/repo.git" in safe and "branch=main" in safe


def test_overview_reads_one_parallel_snapshot_and_preserves_paths(repo, monkeypatch):
    from code_agent.api import code_api

    renamed = "改名 带空格.txt"
    git(repo, "mv", "base.txt", renamed)
    (repo / " 新文件.txt").write_text("new", encoding="utf-8")
    real_run = code_api.run_git
    commands = []

    async def scenario():
        started = asyncio.Event()

        async def capture(root, args, **kwargs):
            commands.append(args)
            if len(commands) == 3:
                started.set()
            # A sequential implementation cannot pass this barrier.
            await asyncio.wait_for(started.wait(), timeout=2)
            return await real_run(root, args, **kwargs)

        monkeypatch.setattr(code_api, "run_git", capture)
        return await git_overview({"root_path": str(repo)})

    result = asyncio.run(scenario())
    assert result["is_repo"] and result["dirty"] and not result["detached"]
    assert result["branch"] == "main" and result["head_sha"] == git(repo, "rev-parse", "HEAD")
    assert result["changes"] == [{"status": "R", "path": renamed}, {"status": "??", "path": " 新文件.txt"}]
    assert len(commands) == 3 and sum("status" in args for args in commands) == 1


def test_catalog_metadata_queries_start_concurrently(repo, monkeypatch):
    from code_agent.codeintel import git_branches

    real_run = git_branches.run_git
    commands = []

    async def scenario():
        started = asyncio.Event()

        async def capture(root, args, **kwargs):
            commands.append(args)
            if len(commands) == 7:
                started.set()
            await asyncio.wait_for(started.wait(), timeout=2)
            return await real_run(root, args, **kwargs)

        monkeypatch.setattr(git_branches, "run_git", capture)
        return await branch_catalog(repo)

    result = asyncio.run(scenario())
    assert result["current"] == "main" and result["branches"][0]["merged"]
    assert len(commands) == 7


def test_overview_unborn_detached_nonrepo_and_missing_git(repo, tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "-b", "new")
    result = asyncio.run(git_overview({"root_path": str(empty)}))
    assert result["is_repo"] and result["branch"] == "new" and not result["detached"]
    assert not result["head_sha"] and not result["dirty"] and result["changes"] == []
    git(repo, "checkout", "--detach")
    result = asyncio.run(git_overview({"root_path": str(repo)}))
    assert result["is_repo"] and result["detached"] and result["branch"] == "HEAD"
    result = asyncio.run(git_overview({"root_path": str(tmp_path)}))
    assert not result["is_repo"] and result["error"]
    monkeypatch.setattr("code_agent.api.code_api.git_available", lambda: False)
    result = asyncio.run(git_overview({"root_path": str(repo)}))
    assert not result["available"] and result["error"] == "未安装 git"


def test_porcelain_v2_preserves_newlines_and_rejects_truncated_records():
    header = "# branch.oid (initial)\0# branch.head main\0"
    result = parse_status_v2(header + "? line\nbreak.txt\0! ignored.txt\0")
    assert result["changes"] == [{"status": "??", "path": "line\nbreak.txt"}]
    for incomplete in ("", header + "? part", header + "2 R. N... 100644 100644 100644 abc def R100 new.txt\0"):
        with pytest.raises(ValueError, match="不完整"):
            parse_status_v2(incomplete)


def test_overview_does_not_return_a_partial_clean_snapshot(repo, monkeypatch):
    from code_agent.api import code_api

    real_run = code_api.run_git

    async def truncated(root, args, **kwargs):
        if "status" in args:
            # Simulate clipping exactly on a record boundary; a trailing NUL alone
            # cannot establish that all changes reached the caller.
            limit = kwargs["max_output"]
            header = "# branch.oid (initial)\0# branch.head main\0"
            return 0, header + "\0" * (limit - len(header))
        return await real_run(root, args, **kwargs)

    monkeypatch.setattr(code_api, "run_git", truncated)
    with pytest.raises(ValueError, match="超过显示上限"):
        asyncio.run(git_overview({"root_path": str(repo)}))


def test_git_mutation_returns_before_background_index_finishes(api, monkeypatch):
    client, url = api
    intel = client.app.state.code_intel
    original = intel._scan_sync
    started, release = threading.Event(), threading.Event()

    def blocked_scan(*args, **kwargs):
        started.set()
        assert release.wait(timeout=15)
        return original(*args, **kwargs)

    monkeypatch.setattr(intel, "_scan_sync", blocked_scan)
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(client.post, url + "/checkout", json={"branch": "main"})
        try:
            assert started.wait(timeout=8)
            result = response.result(timeout=2).json()
            assert result["ok"] and result["worktree_changed"]
            assert result["index_refresh"]["pending"]
            assert not release.is_set()
        finally:
            release.set()


def test_git_mutation_preserves_success_when_index_queue_fails(api, monkeypatch):
    client, url = api

    def fail_queue(*args, **kwargs):
        raise RuntimeError("fixture queue unavailable")

    monkeypatch.setattr(client.app.state.code_intel, "request_refresh", fail_queue)
    response = client.post(url + "/checkout", json={"branch": "main"})
    assert response.status_code == 200
    result = response.json()
    assert result["ok"] and result["index_warning"]


@pytest.mark.parametrize("returned_error", [False, True])
def test_git_mutation_preserves_result_and_queues_index_when_status_fails(api, repo, monkeypatch, returned_error):
    client, url = api
    intel = client.app.state.code_intel
    original_refresh = intel.request_refresh
    refreshes = []

    async def failed_status(project):
        if returned_error:
            return {"is_repo": False, "dirty": False, "error": "fixture status timed out"}
        raise ValueError("Git 改动清单超过显示上限")

    def refresh(project):
        refreshes.append(project["id"])
        return original_refresh(project)

    monkeypatch.setattr("code_agent.api.code_api.git_overview", failed_status)
    monkeypatch.setattr(intel, "request_refresh", refresh)
    response = client.post(url + "/branch", json={"action": "create", "name": "feature/status-warning"})
    assert response.status_code == 200
    result = response.json()
    assert result["ok"] and result["action"] == "create" and result["message"]
    assert "output" in result and result["status_warning"]
    assert "dirty" not in result and "is_repo" not in result and "changes" not in result
    assert result["index_refresh"] and len(refreshes) == 1
    assert git(repo, "branch", "--show-current") == "feature/status-warning"
