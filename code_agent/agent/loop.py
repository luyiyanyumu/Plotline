"""Code-agent adapters around the official DeepSeek Harness driver.

The pinned dsh-agent-loop owns turn/step and tool scheduling. This module adapts
model requests, mandatory public preflight, permission-checked Python tools and
product events. Explanation repair is bounded and never dispatches tools.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from code_agent.agent.explanation_gate import (
    MAX_EXPLANATION_ATTEMPTS,
    align_explained_calls,
    explanation_failure_reason,
    explanation_issues,
    explanation_repair_messages,
    inspect_explanation_records,
)
from code_agent.agent.source_context import SourceContext
from code_agent.agent.text_tool_output import is_text_tool_call
from code_agent.agent.tool_runtime import ToolRuntimeMixin
from code_agent.context.explanation_repair import (
    ExplanationRepairContextError,
    build_explanation_repair_context,
)
from code_agent.context.images import ImageInbox
from code_agent.context.prompt import (
    assemble,
    compose_prompt_with_attachments,
    history_budget,
    provider_messages,
    request_context_budget,
)
from code_agent.context.safety import _DATA_START, ANTI_INJECTION_RULE, wrap_untrusted
from code_agent.context.task_working_memory import (
    TaskWorkingMemory,
    is_task_working_memory,
)
from code_agent.extensions.artifacts import ArtifactDeliveryResult
from code_agent.harness import run_harness
from code_agent.models.approval import (
    APPROVAL_ARGUMENT,
    APPROVAL_INSTRUCTION,
    MISPLACED_APPROVAL_MESSAGE,
    attach_detached_tool_explanation,
    executable_arguments,
    execution_explanation,
)
from code_agent.models.events import (
    Event,
    EventType,
    ModelTurn,
    ProviderPayload,
    TokenUsage,
    ToolCall,
    assistant_message,
    new_id,
)
from code_agent.permissions.hooks import PermissionManager
from code_agent.providers.base import (
    GenerationOptions,
    Provider,
    current_generation_options,
    generation_options,
)
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.base import ToolContext
from code_agent.tools.builtin.image_tools import queue_attachment_images
from code_agent.tools.registry import ToolRegistry

DEFAULT_MAX_TURNS = max(0, int(os.environ.get("CODE_AGENT_MAX_TURNS", "0")))
TOOL_PARALLEL = os.environ.get("CODE_AGENT_TOOL_PARALLEL", "1") != "0"
TOOL_TIMEOUT_DEFAULT = float(os.environ.get("CODE_AGENT_TOOL_TIMEOUT_DEFAULT", "0"))
REMEMBER_FAILURES = os.environ.get("CODE_AGENT_REMEMBER_FAILURES", "1") != "0"
DEFAULT_SYSTEM_PROMPT = (
    "你是 Code-agent，一个运行在用户本地/服务器上的智能体助手。"
    "用户要求做事时，在授权范围内直接使用工具推进到可交付结果。"
    "按需读取、精确编辑和验证，复用已有结果；独立读取可以并行。"
    "源码定位与读取优先使用原生 glob、grep、read_file、list_dir、git_read，"
    "独立只读查询放在同一轮并行；不要反复启动 Bash 用 sed/head/cat 切碎读取同一文件。"
    "已经读到的同版本源码应直接复用，需要更多上下文时一次读取相关完整范围；"
    "确认修改点后推进编辑和针对性验证，避免持续搜索而不落实修改。"
    "用户要求实现时，以当前工作树的源码和已有完成标准推进下一项未完成动作；"
    "只有需求或关键事实改变时再更新计划，不用反复规划替代编辑和验证。"
    "Git 状态与历史只用于确认变更边界或具体线索；已取得结果应复用，"
    "不要反复查询 status/log/show 代替检查当前实现和完成修改。"
    "根据真实工具输出处理失败，不绕过权限和审批，不虚构成功。"
    "执行修改后运行相关验证，根据结果交付；无法继续时说明具体阻碍与未完成项。"
    "用户明确要求文件时，用当前可用且获准的交付工具将成品附在会话中。"
    "短文本文件可用 deliver_file；脚本生成的文件或其他已有产物用 present 提交路径。"
    "确认交付成功后简要说明结果。"
    "用简体中文简明报告实际进展和结果。" + APPROVAL_INSTRUCTION + ANTI_INJECTION_RULE
)
_PARALLEL_READS = frozenset({
    "read_file", "list_dir", "git_read", "glob", "grep", "read_image", "code_map", "code_search", "code_graph",
    "code_features", "code_symbols", "kb_search", "web_search", "web_fetch",
    "git_status", "git_diff", "git_log", "read_agent_execution", "team_list", "job_status", "job_output",
})


@dataclass
class LoopResult:
    text: str
    stop_reason: str
    turns: int
    usage: TokenUsage
    events: list[Event] = field(default_factory=list)
    segment_boundary: bool = False


class AgentLoop(ToolRuntimeMixin):
    """Keep the product API while the official JS engine owns execution."""

    def __init__(
        self, provider: Provider, registry: ToolRegistry, permissions: PermissionManager,
        transcript: TranscriptStore, session_id: str | None = None, workspace: Path | None = None,
        max_turns: int = DEFAULT_MAX_TURNS, system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        on_event=None, on_tool_executed=None, history_max_chars: int | None = None,
        reuse_schema_budget: bool = False, breaker=None, on_question=None, fs_observation=None,
        jobs=None, on_pending_notes=None, repeat_reminder=None, shells=None,
        before_tool_dispatch=None, after_tool_dispatch=None, before_model_turn=None,
        on_model_usage=None, memory_root: Path | None = None, session_memory_root: Path | None = None,
        project_id: str = "", execution_progress=None, code_question=None,
        history_ceiling_chars: int | None = None, on_history_budget=None,
        source_context: SourceContext | None = None, working_checkpoint: dict[str, Any] | None = None,
        context_window_tokens: int | None = None, max_output_tokens: int | None = None,
    ):
        self.provider, self.registry, self.permissions = provider, registry, permissions
        self.transcript, self.session_id = transcript, session_id or new_id("s_")
        self.workspace = Path(workspace) if workspace is not None else Path.cwd()
        self.max_turns, self.system_prompt = max_turns, system_prompt
        self.on_event, self.on_tool_executed = on_event, on_tool_executed
        self.history_max_chars = history_max_chars
        self.history_ceiling_chars, self.on_history_budget = history_ceiling_chars, on_history_budget
        self.selected_history_chars = history_max_chars if history_max_chars is not None else history_budget()
        self.reuse_schema_budget = reuse_schema_budget
        self.on_question, self.fs_observation = on_question, fs_observation
        self.jobs, self.on_pending_notes, self.shells = jobs, on_pending_notes, shells
        self.before_tool_dispatch, self.after_tool_dispatch = before_tool_dispatch, after_tool_dispatch
        self.before_model_turn, self.on_model_usage = before_model_turn, on_model_usage
        self.memory_root = Path(memory_root) if memory_root is not None else self.workspace
        self.session_memory_root = Path(session_memory_root) if session_memory_root is not None else self.memory_root
        self.project_id = project_id
        self.tool_timeout_default, self.remember_failures = TOOL_TIMEOUT_DEFAULT, REMEMBER_FAILURES
        # Old task controllers remain inert; source evidence only supplies
        # bounded context and reminders, never a second execution loop.
        self._source_context = (source_context if source_context is not None
                                and source_context.workspace == self.workspace.resolve() else SourceContext(self.workspace))
        self._working_checkpoint_seed = working_checkpoint
        self._task_memory: TaskWorkingMemory | None = None
        self._has_started = False
        self.continuation_history: list[dict[str, Any]] = []
        self._protocol_state: dict[tuple[str, ...], ProviderPayload] = {}
        self._protocol_refs: dict[str, ProviderPayload] = {}
        self._schemas = self.registry.schemas()
        self._schema_definitions = [row.get("function", row) for row in self._schemas]
        self._request_budget = request_context_budget(
            context_window_tokens, system_prompt=self.system_prompt, tools=self._schemas,
            max_output_tokens=max_output_tokens,
            model=getattr(self.provider, "model", ""),
        )
        self._has_request_capacity = bool(context_window_tokens and context_window_tokens > 0)

    def _working_history_budget(self) -> int:
        return self.history_max_chars if self.history_max_chars is not None else history_budget()

    def _emit(self, ctx: ToolContext, type: EventType, payload: dict, persist: bool = True) -> Event:
        event = super()._emit(ctx, type, payload, persist=persist)
        if persist and self._task_memory is not None:
            self._task_memory.observe(event)
            if self._task_memory.checkpoint_due(final=type == EventType.done):
                super()._emit(ctx, EventType.session_meta, {
                    "kind": "work_checkpoint", "work_checkpoint": self._task_memory.checkpoint(),
                })
        return event

    def _fit_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ceiling = self.history_ceiling_chars if "CODE_AGENT_HISTORY_BUDGET" not in os.environ else None
        budget = self._working_history_budget()
        if self._has_request_capacity:
            budget = self._request_budget.history_char_limit(messages)
            # Source retention must use the same full-request limit as ordinary
            # history, rather than expanding independently past token pressure.
            ceiling = None
        fitted = self._source_context.fit(messages, max_chars=budget, ceiling_chars=ceiling)
        self.selected_history_chars = self._source_context.selected_budget
        if self.on_history_budget is not None:
            self.on_history_budget(self.selected_history_chars)
        return fitted

    async def _dispatch_tool_leased(self, tc: ToolCall, ctx: ToolContext, **kwargs) -> str:
        before = self._source_context.begin(tc)
        result = await super()._dispatch_tool_leased(tc, ctx, **kwargs)
        # Native metadata is available before the common adapter converts it to
        # a public string and possibly externalizes the result.
        self._source_context.capture(tc, result, before)
        return result

    def _restore_protocol(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        metadata_ids = {call.get("id") for message in messages for call in message.get("tool_calls", [])
                        if (call.get("function") or {}).get("name") == APPROVAL_ARGUMENT}
        restored = []
        for original in messages:
            message = dict(original)
            # Only a real, process-local ProviderPayload can supply private
            # protocol fields. Public history and JSON placeholders cannot.
            message.pop("reasoning_content", None)
            if message.get("role") == "tool" and message.get("tool_call_id") in metadata_ids:
                # Unknown tools are rejected inside the official driver before
                # our dispatcher. Give the next model turn a useful correction
                # instead of repeating its generic "unknown tool" receipt.
                message["content"] = "[tool error] ToolError: " + MISPLACED_APPROVAL_MESSAGE
            if message.get("role") == "assistant" and message.get("tool_calls"):
                calls = []
                for call in message["tool_calls"]:
                    function = call.get("function") or {}
                    arguments = function.get("arguments")
                    try:
                        parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
                    except (ValueError, TypeError):
                        parsed = None
                    if isinstance(parsed, dict) and APPROVAL_ARGUMENT in parsed:
                        # The Harness retains original tool arguments for
                        # dispatch. Public explanations stay in product events,
                        # not in every subsequent model/context budget again.
                        cleaned = executable_arguments(parsed)
                        arguments = json.dumps(cleaned, ensure_ascii=False) if isinstance(arguments, str) else cleaned
                        call = {**call, "function": {**function, "arguments": arguments}}
                    calls.append(call)
                message["tool_calls"] = calls
            ids = tuple(call.get("id", "") for call in message.get("tool_calls", []))
            payload = message.get("_provider_payload")
            if message.get("role") == "assistant":
                if isinstance(payload, ProviderPayload):
                    ref = str(message.get("_protocol_ref") or new_id("pr_"))
                    self._protocol_refs[ref] = payload
                    message["_protocol_ref"] = ref
                elif message.get("_protocol_ref") in self._protocol_refs:
                    message["_provider_payload"] = self._protocol_refs[message["_protocol_ref"]]
            if ids and isinstance(payload, ProviderPayload):
                self._protocol_state[ids] = payload
            elif ids and ids in self._protocol_state:
                message["_provider_payload"] = self._protocol_state[ids]
            restored.append(message)
        return restored

    @staticmethod
    def _wire_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # Private reasoning stays in Python memory, never in RPC/session logs.
        return [{key: value for key, value in message.items()
                 if key != "reasoning_content" and (not key.startswith("_") or key in {"_context_source", "_protocol_ref"})}
                for message in messages]

    def _execution_modes(self) -> dict[str, str]:
        modes = {}
        for name in self.registry.names():
            tool = self.registry.get(name)
            safe = getattr(tool, "execution_mode", None) == "parallel" or name in _PARALLEL_READS
            modes[name] = "parallel" if TOOL_PARALLEL and safe and not getattr(tool, "writes_path", False) else "exclusive"
        return modes

    async def run(
        self, prompt: str, user_id: str = "anonymous", history: list[dict[str, Any]] | None = None,
        memory: list[dict[str, Any]] | None = None, attachments: list[dict[str, Any]] | None = None,
        context_blocks: list[str] | None = None, context_meta: dict[str, Any] | None = None,
    ) -> LoopResult:
        if not (context_meta or {}).get("continuation"):
            self._protocol_state.clear()
            self._protocol_refs.clear()
            if self._has_started:
                self._source_context = SourceContext(self.workspace)
            else:
                # A fresh runtime loop may receive its own session's verified
                # receipts for a pure continuation. An unrelated new prompt on
                # this same loop never inherits the previous task's source set.
                self._source_context.start_task()
            self._task_memory = TaskWorkingMemory(
                self._working_checkpoint_seed, continue_existing_task=self._working_checkpoint_seed is not None,
            )
            self._working_checkpoint_seed = None
        elif self._task_memory is None:
            self._task_memory = TaskWorkingMemory(
                self._working_checkpoint_seed, continue_existing_task=self._working_checkpoint_seed is not None,
            )
        self._has_started = True
        self._images = ImageInbox()
        self._emitted_results: set[str] = set()
        self._calls: dict[str, ToolCall] = {}
        self._usage, self._turns = TokenUsage(), 0
        ctx = ToolContext(session_id=self.session_id, workspace=self.workspace, user_id=user_id,
                          extra=self._tool_extra(), fs_observation=self.fs_observation)
        self._emit(ctx, EventType.user_message, {"text": prompt, "attachments": attachments or [], **(context_meta or {})})
        model_prompt = compose_prompt_with_attachments(prompt, attachments)
        image_notices = queue_attachment_images(attachments, ctx)
        if image_notices:
            notice = "\n".join(image_notices)
            model_prompt += "\n\n" + notice
            self._emit(ctx, EventType.user_message, {
                "text": notice, "attachments": [], "auto": True, "quiet": True, "kind": "image",
            })
        blocks = [block for block in (context_blocks or []) if block]
        if blocks:
            model_prompt += "\n\n" + "\n\n".join(blocks)
        base = assemble(self.system_prompt, memory or [], [], model_prompt,
                        self._working_history_budget(), automatic=bool((context_meta or {}).get("auto")))
        messages = self._fit_messages(base[:-1] + self._restore_protocol(history or []) + base[-1:])
        self.continuation_history = []

        async def request(method: str, frame: dict[str, Any]):
            if method == "model":
                raw = self._restore_protocol([message for message in frame.get("messages", [])
                                              if not is_task_working_memory(message)
                                              and message.get("_context_source") != "execution_progress"])
                for message in raw:
                    if message.get("_context_source") == "auto" and isinstance(message.get("content"), str):
                        # Inventory is valid for one fitted request only. Keep
                        # the generic reminder, not its old availability claim.
                        marker = "\n" + _DATA_START + "（来源：已读源码工作集）"
                        message["content"] = message["content"].partition(marker)[0]
                self._reconcile_results(raw, ctx)
                extra: list[dict[str, Any]] = []
                self._inject_pending_notes(extra, ctx)
                self._attach_pending_images(extra, ctx)
                working = self._task_memory.message() if self._task_memory is not None else None
                if working:
                    extra.append(working)
                current = self._fit_messages(raw + extra)
                reminder = self._source_context.reminder(current, self._calls)
                cooperation = self._task_memory.control_message(set(self.registry.names())) if self._task_memory is not None else None
                if cooperation:
                    reminder = (reminder + "\n" if reminder else "") + cooperation
                if reminder:
                    # This is a bounded application control, not another old
                    # source receipt. Keep its current task state alongside it
                    # so a full source set cannot erase the next action again.
                    if working:
                        extra = [message for message in extra if not is_task_working_memory(message)]
                        reminder += "\n" + str(working["content"])
                    instruction = reminder
                    inventory = self._source_context.working_set_context(current)
                    if inventory:
                        safe_inventory = inventory.replace("【", "\\u3010").replace("】", "\\u3011")
                        reminder += "\n" + wrap_untrusted(safe_inventory, "已读源码工作集")
                    extra.append({"role": "user", "content": reminder, "_context_source": "execution_progress"})
                    current = self._fit_messages(raw + extra)
                    # Adding the hint may evict source bodies. Never advertise
                    # observations that the final model request no longer has.
                    if inventory and self._source_context.working_set_context(current) != inventory:
                        reminder = instruction
                        extra[-1] = {"role": "user", "content": reminder, "_context_source": "execution_progress"}
                        current = self._fit_messages(raw + extra)
                    delivered = any(message.get("content") == reminder for message in current)
                    self._emit(ctx, EventType.session_meta, {
                        "kind": "source_read_reminder", "text": reminder, "delivered_to_model": delivered,
                    })
                if cooperation and not any(cooperation in str(message.get("content") or "") for message in current):
                    self._task_memory.cooperation_notified = False
                self.continuation_history = current
                turn = await self._next_explained_turn(current, ctx, frame.get("tools", self._schemas))
                if is_text_tool_call(turn.text):
                    turn = turn.model_copy(update={"text": "模型返回了无效的文本工具调用，任务未完成。", "stop_reason": "error", "tool_calls": []})
                stored = assistant_message(turn)
                if isinstance(stored.get("_provider_payload"), ProviderPayload):
                    stored = self._restore_protocol([stored])[0]
                ids = tuple(call.id for call in turn.tool_calls)
                if ids and isinstance(stored.get("_provider_payload"), ProviderPayload):
                    self._protocol_state[ids] = stored["_provider_payload"]
                normal = turn.stop_reason in ("stop", "end_turn", "tool_use", "tool_calls", "completed")
                if normal and turn.tool_calls:
                    public_calls = [call for call in turn.tool_calls if call.name != APPROVAL_ARGUMENT]
                    if turn.text or public_calls:
                        self._emit(ctx, EventType.assistant_message, {
                            "text": turn.text or "", "tool_calls": [call.model_copy(update={"arguments": executable_arguments(call.arguments)}).model_dump() for call in public_calls],
                        })
                    for call in turn.tool_calls:
                        self._calls[call.id] = call
                        if call.name == APPROVAL_ARGUMENT:
                            continue
                        self._emit(ctx, EventType.tool_use, {
                            "call": call.model_copy(update={"arguments": executable_arguments(call.arguments)}).model_dump(),
                            "explanation": execution_explanation(call.name, call.arguments),
                        })
                self.continuation_history = current + [stored]
                return {**turn.model_dump(), "contextSnapshot": self._wire_messages(current),
                        **({"protocolRef": stored["_protocol_ref"]} if stored.get("_protocol_ref") else {})}
            call = ToolCall.model_validate(frame["call"])
            result = await self._execute_tool(call, ctx)
            self._record_result(call.id, call.name, result, ctx)
            return str(result)

        try:
            terminal = await run_harness({
                "sessionId": self.session_id, "cwd": str(self.workspace), "systemPrompt": self.system_prompt,
                "messages": self._wire_messages(messages), "tools": self._schemas,
                "maxTurns": self.max_turns, "maxParallelToolCalls": 10 if TOOL_PARALLEL else 1,
                "executionModes": self._execution_modes(),
            }, request)
        except Exception as exc:
            from code_agent.providers.openai_compat import LLMError

            code = "provider_error" if isinstance(exc, LLMError) else "harness_error"
            self._emit(ctx, EventType.error, {"message": str(exc), "code": code})
            raise
        terminal_messages = self._restore_protocol(terminal.get("messages") or self.continuation_history)
        self._reconcile_results(terminal_messages, ctx)
        self.continuation_history = [message for message in terminal_messages if message.get("role") != "system"]
        reason = terminal.get("stop_reason", "end_turn")
        if reason in ("stop", "completed", "tool_use", "tool_calls"):
            reason = "end_turn"
        if reason in ("length", "max-tokens"):
            reason = "max_tokens"
        text = str(terminal.get("text") or "")
        boundary = reason == "max_turns"
        if boundary:
            text = f"[loop] 本轮已达检查点（{self.max_turns} 轮），交回调度"
            self._emit(ctx, EventType.error, {"message": text, "quiet": True, "code": "segment_boundary", "usage": self._usage.model_dump()})
        else:
            self._emit(ctx, EventType.done, {"text": text, "stop_reason": reason, "turns": self._turns, "usage": self._usage.model_dump()})
        return LoopResult(text=text, stop_reason=reason, turns=self._turns, usage=self._usage, segment_boundary=boundary)

    def _record_result(self, call_id: str, name: str, result: str, ctx: ToolContext):
        if call_id in self._emitted_results:
            return
        self._emitted_results.add(call_id)
        if name == APPROVAL_ARGUMENT:
            # Metadata formatting is an internal protocol correction, not an
            # attempted business operation or a failed public execution card.
            return
        text = str(result)
        self._source_context.delivered(call_id, text)
        payload = {"call_id": call_id, "name": name, "result": text,
                   "result_total_chars": len(text), "result_truncated": False}
        if isinstance(result, ArtifactDeliveryResult):
            payload["artifacts"] = list(result.artifacts)
        self._emit(ctx, EventType.tool_result, payload)

    def _reconcile_results(self, messages: list[dict[str, Any]], ctx: ToolContext):
        # Publish official synthetic unknown-tool/interruption receipts once.
        for message in messages:
            call_id = message.get("tool_call_id")
            if message.get("role") == "tool" and call_id in self._calls:
                self._record_result(call_id, self._calls[call_id].name, str(message.get("content") or ""), ctx)

    async def _generate_turn(self, messages: list[dict[str, Any]], ctx: ToolContext, schemas, *, public_stream: bool = True) -> ModelTurn:
        if self.before_model_turn is not None:
            await self.before_model_turn()
        self._turns += 1
        request_id, started = new_id("mr_"), time.monotonic()
        state = "error"
        definitions = [row.get("function", row) for row in schemas]
        normal_schema = definitions == self._schema_definitions
        pricing = self._request_budget if normal_schema else request_context_budget(
            self._request_budget.window_tokens, system_prompt=self.system_prompt,
            tools=definitions, max_output_tokens=self._request_budget.max_output_tokens,
            model=getattr(self.provider, "model", ""),
        )
        self._emit(ctx, EventType.session_meta, {
            "kind": "model_request", "request_phase": "start", "request_id": request_id, "step": self._turns,
            "estimated_input_tokens": pricing.estimate_input_tokens(messages),
            "schema_bytes": len(json.dumps(definitions, ensure_ascii=False).encode("utf-8")),
            "history_chars": sum(len(str(message.get("content") or "")) for message in messages if message.get("role") != "system"),
        })
        try:
            turn = await self._next_turn(messages, ctx, schemas, public_stream=public_stream)
            if self.on_model_usage is not None:
                self.on_model_usage(turn.usage)
            self._usage.input_tokens += turn.usage.input_tokens
            self._usage.output_tokens += turn.usage.output_tokens
            self._usage.cached_tokens += turn.usage.cached_tokens
            if normal_schema and turn.stop_reason in {"stop", "end_turn", "tool_use", "tool_calls", "completed", "length", "max_tokens", "max-tokens"}:
                self._request_budget.observe_usage(messages, turn.usage.input_tokens)
            state = "completed"
            return turn
        except asyncio.CancelledError:
            state = "cancelled"
            raise
        finally:
            self._emit(ctx, EventType.session_meta, {
                "kind": "model_request", "request_phase": "end", "request_id": request_id, "step": self._turns,
                "state": state, "elapsed_ms": round((time.monotonic() - started) * 1000, 3),
            })

    async def _next_explained_turn(self, messages: list[dict[str, Any]], ctx: ToolContext, schemas) -> ModelTurn:
        """Complete the mandatory public step before exposing executable calls.

        Candidate responses never reach the Harness tool scheduler. Only the
        model can supply missing intent, and a repair cannot change the planned
        operations. Valid first responses incur no extra model request.
        """
        planned: list[ToolCall] = []
        original: ModelTurn | None = None
        feedback: dict[str, Any] | None = None
        current = messages
        for attempt in range(1, MAX_EXPLANATION_ATTEMPTS + 1):
            metadata_only = bool(planned)
            turn = await self._generate_turn(current, ctx, [] if metadata_only else schemas,
                                             public_stream=not metadata_only)
            normal = turn.stop_reason in ("stop", "end_turn", "tool_use", "tool_calls", "completed")
            if not normal:
                return turn.model_copy(update={"tool_calls": []})
            calls = attach_detached_tool_explanation(turn.tool_calls, frozenset(self.registry.names()))
            if calls is not turn.tool_calls:
                self._emit(ctx, EventType.session_meta, {
                    "kind": "tool_call_format_repaired", "field": APPROVAL_ARGUMENT,
                    "call_id": calls[0].id, "tool": calls[0].name,
                })
            actual = [call for call in calls if call.name != APPROVAL_ARGUMENT]
            if attempt == 1 and not turn.tool_calls:
                return turn
            if planned:
                if actual:
                    aligned = align_explained_calls(planned, actual)
                    candidate_issues = explanation_issues(actual)
                    feedback = {"reason": "complete" if aligned is not None else "missing_metadata" if candidate_issues else "changed_business_arguments",
                                "expected_count": len(planned), "supplied_count": len(actual),
                                "accepted_count": len(planned) if aligned is not None else 0,
                                "missing_fields": [] if aligned is not None else sorted({
                                    field for issue in (candidate_issues or explanation_issues(planned)) for field in issue["missing"]})}
                    if aligned is not None:
                        self._emit(ctx, EventType.session_meta, {
                            "kind": "execution_explanation_validation", "attempt": attempt,
                            "result": "complete", **feedback,
                        })
                        return (original or turn).model_copy(update={"tool_calls": aligned})
                    self._emit(ctx, EventType.session_meta, {
                        "kind": "execution_explanation_validation", "attempt": attempt,
                        "result": "rejected", **feedback,
                    })
                else:
                    inspected = inspect_explanation_records(planned, turn.text)
                    feedback = inspected.diagnostics()
                    if inspected.calls is not None:
                        # Retain only complete declarations authored for exact
                        # pending IDs. The whole batch still waits for all IDs.
                        planned = inspected.calls
                    self._emit(ctx, EventType.session_meta, {
                        "kind": "execution_explanation_validation", "attempt": attempt,
                        "result": "complete" if inspected.complete else "partial" if inspected.accepted_count else "rejected",
                        **feedback,
                    })
                    if inspected.complete and inspected.calls is not None:
                        return (original or turn).model_copy(update={"tool_calls": planned})
            elif actual:
                if not explanation_issues(actual):
                    return turn.model_copy(update={"tool_calls": actual})
                planned = [call.model_copy(deep=True) for call in actual]
                original = turn
                feedback = {"reason": "missing_metadata", "expected_count": len(explanation_issues(planned)),
                            "supplied_count": 0, "accepted_count": 0,
                            "missing_fields": sorted({field for issue in explanation_issues(planned) for field in issue["missing"]})}
            else:
                feedback = {"reason": "detached_metadata", "expected_count": 0, "supplied_count": 0,
                            "accepted_count": 0, "missing_fields": ["purpose", "effects"]}
            if attempt == MAX_EXPLANATION_ATTEMPTS:
                break
            issues = explanation_issues(planned)
            self._emit(ctx, EventType.session_meta, {
                "kind": "execution_explanation_retry", "attempt": attempt,
                "max_attempts": MAX_EXPLANATION_ATTEMPTS,
                "tools": [call.name for call in planned],
                "missing": sorted({field for issue in issues for field in issue["missing"]}),
                **(feedback or {}),
            })
            # Clear a streamed candidate that was never committed as a tool
            # plan. No tool error or fictitious receipt is added to history.
            self._emit(ctx, EventType.session_meta, {"kind": "model_stream_reset", "attempt": attempt}, persist=False)
            repair = explanation_repair_messages(
                planned, max_chars=max(800, self._working_history_budget() // 2), feedback=feedback,
            )
            try:
                current = build_explanation_repair_context(
                    messages, repair, self._working_history_budget(), metadata_only=bool(planned),
                )
            except ExplanationRepairContextError as exc:
                feedback = {"reason": exc.code, "required_chars": exc.required_chars, "max_chars": exc.max_chars}
                self._emit(ctx, EventType.session_meta, {
                    "kind": "execution_explanation_validation", "attempt": attempt, "result": "rejected", **feedback,
                })
                break
        detail = explanation_failure_reason((feedback or {}).get("reason", "missing_metadata"))
        message = (
            f"执行前说明未通过：{detail}。本轮已检查 {attempt} 次模型响应，"
            "本批工具均未执行，已结束本轮。系统不会代写说明；任务尚未完成。"
        )
        self._emit(ctx, EventType.session_meta, {"kind": "model_stream_reset"}, persist=False)
        self._emit(ctx, EventType.error, {
            "code": "missing_execution_explanation", "message": message, "explanation_diagnostics": feedback or {},
        })
        return ModelTurn(text=message, stop_reason="error", tool_calls=[])

    async def _next_turn(self, messages: list[dict[str, Any]], ctx: ToolContext, schemas=None, *, public_stream: bool = True) -> ModelTurn:
        self._emit(ctx, EventType.session_meta, {"phase": "model", "busy": True}, persist=False)
        # Providers own OpenAI wire encoding; their contract is flat function
        # schemas, while the JS adapter sends OpenAI function wrappers.
        schemas = self.registry.schemas() if schemas is None else [row.get("function", row) for row in schemas]
        final = None
        prefix, started, suppressed = "", False, False
        options = replace(current_generation_options() or GenerationOptions(), stream_retry_reset=True)
        with generation_options(options):
            async for chunk in self.provider.stream(provider_messages(messages), schemas):
                if chunk.reset:
                    prefix, started, suppressed = "", False, False
                    self._emit(ctx, EventType.session_meta, {"kind": "model_stream_reset",
                        "attempt": chunk.retry_attempt}, persist=False)
                if chunk.thinking_delta and public_stream:
                    self._emit(ctx, EventType.thinking_delta, {"text": chunk.thinking_delta}, persist=False)
                if chunk.text_delta and not suppressed and public_stream:
                    if started:
                        self._emit(ctx, EventType.assistant_delta, {"text": chunk.text_delta}, persist=False)
                    else:
                        prefix += chunk.text_delta
                        body = re.sub(r"^[\s\ufeff]+", "", prefix)
                        if is_text_tool_call(prefix):
                            suppressed, prefix = True, ""
                        elif body and (not body.startswith("<") or len(body) > 256):
                            self._emit(ctx, EventType.assistant_delta, {"text": prefix}, persist=False)
                            started, prefix = True, ""
                if chunk.turn is not None:
                    final = chunk.turn
        if final is None:
            raise RuntimeError("provider.stream 未产出终结 chunk（turn）")
        if public_stream and not started and final.text and not is_text_tool_call(final.text):
            self._emit(ctx, EventType.assistant_delta, {"text": final.text}, persist=False)
        return final
