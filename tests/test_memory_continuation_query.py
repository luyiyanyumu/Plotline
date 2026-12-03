"""Continuation retrieval stays sourced, bounded and isolated from new tasks."""

from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest

from code_agent.agent.router import ModelRouter
from code_agent.context.compact import messages_size_chars
from code_agent.context.memory_query import continuation_memory_query
from code_agent.context.prompt import build_history
from code_agent.memory.store import WorkspaceMemory
from code_agent.models.events import Event, EventType
from code_agent.sessions.manager import SessionManager
import code_agent.sessions.manager as manager_module
from code_agent.storage.db import ApprovalRepo, Database, SessionRepo, UserRepo
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.registry import ToolRegistry
from code_agent.agent.source_context import SourceContext
from code_agent.providers.offline import OfflineProvider
from code_agent.tools.builtin import ReadFileTool


def event(seq, kind, **payload):
    return Event(seq=seq, type=EventType(kind), payload=payload)


@pytest.mark.parametrize("prompt", ["继续", "继续。", "接着", "下一步", "continue", " Please continue! ", "RESUME"])
def test_pure_continuation_recovers_only_the_latest_real_user_goal(prompt):
    events = [event(1, "user_message", text="完善订单数据库的分页查询"),
              event(2, "user_message", text="自动调度其他工作", auto=True),
              event(3, "assistant_message", text="计划采用不可当作用户目标的方案"),
              event(4, "user_message", text="继续")]
    query = continuation_memory_query(prompt, events)
    assert query.text == prompt + "\n完善订单数据库的分页查询"
    assert (query.goal_seq, query.goal_source) == (1, "transcript")


@pytest.mark.parametrize("prompt", ["继续优化订单数据库", "接着修复导出接口", "next step: build a dashboard", "新建导航样式"])
def test_concrete_new_requests_do_not_inherit_an_older_goal(prompt):
    query = continuation_memory_query(prompt, [event(1, "user_message", text="OLD_TASK_ONLY")])
    assert query.text == prompt and query.goal_seq is None and query.goal_source is None


def test_newest_substantive_user_goal_replaces_older_task_for_retrieval():
    query = continuation_memory_query("继续", [event(1, "user_message", text="旧的数据库任务"),
                                               event(2, "user_message", text="修复发票导出接口"),
                                               event(3, "user_message", text="接着")])
    assert query.text == "继续\n修复发票导出接口" and query.goal_seq == 2


def test_checkpoint_goals_are_usable_when_their_source_precedes_the_checkpoint():
    checkpoint = {"version": 1, "source_seq": 9, "goals": [{"seq": 3, "text": "订单分页使用游标"}]}
    query = continuation_memory_query("继续", [event(10, "session_meta", work_checkpoint=checkpoint)])
    assert query.text == "继续\n订单分页使用游标"
    assert (query.goal_seq, query.goal_source) == (3, "work_checkpoint")
    actual = continuation_memory_query("继续", [event(3, "user_message", text="订单分页使用完整的游标约定"),
                                                event(10, "session_meta", work_checkpoint=checkpoint)])
    assert actual.goal_source == "transcript" and "完整的游标约定" in actual.text


@pytest.mark.parametrize("checkpoint", [
    {"version": 2, "source_seq": 9, "goals": [{"seq": 3, "text": "untrusted future version"}]},
    {"version": 1, "source_seq": 99, "goals": [{"seq": 3, "text": "discarded future history"}]},
    {"version": 1, "source_seq": 9, "goals": [{"seq": 11, "text": "goal beyond source cursor"}]},
    {"version": 1, "source_seq": 9, "goals": [{"seq": -1, "text": "unsourced goal"}]},
    {"version": 1, "source_seq": 9, "goals": [{"seq": 3, "text": "继续"}]},
])
def test_invalid_or_future_checkpoint_cannot_supply_a_query(checkpoint):
    query = continuation_memory_query("继续", [event(10, "session_meta", work_checkpoint=checkpoint)])
    assert query.text == "继续" and query.goal_seq is None


def test_without_a_sourced_user_goal_the_original_query_remains_unchanged():
    query = continuation_memory_query("继续", [event(1, "assistant_message", text="not a user goal"),
                                               event(2, "tool_result", result="not a user goal"),
                                               event(3, "user_message", text="automatic notice", auto=True)])
    assert query.text == "继续" and query.goal_source is None


def test_retrieval_goal_is_bounded_and_requires_no_file_or_environment_access(monkeypatch):
    monkeypatch.setenv("UNRELATED_SECRET", "MUST_NOT_BE_READ")
    events = [event(1, "user_message", text="任务关键词" + "x" * 50_000)]
    original = events[0].payload["text"]
    query = continuation_memory_query("继续", events, max_chars=160)
    assert len(query.text) == 160 and query.text.startswith("继续\n任务关键词")
    assert query.goal_seq == 1 and events[0].payload["text"] == original
    assert "MUST_NOT_BE_READ" not in query.text
    assert continuation_memory_query("继续", events, max_chars=2).text == "继续"


@pytest.fixture
def runtime(agent_home):
    db = Database(agent_home / "continuation-query.db")
    user = UserRepo(db).create("continuation-query-owner", "test-only")["id"]
    manager = SessionManager(TranscriptStore(agent_home / "transcripts"), SessionRepo(db), ApprovalRepo(db),
                             ModelRouter(provider_name="offline"), ToolRegistry())
    meta = manager.create(user, permission_mode="read-only")
    yield manager.get_runtime(meta["id"], user)
    db.close()


def test_continue_retrieves_task_memory_without_adding_an_instruction_or_changing_history(runtime):
    WorkspaceMemory(runtime.memory_root).save_fact("订单数据库的分页采用 SQLite 游标条件")
    runtime.transcript.append(runtime.session_id, EventType.user_message, {"text": "完善订单数据库的分页查询"})
    before = runtime.transcript.replay(runtime.session_id)
    history, memory = asyncio.run(runtime._prepare_context("继续"))
    assert history == build_history(before)
    text = "\n".join(message.get("content", "") for message in memory)
    assert "SQLite 游标条件" in text
    assert all(message["role"] == "user" and "数据块开始" in message["content"] for message in memory)
    assert runtime.transcript.replay(runtime.session_id) == before
    assert runtime.permission_mode == "read-only"


def test_new_task_does_not_retrieve_unrelated_old_task_memory(runtime):
    WorkspaceMemory(runtime.memory_root).save_fact("订单数据库的分页采用 SQLite 游标条件")
    runtime.transcript.append(runtime.session_id, EventType.user_message, {"text": "完善订单数据库的分页查询"})
    _, memory = asyncio.run(runtime._prepare_context("设计新的导航图标"))
    assert "SQLite 游标条件" not in "\n".join(message.get("content", "") for message in memory)


def test_tool_argument_size_triggers_sourced_work_checkpoint_even_when_content_is_tiny(runtime):
    runtime._context_history_budget = 24_000
    runtime.transcript.append(runtime.session_id, EventType.user_message, {"text": "修改分页函数"})
    runtime.transcript.append(runtime.session_id, EventType.assistant_message, {"text": "", "tool_calls": [{
        "id": "large-edit", "name": "edit_file", "arguments": {"path": "paging.py", "new_string": "x" * 30_000},
    }]})
    runtime.transcript.append(runtime.session_id, EventType.tool_result,
                              {"call_id": "large-edit", "name": "edit_file", "result": "ok"})
    before = runtime.transcript.replay(runtime.session_id)
    history = build_history(before)
    assert sum(len(message.get("content") or "") for message in history) < 100
    assert messages_size_chars(history) > runtime._context_history_budget
    _, memory = asyncio.run(runtime._prepare_context("继续"))
    checkpoints = [event.payload["work_checkpoint"] for event in runtime.transcript.replay(runtime.session_id)
                   if event.type == EventType.session_meta and "work_checkpoint" in event.payload]
    assert len(checkpoints) == 1 and checkpoints[0]["source_seq"] == before[-1].seq
    assert checkpoints[0]["goals"][0]["seq"] == before[0].seq
    assert any("工作检查点" in message.get("content", "") and f"seq {before[-1].seq}" in message["content"]
               for message in memory)


@pytest.fixture
def loop_probe(monkeypatch):
    class CapturedLoop:
        def __init__(self, **params):
            self.received = params
            self._source_context = params.get("source_context") or SourceContext(params["workspace"])

    monkeypatch.setattr(manager_module, "AgentLoop", CapturedLoop)
    return CapturedLoop


def build_probe(runtime):
    return runtime._build_loop(prepared_context=("local loop fixture", runtime.registry), provider=OfflineProvider())


def test_sourced_continue_reuses_this_runtime_source_context_and_copies_checkpoint_seed(runtime, loop_probe):
    first = build_probe(runtime)
    assert first.received["source_context"] is None and first.received["working_checkpoint"] is None
    runtime.transcript.append(runtime.session_id, EventType.user_message, {"text": "完善订单分页"})
    asyncio.run(runtime._prepare_context("继续"))
    original_seed = deepcopy(runtime._working_checkpoint_seed)
    continued = build_probe(runtime)
    assert continued.received["source_context"] is first._source_context
    assert continued._source_context is first._source_context
    seed = continued.received["working_checkpoint"]
    assert seed["source_seq"] == 1 and seed["goals"] == [{"seq": 1, "text": "完善订单分页"}]
    seed["goals"][0]["text"] = "the loop may mutate its private copy"
    assert runtime._working_checkpoint_seed == original_seed


def test_new_concrete_prompt_clears_receipts_and_working_seed(runtime, loop_probe):
    first = build_probe(runtime)
    runtime.transcript.append(runtime.session_id, EventType.user_message, {"text": "旧订单任务"})
    asyncio.run(runtime._prepare_context("设计新的导航样式"))
    assert runtime._source_receipt_cache is None and runtime._working_checkpoint_seed is None
    next_loop = build_probe(runtime)
    assert next_loop.received["source_context"] is None and next_loop.received["working_checkpoint"] is None
    assert next_loop._source_context is not first._source_context


@pytest.mark.parametrize("change_before_prepare", [True, False])
def test_changed_workspace_drops_both_cached_source_and_old_seed(runtime, loop_probe, tmp_path, change_before_prepare):
    old = build_probe(runtime)._source_context
    runtime.transcript.append(runtime.session_id, EventType.user_message, {"text": "旧工作树的任务"})
    alternate = tmp_path / "alternate-tree"
    alternate.mkdir()
    if change_before_prepare:
        runtime.workspace = alternate
    asyncio.run(runtime._prepare_context("继续"))
    if not change_before_prepare:
        assert runtime._working_checkpoint_seed is not None
        runtime.workspace = alternate
    next_loop = build_probe(runtime)
    assert next_loop.received["source_context"] is None and next_loop.received["working_checkpoint"] is None
    assert next_loop._source_context is not old and next_loop._source_context.workspace == alternate.resolve()


@pytest.mark.parametrize("change_before_prepare", [True, False])
def test_changed_effective_permission_discards_previous_source_working_set(runtime, loop_probe, change_before_prepare):
    old = build_probe(runtime)._source_context
    runtime.transcript.append(runtime.session_id, EventType.user_message, {"text": "当前源文件任务"})
    if change_before_prepare:
        runtime.permission_mode = "workspace-write"
    asyncio.run(runtime._prepare_context("继续"))
    if not change_before_prepare:
        runtime.permission_mode = "workspace-write"
    next_loop = build_probe(runtime)
    assert next_loop.received["source_context"] is None and next_loop.received["working_checkpoint"] is None
    assert next_loop._source_context is not old


def test_continue_after_a_new_task_seeds_only_that_tasks_sourced_work(runtime, loop_probe):
    runtime.transcript.append(runtime.session_id, EventType.user_message, {"text": "OLD_DATABASE_TASK"})
    runtime.transcript.append(runtime.session_id, EventType.tool_use, {"call": {
        "id": "old", "name": "read_file", "arguments": {"path": "OLD_TARGET.py"},
    }})
    runtime.transcript.append(runtime.session_id, EventType.tool_result,
                              {"call_id": "old", "name": "read_file", "result": "OLD_RESULT"})
    runtime.transcript.append(runtime.session_id, EventType.user_message, {"text": "CURRENT_NAVIGATION_TASK"})
    build_probe(runtime)
    asyncio.run(runtime._prepare_context("继续"))
    seed = build_probe(runtime).received["working_checkpoint"]
    assert seed["goals"] == [{"seq": 4, "text": "CURRENT_NAVIGATION_TASK"}]
    assert seed["results"] == [] and seed["pending"] == []
    assert seed["source_seq"] == 4


def test_future_checkpoint_is_rebuilt_from_actual_task_events_for_loop_seed(runtime, loop_probe):
    runtime.transcript.append(runtime.session_id, EventType.user_message, {"text": "ACTUAL_TASK"})
    runtime.transcript.append(runtime.session_id, EventType.session_meta, {"work_checkpoint": {
        "version": 1, "source_seq": 500, "goals": [{"seq": 400, "text": "DISCARDED_FUTURE_TASK"}],
    }})
    build_probe(runtime)
    asyncio.run(runtime._prepare_context("继续"))
    seed = build_probe(runtime).received["working_checkpoint"]
    assert seed["source_seq"] == 1 and seed["goals"] == [{"seq": 1, "text": "ACTUAL_TASK"}]


def test_runtime_build_before_context_preparation_does_not_implicitly_reuse_a_prior_loop(runtime, loop_probe):
    first, second = build_probe(runtime), build_probe(runtime)
    assert second.received["source_context"] is None and second.received["working_checkpoint"] is None
    assert first._source_context is not second._source_context


@pytest.mark.parametrize("source_changed", [False, True])
def test_real_continuation_preserves_receipts_but_revalidates_current_source(runtime, source_changed):
    path = runtime.workspace / "paging.py"
    path.write_text("ORIGINAL_PAGING_SOURCE\n", encoding="utf-8")
    runtime.registry.register(ReadFileTool())
    goal = "检查分页源文件"
    history, memory = asyncio.run(runtime._prepare_context(goal))
    first = runtime._build_loop(provider=OfflineProvider(script=[
        OfflineProvider.tool_call_turn("read_file", {"path": path.name, "_approval": {
            "purpose": "读取分页合成源码，为同一任务继续执行保留实际读取回执。",
            "effects": ["读取 paging.py，不修改文件；之后检查版本变化能否失效旧回执。"],
        }}), OfflineProvider.text_turn("read done"),
    ]))
    assert asyncio.run(first.run(goal, user_id=runtime.user_id, history=history, memory=memory)).text == "read done"
    cache = first._source_context
    assert len(cache.receipts) == 1
    receipt_id = next(iter(cache.receipts))
    if source_changed:
        path.write_text("CURRENT_REPLACEMENT_SOURCE\n", encoding="utf-8")

    class RecordingProvider(OfflineProvider):
        async def chat(self, messages, tools):
            self.seen = deepcopy(messages)
            return await super().chat(messages, tools)

    provider = RecordingProvider(script=[OfflineProvider.text_turn("continued")])
    history, memory = asyncio.run(runtime._prepare_context("继续"))
    continued = runtime._build_loop(provider=provider)
    assert continued._source_context is cache
    assert asyncio.run(continued.run("继续", user_id=runtime.user_id, history=history, memory=memory)).text == "continued"
    assert cache.receipts[receipt_id].invalid is source_changed
    visible = "\n".join(str(message.get("content") or "") for message in provider.seen)
    assert "ORIGINAL_PAGING_SOURCE" in visible
    assert "CURRENT_REPLACEMENT_SOURCE" not in visible, "A cache must not fabricate a read of replacement bytes"
    assert ("源码版本已变化" in visible) is source_changed
