from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any, AsyncIterator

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


def read_project_file(root: Path, path: str, limit: int = 20000) -> str:
    target = _safe_path(root, path)
    if not target.is_file():
        return f"文件不存在：{path}"
    return target.read_text(encoding="utf-8", errors="replace")[:limit]


def list_project_files(root: Path, glob: str = "**/*", limit: int = 160) -> list[str]:
    files = []
    for path in root.glob(glob):
        if path.is_file() and ".git" not in path.parts:
            files.append(str(path.relative_to(root)))
        if len(files) >= limit:
            break
    return files


def search_project_code(root: Path, query: str, limit: int = 80) -> list[str]:
    try:
        pattern = re.compile(query, re.IGNORECASE)
    except re.error:
        pattern = re.compile(re.escape(query), re.IGNORECASE)

    matches: list[str] = []
    for file_path in root.rglob("*"):
        if len(matches) >= limit:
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
    return matches


def make_tools(root: Path):
    @tool
    def read_file(path: str) -> str:
        """Read a source file by relative path."""
        return read_project_file(root, path)

    @tool
    def search_code(query: str) -> str:
        """Search code files using a case-insensitive substring or regex."""
        return "\n".join(search_project_code(root, query)) or "没有搜索到匹配代码"

    @tool
    def list_files(glob: str = "**/*") -> str:
        """List project files matching a glob pattern."""
        return "\n".join(list_project_files(root, glob))

    return [read_file, search_code, list_files]


async def stream_answer(project: ProjectRecord, question: str, settings: Settings) -> AsyncIterator[str]:
    async for item in stream_answer_events(project, question, settings):
        if item["event"] == "chunk":
            yield item["data"]["chunk"]


async def stream_answer_events(project: ProjectRecord, question: str, settings: Settings) -> AsyncIterator[dict[str, Any]]:
    root = Path(project.local_path)
    if not root.exists():
        yield _chunk_event("项目本地目录不存在，请重新分析。")
        return

    yield _trace_event("question", "收到源码问题", question)
    yield _tool_call_event("list_files", {"glob": "**/*"})
    files = list_project_files(root)
    yield _tool_result_event("list_files", f"列出 {len(files)} 个源码文件", "\n".join(files[:40]))

    terms = _question_terms(question)
    search_hits: list[str] = []
    if terms:
        query = "|".join(re.escape(term) for term in terms[:6])
        yield _tool_call_event("search_code", {"query": query})
        search_hits = search_project_code(root, query, limit=40)
        yield _tool_result_event("search_code", f"命中 {len(search_hits)} 个候选文件", "\n".join(search_hits[:12]) or "没有搜索到匹配代码")
    else:
        yield _trace_event("search", "跳过关键词搜索", "问题更像目录/文件清单查询，直接基于文件列表回答。")

    context_files = _select_context_files(files, search_hits)
    context_blocks: list[str] = []
    for path in context_files:
        yield _tool_call_event("read_file", {"path": path})
        content = read_project_file(root, path, limit=9000)
        context_blocks.append(f"## {path}\n```text\n{content}\n```")
        yield _tool_result_event("read_file", f"读取 {path}", content[:800])

    if has_llm(settings):
        try:
            yield _trace_event("ai", "AI 综合源码上下文", "已把文件列表、搜索结果和关键文件内容交给 DeepSeek 生成回答。")
            prompt = _qa_prompt(question, files, search_hits, context_blocks)
            async for chunk in _stream_model_response(prompt, settings):
                yield _chunk_event(chunk)
            return
        except Exception as exc:
            yield _trace_event("fallback", "AI 调用失败，切换本地搜索", f"{type(exc).__name__}: {exc}")
            content = f"AI 调用失败，已切换到本地搜索。错误：{exc}\n\n" + local_answer(root, question, api_configured=True)
    else:
        yield _trace_event("fallback", "未配置远程模型", "使用本地源码索引回答。")
        content = local_answer(root, question)

    for index in range(0, len(content), 48):
        yield _chunk_event(content[index : index + 48])
        await asyncio.sleep(0.01)


async def _stream_model_response(prompt: str, settings: Settings) -> AsyncIterator[str]:
    model = make_chat_model(settings)
    streamed = False
    async for message_chunk in model.astream([HumanMessage(content=prompt)]):
        content = _message_content_to_text(message_chunk.content)
        if content:
            streamed = True
            yield content
    if not streamed:
        response = await model.ainvoke([HumanMessage(content=prompt)])
        content = _message_content_to_text(response.content)
        if content:
            yield content


def _message_content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return str(content or "")


def _question_terms(question: str) -> list[str]:
    lowered = question.lower()
    if any(word in lowered for word in ["文件", "目录", "file", "tree", "structure"]):
        return []
    terms = [term for term in re.findall(r"[\w./-]{2,}|[\u4e00-\u9fff]{2,}", question) if len(term) >= 2]
    stop_words = {"这个项目", "什么", "怎么", "哪些", "如何", "为什么", "源码", "项目"}
    return [term for term in terms if term not in stop_words][:8]


def _select_context_files(files: list[str], search_hits: list[str]) -> list[str]:
    selected: list[str] = []
    preferred = [path for path in files if Path(path).name.lower().startswith("readme")]
    hit_paths = [hit.split(":", 1)[0] for hit in search_hits if ":" in hit]
    for path in preferred + hit_paths + files:
        if path not in selected:
            selected.append(path)
        if len(selected) >= 6:
            break
    return selected


def _qa_prompt(question: str, files: list[str], search_hits: list[str], context_blocks: list[str]) -> str:
    file_preview = "\n".join(files[:100])
    hit_preview = "\n".join(search_hits[:40]) or "没有关键词命中。"
    context = "\n\n".join(context_blocks) or "没有读取到关键文件内容。"
    return f"""你是 project-helper 的源码学习助手。请只基于下面提供的文件列表、搜索结果和文件内容回答用户问题。

要求：
- 用中文，面向初学者，先给结论，再解释依据。
- 引用相关文件路径。
- 如果上下文不足，明确说明还需要继续读哪些文件，不要编造。

用户问题：
{question}

文件列表（截断）：
{file_preview}

搜索结果：
{hit_preview}

已读取文件：
{context}
"""


def _trace_event(phase: str, title: str, detail: str = "", meta: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"event": "trace", "data": {"kind": "qa", "phase": phase, "title": title, "detail": detail, "meta": meta or {}}}


def _tool_call_event(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"event": "tool_call", "data": {"kind": "qa", "phase": "tool_call", "tool": tool_name, "args": args}}


def _tool_result_event(tool_name: str, summary: str, preview: str = "") -> dict[str, Any]:
    return {"event": "tool_result", "data": {"kind": "qa", "phase": "tool_result", "tool": tool_name, "summary": summary, "preview": preview}}


def _chunk_event(chunk: str) -> dict[str, Any]:
    return {"event": "chunk", "data": {"chunk": chunk}}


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
