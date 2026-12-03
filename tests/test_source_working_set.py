"""Validated source reuse and per-observation duplicate hints, without tool caching."""

import asyncio
import json
import os
from pathlib import Path

import pytest

from code_agent.agent.execution_progress import ExecutionProgress
from code_agent.agent.source_context import SourceContext
from code_agent.context.compact import TOOL_OMIT_MARKER
from code_agent.models.events import ToolCall
from code_agent.tools.base import ToolContext
from code_agent.tools.builtin import ReadFileTool


def source_ledger(workspace, *, line_count=180):
    (workspace / "source.py").write_text(
        "".join(f"value_{index:03d} = {index}  # delivered source fixture\n" for index in range(1, line_count + 1)),
        encoding="utf-8",
    )
    context = SourceContext(workspace)
    calls = {}
    messages = [{"role": "user", "content": "Modify the requested behavior and verify it."}]

    def append(name, arguments, result):
        call = ToolCall(id=f"observation-{len(calls)}", name=name, arguments=arguments)
        calls[call.id] = call
        messages.extend([
            {"role": "assistant", "content": None, "tool_calls": [{"id": call.id, "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)}}]},
            {"role": "tool", "tool_call_id": call.id, "content": str(result)},
        ])
        return call

    def read(path="source.py", **window):
        arguments = {"path": path, **window}
        call = ToolCall(id=f"observation-{len(calls)}", name="read_file", arguments=arguments)
        before = context.begin(call)
        result = asyncio.run(ReadFileTool().execute(arguments, ToolContext("source-working-set", workspace)))
        context.capture(call, result, before)
        context.delivered(call.id, str(result))
        return append("read_file", arguments, result)

    def unknown():
        return append("bash", {"command": "git status | head -5"}, "exit_code=0\nunknown shell observation\n")

    def fit(budget=40_000):
        return context.fit(messages, max_chars=budget)

    return context, calls, messages, read, unknown, append, fit


def test_individual_novelty_does_not_change_mixed_batch_stall_semantics(workspace):
    progress = ExecutionProgress(workspace)
    arguments = {"path": "source.py", "offset": 1, "limit": 1}
    result = "source.py 第 1-1 行（每行前缀是真实行号）\n1\tvalue = 1\n"
    assert progress.observe_with_status("read_file", arguments, result) == "new"
    assert progress.observe_with_status("read_file", arguments, result) == "duplicate"
    assert progress.observe_with_status("bash", {"command": "git status | head -5"}, "exit_code=0\nstatus\n") == "unknown"
    progress.finish_turn()
    assert progress.stalled_turns == 0
    for _ in range(3):
        assert progress.observe_with_status("read_file", arguments, result) == "duplicate"
        assert progress.observe_with_status("bash", {"command": "git status | head -5"}, "exit_code=0\nstatus\n") == "unknown"
        progress.finish_turn()
    assert progress.stalled_turns == 0, "Unknown shell effects must not become whole-turn stall evidence"


def test_confirmed_duplicate_hint_survives_an_unknown_same_turn_shell(workspace):
    context, calls, _, read, unknown, _, fit = source_ledger(workspace)
    read()
    assert context.reminder(fit(), calls) is None
    hints = []
    for _ in range(3):
        read(offset=20, limit=4)
        unknown()
        hints.append(context.reminder(fit(), calls))
    assert hints[:2] == [None, None]
    assert "3 次" in hints[2] and "重复读取" in hints[2]
    assert "3 轮只读操作没有增加" not in hints[2]
    assert context.progress.stalled_turns == 0
    assert context.reminder(fit(), calls) is None, "The same result must not repeatedly emit a hint"


def test_new_ranges_do_not_count_as_duplicates_in_mixed_batches(workspace):
    context, calls, _, read, unknown, _, fit = source_ledger(workspace)
    for start in (1, 11, 21, 31):
        read(offset=start, limit=5)
        unknown()
        assert context.reminder(fit(), calls) is None
    assert context.progress.stalled_turns == 0


def test_error_results_do_not_count_as_duplicate_source(workspace):
    context, calls, _, read, unknown, append, fit = source_ledger(workspace)
    read()
    assert context.reminder(fit(), calls) is None
    for _ in range(4):
        append("read_file", {"path": "missing.py"}, "[tool error] ToolError: missing source")
        unknown()
        assert context.reminder(fit(), calls) is None
    progress = ExecutionProgress(workspace)
    assert progress.observe_with_status("read_file", {"path": "missing.py"}, "error: missing") == "unknown"


def test_clipped_or_version_invalid_source_never_becomes_usable_inventory(workspace):
    context, calls, messages, read, _, _, fit = source_ledger(workspace, line_count=900)
    read()
    clipped = fit(700)
    assert any(TOOL_OMIT_MARKER in str(message.get("content")) for message in clipped)
    assert context.working_set_context(clipped) == ""
    assert context.reminder(clipped, calls) is None
    assert context.working_set_context([]) == ""
    current = fit(100_000)
    assert '"source.py"' in context.working_set_context(current)
    source = workspace / "source.py"
    before = source.stat()
    source.write_bytes(source.read_bytes().replace(b"value_001 = 1", b"value_001 = 2"))
    os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    context.project(messages)
    assert context.working_set_context(current) == "", "A separately invalidated receipt cannot revive an old fit"
    assert context.reminder(current, calls) is None
    assert not context.seen, "Invalidated source in an older request is not an observation"
    stale = context.fit(messages, max_chars=100_000)
    assert context.working_set_context(stale) == ""
    assert context.reminder(stale, calls) is None
    assert any(str(message.get("content")).startswith("[源码版本已变化]") for message in stale)


def test_new_source_version_does_not_increment_repeat_warning_for_unchanged_window(workspace):
    context, calls, _, read, _, _, fit = source_ledger(workspace)
    read()
    assert context.reminder(fit(), calls) is None
    for _ in range(2):
        read(offset=10, limit=3)
        assert context.reminder(fit(), calls) is None
    source = workspace / "source.py"
    before = source.stat()
    source.write_bytes(source.read_bytes().replace(b"value_170 = 170", b"value_170 = 171"))
    os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    read(offset=10, limit=3)
    assert context.reminder(fit(), calls) is None
    assert context.progress.stalled_turns == 0


def test_start_task_preserves_only_revalidatable_receipts_and_resets_progress(workspace, monkeypatch):
    context, calls, messages, read, _, _, fit = source_ledger(workspace)
    original = read()
    fitted = fit()
    context.reminder(fitted, calls)
    assert context.progress.has_observations
    context.notified.add(3)
    context.start_task()
    assert original.id in context.receipts
    assert not context.progress.has_observations and not context.seen and not context.notified
    assert context.working_set_context(fitted) == "", "A retained body must first pass the new task's fit"
    reads = []
    original_read = Path.read_bytes
    def track(path):
        if path == workspace / "source.py":
            reads.append(path)
        return original_read(path)
    monkeypatch.setattr(Path, "read_bytes", track)
    reused = context.fit(messages, max_chars=40_000)
    assert len(reads) == 1
    assert '"source.py"' in context.working_set_context(reused)
    context.receipts[original.id].versions[0] = (*context.receipts[original.id].versions[0][:-1], "")
    context.start_task()
    assert original.id not in context.receipts, "A receipt without a full fingerprint is not a cross-task cache"


def test_inventory_uses_actual_coverage_without_source_body_and_obeys_length(workspace):
    context, _, _, read, _, _, fit = source_ledger(workspace)
    call = read(offset=3, limit=2)
    fitted = fit()
    summary = context.working_set_context(fitted)
    assert '"source.py"' in summary and "行 3-4" in summary and call.id in summary
    assert "value_003" not in summary and "delivered source fixture" not in summary
    assert "全文" not in summary
    for limit in (0, 20, 119, 240, 900):
        assert len(context.working_set_context(fitted, max_chars=limit)) <= limit


def test_inventory_is_bound_to_its_private_workspace_and_latest_request(workspace):
    context, _, messages, read, _, _, fit = source_ledger(workspace)
    read()
    fitted = fit()
    other_root = workspace / "other"
    other_root.mkdir()
    other = SourceContext(other_root)
    other_fitted = other.fit(messages, max_chars=40_000)
    assert other.working_set_context(other_fitted) == ""
    assert context.working_set_context([]) == ""
    assert context.working_set_context(fitted)


def test_inventory_limits_distinct_files_and_handles_evicted_last_fit_receipts(workspace):
    context, _, _, read, _, _, fit = source_ledger(workspace)
    for index in range(7):
        path = workspace / f"part_{index}.py"
        path.write_text(f"unique_fixture_body_{index} = True\n", encoding="utf-8")
        read(path=path.name)
    fitted = fit()
    summary = context.working_set_context(fitted, max_chars=2400)
    assert len([line for line in summary.splitlines() if line.startswith("- ")]) == 6
    assert "unique_fixture_body" not in summary
    context.receipts.clear()
    assert context.working_set_context(fitted) == ""


def test_inventory_accepts_complete_snapshot_views_but_not_snapshot_excerpts(workspace):
    from code_agent.agent.source_snapshot_context import is_source_snapshot
    from code_agent.models.events import ProviderPayload

    context, calls, messages, read, _, _, _ = source_ledger(workspace)
    messages[0]["content"] = "Implement, add regressions and verify. " * 36
    for key, size in {"implementation": 6350, "regression": 7540, "acceptance": 9999, "api": 800}.items():
        (workspace / f"{key}.py").write_text(key[0] * size, encoding="utf-8")
        read(path=f"{key}.py")
        messages[-2]["_provider_payload"] = ProviderPayload("private protocol " * 100)
    messages.extend([
        {"role": "assistant", "content": None, "tool_calls": [{"id": "verify", "type": "function",
            "function": {"name": "bash", "arguments": '{"command":"pytest -q"}'}}],
            "_provider_payload": ProviderPayload("verification protocol")},
        {"role": "tool", "tool_call_id": "verify", "content": "69 passed in 1.0s"},
    ])
    fitted = context.fit(messages, max_chars=24_000)
    assert any(is_source_snapshot(message) for message in fitted)
    summary = context.working_set_context(fitted)
    assert all(f'"{key}.py"' in summary for key in ("implementation", "regression", "api"))
    assert '"acceptance.py"' not in summary
    assert "69 passed" not in summary and "private protocol" not in summary
    without_snapshot = [message for message in fitted if not is_source_snapshot(message)]
    assert '"implementation.py"' not in context.working_set_context(without_snapshot)
    context.reminder(without_snapshot, calls)
    unavailable_ids = {key for key in context.snapshot_complete
                       if any(path.name in {"implementation.py", "regression.py"}
                              for path in context.receipts[key].coverage)}
    assert unavailable_ids.isdisjoint(context.seen), "A dropped snapshot must not become observed source"
