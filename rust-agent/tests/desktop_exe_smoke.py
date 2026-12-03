"""Exercise a copied Windows portable EXE, a real WebView2 and the bundled Rust engine."""

import ctypes
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from websockets.sync.client import connect


def wait_for(probe, label, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := probe():
            return result
        time.sleep(0.15)
    raise RuntimeError(f"Timed out waiting for {label}")


def free_ports():
    with ExitStack() as allocated:
        ports = []
        for _ in range(3):
            listener = allocated.enter_context(socket.socket())
            listener.bind(("127.0.0.1", 0))
            ports.append(listener.getsockname()[1])
        return ports


def verify_workbench(client, debug, frontend):
    targets = client.get(f"http://127.0.0.1:{debug}/json/list").raise_for_status().json()
    target = next((p for p in targets if p.get("type") == "page"
                   and urlsplit(p.get("url", "")).port == frontend), None)
    if not target:
        return False
    with connect(target["webSocketDebuggerUrl"], open_timeout=4, close_timeout=2) as page:
        page.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {
            "expression": """Boolean(window.__CODE_AGENT_DESKTOP__?.integrated &&
                           document.querySelector('[role="menubar"][aria-label="IDE 菜单"]'))""",
            "returnByValue": True,
        }}))
        while True:
            reply = json.loads(page.recv(timeout=4))
            if reply.get("id") == 1:
                return reply.get("result", {}).get("result", {}).get("value") is True


def check_running_engine(cache):
    # Select only file paths. Desktop controller command lines contain a private token.
    query = """
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
    $engines = @(Get-CimInstance Win32_Process -Filter "Name='plotline-engine.exe'" |
        Where-Object { $_.ExecutablePath } | ForEach-Object {
            $parent = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $_.ParentProcessId)
            [PSCustomObject]@{ Engine=$_.ExecutablePath; Parent=$parent.ExecutablePath }
        })
    ConvertTo-Json -InputObject $engines -Compress
    """
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", query],
                            capture_output=True, encoding="utf-8", timeout=20, check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    for record in json.loads(result.stdout):
        engine, parent = Path(record["Engine"]), Path(record["Parent"] or "")
        if engine.is_relative_to(cache) and parent.is_relative_to(cache) and parent.name.lower() in {
            "python.exe", "pythonw.exe",
        }:
            return
    raise RuntimeError("Could not find a running Rust engine owned by the extracted Python backend")


def exercise_language_servers(client, project, runtime_dir):
    project.mkdir()
    document = project / "README.md"
    heading = "Portable Markdown Outline"
    text = f"# {heading}\n\n## Section two\n"
    document.write_text(text, encoding="utf-8")
    (project / ".marksman.toml").write_text('[core]\ntext_sync = "full"\n', encoding="utf-8")
    registered = client.post("/api/v1/code/projects", json={"mode": "open", "path": str(project)})
    prefix = "/api/v1/code/projects/" + registered.raise_for_status().json()["id"] + "/lsp"
    inventory = client.get(prefix, params={"tree": "main", "refresh": 1}, timeout=30).raise_for_status().json()
    rows = inventory["servers"]
    assert len(rows) == len({r["id"] for r in rows}) == 28
    for row in rows:
        assert row["state"] == "installed" and row["installed"], (row["id"], row["state"])
        executable = Path(row["resolved_command"])
        assert executable.is_file() and executable.resolve().is_relative_to(runtime_dir.resolve()), row
        if row["id"] != "jdtls":
            assert row.get("source") == "bundled", row["id"]
    markdown = next(row for row in rows if row["id"] == "markdown")
    assert Path(markdown["resolved_command"]).name.lower() == "marksman.exe" and markdown["args"] == ["server"]

    url = str(client.base_url.copy_with(scheme="ws")).rstrip("/") + prefix + "/stream?lang=markdown&tree=main"
    with connect(url, open_timeout=30, close_timeout=3) as language:
        # The backend owns initialize/initialized. Its ready notification carries
        # capabilities received from the real language server over stdio.
        ready = json.loads(language.recv(timeout=30))
        assert ready.get("method") == "code-agent/ready" and ready["params"]["server"] == "markdown", ready
        assert ready["params"]["capabilities"]["documentSymbolProvider"] is not False
        uri = document.as_uri()
        language.send(json.dumps({"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
            "textDocument": {"uri": uri, "languageId": "markdown", "version": 1, "text": text},
        }}))
        deadline = time.monotonic() + 20
        request_id = 0
        while time.monotonic() < deadline:
            request_id += 1
            language.send(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": "textDocument/documentSymbol",
                                      "params": {"textDocument": {"uri": uri}}}))
            while True:
                response = json.loads(language.recv(timeout=max(0.1, deadline - time.monotonic())))
                assert response.get("method") != "code-agent/error", response
                if response.get("id") == request_id:
                    break
            assert "error" not in response, response
            if any(heading in item["name"] for item in (response["result"] or [])):
                break
            # Some versions finish their initial workspace indexing after initialize.
            time.sleep(0.2)
        else:
            raise AssertionError(f"Marksman did not return the document heading {heading!r}")
        language.send(json.dumps({"jsonrpc": "2.0", "method": "textDocument/didClose",
                                  "params": {"textDocument": {"uri": uri}}}))
    print(f"PASS: 28/28 bundled language servers; Markdown returned heading {heading!r}.", flush=True)


def exercise_agent(client, home, cache):
    session = client.post("/api/v1/sessions", json={"permission_mode": "read-only"}).raise_for_status().json()
    prefix = "/api/v1/sessions/" + session["id"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        request = pool.submit(client.post, prefix + "/prompt", json={"text": "执行离线 echo 演示"}, timeout=45)

        def pending():
            if request.done():
                request.result().raise_for_status()
                raise RuntimeError("Offline tool returned before its one-time approval")
            return client.get(prefix + "/approvals/pending").raise_for_status().json()

        approval = wait_for(pending, "the offline echo approval", 18)
        arguments = json.loads(approval["arguments"])
        assert approval["tool"] == "bash" and arguments["command"] == "echo hello-from-code-agent"
        try:
            check_running_engine(cache)
        finally:
            client.post("/api/v1/approvals/" + approval["approval_id"] + "/decide",
                        json={"approved": True}).raise_for_status()
        result = request.result().raise_for_status().json()
    assert result["stop_reason"] == "end_turn" and result["turns"] == 2
    assert "exit_code=0\nhello-from-code-agent" in result["text"].replace("\r\n", "\n")
    events = client.get(prefix + "/events").raise_for_status().json()
    assert {"tool_use", "tool_result", "done"} <= {event["type"] for event in events}
    database = home / "code_agent.db"
    assert database.is_file()
    with sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True) as db:
        assert db.execute("SELECT 1 FROM sessions WHERE id=?", (session["id"],)).fetchone()
    db.close()


def run(exe, tmp, profile, *, installed=False):
    executable = exe
    if not installed:
        copy_dir = tmp / "standalone copy with spaces"
        copy_dir.mkdir()
        executable = Path(shutil.copy2(exe, copy_dir / exe.name))
    home, cache = tmp / "agent data", tmp / "payload cache"
    local, roaming = profile / "AppData/Local", profile / "AppData/Roaming"
    for path in [local, roaming, home, cache]:
        path.mkdir(parents=True, exist_ok=True)
    config = tmp / "offline.env"
    config.write_text("CODE_AGENT_PROVIDER=offline\nCODE_AGENT_AUTH_ENABLED=false\n", encoding="utf-8")
    system = Path(os.environ["SystemRoot"])
    backend, frontend, debug = free_ports()
    keep = {"SYSTEMROOT", "WINDIR", "COMSPEC", "SYSTEMDRIVE", "PATHEXT", "PROGRAMFILES",
            "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(TEMP=str(tmp), TMP=str(tmp), USERPROFILE=str(profile), HOME=str(profile),
               LOCALAPPDATA=str(local), APPDATA=str(roaming), CODE_AGENT_ENV_FILE=str(config),
               CODE_AGENT_RUST_CACHE=str(cache), CODE_AGENT_RUST_HOME=str(home), CODE_AGENT_PROVIDER="offline",
               CODE_AGENT_AUTH_ENABLED="false", CODE_AGENT_CODE_WATCH="0", CODE_AGENT_SKIP_MIGRATION="1",
               CODE_AGENT_LAUNCHER_BACKEND_PORT=str(backend), CODE_AGENT_LAUNCHER_FRONTEND_PORT=str(frontend),
               PATH=os.pathsep.join(map(str, [system / "System32", system, system / "System32/WindowsPowerShell/v1.0"])))
    diag = tmp / "diagnostics.json"
    proc = subprocess.Popen([executable, "--diagnostics-file", diag, "--diagnostics-port", str(debug),
                             "--diagnostics-exit-after-ms", "120000"], cwd=tmp, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    hwnd = None
    try:
        def ready():
            if proc.poll() is not None:
                raise RuntimeError(f"Desktop EXE exited before readiness with code {proc.returncode}")
            try:
                state = json.loads(diag.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                return None
            if state["state"] == "failed":
                raise RuntimeError("Desktop diagnostics reported startup failure")
            return state if state["state"] == "ready" else None

        state = wait_for(ready, "first-use extraction and desktop startup", 720)
        assert state["pid"] == proc.pid and state["integratedWorkbench"] and state["bundledRuntime"]
        runtime = exe.parent if installed else cache
        assert urlsplit(state["mainViewUrl"]).port == frontend and Path(state["root"]).is_relative_to(runtime)
        assert Path(state["nodeExecutable"]).is_relative_to(runtime)
        if installed:
            assert Path(state["root"]).resolve() == runtime.resolve() and not any(cache.iterdir())
        hwnd = ctypes.c_void_p(state["windowHandle"])
        owner = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        assert owner.value == proc.pid
        with httpx.Client(base_url=f"http://127.0.0.1:{backend}", trust_env=False, timeout=8) as client:
            wait_for(lambda: verify_workbench(client, debug, frontend), "the embedded IDE menu", 20)
            assert client.get("/healthz").raise_for_status().json()["ok"]
            exercise_language_servers(client, tmp / "markdown project", Path(state["root"]) / "runtimes")
            exercise_agent(client, home, runtime)
        if not installed:
            assert list(copy_dir.iterdir()) == [executable]
        assert ctypes.windll.user32.PostMessageW(hwnd, 0x10, 0, 0)  # WM_CLOSE on this HWND only.
        assert proc.wait(timeout=65) == 0
        assert json.loads(diag.read_text(encoding="utf-8-sig"))["state"] == "closed"

        def ports_released():
            for port in (backend, frontend, debug):
                with socket.socket() as probe:
                    probe.settimeout(0.2)
                    if probe.connect_ex(("127.0.0.1", port)) == 0:
                        return False
            return True

        wait_for(ports_released, "owned services and WebView debugging port to stop", 15)
    finally:
        if proc.poll() is None:
            if hwnd:
                owner = ctypes.c_ulong()
                ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
                if owner.value == proc.pid:
                    ctypes.windll.user32.PostMessageW(hwnd, 0x10, 0, 0)
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                subprocess.run([system / "System32/taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True, timeout=15, check=False)
                proc.wait(timeout=5)


if __name__ == "__main__":
    if os.name != "nt":
        raise SystemExit("This smoke test requires Windows.")
    exe = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else Path(__file__).resolve().parents[2] / "Plotline Rust 完整版.exe"
    # Windows input methods can keep their own diagnostic files open after the
    # GUI exits. Keep that synthetic OS profile separate so the application,
    # its extracted runtime and user data still undergo strict cleanup.
    with (
        tempfile.TemporaryDirectory(prefix="plotline-rust-ui-profile-", ignore_cleanup_errors=True) as profile,
        tempfile.TemporaryDirectory(prefix="plotline-rust-desktop-") as directory,
    ):
        run(exe, Path(directory), Path(profile))
    print("PASS: portable EXE, embedded workbench, bundled Rust/Python, offline tool turn, isolated data and clean exit.")
