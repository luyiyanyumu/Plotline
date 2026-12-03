"""Inline suggestions remain isolated from chats, tools, credentials and files."""
import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from code_agent import settings
from code_agent.agent.router import ModelRouter
from code_agent.api.deps import CurrentUser
from code_agent.api.inline_completion_api import mount_inline_completion_api
from code_agent.codeintel.inline_completion import InlineCompletionService, _insertion
from code_agent.models.events import ModelTurn, TokenUsage, ToolCall
from code_agent.sessions.model_selection import SessionModelDirectory


@pytest.fixture
def environment(agent_home, tmp_path):
    settings.save({"provider": "openai_compat", "base_url": "https://fixture.invalid/v1", "api_key": "fixture-secret",
                   "model_default": "global-model"})
    profile = settings.save_profile({"name": "Existing connection", "provider": "openai_compat",
                                    "base_url": "https://fixture.invalid/v1", "api_key": "profile-secret",
                                    "model_default": "deepseek-flash"})
    root = tmp_path / "project"
    root.mkdir()
    source = root / "source.py"
    source.write_text("def add(x):\n    return x\n", encoding="utf-8")
    meta = {"id": "owned", "user_id": "owner", "project_id": "project", "status": "active",
            "model_selection": json.dumps({"provider": profile["id"], "model": "deepseek-flash", "reasoningEffort": "high"})}
    other = {**meta, "id": "other-project", "project_id": "elsewhere"}
    repository = SimpleNamespace(get=lambda sid: {"owned": meta, "other-project": other}.get(sid))
    directory = SessionModelDirectory(ModelRouter("openai_compat"), repository)
    clients, configurations, requests = [], [], []
    behavior = SimpleNamespace(callback=None, turn=ModelTurn(text="return x + 1", usage=TokenUsage(input_tokens=17, output_tokens=5)))

    class Client:
        closed = False
        async def chat(self, messages, tools):
            requests.append((deepcopy(messages), deepcopy(tools)))
            if behavior.callback:
                return await behavior.callback(messages)
            return behavior.turn
        async def aclose(self):
            self.closed = True

    def factory(name, **kwargs):
        configurations.append({"provider": name, **kwargs})
        client = Client()
        clients.append(client)
        return client

    completion = InlineCompletionService(directory, provider_factory=factory, timeout=0.15)
    def owned(user, pid):
        if user != "owner" or pid != "project":
            raise KeyError("not owned")
        return {"id": pid, "root_path": str(root)}
    def session(sid, user):
        value = repository.get(sid)
        if user != "owner" or value is None:
            raise KeyError("not owned")
        return value
    app = FastAPI()
    app.state.auth_enabled = False
    app.state.local_user = CurrentUser("owner", "fixture", "user")
    mount_inline_completion_api(app, service=SimpleNamespace(get_owned=owned, root_of=lambda project: root),
                                manager=SimpleNamespace(model_directory=directory, get_meta=session), completion=completion)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, completion=completion, profile=profile, meta=meta, root=root,
                              source=source, behavior=behavior, requests=requests, clients=clients,
                              configurations=configurations, app=app, directory=directory)
    asyncio.run(completion.aclose())


def payload(**updates):
    return {"session_id": "owned", "tree": "main", "path": "source.py", "language": "python",
            "prefix": "def add(x):\n    ", "suffix": "", "line": 2, "column": 5, "document_version": 3, **updates}


def post(env, **updates):
    return env.client.post("/api/v1/code/projects/project/inline-completion", json=payload(**updates))


def test_existing_selected_model_gets_independent_fast_client_without_mutating_chat_or_source(environment):
    e = environment
    before, metadata, source = deepcopy(settings.load()), deepcopy(e.meta), e.source.read_bytes()
    response = post(e)
    assert response.status_code == 200 and response.json()["text"] == "return x + 1"
    assert response.json()["usage"]["input_tokens"] == 17
    assert e.configurations[0]["model"] == "deepseek-flash"
    assert e.configurations[0]["reasoning_effort"] == "off"
    assert e.configurations[0]["max_retries"] == 0 and e.configurations[0]["max_output_tokens"] == 256
    assert e.requests[0][1] == []
    assert json.loads(e.requests[0][0][1]["content"])["prefix"] == payload()["prefix"]
    assert e.meta == metadata and settings.load() == before and e.source.read_bytes() == source
    assert not e.directory.router._cache
    assert "fixture-secret" not in response.text and "profile-secret" not in response.text and "fixture.invalid" not in response.text
    assert json.loads(response.json()["model_context"])["provider"] == e.profile["id"]
    assert post(e).status_code == 200 and len(e.clients) == 1


def test_no_session_uses_default_without_changing_selected_chat(environment):
    e = environment
    assert post(e, session_id="").json()["text"]
    assert e.configurations[0]["model"] == "global-model"
    assert e.configurations[0].get("reasoning_effort") is None
    assert "deepseek-flash" in e.meta["model_selection"]


@pytest.mark.parametrize("updates", [{"session_id": "foreign"}, {"session_id": "other-project"}])
def test_foreign_or_unrelated_sessions_do_not_resolve_credentials(environment, updates):
    assert post(environment, **updates).status_code == 404
    assert environment.configurations == []


def test_project_and_auth_guards_run_before_model_calls(environment):
    e = environment
    assert e.client.post("/api/v1/code/projects/foreign/inline-completion", json=payload()).status_code == 404
    e.app.state.auth_enabled = True
    assert post(e).status_code == 401
    assert e.configurations == []


@pytest.mark.parametrize("updates", [{"prefix": "x" * 6001}, {"suffix": "x" * 2001}, {"path": "../outside.py"},
                                      {"path": "/outside.py"}, {"line": True}, {"document_version": -1},
                                      {"api_key": "forbidden"}, {"path": "source.py\n"}])
def test_invalid_or_escaping_requests_never_call_a_provider(environment, updates):
    assert post(environment, **updates).status_code == 422
    assert environment.requests == []


@pytest.mark.parametrize("name,content,reason", [(".env", b"SYNTHETIC_SECRET", "secret_file"),
                                               ("image.png", b"\x00binary", "readonly"),
                                               ("legacy.py", "中文".encode("utf-16"), "readonly")])
def test_sensitive_binary_and_encoding_readonly_files_are_not_sent(environment, name, content, reason):
    e = environment
    (e.root / name).write_bytes(content)
    response = post(e, path=name)
    assert response.status_code == 200 and response.json() == {"text": "", "reason": reason}
    assert e.requests == []


def test_readonly_tree_and_large_file_skip_model_without_full_file_read(environment):
    e = environment
    assert post(e, tree="task:readonly").json()["reason"] == "readonly"
    (e.root / "large.py").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    assert post(e, path="large.py").json()["reason"] == "readonly"
    assert not e.requests


def test_upstream_errors_do_not_echo_code_or_credentials(environment):
    async def fail(messages):
        raise RuntimeError("profile-secret " + messages[1]["content"])
    environment.behavior.callback = fail
    response = post(environment)
    assert response.json() == {"text": "", "reason": "provider_unavailable"}
    assert "profile-secret" not in response.text and "def add" not in response.text


def test_tool_plans_or_oversized_answers_are_never_executed_or_inserted(environment):
    e = environment
    e.behavior.turn = ModelTurn(text="bad", tool_calls=[ToolCall(name="bash", arguments={"command": "never"})])
    assert post(e).json()["reason"] == "no_suggestion"
    e.behavior.turn = ModelTurn(text="x" * 1537)
    assert post(e).json()["reason"] == "no_suggestion"


def test_timeout_cancels_only_the_completion_request_and_releases_its_slot(environment):
    e = environment
    cancelled = []
    async def wait(messages):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
    e.behavior.callback = wait
    assert post(e).json()["reason"] == "timeout"
    assert cancelled == [True] and not e.clients[0].closed and not e.completion._jobs
    e.behavior.callback = None
    assert post(e).json()["text"]


def test_short_rate_limit_is_per_owned_user_project(environment):
    e = environment
    for _ in range(12):
        assert post(e).json()["text"]
    assert post(e).json()["reason"] == "rate_limited"
    assert len(e.requests) == 12


def test_new_same_document_request_cancels_old_work_without_closing_shared_chat_or_client(environment):
    e = environment
    async def run():
        started = asyncio.Event()
        async def behavior(messages):
            data = json.loads(messages[1]["content"])
            if data["prefix"] == "old = ":
                started.set()
                await asyncio.Event().wait()
            return ModelTurn(text="new insertion")
        e.behavior.callback = behavior
        arguments = {"user_id": "owner", "project_id": "project", "path": "source.py", "language": "python", "suffix": "", "meta": e.meta}
        old = asyncio.create_task(e.completion.complete(prefix="old = ", **arguments))
        await started.wait()
        current = await e.completion.complete(prefix="new = ", **arguments)
        assert current["text"] == "new insertion" and (await old)["reason"] == "cancelled"
        assert not e.clients[0].closed and not e.completion._jobs
    asyncio.run(run())


def test_disconnected_caller_cancels_generation(environment):
    e = environment
    async def run():
        cancelled = []
        async def behavior(messages):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(True)
                raise
        async def disconnected():
            return True
        e.behavior.callback = behavior
        result = await e.completion.complete(user_id="owner", project_id="project", path="source.py", language="python",
                                             prefix="code", suffix="", meta=e.meta, disconnected=disconnected)
        assert result["reason"] == "cancelled" and cancelled == [True]
    asyncio.run(run())


@pytest.mark.parametrize("text,prefix,suffix,expected", [
    (" \n```python\n    return x\n``` \n", "", "", "    return x"),
    ("\n    return x\n", "", "", "\n    return x\n"),
    ("return value", "return ", "", "value"),
    ("def f():\n    return 1", "def f():\n    ", "", "return 1"),
    ("return value", "def f():\n    return ", "", "return value"),
    ("value)\n", "", ")\n", "value"),
    ("value)\n", "", ")\nnext_line", "value)\n"),
    ("    value", "    ", "", "    value"),
    ("````python\ninvalid fence\n```", "", "", ""),
])
def test_only_complete_fences_or_supplied_context_are_removed(text, prefix, suffix, expected):
    assert _insertion(text, prefix, suffix) == expected


def test_whitespace_wrapped_fence_is_removed_in_actual_api_response(environment):
    environment.behavior.turn = ModelTurn(text=" \n```python\n    value\n``` \t")
    assert post(environment, prefix="x = ").json()["text"] == "    value"


def test_project_parallel_limit_and_disconnect_watcher_failure_do_not_masquerade_as_cancellation(environment):
    e = environment
    async def run():
        started = asyncio.Event()
        count = 0
        async def behavior(messages):
            nonlocal count
            count += 1
            if count == 2:
                started.set()
            await asyncio.Event().wait()
        async def failed_watcher():
            raise RuntimeError("Synthetic disconnected check failure")
        e.behavior.callback = behavior
        arguments = {"user_id": "owner", "project_id": "project", "language": "python", "prefix": "code", "suffix": "", "meta": e.meta}
        first = asyncio.create_task(e.completion.complete(path="one.py", disconnected=failed_watcher, **arguments))
        second = asyncio.create_task(e.completion.complete(path="two.py", **arguments))
        await started.wait()
        assert (await e.completion.complete(path="three.py", **arguments))["reason"] == "busy"
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        second.cancel()
        await asyncio.gather(second, return_exceptions=True)
    asyncio.run(run())


def test_filesystem_readonly_file_is_not_sent_to_a_model(environment):
    e = environment
    e.source.chmod(0o444)
    try:
        assert post(e).json()["reason"] == "readonly"
        assert not e.requests
    finally:
        e.source.chmod(0o666)


def test_file_validation_reads_only_a_bounded_header(environment, monkeypatch):
    e = environment
    e.source.write_text("print('source')\n" * 10000, encoding="utf-8")
    from pathlib import Path
    original = Path.open
    lengths = []
    class Stream:
        def __init__(self, raw):
            self.raw = raw
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return self.raw.__exit__(*args)
        def read(self, length=-1):
            lengths.append(length)
            assert 0 <= length <= 8192
            return self.raw.read(length)
    def opened(path, *args, **kwargs):
        raw = original(path, *args, **kwargs)
        return Stream(raw) if path == e.source and args and args[0] == "rb" else raw
    monkeypatch.setattr(Path, "open", opened)
    assert post(e).json()["text"]
    assert lengths == [8192]
