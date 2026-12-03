"""The native model surface adopts fitted context without replaying old bodies."""
import asyncio

import pytest

from code_agent.harness.runtime import HarnessError, run_harness


def test_fitted_snapshot_bounds_following_requests_and_preserves_tool_pairs():
    calls, request_sizes = 0, []
    system = {"role": "system", "content": "Keep the authorized fixture goal."}
    goal = {"role": "user", "content": "Read the fixture; report actual results."}

    async def host(method, frame):
        nonlocal calls
        if method == "tool":
            return "fixture-result-" + frame["call"]["id"] + "x" * 4096
        rows = frame["messages"]
        request_sizes.append(sum(len(str(row.get("content", ""))) for row in rows))
        # The previous fitted surface plus one new assistant/result group.
        assert len(rows) <= 6
        assert rows[0] == system and rows[1] == goal
        tail = rows[-2:] if calls else []
        snapshot = [system, goal, *tail]
        calls += 1
        if calls <= 20:
            return {"text": "", "stop_reason": "tool_use", "contextSnapshot": snapshot,
                    "tool_calls": [{"id": f"read-{calls}", "name": "fixture_read", "arguments": {}}]}
        return {"text": "20 actual fixture results.", "stop_reason": "end_turn", "tool_calls": [],
                "contextSnapshot": snapshot}

    result = asyncio.run(run_harness({
        "sessionId": "context-snapshot-fixture", "messages": [system, goal],
        "tools": [{"name": "fixture_read", "parameters": {"type": "object", "properties": {}}}],
        "executionModes": {"fixture_read": "parallel"},
    }, host))
    assert calls == 21 and result["stop_reason"] == "end_turn"
    assert len(result["messages"]) <= 5
    assert max(request_sizes) < 10_000
    assert "read-20" in str(result["messages"]) and "fixture-result-read-1x" not in str(result["messages"])


@pytest.mark.parametrize("snapshot", [
    [{"role": "system", "content": "changed policy"}, {"role": "user", "content": "goal"}],
    [{"role": "system", "content": "policy"}, {"role": "tool", "tool_call_id": "missing", "content": "receipt"}],
    [{"role": "system", "content": "policy"}, {"role": "assistant", "content": "", "tool_calls": [
        {"id": "pending", "function": {"name": "fixture_read", "arguments": "{}"}}]}],
])
def test_invalid_snapshot_is_rejected_before_native_execution(snapshot):
    async def host(method, frame):
        assert method == "model", "A malformed context must never dispatch a tool"
        return {"text": "", "stop_reason": "end_turn", "tool_calls": [], "contextSnapshot": snapshot}

    with pytest.raises(HarnessError, match="contextSnapshot"):
        asyncio.run(run_harness({"messages": [{"role": "system", "content": "policy"},
                                               {"role": "user", "content": "goal"}]}, host))


def test_snapshot_keeps_multimodal_input_and_context_markers():
    attachment = {"role": "user", "content": [{"type": "text", "text": "fixture image"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,fixture"}}]}
    control = {"role": "user", "content": "Current sourced next action.", "_context_source": "execution_progress"}

    async def host(method, frame):
        assert method == "model"
        return {"text": "done", "stop_reason": "end_turn", "tool_calls": [],
                "contextSnapshot": [attachment, control]}

    result = asyncio.run(run_harness({"messages": [attachment]}, host))
    assert result["messages"][:2] == [attachment, control]
