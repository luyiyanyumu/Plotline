"""Public action explanations, separate from executable arguments and reasoning."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Any, Collection

if TYPE_CHECKING:
    from code_agent.models.events import ToolCall


APPROVAL_ARGUMENT = "_approval"
MISPLACED_APPROVAL_MESSAGE = (
    "执行说明位置错误：_approval 是工具参数字段，不是可调用工具。"
    "请保持真实工具名和业务参数，把 purpose、可选 basis、effects 放在该调用的 arguments._approval 对象中；"
    "不要单独调用 _approval，也不要把说明单独发给另一个工具。"
    '例如 {"name":"read_file","arguments":{"path":"目标文件","_approval":'
    '{"purpose":"本次读取的具体目的","effects":["将读取的文件及预期获得的证据"]}}}。'
    "本条无效调用未执行任何业务操作。"
)
APPROVAL_INSTRUCTION = (
    "每次工具调用前，必须先向用户说明准备做什么、为什么做；"
    "正常提交工具计划时，在同一真实调用的 arguments._approval 中提供非空 purpose 和具体 effects，basis 可选。"
    "purpose 是执行前展示的一句公开操作目的，无需另发重复正文；"
    "effects 列出将检查或修改的文件、运行的程序、访问的服务及预期结果；basis 仅概括已知事实或依据。"
    "_approval 不是工具名，不能单独调用。"
    '例如 read_file 参数 {"path":"目标文件","_approval":{"purpose":"本次读取目的","effects":["预期证据"]}}。'
    "说明针对当前操作，不展开内部思考或逐步推理链，不复制推理流；不能只写‘需要权限’或命令，不能把预期结果说成已验证。"
    "公开说明不授予权限、不改变工具行为。系统不会代写或补全模型缺失的说明；缺少 purpose 或 effects 不执行。"
    "进入‘执行前说明补写模式’时，原调用和业务参数已冻结且尚未执行；"
    "只按 call_id/explanations 协议补写剩余编号，不重新提交工具调用、代码或命令。"
    "补写模式没有可执行工具，不得改写原操作、重复已保留说明或重做已执行操作。"
)
# Field meanings are taught once in APPROVAL_INSTRUCTION. Keep the repeated
# model-facing schema small without removing any validation constraint.
APPROVAL_SCHEMA = {
    "type": "object",
    "description": "Model-authored public explanation; not a tool.",
    "properties": {
        "purpose": {"type": "string", "minLength": 1, "maxLength": 4000},
        "basis": {"type": "string", "maxLength": 800},
        "effects": {"type": "array", "minItems": 1, "maxItems": 12,
                    "items": {"type": "string", "minLength": 1, "maxLength": 2000}},
    },
    "required": ["purpose", "effects"],
    "additionalProperties": False,
}


def approval_details(value: Any) -> dict[str, Any]:
    """Keep explicit explanations only; never infer intent from commands."""
    value = value if isinstance(value, dict) else {}
    purpose = value.get("purpose")
    purpose = purpose.strip()[:4000] if isinstance(purpose, str) else ""
    effects = value.get("effects")
    if isinstance(effects, str):
        effects = [effects]
    effects = [item.strip()[:2000] for item in effects if isinstance(item, str) and item.strip()][:12] if isinstance(effects, list) else []
    return {"purpose": purpose, "effects": effects,
            "purpose_source": "agent" if purpose else "missing"}


def tool_explanation_details(value: Any) -> dict[str, Any]:
    """Persist only bounded, explicitly public fields; never inspect thinking streams."""
    value = value if isinstance(value, dict) else {}
    approval = approval_details(value)
    purpose = approval["purpose"][:800]
    basis = value.get("basis")
    basis = basis.strip()[:800] if isinstance(basis, str) else ""
    effects = [item[:400] for item in approval["effects"][:6]]
    return {"purpose": purpose, "basis": basis, "effects": effects,
            "source": "agent" if purpose or basis or effects else "missing"}


def executable_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
    """Reserved metadata never reaches policies, leases or tool execution."""
    return {key: value for key, value in arguments.items() if key != APPROVAL_ARGUMENT}


def missing_approval_fields(explanation: dict[str, Any]) -> list[str]:
    """Check normalized public fields; no inferred intent or private trace fallback."""
    return [key for key in ("purpose", "effects") if not explanation.get(key)]


def execution_explanation(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Keep the model's public explanation without supplying missing intent.

    Incomplete declarations remain explicitly missing for the caller's
    preflight. Commands, file contents, reasoning and model-supplied source
    labels never supply explanation fields. This performs no IO or model call.
    """
    declared = tool_explanation_details(arguments.get(APPROVAL_ARGUMENT))
    return {**declared, "source": "missing" if missing_approval_fields(declared) else "agent"}


def require_execution_explanation(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate the mandatory public step before any tool is dispatched."""
    explanation = execution_explanation(tool_name, arguments)
    missing = missing_approval_fields(explanation)
    if missing:
        raise ValueError(
            "执行前说明不完整，缺少 " + "、".join(missing) + "。"
            "请在同一个真实工具调用的 arguments._approval 中补齐公开目的和预期影响；"
            "本次调用尚未执行，_approval 不是独立工具。"
        )
    return explanation


def attach_detached_tool_explanation(calls: list[ToolCall], available_tools: Collection[str]) -> list[ToolCall]:
    """Repair one explicit explanation paired with exactly one available call.

    No target is inferred across calls or turns. Existing explanations and all
    executable arguments retain their original authority and values.
    """
    if len(calls) != 2:
        return calls
    metadata = [call for call in calls if call.name == APPROVAL_ARGUMENT]
    actual = [call for call in calls if call.name != APPROVAL_ARGUMENT]
    if len(metadata) != 1 or len(actual) != 1:
        return calls
    target = actual[0]
    if target.name not in available_tools or APPROVAL_ARGUMENT in target.arguments:
        return calls
    explanation = approval_details(metadata[0].arguments)
    if missing_approval_fields(explanation):
        return calls
    public = {key: explanation[key] for key in ("purpose", "effects")}
    basis = tool_explanation_details(metadata[0].arguments)["basis"]
    if basis:
        public["basis"] = basis
    return [target.model_copy(update={"arguments": {**target.arguments, APPROVAL_ARGUMENT: public}})]


def approval_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    """Decorate a schema copy without mutating tool/MCP input definitions."""
    schema = deepcopy(parameters)
    if schema.get("type", "object") == "object":
        schema.setdefault("properties", {})[APPROVAL_ARGUMENT] = deepcopy(APPROVAL_SCHEMA)
        # This is the model-facing schema only. Reserved explanation metadata
        # is validated before dispatch and stripped from business arguments.
        required = list(schema.get("required", []))
        if APPROVAL_ARGUMENT not in required:
            required.append(APPROVAL_ARGUMENT)
        schema["required"] = required
    return schema
