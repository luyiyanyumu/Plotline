"""Persist original LSP hovers by document revision and UTF-16 position."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager


MAX_HOVER_RECEIPT_BYTES = 1024 * 1024


def _valid_position(line: int, character: int) -> bool:
    return all(type(value) is int and 0 <= value <= 2**31 - 1 for value in (line, character))


def _content_text(item) -> str | None:
    if isinstance(item, str):
        return item
    if not isinstance(item, dict) or not isinstance(item.get("value"), str):
        return None
    kind = item.get("kind")
    if kind in ("markdown", "plaintext") or (kind in (None, "code") and isinstance(item.get("language"), str)):
        return item["value"]
    return None


def _valid_receipt(receipt) -> bool:
    if not isinstance(receipt, dict):
        return False
    contents = receipt.get("contents")
    items = contents if isinstance(contents, list) else [contents]
    has_text = False
    for item in items:
        text = _content_text(item)
        if text is None:
            return False
        has_text = has_text or bool(text.strip())
    return has_text


class HoverReceiptStore:
    """Index a single current revision per document, with shared receipt payloads.

    The owner supplies stable, project-scoped document identities, calls prepare
    for the current source, and checks document freshness after LSP awaits.
    This store borrows its SQLite connection and never closes it.
    """

    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection
        self._guard = threading.RLock()
        with self._write():
            connection.execute("""CREATE TABLE IF NOT EXISTS lsp_hover_scopes (
                scope TEXT PRIMARY KEY, revision TEXT NOT NULL
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS lsp_hover_payloads (
                digest TEXT PRIMARY KEY, payload BLOB NOT NULL
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS lsp_hover_positions (
                scope TEXT NOT NULL REFERENCES lsp_hover_scopes(scope),
                line INTEGER NOT NULL, character INTEGER NOT NULL,
                digest TEXT NOT NULL REFERENCES lsp_hover_payloads(digest),
                PRIMARY KEY (scope, line, character)
            )""")
            connection.execute("""CREATE INDEX IF NOT EXISTS lsp_hover_positions_digest
                ON lsp_hover_positions(digest)""")
            # Both paths only inspect references to the old digest, via the index.
            connection.execute("""CREATE TRIGGER IF NOT EXISTS lsp_hover_position_deleted
                AFTER DELETE ON lsp_hover_positions BEGIN
                    DELETE FROM lsp_hover_payloads WHERE digest = OLD.digest
                        AND NOT EXISTS (SELECT 1 FROM lsp_hover_positions WHERE digest = OLD.digest);
                END""")
            connection.execute("""CREATE TRIGGER IF NOT EXISTS lsp_hover_position_replaced
                AFTER UPDATE OF digest ON lsp_hover_positions WHEN OLD.digest <> NEW.digest BEGIN
                    DELETE FROM lsp_hover_payloads WHERE digest = OLD.digest
                        AND NOT EXISTS (SELECT 1 FROM lsp_hover_positions WHERE digest = OLD.digest);
                END""")

    @contextmanager
    def _write(self):
        # Savepoints also make multi-statement writes atomic on an autocommit connection.
        with self._guard:
            self._connection.execute("SAVEPOINT lsp_hover_receipts")
            try:
                yield
                self._connection.execute("RELEASE lsp_hover_receipts")
            except BaseException:
                self._connection.execute("ROLLBACK TO lsp_hover_receipts")
                self._connection.execute("RELEASE lsp_hover_receipts")
                raise

    def has_version(self, scope: str, revision: str) -> bool:
        with self._guard:
            return self._connection.execute("SELECT 1 FROM lsp_hover_scopes WHERE scope=? AND revision=?",
                                            (scope, revision)).fetchone() is not None

    def prepare(self, scope: str, revision: str) -> bool:
        """Activate a revision, discarding old positions only when it changes."""
        with self._write():
            changed = self._connection.execute("""INSERT INTO lsp_hover_scopes (scope, revision) VALUES (?, ?)
                ON CONFLICT(scope) DO UPDATE SET revision=excluded.revision WHERE revision<>excluded.revision""",
                (scope, revision)).rowcount > 0
            if changed:
                self._connection.execute("DELETE FROM lsp_hover_positions WHERE scope=?", (scope,))
        return changed

    def get(self, scope: str, revision: str, line: int, character: int) -> dict | None:
        if not _valid_position(line, character):
            return None
        with self._guard:
            row = self._connection.execute("""SELECT b.digest, b.payload FROM lsp_hover_positions AS p
                JOIN lsp_hover_scopes AS s ON s.scope=p.scope
                JOIN lsp_hover_payloads AS b ON b.digest=p.digest
                WHERE p.scope=? AND s.revision=? AND p.line=? AND p.character=? AND length(b.payload)<=?""",
                (scope, revision, line, character, MAX_HOVER_RECEIPT_BYTES)).fetchone()
        if row is None:
            return None
        digest, payload = row
        if not isinstance(payload, bytes) or hashlib.sha256(payload).hexdigest() != digest:
            return None
        try:
            receipt = json.loads(payload)
        except (ValueError, RecursionError):
            return None
        return receipt if _valid_receipt(receipt) else None

    def put(self, scope: str, revision: str, line: int, character: int, receipt: dict) -> bool:
        if not _valid_position(line, character) or not _valid_receipt(receipt):
            return False
        try:
            payload = json.dumps(receipt, ensure_ascii=False, sort_keys=True, allow_nan=False,
                                 separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError, RecursionError):
            return False
        if len(payload) > MAX_HOVER_RECEIPT_BYTES:
            return False
        digest = hashlib.sha256(payload).hexdigest()
        with self._write():
            self._connection.execute("""INSERT INTO lsp_hover_payloads (digest, payload)
                SELECT ?, ? FROM lsp_hover_scopes WHERE scope=? AND revision=?
                ON CONFLICT(digest) DO UPDATE SET payload=excluded.payload WHERE payload<>excluded.payload""",
                (digest, payload, scope, revision))
            written = self._connection.execute("""INSERT INTO lsp_hover_positions (scope, line, character, digest)
                SELECT scope, ?, ?, ? FROM lsp_hover_scopes WHERE scope=? AND revision=?
                ON CONFLICT(scope, line, character) DO UPDATE SET digest=excluded.digest""",
                (line, character, digest, scope, revision)).rowcount
        return written > 0
