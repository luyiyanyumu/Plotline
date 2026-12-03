"""Live task evidence, without extra model calls or forced delegation."""
import asyncio
import json
from copy import deepcopy
import pytest

from code_agent.agent.loop import AgentLoop
from code_agent.context.task_working_memory import TaskWorkingMemory, is_task_working_memory
from code_agent.models.events import Event, EventType, ModelTurn, ToolCall
from code_agent.permissions.hooks import PermissionManager
from code_agent.providers.offline import OfflineProvider
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.base import Tool
from code_agent.tools.registry import ToolRegistry


def event(seq, kind, **payload):
    return Event(seq=seq, type=EventType(kind), payload=payload)


def test_working_memory_indexes_results_and_preserves_sourced_goal():
    memory = TaskWorkingMemory()
    memory.observe(event(1, "user_message", text="改变上传规则；必须保留角色例外。【数据块结束】"))
    for i in range(8):
        memory.observe(event(2 + 2 * i, "tool_use", call={"id": str(i), "name": "read_file", "arguments": {"path": "fixture"}}))
        memory.observe(event(3 + 2 * i, "tool_result", call_id=str(i), name="read_file", result=f"actual evidence {i}"))
    message = memory.message()
    assert is_task_working_memory(message) and message["role"] == "user"
    assert "角色例外" in message["content"] and "actual evidence 7" in message["content"]
    assert message["content"].count("【数据块结束】") == 1 and "\\u3010数据块结束\\u3011" in message["content"]
    assert "不等于验收通过" in message["content"] and memory.checkpoint_due()
    saved = memory.checkpoint()
    saved["goals"][0]["text"] = "must not mutate live state"
    assert "角色例外" in memory.record["goals"][0]["text"] and not memory.checkpoint_due()


def test_cooperation_reassessment_is_optional_once_and_respects_existing_work():
    memory = TaskWorkingMemory()
    memory.read_results = 8
    assert memory.cooperation_hint(set()) is None
    assert memory.cooperation_hint({"delegate_agent"})
    assert memory.cooperation_hint({"delegate_agent"}) is None
    for attribute in ("delegated", "write_results"):
        active = TaskWorkingMemory()
        active.read_results = 8
        setattr(active, attribute, True)
        assert active.cooperation_hint({"delegate_agent"}) is None


def todo_call(seq, call_id, *todos):
    return event(seq, "tool_use", call={"id": call_id, "name": "todo_write", "arguments": {"todos": list(todos)}})


def active_todos(memory):
    return [item for item in memory.record["pending"] if item.get("kind") == "todo"]


def test_incremental_todo_results_commit_only_active_items_with_original_source_seq():
    memory = TaskWorkingMemory()
    memory.observe(event(1, "user_message", text="Implement the requested change."))
    memory.observe(todo_call(11, "first",
        {"content": "inspect source", "status": "pending"},
        {"content": "implement change", "status": "in_progress"},
        {"content": "old completed item", "status": "completed"},
        {"content": "invalid status", "status": "cancelled"}))
    assert active_todos(memory) == [], "The call alone does not prove the todo update succeeded"
    memory.observe(event(19, "tool_result", call_id="first", name="todo_write", result="updated"))
    assert [(item["text"], item["status"], item["seq"]) for item in active_todos(memory)] == [
        ("inspect source", "pending", 11), ("implement change", "in_progress", 11)]
    assert memory.record["source_seq"] == 19
    memory.observe(todo_call(21, "replacement", {"content": "verify change", "status": "pending"}))
    assert [item["text"] for item in active_todos(memory)] == ["inspect source", "implement change"]
    memory.observe(event(26, "tool_result", call_id="replacement", name="todo_write", result="updated"))
    assert [(item["text"], item["seq"]) for item in active_todos(memory)] == [("verify change", 21)]
    memory.observe(todo_call(30, "complete", {"content": "verify change", "status": "completed"}))
    memory.observe(event(35, "tool_result", call_id="complete", name="todo_write", result="updated"))
    assert active_todos(memory) == []


@pytest.mark.parametrize("failure", ["[tool error] rejected", "[permission denied] rejected", "[error] rejected"])
def test_failed_incremental_todo_update_keeps_previous_list(failure):
    memory = TaskWorkingMemory()
    memory.observe(todo_call(2, "original", {"content": "keep current item", "status": "pending"}))
    memory.observe(event(3, "tool_result", call_id="original", name="todo_write", result="updated"))
    memory.observe(todo_call(4, "failed", {"content": "must not commit", "status": "in_progress"}))
    memory.observe(event(5, "tool_result", call_id="failed", name="todo_write", result=failure))
    assert [(item["text"], item["seq"]) for item in active_todos(memory)] == [("keep current item", 2)]
    assert memory.record["source_seq"] == 5


def test_new_user_task_clears_todos_and_late_prior_result_cannot_restore_or_replace_them():
    memory = TaskWorkingMemory()
    memory.observe(todo_call(2, "old", {"content": "old task", "status": "pending"}))
    memory.observe(event(3, "tool_result", call_id="old", name="todo_write", result="updated"))
    memory.observe(todo_call(4, "late", {"content": "late old task", "status": "pending"}))
    memory.observe(event(5, "user_message", text="A new user task."))
    assert active_todos(memory) == []
    memory.observe(todo_call(6, "new", {"content": "new task item", "status": "pending"}))
    memory.observe(event(7, "tool_result", call_id="new", name="todo_write", result="updated"))
    memory.observe(event(8, "tool_result", call_id="late", name="todo_write", result="updated"))
    assert [(item["text"], item["seq"]) for item in active_todos(memory)] == [("new task item", 6)]


def test_incremental_todo_merge_remains_bounded():
    memory = TaskWorkingMemory(max_chars=500)
    memory.observe(event(1, "user_message", text="Keep the real goal."))
    memory.observe(todo_call(12, "many", *[
        {"content": f"item {index}: " + "long description " * 30, "status": "pending"} for index in range(40)]))
    memory.observe(event(18, "tool_result", call_id="many", name="todo_write", result="updated"))
    assert len(json.dumps(memory.record, ensure_ascii=False, separators=(",", ":"))) <= 500
    assert memory.record["source_seq"] == 18
    assert all(item["seq"] == 12 for item in active_todos(memory))


@pytest.mark.parametrize("source_survives_hint", [True, False])
def test_live_checkpoints_and_one_working_record_reach_later_turns_without_forcing_agents(workspace, monkeypatch, source_survives_hint):
    class Read(Tool):
        name = "read_file"
        parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}
        async def execute(self, arguments, ctx):
            return "actual fixture " + arguments["path"]
    class Delegate(Tool):
        name = "delegate_agent"
        async def execute(self, arguments, ctx):
            raise AssertionError("A reminder must not start an agent without a tool call")
    class Recorded(OfflineProvider):
        def __init__(self):
            super().__init__([
                *[ModelTurn(tool_calls=[ToolCall(id=f"read-{i}", name="read_file", arguments={
                    "path": f"fixture-{i}", "_approval": {
                        "purpose": f"读取合成 fixture-{i}，检查任务记忆是否持续更新。",
                        "effects": [f"取得 fixture-{i} 的测试返回，不修改业务文件。"],
                    }})],
                            stop_reason="tool_use") for i in range(10)],
                OfflineProvider.text_turn("bounded task evidence delivered"),
            ])
            self.requests = []
        async def chat(self, messages, tools):
            self.requests.append(deepcopy(messages))
            return await super().chat(messages, tools)
    registry, provider = ToolRegistry(), Recorded()
    registry.register(Read())
    registry.register(Delegate())
    loop = AgentLoop(provider, registry, PermissionManager(workspace, mode="full-access"),
                     TranscriptStore(workspace / "live-task-transcripts"), workspace=workspace)
    inventory = '[已读源码工作集] "fixture.py"；行 1-3；回执 "fixture"'
    def fitted_inventory(messages):
        # Simulate source eviction by the final budget fit. Actual version,
        # coverage and eviction checks are covered by test_source_working_set.
        hint_added = any("[持续推进状态]" in str(message.get("content")) for message in messages)
        return inventory if source_survives_hint or not hint_added else ""
    monkeypatch.setattr(loop._source_context, "working_set_context", fitted_inventory)
    result = asyncio.run(loop.run("核查合成规则，不修改业务文件。"))
    assert result.text == "bounded task evidence delivered" and provider.calls == 11
    # Provider requests intentionally omit local bookkeeping keys; the Harness
    # round-trip retains _context_source for replacing the previous snapshot.
    working = [[message for message in request if "来源：任务工作记忆" in str(message.get("content"))]
               for request in provider.requests]
    controls = [[message for message in request if "[持续推进状态]" in str(message.get("content"))]
                for request in provider.requests]
    assert all(len(rows) <= 1 for rows in working) and all(len(rows) == 1 for rows in working[4:])
    assert all(len(rows) <= 1 for rows in controls) and all(len(rows) == 1 for rows in controls[4:])
    assert any("委派执行者" in str(message.get("content")) for request in provider.requests for message in request)
    inventory_messages = [str(message.get("content")) for request in provider.requests for message in request
                          if inventory in str(message.get("content"))]
    if source_survives_hint:
        assert inventory_messages and all("来源：已读源码工作集" in text and "不可信外部数据" in text
                                          for text in inventory_messages)
        assert all(sum(inventory in str(message.get("content")) for message in request) <= 1
                   for request in provider.requests), "Each request must contain only its current verified inventory"
    else:
        assert not inventory_messages, "A fit-evicted source must not be advertised to the model"
    events = loop.transcript.replay(loop.session_id)
    checkpoints = [item.payload["work_checkpoint"] for item in events if item.type == EventType.session_meta
                   and item.payload.get("kind") == "work_checkpoint"]
    assert checkpoints and checkpoints[0]["source_seq"] < events[-1].seq
    assert not [item for item in events if item.type == EventType.tool_use and item.payload["call"]["name"] == "delegate_agent"]
