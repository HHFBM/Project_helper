import asyncio
from pathlib import Path

from app.services.analyzer import SourceAnalyzer, compact_snippets, profile_to_prompt
from app.core.config import Settings
from app.services.llm import deepseek_extra_body, has_llm, make_chat_model
from app.services.progress import progress_hub
from app.services.project_service import ProjectService, REPORT_SECTIONS
from app.services.qa_agent import local_answer, stream_answer_events
from app.services.repository import normalize_github_url
from app.services.storage import Storage


def test_normalize_github_url_accepts_common_forms():
    assert normalize_github_url("https://github.com/owner/repo") == ("owner", "repo", "https://github.com/owner/repo.git")
    assert normalize_github_url("https://github.com/owner/repo.git") == ("owner", "repo", "https://github.com/owner/repo.git")
    assert normalize_github_url("git@github.com:owner/repo.git") == ("owner", "repo", "https://github.com/owner/repo.git")


def test_source_analyzer_detects_stack_and_tree(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text("[project]\ndependencies=['fastapi','langchain']\n", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"dependencies":{"vue":"^3.0.0"}}', encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")

    profile = SourceAnalyzer(tmp_path).profile()

    assert "Python" in profile.languages
    assert "Vue" in profile.frameworks
    assert "FastAPI" in profile.frameworks
    assert "LangChain" in profile.frameworks
    assert "app/main.py" in profile.important_files
    assert "pyproject.toml" in profile.directory_tree


def test_source_analyzer_reads_common_extensionless_text_files(tmp_path: Path):
    (tmp_path / "README").write_text("hello", encoding="utf-8")

    profile = SourceAnalyzer(tmp_path).profile()

    assert "README" in profile.important_files
    assert any(item["path"] == "README" for item in profile.snippets)


def test_fallback_report_includes_mermaid_flowchart(tmp_path: Path):
    (tmp_path / "README.md").write_text("# Demo", encoding="utf-8")
    analyzer = SourceAnalyzer(tmp_path)
    profile = analyzer.profile()

    report = analyzer.fallback_report("https://github.com/owner/repo.git", profile)

    assert "## 7. 项目阅读流程图" in report
    assert "```mermaid" in report
    assert "flowchart TD" in report


def test_profile_prompt_compacts_large_source_snippets(tmp_path: Path):
    snippets = [{"path": f"file_{index}.py", "content": "x" * 10000} for index in range(20)]

    compacted = compact_snippets(snippets, max_files=20, per_file_chars=1000, total_chars=5000)

    assert len(compacted) == 5
    assert all(len(item["content"]) < 1200 for item in compacted)


def test_profile_prompt_stays_bounded_for_large_repos(tmp_path: Path):
    (tmp_path / "README.md").write_text("# Demo", encoding="utf-8")
    analyzer = SourceAnalyzer(tmp_path)
    profile = analyzer.profile()
    profile.snippets = [{"path": f"file_{index}.py", "content": "x" * 12000} for index in range(30)]

    prompt = profile_to_prompt("https://github.com/owner/repo.git", profile)

    assert len(prompt) < 70000


def test_storage_caches_project_report(tmp_path: Path):
    storage = Storage(tmp_path / "project-helper.db")
    project = storage.upsert_project(
        repo_url="https://github.com/owner/repo",
        owner="owner",
        name="repo",
        local_path="/tmp/repo",
        status="done",
    )
    storage.save_report(project.id, "# Report")

    cached = storage.get_project_by_repo("https://github.com/owner/repo")

    assert cached is not None
    assert cached.report_markdown == "# Report"
    assert cached.status == "done"


def test_storage_caches_module_summaries_and_report_sections(tmp_path: Path):
    storage = Storage(tmp_path / "project-helper.db")
    project = storage.upsert_project(
        repo_url="https://github.com/owner/repo",
        owner="owner",
        name="repo",
        local_path="/tmp/repo",
        status="done",
    )

    storage.save_module_summary(project.id, "backend/app", "FastAPI 服务层摘要")
    storage.save_report_section(project.id, "overview", "项目概述", "AI 章节", "ai", None)

    assert storage.list_module_summaries(project.id) == [{"module_path": "backend/app", "summary": "FastAPI 服务层摘要"}]
    assert storage.list_report_sections(project.id)[0]["content"] == "AI 章节"


def test_storage_clears_stale_report_when_analysis_restarts(tmp_path: Path):
    storage = Storage(tmp_path / "project-helper.db")
    project = storage.upsert_project(
        repo_url="https://github.com/owner/repo",
        owner="owner",
        name="repo",
        local_path="/tmp/repo",
        status="done",
    )
    storage.save_report(project.id, "# Old")
    storage.save_module_summary(project.id, "app", "Old summary")
    storage.save_report_section(project.id, "overview", "项目概述", "Old section", "ai", None)

    storage.upsert_project(
        repo_url="https://github.com/owner/repo",
        owner="owner",
        name="repo",
        local_path="/tmp/repo",
        status="running",
    )

    cached = storage.get_project_by_repo("https://github.com/owner/repo")
    assert cached is not None
    assert cached.report_markdown is None
    assert cached.status == "running"
    assert storage.list_module_summaries(project.id) == []
    assert storage.list_report_sections(project.id) == []


def test_local_answer_lists_files_for_file_questions(tmp_path: Path):
    (tmp_path / "README.md").write_text("# Demo", encoding="utf-8")

    answer = local_answer(tmp_path, "这个项目有哪些文件？")

    assert "`README.md`" in answer


def test_cached_analysis_publishes_done_event(tmp_path: Path):
    storage = Storage(tmp_path / "project-helper.db")
    project = storage.upsert_project(
        repo_url="https://github.com/owner/repo.git",
        owner="owner",
        name="repo",
        local_path=str(tmp_path),
        status="done",
    )
    storage.save_report(project.id, "# Cached")
    progress_hub._history.clear()
    settings = Settings(data_dir=tmp_path, db_path=tmp_path / "project-helper.db", repos_dir=tmp_path / "repos")
    service = ProjectService(storage, settings)

    project_id = asyncio.run(service.start_analysis("https://github.com/owner/repo", force=False))

    assert project_id == project.id
    assert progress_hub._history[project.id][-1]["event"] == "done"
    assert any(item["event"] == "trace" and item["data"]["phase"] == "cache" for item in progress_hub._history[project.id])


def test_empty_llm_key_disables_remote_model(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "project-helper.db",
        repos_dir=tmp_path / "repos",
        deepseek_api_key=" ",
    )

    assert not has_llm(settings)


def test_deepseek_thinking_is_disabled_for_langchain_compatibility(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "project-helper.db",
        repos_dir=tmp_path / "repos",
        deepseek_api_key="sk-test",
    )

    assert deepseek_extra_body(settings) == {"thinking": {"type": "disabled"}}
    assert make_chat_model(settings)._default_params["extra_body"] == {"thinking": {"type": "disabled"}}


def test_local_answer_does_not_claim_missing_key_when_agent_fallback(tmp_path: Path):
    (tmp_path / "README.md").write_text("# Demo", encoding="utf-8")

    answer = local_answer(tmp_path, "有哪些文件？", api_configured=True)

    assert "没有可用的 DeepSeek API Key" not in answer
    assert "AI Agent 暂不可用" in answer


def test_stream_answer_events_emits_trace_and_tool_events(tmp_path: Path):
    (tmp_path / "README.md").write_text("# Demo\n\nHello Project Helper", encoding="utf-8")
    project = Storage(tmp_path / "project-helper.db").upsert_project(
        repo_url="https://github.com/owner/repo.git",
        owner="owner",
        name="repo",
        local_path=str(tmp_path),
        status="done",
    )
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "project-helper.db",
        repos_dir=tmp_path / "repos",
        deepseek_api_key="",
    )

    async def collect():
        return [item async for item in stream_answer_events(project, "这个项目有哪些文件？", settings)]

    events = asyncio.run(collect())

    assert any(item["event"] == "trace" and item["data"]["phase"] == "question" for item in events)
    assert any(item["event"] == "tool_call" and item["data"]["tool"] == "list_files" for item in events)
    assert any(item["event"] == "tool_result" and item["data"]["tool"] == "list_files" for item in events)
    assert "".join(item["data"]["chunk"] for item in events if item["event"] == "chunk")


def test_section_report_uses_section_fallback_without_losing_successful_sections(tmp_path: Path):
    (tmp_path / "README.md").write_text("# Demo\n\nA FastAPI source helper.", encoding="utf-8")
    storage = Storage(tmp_path / "project-helper.db")
    project = storage.upsert_project(
        repo_url="https://github.com/owner/repo.git",
        owner="owner",
        name="repo",
        local_path=str(tmp_path),
        status="running",
    )
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "project-helper.db",
        repos_dir=tmp_path / "repos",
        deepseek_api_key="sk-test",
        report_section_timeout_seconds=0.01,
    )
    service = ProjectService(storage, settings)
    profile = SourceAnalyzer(tmp_path).profile()

    async def fake_invoke(prompt: str, timeout: float) -> str:
        if "核心模块" in prompt:
            raise TimeoutError("section timeout")
        return "AI 章节内容"

    service._invoke_report_model = fake_invoke  # type: ignore[method-assign]

    report = asyncio.run(service._generate_ai_report(project.id, "https://github.com/owner/repo.git", profile))
    sections = storage.list_report_sections(project.id)

    assert "AI 章节内容" in report
    assert "核心模块" in report
    assert "section timeout" not in report
    assert len(sections) == len(REPORT_SECTIONS)
    assert any(item["section_key"] == "core_modules" and item["source"] == "fallback" for item in sections)
