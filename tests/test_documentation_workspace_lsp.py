"""Workspace hover lifecycle with real SQLite and offline fixture providers."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from code_agent.codeintel import lsp
from code_agent.codeintel.lsp_localization import restore_protocol_text
from code_agent.codeintel.documentation_imports import documentation_import_positions


class FixtureServer:
    def __init__(self, root, hover_calls, pause_first_hover):
        self.alive = True
        self.root = root
        self.documents = {}
        self.hover_calls = hover_calls
        self.pause_first_hover = pause_first_hover
        self.definition = root / "types.ts"
        self.dependency = self.definition.read_text(encoding="utf-8") if self.definition.is_file() else ""

    async def notify(self, method, params):
        if method == "java/projectConfigurationUpdate":
            return
        if method == "workspace/didChangeWatchedFiles":
            if any(item["uri"] == self.definition.as_uri() for item in params["changes"]):
                self.dependency = self.definition.read_text(encoding="utf-8")
            return
        document = params["textDocument"]
        uri = document["uri"]
        if method == "textDocument/didOpen":
            self.documents[uri] = document["text"]
        elif method == "textDocument/didChange":
            self.documents[uri] = params["contentChanges"][-1]["text"]
        elif method == "textDocument/didClose":
            self.documents.pop(uri)

    async def request(self, method, params, *, timeout, on_request_id):
        if method == "workspace/executeCommand":
            assert params["command"] == "java.project.getClasspaths"
            assert json.loads(params["arguments"][1]) == {"scope": "test"}
            return {"classpaths": [str(path) for path in self.root.glob("library-*.jar")], "modulepaths": []}
        assert method == "textDocument/hover"
        uri = params["textDocument"]["uri"]
        text = self.documents[uri]
        path = uri.rsplit("/", 1)[-1]
        dependency = self.dependency if path == "use.js" else text
        if path.endswith(".java"):
            dependency = next(self.root.glob("library-*.jar")).stem.rsplit("-", 1)[-1]
        elif path.startswith("consumer."):
            dependency = "fixture"
        self.hover_calls.append((path, text, params["position"]["character"]))
        if self.pause_first_hover is not None:
            started, release = self.pause_first_hover
            self.pause_first_hover = None
            started.set()
            await release.wait()
        return {"contents": {"kind": "markdown", "value": f"Returns the value type {dependency.split()[-1]}."}}

    async def stop(self):
        self.alive = False


@asynccontextmanager
async def workspace_manager(tmp_path, monkeypatch, *, pause_first_hover=None, jdtls=False):
    hover_calls = []
    model_calls = []

    async def translate(messages, tools):
        texts = json.loads(messages[-1]["content"])["texts"]
        model_calls.extend(texts)
        translated = [line.replace("Returns the value type", "返回值类型") for line in texts]
        return SimpleNamespace(text=json.dumps({"translations": translated}, ensure_ascii=False), tool_calls=[])

    provider = SimpleNamespace(name="fixture", model="fixture", base_url="offline", chat=translate)
    intel = SimpleNamespace(brief_provider_factory=lambda: provider)
    manager = lsp.LspManager(intel=intel, documentation_path=tmp_path / "documentation.sqlite3")
    manager.documentation_prewarm.debounce = 0

    async def start(project, language, tree, key, entry):
        root = Path(project["root_path"])
        client = FixtureServer(root, hover_calls, pause_first_hover)
        capabilities = {"hoverProvider": True}
        if entry["id"] == "jdtls":
            capabilities["executeCommandProvider"] = {"commands": ["java.project.getClasspaths"]}
        return lsp.LspSession(key=key, server_id=entry["id"], lang=language, project_id=project["id"],
                              tree_id=tree, root=root, command=entry["command"], args=[], client=client,
                              capabilities=capabilities)

    def servers(language, project):
        return [{"id": "jdtls" if jdtls and language == "java" else f"fixture-{language}",
                 "command": f"fixture-{language}"}]

    monkeypatch.setattr(lsp, "MAX_SESSIONS", 3)
    monkeypatch.setattr(lsp.lsp_catalog, "resolve_command", lambda command, *_: command)
    monkeypatch.setattr(manager, "servers_for_language", servers)
    monkeypatch.setattr(manager, "_start", start)
    try:
        yield manager, hover_calls, model_calls
    finally:
        await manager.stop_all()
        manager.documentation_prewarm.db.close()
        manager.documentation_translator.store.close()


async def wait_workspace(manager, project):
    await asyncio.wait_for(manager._documentation_jobs[project["id"], "main"], 8)
    return manager.documentation_status(project["id"], "main")["workspaces"][0]


async def editor_hover(manager, session, uri, *, cached=False, position=None):
    response = await manager.handle_client_request(session, {
        "id": 1, "method": "textDocument/hover", "params": {
            "textDocument": {"uri": uri}, "position": position or {"line": 0, "character": 2},
            "codeAgentCachedHover": cached,
        }})
    assert "error" not in response, response
    return response["result"]


def assert_translation(result, marker):
    assert result["documentation_translation"]["status"] == "ready"
    assert f"返回值类型 {marker}" in result["contents"]["value"]
    assert restore_protocol_text(result)["contents"]["value"] == f"Returns the value type {marker}."


def test_open_project_persists_hovers_and_revalidates_only_affected_language_family(tmp_path, monkeypatch):
    root = (tmp_path / "workspace").resolve()
    root.mkdir()
    reference, definition, unrelated = root / "use.js", root / "types.ts", root / "keep.py"
    reference.write_text("count\n", encoding="utf-8")
    definition.write_text("count = 1\n", encoding="utf-8")
    unrelated.write_text("count = 7\n", encoding="utf-8")
    project = {"id": "project", "root_path": str(root)}
    uri = reference.as_uri()

    async def flow():
        async with workspace_manager(tmp_path, monkeypatch) as (manager, hovers, translations):
            started = manager.start_documentation_prewarm(project)
            assert started["workspace_running"] and hovers == []
            status = await wait_workspace(manager, project)
            assert status["status"] == "completed" and status["processed_files"] == 3
            assert {call[0] for call in hovers} == {"use.js", "types.ts", "keep.py"}
            assert translations

            session = await manager.session_for(project, "javascript")
            await manager.open_document(session, uri, "count\n")
            hover_count = len(hovers)
            assert_translation(await editor_hover(manager, session, uri), "1")
            assert len(hovers) == hover_count

        async with workspace_manager(tmp_path, monkeypatch) as (manager, hovers, translations):
            manager.start_documentation_prewarm(project)
            assert (await wait_workspace(manager, project))["status"] == "completed"
            assert hovers == [] and translations == []
            session = await manager.session_for(project, "javascript")
            await manager.open_document(session, uri, "count\n")
            assert_translation(await editor_hover(manager, session, uri), "1")
            assert hovers == [] and translations == []

            definition.write_text("count = 22\n", encoding="utf-8")
            manager.refresh_documentation(project)
            assert await editor_hover(manager, session, uri, cached=True) is None
            assert (await wait_workspace(manager, project))["status"] == "completed"
            assert {call[0] for call in hovers} == {"use.js", "types.ts"}
            assert ("types.ts", "count = 22\n", 0) in hovers
            hover_count = len(hovers)
            assert_translation(await editor_hover(manager, session, uri), "22")
            assert len(hovers) == hover_count

    asyncio.run(flow())


def test_foreground_draft_wins_over_inflight_background_hover_for_same_document_version(tmp_path, monkeypatch):
    root = (tmp_path / "workspace").resolve()
    root.mkdir()
    source = root / "value.py"
    saved, draft = "count = 1\n", "count = 222\n"
    source.write_text(saved, encoding="utf-8")
    uri = source.as_uri()
    project = {"id": "project", "root_path": str(root)}

    async def flow():
        started, release = asyncio.Event(), asyncio.Event()
        async with workspace_manager(tmp_path, monkeypatch, pause_first_hover=(started, release)) as fixture:
            manager, hovers, _ = fixture
            manager.start_documentation_prewarm(project)
            await asyncio.wait_for(started.wait(), 5)
            session = await manager.session_for(project, "python")
            assert session.documents[uri] == 1
            await manager.open_document(session, uri, draft)
            release.set()
            await wait_workspace(manager, project)
            assert session.documents[uri] == 1
            assert session.client.documents[uri] == draft
            assert session.document_texts[uri] == draft
            result = await editor_hover(manager, session, uri)
            assert restore_protocol_text(result)["contents"]["value"] == "Returns the value type 222."
            assert hovers == [("value.py", saved, 0), ("value.py", draft, 2)]
            assert manager.documentation_prewarm.lookup(session, uri, {"line": 0, "character": 2}) is None

            await manager.close_document(session, uri)
            manager.refresh_documentation(project)
            assert (await wait_workspace(manager, project))["status"] == "completed"
            assert hovers[-1] == ("value.py", saved, 0)
            await manager.open_document(session, uri, saved)
            assert_translation(await editor_hover(manager, session, uri), "1")

    asyncio.run(flow())


def test_dependency_imports_warm_first_and_survive_restart_until_resolved_jar_changes(tmp_path, monkeypatch):
    root = (tmp_path / "workspace").resolve()
    root.mkdir()
    sources = {
        "App.java": ("java", "import fixture.library.Converter;\nclass App {}\n"),
        "consumer.py": ("python", "from fixture_library import Converter\nConverter()\n"),
        "consumer.ts": ("typescript", "import { Converter } from 'fixture-library';\nnew Converter();\n"),
    }
    for filename, (_, text) in sources.items():
        (root / filename).write_text(text, encoding="utf-8")
    (root / "library-1.jar").write_bytes(b"PK\x00\x01")
    project = {"id": "project", "root_path": str(root)}

    async def flow():
        async with workspace_manager(tmp_path, monkeypatch, jdtls=True) as (manager, hovers, _):
            manager.start_documentation_prewarm(project)
            status = await wait_workspace(manager, project)
            assert status["status"] == "completed", (status, manager._documentation_classpaths, hovers)
            for call, (filename, (language, text)) in zip(hovers, sources.items()):
                first = next(iter(documentation_import_positions(language, text)))
                assert call == (filename, text, first["character"])

        async with workspace_manager(tmp_path, monkeypatch, jdtls=True) as (manager, hovers, translations):
            manager.start_documentation_prewarm(project)
            assert (await wait_workspace(manager, project))["status"] == "completed"
            assert hovers == [] and translations == []
            uri = (root / "App.java").as_uri()
            language, text = sources["App.java"]
            position = next(iter(documentation_import_positions(language, text)))
            session = await manager.session_for(project, language)
            await manager.open_document(session, uri, text)
            assert_translation(await editor_hover(manager, session, uri, cached=True, position=position), "1")

            messages = []
            manager.subscribe(session, messages.append)
            (root / "library-1.jar").rename(root / "library-2.jar")
            manager._on_notification(session, {"method": "language/eventNotification",
                                              "params": {"type": "ClasspathUpdated"}})
            assert await editor_hover(manager, session, uri, cached=True, position=position) is None
            assert (await wait_workspace(manager, project))["status"] == "completed"
            assert {call[0] for call in hovers} == {"App.java"}
            assert any(msg.get("params", {}).get("status") == "invalidated" for msg in messages)
            assert_translation(await editor_hover(manager, session, uri, cached=True, position=position), "2")
    asyncio.run(flow())
