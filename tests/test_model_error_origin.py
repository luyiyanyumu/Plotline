"""Upstream model failures are distinguished from native runtime failures."""
import asyncio

import pytest

import code_agent.agent.loop as loop_module
from code_agent.agent.loop import AgentLoop
from code_agent.harness.runtime import HarnessError
from code_agent.models.events import EventType, ModelTurn, ToolCall
from code_agent.permissions.hooks import PermissionManager
from code_agent.providers.offline import OfflineProvider
from code_agent.providers.openai_compat import LLMError
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.base import Tool
from code_agent.tools.registry import ToolRegistry


def make_loop(workspace, provider, *tools):
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    return AgentLoop(provider, registry, PermissionManager(workspace, mode="full-access"),
                     TranscriptStore(workspace / "error-origin-events"), workspace=workspace)


@pytest.mark.parametrize("repair", [False, True])
def test_upstream_error_in_normal_or_metadata_request_has_provider_origin(workspace, repair):
    class Probe(Tool):
        name = "probe"
        parameters = {"type": "object", "properties": {}}

        async def execute(self, arguments, ctx):
            pytest.fail("A failed model request must never dispatch the planned operation")

    class Failing(OfflineProvider):
        def __init__(self):
            super().__init__()
            self.seen = 0

        async def chat(self, messages, tools):
            self.seen += 1
            if repair and self.seen == 1:
                return ModelTurn(stop_reason="tool_use", tool_calls=[ToolCall(id="unexecuted", name="probe", arguments={})])
            if repair:
                assert tools == [], "Only metadata repair can follow an incomplete declaration"
            raise LLMError("HTTP 520: 上游未提供错误正文")

    loop = make_loop(workspace, Failing(), Probe())
    with pytest.raises(LLMError, match="520"):
        asyncio.run(loop.run("Inspect the isolated fixture."))
    events = loop.transcript.replay(loop.session_id)
    errors = [event for event in events if event.type == EventType.error]
    assert len(errors) == 1 and errors[0].payload["code"] == "provider_error"
    assert not [event for event in events if event.type in (EventType.tool_use, EventType.tool_result)]


def test_actual_native_transport_failure_retains_harness_origin(workspace, monkeypatch):
    async def broken(*_args, **_kwargs):
        raise HarnessError("Invalid native protocol fixture")

    monkeypatch.setattr(loop_module, "run_harness", broken)
    loop = make_loop(workspace, OfflineProvider())
    with pytest.raises(HarnessError):
        asyncio.run(loop.run("Inspect fixture."))
    errors = [event for event in loop.transcript.replay(loop.session_id) if event.type == EventType.error]
    assert len(errors) == 1 and errors[0].payload["code"] == "harness_error"
