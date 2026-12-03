"""Check a per-user Rust setup upgrade with registry, shortcuts and agent data privately rooted."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import ZipFile

from desktop_exe_smoke import run as run_desktop


REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "desktop/installer"
CSC = Path(os.environ.get("WINDIR", "C:/Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
PRIOR_VERSION = "0.0.0-smoke"


def compile_exe(output, files, extra=()):
    references = ("System", "System.Core", "System.Drawing", "System.Windows.Forms", "System.Web.Extensions",
                  "System.IO.Compression", "System.IO.Compression.FileSystem")
    subprocess.run([CSC, "/nologo", "/platform:x64", "/utf8output", f"/win32manifest:{SRC / 'app.manifest'}",
                    *(f"/reference:{name}.dll" for name in references), f"/out:{output}", *extra,
                    *(SRC / name for name in files)], check=True, timeout=90)
    return output


def predecessor(tmp):
    # Real setup code with a tiny synthetic previous release. Only the complete
    # production release is launched. The predecessor's runtimes are marker files.
    manifest = dict(schemaVersion=1, version=PRIOR_VERSION, node="runtimes/node/node.exe",
                    python="runtimes/python/python.exe", webview2="runtimes/webview2",
                    rustHarness="rust-agent/plotline-engine.exe")
    archive = tmp / "previous.zip"
    with ZipFile(archive, "w") as package:
        package.writestr("desktop-runtime.json", json.dumps(manifest))
        for name in (manifest["node"], manifest["python"], manifest["rustHarness"], manifest["webview2"] + "/msedgewebview2.exe",
                     "previous-file.txt", "Plotline Rust.exe", "Plotline Rust Uninstall.exe"):
            package.writestr(name, b"synthetic previous version")
    return compile_exe(tmp / "previous-setup.exe", ["Program.cs", "Uninstall.cs", "PayloadSource.cs"],
                       ["/define:PLOTLINE_RUST_INSTALLER", "/main:CodeAgent.Installer.SetupProgram",
                        f"/resource:{archive},CodeAgent.Payload.zip"])


def verify(setup, scratch, profile):
    previous = predecessor(scratch)
    shim = compile_exe(scratch / "verify.exe", ["RustSetupVerification.cs"])
    target, home = scratch / "installed app", scratch / "agent data"
    home.mkdir()
    marker = home / "user-content.txt"
    marker.write_text("preserved", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CODE_AGENT_", "CH_AGENT_"))}
    env.update(CODE_AGENT_RUST_HOME=str(home), CODE_AGENT_RUST_CACHE=str(scratch / "payload cache"))

    def phase(action, binary, version):
        print(f"Starting {action}: {version}", flush=True)
        subprocess.run([shim, action, binary, scratch, version], env=env, cwd=scratch, check=True, timeout=1500)
        assert marker.read_text(encoding="utf-8") == "preserved"

    phase("install", previous, PRIOR_VERSION)
    obsolete = target / "previous-file.txt"
    assert obsolete.is_file()
    obsolete.unlink()
    phase("repair", previous, PRIOR_VERSION)
    assert obsolete.read_bytes() == b"synthetic previous version"
    if setup is None:
        return

    with ZipFile(setup) as package:
        version = json.loads(package.read("desktop-runtime.json"))["version"]
    phase("upgrade", setup, version)
    manifest = json.loads((target / "installation-manifest.json").read_text(encoding="utf-8-sig"))
    assert manifest["appId"] == "PlotlineRust" and manifest["version"] == version and len(manifest["files"]) > 1000
    assert not obsolete.exists() and (target / "rust-agent/plotline-engine.exe").is_file()
    run_desktop(target / "Plotline Rust.exe", scratch, profile, installed=True)
    print("PASS: installed WebView2, 28 language servers and offline Rust tool turn", flush=True)

    unrelated = target / "unowned-user-file.txt"
    unrelated.write_text("leave in place", encoding="utf-8")
    # The real UninstallProgram executes its removal phase in an outside helper.
    # Copy it the same way but invoke that phase through the private-registry shim.
    outside_helper = Path(shutil.copy2(target / "Plotline Rust Uninstall.exe", scratch / "helper.exe"))
    phase("uninstall", outside_helper, version)
    assert unrelated.read_text(encoding="utf-8") == "leave in place"
    assert not (target / "Plotline Rust.exe").exists() and not (target / "installation-manifest.json").exists()
    assert (home / "code_agent.db").is_file()
    print("PASS: upgrade found its registered location; uninstall retained real agent data and user file", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--setup", type=Path, help="Full built Rust setup EXE for a production upgrade test")
    mode.add_argument("--fixture-only", action="store_true", help="Only exercise isolated first install and repair of the small predecessor")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="pr-setup-") as directory, tempfile.TemporaryDirectory(
        prefix="pr-profile-", ignore_cleanup_errors=True,
    ) as fake_profile:
        verify(args.setup.resolve(strict=True) if args.setup else None, Path(directory), Path(fake_profile))
