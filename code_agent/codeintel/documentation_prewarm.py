"""Proactive LSP documentation harvesting, with resumable content checkpoints.

The scanner supplies query positions only; all documentation remains actual LSP
evidence. Work uses synchronized editor text, never an on-disk replacement for a
dirty buffer. A single background worker leaves capacity for interactive calls.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import itertools
import json
import re
import sqlite3
import time
from collections import OrderedDict
from pathlib import Path

from code_agent.codeintel.documentation_imports import documentation_import_positions
from code_agent.codeintel.documentation_translation import needs_translation
from code_agent.codeintel.documentation_workspace import source_digest
from code_agent.codeintel.hover_receipt_store import HoverReceiptStore
from code_agent.codeintel.projects import is_secret_file
from code_agent.codeintel.uri import normalize_uri, uri_to_path, uri_to_rel


_WORD = re.compile(r"[^\W\d]\w*")
_CALL = re.compile(r"\s*\(")


def apply_changes(text: str | None, changes: list[dict]) -> str | None:
    def offset(value, point):
        lines = value.splitlines(keepends=True)
        line, column = point["line"], point["character"]
        if line == len(lines) and column == 0:
            return len(value)
        if line < 0 or line >= len(lines) or column < 0:
            raise ValueError("invalid position")
        encoded = lines[line].encode("utf-16-le")
        if column * 2 > len(encoded):
            raise ValueError("invalid column")
        prefix = encoded[:column * 2].decode("utf-16-le")
        return sum(map(len, lines[:line])) + len(prefix)

    try:
        for change in changes:
            if "range" not in change:
                text = change["text"]
            elif text is not None:
                span = change["range"]
                start, end = offset(text, span["start"]), offset(text, span["end"])
                if start > end:
                    return None
                text = text[:start] + change["text"] + text[end:]
        return text
    except (KeyError, TypeError, ValueError, UnicodeError):
        return None


def candidate_positions(text: str):
    """Calls first, then every remaining identifier, across programming languages.

    No deduplication by name: shadowed bindings and overloads can have different
    documentation. Offsets are UTF-16 as advertised in initialize.
    """
    lines = text.splitlines()
    for calls in (True, False):
        for number, line in enumerate(lines):
            previous = character = 0
            for match in _WORD.finditer(line):
                is_call = bool(_CALL.match(line, match.end()))
                if calls != is_call:
                    continue
                character += len(line[previous:match.start()].encode("utf-16-le", errors="surrogatepass")) // 2
                previous = match.start()
                yield {"line": number, "character": character}


def _token_start(text: str, line: int, character: int) -> int | None:
    lines = text.splitlines()
    if line >= len(lines):
        return None
    value = lines[line]
    try:
        offset = len(value.encode("utf-16-le")[:character * 2].decode("utf-16-le"))
    except UnicodeError:
        return None
    for match in _WORD.finditer(value):
        if match.start() <= offset < match.end():
            return len(value[:match.start()].encode("utf-16-le")) // 2
    return None


JAVA_BUILD_FILES = frozenset({
    "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts",
    "gradle.properties", "gradle.lockfile", "gradle-wrapper.properties", ".classpath", ".project",
    "org.eclipse.jdt.core.prefs", "maven.config", "jvm.config", "extensions.xml",
})


def java_build_file(path: Path) -> bool:
    return (path.name in JAVA_BUILD_FILES or path.name.endswith((".versions.toml", ".gradle", ".gradle.kts"))
            or path.suffix == ".lockfile" and "dependency-locks" in path.parts)


def dependency_inputs(root: Path, *, paths=()) -> dict[str, str]:
    names = JAVA_BUILD_FILES | {
        "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "tsconfig.json", "jsconfig.json",
        "npm-shrinkwrap.json", "bun.lock", "bun.lockb", "deno.json", "deno.jsonc", "deno.lock",
        "pnpm-workspace.yaml",
        "Cargo.lock", "Cargo.toml", "go.mod", "go.sum", "pyproject.toml", "poetry.lock", "pyrightconfig.json",
        "requirements.txt", "uv.lock", "Pipfile", "Pipfile.lock", "pdm.lock", "setup.cfg", "setup.py",
        "composer.json", "composer.lock", "Gemfile", "Gemfile.lock",
        "Package.swift", "Package.resolved", ".clangd", "compile_commands.json", "compile_flags.txt",
        "packages.lock.json", "Directory.Packages.props", "Directory.Build.props", "global.json",
        "conanfile.txt", "conanfile.py", "conan.lock", "vcpkg.json", "vcpkg-configuration.json",
    }
    inputs = {}
    root = root.resolve()
    folders = {root, root / "backend", root / "frontend", root / "web"}
    manifests = set()
    for rel in paths:
        rel = Path(rel)
        if rel.is_absolute() or ".." in rel.parts:
            continue
        path = root / rel
        if (path.name in names or java_build_file(rel) or path.suffix == ".csproj"
                or path.name.startswith(("requirements-", "constraints-")) and path.suffix in {".txt", ".in"}
                or (path.suffix == ".json" and path.name.startswith(("tsconfig.", "jsconfig.")))):
            manifests.add(path)
        if path.name in {"pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"}:
            folders.add(path.parent)
    for folder in folders:
        manifests.update(folder / name for name in names)
        for pattern in ("*.csproj", "tsconfig.*.json", "jsconfig.*.json"):
            manifests.update(folder.glob(pattern))
        manifests.add(folder / ".settings" / "org.eclipse.jdt.core.prefs")
        manifests.update(folder / ".mvn" / name for name in ("maven.config", "jvm.config", "extensions.xml"))
        manifests.add(folder / "gradle" / "wrapper" / "gradle-wrapper.properties")
        manifests.update((folder / "gradle").glob("*.versions.toml"))
        manifests.update((folder / "gradle" / "dependency-locks").glob("*.lockfile"))
    for path in sorted(manifests):
        try:
            target = path.resolve()
            target.relative_to(root)
            limit = 4 * 1024 * 1024
            if target != path or not target.is_file() or target.stat().st_size > limit:
                continue
            with target.open("rb") as stream:
                data = stream.read(limit + 1)
            if len(data) > limit:
                continue
            inputs[path.relative_to(root).as_posix()] = hashlib.sha256(data).hexdigest()
        except (OSError, ValueError, RuntimeError):
            continue
    return inputs


def dependency_fingerprint(root: Path, *, paths=()) -> str:
    return dependency_inputs_fingerprint(dependency_inputs(root, paths=paths))


def dependency_inputs_fingerprint(inputs: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for path, fingerprint in inputs.items():
        digest.update(path.encode())
        digest.update(b"\0")
        digest.update(bytes.fromhex(fingerprint))
    return digest.hexdigest()


class DocumentationPrewarmer:
    def __init__(self, manager, path: Path | None = None, *, debounce=0.75):
        self.manager = manager
        self.debounce = debounce
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False, timeout=1)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS lsp_documentation_warmup_v2 "
                        "(scope TEXT PRIMARY KEY, revision TEXT NOT NULL, cursor INTEGER NOT NULL, completed INTEGER NOT NULL)")
        self.db.commit()
        self.receipts = HoverReceiptStore(self.db)
        self._dependency_epochs = {}
        self.pending = OrderedDict()
        self.states = {}
        self.task = None
        self._paused = False
        self._wake = asyncio.Event()

    def _workspace_revision(self, session, *, refresh=False):
        resolver = getattr(self.manager, "documentation_revision", None)
        if callable(resolver):
            return resolver(session)
        key = (session.project_id, session.tree_id, session.root)
        if refresh or key not in self._dependency_epochs:
            self._dependency_epochs[key] = dependency_fingerprint(session.root)
        return self._dependency_epochs[key]

    def _cacheable(self, session, uri):
        check = getattr(self.manager, "documentation_cacheable", None)
        return not callable(check) or check(session, uri)

    @staticmethod
    def _scope(session, uri):
        path = uri_to_path(uri)
        relative = uri_to_rel(uri, session.root)
        if path is None or not relative or relative == "." or is_secret_file(path) or is_secret_file(relative):
            return None
        launch = [session.project_id, session.tree_id, str(session.root), session.server_id, session.lang,
                  session.command, session.args, getattr(session, "settings", {}),
                  getattr(session, "environment", {}), getattr(getattr(session, "client", None), "env", None),
                  normalize_uri(uri)]
        return hashlib.sha256(json.dumps(launch, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    @staticmethod
    def _revision(source, workspace_revision):
        return hashlib.sha256(json.dumps(["harvest-v2", source, workspace_revision]).encode()).hexdigest()

    def _identity(self, session, uri, text, workspace_revision):
        scope = self._scope(session, uri)
        if scope is None:
            return None
        existing = self.states.get((id(session), uri))
        if existing and existing["text"] is text:
            source = existing["source_digest"]
        else:
            source = source_digest(text)
        return scope, self._revision(source, workspace_revision), source

    @staticmethod
    def _checkpoint_scope(scope, imports_only):
        return scope + ":imports-v1" if imports_only else scope

    def file_is_ready(self, session, uri, saved_digest, *, imports_only=False):
        """Check a current inventory file without opening it in the language server."""
        if self._paused or not session.alive or not isinstance(uri, str) or not saved_digest:
            return False
        scope = self._scope(session, uri)
        if scope is None:
            return False
        revision = self._revision(saved_digest, self._workspace_revision(session))
        try:
            return self.db.execute("SELECT 1 FROM lsp_documentation_warmup_v2 WHERE scope=? AND revision=? AND completed=1",
                                   (self._checkpoint_scope(scope, imports_only), revision)).fetchone() is not None
        except sqlite3.Error:
            return False

    def snapshot(self, session, uri):
        """Capture the exact document revision before awaiting an LSP response."""
        if (self._paused or not session.alive or not isinstance(uri, str) or uri not in session.documents
                or not self._cacheable(session, uri)):
            return None
        text = session.document_texts.get(uri)
        if not isinstance(text, str):
            return None
        identity = self._identity(session, uri, text, self._workspace_revision(session))
        if identity is None:
            return None
        return (*identity[:2], session.documents[uri], self.manager._generation)

    @staticmethod
    def _position(position):
        if isinstance(position, dict):
            line, character = position.get("line"), position.get("character")
            if all(type(value) is int and 0 <= value <= 2**31 - 1 for value in (line, character)):
                return line, character
        return None

    def lookup(self, session, uri, position):
        """Retrieve raw documentation for the current UTF-16 occurrence."""
        point = self._position(position)
        if point is None:
            return None
        identity = self.snapshot(session, uri)
        if identity is None:
            return None
        try:
            return self._lookup(session.document_texts[uri], point, identity)
        except sqlite3.Error:
            return None

    def _lookup(self, text, point, identity):
        scope, revision = identity[:2]
        line, character = point
        result = self.receipts.get(scope, revision, line, character)
        if result is not None:
            return result
        start = _token_start(text, line, character)
        if start is None or start == character:
            return None
        result = self.receipts.get(scope, revision, line, start)
        span = result.get("range") if result else None
        if isinstance(span, dict):
            begin, end = self._position(span.get("start")), self._position(span.get("end"))
            if begin is None or end is None or not begin <= point < end:
                return None
        return result

    def remember(self, session, uri, position, result, *, snapshot=None):
        """Keep a successful foreground reply only while its snapshot is current."""
        point = self._position(position)
        if point is None or not isinstance(result, dict) or not result.get("contents"):
            return False
        identity = self.snapshot(session, uri)
        if identity is None or (snapshot is not None and snapshot != identity):
            return False
        scope, revision = identity[:2]
        try:
            if not self.receipts.has_version(scope, revision):
                self._prepare(scope, revision)
            return self.receipts.put(scope, revision, *point, result)
        except sqlite3.Error:
            return False

    def _prepare(self, scope, revision):
        # Revision and checkpoint switch together. In A → B → A, the old A
        # checkpoint cannot claim completion after its receipts were replaced.
        with self.db:
            checkpoints = (scope, self._checkpoint_scope(scope, True))
            self.db.executemany("INSERT INTO lsp_documentation_warmup_v2 VALUES (?, ?, 0, 0) "
                                "ON CONFLICT(scope) DO UPDATE SET revision=excluded.revision, cursor=0, completed=0 "
                                "WHERE revision<>excluded.revision", ((key, revision) for key in checkpoints))
            if self.receipts.prepare(scope, revision):
                self.db.execute("UPDATE lsp_documentation_warmup_v2 SET cursor=0, completed=0 WHERE scope IN (?, ?)",
                                checkpoints)

    def schedule(self, session, uri, text, *, force=False, imports_only=False):
        if (self._paused or not session.alive or not session.supports("hoverProvider") or not isinstance(text, str)
                or not isinstance(uri, str) or uri not in session.documents or session.document_texts.get(uri) != text
                or not self._cacheable(session, uri)):
            return
        key = (id(session), uri)
        workspace_revision = self._workspace_revision(session, refresh=True)
        identity = self._identity(session, uri, text, workspace_revision)
        if identity is None:
            return
        scope, revision, source = identity
        existing = self.states.get(key)
        if (existing and existing["scope"] == scope and existing["revision"] == revision
                and existing["imports_only"] == imports_only
                and existing["version"] == session.documents[uri]
                and (existing["status"] in {"queued", "running", "ready"}
                     or (not force and existing["status"] == "partial"))):
            return
        # Editor synchronization must not replace a priority pass in progress.
        if (existing and not force and existing["imports_only"] and existing["revision"] == revision
                and existing["version"] == session.documents[uri] and existing["status"] in {"queued", "running"}):
            return
        checkpoint = self._checkpoint_scope(scope, imports_only)
        try:
            self._prepare(scope, revision)
            cursor, complete = self.db.execute("SELECT cursor, completed FROM lsp_documentation_warmup_v2 WHERE scope=?",
                                               (checkpoint,)).fetchone()
        except sqlite3.Error:
            return
        positions = (lambda: documentation_import_positions(session.lang, text)) if imports_only else (
            lambda: candidate_positions(text))
        state = {"scope": scope, "revision": revision, "workspace_revision": workspace_revision, "source_digest": source,
                 "uri": uri, "version": session.documents[uri],
                 "checkpoint": checkpoint, "imports_only": imports_only, "candidate_positions": positions,
                 "status": "ready" if complete else "queued", "processed": cursor,
                 "translated": 0, "failed": 0, "session": session,
                 "positions": itertools.islice(positions(), cursor, None),
                 "text": text, "generation": self.manager._generation, "retry_at": 0,
                 "retry_translation": bool(existing and existing["status"] == "partial"),
                 "first_failed": None, "empty": 0, "last_notify": 0}
        self.states[key] = state
        self.pending.pop(key, None)
        if not complete:
            self.pending[key] = state
            self.pending.move_to_end(key, last=False)  # current editor before older workspace files
            self._wake.set()
            self._ensure_worker()

    def _ensure_worker(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run())

    def cancel(self, session, uri=None):
        for key, state in list(self.states.items()):
            if state["session"] is session and (uri is None or state["uri"] == uri):
                state["status"] = "cancelled"
                self.pending.pop(key, None)
                self.states.pop(key, None)

    def current(self, state):
        session, uri = state["session"], state["uri"]
        return (not self._paused and session.alive and state["generation"] == self.manager._generation
                and self.states.get((id(session), uri)) is state
                and session.documents.get(uri) == state["version"]
                and session.document_texts.get(uri) == state["text"]
                and self._cacheable(session, uri)
                and self._workspace_revision(session) == state["workspace_revision"])

    def _discard_stale(self, state):
        if self.current(state):
            return False
        state["status"] = "cancelled"
        return True

    def _checkpoint(self, state, *, completed=False):
        cursor = state["first_failed"] if state["first_failed"] is not None else state["processed"]
        with contextlib.suppress(sqlite3.Error), self.db:
            self.db.execute("UPDATE lsp_documentation_warmup_v2 SET cursor=?, completed=? WHERE scope=? AND revision=?",
                            (cursor, int(completed), state["checkpoint"], state["revision"]))

    @staticmethod
    def _failed(state):
        state["failed"] += 1
        if state["first_failed"] is None:
            state["first_failed"] = state["processed"]

    def _notify(self, state):
        session = state["session"]
        state["last_notify"] = time.monotonic()
        self.manager._publish(session, {"jsonrpc": "2.0", "method": "code-agent/documentationUpdated", "params": {
            "uri": state["uri"], "version": state["version"], "status": state["status"],
            "prewarm": self._view(state)}})

    @staticmethod
    def _view(state):
        return {key: state[key] for key in ("uri", "version", "status", "processed", "translated", "failed", "empty")}

    def status(self, project_id=None, tree_id=None):
        states = [state for state in self.states.values()
                  if (project_id is None or state["session"].project_id == project_id)
                  and (tree_id is None or state["session"].tree_id == tree_id)]
        return {"files": [self._view(state) for state in states], "queued": sum(s["status"] == "queued" for s in states),
                "running": sum(s["status"] == "running" for s in states),
                "ready": sum(s["status"] == "ready" for s in states),
                "failed": sum(s["failed"] for s in states), "processed": sum(s["processed"] for s in states)}

    async def _run(self):
        await asyncio.sleep(self.debounce)
        while self.pending and not self._paused:
            key, state = self.pending.popitem(last=False)
            if self._discard_stale(state):
                continue
            now = asyncio.get_running_loop().time()
            if state["retry_at"] > now:
                self.pending[key] = state
                if any(item["retry_at"] <= now for item in self.pending.values()):
                    continue
                self._wake.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), timeout=0.5)
                continue
            position = next(state["positions"], None)
            if position is None:
                state["status"] = "ready" if not state["failed"] else "partial"
                # A successful scan can encounter undocumented tokens. Only
                # positive hovers are cached, so a later hover can ask again.
                self._checkpoint(state, completed=not state["failed"])
                self._notify(state)
                if state["first_failed"] is not None:
                    state["processed"] = state["first_failed"]
                    state["positions"] = itertools.islice(state["candidate_positions"](), state["processed"], None)
                    state["first_failed"] = None
                    state["empty"] = 0
                    state["failed"] = 0
                    state["retry_translation"] = True
                    state["retry_at"] = asyncio.get_running_loop().time() + 60
                    self.pending[key] = state
                continue
            state["status"] = "running"
            produced = False
            try:
                receipt_key = (state["scope"], state["revision"], position["line"], position["character"])
                result = self.receipts.get(*receipt_key)
                if result is None:
                    result = await self.manager.request(state["session"], "textDocument/hover", {
                        "textDocument": {"uri": state["uri"]}, "position": position}, timeout=5)
                    if self._discard_stale(state):
                        continue
                    self.receipts.put(*receipt_key, result)
                if isinstance(result, dict) and result.get("contents"):
                    translator = self.manager.documentation_translator
                    stateful = getattr(translator, "translate_hover_state", None)
                    if callable(stateful):
                        translated = await stateful(result, scope="prewarm", retry=state["retry_translation"])
                    else:
                        translated = await translator.translate_hover(result, scope="prewarm")
                    if self._discard_stale(state):
                        continue
                    translation = translated.get("documentation_translation") or {}
                    status = translation.get("status")
                    if status == "ready" or (status is None and (translation or translated != result)):
                        state["translated"] += 1
                        produced = True
                    elif status == "failed" or (status != "untranslated" and needs_translation(result["contents"])):
                        self._failed(state)
                else:
                    state["empty"] += 1
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 -- best-effort harvesting must not stop the editor
                if self._discard_stale(state):
                    continue
                self._failed(state)
            if self._discard_stale(state):
                continue
            state["processed"] += 1
            self._checkpoint(state)
            if produced and time.monotonic() - state["last_notify"] >= 2:
                self._notify(state)
            self.pending[key] = state
            await asyncio.sleep(0.02)

    async def close(self):
        self._paused = True
        if self.task and not self.task.done():
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        self.task = None
        self.pending.clear()
        self.states.clear()
        self._dependency_epochs.clear()
        self._paused = False
