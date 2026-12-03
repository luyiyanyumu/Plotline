"""Native wrapped schemas and metadata-only repairs price their actual requests."""

import asyncio
import json
from copy import deepcopy

from code_agent.agent.loop import AgentLoop
from code_agent.context.prompt import request_context_budget
from code_agent.models.events import EventType, ModelTurn, TokenUsage, ToolCall
from code_agent.permissions.hooks import PermissionManager
from code_agent.providers.offline import OfflineProvider
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.builtin import ReadFileTool
from code_agent.tools.registry import ToolRegistry


class RecordedProvider(OfflineProvider):
    def __init__(self, script):
        super().__init__(script)
        self.requests = []

    async def chat(self, messages, tools):
        self.requests.append((deepcopy(messages), deepcopy(tools)))
        return await super().chat(messages, tools)


def fixture_loop(workspace, script):
    (workspace / "fixture.txt").write_text("actual fixture evidence", encoding="utf-8")
    registry = ToolRegistry()
    registry.register(ReadFileTool())
    provider = RecordedProvider(script)
    loop = AgentLoop(provider, registry, PermissionManager(workspace, mode="full-access"),
                     TranscriptStore(workspace.parent / "usage-transcripts"), workspace=workspace,
                     context_window_tokens=100_000, max_output_tokens=4096)
    generated = []
    generate = loop._generate_turn

    async def record(messages, ctx, schemas, **kwargs):
        before = loop._request_budget._anchor
        turn = await generate(messages, ctx, schemas, **kwargs)
        generated.append({"schemas": deepcopy(schemas), "anchor_before": before,
                          "anchor_after": loop._request_budget._anchor})
        return turn

    loop._generate_turn = record
    return loop, provider, generated


def read_call(*, explained):
    arguments = {"path": "fixture.txt"}
    if explained:
        arguments["_approval"] = {"purpose": "读取合成文件的真实证据。", "effects": ["读取 fixture.txt，不修改文件。"]}
    return ToolCall(id="usage-read", name="read_file", arguments=arguments)


def starts(loop):
    return [event.payload for event in loop.transcript.replay(loop.session_id)
            if event.type == EventType.session_meta and event.payload.get("kind") == "model_request"
            and event.payload.get("request_phase") == "start"]


def test_native_wrapped_schemas_update_normal_usage_anchor_and_log_flat_schema_bytes(workspace):
    loop, provider, generated = fixture_loop(workspace, [
        ModelTurn(tool_calls=[read_call(explained=True)], stop_reason="tool_use",
                  usage=TokenUsage(input_tokens=101, output_tokens=8)),
        ModelTurn(text="Actual evidence returned.", usage=TokenUsage(input_tokens=173, output_tokens=8)),
    ])
    result = asyncio.run(loop.run("读取临时证据并汇报。"))
    assert result.text == "Actual evidence returned."
    assert len(generated) == len(provider.requests) == 2
    assert all(row["schemas"] and all("function" in schema for schema in row["schemas"]) for row in generated)
    assert [row["anchor_after"].input_tokens for row in generated] == [101, 173]
    assert loop._request_budget.estimate_input_tokens(provider.requests[-1][0]) == 173
    for event, (_, schemas) in zip(starts(loop), provider.requests):
        assert all("name" in schema and "function" not in schema for schema in schemas)
        assert event["schema_bytes"] == len(json.dumps(schemas, ensure_ascii=False).encode("utf-8"))


def test_metadata_only_repair_uses_empty_schema_price_and_keeps_the_normal_usage_anchor(workspace):
    original = read_call(explained=False)
    repair = {"explanations": [{"call_id": original.id, "purpose": "读取合成证据文件。",
                                "effects": ["读取 fixture.txt，不修改文件。"]}]}
    loop, provider, generated = fixture_loop(workspace, [
        ModelTurn(tool_calls=[original], stop_reason="tool_use", usage=TokenUsage(input_tokens=111, output_tokens=8)),
        ModelTurn(text=json.dumps(repair, ensure_ascii=False), usage=TokenUsage(input_tokens=9001, output_tokens=8)),
        ModelTurn(text="Repaired declaration executed once.", usage=TokenUsage(input_tokens=199, output_tokens=8)),
    ])
    result = asyncio.run(loop.run("先说明，再读取临时证据。"))
    assert result.text == "Repaired declaration executed once."
    assert len(generated) == len(provider.requests) == 3
    assert generated[0]["anchor_after"].input_tokens == 111
    assert generated[1]["schemas"] == provider.requests[1][1] == []
    assert generated[1]["anchor_before"] is generated[1]["anchor_after"] is generated[0]["anchor_after"]
    assert generated[2]["anchor_after"].input_tokens == 199
    telemetry = starts(loop)
    assert telemetry[1]["schema_bytes"] == len(b"[]")
    empty_pricing = request_context_budget(100_000, system_prompt=loop.system_prompt, tools=[], max_output_tokens=4096)
    assert telemetry[1]["estimated_input_tokens"] == empty_pricing.estimate_input_tokens(provider.requests[1][0])
    results = [event for event in loop.transcript.replay(loop.session_id) if event.type == EventType.tool_result]
    assert len(results) == 1 and results[0].payload["call_id"] == original.id
