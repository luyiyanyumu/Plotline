"""Validate model-authored public explanations without dispatching tools."""
from __future__ import annotations

from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import dataclass, field
import json
import re
from typing import Any

from code_agent.context.safety import data_message
from code_agent.models.approval import (
    APPROVAL_ARGUMENT, executable_arguments, execution_explanation, missing_approval_fields,
)
from code_agent.models.events import ToolCall

MAX_EXPLANATION_ATTEMPTS = 3
_MAX_REPAIR_PREFIX = 240
_MAX_REPAIR_TEXT = 256_000


@dataclass(frozen=True)
class ExplanationInspection:
    """Safe diagnostics plus a detached, optionally partially repaired plan.

    A partial plan is working data only; callers must require ``complete``
    before dispatch. The default repr intentionally excludes business data.
    """

    calls: list[ToolCall] | None = field(repr=False)
    complete: bool
    reason: str
    expected_count: int
    supplied_count: int
    accepted_count: int
    missing_fields: list[str]

    def diagnostics(self) -> dict[str, Any]:
        """Public structural evidence only, without model text or arguments."""
        return {"reason": self.reason, "expected_count": self.expected_count,
                "supplied_count": self.supplied_count, "accepted_count": self.accepted_count,
                "missing_fields": list(self.missing_fields)}


class _AmbiguousJSON(ValueError):
    pass


def _unique_members(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _AmbiguousJSON("duplicate member")
        result[key] = value
    return result


def _public_prefix(value: str) -> bool:
    # A short caption can precede one JSON object. Brackets/fences in that
    # caption could instead be a second payload; do not select between them.
    return len(value) <= _MAX_REPAIR_PREFIX and not any(token in value for token in ("{", "}", "[", "]", "```"))


def _decode_explanation_payload(text: str | None) -> tuple[Any, str]:
    if not isinstance(text, str) or not text.strip():
        return None, "empty_response"
    body = text.strip()
    if len(body) > _MAX_REPAIR_TEXT:
        return None, "response_too_large"
    if "```" in body:
        fence = re.fullmatch(r"([^`]*?)```(?:json)?[ \t]*(?:\r?\n)?([\s\S]*?)(?:\r?\n)?```\s*", body, re.I)
        if not fence or not _public_prefix(fence[1]):
            return None, "ambiguous_json"
        body = fence[2].strip()
    elif body and body[0] not in "{[":
        first = body.find("{")
        if first < 0 or not _public_prefix(body[:first]):
            return None, "invalid_json"
        body = body[first:]
    try:
        decoder = json.JSONDecoder(object_pairs_hook=_unique_members)
        payload, end = decoder.raw_decode(body)
        if body[end:].strip():
            return None, "ambiguous_json"
    except _AmbiguousJSON:
        return None, "ambiguous_json"
    except (ValueError, TypeError, RecursionError):
        return None, "invalid_json"
    return payload, ""


def _copy_public_call(call: ToolCall, metadata: dict[str, Any] | None = None) -> ToolCall:
    arguments = deepcopy(executable_arguments(call.arguments))
    if metadata is not None or APPROVAL_ARGUMENT in call.arguments:
        public = metadata if metadata is not None else execution_explanation(call.name, call.arguments)
        arguments[APPROVAL_ARGUMENT] = {key: deepcopy(public[key]) for key in ("purpose", "basis", "effects")}
    return call.model_copy(update={"arguments": arguments}, deep=True)


def _record_public_fields(item: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    nested = item.get(APPROVAL_ARGUMENT)
    if APPROVAL_ARGUMENT in item and not isinstance(nested, dict):
        return None, "invalid_explanation"
    public = {key: item[key] for key in ("purpose", "basis", "effects") if key in item}
    if isinstance(nested, dict):
        for key in ("purpose", "basis", "effects"):
            if key in nested:
                if key in public and public[key] != nested[key]:
                    return None, "ambiguous_explanation"
                public[key] = nested[key]
    return execution_explanation("", {APPROVAL_ARGUMENT: public}), ""


def explanation_issues(calls: list[ToolCall]) -> list[dict[str, Any]]:
    return [{"tool": call.name, "missing": missing}
            for call in calls
            if (missing := missing_approval_fields(execution_explanation(call.name, call.arguments)))]


def _identity(call: ToolCall) -> str:
    # JSON identity distinguishes true from 1 and preserves business arguments.
    return json.dumps([call.name, executable_arguments(call.arguments)],
                      ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def align_explained_calls(planned: list[ToolCall], proposed: list[ToolCall]) -> list[ToolCall] | None:
    """Attach only authored metadata to the unchanged original batch.

    Provider-generated IDs may change during regeneration; match the complete
    typed business arguments and occurrence counts. Never add, omit or change
    an operation while repairing its description.
    """
    if len(planned) != len(proposed):
        return None
    buckets: dict[str, deque[ToolCall]] = defaultdict(deque)
    for call in proposed:
        buckets[_identity(call)].append(call)
    aligned = []
    for original in planned:
        options = buckets[_identity(original)]
        if not options:
            return None
        candidate = options.popleft()
        source = original if not explanation_issues([original]) else candidate
        public = execution_explanation(source.name, source.arguments)
        if missing_approval_fields(public):
            return None
        metadata = {key: deepcopy(public[key]) for key in ("purpose", "basis", "effects")}
        aligned.append(original.model_copy(update={
            "arguments": {**deepcopy(executable_arguments(original.arguments)), APPROVAL_ARGUMENT: metadata},
        }))
    return aligned


def inspect_explanation_records(planned: list[ToolCall], text: str | None) -> ExplanationInspection:
    """Inspect one unambiguous response and retain complete valid subsets.

    Calls/arguments/IDs stay frozen. Unknown or repeated identities, conflicting
    declarations and ambiguous JSON invalidate the whole response. A known
    entry missing public fields is merely incomplete: other complete entries
    can be retained, but none of this batch is executable until complete.
    """
    pending = [call for call in planned if explanation_issues([call])]
    expected = len(pending)
    original_missing = sorted({field for issue in explanation_issues(planned) for field in issue["missing"]})

    def rejected(reason: str, supplied: int = 0, response_missing: set[str] | None = None) -> ExplanationInspection:
        missing = sorted(set(original_missing) | (response_missing or set()))
        return ExplanationInspection(None, False, reason, expected, supplied, 0, missing)

    if not planned:
        return rejected("no_pending_calls")
    identifiers = [call.id for call in planned]
    if any(not isinstance(identifier, str) or not identifier for identifier in identifiers) or len(set(identifiers)) != len(identifiers):
        return rejected("invalid_plan")
    if not pending:
        return ExplanationInspection([_copy_public_call(call) for call in planned], True,
                                     "already_complete", 0, 0, 0, [])
    payload, error = _decode_explanation_payload(text)
    if error:
        return rejected(error)
    if not isinstance(payload, dict):
        return rejected("invalid_payload")
    items = payload.get("explanations")
    if not isinstance(items, list):
        return rejected("invalid_records")
    supplied = len(items)
    needed, seen, accepted = {call.id for call in pending}, set(), {}
    incomplete_fields = set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("call_id"), str):
            return rejected("invalid_record", supplied)
        identifier = item["call_id"]
        if identifier not in needed:
            return rejected("unknown_call_id", supplied)
        if identifier in seen:
            return rejected("duplicate_call_id", supplied)
        seen.add(identifier)
        public, error = _record_public_fields(item)
        if error:
            return rejected(error, supplied)
        missing = missing_approval_fields(public)
        if missing:
            incomplete_fields.update(missing)
            continue
        accepted[identifier] = {key: deepcopy(public[key]) for key in ("purpose", "basis", "effects")}
    if not accepted:
        return rejected("missing_fields" if incomplete_fields else "missing_calls", supplied, incomplete_fields)
    calls = [_copy_public_call(call, accepted.get(call.id)) for call in planned]
    remaining = explanation_issues(calls)
    complete = not remaining
    reason = "complete" if complete else "missing_fields" if incomplete_fields else "missing_calls"
    missing = sorted(incomplete_fields | {field for issue in remaining for field in issue["missing"]})
    return ExplanationInspection(calls, complete, reason, expected, supplied, len(accepted), missing)


def apply_explanation_records(planned: list[ToolCall], text: str | None) -> list[ToolCall] | None:
    """Compatibility API: only a fully explained plan can become executable."""
    result = inspect_explanation_records(planned, text)
    return result.calls if result.complete else None


_REPAIR_REASONS = {
    "empty_response": "未收到可用的公开说明",
    "response_too_large": "说明响应超过长度限制",
    "invalid_json": "说明不是可解析的单一 JSON 对象",
    "ambiguous_json": "响应有多个 JSON 片段、重复成员或无法确定的格式",
    "invalid_payload": "JSON 根节点应为对象",
    "invalid_records": "缺少 explanations 数组",
    "invalid_record": "说明条目缺少字符串 call_id",
    "unknown_call_id": "返回了待补列表之外的 call_id",
    "duplicate_call_id": "同一个 call_id 被重复返回",
    "invalid_explanation": "_approval 应为公开说明对象",
    "ambiguous_explanation": "同一条目的公开说明字段互相冲突",
    "missing_fields": "部分说明仍缺少公开目的或预期影响",
    "missing_calls": "尚未覆盖全部待补调用",
    "invalid_plan": "原计划的调用编号无法唯一关联",
    "no_pending_calls": "尚无可关联的真实工具调用",
    "changed_business_arguments": "补写改变了原计划的工具或业务参数",
    "missing_metadata": "原调用没有完整执行前说明",
    "detached_metadata": "说明未关联到真实工具调用",
    "explanation_repair_context_too_large": "补写协议、系统规则和用户约束超出可用上下文，未发送残缺请求",
}


def explanation_failure_reason(code: str) -> str:
    """Translate only recognized structural codes, never raw model content."""
    return _REPAIR_REASONS.get(code, "上次响应未通过公开说明校验") if isinstance(code, str) else "上次响应未通过公开说明校验"


def _feedback_instruction(feedback: dict[str, Any] | None) -> str:
    if not isinstance(feedback, dict):
        return ""
    reason = feedback.get("reason")
    label = explanation_failure_reason(reason)
    counts = {}
    for key in ("expected_count", "supplied_count", "accepted_count"):
        value = feedback.get(key)
        if type(value) is int and value >= 0:
            counts[key] = min(value, 10_000)
    fields = feedback.get("missing_fields")
    missing = [key for key in ("purpose", "effects") if isinstance(fields, (list, tuple)) and key in fields]
    result = "[上次说明校验反馈] " + label + "。"
    if counts:
        labels = {"expected_count": "待补", "supplied_count": "收到", "accepted_count": "已接受"}
        result += "、".join(f"{labels[key]} {value} 条" for key, value in counts.items()) + "。"
    if missing:
        result += "仍缺字段：" + "、".join(missing) + "。"
    return result + "有效说明已保留；只为下方仍待补的编号提供完整说明。"


def explanation_repair_messages(
    planned: list[ToolCall], *, max_chars: int = 6000, feedback: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if planned:
        instruction = (
            "[执行前说明校验] 当前为执行前说明补写模式。上一次候选调用尚未派发，本批工具一个也没有执行。"
            "系统已冻结原始工具和业务参数，你只补写公开说明，系统不会代写。"
            "本次不要调用任何工具，也不用重新生成代码或命令。只返回一个JSON对象，格式为"
            '{"explanations":[{"call_id":"下面的调用编号","purpose":"一句话具体目的",'
            '"basis":"可选的已知事实","effects":["具体预期影响"]}]}。'
            "按下面编号逐条填写，每条必须有非空purpose和effects；不能遗漏、增加或重复编号。"
            "说明必须针对用户任务，不是私有推理，不能把预期结果说成已验证。"
            "_approval是正常调用的说明字段，不是独立工具；此前已执行的调用不会重试。"
        )
        notice = _feedback_instruction(feedback)
        if notice:
            instruction += "\n" + notice
        rows = []
        for call in planned:
            if not explanation_issues([call]):
                continue
            brief = {}
            for key, value in executable_arguments(call.arguments).items():
                if isinstance(value, str):
                    brief[key] = (f"[字符串，{len(value)} 字符]" if key in {"content", "old_string", "new_string"}
                                  else value[:240] + ("…" if len(value) > 240 else ""))
                elif value is None or isinstance(value, (int, float, bool)):
                    brief[key] = value
                else:
                    brief[key] = "[复合参数，已冻结]"
            rows.append({"call_id": call.id, "name": call.name, "argument_summary": brief,
                         "provided_explanation": execution_explanation(call.name, call.arguments)})
        def encode() -> str:
            return json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
        limit = max(256, int(max_chars))
        # Keep every required identity even under a small history budget. It
        # is better to drop a hint than to clip a JSON list and lose call IDs.
        if len(encode()) > limit:
            for row in rows:
                row.pop("provided_explanation", None)
        if len(encode()) > limit:
            for row in rows:
                summary = row["argument_summary"]
                row["argument_summary"] = {key: str(summary[key])[:80] for key in ("path", "command", "url", "name") if key in summary}
        if len(encode()) > limit:
            for row in rows:
                row.pop("argument_summary", None)
        payload = encode()
        payload = payload.replace("【", "\\u3010").replace("】", "\\u3011")
        return [{"role": "user", "content": instruction, "_context_source": "auto"},
                {**data_message(payload, "仅待模型补写说明的冻结调用摘要"), "_context_source": "auto"}]
    instruction = (
        "[执行前说明校验] 上一次候选调用尚未派发，本批工具一个也没有执行。"
        "执行前说明必须由你提供，系统不会代写。请重新提交同一批真实工具调用，"
        "每个调用都在 arguments._approval 中提供非空 purpose 和具体 effects（basis 可选）。"
        "purpose 是给用户的一句话行动目的，不是私有推理；不要复制内部思考。"
        "只补说明，不改变、增加或省略下面计划中的工具名和业务参数，不能把预期结果说成已验证。"
        "_approval 不是独立工具。不要重试此前已经执行完成的调用。"
    )
    notice = _feedback_instruction(feedback)
    if notice:
        instruction += "\n" + notice
    return [{"role": "user", "content": instruction, "_context_source": "auto"}]
