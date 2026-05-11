import asyncio
from pathlib import Path

from app.services.analyzer import SourceAnalyzer
from app.core.config import Settings
from app.services.llm import has_llm
from app.services.progress import progress_hub
from app.services.project_service import ProjectService
from app.services.qa_agent import local_answer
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


def test_empty_llm_key_disables_remote_model(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "project-helper.db",
        repos_dir=tmp_path / "repos",
        deepseek_api_key=" ",
    )

    assert not has_llm(settings)
