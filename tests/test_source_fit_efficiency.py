"""One source-validation pass per model fit, without cross-fit trust caching."""

import asyncio
import os
from pathlib import Path

import pytest

from code_agent.agent.source_context import SourceContext
from code_agent.models.events import ToolCall
from code_agent.tools.base import ToolContext
from code_agent.tools.builtin import ReadFileTool


def observed_source(workspace, *, receipt_count=1):
    path = workspace / "source.py"
    path.write_text("value = 1\n" + "# observed source\n" * 1000, encoding="utf-8")
    context, messages = SourceContext(workspace), []
    for ordinal in range(receipt_count):
        call = ToolCall(id=f"source-{ordinal}", name="read_file", arguments={"path": path.name})
        before = context.begin(call)
        result = asyncio.run(ReadFileTool().execute(call.arguments, ToolContext("source-fit", workspace)))
        context.capture(call, result, before)
        context.delivered(call.id, str(result))
        messages.extend([
            {"role": "assistant", "content": None, "tool_calls": [{"id": call.id, "type": "function",
                "function": {"name": call.name, "arguments": '{"path":"source.py"}'}}]},
            {"role": "tool", "tool_call_id": call.id, "content": str(result)},
        ])
    return context, path, messages


@pytest.mark.parametrize("receipt_count", [1, 5])
def test_fit_hashes_each_current_file_once_and_rechecks_on_next_fit(workspace, monkeypatch, receipt_count):
    context, path, messages = observed_source(workspace, receipt_count=receipt_count)
    original_read = Path.read_bytes
    reads = []

    def tracked_read(candidate):
        if candidate == path:
            reads.append(candidate)
        return original_read(candidate)

    monkeypatch.setattr(Path, "read_bytes", tracked_read)
    fitted = context.fit(messages, max_chars=100_000)
    assert len(reads) == 1, "A single fit must not rehash the same file during receipt compaction"
    assert any("value = 1" in str(row.get("content")) for row in fitted if row["role"] == "tool")
    context.fit(messages, max_chars=100_000)
    assert len(reads) == 2, "A new model fit must validate current bytes again"


def test_fit_still_invalidates_equal_size_equal_mtime_changes(workspace, monkeypatch):
    context, path, messages = observed_source(workspace)
    before = path.stat()
    original_read = Path.read_bytes
    path.write_bytes(original_read(path).replace(b"value = 1", b"value = 2"))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    reads = []

    def tracked_read(candidate):
        if candidate == path:
            reads.append(candidate)
        return original_read(candidate)

    monkeypatch.setattr(Path, "read_bytes", tracked_read)
    fitted = context.fit(messages, max_chars=100_000)
    assert len(reads) == 1
    assert context.receipts["source-0"].invalid is True
    result = next(row["content"] for row in fitted if row["role"] == "tool")
    assert result.startswith("[源码版本已变化]")
    assert "value = 2" not in result, "Validation cannot fabricate unread replacement source"


def test_direct_receipt_fit_keeps_its_own_validation(workspace, monkeypatch):
    context, path, messages = observed_source(workspace)
    original_read = Path.read_bytes
    reads = []

    def tracked_read(candidate):
        if candidate == path:
            reads.append(candidate)
        return original_read(candidate)

    monkeypatch.setattr(Path, "read_bytes", tracked_read)
    fitted = context._fit_receipts(messages, 100_000)
    assert len(reads) == 1
    assert any("value = 1" in str(row.get("content")) for row in fitted if row["role"] == "tool")
