# Project Helper

项目学习助手：输入 GitHub 仓库地址，自动克隆并分析源码，生成通俗易懂的项目学习报告，并支持基于源码工具的交互式问答。

## 功能

- FastAPI 后端，Vue 前端，前后端分离
- GitHub 仓库克隆与本地缓存
- SQLite 缓存已分析项目，避免重复分析
- SSE 实时推送分析进度
- Markdown 报告与代码块高亮
- LangChain Agent 工具：列文件、搜索代码、读取文件
- DeepSeek V4 OpenAI 兼容接口，可通过环境变量配置
- 无 API Key 时提供本地静态分析降级报告，保证可运行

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

# frontend/.env.template 复制为 frontend/.env 后可按需修改
VITE_API_BASE=http://localhost:8000
```

`DEEPSEEK_THINKING` 默认保持 `disabled`。DeepSeek V4 Pro 默认会开启 thinking mode；在 Agent 工具调用场景中，如果客户端没有把 `reasoning_content` 原样回传，DeepSeek API 会返回 400。当前项目使用 LangChain Agent 工具调用，为了兼容稳定性默认关闭 thinking mode。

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
```
