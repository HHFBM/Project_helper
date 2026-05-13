from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "project-helper"
    data_dir: Path = Path("data")
    db_path: Path = Path("data/project-helper.db")
    repos_dir: Path = Path("data/repos")
    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-v4-pro"
    deepseek_thinking: str = "disabled"
    llm_timeout_seconds: float = 45
    report_section_timeout_seconds: float = 45
    report_section_concurrency: int = 4
    max_scan_files: int = 260
    max_file_chars: int = 12000
    max_prompt_chars: int = 18000
    max_context_files: int = 8
    max_output_tokens: int = 4096
    large_repo_file_threshold: int = 120

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.repos_dir.mkdir(parents=True, exist_ok=True)
    return settings
