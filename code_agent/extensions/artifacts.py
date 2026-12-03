"""会话交付物的持久化与工具结果。"""

from __future__ import annotations

import contextlib
import errno
import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

from code_agent.config import tool_results_dir
from code_agent.tools.base import Tool, ToolContext, ToolError
from code_agent.tools.builtin.tools_builtin import _WorkspaceBound

#: 一次最多交付几份。多了会变成一堵墙，用户反而挑不出重点。
MAX_PRESENT_FILES = 4


def _safe_filename(name: str) -> str:
    """防路径穿越：只保留文件名部分，白名单字符。"""
    name = Path(name.replace("\\", "/")).name
    cleaned = re.sub(r"[^\w.\-\u4e00-\u9fff]", "_", name)
    if os.name == "nt":
        cleaned = cleaned.rstrip(".")
        if re.match(r"^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(\.|$)", cleaned, re.I):
            cleaned = "_" + cleaned
    return cleaned if cleaned not in {"", ".", ".."} else "artifact.txt"


class ArtifactDeliveryResult(str):
    """工具文本附带独立交付信息，仅供会话界面使用。"""

    def __new__(cls, summary: str, artifacts: tuple[dict[str, Any], ...]) -> ArtifactDeliveryResult:
        result = super().__new__(cls, summary)
        result.artifacts = artifacts
        return result


def _artifact_metadata(path: Path, requested_name: str, description: str = "") -> dict[str, Any]:
    metadata = {"filename": path.name, "size": path.stat().st_size, "description": description}
    display_name = _safe_filename(requested_name)
    if display_name != path.name:
        metadata["display_name"] = display_name
    return metadata


def _discard(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


def _publish_snapshot(source: Path, target: Path) -> None:
    """Publish a complete copy without replacing another process's delivery."""
    if os.name == "nt":
        source.rename(target)  # Windows rename refuses an existing destination.
        return
    try:
        os.link(source, target)
        return
    except OSError as exc:
        if exc.errno not in {errno.ENOTSUP, errno.ENOSYS, errno.EXDEV, errno.EPERM}:
            raise
    # For filesystems without hard links, reserve the name before replacing it.
    with target.open("xb"):
        pass
    try:
        source.replace(target)
    except BaseException:
        _discard(target)
        raise


class ArtifactsStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._publish_lock = Lock()

    def _session_dir(self, session_id: str) -> Path:
        d = self.root / _safe_filename(session_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save(self, session_id: str, filename: str, content: str) -> Path:
        return self._save_files(session_id, [(filename, content.encode("utf-8"), "")])[0]

    def stage(self, session_id: str, source: Path, *, description: str = "") -> Path:
        return self.stage_many(session_id, [(Path(source), description)])[0]

    def stage_many(self, session_id: str, files: list[tuple[Path, str]]) -> list[Path]:
        """原样复制每份文件；整批复制完成后再发布。"""
        return self._save_files(session_id, [(source.name, source, note) for source, note in files])

    def _save_files(
        self, session_id: str, files: list[tuple[str, bytes | Path, str]],
    ) -> list[Path]:
        target_dir = self._session_dir(session_id)
        with contextlib.ExitStack() as staging:
            pending = []
            for filename, content, description in files:
                # 临时文件留在交付根目录，下载和列表只读取会话子目录。
                temporary = tempfile.NamedTemporaryFile(dir=self.root, prefix=".delivery-", delete=False)
                temp_path = Path(temporary.name)
                staging.callback(_discard, temp_path)
                with temporary:
                    if isinstance(content, bytes):
                        temporary.write(content)
                    else:
                        with content.open("rb") as source:
                            shutil.copyfileobj(source, temporary, length=1024 * 1024)
                pending.append((temp_path, _safe_filename(filename), description))

            published = []
            with self._publish_lock, contextlib.ExitStack() as rollback:
                for temp_path, name, description in pending:
                    candidate = name
                    while True:
                        target = target_dir / candidate
                        note_path = target.with_name(target.name + ".desc.txt")
                        try:
                            if os.path.lexists(target) or (description and os.path.lexists(note_path)):
                                raise FileExistsError(target)
                            _publish_snapshot(temp_path, target)
                            break
                        except FileExistsError:
                            candidate = f"{uuid4().hex[:10]}-{name}"
                    rollback.callback(_discard, target)
                    published.append(target)
                    if description:
                        # 保留原有说明旁注，独占创建避免覆盖同名的旧交付文件。
                        with contextlib.suppress(OSError):
                            with note_path.open("x", encoding="utf-8") as note:
                                rollback.callback(_discard, note_path)
                                note.write(description)
                rollback.pop_all()
        return published

    def list(self, session_id: str) -> list[dict[str, Any]]:
        d = self._session_dir(session_id)
        out = []
        for f in sorted(d.iterdir()):
            if f.is_file():
                stat = f.stat()
                out.append(
                    {
                        "filename": f.name,
                        "size": stat.st_size,
                        "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                    }
                )
        return out


class DeliverFileTool(Tool):
    name = "deliver_file"
    description = (
        "Save a deliverable file (report, svg, data, etc.) for the user. "
        "Use when the user requests a downloadable text file. "
        "A successful result attaches it directly to the conversation."
    )
    description_zh = (
        "为用户产出一份可直接从会话下载的文本文件（报告、SVG、数据等）。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "filename": {"type": "string", "description": "File name (e.g. report.md, chart.svg)"},
            "content": {"type": "string", "description": "Full text content to deliver"},
            "description": {"type": "string", "description": "Optional one-line note for the file"},
        },
        "required": ["filename", "content"],
    }

    def __init__(self, store: ArtifactsStore):
        self._store = store

    async def execute(self, arguments: dict[str, Any], ctx: ToolContext) -> str:
        filename = (arguments.get("filename") or "").strip()
        content = arguments.get("content")
        description = str(arguments.get("description") or "").strip()[:300]
        if not filename:
            raise ToolError("filename 不能为空")
        if not isinstance(content, str) or not content:
            raise ToolError("content 不能为空")
        if len(content) > 10 * 1024 * 1024:
            raise ToolError("content 超过 10MB 上限")
        path = self._store.save(ctx.session_id, filename, content)
        return ArtifactDeliveryResult(
            f"[artifact] 已交付 {path.name}（{len(content)} 字符）-> {path}",
            (_artifact_metadata(path, filename, description),),
        )


class PresentTool(Tool):
    """把**已经存在**的文件声明成交付物（对齐 `dsh-tool-present`）。

    与 `deliver_file` 的分工——这就是这个工具存在的唯一理由：

        deliver_file(filename, content)   模型把内容当参数交进来：适合报告 / SVG / 小数据
        present(files=[{path}])           模型只给**磁盘上的路径**：适合脚本产物、
                                          二进制、大文件（xlsx / PDF / 图片 / 大 CSV）

    没有它的时候，模型要交付一个由 `bash` 跑出来的 xlsx 只剩两条路：把二进制 base64
    塞进工具参数（请求体会爆），或者干脆不交付（用户拿不到东西）。两条都不行。

    与 DSH 的一处**有意不同**：DSH 的 present 允许绝对路径指向工作区之外（/tmp、
    Downloads）；code-agent 这里沿用 `read_file` 的读取白名单（工作区 / 系统
    当前会话 tool_results / 技能目录）。因为 M6 把"工作区外不读"写成了**硬边界**，而交付工具
    不能变成绕开它的后门——否则模型可以把任何它读得到的文件摆到用户的下载列表里。
    沙箱里落进私有 /tmp 的产物，先让脚本写到工作区内再 present。
    """

    name = "present"
    description = (
        "Present one or more EXISTING files on disk as deliverables for the user "
        "(e.g. a spreadsheet or PDF produced by a script, an image, a large CSV). "
        "Pass file paths, not contents — this is the right tool when the file already exists "
        "and is too big/binary to put in a tool argument. "
        "A successful result attaches the files directly to the conversation. "
        "Only files inside the workspace (or this session's tool_results / the skills dir) can be "
        "presented; directories and symlinks are refused. "
        f"At most {MAX_PRESENT_FILES} files per call."
    )
    description_zh = (
        "把**已存在**的文件声明成交付物（脚本产出的 xlsx/PDF、图片、大 CSV 用这个）。"
        "传路径而不是内容——文件已经躺在磁盘上、又大又是二进制时就用它。"
        "成功后将文件附到会话，可直接下载。"
        "只允许工作区内（或本会话 tool_results / 技能目录）的文件。目录与符号链接会被拒。"
        f"一次最多 {MAX_PRESENT_FILES} 份。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "files": {
                "type": "array",
                "description": f"Files to present (1~{MAX_PRESENT_FILES}), most important first.",
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "File path (workspace-relative)"},
                        "description": {"type": "string", "description": "Optional one-line note shown with the deliverable"},
                    },
                    "required": ["path"],
                },
            }
        },
        "required": ["files"],
    }

    def __init__(self, store: ArtifactsStore):
        self._store = store

    async def execute(self, arguments: dict[str, Any], ctx: ToolContext) -> str:
        raw = arguments.get("files")
        if not isinstance(raw, list) or not raw:
            raise ToolError("files 必须是非空数组（每项 {path, description?}）")
        if len(raw) > MAX_PRESENT_FILES:
            raise ToolError(
                f"一次最多交付 {MAX_PRESENT_FILES} 份（收到 {len(raw)} 份）："
                "只挑最重要的那几份"
            )

        candidates: list[tuple[str, Path, str]] = []
        results_root = tool_results_dir().resolve()
        session_results = results_root / ctx.session_id
        for idx, entry in enumerate(raw, start=1):
            if isinstance(entry, str):
                entry = {"path": entry}
            if not isinstance(entry, dict):
                raise ToolError(f"第 {idx} 项必须是对象或字符串")
            raw_path = str(entry.get("path") or "").strip()
            if not raw_path:
                raise ToolError(f"第 {idx} 项缺 path")
            description = str(entry.get("description") or "").strip()[:300]

            # 符号链接检查必须走**解析前**的原始路径：`_WorkspaceBound.resolve_read`
            # 内部会 `resolve()`，链接信息在那一步就被抹掉了（解析后的路径是个普通文件，
            # `is_symlink()` 恒为假——写成解析后检查就是一段永远不执行的死分支）。
            # 为什么值得拦：一个叫 `report.pdf` 的链接完全可能指向 `.env`，
            # 交付它等于把用户没打算交出去的那份内容摆进下载列表。
            unsymlinked = Path(raw_path)
            if not unsymlinked.is_absolute():
                unsymlinked = Path(ctx.workspace) / unsymlinked
            try:
                is_link = unsymlinked.is_symlink()
            except OSError:
                is_link = False
            if is_link:
                raise ToolError(
                    f"第 {idx} 项是符号链接，拒绝交付: {raw_path}"
                    "（链接指向哪儿不取决于它的名字，交付等于把目标也交出去）"
                )

            source = _WorkspaceBound.resolve_read(ctx.workspace, raw_path)
            if source.is_relative_to(results_root) and not source.is_relative_to(session_results):
                raise ToolError(f"第 {idx} 项不属于当前会话的工具结果，拒绝交付")
            if not source.exists():
                raise ToolError(f"第 {idx} 项不存在: {raw_path}")
            if source.is_dir():
                raise ToolError(f"第 {idx} 项是目录，present 只能交付文件: {raw_path}")
            if not source.is_file():
                raise ToolError(f"第 {idx} 项不是普通文件，拒绝交付: {raw_path}")
            candidates.append((raw_path, source, description))

        targets = self._store.stage_many(
            ctx.session_id, [(source, description) for _, source, description in candidates],
        )
        lines = []
        artifacts = []
        for (raw_path, source, description), target in zip(candidates, targets, strict=True):
            artifact = _artifact_metadata(target, source.name, description)
            artifacts.append(artifact)
            note = f"：{description}" if description else ""
            lines.append(f"- {raw_path} -> {target.name}（{artifact['size']} 字节）{note}")

        head = f"[present] 已交付 {len(lines)} 份文件（用户可从会话直接下载）"
        return ArtifactDeliveryResult(head + "\n" + "\n".join(lines), tuple(artifacts))
