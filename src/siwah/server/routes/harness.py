"""Harness skills, memory, and learning endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from ..dependencies import RouteDeps
from ..schema import (
    InitMemoryRequest,
    InitMemoryResponse,
    LearningGraphResponse,
    LearningLesson,
    LearningSkill,
    MemoryFileInfo,
    MemoryResponse,
    QuickNoteRequest,
    QuickNoteResponse,
    SkillContentResponse,
    SkillInfo,
    SkillListResponse,
)


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/v1/harness/skills",
        response_model=SkillListResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def harness_skills(cwd: str | None = Query(default=None)) -> SkillListResponse:
        daemon = deps.require_runtime()
        workspace = Path(cwd).expanduser() if cwd else None
        return SkillListResponse(
            skills=[
                SkillInfo(name=skill.name, description=skill.description)
                for skill in daemon.skills(workspace)
            ]
        )

    @router.get(
        "/v1/harness/skills/{name}",
        response_model=SkillContentResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def harness_skill(
        name: str, cwd: str | None = Query(default=None)
    ) -> SkillContentResponse:
        daemon = deps.require_runtime()
        workspace = Path(cwd).expanduser() if cwd else None
        try:
            skill = daemon.skill(name, workspace)
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(
                404, detail={"code": "skill_not_found", "message": str(exc)}
            ) from exc
        return SkillContentResponse(
            name=skill.name,
            description=skill.description,
            content=skill.content,
            path=str(skill.path),
        )

    @router.get(
        "/v1/harness/memory",
        response_model=MemoryResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def harness_memory(cwd: str | None = Query(default=None)) -> MemoryResponse:
        daemon = deps.require_runtime()
        try:
            snapshot = daemon.memory(cwd)
        except ValueError as exc:
            raise HTTPException(400, detail={"code": "cwd_not_found", "message": str(exc)}) from exc

        def file_info(item: Any) -> MemoryFileInfo:
            return MemoryFileInfo(path=str(item.path), content=item.content, exists=item.exists)

        return MemoryResponse(
            user=file_info(snapshot.user),
            project=file_info(snapshot.project),
            quick=file_info(snapshot.quick),
        )

    @router.get(
        "/v1/harness/learning",
        response_model=LearningGraphResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def harness_learning(cwd: str | None = Query(default=None)) -> LearningGraphResponse:
        daemon = deps.require_runtime()
        try:
            graph = daemon.learning(cwd)
        except ValueError as exc:
            raise HTTPException(400, detail={"code": "cwd_not_found", "message": str(exc)}) from exc
        return LearningGraphResponse(
            skills=[LearningSkill(**item) for item in graph["skills"]],
            lessons=[LearningLesson(**item) for item in graph["lessons"]],
        )

    @router.post(
        "/v1/harness/init",
        response_model=InitMemoryResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def harness_init(body: InitMemoryRequest) -> InitMemoryResponse:
        daemon = deps.require_runtime()
        try:
            path, created, content = daemon.init_memory(body.cwd)
        except ValueError as exc:
            raise HTTPException(400, detail={"code": "cwd_not_found", "message": str(exc)}) from exc
        return InitMemoryResponse(path=str(path), created=created, content=content)

    @router.post(
        "/v1/harness/note",
        response_model=QuickNoteResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def harness_note(body: QuickNoteRequest) -> QuickNoteResponse:
        daemon = deps.require_runtime()
        try:
            path, changed = daemon.write_quick_note(body.content)
        except ValueError as exc:
            raise HTTPException(400, detail={"code": "note_rejected", "message": str(exc)}) from exc
        return QuickNoteResponse(path=str(path), changed=changed)

    return router
