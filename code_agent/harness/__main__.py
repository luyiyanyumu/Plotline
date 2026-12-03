"""Verify the shipped source build before marking an installation ready."""

import asyncio
import sys

from .runtime import prepare_runtime


def main():
    if sys.argv[1:] != ["--prepare"]:
        raise SystemExit("usage: python -m code_agent.harness --prepare")
    command = asyncio.run(prepare_runtime())
    label = "Rust" if len(command) == 1 else "DeepSeek Harness"
    print(f"[code-agent] {label} 本地内核已校验，无需下载运行依赖。")


if __name__ == "__main__":
    main()
