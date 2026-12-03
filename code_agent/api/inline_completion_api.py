"""Owned-project, bounded inline completion; no file writes or agent execution."""
from __future__ import annotations

import asyncio
import codecs
import json
import stat
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from code_agent.api.deps import CurrentUser, get_current_user
from code_agent.codeintel.inline_completion import InlineCompletionService
from code_agent.codeintel.paths import ProjectPathError, is_probably_binary, safe_child
from code_agent.codeintel.projects import is_secret_file


class InlineCompletionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(default="", strict=True, max_length=256)
    tree: str = Field(default="main", strict=True, pattern=r"^(?:main|task:[A-Za-z0-9_-]{1,96})$")
    path: str = Field(strict=True, min_length=1, max_length=4096)
    language: str = Field(default="", strict=True, max_length=80)
    prefix: str = Field(default="", strict=True, max_length=6000)
    suffix: str = Field(default="", strict=True, max_length=2000)
    line: int = Field(strict=True, ge=1)
    column: int = Field(strict=True, ge=1)
    document_version: int = Field(strict=True, ge=0)

    @field_validator("session_id", "path", "language")
    @classmethod
    def no_control(cls, value):
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("文件和模型上下文标识不能包含控制字符")
        return value


async def completion_body(request: Request) -> InlineCompletionBody:
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 48 * 1024:
            raise HTTPException(413, "补全上下文过大")
        raw.extend(chunk)
    try:
        return InlineCompletionBody.model_validate(json.loads(raw))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        detail = exc.errors(include_input=False, include_context=False) if isinstance(exc, ValidationError) else "补全请求无效"
        raise HTTPException(422, detail) from exc


def _file_gate(service, project, relative):
    root = service.root_of(project)
    target = safe_child(root, relative)
    if is_secret_file(target):
        return "secret_file", ""
    info = target.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ProjectPathError("补全仅支持项目内的普通文本文件")
    if info.st_size > 2 * 1024 * 1024 or not info.st_mode & 0o222 or getattr(info, "st_file_attributes", 0) & 1:
        return "readonly", ""
    with target.open("rb") as stream:
        head = stream.read(8192)
    if safe_child(root, relative) != target:
        raise ProjectPathError("文件路径已变化，请重新打开")
    if is_probably_binary(head):
        return "readonly", ""
    try:
        codecs.getincrementaldecoder("utf-8-sig")(errors="strict").decode(head, final=False)
    except UnicodeDecodeError:
        return "readonly", ""
    return "", target.relative_to(root.resolve()).as_posix()


def mount_inline_completion_api(app: FastAPI, *, service: Any, manager: Any,
                                completion: InlineCompletionService | None = None) -> InlineCompletionService:
    completion = completion or InlineCompletionService(getattr(manager, "model_directory", None))

    @app.post("/api/v1/code/projects/{project_id}/inline-completion")
    async def inline_completion(project_id: str, request: Request,
                                body: Annotated[InlineCompletionBody, Depends(completion_body)],
                                user: Annotated[CurrentUser, Depends(get_current_user)]) -> dict:
        try:
            project = service.get_owned(user.user_id, project_id)
            meta = manager.get_meta(body.session_id, user.user_id) if body.session_id else None
            if meta is not None and meta.get("project_id") != project_id:
                raise KeyError("会话不属于当前项目")
        except KeyError as exc:
            raise HTTPException(404, "项目或会话不存在或无权访问") from exc
        if meta is not None and meta.get("status") != "active":
            return completion.empty("session_unavailable")
        if body.tree != "main":
            return completion.empty("readonly")
        try:
            reason, path = await asyncio.to_thread(_file_gate, service, project, body.path)
        except FileNotFoundError as exc:
            raise HTTPException(404, "补全文件不存在") from exc
        except (ValueError, OSError) as exc:
            raise HTTPException(422, "补全文件不可用或路径超出项目范围") from exc
        if reason:
            return completion.empty(reason)
        return await completion.complete(user_id=user.user_id, project_id=project_id, path=path,
                                         language=body.language, prefix=body.prefix, suffix=body.suffix,
                                         meta=meta, disconnected=request.is_disconnected)

    return completion
