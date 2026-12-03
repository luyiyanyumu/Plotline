"""DeepSeek gateway 520 recovery is bounded and never commits partial tools."""

import asyncio
import json
from typing import ClassVar

import httpx
import pytest

from code_agent.agent.loop import AgentLoop
from code_agent.permissions.hooks import PermissionManager
from code_agent.permissions.policy import AllowPolicy
from code_agent.providers.deepseek import DeepSeekProvider
from code_agent.providers.openai_compat import LLMError
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.base import Tool
from code_agent.tools.registry import ToolRegistry


def frame(delta=None, finish=None):
    return ("data: " + json.dumps({"choices": [{"delta": delta or {}, "finish_reason": finish}]})
            + "\n\n").encode()


def provider(handler, *, max_retries=2):
    client = DeepSeekProvider(api_key="synthetic-test-only", model="deepseek-chat", base_url="http://mock.local/v1",
                             transport=httpx.MockTransport(handler), max_retries=max_retries)
    client._backoff = lambda attempt: 0
    return client


async def request(client, stream):
    messages = [{"role": "user", "content": "Synthetic gateway recovery fixture."}]
    if not stream:
        return await client.chat(messages, [])
    final = None
    async for chunk in client.stream(messages, []):
        if chunk.turn is not None:
            final = chunk.turn
    return final


@pytest.mark.parametrize("stream", [False, True], ids=["chat", "stream"])
def test_empty_520_retries_then_recovers(stream):
    calls = []

    def handler(incoming):
        calls.append(json.loads(incoming.content))
        if len(calls) == 1:
            return httpx.Response(520, content=b"")
        if stream:
            return httpx.Response(200, content=frame({"content": "Recovered."}, finish="stop"))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Recovered."}}]})

    async def run():
        client = provider(handler)
        try:
            return await request(client, stream)
        finally:
            await client.aclose()

    assert asyncio.run(run()).text == "Recovered."
    assert len(calls) == 2 and calls[0] == calls[1]


@pytest.mark.parametrize("stream", [False, True], ids=["chat", "stream"])
@pytest.mark.parametrize("body", ["", " \r\n\t"], ids=["empty", "whitespace"])
def test_persistent_520_reports_status_empty_body_and_exact_retry_limit(stream, body):
    calls = []

    def handler(incoming):
        calls.append(incoming)
        return httpx.Response(520, text=body)

    async def run():
        client = provider(handler, max_retries=2)
        try:
            await request(client, stream)
        finally:
            await client.aclose()

    with pytest.raises(LLMError) as failure:
        asyncio.run(run())
    assert len(calls) == 3
    assert "HTTP 520" in str(failure.value)
    assert "上游未提供错误正文" in str(failure.value)
    assert "重试 2 次" in str(failure.value)


@pytest.mark.parametrize("stream", [False, True], ids=["chat", "stream"])
def test_auth_error_still_fails_without_retry(stream):
    calls = []

    def handler(incoming):
        calls.append(incoming)
        return httpx.Response(401, text="Unauthorized fixture request.")

    async def run():
        client = provider(handler, max_retries=3)
        try:
            await request(client, stream)
        finally:
            await client.aclose()

    with pytest.raises(LLMError, match="HTTP 401: Unauthorized fixture request"):
        asyncio.run(run())
    assert len(calls) == 1


@pytest.mark.parametrize("stream", [False, True], ids=["chat", "stream"])
def test_cancellation_during_520_backoff_stops_before_the_next_request(stream):
    calls = []

    def handler(incoming):
        calls.append(incoming)
        return httpx.Response(520, content=b"")

    async def run():
        entered_backoff = asyncio.Event()
        client = provider(handler, max_retries=3)

        def backoff(attempt):
            entered_backoff.set()
            return 3600

        client._backoff = backoff
        task = asyncio.create_task(request(client, stream))
        try:
            await asyncio.wait_for(entered_backoff.wait(), timeout=2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await client.aclose()

    asyncio.run(run())
    assert len(calls) == 1


def test_real_harness_discards_partial_turn_and_520_then_executes_only_complete_tool(workspace):
    requests, executed, events = [], [], []

    class Probe(Tool):
        name, description = "probe", "Record a synthetic fixture effect."
        parameters: ClassVar[dict] = {"type": "object", "properties": {"value": {"type": "integer"}}, "required": ["value"]}

        async def execute(self, arguments, ctx):
            executed.append(arguments["value"])
            return "Actual fixture effect recorded."

    async def interrupted():
        yield frame({"content": "unfinished", "tool_calls": [{"index": 0, "id": "discarded", "function": {
            "name": "probe", "arguments": '{"value":',
        }}]})
        raise httpx.RemoteProtocolError("Synthetic interrupted generation.")

    def handler(incoming):
        requests.append(json.loads(incoming.content))
        if len(requests) == 1:
            return httpx.Response(200, content=interrupted())
        if len(requests) == 2:
            return httpx.Response(520, content=b"")
        if len(requests) == 3:
            arguments = {"value": 2, "_approval": {"purpose": "执行唯一完整的合成验证工具。",
                         "effects": ["记录临时合成值2，不执行中断的工具片段。"]}}
            return httpx.Response(200, content=frame({"content": "Run the complete fixture.", "tool_calls": [
                {"index": 0, "id": "complete", "function": {"name": "probe", "arguments": json.dumps(arguments)}}]})
                + frame(finish="tool_calls"))
        assert len(requests) == 4
        return httpx.Response(200, content=frame({"content": "One complete effect recorded."}, finish="stop"))

    async def run():
        client = provider(handler, max_retries=2)
        registry = ToolRegistry()
        registry.register(Probe())
        permissions = PermissionManager(workspace_root=workspace)
        permissions.register_policy("probe", AllowPolicy())
        loop = AgentLoop(client, registry, permissions, TranscriptStore(workspace.parent / "gateway-transcripts"),
                         workspace=workspace, on_event=events.append, max_turns=3)
        try:
            return await loop.run("Run the explicitly explained fixture once.")
        finally:
            await client.aclose()

    result = asyncio.run(run())
    assert result.text == "One complete effect recorded." and result.turns == 2
    assert len(requests) == 4 and requests[0] == requests[1] == requests[2]
    assert executed == [2]
    assert [message["tool_call_id"] for message in requests[3]["messages"] if message["role"] == "tool"] == ["complete"]
    assert [event.payload["call"]["id"] for event in events if event.type.value == "tool_use"] == ["complete"]
    resets = [event for event in events if event.payload.get("kind") == "model_stream_reset"]
    assert len(resets) == 2
