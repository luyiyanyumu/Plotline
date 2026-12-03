"""Actual Harness integration for isolated, incremental metadata recovery."""
import asyncio
from copy import deepcopy
import json

from code_agent.agent.loop import AgentLoop
from code_agent.context.safety import _DATA_START, _DATA_END
from code_agent.models.events import EventType, ToolCall, ModelTurn
from code_agent.permissions.hooks import PermissionManager
from code_agent.providers.offline import OfflineProvider
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.base import Tool
from code_agent.tools.registry import ToolRegistry


def action(identifier):
    return ToolCall(id=identifier, name="probe", arguments={"path": identifier + ".py"})


def declarations(*ids, prefix=""):
    return OfflineProvider.text_turn(prefix + json.dumps({"summary": "公开操作说明", "explanations": [
        {"call_id": identifier, "_approval": {"purpose": "核查 " + identifier + " 的合成规则。",
                                               "effects": ["读取本地合成夹具，不修改真实业务。"]}}
        for identifier in ids]}, ensure_ascii=False))


def fixture_loop(workspace, script):
    class Probe(Tool):
        name = "probe"
        parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}
        def __init__(self):
            self.executed = []
        async def execute(self, arguments, ctx):
            self.executed.append(deepcopy(arguments))
            return "actual fixture evidence"
    class Recording(OfflineProvider):
        def __init__(self):
            super().__init__(script=script)
            self.requests = []
        async def chat(self, messages, tools):
            self.requests.append(deepcopy(messages))
            if len(self.requests) in (2, 3):
                assert tool.executed == [], "Partial explanations cannot release any tool in the batch"
                assert tools == []
            return await super().chat(messages, tools)
    tool, provider, registry = Probe(), Recording(), ToolRegistry()
    registry.register(tool)
    loop = AgentLoop(provider, registry, PermissionManager(workspace, mode="full-access"),
                     TranscriptStore(workspace / "repair-flow-events"), workspace=workspace)
    return loop, tool, provider


def pending_ids(request):
    payload = next(message["content"] for message in reversed(request)
                   if isinstance(message.get("content"), str) and message["content"].startswith(_DATA_START))
    rows = json.loads(payload.partition("\n")[2].rpartition("\n" + _DATA_END)[0])
    return [row["call_id"] for row in rows]


def test_partial_model_declarations_accumulate_and_only_remaining_ids_are_requested(workspace):
    loop, tool, provider = fixture_loop(workspace, [
        ModelTurn(tool_calls=[action("first"), action("second")], stop_reason="tool_use"),
        declarations("first", prefix="说明如下：\n"), declarations("second"), OfflineProvider.text_turn("done"),
    ])
    result = asyncio.run(loop.run("核查两个合成规则；必须保留角色例外。"))
    assert result.text == "done" and provider.calls == 4
    assert pending_ids(provider.requests[1]) == ["first", "second"]
    assert pending_ids(provider.requests[2]) == ["second"]
    assert "尚未覆盖全部待补调用" in json.dumps(provider.requests[2], ensure_ascii=False)
    assert sorted(item["path"] for item in tool.executed) == ["first.py", "second.py"]
    events = loop.transcript.replay(loop.session_id)
    checks = [row.payload for row in events if row.payload.get("kind") == "execution_explanation_validation"]
    assert [item["result"] for item in checks] == ["partial", "complete"]
    assert checks[0]["accepted_count"] == 1
    assert not [row for row in events if row.type == EventType.error]


def test_metadata_context_drops_big_tool_history_but_keeps_goal_protocol_and_identifiers(workspace):
    loop, tool, provider = fixture_loop(workspace, [
        ModelTurn(tool_calls=[action("frozen")], stop_reason="tool_use"),
        declarations("frozen"), OfflineProvider.text_turn("done"),
    ])
    # This case needs only one repair; do not treat the final answer as a repair.
    original_chat = provider.chat
    async def chat(messages, tools):
        if provider.calls == 2:
            return await OfflineProvider.chat(provider, messages, tools)
        return await original_chat(messages, tools)
    provider.chat = chat
    loop.history_max_chars = loop.history_ceiling_chars = 6000
    marker = "DO_NOT_RESEND_LONG_SOURCE"
    history = [{"role": "user", "content": "原用户目标：保留角色例外，核查校验规则。"},
               {"role": "assistant", "content": None, "tool_calls": [{"id": "old-read", "type": "function",
                 "function": {"name": "read_file", "arguments": '{"path":"source.py"}'}}]},
               {"role": "tool", "tool_call_id": "old-read", "content": marker + "x" * 40_000}]
    assert asyncio.run(loop.run("继续", history=history)).text == "done"
    repair = provider.requests[1]
    text = json.dumps(repair, ensure_ascii=False)
    assert marker not in text and all(message["role"] != "tool" for message in repair)
    assert "保留角色例外" in text and "当前请求仅为执行前说明补写" in text
    assert pending_ids(repair) == ["frozen"] and tool.executed == [{"path": "frozen.py"}]


def test_final_error_records_safe_specific_rejection_instead_of_only_generic_three_attempts(workspace):
    loop, tool, provider = fixture_loop(workspace, [ModelTurn(tool_calls=[action("frozen")], stop_reason="tool_use"),
        OfflineProvider.text_turn("PUBLIC_BAD_FORMAT_SENTINEL"), OfflineProvider.text_turn("PUBLIC_BAD_FORMAT_SENTINEL")])
    result = asyncio.run(loop.run("核查合成规则"))
    assert result.stop_reason == "error" and tool.executed == [] and provider.calls == 3
    assert "JSON" in result.text
    assert "说明不是可解析的单一 JSON 对象" in json.dumps(provider.requests[2], ensure_ascii=False)
    events = loop.transcript.replay(loop.session_id)
    error = next(row for row in events if row.type == EventType.error)
    assert error.payload["explanation_diagnostics"]["reason"] == "invalid_json"
    assert "PUBLIC_BAD_FORMAT_SENTINEL" not in json.dumps([row.model_dump(mode="json") for row in events])


def test_unexplained_repeated_call_is_not_misreported_as_a_business_argument_change(workspace):
    loop, tool, provider = fixture_loop(workspace, [ModelTurn(tool_calls=[action("frozen")], stop_reason="tool_use")
                                                    for _ in range(3)])
    result = asyncio.run(loop.run("核查合成规则"))
    assert result.stop_reason == "error" and tool.executed == [] and provider.calls == 3
    error = next(row for row in loop.transcript.replay(loop.session_id) if row.type == EventType.error)
    assert error.payload["explanation_diagnostics"]["reason"] == "missing_metadata"
    assert "业务参数" not in result.text
