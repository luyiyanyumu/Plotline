"""Model-authored declarations are mandatory; the system never fills intent."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json

import pytest

from code_agent.agent.loop import AgentLoop
from code_agent.models.approval import execution_explanation
from code_agent.models.events import EventType, ModelTurn, ToolCall
from code_agent.permissions.hooks import PermissionManager
from code_agent.permissions.policy import Decision, PolicyResult
from code_agent.providers.offline import OfflineProvider
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.base import Tool, ToolError
from code_agent.tools.registry import ToolRegistry


@pytest.mark.parametrize("tool_name", [
    "read_file", "read_image", "list_dir", "glob", "grep", "git_read", "bash", "bash_persistent",
    "write_file", "edit_file", "edit_many", "ask_user_question", "web_search", "web_fetch", "mcp__fixture__lookup",
])
def test_missing_declarations_never_copy_commands_contents_secrets_or_thinking(tool_name):
    secrets = ["PRIVATE_COMMAND_SENTINEL", "PRIVATE_CONTENT_SENTINEL", "PRIVATE_TOKEN_SENTINEL", "PRIVATE_THINKING_SENTINEL"]
    arguments = {
        "path": "fixture.txt", "command": f"echo {secrets[0]}", "content": secrets[1], "token": secrets[2],
        "password": secrets[2], "api_key": secrets[2], "reasoning_content": secrets[3], "thinking_delta": secrets[3],
        "_approval": {"thinking_delta": secrets[3], "source": "agent"},
    }
    before = deepcopy(arguments)
    explanation = execution_explanation(tool_name, arguments)
    assert set(explanation) == {"purpose", "basis", "effects", "source"}
    assert explanation == {"purpose": "", "effects": [], "source": "missing", "basis": ""}
    assert all(secret not in json.dumps(explanation, ensure_ascii=False) for secret in secrets)
    assert arguments == before


@pytest.mark.parametrize("declared", [
    {"purpose": "保留明确提供的目的。"},
    {"effects": ["保留明确提供的影响。"]},
    {"basis": "保留明确提供的已知事实。"},
    {"purpose": "保留目的。", "basis": "保留依据。"},
])
def test_partial_declarations_are_preserved_without_generating_missing_fields(declared):
    arguments = {"path": "fixture.txt", "_approval": deepcopy(declared)}
    before = deepcopy(arguments)
    explanation = execution_explanation("read_file", arguments)
    assert explanation["source"] == "missing"
    for key, value in declared.items():
        assert explanation[key] == value
    if "basis" not in declared:
        assert explanation["basis"] == ""
    assert explanation["purpose"] == declared.get("purpose", "")
    assert explanation["effects"] == declared.get("effects", [])
    assert arguments == before


@pytest.mark.parametrize("claimed_source", ["system", "mixed", "agent", "missing", None, {"invalid": "source"}])
def test_provenance_is_backend_assigned_and_cannot_be_spoofed_by_model_metadata(claimed_source):
    complete = {"purpose": "明确提供的操作目的。", "effects": ["明确提供的操作影响。"], "source": claimed_source}
    assert execution_explanation("read_file", {"_approval": complete})["source"] == "agent"
    assert execution_explanation("read_file", {"_approval": {"source": claimed_source}})["source"] == "missing"
    assert execution_explanation("read_file", {"_approval": {"purpose": "明确提供的目的。", "source": claimed_source}})["source"] == "missing"


class ExecutionProbe(Tool):
    name = "read_file"
    description = "Read synthetic fixture values"
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}

    def __init__(self, *, fail=False):
        self.calls = []
        self.fail = fail

    async def execute(self, arguments, ctx):
        self.calls.append(deepcopy(arguments))
        path = arguments["path"]
        if self.fail:
            raise ToolError("fixture execution failure")
        return "checked " + path


def make_loop(workspace, calls, *, mode="full-access", deny=False, fail=False, turns=None):
    tool, registry = ExecutionProbe(fail=fail), ToolRegistry()
    registry.register(tool)
    approvals = []

    async def approve(request):
        approvals.append(request)
        return True

    permissions = PermissionManager(workspace, approver=approve, mode=mode)
    if deny:
        class HardDeny:
            def evaluate(self, arguments, ctx):
                return PolicyResult(Decision.deny, "fixture hard boundary")
        permissions.register_policy(tool.name, HardDeny())
    provider = OfflineProvider(script=turns or [ModelTurn(tool_calls=calls, stop_reason="tool_use"), OfflineProvider.text_turn("fixture finished")])
    loop = AgentLoop(provider, registry, permissions, TranscriptStore(workspace.parent / "automatic-explanation-transcripts"), workspace=workspace)
    return loop, tool, approvals


@pytest.mark.parametrize("failure", ["unknown_tool", "missing_business_argument", "permission_denied", "execution_exception"])
def test_explicit_declarations_do_not_hide_real_tool_failures(workspace, failure):
    name = "not_registered" if failure == "unknown_tool" else "read_file"
    arguments = {} if failure == "missing_business_argument" else {"path": "fixture.txt"}
    original = ToolCall(id="real-failure", name=name, arguments={**arguments, "_approval": {
        "purpose": "核查合成工具的真实业务错误是否仍能返回。",
        "effects": ["只提交本次合成调用；保留不可用、参数、权限或执行错误。"],
    }})
    loop, tool, approvals = make_loop(workspace, [original], mode="workspace-write" if failure == "permission_denied" else "full-access",
                                     deny=failure == "permission_denied", fail=failure == "execution_exception")
    result = asyncio.run(loop.run("保留真实业务错误"))
    assert result.stop_reason == "end_turn" and loop.provider.calls == 2
    replay = loop.transcript.replay(loop.session_id)
    outputs = [event.payload["result"] for event in replay if event.type == EventType.tool_result]
    assert len(outputs) == 1
    if failure == "permission_denied":
        assert outputs[0].startswith("[permission denied]") and "fixture hard boundary" in outputs[0]
    else:
        assert outputs[0].startswith("[tool error]")
        if failure == "unknown_tool":
            assert "not_registered" in outputs[0]
        elif failure == "execution_exception":
            assert "fixture execution failure" in outputs[0]
        else:
            assert "path" in outputs[0]
    assert approvals == []
    assert tool.calls == ([] if failure in ("unknown_tool", "permission_denied") else [arguments])
    use = next(event.payload for event in replay if event.type == EventType.tool_use)
    assert use["explanation"]["source"] == "agent" and use["explanation"]["purpose"]


def test_model_explanations_are_visible_before_dispatch_and_replay_as_sidecars(workspace):
    metadata = {"purpose": "保留模型明确提供的目的。", "effects": ["读取 fixture.txt 的合成内容，不修改文件。"],
                "source": "system", "reasoning_content": "PRIVATE_METADATA_SENTINEL"}
    original = ToolCall(id="explained-call", name="read_file", arguments={"path": "fixture.txt", "_approval": metadata})
    before = deepcopy(original.model_dump())
    loop, tool, approvals = make_loop(workspace, [original])
    live = []
    loop.on_event = live.append
    execute = tool.execute

    async def observed_execute(arguments, ctx):
        use = next(event.payload for event in live if event.type == EventType.tool_use)
        assert use["explanation"]["source"] == "agent" and use["explanation"]["purpose"] == metadata["purpose"]
        assert use["explanation"]["basis"] == "" and use["explanation"]["effects"]
        assert not any(event.type == EventType.tool_result for event in live)
        assert "_approval" not in arguments
        return await execute(arguments, ctx)

    tool.execute = observed_execute
    result = asyncio.run(loop.run("模型先提供公开说明再执行"))
    assert result.text == "fixture finished" and result.turns == 2
    assert tool.calls == [{"path": "fixture.txt"}] and approvals == []
    replay = loop.transcript.replay(loop.session_id)
    saved = next(event.payload for event in replay if event.type == EventType.tool_use)
    assert saved["explanation"] == execution_explanation(original.name, original.arguments)
    assert saved["call"]["arguments"] == {"path": "fixture.txt"}
    assert original.model_dump() == before
    assert "PRIVATE_METADATA_SENTINEL" not in json.dumps([event.model_dump(mode="json") for event in replay])


def test_missing_declaration_requires_model_correction_before_a_single_execution(workspace):
    missing = ToolCall(id="read-once", name="read_file", arguments={"path": "fixture.txt"})
    repaired = missing.model_copy(update={"arguments": {**missing.arguments, "_approval": {
        "purpose": "读取 fixture.txt，核查仅执行修正后的同一次调用。",
        "effects": ["返回合成 fixture.txt 内容，不修改文件。"],
    }}})
    loop, tool, _ = make_loop(workspace, [], turns=[
        ModelTurn(tool_calls=[missing], stop_reason="tool_use"),
        ModelTurn(tool_calls=[repaired], stop_reason="tool_use"), OfflineProvider.text_turn("fixture finished"),
    ])
    result = asyncio.run(loop.run("缺说明时由模型补写，不由系统代填"))
    assert result.stop_reason == "end_turn" and loop.provider.calls == 3
    assert tool.calls == [{"path": "fixture.txt"}]
    uses = [event for event in loop.transcript.replay(loop.session_id) if event.type == EventType.tool_use]
    assert len(uses) == 1 and uses[0].payload["explanation"] == execution_explanation(repaired.name, repaired.arguments)
    assert uses[0].payload["explanation"]["source"] == "agent"


def test_three_uncorrected_declarations_stop_without_dispatching_or_a_fourth_request(workspace):
    missing = ToolCall(id="never-execute", name="read_file", arguments={"path": "fixture.txt"})
    loop, tool, _ = make_loop(workspace, [], turns=[
        *[ModelTurn(tool_calls=[missing.model_copy(deep=True)], stop_reason="tool_use") for _ in range(4)],
        OfflineProvider.text_turn("must not be reached"),
    ])
    result = asyncio.run(loop.run("模型连续漏填说明时应有界结束"))
    assert result.stop_reason == "error" and loop.provider.calls == 3 and tool.calls == []
    assert not any(event.type in {EventType.tool_use, EventType.tool_result}
                   for event in loop.transcript.replay(loop.session_id))
