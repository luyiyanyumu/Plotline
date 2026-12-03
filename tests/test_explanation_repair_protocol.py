"""Model-written metadata repair: tolerant envelopes, exact frozen identities."""
from copy import deepcopy
import json

import pytest

from code_agent.agent.explanation_gate import (
    apply_explanation_records, explanation_failure_reason, explanation_repair_messages, inspect_explanation_records,
)
from code_agent.models.approval import APPROVAL_INSTRUCTION, execution_explanation
from code_agent.models.events import ToolCall


def call(identifier="pending", *, metadata=None):
    arguments = {"path": "fixture.py", "content": "UNCHANGED_BUSINESS_CONTENT"}
    if metadata is not None:
        arguments["_approval"] = deepcopy(metadata)
    return ToolCall(id=identifier, name="read_file", arguments=arguments)


def record(identifier="pending", **fields):
    return {"call_id": identifier, "purpose": "核查合成规则中的角色例外。",
            "basis": "以本地合成文件的实际内容为准。", "effects": ["读取 fixture.py，不修改业务文件。"], **fields}


def response(*records, **root_fields):
    return json.dumps({"explanations": list(records), **root_fields}, ensure_ascii=False)


@pytest.mark.parametrize("envelope", [
    lambda payload: payload,
    lambda payload: "说明如下：\n" + payload,
    lambda payload: "```json\n" + payload + "\n```",
    lambda payload: "公开执行前说明：\n```JSON\r\n" + payload + "\r\n```",
    lambda payload: "```json " + payload + " ```",
])
def test_one_unambiguous_metadata_object_accepts_common_public_envelopes(envelope):
    planned = [call()]
    original = deepcopy(planned[0].model_dump())
    result = inspect_explanation_records(planned, envelope(response(record(), summary="公开摘要")))
    assert result.complete and result.reason == "complete"
    assert result.expected_count == result.supplied_count == result.accepted_count == 1
    assert result.missing_fields == []
    repaired = result.calls[0]
    assert repaired.id == planned[0].id and repaired.name == planned[0].name
    assert {key: value for key, value in repaired.arguments.items() if key != "_approval"} == original["arguments"]
    assert execution_explanation(repaired.name, repaired.arguments)["source"] == "agent"
    repaired.arguments["_approval"]["effects"].append("caller mutation")
    assert planned[0].model_dump() == original


def test_each_record_may_nest_public_fields_in_approval_without_copying_unknown_fields():
    explicit = record()
    nested = {"call_id": explicit.pop("call_id"), "_approval": {
        **explicit, "source": "system", "reasoning_content": "PRIVATE_THINKING", "command": "MUST_NOT_EXECUTE",
    }, "thinking": "PRIVATE_ENTRY"}
    result = inspect_explanation_records([call()], response(nested, reasoning_content="PRIVATE_ROOT"))
    assert result.complete
    metadata = result.calls[0].arguments["_approval"]
    assert set(metadata) == {"purpose", "basis", "effects"}
    assert "PRIVATE_" not in json.dumps(metadata) and "MUST_NOT_EXECUTE" not in json.dumps(metadata)
    assert "PRIVATE_" not in str(result.diagnostics())
    assert "UNCHANGED_BUSINESS_CONTENT" not in repr(result)


def test_partial_valid_subset_is_retained_without_becoming_executable_and_only_remaining_ids_are_requested():
    planned = [call("first"), call("second")]
    original = deepcopy([item.model_dump() for item in planned])
    first = inspect_explanation_records(planned, response(record("first")))
    assert not first.complete and first.reason == "missing_calls"
    assert (first.expected_count, first.supplied_count, first.accepted_count) == (2, 1, 1)
    assert [item.id for item in first.calls] == ["first", "second"]
    assert execution_explanation(first.calls[0].name, first.calls[0].arguments)["source"] == "agent"
    assert execution_explanation(first.calls[1].name, first.calls[1].arguments)["source"] == "missing"
    assert apply_explanation_records(planned, response(record("first"))) is None
    messages = explanation_repair_messages(first.calls, feedback=first.diagnostics())
    rows = json.loads(messages[-1]["content"].partition("\n")[2].rpartition("\n")[0])
    assert [item["call_id"] for item in rows] == ["second"]
    assert "尚未覆盖全部待补调用" in messages[0]["content"] and "已接受 1 条" in messages[0]["content"]
    second = inspect_explanation_records(first.calls, response(record("second")))
    assert second.complete and second.expected_count == second.accepted_count == 1
    assert second.calls[0].arguments["_approval"] == first.calls[0].arguments["_approval"]
    assert [item.model_dump() for item in planned] == original


def test_missing_fields_in_one_known_entry_do_not_erase_a_complete_other_entry_or_get_invented():
    planned = [call("first"), call("second", metadata={"purpose": "先前明确提供的目的"})]
    result = inspect_explanation_records(planned, response(record("first"), {"call_id": "second", "effects": ["新影响"]}))
    assert not result.complete and result.reason == "missing_fields" and result.accepted_count == 1
    assert result.calls[1].arguments["_approval"]["purpose"] == "先前明确提供的目的"
    assert result.calls[1].arguments["_approval"]["effects"] == [], "Incomplete new records cannot synthesize missing intent"
    assert result.missing_fields == ["effects", "purpose"], "Feedback must include fields absent from the rejected response"


def test_an_incomplete_response_reports_its_missing_field_even_if_the_original_plan_had_that_field():
    planned = [call(metadata={"purpose": "先前模型的公开目的"})]
    result = inspect_explanation_records(planned, response({"call_id": "pending", "effects": ["新增影响"]}))
    assert not result.complete and result.calls is None and result.reason == "missing_fields"
    assert result.missing_fields == ["effects", "purpose"]


@pytest.mark.parametrize("bad_item,reason", [
    (record("unknown"), "unknown_call_id"),
    (record("pending "), "unknown_call_id"),
    ({"purpose": "missing id", "effects": ["effect"]}, "invalid_record"),
    (record(True), "invalid_record"),
    ({"call_id": "pending", "_approval": "wrong type"}, "invalid_explanation"),
    ({**record(), "_approval": {"purpose": "conflicting purpose"}}, "ambiguous_explanation"),
])
def test_identity_or_declaration_ambiguity_rejects_the_entire_response(bad_item, reason):
    planned = [call("valid"), call()]
    result = inspect_explanation_records(planned, response(record("valid"), bad_item))
    assert not result.complete and result.calls is None and result.reason == reason and result.accepted_count == 0


def test_duplicate_ids_reject_valid_neighbors_instead_of_selecting_one_declaration():
    result = inspect_explanation_records([call("first"), call("second")],
                                         response(record("first"), record("second"), record("second")))
    assert result.calls is None and result.reason == "duplicate_call_id" and result.accepted_count == 0


@pytest.mark.parametrize("payload,reason", [
    ("", "empty_response"),
    ("not JSON", "invalid_json"),
    ("{broken}", "invalid_json"),
    ("[]", "invalid_payload"),
    ('{"summary":"only a caption"}', "invalid_records"),
    ('{"explanations":{}}', "invalid_records"),
    ('{"explanations":[]}', "missing_calls"),
    (response({"call_id": "pending", "purpose": "", "effects": []}), "missing_fields"),
    (response(record()) + "\n" + response(record()), "ambiguous_json"),
    ("```json\n" + response(record()) + "\n```\n```json\n{}\n```", "ambiguous_json"),
    ('{"explanations":[],"explanations":[]}', "ambiguous_json"),
    ('{"explanations":[{"call_id":"pending","call_id":"other","purpose":"x","effects":["y"]}]}', "ambiguous_json"),
    ("说明" * 121 + response(record()), "invalid_json"),
])
def test_failure_diagnostics_are_structural_without_echoing_response(payload, reason):
    result = inspect_explanation_records([call()], payload)
    assert not result.complete and result.calls is None and result.reason == reason
    assert set(result.diagnostics()) == {"reason", "expected_count", "supplied_count", "accepted_count", "missing_fields"}
    assert "UNCHANGED_BUSINESS_CONTENT" not in json.dumps(result.diagnostics())


def test_already_complete_original_declarations_are_preserved_and_detached():
    metadata = {key: value for key, value in record().items() if key != "call_id"}
    original = call("done", metadata={**metadata, "thinking_delta": "PRIVATE_THINKING"})
    result = inspect_explanation_records([original], None)
    assert result.complete and result.reason == "already_complete" and result.expected_count == 0
    assert result.calls[0].arguments["_approval"] == metadata
    assert original.arguments["_approval"]["thinking_delta"] == "PRIVATE_THINKING"


def test_duplicate_frozen_plan_ids_and_empty_plan_cannot_gain_executable_calls():
    assert inspect_explanation_records([call(), call()], response(record())).reason == "invalid_plan"
    empty = inspect_explanation_records([], response())
    assert empty.calls is None and not empty.complete and empty.reason == "no_pending_calls"


def test_feedback_only_includes_known_reason_counts_and_required_field_names():
    messages = explanation_repair_messages([call()], feedback={
        "reason": "PRIVATE_UNKNOWN_REASON", "raw_response": "PRIVATE_RESPONSE",
        "expected_count": True, "supplied_count": "PRIVATE_COUNT", "accepted_count": 2,
        "missing_fields": ["purpose", "effects", "PRIVATE_FIELD"],
    })
    text = messages[0]["content"]
    assert "PRIVATE_" not in text
    assert "已接受 2 条" in text and "仍缺字段：purpose、effects" in text
    assert "有效说明已保留" in text


def test_system_rules_explicitly_separate_normal_calls_and_internal_metadata_only_repair():
    assert "正常提交工具计划时" in APPROVAL_INSTRUCTION
    assert "执行前说明补写模式" in APPROVAL_INSTRUCTION and "call_id/explanations" in APPROVAL_INSTRUCTION
    assert "不重新提交工具调用、代码或命令" in APPROVAL_INSTRUCTION
    assert "系统不会代写或补全" in APPROVAL_INSTRUCTION
    assert "收到缺失说明的反馈时，在真实工具的参数中补齐说明，再提交该调用" not in APPROVAL_INSTRUCTION


def test_public_failure_reason_does_not_echo_unknown_model_text():
    assert explanation_failure_reason("PRIVATE_RAW_MODEL_CONTENT") == "上次响应未通过公开说明校验"
    assert explanation_failure_reason("missing_calls") == "尚未覆盖全部待补调用"
    assert explanation_failure_reason("explanation_repair_context_too_large") == "补写协议、系统规则和用户约束超出可用上下文，未发送残缺请求"
