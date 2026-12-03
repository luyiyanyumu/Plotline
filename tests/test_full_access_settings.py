"""Saving full access upgrades existing owned sessions, including live runtimes."""

from __future__ import annotations

import asyncio

import pytest

from code_agent import settings
from code_agent.api.security import create_token
from code_agent.permissions.policy import Decision
from code_agent.tools.base import ToolContext
from test_project_team_integration import integration, roster, worker


def save_mode(env, mode, *, headers=None):
    client, _, auth, _, _ = env
    return client.put("/api/v1/settings/permission", json={"mode": mode}, headers=headers or auth)


@pytest.mark.parametrize("allow_direct_write", [False, True])
def test_full_access_applies_to_all_owned_session_kinds_and_live_runtimes(integration, allow_direct_write):
    _, app, _, project, root = integration
    manager = app.state.sessions
    owner = project["user_id"]
    app.state.projects.set_flags(project["id"], allow_direct_write=allow_direct_write)
    lead = roster(integration)["lead"]["session_id"]
    child = worker(integration)["session_id"]
    conversation = manager.create_project_conversation(owner, project["id"])["id"]
    ordinary = manager.create(owner, permission_mode="workspace-write")["id"]
    ids = [lead, child, conversation, ordinary]
    runtimes = [manager.get_runtime(sid, owner) for sid in ids]
    permissions = [runtime._make_permissions() for runtime in runtimes]
    for index in range(55):
        row = manager.session_repo.create(owner, title=f"older {index}", permission_mode="read-only")
        if index == 0:
            manager.session_repo.set_status(row["id"], "archived")
    other_user = app.state.users.create("other-owner", "not-used")
    other = manager.create(other_user["id"], permission_mode="read-only")
    count = len(manager.session_repo.list_for_user(owner, limit=None))
    assert count > 50
    assert len(manager.session_repo.list_for_user(owner)) == 50

    response = save_mode(integration, "full-access")

    assert response.status_code == 200, response.text
    assert response.json()["mode"] == "full-access"
    assert response.json()["updated_sessions"] == count
    assert all(row["permission_mode"] == "full-access"
               for row in manager.session_repo.list_for_user(owner, limit=None))
    assert manager.session_repo.get(other["id"])["permission_mode"] == "read-only"
    assert manager._runtimes[other["id"]].permission_mode == "read-only"
    assert all(runtime.permission_mode == "full-access" for runtime in runtimes)
    assert all(runtime._current_permission_mode() == "full-access" for runtime in runtimes)
    assert bool(app.state.projects.get(project["id"])["allow_direct_write"]) is allow_direct_write

    async def evaluate_live_permissions():
        for runtime, permission in zip(runtimes, permissions):
            context = ToolContext(session_id=runtime.session_id, user_id=owner, workspace=runtime.workspace)
            result = await permission.evaluate("bash", {"command": "cd . && grep -rn source ."}, context)
            assert result.decision is Decision.allow

    asyncio.run(evaluate_live_permissions())
    assert (root / "source.txt").read_text(encoding="utf-8") == "original"


def test_resaving_full_access_reapplies_it_to_existing_sessions(integration):
    _, app, _, project, _ = integration
    manager = app.state.sessions
    session = manager.create(project["user_id"], permission_mode="read-only")
    first = save_mode(integration, "full-access")
    assert first.status_code == 200, first.text
    manager.set_permission_mode(session["id"], project["user_id"], "workspace-write")
    assert settings.permission_mode() == "full-access"

    repeated = save_mode(integration, "full-access")

    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["updated_sessions"] >= 1
    assert manager.session_repo.get(session["id"])["permission_mode"] == "full-access"
    assert manager._runtimes[session["id"]].permission_mode == "full-access"


def test_bulk_full_access_preserves_recency_and_individual_changes_still_touch_sessions(integration, monkeypatch):
    _, app, _, project, _ = integration
    manager = app.state.sessions
    owner = project["user_id"]
    sessions = [manager.create(owner, permission_mode="read-only") for _ in range(3)]
    for index, session in enumerate(sessions, start=1):
        app.state.db.execute("UPDATE sessions SET updated_at=? WHERE id=?",
                             (f"2001-01-0{index}T00:00:00+00:00", session["id"]))
    before = [(row["id"], row["updated_at"]) for row in manager.session_repo.list_for_user(owner, limit=None)]

    response = save_mode(integration, "full-access")

    assert response.status_code == 200, response.text
    after = manager.session_repo.list_for_user(owner, limit=None)
    assert [(row["id"], row["updated_at"]) for row in after] == before
    assert all(row["permission_mode"] == "full-access" for row in after)
    changed_at = "2030-01-01T00:00:00+00:00"
    monkeypatch.setattr("code_agent.storage.db.now_iso", lambda: changed_at)
    manager.set_permission_mode(sessions[0]["id"], owner, "workspace-write")
    changed = manager.session_repo.list_for_user(owner, limit=None)
    assert changed[0]["id"] == sessions[0]["id"]
    assert changed[0]["updated_at"] == changed_at
    assert changed[0]["permission_mode"] == "workspace-write"
    assert {row["id"]: row["updated_at"] for row in changed[1:]} == {
        sid: updated for sid, updated in before if sid != sessions[0]["id"]
    }


def test_new_project_conversations_inherit_full_access_without_an_explicit_grant(integration):
    client, app, auth, _, root = integration
    response = save_mode(integration, "full-access")
    assert response.status_code == 200, response.text
    fresh_root = root.parent / "fresh-project"
    fresh_root.mkdir()
    project_response = client.post("/api/v1/code/projects", headers=auth,
                                   json={"mode": "open", "path": str(fresh_root)})
    assert project_response.status_code == 200, project_response.text
    project_id = project_response.json()["id"]
    session_response = client.post(f"/api/v1/code/projects/{project_id}/session", headers=auth, json={})
    assert session_response.status_code == 200, session_response.text
    session = session_response.json()
    assert session["permission_mode"] == "full-access"
    assert not app.state.projects.get(project_id)["allow_direct_write"]
    runtime = app.state.sessions.get_runtime(session["id"], session["user_id"])
    assert runtime._current_permission_mode() == "full-access"
    context = ToolContext(session_id=session["id"], user_id=session["user_id"], workspace=runtime.workspace)
    result = asyncio.run(runtime._make_permissions().evaluate("bash", {"command": "cd . && grep -rn source ."}, context))
    assert result.decision is Decision.allow
    conversation_response = client.post(f"/api/v1/code/projects/{project_id}/conversations", headers=auth, json={})
    assert conversation_response.status_code == 200, conversation_response.text
    assert conversation_response.json()["permission_mode"] == "full-access"


@pytest.mark.parametrize("mode", ["read-only", "workspace-write"])
def test_other_default_modes_do_not_change_existing_session_grants(integration, mode):
    _, app, _, project, _ = integration
    manager = app.state.sessions
    session = manager.create(project["user_id"], permission_mode="full-access")

    response = save_mode(integration, mode)

    assert response.status_code == 200, response.text
    assert response.json()["mode"] == mode
    assert response.json()["updated_sessions"] == 0
    assert manager.session_repo.get(session["id"])["permission_mode"] == "full-access"
    assert manager._runtimes[session["id"]].permission_mode == "full-access"
    assert manager.create(project["user_id"])["permission_mode"] == mode


@pytest.mark.parametrize("mode", ["", "invalid", "danger-full-access", None])
def test_invalid_default_mode_leaves_configuration_and_sessions_unchanged(integration, mode):
    _, app, _, project, _ = integration
    manager = app.state.sessions
    session = manager.create(project["user_id"], permission_mode="read-only")
    before = settings.permission_mode()

    response = save_mode(integration, mode)

    assert response.status_code == 422
    assert settings.permission_mode() == before
    assert manager.session_repo.get(session["id"])["permission_mode"] == "read-only"
    assert manager._runtimes[session["id"]].permission_mode == "read-only"


def test_non_admin_cannot_apply_full_access(integration):
    _, app, _, _, _ = integration
    user = app.state.users.create("non-admin", "not-used")
    session = app.state.sessions.create(user["id"], permission_mode="read-only")
    before = settings.permission_mode()
    auth = {"Authorization": "Bearer " + create_token(user["id"], user["username"], user["role"])}

    response = save_mode(integration, "full-access", headers=auth)

    assert response.status_code == 403
    assert settings.permission_mode() == before
    assert app.state.sessions_repo.get(session["id"])["permission_mode"] == "read-only"
