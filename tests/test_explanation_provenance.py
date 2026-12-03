"""Application-owned explanation sources survive approval delivery and storage."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import sqlite3

import pytest

from code_agent.agent.router import ModelRouter
from code_agent.models.events import EventType
from code_agent.permissions.hooks import ApprovalRequest, PermissionManager
from code_agent.permissions.policy import Decision
from code_agent.sessions.manager import SessionManager
from code_agent.storage.db import ApprovalRepo, Database, SessionRepo, UserRepo
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.base import ToolContext
from code_agent.tools.registry import ToolRegistry


PURPOSE = "执行本次合成工具请求。"
EFFECTS = ["按提交参数调用合成工具，结果以实际回执为准。"]


@pytest.mark.parametrize("source", ["agent", "system", "mixed", "missing"])
def test_permission_request_preserves_application_source_without_changing_arguments_or_grants(workspace, source):
    requests = []

    async def reject(request):
        requests.append(request)
        return False

    permissions = PermissionManager(workspace, approver=reject, mode="workspace-write")
    arguments = {"command": "synthetic command", "_approval": {
        "purpose": "model text", "effects": ["model effect"], "purpose_source": "forged-source",
    }}
    before = deepcopy(arguments)
    ctx = ToolContext("fixture", workspace)
    decision = asyncio.run(permissions.evaluate("fixture_operation", arguments, ctx))
    assert decision.decision == Decision.need_approval
    assert not asyncio.run(permissions.request_approval(
        "fixture_operation", arguments, ctx, decision.reason,
        purpose=PURPOSE, effects=EFFECTS, purpose_source=source,
    ))
    assert requests[0].purpose_source == source
    assert requests[0].purpose == PURPOSE and requests[0].effects == EFFECTS
    assert json.loads(requests[0].command) == {"command": "synthetic command"}
    assert permissions.history[0]["purpose_source"] == source
    assert permissions.history[0]["status"] == "denied"
    assert permissions.mode == "workspace-write" and arguments == before


def test_legacy_request_infers_explicit_source_and_ignores_model_claimed_source(workspace):
    requests = []

    async def reject(request):
        requests.append(request)
        return False

    permissions = PermissionManager(workspace, approver=reject)
    arguments = {"path": "fixture.txt", "_approval": {
        "purpose": PURPOSE, "effects": EFFECTS, "source": "system", "purpose_source": "system",
    }}
    assert not asyncio.run(permissions.request_approval("fixture", arguments, ToolContext("s", workspace), "requires approval"))
    assert requests[0].purpose_source == "agent"
    assert permissions.history[0]["purpose_source"] == "agent"
    assert ApprovalRequest(purpose=PURPOSE, effects=EFFECTS).purpose_source == "agent"
    assert ApprovalRequest().purpose_source == "missing"


@pytest.mark.parametrize("invalid", ["unrecognized", {"source": "system"}, ["system"]])
def test_invalid_explicit_source_cannot_escape_the_known_source_values(workspace, invalid):
    req = ApprovalRequest(purpose=PURPOSE, purpose_source=invalid)
    assert req.purpose_source == "agent"
    permissions = PermissionManager(workspace)
    assert not asyncio.run(permissions.request_approval(
        "fixture", {}, ToolContext("s", workspace), "requires approval",
        purpose=PURPOSE, effects=EFFECTS, purpose_source=invalid,
    ))
    assert permissions.history[0]["purpose_source"] == "agent"
    assert permissions.history[0]["status"] == "denied"
    assert permissions.mode == "workspace-write"


@pytest.mark.parametrize("source", ["agent", "system", "mixed", "missing"])
def test_repository_source_survives_close_reopen_and_pending_restore(tmp_path, source):
    path = tmp_path / "sources.db"
    db = Database(path)
    aid = ApprovalRepo(db).create("s", "u", "fixture", "{}", "requires approval",
                                  purpose=PURPOSE, effects=EFFECTS, purpose_source=source)
    db.close()
    reopened = Database(path)
    try:
        repository = ApprovalRepo(reopened)
        row = repository.get(aid)
        assert row["purpose_source"] == source and row["purpose"] == PURPOSE and row["effects"] == EFFECTS
        assert repository.pending_for_session("s") == [row]
        repository.decide(aid, "denied", "fixture")
        assert repository.get(aid)["purpose_source"] == source
    finally:
        reopened.close()


def test_old_database_migrates_source_without_relabelling_existing_explicit_text(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE approvals (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, user_id TEXT NOT NULL, tool_name TEXT NOT NULL, command TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', purpose TEXT NOT NULL DEFAULT '', effects TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'pending', decided_by TEXT, created_at TEXT NOT NULL, decided_at TEXT)")
        for aid, purpose in (("explicit", PURPOSE), ("absent", "")):
            con.execute("INSERT INTO approvals (id,session_id,user_id,tool_name,command,purpose,created_at) VALUES (?,?,?,?,?,?,?)",
                        (aid, "s", "u", "fixture", "kept command", purpose, "2020-01-01"))
    db = Database(path)
    try:
        repository = ApprovalRepo(db)
        assert "purpose_source" in {row["name"] for row in db.query_all("PRAGMA table_info(approvals)")}
        assert repository.get("explicit")["purpose_source"] == "agent"
        assert repository.get("absent")["purpose_source"] == "missing"
        assert repository.get("explicit")["command"] == "kept command"
        db.execute("UPDATE approvals SET purpose_source='unrecognized' WHERE id='explicit'")
        assert repository.get("explicit")["purpose_source"] == "agent"
        aid = repository.create("s", "u", "fixture", "{}", "reason", purpose=PURPOSE,
                                effects=EFFECTS, purpose_source="system")
        assert repository.get(aid)["purpose_source"] == "system"
    finally:
        db.close()


@pytest.mark.parametrize("source", ["system", "mixed", "agent"])
def test_live_runtime_event_and_pending_snapshot_keep_the_same_source(agent_home, source):
    db = Database(agent_home / "runtime.db")
    user = UserRepo(db).create("source-owner", "test-only")["id"]
    manager = SessionManager(TranscriptStore(agent_home / "transcripts"), SessionRepo(db), ApprovalRepo(db),
                             ModelRouter(provider_name="offline"), ToolRegistry())
    meta = manager.create(user, permission_mode="workspace-write")
    runtime = manager.get_runtime(meta["id"], user)
    queue = runtime.subscribe()

    async def scenario():
        task = asyncio.create_task(runtime._server_approver(ApprovalRequest(
            tool_name="fixture", command='{"path":"fixture.txt"}', reason="requires approval",
            purpose=PURPOSE, effects=EFFECTS, purpose_source=source,
        )))
        try:
            async with asyncio.timeout(3):
                while True:
                    event = await queue.get()
                    if event.type == EventType.approval_request and event.payload.get("approval_id"):
                        break
            aid = event.payload["approval_id"]
            assert event.payload["purpose_source"] == source
            assert runtime.pending_approval()["purpose_source"] == source
            assert manager.approval_repo.get(aid)["purpose_source"] == source
            assert not task.done(), "An explanation source cannot approve an operation"
            assert runtime.decide_approval(aid, False)
            assert await asyncio.wait_for(task, 3) is False
            assert runtime.permission_mode == "workspace-write"
            assert runtime.pending_approval() is None
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    try:
        asyncio.run(scenario())
    finally:
        db.close()


def test_strict_runtime_records_generated_source_without_approving(agent_home):
    db = Database(agent_home / "strict.db")
    user = UserRepo(db).create("strict-owner", "test-only")["id"]
    manager = SessionManager(TranscriptStore(agent_home / "transcripts"), SessionRepo(db), ApprovalRepo(db),
                             ModelRouter(provider_name="offline"), ToolRegistry())
    meta = manager.session_repo.create(user_id=user, permission_mode="workspace-write")
    runtime = manager.get_runtime(meta["id"], user, strict=True)
    try:
        request = ApprovalRequest(tool_name="fixture", command="{}", reason="requires approval", purpose=PURPOSE,
                                  effects=EFFECTS, purpose_source="system")
        assert asyncio.run(runtime._strict_approver(request)) is False
        rows = db.query_all("SELECT * FROM approvals WHERE session_id=?", (meta["id"],))
        assert len(rows) == 1 and rows[0]["purpose_source"] == "system" and rows[0]["status"] == "denied"
        assert runtime.permission_mode == "workspace-write"
    finally:
        db.close()
