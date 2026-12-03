"""Connection recovery must not expose credentials or replay repository writes."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException

from code_agent.api.app import create_app
from code_agent.api.security import hash_password
from code_agent.codeintel import git_connection as connection
from code_agent.codeintel import vcs


def runner(monkeypatch, *, remote="https://git.example/repo.git", helper="manager", version="2.6.1",
           network_code=0, network_output="a" * 40 + "\tHEAD", system="Windows"):
    calls = []

    async def run(root, args, **kwargs):
        calls.append((list(args), kwargs))
        if args[:2] == ["remote", "get-url"]:
            return 0, remote
        if args[:2] == ["config", "--get-urlmatch"]:
            return 0, helper
        if args[0] in {"credential-manager", "credential-manager-core"}:
            return 0, version
        assert args[-4:] == ["ls-remote", "--", "origin", "HEAD"]
        return network_code, network_output

    monkeypatch.setattr(connection, "run_git", run)
    monkeypatch.setattr(connection.platform, "system", lambda: system)
    return calls


def test_default_check_is_noninteractive_read_only_and_does_not_claim_write_permission(tmp_path, monkeypatch):
    calls = runner(monkeypatch)
    result = asyncio.run(connection.check_git_connection(tmp_path))
    assert result["ok"] and result["interactive_supported"] and result["action"] == "connection"
    assert "不代表" in result["message"] and "推送" in result["message"]
    args, options = calls[-1]
    assert args == ["ls-remote", "--", "origin", "HEAD"]
    assert options["timeout"] == 20
    assert options["extra_env"]["GCM_INTERACTIVE"] == "0"
    assert options["extra_env"]["GCM_GUI_PROMPT"] == "0"
    assert options["extra_env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert options["extra_env"]["GIT_ALLOW_PROTOCOL"] == "http:https:ssh"
    assert all("--set" not in args and "--unset" not in args and "erase" not in args for args, _ in calls)


def test_explicit_gui_authentication_keeps_terminal_fallback_disabled(tmp_path, monkeypatch):
    calls = runner(monkeypatch)
    result = asyncio.run(connection.check_git_connection(tmp_path, interactive=True))
    assert result["ok"] and result["interactive_supported"]
    options = calls[-1][1]
    assert calls[-1][0] == ["-c", "credential.helper=", "-c", "credential.helper=manager", "ls-remote", "--", "origin", "HEAD"]
    assert options["timeout"] == 120
    env = options["extra_env"]
    assert env["GCM_INTERACTIVE"] == env["GCM_GUI_PROMPT"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_ASKPASS"] == env["SSH_ASKPASS"] == ""
    assert env["GCM_TRACE_SECRETS"] == env["GCM_DEBUG"] == "0"


@pytest.mark.parametrize("options", [
    {"system": "Linux"}, {"helper": "store"}, {"helper": "!arbitrary helper"},
    {"helper": "manager\nstore"}, {"version": "1.20.0"}, {"remote": "ssh://git@git.example/repo.git"},
])
def test_unknown_gui_support_never_launches_network_authentication(tmp_path, monkeypatch, options):
    calls = runner(monkeypatch, **options)
    result = asyncio.run(connection.check_git_connection(tmp_path, interactive=True))
    assert not result["ok"] and not result["interactive_supported"]
    assert result["error_code"] == "git_interactive_unsupported" and "项目终端" in result["message"]
    assert not any(args[0] == "ls-remote" for args, _ in calls)


@pytest.mark.parametrize("remote", ["file:///tmp/repo", "ext::command", "C:/repo", "../repo", "-upload-pack=evil", "git://git.example/repo", "https://git.example/repo\nextra"])
def test_connection_rejects_local_helper_and_option_protocols(tmp_path, monkeypatch, remote):
    calls = runner(monkeypatch, remote=remote)
    result = asyncio.run(connection.check_git_connection(tmp_path))
    assert not result["ok"] and result["error_code"] == "git_connection_protocol"
    assert len(calls) == 1


@pytest.mark.parametrize("remote", ["git@git.example:repo.git", "ssh://git@git.example:2222/repo.git"])
def test_ssh_read_check_is_supported_without_claiming_gcm_support(tmp_path, monkeypatch, remote):
    calls = runner(monkeypatch, remote=remote)
    result = asyncio.run(connection.check_git_connection(tmp_path))
    assert result["ok"] and not result["interactive_supported"]
    assert len(calls) == 2


@pytest.mark.parametrize("success", [False, True])
def test_credentials_and_arbitrary_helper_output_never_reach_response(tmp_path, monkeypatch, success):
    output = "password=fixture-secret\nAuthorization: Basic fixture-secret\nfatal: Authentication failed\n" + "a" * 40 + "\tHEAD"
    runner(monkeypatch, remote="https://account:fixture-secret@git.example/repo?token=fixture-secret#fixture-secret",
           network_code=0 if success else 128, network_output=output)
    result = asyncio.run(connection.check_git_connection(tmp_path))
    assert "fixture-secret" not in json.dumps(result) and "account" not in result["remote"]
    assert result["remote"] == "https://git.example/repo"
    if success:
        assert result["output"] == "a" * 40 + "\tHEAD"
    else:
        assert result["error_code"] == "git_authentication"


def test_timeout_is_bounded_and_reported_without_raw_output(tmp_path, monkeypatch):
    calls = runner(monkeypatch, network_code=1, network_output="private text")
    moments = iter([10.0, 30.1])
    monkeypatch.setattr(connection, "monotonic", lambda: next(moments))
    result = asyncio.run(connection.check_git_connection(tmp_path))
    assert result["error_code"] == "git_connection_timeout" and "private text" not in json.dumps(result)
    assert calls[-1][1]["timeout"] == 20


def test_real_git_http_denial_fails_without_prompting_or_fetching(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    requested = []

    class Denied(BaseHTTPRequestHandler):
        def do_GET(self):
            requested.append(self.path)
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="fixture"')
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Denied)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for args in (["init", "-b", "main"], ["config", "credential.helper", ""],
                     ["remote", "add", "origin", f"http://127.0.0.1:{server.server_port}/repo.git"]):
            subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True, timeout=10)
        result = asyncio.run(connection.check_git_connection(tmp_path))
        assert not result["ok"] and result["error_code"] == "git_authentication"
        assert requested and all(path.endswith("/info/refs?service=git-upload-pack") for path in requested)
        assert not (tmp_path / ".git" / "FETCH_HEAD").exists()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_interactive_multiple_helpers_are_overridden_only_for_that_process(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    for args in (["init", "-b", "main"], ["remote", "add", "origin", "https://git.example/repo.git"],
                 ["config", "--add", "credential.helper", "!unknown-helper-must-not-run"],
                 ["config", "--add", "credential.helper", "manager"]):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True, timeout=10)
    real_run = connection.run_git
    requests = []

    async def inspect(root, args, **kwargs):
        if args == ["credential-manager", "--version"]:
            return 0, "2.6.1"
        if "ls-remote" in args:
            requests.append(args)
            return 0, "a" * 40 + "\tHEAD"
        return await real_run(root, args, **kwargs)

    monkeypatch.setattr(connection, "run_git", inspect)
    monkeypatch.setattr(connection.platform, "system", lambda: "Windows")
    result = asyncio.run(connection.check_git_connection(tmp_path, interactive=True))
    assert result["ok"] and result["interactive_supported"]
    assert requests == [["-c", "credential.helper=", "-c", "credential.helper=manager", "ls-remote", "--", "origin", "HEAD"]]
    configured = subprocess.run(["git", "-C", str(tmp_path), "config", "--get-all", "credential.helper"],
                                check=True, capture_output=True, text=True, timeout=10).stdout.splitlines()
    assert configured == ["!unknown-helper-must-not-run", "manager"]


def test_api_enforces_ownership_and_strict_interactive_body(agent_home, tmp_path, monkeypatch):
    monkeypatch.setenv("CODE_AGENT_CODE_WATCH", "0")

    async def no_embedding_probe():
        return {"found": False}

    monkeypatch.setattr("code_agent.retrieval.embed.autodetect_local", no_embedding_probe)
    checked = []

    async def check(root, *, interactive=False):
        checked.append((root, interactive))
        return {"ok": True, "action": "connection", "interactive_supported": True}

    monkeypatch.setattr("code_agent.api.code_api.check_git_connection", check)
    workspace = tmp_path / "project"
    workspace.mkdir()
    with TestClient(create_app(provider_name="offline")) as client:
        token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"}).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        project = client.post("/api/v1/code/projects", json={"mode": "open", "path": str(workspace)}).json()
        url = f"/api/v1/code/projects/{project['id']}/git/connection"
        for body in ({"interactive": "true"}, {"interactive": 1}, {"url": "https://other.example"}, {"interactive": True, "password": "not accepted"}):
            assert client.post(url, json=body).status_code == 422
        assert not checked
        assert client.post("/api/v1/code/projects/missing/git/connection", json={}).status_code == 404
        assert not checked
        assert client.post(url, json={}).status_code == 200
        assert client.post(url, json={"interactive": True}).status_code == 200
        assert checked == [(Path(workspace), False), (Path(workspace), True)]
        client.app.state.users.create("connection-other", hash_password("fixture-password"), role="user")
        other = client.post("/api/v1/auth/login", json={"username": "connection-other", "password": "fixture-password"}).json()["token"]
        client.headers["Authorization"] = f"Bearer {other}"
        assert client.post(url, json={"interactive": True}).status_code == 404
        assert len(checked) == 2


@pytest.mark.parametrize("system", ["Windows", "Linux"])
@pytest.mark.parametrize("cancel", [True, False])
def test_git_cancel_and_timeout_reap_owned_process_and_reader(tmp_path, monkeypatch, system, cancel):
    async def scenario():
        stopped, reading = asyncio.Event(), asyncio.Event()
        observed = {"read_done": False, "wait_done": False, "killed": 0}

        class Pipe:
            async def read(self, size):
                reading.set()
                await stopped.wait()
                observed["read_done"] = True
                return b""

        class Process:
            pid = 123456
            returncode = None
            stdout = Pipe()

            async def wait(self):
                await stopped.wait()
                observed["wait_done"] = True
                return self.returncode

        proc = Process()

        async def create(*args, **kwargs):
            assert kwargs["start_new_session"] is (system != "Windows")
            return proc

        async def kill(child):
            assert child is proc
            observed["killed"] += 1
            proc.returncode = -9
            stopped.set()

        monkeypatch.setattr(vcs.asyncio, "create_subprocess_exec", create)
        monkeypatch.setattr(vcs, "_kill_tree", kill)
        monkeypatch.setattr(vcs.platform, "system", lambda: system)
        task = asyncio.create_task(vcs.run_git(tmp_path, ["ls-remote", "origin", "HEAD"], timeout=0.01))
        await reading.wait()
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            assert (await task)[0] == -9
        assert observed == {"read_done": True, "wait_done": True, "killed": 1}

    asyncio.run(scenario())


def test_git_cancel_during_spawn_keeps_ownership_of_new_child(tmp_path, monkeypatch):
    async def scenario():
        spawning, release = asyncio.Event(), asyncio.Event()
        observed = []

        class Process:
            async def communicate(self):
                observed.append("drained")
                return b"", b""

        proc = Process()

        async def create(*args, **kwargs):
            spawning.set()
            await release.wait()
            return proc

        async def kill(child):
            assert child is proc
            observed.append("killed")

        monkeypatch.setattr(vcs.asyncio, "create_subprocess_exec", create)
        monkeypatch.setattr(vcs, "_kill_tree", kill)
        task = asyncio.create_task(vcs.run_git(tmp_path, ["ls-remote", "origin", "HEAD"]))
        await spawning.wait()
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert observed == ["killed", "drained"]

    asyncio.run(scenario())


@pytest.mark.parametrize("disconnect", [True, False])
def test_request_disconnect_or_cancellation_stops_only_owned_check(tmp_path, monkeypatch, disconnect):
    from code_agent.api import code_api

    async def scenario():
        started, cleaned = asyncio.Event(), asyncio.Event()

        async def check(*args, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        class Request:
            async def is_disconnected(self):
                await started.wait()
                return disconnect

        monkeypatch.setattr(code_api, "check_git_connection", check)
        task = asyncio.create_task(code_api._git_connection_until_disconnect(Request(), tmp_path, interactive=True))
        await started.wait()
        if disconnect:
            with pytest.raises(HTTPException) as error:
                await task
            assert error.value.status_code == 499
        else:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert cleaned.is_set()

    asyncio.run(scenario())
