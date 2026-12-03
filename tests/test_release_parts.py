import http.server
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest


TOOL = Path(__file__).resolve().parents[1] / "scripts/build-release-parts.py"
HELPER = "Restore-Plotline-Installers.cmd"


def build(*args, check=True):
    return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, check=check)


@pytest.fixture()
def release(tmp_path):
    assets = tmp_path / "assets"
    originals = []
    for product in ("Plotline", "Plotline-Rust"):
        installer = tmp_path / f"{product}-Setup-0.10.8-win-x64.exe"
        installer.write_bytes(os.urandom(17055))
        build("split", installer, "--out", assets, "--part-bytes", 7000)
        originals.append(installer)
    build("finalize", "--version", "0.10.8", "--out", assets)
    return assets, originals


def test_finalize_rejects_damaged_release(release):
    assets, originals = release
    (assets / (originals[0].name + ".part01")).write_bytes(b"corrupt")
    result = build("finalize", "--version", "0.10.8", "--out", assets, check=False)
    assert result.returncode and b"Part verification failed" in result.stderr


@pytest.mark.skipif(os.name != "nt", reason="Exercises the Windows double-click helper")
def test_offline_online_and_corrupt_parts(tmp_path, release):
    assets, (standard, rust) = release
    folder = tmp_path / "user folder & [brackets] ! 下载"
    folder.mkdir()

    def restore(choice):
        return subprocess.run(
            ["cmd.exe", "/d", "/c", HELPER], cwd=folder, input=f"{choice}\r\n\r\n".encode(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=45,
        )

    shutil.copy2(assets / HELPER, folder / HELPER)
    for part in assets.glob(standard.name + ".part*"):
        shutil.copy2(part, folder / part.name)
    result = restore(1)
    assert result.returncode == 0 and b"Downloading" not in result.stdout, result.stdout
    assert (folder / standard.name).read_bytes() == standard.read_bytes()
    (folder / (standard.name + ".part02")).unlink()
    result = restore(1)
    assert result.returncode == 0 and b"Joining" not in result.stdout, result.stdout

    downloads = []

    class Mirror(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            name = self.path.rsplit("/", 1)[-1]
            downloads.append(name)
            data = (assets / name).read_bytes()
            if name.endswith(".part01") and downloads.count(name) == 1:
                data = b"broken download"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data)

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Mirror) as mirror:
        threading.Thread(target=mirror.serve_forever, daemon=True).start()
        try:
            text = (assets / HELPER).read_text("ascii").replace(
                "https://github.com/luyiyanyumu/Plotline/releases/download/v", f"http://127.0.0.1:{mirror.server_port}/v")
            (folder / HELPER).write_text(text, encoding="ascii", newline="\r\n")
            (folder / rust.name).write_bytes(b"previous invalid installer")
            (folder / (rust.name + ".part01")).write_bytes(b"invalid part")
            shutil.copy2(assets / (rust.name + ".part02"), folder / (rust.name + ".part02"))
            result = restore(2)
            assert result.returncode == 0, result.stdout
            assert (folder / rust.name).read_bytes() == rust.read_bytes()
            assert next(folder.glob(rust.name + ".invalid-*")).read_bytes() == b"previous invalid installer"
            assert downloads == [rust.name + ending for ending in (".part01", ".part01", ".part03")]

            (folder / rust.name).unlink()
            missing = rust.name + ".part03"
            (folder / missing).unlink()
            (assets / missing).write_bytes(b"persistently broken")
            result = restore(2)
            assert result.returncode != 0 and b"Restore failed:" in result.stdout
            assert not (folder / rust.name).exists()
            assert not list(folder.glob("*.tmp")) and not list(folder.glob("*.restore.lock"))
        finally:
            mirror.shutdown()
