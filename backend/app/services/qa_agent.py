from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import AsyncIterator

from langchain.tools import tool
from langchain_core.messages import HumanMessage

from app.core.config import Settings
from app.services.llm import has_llm, make_chat_model
from app.services.storage import ProjectRecord


def _safe_path(root: Path, relative_path: str) -> Path:
    target = (root / relative_path).resolve()
    if root.resolve() not in target.parents and target != root.resolve():
        raise ValueError("路径越界")
    return target


def make_tools(root: Path):
    @tool
    def read_file(path: str) -> str:
        """Read a source file by relative path."""
        target = _safe_path(root, path)
        if not target.is_file():
            return f"文件不存在：{path}"
        return target.read_text(encoding="utf-8", errors="replace")[:20000]

    @tool
    def search_code(query: str) -> str:
        """Search code files using a case-insensitive substring or regex."""
        pattern = re.compile(query, re.IGNORECASE)
        matches: list[str] = []
        for file_path in root.rglob("*"):
            if len(matches) >= 80:
                break
            if not file_path.is_file() or ".git" in file_path.parts or file_path.stat().st_size > 200000:
                continue
            try:
                for number, line in enumerate(file_path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if pattern.search(line):
                        rel = file_path.relative_to(root)
                        matches.append(f"{rel}:{number}: {line.strip()[:220]}")
                        break
            except OSError:
                continue
        return "\n".join(matches) or "没有搜索到匹配代码"

    @tool
    def list_files(glob: str = "**/*") -> str:
        """List project files matching a glob pattern."""
        files = []
        for path in root.glob(glob):
            if path.is_file() and ".git" not in path.parts:
                files.append(str(path.relative_to(root)))
            if len(files) >= 160:
                break
        return "\n".join(files)

    return [read_file, search_code, list_files]


async def stream_answer(project: ProjectRecord, question: str, settings: Settings) -> AsyncIterator[str]:
    root = Path(project.local_path)
    if not root.exists():
        yield "项目本地目录不存在，请重新分析。"
        return

    if has_llm(settings):
        try:
            from langchain.agents import create_agent

            agent = create_agent(
                model=make_chat_model(settings),
                tools=make_tools(root),
                system_prompt=(
                    "你是项目源码学习助手。回答必须基于工具读取到的源码；"
                    "需要时主动调用 list_files、search_code、read_file。"
                    "用中文解释，面向初学者，引用相关文件路径。"
                ),
            )
            result = await asyncio.to_thread(agent.invoke, {"messages": [HumanMessage(content=question)]})
            content = result["messages"][-1].content
        except Exception as exc:
            content = f"Agent 调用失败，已切换到本地搜索。错误：{exc}\n\n" + local_answer(root, question, api_configured=True)
    else:
        content = local_answer(root, question)

    for index in range(0, len(content), 48):
        yield content[index : index + 48]
        await asyncio.sleep(0.01)


def local_answer(root: Path, question: str, api_configured: bool = False) -> str:
    intro = "当前 AI Agent 暂不可用，因此使用本地源码索引回答。" if api_configured else "我现在没有可用的 DeepSeek API Key，因此使用本地源码索引回答。"
    footer = (
        "AI Agent 恢复后，会结合 `list_files`、`search_code`、`read_file` 工具做更深入的源码问答。"
        if api_configured
        else "配置 `DEEPSEEK_API_KEY` 后，Agent 会结合 `list_files`、`search_code`、`read_file` 工具做更深入的源码问答。"
    )
    file_list = [
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.parts
    ][:80]
    if any(word in question.lower() for word in ["文件", "目录", "file", "tree", "structure"]):
        return f"""{intro}

这个项目当前扫描到的文件包括：

{chr(10).join(f"- `{item}`" for item in file_list) or "- 没有扫描到可展示文件"}

{footer}
"""
    terms = [term for term in re.split(r"\W+", question) if len(term) >= 2][:6]
    hits: list[str] = []
    for file_path in root.rglob("*"):
        if len(hits) >= 30:
            break
        if not file_path.is_file() or ".git" in file_path.parts or file_path.stat().st_size > 120000:
            continue
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not terms or any(term.lower() in text.lower() for term in terms):
            rel = file_path.relative_to(root)
            preview = "\n".join(text.splitlines()[:8])
            hits.append(f"### `{rel}`\n```text\n{preview[:800]}\n```")
    body = "\n\n".join(hits) or "没有找到明显相关的文件。"
    intro = "当前 AI Agent 暂不可用，因此使用本地源码搜索回答。" if api_configured else "我现在没有可用的 DeepSeek API Key，因此使用本地源码搜索回答。"
    footer = (
        "AI Agent 恢复后，会主动调用读取文件和搜索代码工具，给出更完整的推理式回答。"
        if api_configured
        else "配置 `DEEPSEEK_API_KEY` 后，Agent 会主动调用读取文件和搜索代码工具，给出更完整的推理式回答。"
    )
    return f"""{intro}

你问的是：{question}

建议优先查看这些文件：

{body}

{footer}
"""
