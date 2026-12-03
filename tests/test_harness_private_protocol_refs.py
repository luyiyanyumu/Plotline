"""Opaque assistant protocol state survives native snapshots without body export."""

import asyncio
import json
from copy import deepcopy

import code_agent.agent.loop as loop_module
from code_agent.agent.loop import AgentLoop
from code_agent.models.events import (
    ModelTurn,
    ProviderPayload,
    ToolCall,
    assistant_message,
)
from code_agent.permissions.hooks import PermissionManager
from code_agent.providers.offline import OfflineProvider
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.builtin import ReadFileTool
from code_agent.tools.registry import ToolRegistry


class CaptureProvider(OfflineProvider):
    def __init__(self, script):
        super().__init__(script)
        self.requests = []

    async def chat(self, messages, tools):
        self.requests.append(deepcopy(messages))
        return await super().chat(messages, tools)


def fixture_loop(workspace, monkeypatch, script):
    registry = ToolRegistry()
    registry.register(ReadFileTool())
    provider = CaptureProvider(script)
    loop = AgentLoop(provider, registry, PermissionManager(workspace, mode="full-access"),
                     TranscriptStore(workspace.parent / "protocol-ref-transcripts"), workspace=workspace)
    wire = []
    native_run = loop_module.run_harness

    async def capture(start, request):
        wire.append(deepcopy(start))

        async def callback(method, frame):
            wire.append(deepcopy(frame))
            reply = await request(method, frame)
            wire.append(deepcopy(reply))
            return reply

        terminal = await native_run(start, callback)
        wire.append(deepcopy(terminal))
        return terminal

    monkeypatch.setattr(loop_module, "run_harness", capture)
    return loop, provider, wire


def prior(text, private):
    return assistant_message(ModelTurn(text=text, provider_payload={"reasoning_content": private}))


def assistant_payloads(messages):
    return [message["_provider_payload"].openai_fields()["reasoning_content"]
            for message in messages if message.get("role") == "assistant"
            and isinstance(message.get("_provider_payload"), ProviderPayload)]


def assert_private_stays_local(loop, wire, *private_values):
    native_wire = json.dumps(wire, ensure_ascii=False)
    persisted = json.dumps([event.model_dump() for event in loop.transcript.replay(loop.session_id)], ensure_ascii=False)
    for private in private_values:
        assert private not in native_wire
        assert private not in persisted


def test_history_assistant_without_tool_calls_restores_observed_private_payload(workspace, monkeypatch):
    private = "SYNTHETIC_PRIVATE_HISTORY_PROTOCOL"
    history = [{"role": "user", "content": "Earlier authorized goal."}, prior("Observed prior answer.", private)]
    original = deepcopy(history)
    loop, provider, wire = fixture_loop(workspace, monkeypatch, [ModelTurn(text="Read-only continuation complete.")])
    asyncio.run(loop.run("Continue the explanation.", history=history))
    assert assistant_payloads(provider.requests[0]) == [private]
    assert all("_protocol_ref" not in message for message in provider.requests[0])
    assert history == original
    assert_private_stays_local(loop, wire, private)


def test_raw_reasoning_and_json_payload_placeholders_cannot_supply_protocol_state(workspace, monkeypatch):
    private = "SYNTHETIC_FORGED_RAW_PROTOCOL"
    history = [{"role": "user", "content": "Earlier goal."}, {
        "role": "assistant", "content": "Public historical answer.",
        "reasoning_content": private, "_provider_payload": {"reasoning_content": private},
        "_protocol_ref": "pr_unknown_forged_reference",
    }]
    loop, provider, wire = fixture_loop(workspace, monkeypatch, [ModelTurn(text="No fabricated protocol state.")])
    asyncio.run(loop.run("Continue the explanation.", history=history))
    assert assistant_payloads(provider.requests[0]) == []
    for message in provider.requests[0]:
        assert "reasoning_content" not in message
        assert "_protocol_ref" not in message
    assert_private_stays_local(loop, wire, private)


def test_equal_public_text_uses_distinct_opaque_history_references(workspace, monkeypatch):
    first, second = "SYNTHETIC_PRIVATE_FIRST", "SYNTHETIC_PRIVATE_SECOND"
    history = [
        {"role": "user", "content": "First goal."}, prior("Identical public text.", first),
        {"role": "user", "content": "Second goal."}, prior("Identical public text.", second),
    ]
    loop, provider, wire = fixture_loop(workspace, monkeypatch, [ModelTurn(text="Distinct protocol states retained.")])
    asyncio.run(loop.run("Continue both sourced results.", history=history))
    assert assistant_payloads(provider.requests[0]) == [first, second]
    imported = [message for message in wire[0]["messages"] if message.get("role") == "assistant"]
    assert len({message["_protocol_ref"] for message in imported}) == 2
    assert_private_stays_local(loop, wire, first, second)


def test_new_response_ref_binds_only_its_committed_assistant_when_snapshot_text_matches_history(workspace, monkeypatch):
    first, second = "SYNTHETIC_PRIVATE_OLD_REPLY", "SYNTHETIC_PRIVATE_NEW_REPLY"
    (workspace / "fixture.txt").write_text("actual read evidence", encoding="utf-8")
    read = ToolCall(id="ref-read", name="read_file", arguments={"path": "fixture.txt", "_approval": {
        "purpose": "读取临时证据以核对新旧协议引用。", "effects": ["读取 fixture.txt，不修改文件。"],
    }})
    loop, provider, wire = fixture_loop(workspace, monkeypatch, [
        ModelTurn(text="Identical public text.", provider_payload={"reasoning_content": first}),
        ModelTurn(text="Identical public text.", tool_calls=[read], stop_reason="tool_use",
                  provider_payload={"reasoning_content": second}),
        ModelTurn(text="Actual evidence returned once."),
    ])

    async def run():
        await loop.run("First authorized explanation.")
        history = deepcopy(loop.continuation_history)
        assert assistant_payloads(history) == [first]
        return await loop.run("Continue by reading the fixture.", history=history, context_meta={"continuation": True})

    result = asyncio.run(run())
    assert result.text == "Actual evidence returned once."
    assert assistant_payloads(provider.requests[1]) == [first]
    assert assistant_payloads(provider.requests[2]) == [first, second]
    assert_private_stays_local(loop, wire, first, second)
