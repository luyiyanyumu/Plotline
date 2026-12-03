"""Capture actual bundled Pyright variable hover in a disposable isolated project."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import time


SOURCE = '''# 频率 -> (显示名, 备份 cron 时间, 同步 cron 时间)
SCHEDULES = {
    "daily": ("每天 02:00", "0 2 * * *", "30 2 * * *"),
    "weekly": ("每周日 02:00", "0 2 * * 0", "30 2 * * 0"),
    "biweekly": ("每两周 02:00（约）", "0 2 */14 * *", "30 2 */14 * *"),
    "monthly": ("每月 1 日 02:00", "0 2 1 * *", "30 2 1 * *"),
    "off": ("关闭自动备份", None, None),
}

def schedule_title(key):
    return SCHEDULES[key][0]
'''


async def capture(output: Path) -> dict:
    from code_agent.codeintel.lsp import LspManager
    manager = LspManager(config_path=output / 'empty-lsp.json', documentation_path=output / 'documentation.db')
    project = output / 'project'
    project.mkdir(exist_ok=True)
    file = project / 'ops-panel.py'
    file.write_text(SOURCE, encoding='utf-8')
    report = {'passed': False, 'modelRequests': 0, 'businessWrites': 0, 'receipts': {}}
    try:
        session = await manager.session_for({'id': 'isolated-python-hover', 'root_path': str(project)}, 'python')
        report['server'] = session.server_id
        await manager.open_document(session, file.as_uri(), SOURCE, lang_id='python')
        for name, position in [('declaration', {'line': 1, 'character': 3}), ('reference', {'line': 10, 'character': 15})]:
            deadline = time.monotonic() + 30
            while True:
                receipt = await session.client.request('textDocument/hover', {'textDocument': {'uri': file.as_uri()}, 'position': position}, timeout=20)
                if receipt:
                    report['receipts'][name] = {'position': position, 'result': receipt}
                    break
                if time.monotonic() >= deadline:
                    raise AssertionError(f'Missing {name} hover')
                await asyncio.sleep(.2)
        report['sourceUnchanged'] = file.read_text(encoding='utf-8') == SOURCE
        assert report['sourceUnchanged']
        report['passed'] = True
    finally:
        await manager.stop_all()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output, app_root = args.output.resolve(), args.app_root.resolve()
    output.mkdir(parents=True, exist_ok=True)
    for key in list(os.environ):
        if key.upper().startswith(('CODE_AGENT_', 'CH_AGENT_', 'OPENAI_', 'DEEPSEEK_', 'PYTHONPATH', 'NODE_', 'JAVA_', 'JDK_', 'GOROOT', 'GOPATH', 'RUST', 'CARGO', 'DOTNET_', 'SWIFT', 'SDKROOT', 'PHP')):
            del os.environ[key]
    task_home = output / 'user-data'
    task_roaming, task_local = task_home / 'AppData/Roaming', task_home / 'AppData/Local'
    task_roaming.mkdir(parents=True, exist_ok=True)
    task_local.mkdir(parents=True, exist_ok=True)
    os.environ.update(CODE_AGENT_HOME=str(task_home), USERPROFILE=str(task_home), APPDATA=str(task_roaming), LOCALAPPDATA=str(task_local), CODE_AGENT_PROVIDER='offline', PATH=os.pathsep.join((str(Path(os.environ['SystemRoot']) / 'System32'), os.environ['SystemRoot'])))
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(app_root))
    os.chdir(output)
    report = {'passed': False}
    try:
        report = asyncio.run(capture(output))
    except Exception:
        import traceback
        report['error'] = traceback.format_exc()
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True), flush=True)
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
