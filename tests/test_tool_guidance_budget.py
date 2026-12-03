"""Keep shared instructions bounded while preserving public-action contracts."""

from copy import deepcopy
import json
from types import SimpleNamespace

from code_agent.agent.project_team import ProjectTeam
from code_agent.api.app import build_registry
from code_agent.models.approval import APPROVAL_INSTRUCTION, APPROVAL_SCHEMA
from code_agent.tools.builtin.agent_team_tools import register_agent_team_tools
from code_agent.tools.builtin.git_read_tools import GitReadTool


def utf8_size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def test_real_tool_schemas_share_a_small_required_explanation_without_changing_business_parameters(agent_home):
    registry = build_registry()
    register_agent_team_tools(registry, None)
    assert {"edit_file", "edit_many", "write_file", "delegate_agent", "bash"} <= set(registry.names())
    schemas = registry.schemas()
    for schema in schemas:
        original = deepcopy(registry.get(schema["name"]).parameters)
        parameters = deepcopy(schema["parameters"])
        assert "_approval" in parameters["required"]
        assert parameters["properties"].pop("_approval") == APPROVAL_SCHEMA
        remaining_required = [name for name in parameters["required"] if name != "_approval"]
        if "required" in original:
            parameters["required"] = remaining_required
        else:
            assert remaining_required == []
            parameters.pop("required")
        assert parameters == original
    # This repeated fragment previously used 598 bytes per tool. Extra prose
    # belongs in the one system instruction, rather than multiplying by N tools.
    assert utf8_size(APPROVAL_SCHEMA) <= 380
    assert len(APPROVAL_INSTRUCTION) <= 560
    assert APPROVAL_SCHEMA["required"] == ["purpose", "effects"]
    assert APPROVAL_SCHEMA["additionalProperties"] is False
    assert APPROVAL_SCHEMA["properties"] == {
        "purpose": {"type": "string", "minLength": 1, "maxLength": 4000},
        "basis": {"type": "string", "maxLength": 800},
        "effects": {"type": "array", "minItems": 1, "maxItems": 12,
                    "items": {"type": "string", "minLength": 1, "maxLength": 2000}},
    }


def test_bounded_lead_guidance_keeps_scope_evidence_and_parallel_delivery_obligations():
    fake = SimpleNamespace(
        _row=lambda sid: {"project_id": "fixture", "lead_session_id": "lead", "role": "lead",
                          "session_id": "lead", "depth": 0},
        limits=lambda: {"max_depth": 3, "max_parallel": 2},
        _result_context=lambda row: "",
    )
    guidance = ProjectTeam.role_context(fake, SimpleNamespace(session_id="lead"))
    assert len(guidance) <= 1800
    for obligation in (
        "你可以自行运行测试", "原生 read_file/grep/glob/list_dir/git_read", "复用相同版本证据",
        "独立委派同轮发出，主线程同时推进", "只读和规划阶段继续只读", "write_paths=[] 为只读",
        "['.'] 独占全工作区", "不得执行任意 Shell/未知副作用工具", "depends_on 绑定准确执行",
        "准确 session_id 与 activation_id", "不把自述、源码推断", "不得通过委派绕过限制",
    ):
        assert obligation in guidance
    assert "delegate builds and tests" not in GitReadTool.description
    assert "current agent may run builds/tests" in GitReadTool.description
