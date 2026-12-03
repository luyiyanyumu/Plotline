"""Exercise durable raw LSP receipts independently of model and LSP processes."""
from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from code_agent.codeintel.hover_receipt_store import MAX_HOVER_RECEIPT_BYTES, HoverReceiptStore


MARKDOWN = {"contents": {"kind": "markdown", "value": "Returns an exact decimal."}}
PLAINTEXT = {"contents": {"kind": "plaintext", "value": "十进制值。"}}


def test_preserves_original_long_receipt_range_and_legacy_contents_across_reopen(tmp_path):
    path = tmp_path / "documentation.sqlite3"
    receipt = {
        "contents": [{"language": "java", "value": "public class BigDecimal"}, "Full original prose. " * 8000],
        "range": {"start": {"line": 19, "character": 12}, "end": {"line": 19, "character": 22}},
    }
    with closing(sqlite3.connect(path)) as connection:
        store = HoverReceiptStore(connection)
        assert store.prepare("main-java-document", "source-a")
        assert store.put("main-java-document", "source-a", 19, 12, receipt)
    with closing(sqlite3.connect(path)) as connection:
        store = HoverReceiptStore(connection)
        assert store.has_version("main-java-document", "source-a")
        assert not store.prepare("main-java-document", "source-a")
        saved = store.get("main-java-document", "source-a", 19, 12)
        assert saved == receipt
        saved["contents"].clear()
        assert store.get("main-java-document", "source-a", 19, 12) == receipt
        assert store.get("main-java-document", "source-a", 19, 13) is None
        assert store.get("other-tree-java-document", "source-a", 19, 12) is None


def test_switching_versions_atomically_retires_old_positions_and_rejects_late_writes(tmp_path):
    path = tmp_path / "documentation.sqlite3"
    with closing(sqlite3.connect(path)) as writer, closing(sqlite3.connect(path)) as reader:
        first, second = HoverReceiptStore(writer), HoverReceiptStore(reader)
        assert not first.put("doc", "a", 0, 3, MARKDOWN)
        first.prepare("doc", "a")
        assert first.put("doc", "a", 0, 3, MARKDOWN)
        assert second.get("doc", "a", 0, 3) == MARKDOWN
        assert second.prepare("doc", "b")
        assert second.has_version("doc", "b") and not second.has_version("doc", "a")
        assert first.get("doc", "b", 0, 3) is None
        assert not first.put("doc", "a", 0, 3, MARKDOWN)
        assert second.put("doc", "b", 0, 3, PLAINTEXT)
        assert first.get("doc", "a", 0, 3) is None
        assert first.get("doc", "b", 0, 3) == PLAINTEXT
        assert second.prepare("doc", "a")
        assert first.get("doc", "a", 0, 3) is None


def test_rollback_restores_scope_and_positions_on_failed_switch():
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as connection:
        store = HoverReceiptStore(connection)
        store.prepare("doc", "a")
        store.put("doc", "a", 0, 3, MARKDOWN)
        connection.execute("""CREATE TRIGGER reject_delete BEFORE DELETE ON lsp_hover_positions
            BEGIN SELECT RAISE(ABORT, 'test interruption'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="test interruption"):
            store.prepare("doc", "b")
        assert store.has_version("doc", "a")
        assert store.get("doc", "a", 0, 3) == MARKDOWN
        assert not store.has_version("doc", "b")


def test_deduplicates_json_and_removes_only_unreferenced_payloads():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        store = HoverReceiptStore(connection)
        store.prepare("doc-a", "rev-a")
        store.prepare("doc-b", "rev-a")
        store.put("doc-a", "rev-a", 0, 3, MARKDOWN)
        store.put("doc-a", "rev-a", 1, 6, {"contents": {"value": "Returns an exact decimal.", "kind": "markdown"}})
        store.put("doc-b", "rev-a", 2, 9, MARKDOWN)
        assert connection.execute("SELECT count(*) FROM lsp_hover_payloads").fetchone() == (1,)
        store.put("doc-a", "rev-a", 1, 6, PLAINTEXT)
        assert connection.execute("SELECT count(*) FROM lsp_hover_payloads").fetchone() == (2,)
        store.prepare("doc-a", "rev-b")
        assert store.get("doc-b", "rev-a", 2, 9) == MARKDOWN
        assert connection.execute("SELECT count(*) FROM lsp_hover_payloads").fetchone() == (1,)
        store.put("doc-b", "rev-a", 2, 9, PLAINTEXT)
        assert connection.execute("SELECT count(*) FROM lsp_hover_payloads").fetchone() == (1,)


@pytest.mark.parametrize("receipt", [
    None, {}, {"contents": []}, {"contents": " \n "}, {"contents": ["valid", 5]},
    {"contents": {"kind": "unknown", "value": "unsupported"}},
    {"contents": "valid", "bad": float("nan")}, {"contents": "\ud800"},
    {"contents": "中" * (MAX_HOVER_RECEIPT_BYTES // 3)},
])
def test_rejects_empty_nonprotocol_or_oversize_receipts(receipt):
    with closing(sqlite3.connect(":memory:")) as connection:
        store = HoverReceiptStore(connection)
        store.prepare("doc", "a")
        assert not store.put("doc", "a", 0, 0, receipt)
        assert store.get("doc", "a", 0, 0) is None
        assert connection.execute("SELECT count(*) FROM lsp_hover_payloads").fetchone() == (0,)


def test_corrupted_payload_is_a_cache_miss_and_can_be_repaired():
    with closing(sqlite3.connect(":memory:")) as connection:
        store = HoverReceiptStore(connection)
        store.prepare("doc", "a")
        assert not store.put("doc", "a", False, 0, MARKDOWN)
        assert not store.put("doc", "a", 0, 2**31, MARKDOWN)
        assert store.put("doc", "a", 0, 0, MARKDOWN)
        with connection:
            connection.execute("UPDATE lsp_hover_payloads SET payload=?", (b'{"contents":"different"}',))
        assert store.get("doc", "a", 0, 0) is None
        assert store.put("doc", "a", 0, 0, MARKDOWN)
        assert store.get("doc", "a", 0, 0) == MARKDOWN
