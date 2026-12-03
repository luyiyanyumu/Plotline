"""Explicit, read-only checks of a project's origin; never returns helper credentials."""

from __future__ import annotations

import asyncio
import platform
import re
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from .git_branches import redact_git_output
from .vcs import run_git


CHECK_TIMEOUT = 20.0
INTERACTIVE_TIMEOUT = 120.0


def _connection_environment(interactive: bool = False) -> dict[str, str]:
    # Terminal fallback is disabled even in explicit GUI mode. Empty ASKPASS
    # overrides prevent inherited editor helpers from opening unrelated prompts.
    return {
        "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS": "",
        "SSH_ASKPASS_REQUIRE": "never",
        "GCM_INTERACTIVE": "1" if interactive else "0",
        "GCM_GUI_PROMPT": "1" if interactive else "0",
        "GIT_ALLOW_PROTOCOL": "http:https:ssh",
        "GIT_TRACE": "0", "GIT_TRACE_SETUP": "0", "GIT_TRACE_PACKET": "0",
        "GIT_TRACE_CURL": "0", "GIT_TRACE_CURL_NO_DATA": "1",
        "GIT_TRACE2": "0", "GIT_TRACE2_EVENT": "0", "GIT_TRACE2_PERF": "0",
        "GIT_CURL_VERBOSE": "0", "GCM_TRACE": "0", "GCM_TRACE_SECRETS": "0",
        "GCM_TRACE_MSAUTH": "0", "GCM_DEBUG": "0",
    }


def _remote_protocol(remote: str) -> str:
    if not remote or remote.startswith("-") or any(ord(char) < 32 for char in remote):
        return ""
    if "://" in remote:
        try:
            parsed = urlsplit(remote)
            if parsed.scheme.lower() in {"http", "https", "ssh"} and parsed.hostname:
                return parsed.scheme.lower()
        except ValueError:
            pass
        return ""
    # SCP-style SSH URLs, excluding drive letters and remote-helper syntax.
    if re.fullmatch(r"(?:[^@\s/:]+@)?(?:\[[0-9a-fA-F:]+\]|[^\s/:\\]+):[^:\\].*", remote):
        if not re.match(r"^[A-Za-z]:", remote):
            return "ssh"
    return ""


def _display_remote(remote: str) -> str:
    # Authentication may be embedded in URL userinfo/query/fragment. The UI only
    # needs the repository location, never those components (including for SSH).
    if "://" in remote:
        parsed = urlsplit(remote)
        return f"{parsed.scheme}://{parsed.netloc.rsplit('@', 1)[-1]}{parsed.path}"
    return redact_git_output(remote.split("@", 1)[-1])


async def _interactive_helper(root: Path, remote: str, protocol: str) -> str:
    if platform.system() != "Windows" or protocol not in {"http", "https"}:
        return ""
    parsed = urlsplit(remote)
    if parsed.password or parsed.query or parsed.fragment:
        # Do not place embedded secrets into the config lookup's process argv.
        return ""
    env = _connection_environment()
    code, configured = await run_git(root, ["config", "--get-urlmatch", "credential.helper", remote],
                                     timeout=5, extra_env=env)
    if code != 0:
        return ""
    helpers: list[str] = []
    for value in configured.splitlines():
        if not value.strip():
            helpers.clear()
        else:
            helpers.append(value.strip())
    # Do not execute custom shell helper snippets or assume legacy/unknown helpers
    # honour the no-terminal fallback contract. No configuration is modified.
    if len(helpers) != 1 or helpers[0] not in {"manager", "manager-core"}:
        return ""
    code, version = await run_git(root, [f"credential-{helpers[0]}", "--version"], timeout=5, extra_env=env)
    return helpers[0] if code == 0 and re.search(r"(?:^|\s)(?:[2-9]|[1-9][0-9]+)\.\d+\.\d+", version) else ""


def _failure(output: str, *, timed_out: bool = False) -> tuple[str, str]:
    lower = output.lower()
    if timed_out:
        return "git_connection_timeout", "远端读取检查超时；可以稍后重试，或在项目终端检查连接。"
    if any(value in lower for value in ("authentication failed", "failed to authenticate", "could not read username",
                                       "could not read password", "terminal prompts disabled", "cannot prompt", "permission denied")):
        return "git_authentication", "远端读取认证未通过；可尝试系统认证，或在项目终端检查账号及访问权限。"
    if any(value in lower for value in ("could not resolve", "failed to connect", "connection refused", "unable to connect")):
        return "git_connection_unavailable", "无法连接到当前远端，请检查网络或服务器状态。"
    if "certificate" in lower or "ssl" in lower:
        return "git_connection_tls", "远端证书校验失败，请检查服务器证书和本机 Git 配置。"
    return "git_connection_failed", "当前远端读取检查未通过，请在项目终端检查连接和访问权限。"


async def check_git_connection(root: Path, *, interactive: bool = False) -> dict:
    result = {"ok": False, "action": "connection", "message": "", "error_code": "",
              "output": "", "remote": "", "interactive_supported": False}
    try:
        code, remote = await run_git(root, ["remote", "get-url", "origin"], timeout=5,
                                     extra_env=_connection_environment())
        if code != 0 or not remote:
            result.update(error_code="git_remote_missing", message="当前项目没有可读取的 origin 远端。")
            return result
        protocol = _remote_protocol(remote)
        if not protocol:
            result.update(error_code="git_connection_protocol", message="此检查仅支持 HTTP、HTTPS 或 SSH 远端。")
            return result
        result["remote"] = _display_remote(remote)
        helper = await _interactive_helper(root, remote, protocol)
        result["interactive_supported"] = bool(helper)
        if interactive and not result["interactive_supported"]:
            result.update(error_code="git_interactive_unsupported",
                          message="当前环境不支持受控的 Git 系统认证窗口，请在项目终端完成认证后重新检查。")
            return result
        timeout = INTERACTIVE_TIMEOUT if interactive else CHECK_TIMEOUT
        started = monotonic()
        # Always use the configured origin, never an arbitrary URL supplied by the
        # browser. Protocol allowlisting also covers Git's insteadOf rewrites.
        # get-urlmatch may report only the last helper in a chain. Only this
        # explicit GUI command resets that chain to the verified GCM binary;
        # these -c values are process-local and never update Git configuration.
        overrides = ["-c", "credential.helper=", "-c", f"credential.helper={helper}"] if interactive else []
        code, output = await run_git(root, [*overrides, "ls-remote", "--", "origin", "HEAD"], timeout=timeout,
                                     extra_env=_connection_environment(interactive))
        if code == 0:
            result.update(ok=True, message="当前远端读取正常；这不代表已验证推送权限。")
            # Do not forward arbitrary helper stdout/stderr: helpers may print
            # secrets even when Git/GCM tracing is disabled.
            result["output"] = "\n".join(line for line in output.splitlines()
                                         if re.fullmatch(r"[0-9a-fA-F]{40,64}\s+HEAD", line))
        else:
            error_code, message = _failure(output, timed_out=monotonic() - started >= timeout)
            result.update(error_code=error_code, message=message,
                          output=f"Git 远端读取检查未通过（退出码 {code}）；原始输出可能包含认证信息，因此未返回。")
    except (OSError, asyncio.TimeoutError):
        result.update(error_code="git_connection_unavailable", message="无法完成 Git 远端读取检查，请确认本机 Git 可用后重试。")
    return result
