"""The real Harness delivers files through live events, replay and download."""

from urllib.parse import quote

from fastapi.testclient import TestClient

from code_agent.api.app import create_app
from code_agent.api.security import hash_password
from code_agent.providers.offline import OfflineProvider


def test_chat_file_delivery_is_persisted_and_downloads_immutable_bytes(agent_home):
    def delivery(name, **arguments):
        return OfflineProvider.tool_call_turn(name, {
            **arguments,
            "_approval": {"purpose": "交付用户要求的文件", "effects": ["将产物存入当前会话"]},
        })

    def auth(client, username, password):
        login = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        assert login.status_code == 200, login.text
        return {"Authorization": f"Bearer {login.json()['token']}"}, login.json()["user"]["id"]

    def next_turn(ws, text):
        ws.send_json({"type": "prompt", "text": text})
        events = []
        for _ in range(100):
            event = ws.receive_json()
            if event["type"] == "tool_result":
                events.append(event)
            if event["type"] == "done":
                return events
        raise AssertionError("Agent did not finish the scripted turn")

    with TestClient(create_app(provider_name="offline")) as client:
        headers, uid = auth(client, "admin", "admin123")
        project_root = agent_home.parent / "report-project"
        project_root.mkdir()
        project = client.post("/api/v1/code/projects", json={"mode": "open", "path": str(project_root)}, headers=headers)
        assert project.status_code == 200, project.text
        project_id = project.json()["id"]
        response = client.post(f"/api/v1/code/projects/{project_id}/session", json={"permission_mode": "read-only"}, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["permission_mode"] == "read-only"
        sid = response.json()["id"]
        url = f"/api/v1/sessions/{sid}"
        runtime = client.app.state.sessions.get_runtime(sid, uid)
        original = bytes(range(256)) * 4
        source = runtime.workspace / "月度数据.zip"
        source.write_bytes(original)
        filename = "开发报告.md"
        runtime.router.provider_override = OfflineProvider(script=[
            delivery("deliver_file", filename=filename, content="第一版中文报告"),
            delivery("present", files=[{"path": source.name, "description": "原始数据包"}]),
            delivery("present", files=[{"path": source.name}, {"path": "missing.zip"}]),
            OfflineProvider.text_turn("文件已交付。"),
            delivery("deliver_file", filename=filename, content="第二版中文报告"),
            OfflineProvider.text_turn("已交付第二版。"),
        ])

        token = headers["Authorization"].split()[1]
        with client.websocket_connect(f"{url}/stream?token={token}") as ws:
            assert ws.receive_json()["type"] == "session_meta"
            first = next_turn(ws, "输出 Markdown 报告和压缩包")
            second = next_turn(ws, "再交付一份新版报告")

        assert len(first) == 3
        assert first[0]["payload"]["artifacts"] == [{
            "filename": filename, "description": "", "size": len("第一版中文报告".encode()),
        }]
        assert first[1]["payload"]["artifacts"] == [{
            "filename": source.name, "description": "原始数据包", "size": len(original),
        }]
        assert not first[2]["payload"].get("artifacts")
        assert all(isinstance(e["payload"]["result"], str) for e in [*first, *second])

        replay = client.get(f"{url}/events", headers=headers).json()
        assert [event for event in replay if event["type"] == "tool_result"] == [*first, *second]
        assert all(event["type"] != "approval_request" for event in replay)
        updated = second[0]["payload"]["artifacts"][0]
        assert updated["filename"] != filename
        staged = client.get(f"{url}/artifacts", headers=headers).json()
        assert {item["filename"] for item in staged if not item["filename"].endswith(".desc.txt")} == {
            filename, updated["filename"], source.name,
        }

        source.write_bytes(b"changed after delivery")
        assert sorted(project_root.iterdir()) == [source]
        binary_url = f"{url}/artifacts/{quote(source.name)}"
        binary = client.get(binary_url, headers=headers)
        assert binary.headers["content-disposition"].startswith("attachment;")
        assert binary.content == original
        assert client.get(f"{url}/artifacts/{quote(filename)}", headers=headers).content == "第一版中文报告".encode()
        assert client.get(f"{url}/artifacts/{quote(updated['filename'])}", headers=headers).content == "第二版中文报告".encode()

        client.app.state.users.create("other-user", hash_password("test-password"))
        other, _ = auth(client, "other-user", "test-password")
        assert client.get(binary_url, headers=other).status_code == 404
        assert client.get(binary_url).status_code == 401
