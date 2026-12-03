"""Small, atomic context for model-authored execution-explanation repair.

Source preservation is useful during implementation, but cannot outrank the
protocol and call identities required by this separate metadata request. This
helper never dispatches tools, rewrites their arguments, or fabricates intent.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from code_agent.context.compact import messages_size_chars
from code_agent.context.safety import _DATA_START


REPAIR_PHASE_INSTRUCTION = (
    "当前请求仅为执行前说明补写，不是新的业务执行轮次。"
    "按后续固定协议只返回公开的 explanations JSON；当前请求工具不可用。"
    "仅说明原冻结调用的具体目的、已知事实和预期影响，不执行任务，不作完成承诺，"
    "不输出私有思考或推理过程。原系统安全规则、角色和权限边界继续生效。"
)

TOOL_PLAN_REPAIR_PHASE_INSTRUCTION = (
    "当前请求仅纠正工具调用格式。_approval 不是独立工具；"
    "按原用户目标提交真实工具计划，每个调用必须在 arguments._approval 中提供公开 purpose 和 effects。"
    "候选响应期间不会执行业务工具；不作完成承诺，不输出私有思考或推理过程，"
    "不扩大权限。原系统安全规则、角色和权限边界继续生效。"
)


class ExplanationRepairContextError(ValueError):
    """A required preflight context cannot fit without losing its contract."""

    code = "explanation_repair_context_too_large"

    def __init__(self, required_chars: int, max_chars: int):
        self.required_chars, self.max_chars = required_chars, max_chars
        super().__init__(
            f"执行前说明补写所需上下文为 {required_chars} 字符，超过 {max_chars} 字符预算。"
            "系统规则、用户约束和完整调用编号不能被裁剪；本批工具尚未执行。"
        )


def _content(message: dict[str, Any]) -> str | list[dict[str, str]] | None:
    """Keep original text, without copying private payloads or image bytes."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        # Public input text may accompany images. The explanation request does
        # not re-read pixels or duplicate huge data URLs into working memory.
        parts = [{"type": "text", "text": item["text"]} for item in content
                 if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)]
        return parts or None
    return None


def _message(message: dict[str, Any], content: str | list[dict[str, str]]) -> dict[str, Any]:
    result = {"role": message["role"], "content": deepcopy(content)}
    if "_context_source" in message:
        result["_context_source"] = message["_context_source"]
    return result


def build_explanation_repair_context(
    messages: list[dict[str, Any]], repair_messages: list[dict[str, Any]], max_chars: int,
    *, metadata_only: bool = True,
) -> list[dict[str, Any]]:
    """Retain required control messages atomically, omitting tool history.

    All original system text and every genuine user text remain verbatim and
    in their original roles. This retains the sourced goal and every later
    constraint, instead of guessing which assistant plan is authoritative.
    Runtime notices, memory/source data blocks, tool receipts and assistant
    output are not input authority and are omitted from this metadata request.

    The application's fixed repair-phase system message contains no external
    text. The caller's repair instruction and frozen-ID data remain exactly as
    supplied in user-role messages, including their low-trust wrappers/source
    labels. Nothing is truncated. Exceeding the budget raises a controlled error
    before another model request can run; provider capacity checks still apply.
    When no real tool plan exists yet, ``metadata_only=False`` keeps the phase
    compatible with the caller exposing its ordinary tool schemas for repair.
    """
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 0:
        raise ValueError("执行前说明补写预算必须是非负整数字符数。")
    systems, users = [], []
    for message in messages:
        role = message.get("role")
        if role == "system":
            # System content is immutable, including structured content when a
            # provider supports it. Do not silently drop any original rule.
            systems.append(_message(message, deepcopy(message.get("content"))))
        elif role == "user":
            source = message.get("_context_source")
            if source not in (None, "", "user"):
                continue
            content = _content(message)
            if content is None or isinstance(content, str) and content.startswith(_DATA_START):
                continue
            users.append(_message(message, content))
    repairs = []
    for message in repair_messages:
        if message.get("role") != "user" or not isinstance(message.get("content"), str):
            raise ValueError("执行前说明补写协议必须是完整的用户角色文本消息。")
        repairs.append(_message(message, message["content"]))
    if not repairs:
        raise ValueError("执行前说明补写协议不能为空。")
    phase = REPAIR_PHASE_INSTRUCTION if metadata_only else TOOL_PLAN_REPAIR_PHASE_INSTRUCTION
    result = [*systems, {"role": "system", "content": phase}, *users, *repairs]
    required = messages_size_chars(result)
    if required > max_chars:
        raise ExplanationRepairContextError(required, max_chars)
    return result
