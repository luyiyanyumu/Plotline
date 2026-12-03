"""Bounded retrieval queries for explicit requests to continue existing work.

The recovered goal is only a memory-search query. It is never promoted to a
new user instruction, a permission grant, or proof that past results are fresh.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from code_agent.context.compact import WORK_CHECKPOINT_VERSION


_CONTINUATIONS = frozenset({
    "继续", "继续吧", "继续做", "继续执行", "继续完成", "继续处理", "继续刚才的任务",
    "继续之前的任务", "继续上个任务", "接着", "接着做", "接着执行", "接着处理", "下一步", "下一步吧",
    "continue", "please continue", "continue please", "resume", "proceed", "go on", "next step",
})
_ENDING_PUNCTUATION = " \t\r\n。.!！?？,，;；:："


@dataclass(frozen=True)
class MemoryRetrievalQuery:
    text: str
    goal_seq: int | None = None
    goal_source: str | None = None


def _continuation(text: str) -> bool:
    return len(text) <= 64 and " ".join(text.strip(_ENDING_PUNCTUATION).casefold().split()) in _CONTINUATIONS


def _event(event: Any) -> tuple[int, str, dict[str, Any]]:
    if isinstance(event, dict):
        raw_seq, kind, payload = event.get("seq"), event.get("type"), event.get("payload")
    else:
        raw_seq, kind, payload = getattr(event, "seq", 0), getattr(event, "type", ""), getattr(event, "payload", {})
    try:
        seq = int(raw_seq or 0)
    except (TypeError, ValueError, OverflowError):
        seq = 0
    return seq, getattr(kind, "value", kind), payload if isinstance(payload, dict) else {}


def continuation_memory_query(
    prompt: str, events: Iterable[Any], *, max_chars: int = 1200,
) -> MemoryRetrievalQuery:
    """Enrich only a pure continuation with a sourced previous user goal.

    A new concrete request is returned verbatim. Older assistant plans, tool
    output, automatically injected notices and invalid/future checkpoints can
    never supply a goal. A transcript goal wins a same-seq checkpoint excerpt.
    """
    plain = MemoryRetrievalQuery(prompt)
    if not _continuation(prompt):
        return plain
    rows = [_event(event) for event in events]
    latest_seq = max((row[0] for row in rows), default=0)
    candidates: list[tuple[int, int, str, str]] = []
    for seq, kind, payload in rows:
        text = payload.get("text")
        if kind == "user_message" and seq > 0 and not payload.get("auto") and isinstance(text, str):
            text = text.strip()
            if text and not _continuation(text):
                candidates.append((seq, 1, text, "transcript"))
        if kind != "session_meta":
            continue
        checkpoint = payload.get("work_checkpoint")
        if not isinstance(checkpoint, dict) or checkpoint.get("version") != WORK_CHECKPOINT_VERSION:
            continue
        source_seq = checkpoint.get("source_seq")
        if not isinstance(source_seq, int) or isinstance(source_seq, bool) or not 0 < source_seq <= min(seq, latest_seq):
            continue
        goals = checkpoint.get("goals")
        if not isinstance(goals, list):
            continue
        for item in goals:
            if not isinstance(item, dict):
                continue
            goal_seq, text = item.get("seq"), item.get("text")
            if (not isinstance(goal_seq, int) or isinstance(goal_seq, bool) or not 0 < goal_seq <= source_seq
                    or not isinstance(text, str) or not text.strip() or _continuation(text)):
                continue
            candidates.append((goal_seq, 0, text.strip(), "work_checkpoint"))
    if not candidates:
        return plain
    goal_seq, _priority, goal, source = max(candidates, key=lambda item: (item[0], item[1]))
    available = max(0, int(max_chars) - len(prompt) - 1)
    if not available:
        return plain
    return MemoryRetrievalQuery(prompt + "\n" + goal[:available], goal_seq, source)
