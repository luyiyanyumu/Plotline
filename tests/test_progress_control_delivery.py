"""Action reassessment is actually delivered, rather than evicted by source."""
import asyncio
from copy import deepcopy
import json

from code_agent.agent.loop import AgentLoop
from code_agent.agent.source_context import SourceContext
from code_agent.models.events import EventType, ToolCall, ModelTurn
from code_agent.permissions.hooks import PermissionManager
from code_agent.providers.offline import OfflineProvider
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.base import Tool, ToolContext
from code_agent.tools.builtin import ReadFileTool
from code_agent.tools.registry import ToolRegistry


def test_source_preservation_cannot_evict_the_current_progress_control(workspace):
    (workspace / "source.py").write_text("line = 1\n" * 600, encoding="utf-8")
    source = SourceContext(workspace)
    call = ToolCall(id="native-read", name="read_file", arguments={"path": "source.py"})
    before = source.begin(call)
    result = asyncio.run(ReadFileTool().execute(call.arguments, ToolContext("control-fixture", workspace)))
    source.capture(call, result, before)
    source.delivered(call.id, str(result))
    control = "[执行重评估] 复用已取得证据，推进当前未完成动作。" * 20
    messages = [{"role": "user", "content": "实现合成变更，保留角色例外。"},
                {"role": "assistant", "content": None, "tool_calls": [{"id": call.id, "type": "function",
                 "function": {"name": call.name, "arguments": json.dumps(call.arguments)}}]},
                {"role": "tool", "tool_call_id": call.id, "content": str(result)},
                {"role": "user", "content": control, "_context_source": "execution_progress"}]
    fitted = source.fit(messages, max_chars=4000)
    assert any(message.get("content") == control for message in fitted)
    assert all(message.get("content") != str(result) for message in fitted if message.get("role") == "tool")
    assert messages[-1]["content"] == control


def test_repeated_unknown_shell_activity_keeps_one_current_action_state_per_request(workspace):
    class Shell(Tool):
        name = "bash"
        parameters = {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}
        async def execute(self, arguments, ctx):
            return "exit_code=0\nidentical fixture git output\n"
    class Recorded(OfflineProvider):
        def __init__(self):
            explanation = {"purpose": "核查合成工作树状态。", "effects": ["返回测试夹具状态，不执行真实Shell。"]}
            super().__init__([*[ModelTurn(tool_calls=[ToolCall(id=f"query-{index}", name="bash", arguments={
                "command": "git status | head -30", "_approval": explanation})], stop_reason="tool_use")
                for index in range(10)], OfflineProvider.text_turn("fixture done")])
            self.requests = []
        async def chat(self, messages, tools):
            self.requests.append(deepcopy(messages))
            return await super().chat(messages, tools)
    registry, provider = ToolRegistry(), Recorded()
    registry.register(Shell())
    loop = AgentLoop(provider, registry, PermissionManager(workspace, mode="full-access"),
                     TranscriptStore(workspace / "progress-control-events"), workspace=workspace)
    assert asyncio.run(loop.run("实现合成需求，定位后修改并验证。 ")).text == "fixture done"
    reminders = [event.payload for event in loop.transcript.replay(loop.session_id)
                 if event.type == EventType.session_meta and event.payload.get("kind") == "source_read_reminder"]
    assert len(reminders) >= 2 and all(reminder["delivered_to_model"] is True for reminder in reminders)
    controls = [[message for message in request if "[持续推进状态]" in str(message.get("content"))]
                for request in provider.requests]
    assert all(len(rows) <= 1 for rows in controls)
    assert all(len(rows) == 1 for rows in controls[4:])
    assert any("阶段 1/3" in str(rows[0]["content"]) for rows in controls if rows)
    assert any("未知 Shell 可能有副作用" in str(rows[0]["content"]) for rows in controls if rows)
    assert provider.calls == 11, "Reassessment must not add another model request"
