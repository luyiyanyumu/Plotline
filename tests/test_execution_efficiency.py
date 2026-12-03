"""Offline scheduling and history regressions for efficient explained tool calls."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json

import pytest

from code_agent.agent import loop as loop_module
from code_agent.agent.loop import AgentLoop
from code_agent.models.events import EventType, ModelTurn, ProviderPayload, ToolCall
from code_agent.permissions.hooks import PermissionManager
from code_agent.providers.offline import OfflineProvider
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.base import Tool
from code_agent.tools.builtin import BashPersistentTool, BashTool, ReadFileTool
from code_agent.tools.builtin.code_tools import ListDirTool
from code_agent.tools.builtin.git_read_tools import GitReadTool
from code_agent.tools.registry import ToolRegistry


EXPLANATION = {
    "purpose": "核查本地合成文件和版本状态。",
    "basis": "这些独立读取不会改变项目内容。",
    "effects": ["读取临时测试数据，不修改项目文件。"],
}


def explained(name, arguments, call_id):
    return ToolCall(id=call_id, name=name, arguments={**arguments, "_approval": deepcopy(EXPLANATION)})


def make_loop(workspace, provider, *tools):
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    return AgentLoop(
        provider, registry, PermissionManager(workspace_root=workspace, mode="full-access"),
        TranscriptStore(workspace.parent / "execution-efficiency-transcripts"), workspace=workspace,
    )


def test_native_read_modes_are_parallel_without_granting_parallel_shells(workspace, monkeypatch):
    monkeypatch.setattr(loop_module, "TOOL_PARALLEL", True)
    loop = make_loop(workspace, OfflineProvider(), ListDirTool(), GitReadTool(), BashTool(), BashPersistentTool())
    assert loop._execution_modes() == {
        "list_dir": "parallel", "git_read": "parallel", "bash": "exclusive", "bash_persistent": "exclusive",
    }
    monkeypatch.setattr(loop_module, "TOOL_PARALLEL", False)
    assert set(loop._execution_modes().values()) == {"exclusive"}


def test_independent_directory_and_git_reads_start_before_either_finishes(workspace, monkeypatch):
    monkeypatch.setattr(loop_module, "TOOL_PARALLEL", True)

    async def scenario():
        started, finished = set(), set()
        both_started, release = asyncio.Event(), asyncio.Event()

        async def inspect(name, arguments):
            assert "_approval" not in arguments
            started.add(name)
            if len(started) == 2:
                both_started.set()
            await release.wait()
            finished.add(name)
            return name + " inspected"

        class DirectoryProbe(ListDirTool):
            async def execute(self, arguments, ctx):
                return await inspect(self.name, arguments)

        class GitProbe(GitReadTool):
            async def execute(self, arguments, ctx):
                return await inspect(self.name, arguments)

        calls = [explained("list_dir", {"path": "."}, "directory"),
                 explained("git_read", {"operation": "status"}, "git")]
        provider = OfflineProvider(script=[ModelTurn(tool_calls=calls, stop_reason="tool_use"),
                                           OfflineProvider.text_turn("independent reads finished")])
        loop = make_loop(workspace, provider, DirectoryProbe(), GitProbe())
        task = asyncio.create_task(loop.run("核查两个独立的只读来源"))
        try:
            # This is only a deadlock bound, not a speed or wall-time assertion.
            await asyncio.wait_for(both_started.wait(), 5)
            assert started == {"list_dir", "git_read"} and finished == set()
            release.set()
            result = await asyncio.wait_for(task, 5)
            assert result.text == "independent reads finished" and result.turns == 2
            assert finished == started
            events = loop.transcript.replay(loop.session_id)
            outputs = {event.payload["name"]: event.payload["result"]
                       for event in events if event.type == EventType.tool_result}
            assert outputs == {name: name + " inspected" for name in started}
            assert not any(event.type == EventType.approval_request for event in events)
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.parametrize("name", ["bash", "bash_persistent"])
def test_shell_calls_keep_the_exclusive_barrier(workspace, monkeypatch, name):
    monkeypatch.setattr(loop_module, "TOOL_PARALLEL", True)

    async def scenario():
        entered, leave_first = asyncio.Event(), asyncio.Event()
        sequence, active = [], set()

        class ShellProbe(Tool):
            async def execute(self, arguments, ctx):
                assert "_approval" not in arguments
                command = arguments["command"]
                assert not active, "An arbitrary shell call must not overlap another shell call"
                active.add(command)
                sequence.append((command, "started"))
                if command == "first synthetic command":
                    entered.set()
                    await leave_first.wait()
                sequence.append((command, "finished"))
                active.remove(command)
                return "synthetic shell finished"

        tool = ShellProbe()
        tool.name = name
        calls = [explained(name, {"command": f"{ordinal} synthetic command"}, ordinal)
                 for ordinal in ("first", "second")]
        loop = make_loop(workspace, OfflineProvider(script=[ModelTurn(tool_calls=calls, stop_reason="tool_use"),
                                                           OfflineProvider.text_turn("done")]), tool)
        assert loop._execution_modes()[name] == "exclusive"
        task = asyncio.create_task(loop.run("执行两条合成命令，不调用真实 shell"))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            assert sequence == [("first synthetic command", "started")]
            leave_first.set()
            assert (await asyncio.wait_for(task, 5)).text == "done"
            assert sequence == [("first synthetic command", "started"), ("first synthetic command", "finished"),
                                ("second synthetic command", "started"), ("second synthetic command", "finished")]
        finally:
            leave_first.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_public_explanation_replays_once_without_growing_later_model_history(workspace):
    (workspace / "fixture.txt").write_text("local fixture evidence\n", encoding="utf-8")
    private_protocol = "OPAQUE_PROTOCOL_FIXTURE"
    private_metadata = "UNTRUSTED_EXPLANATION_PRIVATE_FIELD"
    action = explained("read_file", {"path": "fixture.txt"}, "read-fixture")
    action.arguments["_approval"]["reasoning_content"] = private_metadata
    original = deepcopy(action.arguments)

    class RecordingRead(ReadFileTool):
        def __init__(self):
            self.calls = []

        async def execute(self, arguments, ctx):
            self.calls.append(dict(arguments))
            return await super().execute(arguments, ctx)

    class RecordingProvider(OfflineProvider):
        def __init__(self):
            super().__init__(script=[ModelTurn(tool_calls=[action], stop_reason="tool_use",
                                               provider_payload={"reasoning_content": private_protocol}),
                                     OfflineProvider.text_turn("fixture inspected")])
            self.requests = []

        async def chat(self, messages, tools):
            self.requests.append(deepcopy(messages))
            return await super().chat(messages, tools)

    reader, provider = RecordingRead(), RecordingProvider()
    loop = make_loop(workspace, provider, reader)
    assert asyncio.run(loop.run("读取本地合成文件并汇报")).text == "fixture inspected"
    assert reader.calls == [{"path": "fixture.txt"}]
    assert action.arguments == original, "Model output must not be rewritten while preparing later requests"
    for history in (provider.requests[1], loop.continuation_history):
        assistant = next(message for message in history if message.get("tool_calls"))
        arguments = json.loads(assistant["tool_calls"][0]["function"]["arguments"])
        assert arguments == {"path": "fixture.txt"}
        assert isinstance(assistant["_provider_payload"], ProviderPayload)
        assert assistant["_provider_payload"].openai_fields() == {"reasoning_content": private_protocol}
        serialized = json.dumps([message for message in history if message.get("role") != "system"], ensure_ascii=False)
        assert "_approval" not in serialized and private_metadata not in serialized and private_protocol not in serialized
        assert EXPLANATION["basis"] not in serialized
    replay = loop.transcript.replay(loop.session_id)
    uses = [event for event in replay if event.type == EventType.tool_use]
    assert len(uses) == 1
    assert uses[0].payload["explanation"] == {**EXPLANATION, "source": "agent"}
    assert uses[0].payload["call"]["arguments"] == {"path": "fixture.txt"}
    assert len([event for event in replay if event.type == EventType.tool_result]) == 1
    serialized = json.dumps([event.model_dump(mode="json") for event in replay], ensure_ascii=False)
    assert private_metadata not in serialized and private_protocol not in serialized


@pytest.mark.parametrize("encoded", [True, False])
def test_history_cleanup_preserves_protocol_carrier_and_original_arguments(workspace, encoded):
    loop = make_loop(workspace, OfflineProvider())
    payload = ProviderPayload("MEMORY_ONLY_PROTOCOL")
    arguments = {"path": "fixture.txt", "_approval": deepcopy(EXPLANATION)}
    source = {"role": "assistant", "content": None, "_provider_payload": payload, "tool_calls": [{
        "id": "existing-call", "type": "function", "function": {
            "name": "read_file", "arguments": json.dumps(arguments, ensure_ascii=False) if encoded else arguments,
        }}]}
    before = deepcopy(source)
    clean = loop._restore_protocol([source])[0]
    raw = clean["tool_calls"][0]["function"]["arguments"]
    assert (json.loads(raw) if encoded else raw) == {"path": "fixture.txt"}
    assert clean["_provider_payload"] is payload and source == before
    restored = loop._restore_protocol([{key: value for key, value in clean.items() if key != "_provider_payload"}])[0]
    assert restored["_provider_payload"] is payload
    assert "MEMORY_ONLY_PROTOCOL" not in json.dumps(restored)
    assert "_provider_payload" not in loop._wire_messages([restored])[0]
