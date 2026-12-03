"""Validated branch operations for the IDE. Never rewrites or force-deletes history."""

from __future__ import annotations

import asyncio
import os
import re
import weakref
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from .vcs import run_git


class GitBranchError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


_locks: weakref.WeakValueDictionary[tuple[int, str], asyncio.Lock] = weakref.WeakValueDictionary()


@asynccontextmanager
async def git_write_lock(root: Path):
    # Git worktrees share branch refs. Serialize IDE writes across all of them.
    code, common = await run_git(root, ["rev-parse", "--git-common-dir"])
    directory = (root / common).resolve() if code == 0 else root.resolve()
    key = (id(asyncio.get_running_loop()), os.path.normcase(str(directory)))
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        yield


def worktree_operation(directory: Path) -> str:
    """Read operation markers from this worktree's Git directory, not the common refs directory."""
    operation = ""
    if (directory / "MERGE_HEAD").exists():
        operation = "merge"
    elif (directory / "rebase-merge").exists() or (directory / "rebase-apply").exists():
        operation = "rebase"
    elif (directory / "CHERRY_PICK_HEAD").exists():
        operation = "cherry-pick"
    elif (directory / "REVERT_HEAD").exists():
        operation = "revert"
    return operation


async def branch_state(root: Path) -> dict:
    # These are independent local reads. Mutation callers still hold git_write_lock
    # and recheck expected HEAD/current branch before performing any write.
    (code, git_dir), (branch_code, branch), (head_code, head), (conflict_code, conflicts) = await asyncio.gather(
        run_git(root, ["rev-parse", "--absolute-git-dir"]),
        run_git(root, ["symbolic-ref", "--quiet", "--short", "HEAD"]),
        run_git(root, ["rev-parse", "--verify", "HEAD"]),
        run_git(root, ["diff", "--name-only", "--diff-filter=U", "-z"]),
    )
    if code != 0:
        raise GitBranchError("当前项目不是可用的 Git 仓库")
    operation = worktree_operation(Path(git_dir))
    if conflict_code != 0:
        raise GitBranchError("无法读取冲突状态，请刷新仓库后重试", 409)
    return {
        "current": branch if branch_code == 0 else "HEAD",
        "head": head if head_code == 0 else "",
        "detached": branch_code != 0,
        "operation": operation,
        "merge_in_progress": operation == "merge",
        "conflicts": [path for path in conflicts.split("\0") if path],
    }


async def branch_catalog(root: Path) -> dict:
    state, (code, output), (_, remote_output), (merged_code, merged_output) = await asyncio.gather(
        branch_state(root),
        run_git(root, [
            "for-each-ref", "--sort=refname",
            "--format=%(refname)%00%(objectname)%00%(subject)%00%(upstream:short)%00%(HEAD)%00%(worktreepath)%00%(symref)",
            "refs/heads", "refs/remotes",
        ]),
        run_git(root, ["remote"]),
        run_git(root, ["for-each-ref", "--merged=HEAD", "--format=%(refname)", "refs/heads"]),
    )
    if code != 0:
        raise GitBranchError(f"读取分支失败：{redact_git_output(output)[:400]}")
    remotes = sorted(remote_output.splitlines(), key=len, reverse=True)
    merged = set(merged_output.splitlines()) if state["head"] and merged_code == 0 else set()
    branches, remote_branches = [], []
    for line in output.splitlines():
        fields = line.split("\0")
        if len(fields) != 7:
            continue
        reference, head, subject, upstream, current, worktree, symbolic = fields
        if symbolic:
            continue
        if reference.startswith("refs/heads/"):
            branches.append({
                "name": reference[len("refs/heads/"):], "ref": reference,
                "head": head, "subject": subject, "upstream": upstream,
                "current": current == "*", "worktree": worktree, "merged": reference in merged,
            })
        elif reference.startswith("refs/remotes/"):
            name = reference[len("refs/remotes/"):]
            remote = next((value for value in remotes if name.startswith(value + "/")), name.split("/", 1)[0])
            remote_branches.append({
                "name": name, "ref": reference, "head": head, "subject": subject,
                "remote": remote, "branch": name[len(remote) + 1:],
            })
    return {"branches": branches, "remote_branches": remote_branches, **state}


def text_value(body: dict, field: str, *, default: str = "") -> str:
    value = body.get(field, default)
    if not isinstance(value, str) or len(value) > 512 or value != value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise GitBranchError(f"{field} 必须是有效文本，不能含控制字符或首尾空格")
    return value


async def validate_name(root: Path, value: str) -> str:
    if not value or value.startswith(("-", "/")) or value in {"HEAD", "@"}:
        raise GitBranchError("分支名称无效，请使用例如 feature/stock-dashboard 的名称")
    code, _ = await run_git(root, ["check-ref-format", "refs/heads/" + value])
    if code != 0:
        raise GitBranchError("分支名称无效，不能包含空格、连续点、控制字符或 Git 特殊引用符号")
    return value


def verify_expected(body: dict, state: dict) -> None:
    if "expected_branch" in body and text_value(body, "expected_branch") != state["current"]:
        raise GitBranchError("当前分支已变化，请刷新后重新操作", 409)
    if "expected_head" in body:
        expected = text_value(body, "expected_head")
        if expected and not re.fullmatch(r"[0-9a-fA-F]{7,64}", expected):
            raise GitBranchError("提交快照无效，请刷新后重新操作", 409)
        actual = state["head"]
        if (not expected and actual) or (expected and (not actual or not actual.startswith(expected.lower()))):
            raise GitBranchError("当前提交已变化，请刷新后重新操作", 409)


def require_idle(state: dict) -> None:
    if state["operation"] or state["conflicts"]:
        raise GitBranchError("仓库有尚未完成的合并或其他 Git 操作，请先解决冲突并完成操作，或取消当前合并", 409)


async def require_clean(root: Path) -> None:
    code, output = await run_git(root, ["status", "--porcelain", "--untracked-files=all"])
    if code != 0:
        raise GitBranchError("无法确认工作区状态，请刷新后重试", 409)
    if output:
        raise GitBranchError("工作区有未提交改动（包括新文件），请先提交或暂存后再操作", 409)


def resolve_ref(catalog: dict, name: str, *, allow_head: bool = False, remote: bool | None = None) -> dict:
    if name == "HEAD" and allow_head:
        if not catalog["head"]:
            raise GitBranchError("仓库尚无提交，请先创建首次提交")
        return {"name": "HEAD", "ref": catalog["head"], "head": catalog["head"]}
    rows = (catalog["remote_branches"] if remote else catalog["branches"]) if remote is not None else catalog["branches"] + catalog["remote_branches"]
    exact = [row for row in rows if row["ref"] == name]
    matches = exact or [row for row in rows if row["name"] == name]
    if len(matches) != 1:
        raise GitBranchError("目标分支不存在或名称不唯一，请刷新分支列表后重新选择")
    return matches[0]


def require_free_worktree(root: Path, row: dict, *, allow_current: bool = False) -> None:
    path = row.get("worktree")
    if path and (not allow_current or Path(path).resolve() != root.resolve()):
        raise GitBranchError("该分支已在其他工作树中使用，请先到对应工作树完成操作", 409)


async def checkout_branch(root: Path, body: dict) -> tuple[int, str, str]:
    catalog = await branch_catalog(root)
    verify_expected(body, catalog)
    require_idle(catalog)
    await require_clean(root)
    remote = body.get("remote", False)
    if not isinstance(remote, bool):
        raise GitBranchError("remote 必须为布尔值")
    branch = text_value(body, "branch")
    row = resolve_ref(catalog, branch, remote=remote)
    if remote:
        name = await validate_name(root, row["branch"])
        if any(item["name"] == name for item in catalog["branches"]):
            raise GitBranchError(f"本地分支 {name} 已存在，请选择该本地分支，或使用其他名称创建分支", 409)
        args = ["switch", "--create", name, "--track", row["ref"]]
    else:
        require_free_worktree(root, row, allow_current=True)
        name = row["name"]
        args = ["switch", "--no-guess", "--", name]
    code, output = await run_git(root, args, timeout=60)
    return code, output, f"已切换到 {name}"


async def branch_operation(root: Path, body: dict) -> tuple[int, str, str]:
    catalog = await branch_catalog(root)
    verify_expected(body, catalog)
    action = text_value(body, "action")
    name = text_value(body, "name")
    if action == "abort-merge":
        if not catalog["merge_in_progress"]:
            raise GitBranchError("当前没有可以取消的合并", 409)
        code, output = await run_git(root, ["merge", "--abort"], timeout=60)
        return code, output, "已取消合并，恢复到合并前状态"
    if action == "resolve":
        if not catalog["merge_in_progress"]:
            raise GitBranchError("当前没有需要解决的合并冲突", 409)
        files = body.get("files")
        if not isinstance(files, list) or not files or not all(isinstance(path, str) and path in catalog["conflicts"] for path in files):
            raise GitBranchError("请选择当前仍有冲突的文件，不能暂存其他路径")
        files = list(dict.fromkeys(files))
        check_code, check = await run_git(root, ["--literal-pathspecs", "diff", "--check", "--", *files], extra_env={"LC_ALL": "C", "LANG": "C"})
        if "leftover conflict marker" in check.lower():
            raise GitBranchError("文件仍有冲突标记，请先完成编辑并保存，再标记为已解决", 409)
        if check_code not in {0, 2} or "fatal:" in check.lower():
            raise GitBranchError("无法核查文件的冲突标记，请刷新后重试", 409)
        code, output = await run_git(root, ["--literal-pathspecs", "add", "-A", "--", *files], timeout=60)
        return code, output, "所选冲突文件已标记为已解决，请提交以完成合并"
    require_idle(catalog)
    if action == "create":
        name = await validate_name(root, name)
        switch = body.get("switch", True)
        if not isinstance(switch, bool):
            raise GitBranchError("switch 必须为布尔值")
        if any(row["name"] == name for row in catalog["branches"]):
            raise GitBranchError("同名本地分支已存在，请换一个名称", 409)
        start = resolve_ref(catalog, text_value(body, "start_point", default="HEAD") or "HEAD", allow_head=True)
        if switch:
            await require_clean(root)
            args = ["switch", "--no-track", "--create", name, start["ref"]]
        else:
            args = ["branch", "--no-track", "--", name, start["ref"]]
        message = f"已创建{'并切换到' if switch else '分支'} {name}"
    elif action == "rename":
        row = resolve_ref(catalog, name, remote=False)
        require_free_worktree(root, row, allow_current=True)
        new_name = await validate_name(root, text_value(body, "new_name"))
        if any(item["name"] == new_name for item in catalog["branches"]):
            raise GitBranchError("同名本地分支已存在，请换一个名称", 409)
        args = ["branch", "--move", "--", row["name"], new_name]
        message = f"已将 {row['name']} 重命名为 {new_name}"
    elif action == "delete":
        row = resolve_ref(catalog, name, remote=False)
        if row["current"]:
            raise GitBranchError("不能删除当前分支，请先切换到其他分支", 409)
        require_free_worktree(root, row)
        if not row["merged"]:
            raise GitBranchError("该分支仍有未合并到当前分支的提交，请先合并后再删除", 409)
        args = ["branch", "--delete", "--", row["name"]]
        message = f"已删除本地分支 {row['name']}"
    elif action == "merge":
        if catalog["detached"] or not catalog["head"]:
            raise GitBranchError("请先切换到一个已有提交的本地分支，再执行合并", 409)
        await require_clean(root)
        row = resolve_ref(catalog, name)
        if row.get("current"):
            raise GitBranchError("目标就是当前分支，无需合并")
        args = ["merge", "--no-edit", "--", row["ref"]]
        # Respect configured author identity; only use the application's existing
        # fallback for installations without a Git identity.
        identity_code, _ = await run_git(root, ["var", "GIT_COMMITTER_IDENT"])
        if identity_code != 0:
            args = ["-c", "user.name=Code-agent", "-c", "user.email=code-agent@local", *args]
        message = f"已将 {row['name']} 合并到 {catalog['current']}"
    else:
        raise GitBranchError("不支持的分支操作")
    code, output = await run_git(root, args, timeout=120, extra_env={"GIT_MERGE_AUTOEDIT": "no", "GIT_EDITOR": "true"})
    return code, output, message


def git_failure(action: str, output: str, state: dict) -> tuple[str, str]:
    lower = output.lower()
    if state.get("conflicts"):
        return "merge_conflict", "合并出现冲突，请检查列出的文件。可以解决冲突后提交，或取消本次合并。"
    if action == "push" and any(value in lower for value in ("fetch first", "non-fast-forward", "remote contains work", "tip of your current branch is behind")):
        return "remote_ahead", "远程分支有本地尚未整合的提交。请先获取远程更新，在分支管理中合并对应远程分支，再推送。"
    if action == "pull" and any(value in lower for value in ("fast-forward", "divergent", "diverged")):
        return "branch_diverged", "本地与远程分支已分叉，无法直接拉取。请在分支管理中合并远程分支后再推送。"
    if "authentication failed" in lower or "could not read username" in lower or "permission denied" in lower:
        return "git_authentication", "Git 连接认证失败，请检查远程仓库的访问权限和本机 Git 凭据。"
    return "git_failed", "Git 操作未成功，请展开原始输出检查原因，处理后重试。"


def redact_git_output(value: str) -> str:
    """Keep diagnostic text useful without echoing URL-embedded credentials."""
    value = re.sub(r"(?i)(https?://)[^/\s@]+@", r"\1[凭据已隐藏]@", value)
    return re.sub(r"(?i)([?&](?:access_token|token|api_key|password|auth|key)=)[^&\s'\"]+", r"\1[已隐藏]", value)
