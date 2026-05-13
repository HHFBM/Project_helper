from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, HttpUrl

from app.core.config import Settings, get_settings
from app.services.progress import progress_hub
from app.services.project_service import ProjectService
from app.services.qa_agent import stream_answer_events
from app.services.storage import Storage


router = APIRouter(prefix="/api")


class AnalyzeRequest(BaseModel):
    repo_url: HttpUrl
    force: bool = False


class QuestionRequest(BaseModel):
    question: str


def get_storage(settings: Settings = Depends(get_settings)) -> Storage:
    return Storage(settings.db_path)


def get_project_service(storage: Storage = Depends(get_storage), settings: Settings = Depends(get_settings)) -> ProjectService:
    return ProjectService(storage, settings)


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/projects")
def list_projects(storage: Storage = Depends(get_storage)):
    return {"projects": storage.list_projects()}


@router.post("/analyze")
async def analyze(payload: AnalyzeRequest, service: ProjectService = Depends(get_project_service)):
    try:
        project_id = await service.start_analysis(str(payload.repo_url), payload.force)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"project_id": project_id}


@router.get("/projects/{project_id}")
def get_project(project_id: int, storage: Storage = Depends(get_storage)):
    project = storage.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")
    return project


@router.get("/projects/{project_id}/events")
async def project_events(project_id: int):
    return StreamingResponse(progress_hub.stream(project_id), media_type="text/event-stream")


@router.post("/projects/{project_id}/ask")
async def ask(project_id: int, payload: QuestionRequest, storage: Storage = Depends(get_storage), settings: Settings = Depends(get_settings)):
    project = storage.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    async def event_stream():
        async for item in stream_answer_events(project, payload.question, settings):
            event_name = item["event"]
            yield f"event: {event_name}\ndata: {json.dumps(item['data'], ensure_ascii=False)}\n\n"
        yield f"event: done\ndata: {json.dumps({'ok': True})}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")
