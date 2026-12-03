"""Mandatory public declarations are model-authored and precede dispatch."""
from copy import deepcopy

import pytest

from code_agent.models.approval import (
    APPROVAL_INSTRUCTION, approval_parameters, execution_explanation,
    require_execution_explanation,
)


@pytest.mark.parametrize("metadata", [None, {}, {"purpose": "读取实际校验规则"},
                                     {"effects": ["读取 fixture.py"]}, {"basis": "已知事实"}])
def test_missing_public_fields_are_never_filled_from_tool_or_arguments(metadata):
    arguments = {"command": "PRIVATE_COMMAND", "path": "PRIVATE_PATH", "_approval": metadata}
    before = deepcopy(arguments)
    explanation = execution_explanation("read_file", arguments)
    assert explanation["source"] == "missing"
    assert "PRIVATE_" not in str(explanation)
    with pytest.raises(ValueError, match="本次调用尚未执行"):
        require_execution_explanation("read_file", arguments)
    assert arguments == before


@pytest.mark.parametrize("claimed_source", ["agent", "system", "mixed", "missing"])
def test_complete_explicit_public_fields_are_kept_without_claimed_provenance(claimed_source):
    arguments = {"path": "fixture.py", "_approval": {
        "purpose": "核对上传校验是否保留角色例外", "effects": ["读取 fixture.py 的实际规则"],
        "source": claimed_source, "reasoning_content": "PRIVATE_REASONING",
    }}
    explanation = require_execution_explanation("read_file", arguments)
    assert explanation == {"purpose": arguments["_approval"]["purpose"], "basis": "",
                           "effects": arguments["_approval"]["effects"], "source": "agent"}
    assert "PRIVATE_REASONING" not in str(explanation)


def test_model_schema_requires_the_explanation_without_rewriting_business_parameters():
    parameters = {"type": "object", "properties": {"path": {"type": "string"}},
                  "required": ["path"], "additionalProperties": False}
    before = deepcopy(parameters)
    schema = approval_parameters(parameters)
    assert schema["required"] == ["path", "_approval"]
    assert schema["properties"]["_approval"]["required"] == ["purpose", "effects"]
    assert approval_parameters(schema)["required"] == ["path", "_approval"]
    assert parameters == before
    assert "必须先向用户说明" in APPROVAL_INSTRUCTION and "系统不会代写或补全" in APPROVAL_INSTRUCTION
    assert "不展开内部思考或逐步推理链" in APPROVAL_INSTRUCTION
