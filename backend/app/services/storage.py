from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from time import time


@dataclass
class ProjectRecord:
    id: int
    repo_url: str
    owner: str
    name: str
    local_path: str
    status: str
    report_markdown: str | None
    created_at: float
    updated_at: float


class Storage:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    repo_url TEXT NOT NULL UNIQUE,
                    owner TEXT NOT NULL,
                    name TEXT NOT NULL,
                    local_path TEXT NOT NULL,
                    status TEXT NOT NULL,
                    report_markdown TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS module_summaries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL,
                    module_path TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(project_id, module_path),
                    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS report_sections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL,
                    section_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source TEXT NOT NULL,
                    error TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(project_id, section_key),
                    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
                )
                """
            )

    def _row_to_project(self, row: sqlite3.Row | None) -> ProjectRecord | None:
        if row is None:
            return None
        return ProjectRecord(**dict(row))

    def upsert_project(self, repo_url: str, owner: str, name: str, local_path: str, status: str) -> ProjectRecord:
        now = time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO projects (repo_url, owner, name, local_path, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(repo_url) DO UPDATE SET
                    owner=excluded.owner,
                    name=excluded.name,
                    local_path=excluded.local_path,
                    status=excluded.status,
                    report_markdown=CASE
                        WHEN excluded.status = 'running' THEN NULL
                        ELSE projects.report_markdown
                    END,
                    updated_at=excluded.updated_at
                """,
                (repo_url, owner, name, local_path, status, now, now),
            )
            row = conn.execute("SELECT * FROM projects WHERE repo_url = ?", (repo_url,)).fetchone()
            if row and status == "running":
                conn.execute("DELETE FROM module_summaries WHERE project_id = ?", (row["id"],))
                conn.execute("DELETE FROM report_sections WHERE project_id = ?", (row["id"],))
        project = self._row_to_project(row)
        assert project is not None
        return project

    def get_project_by_repo(self, repo_url: str) -> ProjectRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE repo_url = ?", (repo_url,)).fetchone()
        return self._row_to_project(row)

    def get_project(self, project_id: int) -> ProjectRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return self._row_to_project(row)

    def list_projects(self) -> list[ProjectRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
        return [project for row in rows if (project := self._row_to_project(row))]

    def save_report(self, project_id: int, report_markdown: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET report_markdown = ?, status = ?, updated_at = ? WHERE id = ?",
                (report_markdown, "done", time(), project_id),
            )

    def save_module_summary(self, project_id: int, module_path: str, summary: str) -> None:
        now = time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO module_summaries (project_id, module_path, summary, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id, module_path) DO UPDATE SET
                    summary=excluded.summary,
                    updated_at=excluded.updated_at
                """,
                (project_id, module_path, summary, now, now),
            )

    def list_module_summaries(self, project_id: int) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT module_path, summary FROM module_summaries WHERE project_id = ? ORDER BY module_path",
                (project_id,),
            ).fetchall()
        return [{"module_path": row["module_path"], "summary": row["summary"]} for row in rows]

    def save_report_section(
        self,
        project_id: int,
        section_key: str,
        title: str,
        content: str,
        source: str,
        error: str | None,
    ) -> None:
        now = time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO report_sections (project_id, section_key, title, content, source, error, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, section_key) DO UPDATE SET
                    title=excluded.title,
                    content=excluded.content,
                    source=excluded.source,
                    error=excluded.error,
                    updated_at=excluded.updated_at
                """,
                (project_id, section_key, title, content, source, error, now, now),
            )

    def list_report_sections(self, project_id: int) -> list[dict[str, str | None]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT section_key, title, content, source, error
                FROM report_sections
                WHERE project_id = ?
                ORDER BY id
                """,
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_failed(self, project_id: int, message: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET status = ?, report_markdown = ?, updated_at = ? WHERE id = ?",
                ("failed", f"分析失败：{message}", time(), project_id),
            )
