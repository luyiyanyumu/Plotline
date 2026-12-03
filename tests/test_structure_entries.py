"""The structure workbench edits the owned main tree on disk."""

from concurrent.futures import ThreadPoolExecutor
import json
from types import SimpleNamespace

import pytest

from code_agent.codeintel import service as intel_service
from code_agent.models.events import ModelTurn
from code_agent.providers.base import current_generation_options
from test_editor_save import editor, wait_refresh


URL = "/api/v1/code/projects/p/entries"


def test_structure_entry_survives_tree_reload_and_opens_in_editor(editor):
    post = editor.client.post
    folder = post(URL, json={"kind": "dir", "path": "模块"})
    assert folder.status_code == 201
    assert folder.json() == {"path": "模块", "kind": "dir"}
    tree_url = "/api/v1/code/projects/p/tree"
    assert folder.json().items() <= editor.client.get(tree_url).json()["dirs"][0].items()
    assert editor.client.get(tree_url, params={"path": "模块"}).json()["files"] == []
    source = "def total():\n    return 3\n"
    path = "模块/计算.py"
    result = post(URL, json={"kind": "file", "path": path, "content": source, "tree": "main"})
    assert result.status_code == 201
    assert result.json()["index_refresh"]["requested_generation"] == 1
    assert (editor.root / path).read_bytes() == source.encode("utf-8")
    opened = editor.client.get("/api/v1/code/projects/p/file", params={"path": path}).json()
    assert opened["text"] == source
    wait_refresh(editor, lambda info: info["completed_generation"] >= 1)
    assert post(URL, json={"kind": "file", "path": "empty.md"}).status_code == 201
    assert (editor.root / "empty.md").read_bytes() == b""


def test_structure_entry_create_is_owner_scoped_and_main_only(editor):
    body = {"kind": "file", "path": "unwanted.md"}
    assert editor.client.post(URL, json=body, headers={"X-Fixture-User": "another"}).status_code == 404
    assert editor.client.post(URL, json={**body, "tree": "task:a"}).status_code == 422
    assert editor.client.post(URL, json=body, params={"tree": "task:a"}).status_code == 422
    assert not (editor.root / "unwanted.md").exists()


@pytest.mark.parametrize("body", [
    {"kind": "file", "path": "../outside.py"},
    {"kind": "file", "path": "/outside.py"},
    {"kind": "file", "path": "C:outside.py"},
    {"kind": "file", "path": ".git/config"},
    {"kind": "file", "path": "NUL.txt"},
    {"kind": "dir", "path": ".", "content": ""},
    {"kind": "dir", "path": "folder", "content": "body"},
    {"kind": "file", "path": "file", "content": "a\x00b"},
])
def test_invalid_structure_entries_leave_disk_and_index_alone(editor, body):
    assert editor.client.post(URL, json=body).status_code == 422
    assert sorted(p.name for p in editor.root.iterdir()) == ["a.txt", "source.py"]
    assert editor.intel.refresh_status("p")["requested_generation"] == 0


def test_structure_entry_collision_and_missing_parent(editor):
    assert editor.client.post(URL, json={"kind": "dir", "path": "a.txt"}).status_code == 409
    assert editor.client.post(URL, json={"kind": "file", "path": "a.txt", "content": "new"}).status_code == 409
    assert editor.client.post(URL, json={"kind": "file", "path": "missing/child.py"}).status_code == 404
    assert editor.target.read_bytes() == b"original\r\n"
    assert not (editor.root / "missing").exists()


def test_concurrent_structure_creations_preserve_winning_content(editor):
    def create(content):
        return editor.client.post(URL, json={"kind": "file", "path": "race.txt", "content": content}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, ["first", "second"]))
    assert sorted(results) == [201, 409]
    assert (editor.root / "race.txt").read_text() == ["first", "second"][results.index(201)]
    assert list(editor.root.glob(".editor-create-*")) == []


def test_external_file_created_while_staging_is_preserved(editor, monkeypatch):
    target = editor.root / "external.txt"
    fsync = intel_service.os.fsync

    def race(fd):
        target.write_bytes(b"outside editor")
        fsync(fd)

    monkeypatch.setattr(intel_service.os, "fsync", race)
    result = editor.client.post(URL, json={"kind": "file", "path": target.name, "content": "workbench"})
    assert result.status_code == 409
    assert target.read_bytes() == b"outside editor"
    assert list(editor.root.glob(".editor-create-*")) == []
    assert editor.intel.refresh_status("p")["requested_generation"] == 0


def test_failed_staging_leaves_no_partially_created_entry(editor, monkeypatch):
    def disk_full(fd):
        raise OSError("fixture write failed")

    monkeypatch.setattr(intel_service.os, "fsync", disk_full)
    result = editor.client.post(URL, json={"kind": "file", "path": "partial.txt", "content": "draft"})
    assert result.status_code == 500
    assert not (editor.root / "partial.txt").exists()
    assert list(editor.root.glob(".editor-create-*")) == []
    assert editor.intel.refresh_status("p")["requested_generation"] == 0


def test_created_file_remains_successful_if_index_cannot_be_queued(editor, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("test queue unavailable")

    monkeypatch.setattr(editor.intel, "_queue_scan", fail)
    result = editor.client.post(URL, json={"kind": "file", "path": "complete.txt", "content": "ready"})
    assert result.status_code == 201 and result.json()["index_refresh"]["state"] == "error"
    assert (editor.root / "complete.txt").read_bytes() == b"ready"


@pytest.fixture
def draft_model(editor):
    model = SimpleNamespace(name="fixture", turn=ModelTurn(text='{"content":"generated\\n"}'), calls=[], routes=[])

    async def chat(messages, tools):
        model.calls.append((messages, tools, current_generation_options()))
        if isinstance(model.turn, Exception):
            raise model.turn
        return model.turn

    def select(id):
        model.routes.append(id)
        return SimpleNamespace(resolve_default=lambda: model)

    def get_meta(id, user):
        if id == "missing" or user != "owner":
            raise KeyError()
        return {"project_id": "other" if id == "other" else "p", "status": "closed" if id == "closed" else "active"}

    model.chat = chat
    editor.manager.router = SimpleNamespace(resolve_default=lambda: model)
    editor.manager.model_directory = SimpleNamespace(router_for=select)
    editor.manager.get_meta = get_meta
    return model


DRAFT = {"path": "README.md", "instruction": "按命令行用法写说明", "content": "# 安装\n"}


def test_ai_draft_uses_owned_session_and_only_returns_exact_text(editor, draft_model):
    (editor.root / ".env").write_text("private=fixture")
    expected = "# 使用\n\n```sh\n    run\n```\n"
    draft_model.turn = ModelTurn(text="```json\n" + json.dumps({"content": expected}) + "\n```")
    reply = editor.client.post(URL + "/draft", json={**DRAFT, "session_id": "selected"})
    assert reply.status_code == 200 and reply.json() == {"path": DRAFT["path"], "content": expected}
    assert reply.headers["cache-control"] == "no-store"
    assert draft_model.routes == ["selected"] and len(draft_model.calls) == 1
    messages, tools, options = draft_model.calls[0]
    context = json.loads(messages[1]["content"])
    assert tools == [] and options.max_output_tokens == 8000
    assert context["path"] == "README.md" and context["instruction"] == DRAFT["instruction"]
    assert context["current_draft"] == DRAFT["content"] and "source.py" in context["siblings"]
    assert ".env" not in context["siblings"] and "private=fixture" not in messages[1]["content"]
    assert not (editor.root / DRAFT["path"]).exists()
    assert editor.intel.refresh_status("p")["requested_generation"] == 0
    committed = editor.client.post(URL, json={"kind": "file", **reply.json()})
    assert committed.status_code == 201 and (editor.root / DRAFT["path"]).read_bytes() == expected.encode()


@pytest.mark.parametrize(("changes", "code"), [
    ({"session_id": "missing"}, 404), ({"session_id": "other"}, 404), ({"session_id": "closed"}, 409),
    ({"path": "a.txt"}, 409), ({"path": ".env"}, 422), ({"path": "../child.txt"}, 422),
    ({"instruction": " "}, 422), ({"instruction": "a" * 4001}, 422),
    ({"content": "汉" * 22000}, 422), ({"tree": "task:x"}, 422),
])
def test_invalid_draft_never_calls_model(editor, draft_model, changes, code):
    assert editor.client.post(URL + "/draft", json={**DRAFT, **changes}).status_code == code
    assert not draft_model.calls


@pytest.mark.parametrize("turn", [
    ModelTurn(text='{"content":"half"}', stop_reason="max_tokens"),
    ModelTurn(text='{"content":"plausible"}', stop_reason="error"),
    ModelTurn(text='{"content":"unterminated'), ModelTurn(text='{"content":"  "}'),
    ModelTurn(text=json.dumps({"content": "x" * 65537})), ModelTurn(text="extra code outside the response"),
    RuntimeError("secret error marker"),
])
def test_unusable_model_result_never_returns_partial_draft(editor, draft_model, turn):
    draft_model.turn = turn
    result = editor.client.post(URL + "/draft", json=DRAFT)
    assert result.status_code == 502 and "content" not in result.json()
    assert "secret error marker" not in result.text and len(draft_model.calls) == 1
    assert not (editor.root / DRAFT["path"]).exists()


def test_drafts_require_project_owner_and_configured_model(editor, draft_model):
    denied = editor.client.post(URL + "/draft", json=DRAFT, headers={"X-Fixture-User": "another"})
    assert denied.status_code == 404
    draft_model.name = "offline"
    assert editor.client.post(URL + "/draft", json=DRAFT).status_code == 503 and not draft_model.calls
