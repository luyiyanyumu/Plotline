"""Bounded, source-attributed task state updated from actual product events."""

from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from copy import deepcopy
from typing import Any

from code_agent.agent.execution_progress import ExecutionProgress
from code_agent.agent.task_convergence import TaskConvergence
from code_agent.context.compact import build_work_checkpoint, work_checkpoint_message
from code_agent.context.safety import _DATA_START
from code_agent.sessions.acceptance import AcceptanceList

_LABEL = "任务工作记忆"
_READS = frozenset({"read_file", "read_image", "list_dir", "glob", "grep", "git_read", "code_map",
                   "code_search", "code_graph", "code_features"})
_WRITES = frozenset({"write_file", "edit_file", "edit_many"})
_SHELLS = frozenset({"bash", "bash_persistent"})
_WAITS = frozenset({"ask_user", "ask_question", "ask_user_question", "request_user_input", "request_approval",
                    "job_status", "job_output", "job_wait", "wait_agent", "wait_agents", "wait",
                    "read_agent_execution", "agent_team_list", "team_list"})
_ACTIVITY_THRESHOLD = 8
_MAX_ACTIVITY_OBSERVATIONS = 64
_MAX_ACTIVITY_COUNT = 10_000
_ACCEPTANCE_SOURCE = "acceptance_set"


def _successful_activity(name: str, text: str) -> bool:
    if name in _WAITS or text.startswith(("[tool error]", "[permission denied]", "[error]", "[edit_many] **部分失败**")):
        return False
    if name in _SHELLS:
        # A shell string returning without an adapter error is not necessarily
        # a successful process. Unknown command effects remain unknown either
        # way; only the executor's actual zero-exit receipt counts as activity.
        return bool(re.match(r"^exit_code=0(?:\s|$)", text))
    return True


def _activity_digest(name: str, text: str) -> bytes:
    """Keep fingerprints, never command arguments or result bodies."""
    digest = hashlib.blake2b(digest_size=16)
    digest.update(name.encode("utf-8", errors="replace"))
    digest.update(b"\0")
    # Chunk encoding bounds temporary allocations even for a large receipt.
    for index in range(0, len(text), 4096):
        digest.update(text[index:index + 4096].encode("utf-8", errors="replace"))
    return digest.digest()


def is_task_working_memory(message: dict[str, Any]) -> bool:
    return message.get("_context_source") == "auto" and str(message.get("content") or "").startswith(
        _DATA_START + f"（来源：{_LABEL}）")


class TaskWorkingMemory:
    """Index reported goals/results, without inferring success or executing tools."""

    def __init__(self, previous: dict[str, Any] | None = None, *, max_chars: int = 1800,
                 continue_existing_task: bool = False):
        self.max_chars = max_chars
        # Leave room for compact convergence metadata on normal checkpoints.
        # Tiny legacy budgets still prioritize the original goal and todo plan.
        reserve = min(600, max_chars // 3) if max_chars >= 1000 else 0
        self._record_max_chars = max_chars - reserve
        self._convergence_budget = max(0, reserve - 20)
        self._convergence = TaskConvergence((previous or {}).get("convergence"))
        self.record = build_work_checkpoint([], previous=deepcopy(previous), max_chars=self._record_max_chars)
        self.results = 0
        self.read_results = 0
        self.write_results = 0
        self.delegated = False
        self.cooperation_notified = False
        self.activity_results = 0
        self.repeated_activity_results = 0
        self._activity_observations: OrderedDict[bytes, None] = OrderedDict()
        self.persisted_results = 0
        self._pending: dict[str, tuple[int, str, dict[str, Any]]] = {}
        self._continue_existing_task = continue_existing_task

    def observe(self, event: Any) -> None:
        kind = getattr(getattr(event, "type", ""), "value", getattr(event, "type", ""))
        payload = getattr(event, "payload", {})
        todo_update = None
        if kind == "user_message" and not payload.get("auto"):
            if not self._continue_existing_task:
                self._convergence.reset()
            if self._continue_existing_task:
                # Only the runtime's verified pure continuation may retain a
                # sourced plan across its new user-message boundary. Pending
                # tool calls are never restored into the dispatch correlator.
                todo_update = [deepcopy(item) for item in self.record["pending"] if item.get("kind") == "todo"]
            self._continue_existing_task = False
            # A later result from an earlier task cannot restore its todo list.
            self._pending.clear()
            self.activity_results = self.repeated_activity_results = 0
            self._activity_observations.clear()
            self.read_results = self.write_results = 0
            self.delegated = self.cooperation_notified = False
        elif kind == "tool_use":
            call = payload.get("call") or {}
            call_id, name = str(call.get("id") or ""), str(call.get("name") or "")
            if call_id:
                self._pending[call_id] = (int(getattr(event, "seq", 0)), name,
                                          deepcopy(call.get("arguments") or {}))
                while len(self._pending) > 32:
                    self._pending.pop(next(iter(self._pending)))
        elif kind == "tool_result":
            call_id = str(payload.get("call_id") or "")
            pending = self._pending.pop(call_id, None)
            seq, name, arguments = pending or (0, str(payload.get("name") or ""), {})
            text = str(payload.get("result") or "")
            failed = text.startswith(("[tool error]", "[permission denied]", "[error]"))
            self.results += 1
            successful = pending is not None and _successful_activity(name, text)
            if successful:
                self.activity_results = min(_MAX_ACTIVITY_COUNT, self.activity_results + 1)
                fingerprint = _activity_digest(name, text)
                repeated = fingerprint in self._activity_observations
                if repeated:
                    self.repeated_activity_results = min(_MAX_ACTIVITY_COUNT, self.repeated_activity_results + 1)
                self._activity_observations[fingerprint] = None
                self._activity_observations.move_to_end(fingerprint)
                while len(self._activity_observations) > _MAX_ACTIVITY_OBSERVATIONS:
                    self._activity_observations.popitem(last=False)
                known_read = name in _READS or (
                    name in _SHELLS
                    and ExecutionProgress._shell(str(arguments.get("command") or "")) is not None)
                self._convergence.observe_activity(
                    repeated=repeated, known_read=known_read,
                    action_receipt=name in _WRITES or name in {"delegate_agent", "followup_agent"},
                )
                self.read_results += known_read
                self.write_results += name in _WRITES and not text.startswith("[edit_many] **部分失败**")
                self.delegated |= name in {"delegate_agent", "followup_agent"}
            if name == "todo_write":
                todo_update = [dict(item) for item in self.record["pending"] if item.get("kind") == "todo"]
                if pending is not None and not failed:
                    # The bounded checkpoint deliberately drops nested todo
                    # arguments from pending calls. Extract only this actual
                    # call/result pair, retaining their real transcript seqs.
                    call_event = {"seq": seq, "type": "tool_use", "payload": {"call": {
                        "id": call_id, "name": name, "arguments": arguments}}}
                    extracted = build_work_checkpoint([call_event, event], max_chars=self._record_max_chars)
                    declared = [item for item in todo_update if item.get("plan_source") == _ACCEPTANCE_SOURCE]
                    todo_update = [item for item in extracted["pending"] if item.get("kind") == "todo"] + declared
            elif name == _ACCEPTANCE_SOURCE:
                # AcceptanceSetTool filters and saves its own criteria. This
                # repeats only its pure parser; no file/criterion is evaluated.
                # An invocation or an invalid set is not a committed plan.
                parsed = (AcceptanceList.parse(arguments.get("items"))
                          if successful and text.startswith("[acceptance_set] 已记录 ") else None)
                if parsed is not None and parsed.items:
                    ordinary = [dict(item) for item in self.record["pending"]
                                if item.get("kind") == "todo" and item.get("plan_source") != _ACCEPTANCE_SOURCE]
                    declared = []
                    for order, item in enumerate(parsed.items[:6], 1):
                        entry = {"seq": seq, "kind": "todo", "text": "[验收声明，未验证] " + item.label,
                                 "status": "pending", "reported_by": "assistant",
                                 "plan_source": _ACCEPTANCE_SOURCE, "order": order}
                        if len(item.check) <= 160:
                            entry["check"] = item.check
                        else:
                            # A clipped criterion is an excerpt, never a new
                            # executable/evaluable acceptance expression.
                            entry["check_excerpt"] = item.check[:160]
                        declared.append(entry)
                    todo_update = ordinary + declared
        self.record = build_work_checkpoint([event], previous=self.record, max_chars=self._record_max_chars)
        if todo_update is not None:
            self._commit_todos(todo_update)
        self._convergence.observe_statement(kind, str(payload.get("text") or ""),
                                            int(getattr(event, "seq", 0)), auto=bool(payload.get("auto")))

    def _commit_todos(self, todos: list[dict[str, Any]]) -> None:
        """Bound work while retaining the earliest declared acceptance steps.

        Ordinary checkpoint clipping drops old pending entries first. A plan
        has an explicit order: if all of it cannot fit, retain an honest prefix
        rather than dropping its first required step and showing only the end.
        """
        declared = [item for item in todos if item.get("plan_source") == _ACCEPTANCE_SOURCE]
        ordinary = [item for item in todos if item.get("plan_source") != _ACCEPTANCE_SOURCE]
        pending_calls = [item for item in self.record["pending"] if item.get("kind") != "todo"]
        for count in range(len(declared), -1, -1):
            candidate = deepcopy(self.record)
            candidate["pending"] = [*ordinary, *declared[:count], *pending_calls]
            candidate["omitted"] += len(declared) - count
            budget = max(320, self._record_max_chars - 32) if declared else self._record_max_chars
            bounded = build_work_checkpoint([], previous=candidate, max_chars=budget)
            kept = [item for item in bounded["pending"] if item.get("plan_source") == _ACCEPTANCE_SOURCE]
            if [(item.get("seq"), item.get("order")) for item in kept] == [
                (item.get("seq"), item.get("order")) for item in declared[:count]
            ]:
                self.record = bounded
                return

    def message(self) -> dict[str, Any] | None:
        if self.results < 4:
            return None
        message = work_checkpoint_message(self.record)
        message["content"] = message["content"].replace("（来源：工作检查点）", f"（来源：{_LABEL}）", 1)
        message["_context_source"] = "auto"
        return message

    def checkpoint_due(self, *, final: bool = False) -> bool:
        return self.results >= 4 and (self.results - self.persisted_results >= 8 or final and self.results != self.persisted_results)

    def checkpoint(self) -> dict[str, Any]:
        self.persisted_results = self.results
        record = deepcopy(self.record)
        convergence = self._convergence.snapshot(self._convergence_budget)
        if convergence is not None:
            record["convergence"] = convergence
        return record

    def control_message(self, available_tools: set[str]) -> str | None:
        """Return current bounded control on every request, not a one-shot hint.

        The host should replace the previous execution-progress message with
        this value; do not append historical control messages to model context.
        """
        return self._convergence.control_message(self.record, available_tools)

    def cooperation_hint(self, available_tools: set[str]) -> str | None:
        can_delegate = "delegate_agent" in available_tools
        if (self.cooperation_notified or self.delegated or self.write_results
                or self.activity_results < _ACTIVITY_THRESHOLD and not (can_delegate and self.read_results >= _ACTIVITY_THRESHOLD)):
            return None
        self.cooperation_notified = True
        hint = (
            f"[行动重评估] 已收到 {max(self.activity_results, self.read_results)} 次成功操作回执，"
            "尚未记录本轮原生文件修改或已接受的委派。"
        )
        if self.repeated_activity_results:
            hint += f"其中 {self.repeated_activity_results} 次返回内容与本轮已有同工具回执完全相同。"
        hint += (
            "这不是无进展或任务已完成的判定；未知 Shell 可能有副作用，未被当作只读或确认进展。"
            "若用户要求实现或修复且已定位目标，请依据当前源码完成最小修改与相关测试；"
            "确有关键缺口时，只做一次针对性核查并说明该缺口如何影响下一步，避免反复回顾相同 Git 状态、日志、提交和差异。"
            "若任务是解释、调研或只读审查，请用现有证据给出所需结论或明确尚缺的证据，不为响应此提示而修改文件。"
        )
        if can_delegate:
            hint += (
                "[协作重评估] 有明确并行收益时，可把前后端或独立核查委派 1–2 个子任务，"
                "写清负责文件、共享约定和验收标准，主线程继续另一部分；已有执行者优先复用。"
                "同一修改点或依赖紧密的工作保持连续，简单任务无需拆分。"
            )
        return hint + "这条提示不启动智能体、不增加权限、不拒绝工具，也不强制编辑或提前结束。"
