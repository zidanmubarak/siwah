"""Task runtime inspection, output, and cancellation endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from ...core.tasks import (
    TaskCancelUnconfirmedError,
    TaskError,
    TaskNotCancellableError,
    TaskNotFound,
    TaskRecord,
    TaskStateError,
)
from ..dependencies import RouteDeps
from ..schema import TaskListResponse, TaskOutputResponse, TaskView


def _task_view(task: TaskRecord) -> TaskView:
    return TaskView.model_validate(task.model_dump())


def _task_not_found(task_id: str) -> HTTPException:
    return HTTPException(404, detail={"code": "task_not_found", "message": task_id})


def build_router(deps: RouteDeps) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/v1/sessions/{session_id}/tasks",
        response_model=TaskListResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def list_tasks(
        session_id: str,
        include_terminal: bool = Query(True),
        limit: int = Query(100, ge=1, le=200),
    ) -> TaskListResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        tasks = daemon.list_tasks(session_id, include_terminal=include_terminal, limit=limit)
        return TaskListResponse(tasks=[_task_view(task) for task in tasks])

    @router.get(
        "/v1/sessions/{session_id}/tasks/{task_id}",
        response_model=TaskView,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def get_task(session_id: str, task_id: str) -> TaskView:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        task = daemon.get_task(session_id, task_id)
        if task is None:
            raise _task_not_found(task_id)
        return _task_view(task)

    @router.get(
        "/v1/sessions/{session_id}/tasks/{task_id}/output",
        response_model=TaskOutputResponse,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def task_output(
        session_id: str,
        task_id: str,
        offset: int = Query(0, ge=0),
        limit: int = Query(200_000, ge=1, le=1_000_000),
    ) -> TaskOutputResponse:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            result = daemon.task_output(session_id, task_id, offset=offset, limit=limit)
        except TaskNotFound as exc:
            raise _task_not_found(task_id) from exc
        except TaskError as exc:
            raise HTTPException(400, detail={"code": "task_error", "message": str(exc)}) from exc
        return TaskOutputResponse.model_validate(result)

    @router.post(
        "/v1/sessions/{session_id}/tasks/{task_id}/cancel",
        response_model=TaskView,
        dependencies=[deps.auth],
        tags=["siwah"],
    )
    async def cancel_task(session_id: str, task_id: str) -> TaskView:
        daemon = deps.require_runtime()
        if daemon.get_session(session_id) is None:
            raise HTTPException(404, detail={"code": "session_not_found", "message": session_id})
        try:
            task = await daemon.cancel_task(session_id, task_id)
        except TaskNotFound as exc:
            raise _task_not_found(task_id) from exc
        except TaskNotCancellableError as exc:
            raise HTTPException(
                409, detail={"code": "task_not_cancellable", "message": str(exc)}
            ) from exc
        except TaskCancelUnconfirmedError as exc:
            raise HTTPException(
                409,
                detail={
                    "code": "task_cancel_unconfirmed",
                    "message": str(exc),
                    "retryable": True,
                },
            ) from exc
        except TaskStateError as exc:
            raise HTTPException(
                409, detail={"code": "task_state_error", "message": str(exc)}
            ) from exc
        except TaskError as exc:
            raise HTTPException(400, detail={"code": "task_error", "message": str(exc)}) from exc
        return _task_view(task)

    return router
