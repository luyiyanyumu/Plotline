"""Reserved explanation metadata is repaired only with one explicit target."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json

import pytest

from code_agent.agent.loop import AgentLoop
from code_agent.models import approval as approval_model
from code_agent.models.events import EventType, ModelTurn, ToolCall
from code_agent.permissions.hooks import PermissionManager
from code_agent.providers.offline import OfflineProvider
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.base import Tool
from code_agent.tools.registry import ToolRegistry


EXPLANATION = {
    "purpose": "核查合成文件的读取结果。",
    "basis": "仅使用本次测试提供的本地数据。",
    "effects": ["读取 fixture.txt，不修改项目文件。"],
}


def metadata(call_id="metadata", arguments=None):
    return ToolCall(id=call_id, name="_approval",
                    arguments=deepcopy(EXPLANATION if arguments is None else arguments))


def action(call_id="real", *, name="read_file", path="fixture.txt", explanation=False):
    arguments = {"path": path}
    if explanation:
        arguments["_approval"] = deepcopy(EXPLANATION if explanation is True else explanation)
    return ToolCall(id=call_id, name=name, arguments=arguments)


def serialized(calls):
    return [call.model_dump() for call in calls]


@pytest.mark.parametrize("metadata_first", [True, False])
def test_one_detached_explanation_attaches_to_the_only_available_call_without_mutation(metadata_first):
    real, detached = action(), metadata()
    calls = [detached, real] if metadata_first else [real, detached]
    before = deepcopy(serialized(calls))
    repaired = approval_model.attach_detached_tool_explanation(calls, {"read_file", "grep"})
    assert len(repaired) == 1
    assert repaired[0].id == real.id and repaired[0].name == real.name
    assert repaired[0].arguments == {"path": "fixture.txt", "_approval": EXPLANATION}
    assert serialized(calls) == before
    repaired[0].arguments["_approval"]["effects"].append("修改修复结果不应改动模型原始记录")
    assert serialized(calls) == before, "The new explanation must not alias mutable model arguments"


@pytest.mark.parametrize("case", [
    "standalone", "two_real_calls", "two_metadata_calls", "unknown_target",
    "already_explained", "explicit_empty_explanation", "missing_purpose", "empty_effects",
    "wrong_purpose_type", "wrong_effects_type", "only_reasoning_fields",
])
def test_ambiguous_or_invalid_metadata_never_guesses_a_target_or_overwrites_an_existing_declaration(case):
    calls = [metadata(), action()]
    if case == "standalone":
        calls.pop()
    elif case == "two_real_calls":
        calls.append(action("second", name="grep"))
    elif case == "two_metadata_calls":
        calls.append(metadata("second-metadata"))
    elif case == "unknown_target":
        calls[1] = action(name="not_available")
    elif case == "already_explained":
        calls[1] = action(explanation=True)
    elif case == "explicit_empty_explanation":
        calls[1].arguments["_approval"] = {}
    elif case == "missing_purpose":
        calls[0].arguments.pop("purpose")
    elif case == "empty_effects":
        calls[0].arguments["effects"] = []
    elif case == "wrong_purpose_type":
        calls[0].arguments["purpose"] = {"not": "public text"}
    elif case == "wrong_effects_type":
        calls[0].arguments["effects"] = {"not": "an effect list"}
    else:
        calls[0].arguments = {"thinking_delta": "PRIVATE_METADATA_SENTINEL"}
    before = deepcopy(serialized(calls))
    repaired = approval_model.attach_detached_tool_explanation(calls, {"read_file", "grep"})
    assert serialized(repaired) == before
    assert serialized(calls) == before


def test_repair_copies_only_public_explanation_fields_and_leaves_execution_arguments_intact():
    detached = metadata()
    detached.arguments.update({"reasoning_content": "PRIVATE_METADATA_SENTINEL", "command": "must not become executable"})
    real = action()
    real.arguments["nested"] = {"literal": "_approval is ordinary text here"}
    before = deepcopy(serialized([detached, real]))
    repaired = approval_model.attach_detached_tool_explanation([detached, real], {"read_file"})
    assert len(repaired) == 1
    assert repaired[0].arguments == {"path": "fixture.txt", "nested": real.arguments["nested"], "_approval": EXPLANATION}
    assert serialized([detached, real]) == before


class ReadProbe(Tool):
    name = "read_file"
    description = "Read deterministic, synthetic fixture data"
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}

    def __init__(self):
        self.calls = []

    async def execute(self, arguments, ctx):
        self.calls.append(deepcopy(arguments))
        return "fixture checked: " + arguments["path"]


def make_loop(workspace, turns):
    tool, registry = ReadProbe(), ToolRegistry()
    registry.register(tool)

    async def approval(request):
        raise AssertionError("The correction must not introduce human approval in full access")

    class RecordingProvider(OfflineProvider):
        def __init__(self):
            super().__init__(script=turns)
            self.requests = []

        async def chat(self, messages, tools):
            assert "_approval" not in {row["name"] for row in tools}, "Reserved metadata must never be registered as a tool"
            self.requests.append(deepcopy(messages))
            return await super().chat(messages, tools)

    provider = RecordingProvider()
    loop = AgentLoop(provider, registry, PermissionManager(workspace, approver=approval, mode="full-access"),
                     TranscriptStore(workspace.parent / "detached-explanation-transcripts"), workspace=workspace)
    return loop, tool, provider


def tool_turn(*calls):
    return ModelTurn(tool_calls=list(calls), stop_reason="tool_use")


def results(loop):
    return [event for event in loop.transcript.replay(loop.session_id) if event.type == EventType.tool_result]


def assert_no_metadata_tool_cards(loop):
    for event in loop.transcript.replay(loop.session_id):
        if event.type == EventType.tool_use:
            assert event.payload["call"]["name"] != "_approval"
        elif event.type == EventType.tool_result:
            assert event.payload["name"] != "_approval"
        elif event.type == EventType.assistant_message:
            assert all(call["name"] != "_approval" for call in event.payload.get("tool_calls", []))


def assert_matched_tool_protocol(messages):
    pending = set()
    for message in messages:
        calls = message.get("tool_calls", [])
        if calls:
            assert not pending, "A later call batch must not replace unresolved calls"
            pending.update(call["id"] for call in calls)
        if message.get("role") == "tool":
            assert message["tool_call_id"] in pending
            pending.remove(message["tool_call_id"])
    assert not pending


@pytest.mark.parametrize("metadata_first", [True, False])
def test_real_harness_repairs_a_pair_before_dispatch_and_preserves_public_explanation(workspace, metadata_first):
    detached, real = metadata(), action()
    calls = [detached, real] if metadata_first else [real, detached]
    before = deepcopy(serialized(calls))
    loop, tool, provider = make_loop(workspace, [tool_turn(*calls), OfflineProvider.text_turn("fixture finished")])
    result = asyncio.run(loop.run("核查合成数据"))
    assert result.stop_reason == "end_turn" and result.text == "fixture finished"
    assert provider.calls == 2 and tool.calls == [{"path": "fixture.txt"}]
    replay = loop.transcript.replay(loop.session_id)
    uses = [event for event in replay if event.type == EventType.tool_use]
    assert len(uses) == 1 and uses[0].payload["call"]["id"] == real.id
    assert uses[0].payload["call"]["name"] == "read_file"
    assert uses[0].payload["explanation"] == {**EXPLANATION, "source": "agent"}
    assert len(results(loop)) == 1 and results(loop)[0].payload["call_id"] == real.id
    assert any(event.type == EventType.session_meta and event.payload.get("kind") == "tool_call_format_repaired" for event in replay)
    assert not any(event.type in (EventType.approval_request, EventType.approval_decided) for event in replay)
    assert serialized(calls) == before
    assert_matched_tool_protocol(loop.continuation_history)


def test_standalone_metadata_returns_specific_correction_and_the_next_turn_can_recover(workspace):
    invalid, corrected = metadata(), action("corrected", explanation=True)
    loop, tool, provider = make_loop(workspace, [tool_turn(invalid), tool_turn(corrected), OfflineProvider.text_turn("corrected")])
    result = asyncio.run(loop.run("修正参数形状后读取合成数据"))
    assert result.stop_reason == "end_turn" and provider.calls == 3
    assert tool.calls == [{"path": "fixture.txt"}]
    recorded = results(loop)
    first = "\n".join(str(message.get("content") or "") for message in provider.requests[1]
                      if message.get("role") == "user")
    assert "_approval" in first and "arguments" in first
    assert "尚未派发" in first
    assert not any(message.get("role") == "tool" for message in provider.requests[1]), "Unexecuted candidates cannot produce tool receipts"
    assert "unknown tool" not in first, "The model needs a placement correction, not the same generic failure"
    assert len(recorded) == 1 and recorded[0].payload["result"] == "fixture checked: fixture.txt"
    assert_no_metadata_tool_cards(loop)
    assert_matched_tool_protocol(loop.continuation_history)


def test_repeated_standalone_metadata_stops_after_three_model_responses_without_running_a_fourth(workspace):
    turns = [tool_turn(metadata(f"bad-{ordinal}")) for ordinal in range(5)]
    turns.append(OfflineProvider.text_turn("must not reach this turn"))
    loop, tool, provider = make_loop(workspace, turns)
    result = asyncio.run(loop.run("不能无限重复错误的说明工具调用"))
    assert result.stop_reason == "error" and provider.calls == 3 and result.turns == 3
    assert "说明" in result.text and "系统不会代写" in result.text and tool.calls == []
    assert results(loop) == []
    assert_no_metadata_tool_cards(loop)
    assert_matched_tool_protocol(loop.continuation_history)


def test_superfluous_detached_metadata_does_not_stop_an_already_explained_real_call(workspace):
    # Existing explicit metadata makes attachment ambiguous, so the bad
    # pseudo-tool cannot be silently assigned to that otherwise valid call.
    turns = [tool_turn(metadata(f"bad-{ordinal}"), action(f"real-{ordinal}", path=f"fixture-{ordinal}.txt", explanation=True))
             for ordinal in range(5)]
    turns.append(OfflineProvider.text_turn("real calls completed"))
    loop, tool, provider = make_loop(workspace, turns)
    result = asyncio.run(loop.run("错误批次达到上限时不得继续执行真实工具"))
    assert result.stop_reason == "end_turn" and provider.calls == 6
    assert tool.calls == [{"path": f"fixture-{ordinal}.txt"} for ordinal in range(5)]
    assert len(results(loop)) == 5
    assert_no_metadata_tool_cards(loop)
    assert_matched_tool_protocol(loop.continuation_history)


def test_a_normal_tool_turn_resets_consecutive_metadata_format_errors(workspace):
    turns = [tool_turn(metadata("first-error")), tool_turn(metadata("second-error")),
             tool_turn(action("normal", explanation=True)),
             tool_turn(metadata("third-error")), tool_turn(metadata("fourth-error")),
             tool_turn(action("second-normal", path="second-fixture.txt", explanation=True)),
             OfflineProvider.text_turn("completed after separated corrections")]
    loop, tool, provider = make_loop(workspace, turns)
    result = asyncio.run(loop.run("正常工具轮应重置连续格式错误次数"))
    assert result.stop_reason == "end_turn" and provider.calls == 7
    assert tool.calls == [{"path": "fixture.txt"}, {"path": "second-fixture.txt"}]
    assert_matched_tool_protocol(loop.continuation_history)


def test_an_unrelated_unknown_tool_retains_its_existing_receipt_and_can_recover(workspace):
    loop, tool, provider = make_loop(workspace, [tool_turn(ToolCall(id="other-unknown", name="not_registered", arguments={
        "_approval": {"purpose": "核查未知工具返回的真实错误。", "effects": ["只请求合成未知工具，不执行文件操作。"]}})),
                                               OfflineProvider.text_turn("tool unavailable")])
    result = asyncio.run(loop.run("不改变其他未知工具的处理"))
    assert result.stop_reason == "end_turn" and provider.calls == 2 and tool.calls == []
    assert len(results(loop)) == 1 and "not_registered" in results(loop)[0].payload["result"]
    assert_matched_tool_protocol(loop.continuation_history)


def test_repeated_missing_explanations_stop_without_dispatch_after_three_responses(workspace):
    turns = [tool_turn(action("missing")) for _ in range(5)]
    turns.append(OfflineProvider.text_turn("must not reach an automatic completion"))
    loop, tool, provider = make_loop(workspace, turns)
    result = asyncio.run(loop.run("缺少公开说明的工具调用不能无限空转"))
    assert result.stop_reason == "error" and result.turns == 3 and provider.calls == 3
    assert tool.calls == [] and results(loop) == []
    uses = [event.payload for event in loop.transcript.replay(loop.session_id) if event.type == EventType.tool_use]
    assert uses == []
    assert not any(event.type in (EventType.approval_request, EventType.approval_decided)
                   for event in loop.transcript.replay(loop.session_id))
    assert_matched_tool_protocol(loop.continuation_history)


def test_mixed_batch_waits_for_explicit_model_correction_then_runs_each_call_once(workspace):
    valid = action("already-explained", path="valid.txt", explanation=True)
    turns = [tool_turn(action("missing"), valid),
             tool_turn(action("missing", explanation=True), valid.model_copy(deep=True))]
    turns.append(OfflineProvider.text_turn("all real calls completed"))
    loop, tool, provider = make_loop(workspace, turns)
    result = asyncio.run(loop.run("整批先补齐公开说明，再各执行一次"))
    assert result.stop_reason == "end_turn" and provider.calls == 3
    assert len(tool.calls) == 2
    assert {call["path"] for call in tool.calls} == {"fixture.txt", "valid.txt"}
    uses = {event.payload["call"]["id"]: event.payload["explanation"]
            for event in loop.transcript.replay(loop.session_id) if event.type == EventType.tool_use}
    assert uses == {call_id: {**EXPLANATION, "source": "agent"} for call_id in ("missing", "already-explained")}
    assert_matched_tool_protocol(loop.continuation_history)


def test_missing_call_executes_only_after_its_model_authored_explanation_is_provided(workspace):
    loop, tool, provider = make_loop(workspace, [tool_turn(action("missing")),
                                               tool_turn(action("missing", explanation=True)),
                                               OfflineProvider.text_turn("completed after adding metadata")])
    result = asyncio.run(loop.run("先补齐说明再执行工具"))
    assert result.stop_reason == "end_turn" and provider.calls == 3
    assert tool.calls == [{"path": "fixture.txt"}]
    recorded = results(loop)
    assert len(recorded) == 1
    assert recorded[0].payload["call_id"] == "missing" and recorded[0].payload["result"] == "fixture checked: fixture.txt"
    assert_matched_tool_protocol(loop.continuation_history)


def test_successfully_repaired_pairs_do_not_count_toward_the_format_error_limit(workspace):
    turns = [tool_turn(metadata(f"metadata-{ordinal}"), action(f"real-{ordinal}", path=f"fixture-{ordinal}.txt"))
             for ordinal in range(4)]
    turns.append(OfflineProvider.text_turn("all explicit pairs corrected"))
    loop, tool, provider = make_loop(workspace, turns)
    result = asyncio.run(loop.run("无歧义修复后的有效调用应继续执行"))
    assert result.stop_reason == "end_turn" and provider.calls == 5
    assert tool.calls == [{"path": f"fixture-{ordinal}.txt"} for ordinal in range(4)]
    assert len(results(loop)) == 4
    assert_matched_tool_protocol(loop.continuation_history)


@pytest.mark.parametrize("detached_count", [1, 2])
def test_ambiguous_detached_metadata_does_not_leak_between_multiple_real_targets(workspace, detached_count):
    detached = [metadata(f"detached-{ordinal}") for ordinal in range(detached_count)]
    calls = [*detached, action("first", path="first.txt"), action("second", path="second.txt")]
    before = deepcopy(serialized(calls))
    first_explanation = {"purpose": "读取第一个合成目标。", "effects": ["只读取 first.txt 的测试内容。"]}
    second_explanation = {"purpose": "读取第二个合成目标。", "effects": ["只读取 second.txt 的测试内容。"]}
    corrected = [action("first", path="first.txt", explanation=first_explanation),
                 action("second", path="second.txt", explanation=second_explanation)]
    loop, tool, provider = make_loop(workspace, [tool_turn(*calls), tool_turn(*corrected),
                                               OfflineProvider.text_turn("both independent calls finished")])
    result = asyncio.run(loop.run("多个目标不应猜测说明归属"))
    assert result.stop_reason == "end_turn" and provider.calls == 3
    assert {call["path"] for call in tool.calls} == {"first.txt", "second.txt"}
    uses = [event.payload["explanation"] for event in loop.transcript.replay(loop.session_id) if event.type == EventType.tool_use]
    assert len(uses) == 2 and all(explanation["source"] == "agent" for explanation in uses)
    assert all(explanation["purpose"] != EXPLANATION["purpose"] and explanation["basis"] == "" for explanation in uses)
    assert len(results(loop)) == 2
    assert serialized(calls) == before
    assert_no_metadata_tool_cards(loop)
    assert_matched_tool_protocol(loop.continuation_history)


def test_multiple_detached_declarations_are_not_guessed_for_one_real_call(workspace):
    calls = [metadata("first-declaration"), metadata("second-declaration"), action("real-call")]
    corrected = action("real-call", explanation={"purpose": "按明确归属读取目标文件。", "effects": ["读取 fixture.txt。"]})
    loop, tool, provider = make_loop(workspace, [tool_turn(*calls), tool_turn(corrected),
                                               OfflineProvider.text_turn("real call completed")])
    result = asyncio.run(loop.run("多个说明声明应由模型明确归属后再执行"))
    assert result.stop_reason == "end_turn" and provider.calls == 3
    assert tool.calls == [{"path": "fixture.txt"}]
    use = next(event.payload for event in loop.transcript.replay(loop.session_id) if event.type == EventType.tool_use)
    assert use["explanation"]["source"] == "agent" and use["explanation"]["purpose"] != EXPLANATION["purpose"]
    assert use["explanation"]["basis"] == ""
    assert_no_metadata_tool_cards(loop)
    assert_matched_tool_protocol(loop.continuation_history)


def test_discarding_detached_metadata_does_not_hide_a_real_unknown_tool_error(workspace):
    unknown = ToolCall(id="real-unknown", name="not_registered", arguments={"_approval": {
        "purpose": "核查真实未知工具错误不被伪说明吞掉。", "effects": ["只提交合成未知工具调用。"],
    }})
    loop, tool, provider = make_loop(workspace, [tool_turn(metadata(), unknown), OfflineProvider.text_turn("unknown tool reported")])
    result = asyncio.run(loop.run("隐藏伪说明卡后仍须展示真实未知工具错误"))
    assert result.stop_reason == "end_turn" and provider.calls == 2 and tool.calls == []
    recorded = results(loop)
    assert len(recorded) == 1 and recorded[0].payload["call_id"] == unknown.id
    assert recorded[0].payload["result"].startswith("[tool error]") and "not_registered" in recorded[0].payload["result"]
    assert_no_metadata_tool_cards(loop)
    assert_matched_tool_protocol(loop.continuation_history)


@pytest.mark.parametrize("segment", [1, 2])
def test_preflight_budget_is_bounded_with_small_harness_segments_and_fresh_for_a_new_user_task(workspace, segment):
    def invalid(call_id):
        return metadata(call_id)

    turns = [tool_turn(invalid(f"first-task-{ordinal}")) for ordinal in range(3)]
    # This second task must get its own chance to correct two mistakes even
    # though the same loop instance ended its previous task at the error limit.
    turns.extend([
        tool_turn(invalid("second-task-first-error")),
        tool_turn(invalid("second-task-second-error")),
        tool_turn(action("second-task-corrected", explanation=True)),
        OfflineProvider.text_turn("new user task corrected successfully"),
    ])
    loop, tool, provider = make_loop(workspace, turns)
    loop.max_turns = segment

    async def run_task(prompt, history=None):
        segments = []
        for ordinal in range(5):
            result = await loop.run(
                prompt if ordinal == 0 else "继续同一个任务",
                history=history,
                context_meta=None if ordinal == 0 else {"continuation": ordinal},
            )
            segments.append(result)
            assert_matched_tool_protocol(loop.continuation_history)
            if result.stop_reason != "max_turns":
                return result, segments
            assert result.segment_boundary is True
            history = deepcopy(loop.continuation_history)
        pytest.fail("A segmented task failed to reach its format-error limit or natural completion")

    async def scenario():
        failed, first_segments = await run_task("第一个任务应在总第三次说明格式错误时停止")
        assert failed.stop_reason == "error" and provider.calls == 3
        assert sum(result.turns for result in first_segments) == 3
        # Explanation repairs stay inside the model preflight. Invalid plans
        # never enter Harness scheduling, even with a one-step segment limit.
        assert [result.turns for result in first_segments] == [3]
        assert tool.calls == []

        recovered, second_segments = await run_task(
            "新用户任务应重置格式错误计数，再补齐说明继续执行",
            history=deepcopy(loop.continuation_history),
        )
        assert recovered.stop_reason == "end_turn"
        assert recovered.text == "new user task corrected successfully"
        assert sum(result.turns for result in second_segments) == 4
        assert provider.calls == 7 and tool.calls == [{"path": "fixture.txt"}]
        assert not any(event.type in (EventType.approval_request, EventType.approval_decided)
                       for event in loop.transcript.replay(loop.session_id))

    asyncio.run(scenario())
