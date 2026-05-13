from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import HumanMessage

from app.core.config import Settings
from app.services.analyzer import ProjectProfile, SourceAnalyzer
from app.services.llm import has_llm, make_chat_model
from app.services.progress import progress_hub
from app.services.repository import clone_or_update_repo, normalize_github_url
from app.services.storage import Storage


ANALYSIS_TASKS: dict[str, asyncio.Task[None]] = {}


@dataclass(frozen=True)
class ReportSection:
    key: str
    title: str
    instruction: str


REPORT_SECTIONS = [
    ReportSection("overview", "项目概述", "解释这个项目解决什么问题、核心价值是什么，面向初学者但保持工程准确。"),
    ReportSection("tech_stack", "技术栈", "根据语言、框架、依赖和配置文件解释技术栈，以及每种技术在项目里的作用。"),
    ReportSection("directory", "目录结构", "解释目录和关键文件如何组织，给出适合初学者的阅读顺序。"),
    ReportSection("core_modules", "核心模块", "按模块解释核心代码做什么、为什么存在、初学者应该怎么读。"),
    ReportSection("data_flow", "数据流", "描述外部输入如何进入项目、经过哪些模块、最终产生什么输出。"),
    ReportSection("flowchart", "项目阅读流程图", "生成一个 mermaid flowchart TD，描述从输入仓库到生成报告再到源码问答的流程。"),
    ReportSection("patterns", "设计模式", "识别可能的架构分层、模块边界、适配器、服务层、配置模式等，不确定时说明依据。"),
    ReportSection("reading", "阅读建议", "给出可执行的源码阅读路线，按先运行、再入口、再主链路、再边界情况组织。"),
]


class ProjectService:
    def __init__(self, storage: Storage, settings: Settings):
        self.storage = storage
        self.settings = settings

    async def start_analysis(self, repo_url: str, force: bool = False) -> int:
        owner, name, clone_url = normalize_github_url(repo_url)
        cached = self.storage.get_project_by_repo(clone_url)
        if cached and cached.status == "done" and cached.report_markdown and not force:
            await self._publish_trace(
                cached.id,
                "cache",
                "命中缓存报告",
                "该仓库之前已经分析完成，本次直接复用缓存结果。",
                {"repo_url": clone_url},
            )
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
            await self._publish_trace(project_id, "clone", "准备源码仓库", f"目标仓库：{clone_url}")
            local_path = await asyncio.to_thread(clone_or_update_repo, clone_url, self.settings.repos_dir)
            self.storage.upsert_project(clone_url, owner, name, str(local_path), "running")
            await self._publish_trace(
                project_id,
                "clone",
                "仓库已就绪",
                f"本地路径：{local_path}",
                {"local_path": str(local_path)},
            )

            await progress_hub.publish(project_id, "progress", {"step": "scan", "message": "正在扫描目录、语言和依赖"})
            await self._publish_trace(
                project_id,
                "scan",
                "扫描源码结构",
                f"最多扫描 {self.settings.max_scan_files} 个文件，每个文件读取 {self.settings.max_file_chars} 字符。",
            )
            analyzer = SourceAnalyzer(local_path, self.settings.max_scan_files, self.settings.max_file_chars)
            profile = await asyncio.to_thread(analyzer.profile)
            await self._publish_trace(
                project_id,
                "scan",
                "源码画像完成",
                f"识别 {len(profile.languages)} 种语言、{len(profile.frameworks)} 个框架、{len(profile.important_files)} 个关键文件。",
                {
                    "languages": profile.languages,
                    "frameworks": profile.frameworks,
                    "important_files": profile.important_files[:12],
                    "snippets": len(profile.snippets),
                },
            )

            await progress_hub.publish(project_id, "progress", {"step": "report", "message": "正在生成通俗源码报告"})
            if has_llm(self.settings):
                try:
                    report = await self._generate_ai_report(project_id, clone_url, profile)
                except Exception as exc:
                    await self._publish_trace(
                        project_id,
                        "fallback",
                        "AI 报告生成失败",
                        f"{type(exc).__name__}: {exc}",
                    )
                    await progress_hub.publish(
                        project_id,
                        "progress",
                        {"step": "fallback", "message": f"AI 生成暂不可用，已切换本地分析：{type(exc).__name__}: {exc}"},
                    )
                    report = analyzer.fallback_report(clone_url, profile)
            else:
                await self._publish_trace(project_id, "fallback", "未配置远程模型", "使用本地规则生成可读报告。")
                report = analyzer.fallback_report(clone_url, profile)

            self.storage.save_report(project_id, report)
            await self._publish_trace(
                project_id,
                "cache_write",
                "报告已写入缓存",
                f"生成报告约 {len(report)} 字符，后续同仓库可直接复用。",
            )
            await progress_hub.publish(project_id, "done", {"project_id": project_id, "report": report})
        except Exception as exc:
            self.storage.mark_failed(project_id, str(exc))
            await self._publish_trace(project_id, "error", "分析任务失败", str(exc))
            await progress_hub.publish(project_id, "error", {"message": str(exc)})

    async def _generate_ai_report(self, project_id: int, clone_url: str, profile) -> str:
        module_summaries = self._build_module_summaries(project_id, profile)
        base_context = self._base_report_context(clone_url, profile, module_summaries)
        await self._publish_trace(
            project_id,
            "prompt",
            "进入大仓库分段报告模式",
            f"源码片段 {len(profile.snippets)} 个，模块摘要 {len(module_summaries)} 个，单节上下文约 {len(base_context)} 字符。",
            {"snippet_count": len(profile.snippets), "module_count": len(module_summaries), "base_context_chars": len(base_context)},
        )

        await self._publish_trace(
            project_id,
            "section",
            "并发生成报告章节",
            f"共 {len(REPORT_SECTIONS)} 个章节，并发度 {self.settings.report_section_concurrency}。",
        )
        semaphore = asyncio.Semaphore(max(1, self.settings.report_section_concurrency))

        async def generate(section: ReportSection) -> tuple[ReportSection, str, str, str | None]:
            async with semaphore:
                content, source, error = await self._generate_report_section(project_id, section, base_context, profile)
                return section, content, source, error

        section_results = await asyncio.gather(*(generate(section) for section in REPORT_SECTIONS))

        sections: list[str] = [f"# {profile.name} 源码学习报告\n\n> 仓库：{clone_url}"]
        result_map = {section.key: (section, content, source, error) for section, content, source, error in section_results}
        for section in REPORT_SECTIONS:
            _, content, source, error = result_map[section.key]
            self.storage.save_report_section(project_id, section.key, section.title, content, source, error)
            sections.append(content)
        await self._publish_trace(project_id, "ai", "分段报告合并完成", f"已合并 {len(REPORT_SECTIONS)} 个章节。")
        return "\n\n".join(sections)

    async def _generate_report_section(
        self,
        project_id: int,
        section: ReportSection,
        base_context: str,
        profile: ProjectProfile,
    ) -> tuple[str, str, str | None]:
        prompt = self._section_prompt(section, base_context)
        for attempt in range(2):
            try:
                await self._publish_trace(
                    project_id,
                    "section",
                    f"生成章节：{section.title}（第 {attempt + 1}/2 次）",
                    f"单节 Prompt 约 {len(prompt)} 字符，超时 {self.settings.report_section_timeout_seconds} 秒。",
                    {"section": section.key, "prompt_chars": len(prompt)},
                )
                content = await self._invoke_report_model(prompt, self.settings.report_section_timeout_seconds)
                content = self._normalize_section_content(section, content)
                await self._publish_trace(project_id, "section", f"章节完成：{section.title}", "已收到 DeepSeek 返回内容。")
                return content, "ai", None
            except Exception as exc:
                await self._publish_trace(
                    project_id,
                    "retry",
                    f"章节生成失败：{section.title}（第 {attempt + 1}/2 次）",
                    f"{type(exc).__name__}: {exc}",
                    {"section": section.key},
                )
                if attempt == 0:
                    await asyncio.sleep(1.0)
        fallback = self._fallback_section(section, profile)
        await self._publish_trace(project_id, "section_fallback", f"章节降级：{section.title}", "该章节使用本地分析补齐，报告其它章节继续保留 AI 结果。")
        return fallback, "fallback", "section generation failed"

    async def _invoke_report_model(self, prompt: str, timeout: float) -> str:
        response = await asyncio.wait_for(
            make_chat_model(self.settings).ainvoke([HumanMessage(content=prompt)]),
            timeout=timeout,
        )
        return str(response.content)

    def _build_module_summaries(self, project_id: int, profile: ProjectProfile) -> list[dict[str, str]]:
        groups: dict[str, list[dict[str, str]]] = {}
        for snippet in profile.snippets:
            module_path = snippet["path"].split("/", 1)[0] if "/" in snippet["path"] else "."
            groups.setdefault(module_path, []).append(snippet)

        summaries: list[dict[str, str]] = []
        for module_path, snippets in sorted(groups.items())[:14]:
            files = [item["path"] for item in snippets[:6]]
            preview = " ".join(item["content"].strip().replace("\n", " ")[:220] for item in snippets[:4])
            summary = f"模块 `{module_path}` 包含 {len(snippets)} 个已扫描文本文件。代表文件：{', '.join(files)}。代码线索：{preview[:900]}"
            self.storage.save_module_summary(project_id, module_path, summary)
            summaries.append({"module_path": module_path, "summary": summary})
        return summaries

    def _base_report_context(self, clone_url: str, profile: ProjectProfile, module_summaries: list[dict[str, str]]) -> str:
        key_snippets = []
        important = set(profile.important_files[: self.settings.max_context_files])
        for item in profile.snippets:
            if item["path"] in important or len(key_snippets) < self.settings.max_context_files:
                content = item["content"].strip()[:1200]
                key_snippets.append(f"### {item['path']}\n```text\n{content}\n```")
            if len(key_snippets) >= self.settings.max_context_files:
                break

        module_text = "\n".join(f"- {item['module_path']}: {item['summary']}" for item in module_summaries)
        context = f"""仓库：{clone_url}
项目名：{profile.name}
语言：{", ".join(profile.languages) or "未识别"}
框架/工具：{", ".join(profile.frameworks) or "未识别"}

目录结构：
```text
{profile.directory_tree}
```

重要文件：
{chr(10).join(f"- {item}" for item in profile.important_files) or "- 暂未识别"}

模块摘要：
{module_text or "- 暂无模块摘要"}

关键源码片段：
{chr(10).join(key_snippets)}
"""
        return context[: self.settings.max_prompt_chars]

    def _section_prompt(self, section: ReportSection, base_context: str) -> str:
        return f"""你是 project-helper 的源码学习报告生成器。请只基于给定上下文生成报告中的一个章节。

章节标题：{section.title}
章节要求：{section.instruction}

输出要求：
- 只输出这个章节，使用 Markdown。
- 章节必须以 `## {section.title}` 开头。
- 用中文，解释给初学者听，但不要编造上下文中没有的事实。
- 如果是 Mermaid 章节，必须包含一个 ```mermaid 代码块，使用 flowchart TD。
- 内容控制在 500-1200 中文字，避免过长导致响应慢。

上下文：
{base_context}
"""

    def _normalize_section_content(self, section: ReportSection, content: str) -> str:
        stripped = content.strip()
        if stripped.startswith(f"## {section.title}"):
            return stripped
        return f"## {section.title}\n\n{stripped}"

    def _fallback_section(self, section: ReportSection, profile: ProjectProfile) -> str:
        if section.key == "overview":
            return f"## {section.title}\n\n这是一个自动生成的本地分析章节。项目 `{profile.name}` 已完成源码扫描，系统识别了主要语言、框架、目录结构和关键文件。"
        if section.key == "tech_stack":
            return f"## {section.title}\n\n- 语言：{', '.join(profile.languages) or '未识别'}\n- 框架/工具：{', '.join(profile.frameworks) or '未识别'}"
        if section.key == "directory":
            return f"## {section.title}\n\n```text\n{profile.directory_tree}\n```"
        if section.key == "core_modules":
            files = "\n".join(f"- `{item}`" for item in profile.important_files) or "- 暂未识别到典型入口文件"
            return f"## {section.title}\n\n建议优先关注这些文件：\n\n{files}"
        if section.key == "data_flow":
            return "## 数据流\n\n1. 从入口文件或命令开始。\n2. 追踪路由、服务层或组件调用。\n3. 查看数据结构如何被读取、转换和输出。\n4. 结合测试和配置补齐边界情况。"
        if section.key == "flowchart":
            return """## 项目阅读流程图

```mermaid
flowchart TD
    A[输入 GitHub 仓库] --> B[克隆或更新项目]
    B --> C[扫描目录和依赖]
    C --> D[生成模块摘要]
    D --> E[分段生成源码报告]
    E --> F[缓存报告章节]
    F --> G[进入源码问答继续追问]
```
"""
        if section.key == "patterns":
            return "## 设计模式\n\n从目录和文件命名看，可以优先判断项目是否存在入口层、路由层、服务层、模型层和配置层。具体模式需要结合核心文件继续阅读确认。"
        return "## 阅读建议\n\n先跑起来，再读 README 和配置；随后找入口文件，沿主调用链阅读核心模块；最后阅读测试、异常分支和部署配置。"

    async def _publish_trace(
        self,
        project_id: int,
        phase: str,
        title: str,
        detail: str = "",
        meta: dict[str, Any] | None = None,
    ) -> None:
        await progress_hub.publish(
            project_id,
            "trace",
            {"kind": "analysis", "phase": phase, "title": title, "detail": detail, "meta": meta or {}},
        )
