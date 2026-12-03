"""Only readable text can provide evidence for generated project descriptions."""

import asyncio
import hashlib
from unittest.mock import Mock

import pytest

from code_agent.codeintel import scanner
from code_agent.codeintel.service import CodeIntelService, _save_snapshot


def test_binary_probe_preserves_text_encodings_and_recognizes_cut_storage_chunks(tmp_path):
    name = "a" * 64
    samples = {
        name: (b"\x80" + ("分块内容" * 5000).encode(), "binary"),
        "b" * 64: (("完整中文" * 5000).encode(), ""),
        "c" * 64: (("完整中文" * 5000).encode("gb18030"), ""),
        "NOTE": ("普通无扩展名的文本".encode("gb18030"), ""),
        "records.log": ("第一行🌟\n".encode() + "第二行".encode("gb18030"), ""),
        "diagram": (b"GIF89a" + b"1" * 45, "binary"),
        "manual": (b"%PDF-1.7\nobject 1\n", "binary"),
        "sample": (bytes(range(1, 32)) * 12, "binary"),
    }
    for filename, (data, _) in samples.items():
        (tmp_path / filename).write_bytes(data)
    result = {entry.rel: entry.skipped for entry in scanner.walk_project(tmp_path).files}
    assert result == {filename: expected for filename, (_, expected) in samples.items()}


def test_old_index_cannot_supply_binary_evidence_and_legacy_text_retains_raw_hash(tmp_path, agent_home, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    project = {"id": "text-evidence", "name": "test", "root_path": str(root)}
    intel = CodeIntelService(Mock())
    chunk = "a" * 64
    (root / chunk).write_bytes(b"\x80" + "截断的数据片段".encode())
    (root / "uncertain").write_bytes(b"ascii \xff\n")
    legacy = "使用旧编码的项目说明\r\n".encode("gb18030")
    (root / "NOTE").write_bytes(legacy)
    (root / "records.log").write_bytes("记录🌟\n".encode() + "历史记录\n".encode("gb18030"))
    # Simulate an index left by a version whose binary probe checked only for NUL.
    try:
        with monkeypatch.context() as previous:
            previous.setattr(scanner, "_sniff_binary", lambda path: False)
            asyncio.run(intel.scan(project))
        assert intel.index(project["id"]).file_row(chunk)["skipped"] == ""
        targets = {target.id: target for target in intel._collect_targets(project, limit=0)}
        assert set(targets) == {"file:NOTE", "file:records.log", "mod:"}
        assert "使用旧编码的项目说明" in targets["file:NOTE"].source
        assert "记录🌟\n历史记录" in targets["file:records.log"].source
        assert chunk not in targets["mod:"].source and "uncertain" not in targets["mod:"].source
        assert intel._business_row(project, f"file:{chunk}", "main") is None
        current = intel._business_row(project, "file:NOTE", "main")
        assert current["content_hash"] == targets["file:NOTE"].content_hash == hashlib.sha1(legacy).hexdigest()
        with pytest.raises(ValueError, match="UTF-8"):
            _save_snapshot(root / "NOTE")
        assert (root / "NOTE").read_bytes() == legacy
        asyncio.run(intel.scan(project))
        assert intel.index(project["id"]).file_row(chunk)["skipped"] == "binary"
    finally:
        intel.close()
