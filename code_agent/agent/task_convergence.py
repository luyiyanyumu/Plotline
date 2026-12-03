"""Bounded task controls derived from receipts and attributed declarations.

This module never executes work, supplies tool explanations, infers shell
effects, or decides that a task is complete. Its instructions ask the model to
make the next decision while its data remains explicitly source attributed.
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any

from code_agent.context.safety import data_message

_MARKERS = {
    "action": re.compile(r"当前动作|下一步|接下来|next step", re.IGNORECASE),
    "decisions": re.compile(r"已排除|决定|采用|选择|结论|ruled out|decision", re.IGNORECASE),
    "gaps": re.compile(r"缺失证据|尚缺|待确认|尚未确认|待核查|missing evidence|blocked by", re.IGNORECASE),
    "criteria": re.compile(r"完成条件|验收条件|验收标准|completion criteria|acceptance criteria", re.IGNORECASE),
}
_LIMITS = {"action": 1, "decisions": 2, "gaps": 2, "criteria": 2}


def _excerpt(value: Any, limit: int = 150) -> str:
    text = str(value or "").strip()
    return text if len(text) <= limit else text[:max(0, limit - 7)] + "[摘录省略]"


class TaskConvergence:
    """Keep a rolling action window; declarations never become verified facts."""

    def __init__(self, previous: dict[str, Any] | None = None):
        self.reset()
        if not isinstance(previous, dict) or previous.get("version") != 1:
            return
        for name in ("activities", "repeated_receipts", "repeated_reads"):
            value = previous.get(name)
            if isinstance(value, int) and not isinstance(value, bool):
                setattr(self, name, max(0, min(10_000, value)))
        facts = previous.get("facts")
        if isinstance(facts, dict):
            for key, limit in _LIMITS.items():
                rows = facts.get(key)
                if not isinstance(rows, list):
                    continue
                self.facts[key] = [
                    {"seq": max(0, row["seq"]), "reported_by": row["reported_by"], "text": _excerpt(row["text"])}
                    for row in rows[-limit:]
                    if isinstance(row, dict) and isinstance(row.get("seq"), int)
                    and row.get("reported_by") in ("assistant", "user") and isinstance(row.get("text"), str)
                ]

    def reset(self) -> None:
        self.activities = self.repeated_receipts = self.repeated_reads = 0
        self.facts: dict[str, list[dict[str, Any]]] = {key: [] for key in _LIMITS}

    def observe_statement(self, kind: str, text: str, seq: int, *, auto: bool = False) -> None:
        if auto or kind not in ("user_message", "assistant_message", "done"):
            return
        actor = "user" if kind == "user_message" else "assistant"
        for line in text.splitlines():
            for key, marker in _MARKERS.items():
                if not marker.search(line):
                    continue
                excerpt = _excerpt(line)
                # Rephrasing is still only a declaration, not verified progress.
                rows = [row for row in self.facts[key] if row["text"] != excerpt]
                rows.append({"seq": max(0, seq), "reported_by": actor, "text": excerpt})
                self.facts[key] = rows[-_LIMITS[key]:]

    def observe_activity(self, *, repeated: bool, known_read: bool, action_receipt: bool = False) -> None:
        if action_receipt:
            # A returned action reopens an observation window; it neither proves
            # an on-disk change nor permanently disables later reassessment.
            self.activities = self.repeated_receipts = self.repeated_reads = 0
            return
        self.activities = min(10_000, self.activities + 1)
        self.repeated_receipts = min(10_000, self.repeated_receipts + int(repeated))
        self.repeated_reads = min(10_000, self.repeated_reads + int(repeated and known_read))

    @property
    def stage(self) -> int:
        return (3 if self.activities >= 24 or self.repeated_reads >= 12 else
                2 if self.activities >= 16 or self.repeated_reads >= 8 else
                1 if self.activities >= 8 or self.repeated_reads >= 4 else 0)

    def snapshot(self, max_chars: int = 580) -> dict[str, Any] | None:
        state = {"version": 1, "activities": self.activities,
                 "repeated_receipts": self.repeated_receipts, "repeated_reads": self.repeated_reads,
                 "facts": deepcopy(self.facts)}
        def size() -> int:
            return len(json.dumps(state, ensure_ascii=False, separators=(",", ":")))
        # Keep one declaration of each kind before shortening its excerpt;
        # a full receipt history must not erase every decision or evidence gap.
        for key in ("decisions", "criteria", "gaps", "action"):
            while size() > max_chars and len(state["facts"][key]) > 1:
                state["facts"][key].pop(0)
        for limit in (100, 70, 40):
            if size() <= max_chars:
                break
            for rows in state["facts"].values():
                for row in rows:
                    row["text"] = _excerpt(row["text"], limit)
        for key in ("decisions", "criteria", "gaps", "action"):
            while size() > max_chars and state["facts"][key]:
                state["facts"][key].pop(0)
        return state if size() <= max_chars else None

    def control_message(self, record: dict[str, Any], available_tools: set[str], *, max_chars: int = 1600) -> str | None:
        if self.activities < 4 and not any(self.facts.values()) and not any(
            row.get("kind") == "todo" for row in record.get("pending", [])
        ):
            return None
        stage = self.stage
        instructions = (
            "[持续推进状态] 以下是有来源的工作记录。完成条件仍须核验，声明与工具返回均不等于任务完成。\n"
            f"当前阶段 {stage}/3；本行动窗口已收到 {self.activities} 次成功活动回执，"
            f"其中 {self.repeated_receipts} 次与已有同工具回执完全相同、{self.repeated_reads} 次属于已知读取回执重复。"
            "重复仅指可见返回相同；未知 Shell 可能有副作用，不据此判为只读或确认没有进展。\n"
        )
        demands = (
            "保持当前动作与待核查证据一致；需要改变计划时，由模型明确记录原因与下一步。",
            ("下一次行动前，由模型明确当前具体动作及要补足的关键证据；已具备依据时执行用户所需工作。"
             "可复用现有 todo；不要仅重复回顾相同状态或把回执次数当作进展。"),
            ("本阶段需要改变调查方式：复用已有证据，明确仍缺哪项证据、它会改变什么决策，再做范围明确的核查。"
             "若无关键证据缺口，推进当前交付或相关验证。"),
            ("再次核对用户目标与已声明的完成条件。由模型明确一个可执行下一步；"
             "仍需调查时说明新增证据来源与停止调查的条件。确实受阻时报告真实阻碍与未完成项。"),
        )
        instructions += demands[stage]
        if stage >= 1 and "delegate_agent" in available_tools:
            instructions += "有独立任务与明确并行收益时复用或委派执行者，写清责任与验收；简单或紧耦合任务无需拆分。"
        instructions += "这条控制不代填执行说明、不调用工具、不增加权限，不强制编辑或提前完成。\n"
        rows: list[str] = []
        pending = [row for row in record.get("pending", []) if row.get("kind") == "todo"]
        active = [row for row in pending if row.get("status") == "in_progress"]
        def render(label: str, items: list[dict[str, Any]], limit: int = 2) -> None:
            rows.append(label + "：")
            if not items:
                rows.append("尚无明确声明；由模型根据真实依据补充，系统不代填。")
            for row in items[-limit:]:
                actor = row.get("reported_by") or "assistant"
                excerpt = _excerpt(row.get("text"), 90).replace("【", "\\u3010").replace("】", "\\u3011")
                rows.append(f"- [seq {row.get('seq', 0)}；{actor}声明，未独立验证] {_excerpt(excerpt, 90)}")
        render("当前动作", active[:1] or self.facts["action"], 1)
        decisions = self.facts["decisions"] or [row for row in record.get("decisions", [])
            if _MARKERS["decisions"].search(str(row.get("text") or ""))]
        render("已声明的决定 / 排除项", decisions, 1)
        render("已声明的缺失证据", self.facts["gaps"], 1)
        criteria = [row for row in pending if row.get("plan_source") == "acceptance_set"]
        render("完成条件 / 尚待验收", criteria[:2] or self.facts["criteria"])
        # Dynamic declarations are low-trust data. They cannot terminate their
        # wrapper or become instructions just by containing a boundary marker.
        allowance = max(0, max_chars - len(instructions) - 100)
        data = "\n".join(rows).replace("【", "\\u3010").replace("】", "\\u3011")
        data = _excerpt(data, allowance)
        return instructions + data_message(data, label="推进状态中的有源声明")["content"]
