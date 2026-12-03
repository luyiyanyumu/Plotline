"""Exercise the Windows launcher with the stop-input pipe open during a real tool call."""

import os
import socket
import subprocess
import time
from contextlib import suppress
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.name != "nt", reason="Windows batch launcher")
def test_launcher_echo_runs_before_enter_stops_service(tmp_path):
    for dependency in (".venv/Scripts/python.exe", "web/dist/index.html", "rust-agent/target/release/plotline-engine.exe"):
        if not (ROOT / dependency).is_file():
            pytest.skip(f"Windows release smoke test requires {dependency}")

    profile = tmp_path / "profile"
    profile.mkdir()
    config = tmp_path / ".env"
    config.write_text("CODE_AGENT_PROVIDER=offline\nCODE_AGENT_AUTH_ENABLED=false\nCODE_AGENT_CODE_WATCH=0\n", encoding="utf-8")
    allowed = {"SYSTEMROOT", "WINDIR", "COMSPEC", "SYSTEMDRIVE", "PATH", "PATHEXT", "TEMP", "TMP", "PROGRAMFILES"}
    env = {name: value for name, value in os.environ.items() if name.upper() in allowed}
    env.update(USERPROFILE=str(profile), HOME=str(profile), LOCALAPPDATA=str(profile / "Local"),
               APPDATA=str(profile / "Roaming"), CODE_AGENT_ENV_FILE=str(config))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    cmd = f'"{os.environ["COMSPEC"]}" /d /c ""{ROOT / "Plotline Rust.cmd"}" --port {port} --no-browser"'
    log = tmp_path / "launcher.log"
    with log.open("wb") as output:
        proc = subprocess.Popen(cmd, cwd=tmp_path, env=env, stdin=subprocess.PIPE,
                                stdout=output, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline:
                report = log.read_text(encoding="utf-8", errors="replace")
                if proc.poll() is not None:
                    pytest.fail(f"Launcher exited before becoming ready:\n{report}")
                if f"Plotline Rust 已启动：{url}/" in report:
                    break
                time.sleep(0.1)
            else:
                pytest.fail(f"Launcher did not become ready:\n{report}")

            # The launcher must keep its stop reader active while Git Bash inherits service stdin.
            with httpx.Client(base_url=url, trust_env=False, timeout=12) as client:
                assert client.get("/healthz").raise_for_status().json()["ok"]
                session_id = client.post("/api/v1/sessions", json={}).raise_for_status().json()["id"]
                endpoint = f"/api/v1/sessions/{session_id}"
                response = client.post(endpoint + "/prompt", json={"text": "执行离线 echo 演示"})
                result = response.raise_for_status().json()
                assert result["stop_reason"] == "end_turn"
                assert "exit_code=0\nhello-from-code-agent" in result["text"].replace("\r\n", "\n")
                events = client.get(endpoint + "/events").raise_for_status().json()
                assert {"tool_use", "tool_result", "done"} <= {event["type"] for event in events}
        finally:
            assert proc.stdin is not None
            with suppress(OSError):
                if proc.poll() is None:
                    proc.stdin.write(b"\n")
                    proc.stdin.flush()
            with suppress(OSError):
                proc.stdin.close()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                # Only the batch process created above and its own children are ours.
                subprocess.run(["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True, timeout=10, check=False)
                proc.wait(timeout=5)
                pytest.fail("The launcher did not stop after Enter")
    assert proc.returncode == 0
    assert "Application shutdown complete." in log.read_text(encoding="utf-8", errors="replace")
