"""An already running child loop observes its current inherited permissions."""

import asyncio

import pytest

from code_agent.agent.project_team import ProjectTeam
from code_agent.agent.router import ModelRouter
from code_agent.models.events import EventType
from code_agent.providers.offline import OfflineProvider
from code_agent.sessions import manager as manager_mod
from code_agent.sessions.manager import SessionManager
from code_agent.storage.db import ApprovalRepo, Database, ProjectRepo, SessionRepo, TaskRepo, UserRepo
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.builtin import WriteFileTool
from code_agent.tools.registry import ToolRegistry


@pytest.mark.parametrize("task_tree", [False, True])
def test_running_child_rechecks_lead_permission_without_changing_task_tree_policy(agent_home, monkeypatch, task_tree):
    monkeypatch.setattr("code_agent.agent.project_team.settings.permission_mode", lambda: "workspace-write")
    root = agent_home / "project"
    root.mkdir()
    db = Database(agent_home / "team.db")
    user_id = UserRepo(db).create("owner", "test-only")["id"]
    projects = ProjectRepo(db)
    project = projects.create(user_id, "project", str(root), str(root))
    projects.set_flags(project["id"], allow_direct_write=True)
    registry = ToolRegistry()
    registry.register(WriteFileTool())
    manager = SessionManager(
        transcript=TranscriptStore(agent_home / "transcripts"), session_repo=SessionRepo(db),
        approval_repo=ApprovalRepo(db), router=ModelRouter(provider_name="offline"),
        registry=registry, project_repo=projects,
    )
    team = ProjectTeam(manager)
    manager.agent_team = team
    lead = manager.create_project_session(user_id, project["id"], permission_mode="workspace-write")
    tree = "main"
    if task_tree:
        root = agent_home / "isolated"
        root.mkdir()
        task = TaskRepo(db).create(
            project_id=project["id"], user_id=user_id, title="isolated", requirement="work",
            base_branch="main", branch="isolated", worktree=str(root),
        )
        tree = f"task:{task['id']}"
    child = team._create_worker(project, team._member(lead["id"], user_id),
                                tree=tree, role="subagent", title="live permission refresh")
    assert child["role"] == "subagent" and child["node_id"] == ""
    runtime = manager.get_runtime(child["session_id"], user_id)
    approvals = []

    async def reject(request):
        approvals.append(request)
        return False

    runtime._server_approver = reject

    async def verify():
        entered, release = asyncio.Event(), asyncio.Event()

        class PausedProvider(OfflineProvider):
            async def chat(self, messages, tools):
                if self.calls == 1:
                    entered.set()
                    await release.wait()
                return await super().chat(messages, tools)

        provider = PausedProvider(script=[
            OfflineProvider.tool_call_turn("write_file", {"path": "result.txt", "content": "first", "_approval": {
                "purpose": "验证原先可写权限下的第一次写入", "effects": ["在临时 result.txt 写入 first"]}}),
            OfflineProvider.tool_call_turn("write_file", {"path": "result.txt", "content": "second", "_approval": {
                "purpose": "验证 Lead 权限变化在下一次写入前重新检查", "effects": ["尝试把临时 result.txt 更新为 second"]}}),
            OfflineProvider.text_turn("finished"),
        ])
        original_build = runtime._build_loop
        runtime._build_loop = lambda **kwargs: original_build(**{**kwargs, "provider": provider})
        await team.followup(lead["id"], user_id, child["session_id"], "write twice", write_paths=["result.txt"])
        running = team._starts[child["session_id"]]
        try:
            await asyncio.wait_for(entered.wait(), 3)
            assert runtime.permission_mode == "workspace-write"
            assert team.descriptor(child["session_id"])["state"] == "running"
            assert team.descriptor(child["session_id"])["write_paths"] == ["result.txt"]
            assert (root / "result.txt").read_text(encoding="utf-8") == "first"
            manager.set_permission_mode(lead["id"], user_id, "read-only")
            assert runtime.permission_mode == "workspace-write"  # Existing child snapshot stays stale.
            release.set()
            result = await asyncio.wait_for(running, 3)
            # A denied tool result returns to the model; the offline script
            # still finishes its next text turn. The file and approval checks
            # below establish whether that second write was actually allowed.
            assert result.text == "finished" and result.stop_reason == "end_turn"
            assert len(approvals) == (0 if task_tree else 1)
            assert (root / "result.txt").read_text(encoding="utf-8") == ("second" if task_tree else "first")
        finally:
            if not running.done():
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)
            await team.aclose()

    try:
        asyncio.run(verify())
    finally:
        db.close()


@pytest.mark.parametrize("task_tree", [False, True])
def test_full_access_lead_upgrade_releases_only_inherited_child_approval(agent_home, monkeypatch, task_tree):
    monkeypatch.setattr("code_agent.agent.project_team.settings.permission_mode", lambda: "read-only")
    monkeypatch.setattr(manager_mod, "CLOSURE_LIMIT", 0)
    root = agent_home / "approval-project"
    root.mkdir()
    db = Database(agent_home / "approval-team.db")
    user_id = UserRepo(db).create("approval-owner", "test-only")["id"]
    projects = ProjectRepo(db)
    project = projects.create(user_id, "project", str(root), str(root))
    projects.set_flags(project["id"], allow_direct_write=True)
    registry = ToolRegistry()
    registry.register(WriteFileTool())
    manager = SessionManager(
        transcript=TranscriptStore(agent_home / "approval-transcripts"), session_repo=SessionRepo(db),
        approval_repo=ApprovalRepo(db), router=ModelRouter(provider_name="offline"),
        registry=registry, project_repo=projects,
    )
    team = ProjectTeam(manager)
    manager.agent_team = team
    lead = manager.create_project_session(user_id, project["id"], permission_mode="read-only")
    tree = "main"
    if task_tree:
        root = agent_home / "approval-isolated"
        root.mkdir()
        task = TaskRepo(db).create(
            project_id=project["id"], user_id=user_id, title="isolated", requirement="work",
            base_branch="main", branch="isolated", worktree=str(root),
        )
        tree = f"task:{task['id']}"
    child = team._create_worker(project, team._member(lead["id"], user_id),
                                tree=tree, role="subagent", title="waiting child")
    runtime = manager.get_runtime(child["session_id"], user_id)
    queue, events = runtime.subscribe(), []

    async def scenario():
        provider = OfflineProvider(script=[
            OfflineProvider.tool_call_turn("write_file", {"path": "upgraded-child.txt", "content": "resumed", "_approval": {
                "purpose": "验证继承完全权限后继续待审批写入", "effects": ["写入临时 upgraded-child.txt"]}}),
            OfflineProvider.text_turn("finished"),
        ])
        original_build = runtime._build_loop
        runtime._build_loop = lambda **kwargs: original_build(**{**kwargs, "provider": provider})
        await team.followup(lead["id"], user_id, child["session_id"], "write one file", write_paths=["upgraded-child.txt"])
        running = team._starts[child["session_id"]]
        try:
            async with asyncio.timeout(3):
                while True:
                    event = await queue.get()
                    events.append(event)
                    if event.type == EventType.approval_request and event.payload.get("approval_id"):
                        request = event.payload
                        break
            assert not (root / "upgraded-child.txt").exists()
            manager.set_permission_mode(lead["id"], user_id, "full-access")
            if task_tree:
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert team.effective_permission(child["session_id"], user_id) == "read-only"
                assert runtime.pending_approval()["approval_id"] == request["approval_id"]
                assert not running.done()
                assert runtime.decide_approval(request["approval_id"], False)
            else:
                assert team.effective_permission(child["session_id"], user_id) == "full-access"
            await asyncio.wait_for(running, 3)
            while not queue.empty():
                events.append(queue.get_nowait())
            assert (root / "upgraded-child.txt").exists() is (not task_tree)
            if not task_tree:
                assert (root / "upgraded-child.txt").read_text(encoding="utf-8") == "resumed"
            decision = [event.payload for event in events if event.type == EventType.approval_decided
                        and event.payload.get("approval_id") == request["approval_id"]][-1]
            assert decision["approved"] is (not task_tree)
            assert runtime.pending_approval() is None
            assert not runtime.approval_repo.pending_for_session(runtime.session_id)
        finally:
            if not running.done():
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)
            await team.aclose()

    try:
        asyncio.run(scenario())
    finally:
        db.close()
