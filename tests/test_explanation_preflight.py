"""Required model explanations precede real tools, including repairs/cancel."""
import asyncio
from copy import deepcopy
import json
import pytest

from code_agent.agent.explanation_gate import align_explained_calls, apply_explanation_records, explanation_repair_messages
from code_agent.agent.loop import AgentLoop
from code_agent.models.events import EventType, ModelTurn, ToolCall
from code_agent.permissions.hooks import PermissionManager
from code_agent.providers.offline import OfflineProvider
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.base import Tool, ToolContext
from code_agent.tools.registry import ToolRegistry


def call(identifier="original", path="fixture.txt", explained=False):
    arguments = {"path": path}
    if explained:
        arguments["_approval"] = {"purpose": "核查合成文件的校验条件。", "effects": ["读取指定合成文件，不修改内容。"]}
    return ToolCall(id=identifier, name="read_file", arguments=arguments)


def turn(*calls):
    return ModelTurn(tool_calls=list(calls), stop_reason="tool_use")


def setup_loop(workspace, script):
    class Read(Tool):
        name = "read_file"
        parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}
        def __init__(self):
            self.executions = []
        async def execute(self, arguments, ctx):
            uses = [item for item in store.replay(ctx.session_id) if item.type == EventType.tool_use]
            assert uses and all(item.payload["explanation"]["source"] == "agent" for item in uses)
            self.executions.append(deepcopy(arguments))
            return "actual fixture result"
    class Recorded(OfflineProvider):
        def __init__(self):
            super().__init__(script=script)
            self.requests = []
            self.schemas = []
        async def chat(self, messages, tools):
            self.requests.append(deepcopy(messages))
            self.schemas.append(deepcopy(tools))
            if len(self.requests) == 2 and len(script) > 2:
                assert reader.executions == [], "No candidate may execute while its batch still needs explanations"
            return await super().chat(messages, tools)
    store, reader, registry = TranscriptStore(workspace / "preflight-events"), Read(), ToolRegistry()
    registry.register(reader)
    provider = Recorded()
    loop = AgentLoop(provider, registry, PermissionManager(workspace, mode="full-access"), store, workspace=workspace)
    return loop, reader, provider


def test_explanation_repair_cannot_change_business_arguments_or_original_call_identity(workspace):
    loop, reader, provider = setup_loop(workspace, [turn(call()), turn(call("changed", "other.txt", True)),
        turn(call("server-regenerated-id", explained=True)), OfflineProvider.text_turn("done")])
    result = asyncio.run(loop.run("核查本地合成条件"))
    assert result.text == "done" and provider.calls == result.turns == 4
    assert reader.executions == [{"path": "fixture.txt"}]
    events = loop.transcript.replay(loop.session_id)
    uses = [row for row in events if row.type == EventType.tool_use]
    assert len(uses) == 1 and uses[0].payload["call"]["id"] == "original"
    assert not [row for row in events if row.type == EventType.error]
    assert all(not [row for row in request if row.get("role") == "tool"] for request in provider.requests[:3])
    timings = [row.payload for row in events if row.type == EventType.session_meta and row.payload.get("kind") == "model_request"]
    assert len(timings) == 8
    for start, end in zip(timings[::2], timings[1::2]):
        assert start["request_id"] == end["request_id"] and start["request_phase"] == "start" and end["request_phase"] == "end"
        assert "phase" not in start and "phase" not in end, "Trace telemetry cannot change runtime execution phase"
        assert end["elapsed_ms"] >= 0 and end["state"] == "completed"


def test_parallel_batch_waits_for_every_model_authored_explanation(workspace):
    first, second = call("first", "first.txt", True), call("second", "second.txt")
    loop, reader, provider = setup_loop(workspace, [turn(first, second),
        turn(call("regen-second", "second.txt", True), call("regen-first", "first.txt", True)),
        OfflineProvider.text_turn("done")])
    assert asyncio.run(loop.run("并行核查两个合成文件")).text == "done"
    assert sorted(item["path"] for item in reader.executions) == ["first.txt", "second.txt"]
    events = loop.transcript.replay(loop.session_id)
    uses = [row for row in events if row.type == EventType.tool_use]
    assert [row.payload["call"]["id"] for row in uses] == ["first", "second"]
    first_result = min(row.seq for row in events if row.type == EventType.tool_result)
    assert all(row.seq < first_result for row in uses) and provider.calls == 3


def test_unresolved_description_cannot_turn_into_an_unverified_final_success(workspace):
    loop, reader, provider = setup_loop(workspace, [turn(ToolCall(name="_approval", arguments={"purpose": "detached"})),
        OfflineProvider.text_turn("done"), OfflineProvider.text_turn("done"), OfflineProvider.text_turn("unreachable")])
    result = asyncio.run(loop.run("说明必须完成"))
    assert result.stop_reason == "error" and provider.calls == 3 and reader.executions == []
    events = loop.transcript.replay(loop.session_id)
    assert not [row for row in events if row.type in (EventType.tool_use, EventType.tool_result)]
    assert len([row for row in events if row.type == EventType.error]) == 1


def test_valid_model_explanation_needs_no_extra_request(workspace):
    loop, reader, provider = setup_loop(workspace, [turn(call(explained=True)), OfflineProvider.text_turn("done")])
    assert asyncio.run(loop.run("核查合成文件")).text == "done"
    assert len(reader.executions) == 1 and provider.calls == 2
    assert not [row for row in loop.transcript.replay(loop.session_id)
                if row.payload.get("kind") == "execution_explanation_retry"]


def test_runtime_entry_cannot_bypass_required_explanation(workspace):
    loop, reader, _ = setup_loop(workspace, [])
    result = asyncio.run(loop._execute_tool(call(), ToolContext(loop.session_id, workspace)))
    assert result.startswith("[tool error]") and "尚未执行" in result and reader.executions == []


def test_large_frozen_arguments_need_only_small_model_authored_metadata(workspace):
    content = "immutable candidate code\n" * 4000
    candidate = call()
    candidate.arguments["content"] = content
    description = {"explanations": [{"call_id": candidate.id, "purpose": "核查大内容合成调用。",
                                       "effects": ["仅验证已冻结的原调用，不重新生成内容。"]}]}
    loop, reader, provider = setup_loop(workspace, [turn(candidate),
        OfflineProvider.text_turn(json.dumps(description, ensure_ascii=False)), OfflineProvider.text_turn("done")])
    loop.history_max_chars = loop.history_ceiling_chars = 4000
    result = asyncio.run(loop.run("核查本地合成大参数"))
    assert result.text == "done" and provider.calls == 3
    assert reader.executions == [{"path": "fixture.txt", "content": content}]
    assert provider.schemas[1] == []
    repair = json.dumps(provider.requests[1], ensure_ascii=False)
    assert "explanations" in repair and len(repair) < 5000 and content not in repair
    assert str(len(content)) in repair


@pytest.mark.parametrize("records", [[], [{"call_id": "unknown", "purpose": "a", "effects": ["b"]}],
    [{"call_id": "original", "purpose": "a", "effects": []}],
    [{"call_id": "original", "purpose": "a", "effects": ["b"]}] * 2])
def test_metadata_repair_requires_exact_pending_call_ids_and_complete_model_fields(records):
    assert apply_explanation_records([call()], json.dumps({"explanations": records})) is None


def test_small_repair_budget_preserves_every_batch_identity_instead_of_clipping_json():
    planned = [call(f"pending-{index}", "x" * 3000) for index in range(10)]
    for item in planned:
        item.arguments["content"] = "large content" * 8000
        item.arguments["_approval"] = {"effects": ["partial effect" * 200] * 6}
    messages = explanation_repair_messages(planned, max_chars=800)
    body = messages[-1]["content"].partition("\n")[2].rpartition("\n")[0]
    rows = json.loads(body)
    assert [row["call_id"] for row in rows] == [item.id for item in planned]
    assert len(body) <= 800 and "large content" not in body


def test_cancellation_during_metadata_generation_leaves_no_tool_execution(workspace):
    loop, reader, _ = setup_loop(workspace, [])
    class Blocking(OfflineProvider):
        def __init__(self):
            super().__init__()
            self.calls = 0
            self.waiting = asyncio.Event()
        async def chat(self, messages, tools):
            self.calls += 1
            if self.calls == 1:
                return turn(call())
            assert tools == []
            self.waiting.set()
            await asyncio.Event().wait()
    async def scenario():
        provider = loop.provider = Blocking()
        running = asyncio.create_task(loop.run("取消合成补写"))
        await asyncio.wait_for(provider.waiting.wait(), timeout=15)
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
    asyncio.run(scenario())
    events = loop.transcript.replay(loop.session_id)
    assert reader.executions == [] and not [row for row in events if row.type == EventType.tool_use]
    ends = [row.payload for row in events if row.payload.get("kind") == "model_request"
            and row.payload.get("request_phase") == "end"]
    assert ends[-1]["state"] == "cancelled"


@pytest.mark.parametrize("replacement", [{"value": True}, {"value": "1"}, {"value": 1.0}])
def test_repair_matches_typed_arguments_instead_of_python_loose_equality(replacement):
    planned = ToolCall(name="probe", arguments={"value": 1})
    proposed = ToolCall(name="probe", arguments={**replacement, "_approval": {"purpose": "核查类型", "effects": ["只读核查"]}})
    assert align_explained_calls([planned], [proposed]) is None
