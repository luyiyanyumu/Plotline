"""Exercise both engine binaries through the same production transport and host."""

import asyncio
import os
from pathlib import Path

import pytest

from code_agent.agent.loop import AgentLoop
from code_agent.harness.runtime import HarnessError, run_harness
from code_agent.permissions.hooks import PermissionManager
from code_agent.providers.offline import OfflineProvider
from code_agent.storage.jsonl import TranscriptStore
from code_agent.tools.builtin import WriteFileTool
from code_agent.tools.registry import ToolRegistry


@pytest.fixture(params=["node", "rust"])
def engine(request, monkeypatch):
    if request.param == "node":
        monkeypatch.delenv("CODE_AGENT_RUST_HARNESS", raising=False)
        return request.param
    configured = os.environ.get("CODE_AGENT_RUST_HARNESS")
    if configured:
        binary = Path(configured)
        if not binary.is_absolute() or not binary.is_file():
            pytest.fail(f"CODE_AGENT_RUST_HARNESS must point to an existing absolute file: {binary}")
    else:
        filename = "plotline-engine.exe" if os.name == "nt" else "plotline-engine"
        binary = Path(__file__).resolve().parents[1] / "rust-agent" / "target" / "release" / filename
        if not binary.is_file():
            pytest.skip(f"Rust engine has not been built: {binary}")
    monkeypatch.setenv("CODE_AGENT_RUST_HARNESS", str(binary))
    return request.param


def test_fitted_history_and_protocol_refs_survive_tool_round(engine):
    system = {"role": "system", "content": "Keep the user's goal."}
    goal = {"role": "user", "content": [{"type": "text", "text": "读取示例"}]}
    memo = {"role": "developer", "content": "Fitted history", "_context_source": "summary"}
    notice = {"role": "user", "content": "background job completed"}
    tools = [{"name": "fixture_read", "parameters": {"type": "object", "properties": {}}}]
    requests = []

    async def host(method, frame):
        if method == "tool":
            assert frame["call"] == {"id": "r1", "name": "fixture_read", "arguments": {}}
            return "read: 示例"
        requests.append(frame["messages"])
        if len(requests) == 1:
            assert frame["messages"][-1] == goal
            return {
                "text": "reading", "protocolRef": "ref-1", "contextSnapshot": [system, memo, goal],
                "contextMessages": [notice], "stop_reason": "tool_use",
                "tool_calls": [{"id": "r1", "name": "fixture_read", "arguments": {}}],
            }
        assert len(requests) == 2
        # The fitted developer row survives in terminal history; the model
        # surface projects the messages relevant to the current user turn.
        assert frame["messages"][:-2] == [system, goal, notice]
        assert frame["messages"][-2]["_protocol_ref"] == "ref-1"
        assert frame["messages"][-1] == {"role": "tool", "tool_call_id": "r1", "content": "read: 示例"}
        return {"text": "done", "protocolRef": "ref-2", "stop_reason": "end_turn"}

    result = asyncio.run(run_harness({
        "messages": [system, {"role": "developer", "content": "removed"}, goal], "tools": tools,
    }, host))
    assert result["messages"][:4] == [system, memo, goal, notice]
    assert result["messages"][-1] == {"role": "assistant", "content": "done", "_protocol_ref": "ref-2"}
    assert result["turns"] == 2 and result["stop_reason"] == "end_turn"
    expected_mode = "rust-native" if engine == "rust" else "source-merge"
    assert result["harness"]["mode"] == expected_mode


def test_parallel_pool_refills_before_exclusive_barrier_and_receipts_stay_ordered(engine):
    async def scenario():
        # A waits for C. C can only start if B releases its slot before A finishes.
        release_a = asyncio.Event()
        finished = []
        tools = [{"name": name, "parameters": {"type": "object", "properties": {}}}
                 for name in ("read", "write")]
        ids = ["a", "b", "c", "write", "tail"]

        async def host(method, frame):
            if method == "model":
                receipts = [m["tool_call_id"] for m in frame["messages"] if m["role"] == "tool"]
                if receipts:
                    assert receipts == ids
                    return {"text": "done"}
                return {"stop_reason": "tool_use", "tool_calls": [
                    {"id": key, "name": "write" if key == "write" else "read", "arguments": {}}
                    for key in ids
                ]}
            key = frame["call"]["id"]
            if key == "a":
                await release_a.wait()
            elif key == "c":
                assert finished == ["b"]
                release_a.set()
            elif key == "write":
                assert set(finished) == {"a", "b", "c"}
            elif key == "tail":
                assert finished[-1] == "write"
            finished.append(key)
            return key

        result = await asyncio.wait_for(run_harness({
            "messages": [{"role": "user", "content": "run"}], "tools": tools,
            "executionModes": {"read": "parallel", "write": "exclusive"}, "maxParallelToolCalls": 2,
        }, host), timeout=10)
        assert result["turns"] == 2 and finished[-2:] == ["write", "tail"]

    asyncio.run(scenario())


@pytest.mark.parametrize("invalid", ["system", "orphan", "incomplete"])
def test_invalid_checkpoint_stops_before_tool_callback(engine, invalid):
    system = {"role": "system", "content": "policy"}
    goal = {"role": "user", "content": "report"}
    snapshots = {
        "system": [{"role": "system", "content": "changed"}, goal],
        "orphan": [system, {"role": "tool", "tool_call_id": "missing", "content": "old"}],
        "incomplete": [system, {"role": "assistant", "tool_calls": [
            {"id": "orphan", "function": {"name": "fixture_read", "arguments": "{}"}},
        ]}],
    }

    async def host(method, frame):
        assert method == "model"
        return {"contextSnapshot": snapshots[invalid], "stop_reason": "tool_use", "tool_calls": [
            {"id": "new", "name": "fixture_read", "arguments": {}}]}

    start = {"messages": [system, goal], "tools": [{"name": "fixture_read"}]}
    with pytest.raises(HarnessError, match="contextSnapshot"):
        asyncio.run(run_harness(start, host))


@pytest.mark.parametrize(("stop", "expected", "tool_ids"), [
    ("length", "length", []), ("tool_use", "max_turns", ["r1"]),
])
def test_provider_and_host_limits(engine, stop, expected, tool_ids):
    dispatched = []
    model_calls = []

    async def host(method, frame):
        if method == "tool":
            dispatched.append(frame["call"]["id"])
            return "receipt"
        model_calls.append(frame)
        assert len(model_calls) == 1
        return {"text": "partial", "stop_reason": stop,
                "tool_calls": [{"name": "fixture_read", "id": "r1", "arguments": {}}]}

    result = asyncio.run(run_harness({"maxTurns": 1, "tools": [{"name": "fixture_read"}],
                                      "messages": [{"role": "user", "content": "read"}]}, host))
    assert result["text"] == "partial" and result["turns"] == 1
    assert result["stop_reason"] == expected and dispatched == tool_ids
    assert result["segment_boundary"] is (expected == "max_turns")


def test_callback_failure_reaches_caller(engine):
    failure = RuntimeError("offline provider unavailable")

    async def host(method, frame):
        raise failure

    with pytest.raises(RuntimeError) as caught:
        asyncio.run(asyncio.wait_for(run_harness({"prompt": "run"}, host), timeout=10))
    assert caught.value is failure


def test_cancelling_a_parallel_batch_drains_started_tools(engine):
    async def scenario():
        active = set()
        started = asyncio.Event()
        completed = []

        async def host(method, frame):
            if method == "model":
                return {"stop_reason": "tool_use", "tool_calls": [
                    {"id": key, "name": "read", "arguments": {}} for key in ("a", "b", "queued")
                ]}
            key = frame["call"]["id"]
            active.add(key)
            if active == {"a", "b"}:
                started.set()
            try:
                await asyncio.Future()
            finally:
                active.remove(key)
                completed.append(key)

        task = asyncio.create_task(run_harness({
            "prompt": "read", "tools": [{"name": "read"}],
            "executionModes": {"read": "parallel"}, "maxParallelToolCalls": 2,
        }, host))
        try:
            await asyncio.wait_for(started.wait(), timeout=10)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=10)
        assert not active and sorted(completed) == ["a", "b"]

    asyncio.run(scenario())


def test_agent_loop_honors_per_call_write_approval(engine, workspace):
    approvals = []

    async def approve(request):
        approvals.append(request)
        return len(approvals) == 2

    names = ["denied.txt", "allowed.txt"]
    script = [
        OfflineProvider.tool_call_turn("write_file", {
            "path": name, "content": "示例", "_approval": {
                "purpose": "Verify the user's decision for a single fixture write.",
                "effects": [f"Create the fixture {name} in the temporary workspace."],
            },
        })
        for name in names
    ]
    registry = ToolRegistry()
    registry.register(WriteFileTool())
    loop = AgentLoop(
        provider=OfflineProvider(script=[*script, OfflineProvider.text_turn("done")]), registry=registry,
        permissions=PermissionManager(workspace_root=workspace, approver=approve, mode="read-only",
                                      read_only_approval=True),
        transcript=TranscriptStore(workspace.parent / "transcripts"), workspace=workspace,
    )
    result = asyncio.run(loop.run("Create the approved fixture file."))
    assert (result.text, result.turns, result.stop_reason) == ("done", 3, "end_turn")
    assert [r.tool_name for r in approvals] == ["write_file", "write_file"]
    assert not (workspace / names[0]).exists()
    assert (workspace / names[1]).read_text(encoding="utf-8") == "示例"
    events = list(loop.transcript.replay(loop.session_id))
    receipts = [e.payload["result"] for e in events if e.type.value == "tool_result"]
    assert len(receipts) == 2 and receipts[0].startswith("[permission denied]")
    assert sum(e.type.value == "approval_decided" for e in events) == 2
