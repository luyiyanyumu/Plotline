"""Bound native file reads without granting freshness to unread revisions."""
import asyncio
from pathlib import Path

import pytest

from code_agent.agent.source_context import SourceContext
from code_agent.models.events import ToolCall
from code_agent.tools.base import ToolContext, ToolError
from code_agent.tools.builtin.tools_builtin import ReadFileTool
from code_agent.tools.fs_observation import FsObservation


def read(root, arguments, observation=None, tool=None):
    return asyncio.run((tool or ReadFileTool()).execute(
        {"path": "fixture.txt", **arguments}, ToolContext("bounded-read", root, fs_observation=observation)))


def test_whole_read_uses_one_bounded_io_and_labels_missing_tail(tmp_path, monkeypatch):
    path = tmp_path / "fixture.txt"
    path.write_bytes(b"A" * 100_000)
    original_open = Path.open
    amounts = []

    class BoundedReader:
        def __init__(self, stream):
            self.stream = stream
        def __enter__(self):
            self.stream.__enter__()
            return self
        def __exit__(self, *args):
            return self.stream.__exit__(*args)
        def read(self, amount):
            assert 0 < amount <= 17
            amounts.append(amount)
            return self.stream.read(amount)

    def open_bounded(file, *args, **kwargs):
        stream = original_open(file, *args, **kwargs)
        return BoundedReader(stream) if file == path and args and args[0] == "rb" else stream

    def unbounded_read_forbidden(file):
        raise AssertionError("read_file must not load the whole file before slicing")

    monkeypatch.setattr(Path, "open", open_bounded)
    monkeypatch.setattr(Path, "read_bytes", unbounded_read_forbidden)
    observation = FsObservation()
    result = read(tmp_path, {"max_bytes": 16}, observation)
    assert amounts == [17]
    assert result.startswith("A" * 16 + "\n[read_file truncated]")
    assert not result.source_views
    assert observation.state(path) == "present"


@pytest.mark.parametrize("value", [-1, 0, True, 2_000_001, 1.5, "32"])
def test_invalid_byte_budgets_do_not_silently_expand_reads(tmp_path, value):
    (tmp_path / "fixture.txt").write_bytes(b"fixture")
    with pytest.raises(ToolError, match="max_bytes"):
        read(tmp_path, {"max_bytes": value})


def test_valid_utf8_tail_is_not_replaced_when_byte_cap_bisects_it(tmp_path):
    (tmp_path / "fixture.txt").write_bytes("中文abc".encode("utf-8"))
    result = read(tmp_path, {"max_bytes": 4})
    assert result.startswith("中\n[read_file truncated]")
    assert "\ufffd" not in result
    assert not result.source_views


def test_window_budget_tracks_utf8_and_partial_line_never_becomes_source_receipt(tmp_path):
    path = tmp_path / "fixture.txt"
    path.write_bytes("skip\r\n中文中文\r\nnext\r\n".encode("utf-8"))
    arguments = {"path": path.name, "offset": 2, "limit": 2, "max_bytes": 7}
    call = ToolCall(id="clipped-window", name="read_file", arguments=arguments)
    source = SourceContext(tmp_path)
    before = source.begin(call)
    result = read(tmp_path, arguments)
    assert result.startswith("fixture.txt 第 2-2 行（每行前缀是真实行号）\n2\t中文\n[read_file truncated]")
    assert "offset=2" in result and "\ufffd" not in result
    assert not hasattr(result, "source_views"), "A partial numbered line is not a native source view"
    source.capture(call, result, before)
    source.delivered(call.id, result)
    assert not source.receipts


def test_exact_window_budget_at_requested_end_is_not_truncated(tmp_path):
    (tmp_path / "fixture.txt").write_bytes(b"a\r\nb\r\n")
    result = read(tmp_path, {"limit": 1, "max_bytes": 2})
    assert result.endswith("1\ta") and "truncated" not in result
    assert result.source_views[0].text == "a\n"
    assert not result.source_views[0].complete


def test_line_window_keeps_cr_only_universal_newline_semantics(tmp_path):
    (tmp_path / "fixture.txt").write_bytes(b"first\rsecond\rthird\r")
    result = read(tmp_path, {"offset": 2, "limit": 1, "max_bytes": 32})
    assert result.endswith("2\tsecond")
    assert result.source_views[0].text == "second\n"


def test_long_skipped_lines_are_discarded_in_bounded_chunks(tmp_path, monkeypatch):
    path = tmp_path / "fixture.txt"
    path.write_bytes(b"A" * 100_000 + b"\nselected\n")
    original_open = Path.open
    sizes = []

    class BoundedTextReader:
        def __init__(self, stream):
            self.stream = stream
        def __enter__(self):
            self.stream.__enter__()
            return self
        def __exit__(self, *args):
            return self.stream.__exit__(*args)
        def readline(self, amount):
            assert 0 < amount <= 8192
            sizes.append(amount)
            return self.stream.readline(amount)

    def open_bounded(file, *args, **kwargs):
        stream = original_open(file, *args, **kwargs)
        return BoundedTextReader(stream) if file == path and args and args[0] == "r" else stream

    monkeypatch.setattr(Path, "open", open_bounded)
    result = read(tmp_path, {"offset": 2, "limit": 1, "max_bytes": 32})
    assert result.endswith("2\tselected") and len(sizes) > 10
    assert result.source_views[0].offset == 2


@pytest.mark.parametrize("arguments", [{}, {"max_bytes": 3}, {"offset": 1, "limit": 1}])
def test_change_during_read_never_authorizes_unread_new_revision(tmp_path, monkeypatch, arguments):
    path = tmp_path / "fixture.txt"
    path.write_bytes(b"ORIGINAL\n")
    observation = FsObservation()
    observation.record_read(path)
    original_stat = ReadFileTool._source_stat
    calls = []

    def change_at_second_stat(file):
        if calls:
            path.write_bytes(b"CONCURRENT_REPLACEMENT\n")
        calls.append(file)
        return original_stat(file)

    monkeypatch.setattr(ReadFileTool, "_source_stat", staticmethod(change_at_second_stat))
    result = read(tmp_path, arguments, observation)
    assert "[read_file changed]" in result
    assert observation.state(path) == "unseen"
    assert observation.check_write(path) is not None and observation.check_edit(path) is not None
    assert not result.source_views


def test_change_between_final_read_stat_and_observation_is_not_granted(tmp_path):
    path = tmp_path / "fixture.txt"
    path.write_bytes(b"ORIGINAL\n")

    class RacingObservation(FsObservation):
        def record_read(self, target, **kwargs):
            assert kwargs.get("expected_stat") is not None
            path.write_bytes(b"CONCURRENT_REPLACEMENT\n")
            return super().record_read(target, **kwargs)

    observation = RacingObservation()
    result = read(tmp_path, {"limit": 1}, observation)
    assert "1\tORIGINAL" in result
    assert observation.state(path) == "unseen"
    assert observation.check_write(path) is not None


def test_missing_stat_cannot_preserve_an_earlier_write_authority(tmp_path, monkeypatch):
    path = tmp_path / "fixture.txt"
    path.write_bytes(b"fixture\n")
    observation = FsObservation()
    observation.record_read(path)
    monkeypatch.setattr(ReadFileTool, "_source_stat", staticmethod(lambda path: None))
    assert read(tmp_path, {"limit": 1}, observation).endswith("1\tfixture")
    assert observation.state(path) == "unseen" and observation.check_write(path) is not None
