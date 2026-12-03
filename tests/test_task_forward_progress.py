"""Neutral reassessment sees real activity without inventing shell effects."""
from pathlib import Path
import json

import pytest

from code_agent.agent.execution_progress import ExecutionProgress
from code_agent.context.task_working_memory import TaskWorkingMemory
from code_agent.models.events import Event, EventType


def event(seq, kind, **payload):
    return Event(seq=seq, type=EventType(kind), payload=payload)


def observe(memory, index, tool="bash", arguments=None, result="exit_code=0\nreturned fixture\n"):
    memory.observe(event(index * 2 + 1, "tool_use", call={"id": str(index), "name": tool,
        "arguments": arguments if arguments is not None else {"command": "cd E:/fixture && grep -rn report src | head -80"}}))
    memory.observe(event(index * 2 + 2, "tool_result", call_id=str(index), name=tool, result=result))


def test_unknown_shell_searches_reach_neutral_reassessment_without_becoming_read_only():
    memory = TaskWorkingMemory()
    ledger = ExecutionProgress(Path("E:/fixture"))
    arguments = {"command": "cd E:/fixture && grep -rn report src | head -80"}
    for index in range(10):
        observe(memory, index, arguments=arguments)
        assert ledger.observe_with_status("bash", arguments, "exit_code=0\nreturned fixture\n") == "unknown"
        ledger.finish_turn()
    assert memory.activity_results == 10 and memory.read_results == 0 and ledger.stalled_turns == 0
    assert memory.repeated_activity_results == 9
    hint = memory.cooperation_hint(set())
    assert "行动重评估" in hint and "10 次" in hint and "9 次" in hint
    assert "未知 Shell 可能有副作用" in hint and "同工具回执完全相同" in hint
    assert "协作重评估" not in hint and memory.cooperation_hint(set()) is None


def test_git_read_is_known_result_based_evidence_and_repeated_results_stop_being_novel():
    progress = ExecutionProgress(Path("E:/fixture"))
    result = "[git_read status]\n M fixture.py\n"
    assert progress.observe_with_status("git_read", {"operation": "status"}, result) == "new"
    progress.finish_turn()
    for index in range(3):
        assert progress.observe_with_status("git_read", {"operation": "log", "limit": index + 1}, result) == "duplicate"
        progress.finish_turn()
    assert progress.stalled_turns == 3
    assert progress.observe_with_status("git_read", {"operation": "status"}, "[git_read status]\n M other.py\n") == "new"
    progress.finish_turn()
    assert progress.stalled_turns == 0


def test_git_review_can_trigger_a_single_action_and_optional_collaboration_hint():
    memory = TaskWorkingMemory()
    for index in range(8):
        observe(memory, index, "git_read", {"operation": "status"}, "[git_read status]\n M fixture.py\n")
    hint = memory.cooperation_hint({"delegate_agent"})
    assert memory.read_results == 8 and memory.repeated_activity_results == 7
    assert "Git 状态、日志、提交和差异" in hint and "协作重评估" in hint
    assert "最小修改与相关测试" in hint and memory.cooperation_hint({"delegate_agent"}) is None


@pytest.mark.parametrize("name,result", [
    ("bash", "exit_code=1\nfailed"), ("bash", "not a real executor success"),
    ("read_file", "[tool error] cannot read"), ("read_file", "[permission denied] no"),
    ("read_file", "[error] no"), ("wait_agents", "completed"), ("team_list", "idle"),
    ("edit_many", "[edit_many] **部分失败**（0 个文件已写入，1 个没写）"),
    ("read_agent_execution", "observed child"), ("job_status", "running"),
    ("ask_user_question", "answered"),
])
def test_errors_and_waiters_do_not_count_as_successful_activity(name, result):
    memory = TaskWorkingMemory()
    for index in range(12):
        observe(memory, index, name, result=result)
    assert memory.activity_results == memory.read_results == 0
    assert memory.cooperation_hint({"delegate_agent"}) is None


def test_existing_native_write_or_successful_delegation_suppresses_read_before_action_hint():
    for name, result in [("edit_file", "已修改 fixture.py"), ("delegate_agent", "accepted fixture child")]:
        memory = TaskWorkingMemory()
        observe(memory, 0, name, {"path": "fixture.py"}, result)
        for index in range(1, 11):
            observe(memory, index)
        assert memory.cooperation_hint({"delegate_agent"}) is None


def test_attempted_but_failed_delegation_is_not_misrecorded_as_existing_work():
    memory = TaskWorkingMemory()
    observe(memory, 0, "delegate_agent", result="[tool error] scope conflict")
    for index in range(1, 10):
        observe(memory, index)
    assert not memory.delegated and memory.cooperation_hint({"delegate_agent"})


def test_research_reassessment_is_conditional_and_does_not_force_edits_or_completion():
    memory = TaskWorkingMemory()
    for index in range(8):
        observe(memory, index, "grep", {"pattern": "fixture"}, f"fixture.py:{index}: observed evidence")
    hint = memory.cooperation_hint(set())
    assert "解释、调研或只读审查" in hint and "不为响应此提示而修改文件" in hint
    assert "不强制编辑或提前结束" in hint


def test_activity_fingerprints_are_bounded_and_retain_no_command_or_result_content():
    memory = TaskWorkingMemory()
    sentinel = "PRIVATE_COMMAND_OR_RESULT_SENTINEL"
    for index in range(100):
        observe(memory, index, arguments={"command": sentinel}, result=f"exit_code=0\n{sentinel} {index}")
    assert len(memory._activity_observations) == 64
    assert all(isinstance(key, bytes) and len(key) == 16 for key in memory._activity_observations)
    assert sentinel not in repr(memory._activity_observations)
    # The pending-call correlator is emptied on actual completion too.
    assert memory._pending == {}


def test_a_new_real_user_task_resets_the_one_shot_activity_review_but_auto_continuation_does_not():
    memory = TaskWorkingMemory()
    for index in range(8):
        observe(memory, index)
    assert memory.cooperation_hint(set())
    memory.observe(event(100, "user_message", text="continue automatically", auto=True))
    assert memory.activity_results == 8 and memory.cooperation_notified
    memory.observe(event(101, "user_message", text="new concrete task"))
    assert memory.activity_results == 0 and not memory.cooperation_notified
    for index in range(60, 68):
        observe(memory, index)
    assert memory.cooperation_hint(set())


def test_old_or_unattributed_late_results_cannot_supply_activity_for_a_new_task():
    memory = TaskWorkingMemory()
    memory.observe(event(1, "tool_use", call={"id": "old", "name": "read_file", "arguments": {"path": "old.py"}}))
    memory.observe(event(2, "user_message", text="new task"))
    for index in range(10):
        memory.observe(event(3 + index, "tool_result", call_id="old", name="read_file", result="old data"))
    assert memory.activity_results == memory.read_results == 0
    assert memory.cooperation_hint({"delegate_agent"}) is None


def acceptance(memory, index, items, result="[acceptance_set] 已记录 2 条有序验收判据："):
    observe(memory, index, "acceptance_set", {"items": items}, result)


def declared_plan(memory):
    return [item for item in memory.record["pending"] if item.get("plan_source") == "acceptance_set"]


PLAN = [{"label": "IMPLEMENT_TARGET_RULE_SENTINEL", "check": "patch:rules.py"},
        {"label": "VERIFY_RULE_SENTINEL", "check": "tool:bash"}]


def test_declared_implementation_and_verification_plan_survives_later_source_reads():
    memory = TaskWorkingMemory()
    memory.observe(event(1, "user_message", text="修改规则并验证；保持角色例外。"))
    acceptance(memory, 1, PLAN)
    for index in range(2, 14):
        observe(memory, index, "read_file", {"path": "fixture.py"}, "current source " + str(index))
    text = memory.message()["content"]
    assert "IMPLEMENT_TARGET_RULE_SENTINEL" in text and "VERIFY_RULE_SENTINEL" in text
    plan = declared_plan(memory)
    assert [item["check"] for item in plan] == ["patch:rules.py", "tool:bash"]
    assert all(item["seq"] == 3 and item["reported_by"] == "assistant" and item["status"] == "pending" for item in plan)
    assert all("未验证" in item["text"] for item in plan)


@pytest.mark.parametrize("items,result", [
    (PLAN, "[tool error] rejected"),
    (PLAN, "[acceptance_set] 没有一条合法判据，清单未写入。"),
    ([{"label": "invalid", "check": "unsupported:thing"}], "[acceptance_set] 已记录 1 条有序验收判据："),
])
def test_failed_or_invalid_acceptance_set_does_not_replace_the_committed_plan(items, result):
    memory = TaskWorkingMemory()
    acceptance(memory, 0, PLAN)
    original = declared_plan(memory)
    acceptance(memory, 1, items, result)
    assert declared_plan(memory) == original


def test_acceptance_parser_filtering_matches_the_actual_set_tool_without_evaluating_files(monkeypatch):
    from code_agent.sessions.acceptance import AcceptanceList
    monkeypatch.setattr(AcceptanceList, "save", lambda *args: (_ for _ in ()).throw(AssertionError("must not save")))
    monkeypatch.setattr(AcceptanceList, "evaluate", lambda *args: (_ for _ in ()).throw(AssertionError("must not evaluate")))
    memory = TaskWorkingMemory()
    acceptance(memory, 0, [{"label": "invalid", "check": "unknown:item"}, *PLAN])
    assert [item["check"] for item in declared_plan(memory)] == ["patch:rules.py", "tool:bash"]


def test_declared_acceptance_and_explicit_todos_do_not_erase_or_complete_each_other():
    memory = TaskWorkingMemory()
    observe(memory, 0, "todo_write", {"todos": [{"content": "independent explicit todo", "status": "pending"}]}, "saved")
    acceptance(memory, 1, PLAN)
    assert any(item.get("text") == "independent explicit todo" for item in memory.record["pending"])
    observe(memory, 2, "todo_write", {"todos": [{"content": "replacement explicit todo", "status": "in_progress"}]}, "saved")
    assert len(declared_plan(memory)) == 2
    assert any(item.get("text") == "replacement explicit todo" for item in memory.record["pending"])
    observe(memory, 3, "todo_write", {"todos": [{"content": "replacement explicit todo", "status": "completed"}]}, "saved")
    assert all(item.get("plan_source") == "acceptance_set" for item in memory.record["pending"])
    observe(memory, 4, "acceptance_check", {}, "全部满足：可以收口给出结论了。")
    assert len(declared_plan(memory)) == 2 and all(item["status"] == "pending" for item in declared_plan(memory))


def test_acceptance_plan_commits_only_after_success_and_cannot_revive_after_new_task():
    memory = TaskWorkingMemory()
    memory.observe(event(1, "tool_use", call={"id": "old-plan", "name": "acceptance_set", "arguments": {"items": PLAN}}))
    assert declared_plan(memory) == []
    memory.observe(event(2, "user_message", text="new task"))
    memory.observe(event(3, "tool_result", call_id="old-plan", name="acceptance_set", result="[acceptance_set] 已记录 2 条有序验收判据："))
    assert declared_plan(memory) == []
    acceptance(memory, 4, PLAN)
    assert declared_plan(memory)
    memory.observe(event(20, "user_message", text="another concrete task"))
    assert declared_plan(memory) == []


def test_acceptance_memory_stays_bounded_and_never_turns_a_clipped_criterion_into_a_check():
    memory = TaskWorkingMemory(max_chars=500)
    memory.observe(event(1, "user_message", text="用户真实目标必须保留。"))
    huge = [{"label": "first required step " + "x" * 200, "check": "file_contains:rules.py::" + "x" * 50_000},
            {"label": "later verify", "check": "tool:bash"}]
    acceptance(memory, 1, huge)
    assert len(json.dumps(memory.record, ensure_ascii=False, separators=(",", ":"))) <= 500
    assert memory.record["goals"] and memory.record["omitted"]
    plan = declared_plan(memory)
    assert [item["order"] for item in plan] == list(range(1, len(plan) + 1))
    assert all(item["status"] == "pending" and item.get("check") != huge[0]["check"] for item in plan)


def test_verified_pure_continuation_retains_seed_todos_and_acceptance_once_without_dispatching_calls():
    original = TaskWorkingMemory()
    acceptance(original, 1, PLAN)
    observe(original, 2, "todo_write", {"todos": [{"content": "explicit next step", "status": "pending"}]}, "saved")
    original.observe(event(20, "tool_use", call={"id": "unfinished-tool", "name": "read_file",
                                               "arguments": {"path": "not-returned.py"}}))
    seed = original.checkpoint()
    continued = TaskWorkingMemory(seed, continue_existing_task=True)
    continued.observe(event(100, "user_message", text="继续"))
    assert len(declared_plan(continued)) == 2
    assert any(item.get("text") == "explicit next step" for item in continued.record["pending"])
    assert any(item.get("call_id") == "unfinished-tool" and item.get("status") == "no_result"
               for item in continued.record["pending"])
    assert continued._pending == {} and continued.activity_results == 0
    assert all(item["status"] == "pending" for item in declared_plan(continued))
    continued.observe(event(101, "user_message", text="new unrelated task"))
    assert not [item for item in continued.record["pending"] if item.get("kind") == "todo"]


def test_previous_checkpoint_alone_does_not_authorize_cross_task_plan_reuse():
    original = TaskWorkingMemory()
    acceptance(original, 0, PLAN)
    next_task = TaskWorkingMemory(original.checkpoint())
    next_task.observe(event(20, "user_message", text="new task"))
    assert declared_plan(next_task) == []


def test_automatic_notice_does_not_consume_the_verified_continuation_boundary():
    original = TaskWorkingMemory()
    acceptance(original, 0, PLAN)
    continued = TaskWorkingMemory(original.checkpoint(), continue_existing_task=True)
    continued.observe(event(10, "user_message", text="background notice", auto=True))
    continued.observe(event(11, "user_message", text="继续"))
    assert len(declared_plan(continued)) == 2
    continued.observe(event(12, "user_message", text="another task"))
    assert declared_plan(continued) == []
