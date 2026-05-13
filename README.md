# Project Helper

项目学习助手：输入 GitHub 仓库地址，自动克隆并分析源码，生成通俗易懂的项目学习报告，并支持基于源码工具的交互式问答。

## 功能

- FastAPI 后端，Vue 前端，前后端分离
- GitHub 仓库克隆与本地缓存
- SQLite 缓存已分析项目，避免重复分析
- SSE 实时推送分析进度
- Markdown 报告与代码块高亮
- Mermaid 流程图渲染与 Markdown 报告导出
- 分析轨迹面板：展示克隆、扫描、Prompt 构建、章节生成、工具调用等可核验过程
- 源码问答工具：列文件、搜索代码、读取文件，并基于相关源码上下文流式回答
- DeepSeek V4 OpenAI 兼容接口，可通过环境变量配置
- 无 API Key 时提供本地静态分析降级报告，保证可运行
- 大仓库适配：模块摘要、分章节并发生成、章节级 fallback，避免单次大 Prompt 超时导致整份报告降级

## 大仓库分析流程

```mermaid
flowchart TD
    A[输入 GitHub 仓库 URL] --> B[克隆或更新仓库]
    B --> C[扫描目录、语言、依赖和关键文件]
    C --> D[建立项目源码画像]
    D --> E[按目录生成模块摘要]
    E --> F[并发生成报告章节]
    F --> G{单章节 AI 调用是否成功}
    G -->|成功| H[保存 AI 章节]
    G -->|失败或超时| I[仅该章节降级为本地分析]
    H --> J[合并完整报告]
    I --> J
    J --> K[写入 SQLite 缓存]
    K --> L[前端展示报告、Mermaid 和分析轨迹]
    L --> M[源码问答按问题检索相关文件]
    M --> N[读取 Top-K 代码上下文后流式回答]
```

核心原则：报告生成不再把整个仓库塞进一次 DeepSeek 请求，而是拆成“模块摘要 + 章节生成”。某一章节失败不会影响其它章节，适合 AeroSandbox、FastAPI、vLLM 这类文件多、上下文大的项目。

## 启动

后端：

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

配置环境变量：

```bash
# backend/.env.template 复制为 backend/.env 后填写
DEEPSEEK_API_KEY=你的 DeepSeek API Key
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-v4-pro
DEEPSEEK_THINKING=disabled
LLM_TIMEOUT_SECONDS=45
REPORT_SECTION_TIMEOUT_SECONDS=45
REPORT_SECTION_CONCURRENCY=4
MAX_OUTPUT_TOKENS=4096
MAX_PROMPT_CHARS=18000
MAX_CONTEXT_FILES=8

# frontend/.env.template 复制为 frontend/.env 后可按需修改
VITE_API_BASE=http://localhost:8000
```

`DEEPSEEK_THINKING` 默认保持 `disabled`。DeepSeek V4 Pro 支持 thinking mode；在工具调用场景中，如果客户端没有把 `reasoning_content` 原样回传，DeepSeek API 会返回 400。项目默认关闭 thinking mode，以保证报告生成和源码问答稳定运行。

大仓库建议优先调整：

- `REPORT_SECTION_TIMEOUT_SECONDS`：单个报告章节的 DeepSeek 超时时间
- `REPORT_SECTION_CONCURRENCY`：报告章节并发生成数量
- `MAX_PROMPT_CHARS`：单章节上下文上限
- `MAX_CONTEXT_FILES`：每次报告生成选入的关键文件数量
- `MAX_SCAN_FILES` / `MAX_FILE_CHARS`：本地源码扫描规模

前端：

```bash
cd frontend
npm install
npm run dev
```

访问 `http://localhost:5173`。

## 测试

```bash
cd backend
python -m pytest

cd ../frontend
npm run build
npm run e2e
```
