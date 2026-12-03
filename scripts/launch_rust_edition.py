"""Launch the existing workbench with its Rust harness in a separate local profile."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 8775
HOST = "127.0.0.1"


def rust_engine() -> Path:
    crate = ROOT / "rust-agent"
    binary = crate / "target" / "release" / "plotline-engine.exe"
    if not binary.is_file():
        cargo = shutil.which("cargo")
        if not cargo:
            raise RuntimeError("未找到 Rust 可执行文件。首次从源码构建需要 Cargo 和 Rust 工具链。")
        print("正在构建 Rust 引擎……", flush=True)
        subprocess.run(
            [cargo, "build", "--locked", "--release", "--target-dir", str(crate / "target")],
            cwd=crate, check=True,
        )
    result = subprocess.run(
        [str(binary), "--check"], capture_output=True, timeout=10, check=True,
        env={k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR"}},
    )
    info = json.loads(result.stdout)
    if (info.get("package"), info.get("mode"), info.get("protocol")) != ("plotline-engine", "rust-native", 1):
        raise RuntimeError("Rust 引擎协议与本版本不符，请重新构建。")
    print(f"Rust 引擎 {info.get('version', '')} 自检通过。", flush=True)
    return binary


def stop_on_enter(server, control_fd: int) -> None:
    try:
        while char := os.read(control_fd, 1):
            if char in (b"\r", b"\n"):
                server.should_exit = True
                return
    except (OSError, ValueError):
        pass
    finally:
        os.close(control_fd)


def run(port: int, open_browser: bool) -> None:
    # A distinct profile for each port also isolates concurrent comparison or test instances.
    profile_name = ".code-agent-rust" if port == DEFAULT_PORT else f".code-agent-rust-{port}"
    profile = (Path.home() / profile_name).resolve()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind((HOST, port))
        except OSError as exc:
            raise RuntimeError(f"端口 {port} 无法使用。若 Rust 版已打开，请使用原来的窗口。详细信息：{exc}") from exc
        dist = ROOT / "web" / "dist"
        if not (dist / "index.html").is_file():
            raise RuntimeError("缺少已构建的工作台 web/dist/index.html。请先完成原版工作台的前端构建。")

        # config imports normally migrate a legacy profile. This instance has its own home.
        engine = rust_engine()
        os.environ["CODE_AGENT_SKIP_MIGRATION"] = "1"
        sys.path.insert(0, str(ROOT))
        from code_agent.config import load_env_file, migrate_legacy_env

        os.chdir(ROOT)
        load_env_file()
        migrate_legacy_env()
        original = Path(os.environ.get("CODE_AGENT_HOME") or Path.home() / ".code-agent")
        if profile == original.expanduser().resolve():
            raise RuntimeError("Rust 版的数据目录与当前原版配置重合，请先选择不同的原版数据目录。")
        os.environ.update(
            CODE_AGENT_RUST_HARNESS=str(engine),
            CODE_AGENT_HOME=str(profile),
            CODE_AGENT_WEB_DIST=str(dist),
        )
        import uvicorn

        from code_agent.api.app import create_app

        url = f"http://{HOST}:{port}/"
        # Git Bash and other tool processes may inspect inherited stdin at startup.
        # Keep launcher input private so a waiting read cannot stall a tool call.
        control_fd = os.dup(sys.stdin.fileno())
        with open(os.devnull, "rb") as devnull:
            os.dup2(devnull.fileno(), sys.stdin.fileno())

        class WorkbenchServer(uvicorn.Server):
            async def startup(self, sockets=None) -> None:
                await super().startup(sockets)
                if not self.started:
                    return
                print(f"Plotline Rust 已启动：{url}\n数据目录：{profile}\n按回车可停止此实例。", flush=True)
                threading.Thread(target=stop_on_enter, args=(self, control_fd), daemon=True).start()
                if open_browser:
                    await asyncio.to_thread(webbrowser.open, url)

        server = WorkbenchServer(uvicorn.Config(create_app(), host=HOST, port=port))
        server.run(sockets=[listener])
        if not server.started:
            raise RuntimeError("工作台启动失败。请查看上方错误。")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be in 1..65535")
    try:
        run(args.port, not args.no_browser)
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Plotline Rust 启动失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
