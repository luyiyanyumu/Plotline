import asyncio
import json
import subprocess
import threading
from pathlib import Path

import pytest

from code_agent.codeintel.service import CodeIntelService, SCAN_POLICY_REVISION
from code_agent.models.events import ModelTurn


class Projects:
    def set_scan(self, *_):
        pass


def project_at(root: Path):
    root.mkdir()
    return {"id": "fixture", "name": "fixture", "user_id": "owner", "root_path": str(root), "root_key": str(root)}


@pytest.mark.parametrize("automatic", [True, False], ids=["status-poll", "manual-retry"])
def test_old_index_is_reconciled_once_before_map_or_model(tmp_path, agent_home, monkeypatch, automatic):
    root = tmp_path / "project"
    project = project_at(root)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "app.py").write_text("def app():\n    return 1\n", encoding="utf-8")
    generated = root / "generated.txt"
    generated.write_text("PRIVATE_TEST_CONTENT", encoding="utf-8")
    old = CodeIntelService(Projects())
    try:
        asyncio.run(old.scan(project))
        index = old.index("fixture")
        assert index.file_row("generated.txt")
        index.execute("DELETE FROM meta WHERE key='scan_policy_revision'")
    finally:
        old.close()
    (root / ".git/info/exclude").write_text("/generated.txt\n", encoding="utf-8")

    async def run():
        service = CodeIntelService(Projects())
        entered, release = threading.Event(), threading.Event()
        scans, requests = [], []
        scan = service._scan_sync

        def blocked(*args):
            scans.append(args)
            entered.set()
            assert release.wait(10)
            return scan(*args)

        class Model:
            name = model = "fixture"

            async def chat(self, messages, tools):
                requests.append(messages[-1]["content"])
                return ModelTurn(text=json.dumps({"briefs": ["读取代码中的数据"] * 12}))

        service.brief_provider_factory = Model
        monkeypatch.setattr(service, "_scan_sync", blocked)
        try:
            assert not service.ensure_fresh(project, max_age_s=3600)
            start = service.maybe_autofill_briefs if automatic else service.start_brief_fill
            assert start(project)["started"]
            assert await asyncio.to_thread(entered.wait, 5)
            maps = [asyncio.create_task(service.ensure_indexed(project)) for _ in range(3)]
            await asyncio.sleep(0)
            assert not service.maybe_autofill_briefs(project)["started"]
            assert not service.start_brief_fill(project)["started"]
            assert not requests and all(not task.done() for task in maps)
            release.set()
            for result in await asyncio.gather(*maps):
                assert result["scan"]["removed"] == 1
            future = service._brief_futures.get(service._brief_key(project))
            if future is not None:
                await asyncio.wait_for(asyncio.wrap_future(future), 5)
            index = service.index("fixture")
            assert index.get_meta("scan_policy_revision") == SCAN_POLICY_REVISION
            assert index.file_row("generated.txt") is None and generated.is_file()
            assert requests and all("PRIVATE_TEST_CONTENT" not in prompt for prompt in requests)
            assert service.brief_fill_status(project)["missing"] == 0
            assert service.ensure_fresh(project)
            assert len(scans) == 1
        finally:
            release.set()
            await service.aclose()

    asyncio.run(run())


def test_new_empty_index_does_not_keep_enqueuing_scans(tmp_path, agent_home):
    project = project_at(tmp_path / "empty")

    async def run():
        service = CodeIntelService(Projects())
        try:
            service.maybe_autofill_briefs(project)
            future = service._brief_futures[service._brief_key(project)]
            await asyncio.wrap_future(future)
            assert service.refresh_status("fixture")["requested_generation"] == 0
            assert (await service.ensure_indexed(project))["scan"]["files"] == 0
            assert (await service.ensure_indexed(project))["index_refresh"]["requested_generation"] == 1
        finally:
            await service.aclose()

    asyncio.run(run())


def test_upgrade_reparses_old_gb18030_metadata_and_reuses_utf8(tmp_path, agent_home, monkeypatch):
    from code_agent.codeintel import service as service_module

    root = tmp_path / "encoded"
    project = project_at(root)
    (root / "legacy.py").write_bytes('class Record:\n    """组织信息。"""\n'.encode("gb18030"))
    (root / "current.py").write_text("value = 1\n", encoding="utf-8")

    async def run():
        service = CodeIntelService(Projects())
        try:
            with monkeypatch.context() as legacy:
                legacy.setattr(service_module, "_index_text", lambda path: path.read_text("utf-8", errors="replace"))
                await service.scan(project)
            index = service.index("fixture")
            old = index.symbol("sym:legacy.py#Record")
            assert "\ufffd" in old["doc"]
            index.execute("DELETE FROM meta WHERE key='scan_policy_revision'")
            upgraded = await service.ensure_indexed(project)
            corrected = index.symbol(old["id"])
            assert corrected["doc"] == "组织信息。"
            assert corrected["body_hash"] != old["body_hash"]
            assert upgraded["scan"]["parsed"] == 1 and upgraded["scan"]["reused"] == 1
            assert (await service.scan(project))["scan"]["reused"] == 2
        finally:
            await service.aclose()

    asyncio.run(run())
