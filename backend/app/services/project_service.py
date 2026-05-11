from __future__ import annotations

import asyncio

from langchain_core.messages import HumanMessage

from app.core.config import Settings
from app.services.analyzer import SourceAnalyzer, profile_to_prompt
from app.services.llm import has_llm, make_chat_model
from app.services.progress import progress_hub
from app.services.repository import clone_or_update_repo, normalize_github_url
from app.services.storage import Storage


ANALYSIS_TASKS: dict[str, asyncio.Task[None]] = {}


class ProjectService:
    def __init__(self, storage: Storage, settings: Settings):
        self.storage = storage
        self.settings = settings

    async def start_analysis(self, repo_url: str, force: bool = False) -> int:
        owner, name, clone_url = normalize_github_url(repo_url)
        cached = self.storage.get_project_by_repo(clone_url)
        if cached and cached.status == "done" and cached.report_markdown and not force:
            await progress_hub.publish(cached.id, "done", {"project_id": cached.id, "report": cached.report_markdown})
            return cached.id
        project = self.storage.upsert_project(clone_url, owner, name, "", "running")
        existing_task = ANALYSIS_TASKS.get(clone_url)
        if existing_task and not existing_task.done():
            return project.id

        task = asyncio.create_task(self._analyze(project.id, clone_url, owner, name))
        ANALYSIS_TASKS[clone_url] = task
        task.add_done_callback(lambda _task: ANALYSIS_TASKS.pop(clone_url, None))
        return project.id

    async def _analyze(self, project_id: int, clone_url: str, owner: str, name: str) -> None:
        try:
            await progress_hub.publish(project_id, "progress", {"step": "clone", "message": "正在克隆或更新仓库"})
            local_path = await asyncio.to_thread(clone_or_update_repo, clone_url, self.settings.repos_dir)
            self.storage.upsert_project(clone_url, owner, name, str(local_path), "running")

            await progress_hub.publish(project_id, "progress", {"step": "scan", "message": "正在扫描目录、语言和依赖"})
            analyzer = SourceAnalyzer(local_path, self.settings.max_scan_files, self.settings.max_file_chars)
            profile = await asyncio.to_thread(analyzer.profile)

            await progress_hub.publish(project_id, "progress", {"step": "report", "message": "正在生成通俗源码报告"})
            if has_llm(self.settings):
                try:
                    model = make_chat_model(self.settings)
                    response = await asyncio.wait_for(
                        model.ainvoke([HumanMessage(content=profile_to_prompt(clone_url, profile))]),
                        timeout=self.settings.llm_timeout_seconds,
                    )
                    report = str(response.content)
                except Exception as exc:
                    await progress_hub.publish(
                        project_id,
                        "progress",
                        {"step": "fallback", "message": f"AI 生成暂不可用，已切换本地分析：{exc}"},
                    )
                    report = analyzer.fallback_report(clone_url, profile)
            else:
                report = analyzer.fallback_report(clone_url, profile)

            self.storage.save_report(project_id, report)
            await progress_hub.publish(project_id, "done", {"project_id": project_id, "report": report})
        except Exception as exc:
            self.storage.mark_failed(project_id, str(exc))
            await progress_hub.publish(project_id, "error", {"message": str(exc)})
