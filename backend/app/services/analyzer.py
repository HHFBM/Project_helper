from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


SKIP_DIRS = {".git", "node_modules", "dist", "build", ".venv", "venv", "__pycache__", ".next", ".idea", ".vscode"}
TEXT_SUFFIXES = {
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".vue",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".md",
    ".css",
    ".html",
    ".go",
    ".rs",
    ".java",
    ".php",
    ".rb",
}
TEXT_NAMES = {"README", "LICENSE", "Dockerfile", "Makefile"}


@dataclass
class ProjectProfile:
    name: str
    languages: list[str]
    frameworks: list[str]
    directory_tree: str
    important_files: list[str]
    snippets: list[dict[str, str]]


class SourceAnalyzer:
    def __init__(self, root: Path, max_files: int = 260, max_file_chars: int = 12000):
        self.root = Path(root)
        self.max_files = max_files
        self.max_file_chars = max_file_chars

    def profile(self) -> ProjectProfile:
        files = self._iter_source_files()
        snippets = self._collect_snippets(files)
        text_blob = "\n".join(item["content"] for item in snippets)[:200000].lower()
        return ProjectProfile(
            name=self.root.name,
            languages=self._detect_languages(files),
            frameworks=self._detect_frameworks(text_blob, files),
            directory_tree=self._directory_tree(files),
            important_files=[str(path.relative_to(self.root)) for path in self._important_files(files)],
            snippets=snippets,
        )

    def fallback_report(self, repo_url: str, profile: ProjectProfile) -> str:
        snippets = "\n".join(f"- `{item['path']}`：{item['content'][:180].strip().replace(chr(10), ' ')}" for item in profile.snippets[:12])
        return f"""# {profile.name} 源码学习报告

> 仓库：{repo_url}

## 1. 项目概述

这是一个自动生成的本地静态分析报告。系统已经克隆并扫描源码，识别出主要语言、框架、关键文件和目录结构。配置 DeepSeek API Key 后，报告会升级为更深入的 AI 解读。

## 2. 技术栈

- 语言：{", ".join(profile.languages) or "未识别"}
- 框架/工具：{", ".join(profile.frameworks) or "未识别"}

## 3. 目录结构

```text
{profile.directory_tree}
```

## 4. 核心模块

建议先关注这些入口或配置文件：

{chr(10).join(f"- `{item}`" for item in profile.important_files) or "- 暂未识别到典型入口文件"}

## 5. 代码线索

{snippets or "- 没有可展示的文本文件片段"}

## 6. 数据流理解方式

1. 先从入口文件开始，看应用如何启动。
2. 再读路由、命令、组件或服务层，确认外部输入从哪里进入。
3. 接着追踪核心函数调用和数据结构变化。
4. 最后阅读配置、测试和文档，补齐运行方式和边界条件。

## 7. 项目阅读流程图

```mermaid
flowchart TD
    A[输入 GitHub 仓库] --> B[克隆或更新项目]
    B --> C[扫描目录和依赖]
    C --> D[识别技术栈与核心文件]
    D --> E[生成通俗源码报告]
    E --> F[按阅读建议理解主链路]
    F --> G[进入源码问答继续追问]
```

## 8. 可能的设计模式

- 如果存在 `service`、`controller`、`router`、`model` 等目录，通常说明项目采用分层结构。
- 如果入口文件只做装配，把业务交给模块，说明项目边界相对清晰。
- 如果配置集中在 `package.json`、`pyproject.toml`、`.env` 等文件，优先读这些文件能快速理解运行依赖。

## 9. 阅读建议

先跑起来，再读入口；先看目录，再追调用；先读主链路，再读异常分支。遇到不懂的文件，可以在右侧问答区直接提问，Agent 会搜索和读取源码后回答。
"""

    def _iter_source_files(self) -> list[Path]:
        files: list[Path] = []
        for path in sorted(self.root.rglob("*")):
            if len(files) >= self.max_files:
                break
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if (
                path.is_file()
                and (path.suffix.lower() in TEXT_SUFFIXES or path.name in TEXT_NAMES)
                and path.stat().st_size <= self.max_file_chars * 2
            ):
                files.append(path)
        return files

    def _collect_snippets(self, files: list[Path]) -> list[dict[str, str]]:
        snippets: list[dict[str, str]] = []
        for path in files[:80]:
            try:
                content = path.read_text(encoding="utf-8", errors="replace")[: self.max_file_chars]
            except OSError:
                continue
            snippets.append({"path": str(path.relative_to(self.root)), "content": content})
        return snippets

    def _detect_languages(self, files: list[Path]) -> list[str]:
        mapping = {
            ".py": "Python",
            ".js": "JavaScript",
            ".ts": "TypeScript",
            ".tsx": "TypeScript",
            ".jsx": "JavaScript",
            ".vue": "Vue",
            ".go": "Go",
            ".rs": "Rust",
            ".java": "Java",
            ".php": "PHP",
            ".rb": "Ruby",
        }
        found = []
        for suffix, name in mapping.items():
            if any(path.suffix.lower() == suffix for path in files) and name not in found:
                found.append(name)
        return found

    def _detect_frameworks(self, text_blob: str, files: list[Path]) -> list[str]:
        checks = {
            "FastAPI": ["fastapi", "uvicorn"],
            "LangChain": ["langchain", "langgraph"],
            "Vue": ['"vue"', "@vitejs/plugin-vue", ".vue"],
            "React": ["react", "jsx", "tsx"],
            "Vite": ["vite"],
            "SQLite": ["sqlite", "sqlite3"],
            "Tailwind CSS": ["tailwind"],
            "Django": ["django"],
            "Flask": ["flask"],
        }
        found = []
        rels = " ".join(str(path.relative_to(self.root)).lower() for path in files)
        haystack = f"{text_blob}\n{rels}"
        for name, needles in checks.items():
            if any(needle.lower() in haystack for needle in needles):
                found.append(name)
        return found

    def _directory_tree(self, files: list[Path]) -> str:
        lines = [self.root.name]
        shown_dirs: set[Path] = set()
        for path in files[:120]:
            rel = path.relative_to(self.root)
            parent = Path()
            for part in rel.parts[:-1]:
                parent = parent / part
                if parent not in shown_dirs:
                    lines.append(f"{'  ' * len(parent.parts)}{part}/")
                    shown_dirs.add(parent)
            lines.append(f"{'  ' * len(rel.parts)}{rel.name}")
        return "\n".join(lines)

    def _important_files(self, files: list[Path]) -> list[Path]:
        priority_names = {
            "README.md",
            "README",
            "pyproject.toml",
            "requirements.txt",
            "package.json",
            "vite.config.js",
            "vite.config.ts",
            "main.py",
            "app.py",
            "server.py",
            "index.ts",
            "index.js",
            "App.vue",
        }
        important = [path for path in files if path.name in priority_names]
        return important[:20]


def profile_to_prompt(repo_url: str, profile: ProjectProfile) -> str:
    snippet_text = json.dumps(compact_snippets(profile.snippets), ensure_ascii=False)
    return f"""请用中文为开源项目生成一份傻子也能懂、但工程上准确的源码学习报告。

仓库：{repo_url}
项目名：{profile.name}
语言：{", ".join(profile.languages)}
框架：{", ".join(profile.frameworks)}
目录结构：
{profile.directory_tree}

重要文件：{", ".join(profile.important_files)}

源码片段 JSON：
{snippet_text}

报告必须包含这些一级或二级标题：
项目概述、技术栈、目录结构、核心模块、数据流、项目阅读流程图、设计模式、阅读建议。
必须包含一个 `mermaid` 代码块，用 flowchart TD 描述“从用户输入仓库到生成报告，再到源码问答”的流程。
请解释每个模块“做什么、为什么存在、初学者怎么读”，避免空泛套话。
"""


def compact_snippets(snippets: list[dict[str, str]], max_files: int = 25, per_file_chars: int = 1800, total_chars: int = 42000) -> list[dict[str, str]]:
    compacted: list[dict[str, str]] = []
    used = 0
    for item in snippets[:max_files]:
        path = item["path"]
        content = item["content"].strip()
        remaining = total_chars - used
        if remaining <= 0:
            break
        clipped = content[: min(per_file_chars, remaining)]
        used += len(clipped)
        if len(content) > len(clipped):
            clipped = f"{clipped}\n...<truncated>"
        compacted.append({"path": path, "content": clipped})
    return compacted
