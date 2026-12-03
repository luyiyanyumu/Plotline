"""Compare Node and Rust on repeatable offline Code-agent workloads."""

import argparse
import asyncio
import os
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from code_agent.harness.runtime import run_harness


async def sample_loop(engine):
    model_calls = 0
    tool_calls = 0
    receipt = "x" * 1024

    async def host(method, frame):
        nonlocal model_calls, tool_calls
        if method == "tool":
            tool_calls += 1
            if frame["call"]["arguments"] != {"number": tool_calls}:
                raise RuntimeError("Unexpected tool arguments")
            return receipt
        model_calls += 1
        if model_calls > 1 and frame["messages"][-1]["content"] != receipt:
            raise RuntimeError("Model did not receive the preceding tool result")
        if model_calls <= 2:
            return {"stop_reason": "tool_use", "tool_calls": [
                {"name": "read_fixture", "id": f"r{model_calls}", "arguments": {"number": model_calls}},
            ]}
        if model_calls > 3:
            raise RuntimeError("Unexpected extra model round")
        return {"text": "complete", "stop_reason": "end_turn"}

    start = {
        "messages": [{"role": "user", "content": "Read both fixtures."}],
        "tools": [{"name": "read_fixture", "parameters": {
            "type": "object", "properties": {"number": {"type": "integer"}}, "required": ["number"],
        }}],
    }
    before = perf_counter()
    result = await asyncio.wait_for(run_harness(start, host), timeout=30)
    elapsed_ms = (perf_counter() - before) * 1000
    mode = "rust-native" if engine == "rust" else "source-merge"
    if result["harness"]["mode"] != mode:
        raise RuntimeError(f"Expected {engine} engine, got {result['harness']}")
    if (result["text"], result["stop_reason"], result["turns"], model_calls, tool_calls) != (
        "complete", "end_turn", 3, 3, 2
    ):
        raise RuntimeError(f"{engine} did not complete the reference workload")
    return elapsed_ms, result["messages"]


SOURCE = """def inclusive_total(first, last):
    return sum(range(first, last))
"""
TESTS = """import unittest
from intervals import inclusive_total


class InclusiveTotalTests(unittest.TestCase):
    def test_positive_range(self):
        self.assertEqual(inclusive_total(1, 3), 6)

    def test_single_value(self):
        self.assertEqual(inclusive_total(-2, -2), -2)

    def test_empty_range(self):
        self.assertEqual(inclusive_total(5, 4), 0)
"""


def run_project_tests(project):
    # Isolated Python ignores external PYTHONPATH and -B avoids stale bytecode.
    return subprocess.run(
        [sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s", ".", "-p", "test_intervals.py"],
        cwd=project, capture_output=True, text=True, timeout=15, check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )


async def sample_edit(engine):
    from code_agent.agent.loop import AgentLoop
    from code_agent.models.events import ModelTurn, ToolCall
    from code_agent.permissions.hooks import PermissionManager
    from code_agent.providers.offline import OfflineProvider
    from code_agent.storage.jsonl import TranscriptStore
    from code_agent.tools.builtin import ReadFileTool
    from code_agent.tools.builtin.code_tools import EditFileTool
    from code_agent.tools.fs_observation import FsObservation
    from code_agent.tools.registry import ToolRegistry

    old, new = "range(first, last)", "range(first, last + 1)"
    filename = "intervals.py"
    with tempfile.TemporaryDirectory(prefix="plotline-engine-edit-") as directory:
        project = Path(directory) / "project"
        home = Path(directory) / "agent-home"
        project.mkdir()
        source, tests = project / filename, project / "test_intervals.py"
        source.write_text(SOURCE, encoding="utf-8")
        tests.write_text(TESTS, encoding="utf-8")
        original_tests = tests.read_bytes()
        baseline = run_project_tests(project)
        if baseline.returncode != 1 or "FAILED (failures=2)" not in baseline.stderr:
            raise RuntimeError(f"Original fixture did not reproduce both failures: {baseline.stderr}")

        script = []
        for name, arguments in [
            ("read_file", {"path": filename}),
            ("edit_file", {"path": filename, "old_string": old, "new_string": new}),
        ]:
            arguments["_approval"] = {
                "purpose": "Inspect and correct the inclusive range in the isolated test project.",
                "effects": [f"Read {filename}." if name == "read_file" else f"Edit one expression in {filename}."],
            }
            script.append(ModelTurn(stop_reason="tool_use", tool_calls=[
                ToolCall(id=f"fixture-{name}", name=name, arguments=arguments),
            ]))
        script.append(OfflineProvider.text_turn("Fixed the inclusive endpoint."))

        with patch.dict(os.environ, {"CODE_AGENT_HOME": str(home)}):
            before = perf_counter()
            tools = ToolRegistry()
            tools.register(ReadFileTool())
            tools.register(EditFileTool())
            loop = AgentLoop(
                OfflineProvider(script=script), tools, PermissionManager(workspace_root=project),
                TranscriptStore(home / "transcripts"), workspace=project, session_id="fixture",
                memory_root=home / "memory", fs_observation=FsObservation(), max_turns=3,
            )
            result = await asyncio.wait_for(loop.run("Fix the missing upper endpoint in intervals.py."), timeout=30)
            checked = run_project_tests(project)
            elapsed_ms = (perf_counter() - before) * 1000

        if checked.returncode or "Ran 3 tests" not in checked.stderr:
            raise RuntimeError(f"{engine} failed fixture tests: {checked.stderr}")
        events = list(loop.transcript.replay(loop.session_id))
        receipts = [(e.payload["name"], e.payload["result"]) for e in events if e.type.value == "tool_result"]
        if [name for name, _ in receipts] != ["read_file", "edit_file"] or old not in receipts[0][1]:
            raise RuntimeError(f"{engine} omitted the expected read or edit receipt")
        if "intervals.py" not in receipts[1][1] or receipts[1][1].startswith("["):
            raise RuntimeError(f"{engine} returned an unsuccessful edit receipt: {receipts[1][1]}")
        terminal = (result.text, result.stop_reason, result.turns)
        if terminal != ("Fixed the inclusive endpoint.", "end_turn", 3):
            raise RuntimeError(f"{engine} ended unexpectedly: {terminal}")
        done = [event.payload for event in events if event.type.value == "done"]
        if len(done) != 1 or (done[0]["text"], done[0]["stop_reason"], done[0]["turns"]) != terminal:
            raise RuntimeError(f"{engine} did not persist the expected terminal event")
        edited = source.read_bytes()
        expected = SOURCE.replace(old, new).replace("\n", os.linesep).encode("utf-8")
        if edited != expected or tests.read_bytes() != original_tests:
            raise RuntimeError(f"{engine} produced unexpected source or test changes")
        return elapsed_ms, (edited, receipts, terminal)


async def compare(pairs, binary, workload):
    engines = ("node", "rust")
    original = os.environ.get("CODE_AGENT_RUST_HARNESS")
    timings = {engine: [] for engine in engines}
    reference = None
    try:
        for i in range(pairs + 1):
            order = engines if i % 2 == 0 else tuple(reversed(engines))
            for engine in order:
                if engine == "rust":
                    os.environ["CODE_AGENT_RUST_HARNESS"] = str(binary)
                else:
                    os.environ.pop("CODE_AGENT_RUST_HARNESS", None)
                run_sample = sample_edit if workload == "edit" else sample_loop
                elapsed, outcome = await run_sample(engine)
                if reference is None:
                    reference = outcome
                elif outcome != reference:
                    raise RuntimeError(f"{engine} produced a different outcome on workload {workload}")
                if i > 0:
                    timings[engine].append(elapsed)
    finally:
        if original is None:
            os.environ.pop("CODE_AGENT_RUST_HARNESS", None)
        else:
            os.environ["CODE_AGENT_RUST_HARNESS"] = original

    print(f"Paired offline {workload}, {pairs} measured runs per engine, alternating first engine.")
    print("One warm-up run per engine excluded. Each run uses a new engine process.")
    if workload == "edit":
        print("Each run gets a fresh Python project and session. The same two tests fail before editing.")
        print("Timed from AgentLoop setup through three scripted replies, real read/edit, and external unittest exit.")
        print("Imports, fixture setup, failing baseline tests, result comparison and cleanup are excluded.")
        print("Three tests pass after the edit. Source bytes, tool receipts and terminal state match.")
    else:
        print("Wall time includes engine startup, its normal checks, JSONL callbacks and shutdown.")
        print("Three scripted model replies and two fixed 1 KiB tool results; histories checked equal.")
    for engine in engines:
        values = timings[engine]
        print(f"{engine:4} median {statistics.median(values):.1f} ms"
              f"   min {min(values):.1f} ms   max {max(values):.1f} ms")
    if workload == "edit":
        print("Local file I/O and the test subprocess are included. Live model latency and UI time are excluded.")
    else:
        print("This measures local orchestration. Live model latency, tool I/O and UI time are excluded.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workload", choices=("loop", "edit"), default="loop",
                        help="loop: fixed in-memory callbacks (default); edit: real AgentLoop file fix and unit tests")
    parser.add_argument("--pairs", type=int, default=10, help="measured samples per engine (default: 10)")
    args = parser.parse_args()
    if args.pairs < 1:
        parser.error("--pairs must be positive")
    configured = os.environ.get("CODE_AGENT_RUST_HARNESS")
    filename = "plotline-engine.exe" if os.name == "nt" else "plotline-engine"
    binary = Path(configured) if configured else ROOT / "rust-agent" / "target" / "release" / filename
    if not binary.is_absolute() or not binary.is_file():
        parser.error(f"Rust engine requires an existing absolute binary path: {binary}")
    # This comparison only opens synthetic projects. The config import used
    # by AgentLoop must not bootstrap a user's legacy desktop profile.
    with patch.dict(os.environ, {"CODE_AGENT_SKIP_MIGRATION": "1"}):
        asyncio.run(compare(args.pairs, binary, args.workload))
