<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Activity, Bot, BrainCircuit, CheckCircle2, Code2, FileDown, GitBranch, Loader2, Play, RefreshCw, Search, Send, Sparkles, TerminalSquare, Wrench } from 'lucide-vue-next'
import { marked } from 'marked'
import hljs from 'highlight.js/lib/core'
import bash from 'highlight.js/lib/languages/bash'
import css from 'highlight.js/lib/languages/css'
import javascript from 'highlight.js/lib/languages/javascript'
import json from 'highlight.js/lib/languages/json'
import markdown from 'highlight.js/lib/languages/markdown'
import python from 'highlight.js/lib/languages/python'
import typescript from 'highlight.js/lib/languages/typescript'
import xml from 'highlight.js/lib/languages/xml'

const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8000'

const repoUrl = ref('https://github.com/tiangolo/fastapi')
const force = ref(false)
const projectId = ref(null)
const report = ref('')
const status = ref('idle')
const progress = ref([])
const error = ref('')
const question = ref('')
const answer = ref('')
const asking = ref(false)
const activeTab = ref('report')
const traceItems = ref([])
let mermaidApi = null

hljs.registerLanguage('bash', bash)
hljs.registerLanguage('css', css)
hljs.registerLanguage('javascript', javascript)
hljs.registerLanguage('js', javascript)
hljs.registerLanguage('json', json)
hljs.registerLanguage('markdown', markdown)
hljs.registerLanguage('md', markdown)
hljs.registerLanguage('python', python)
hljs.registerLanguage('py', python)
hljs.registerLanguage('typescript', typescript)
hljs.registerLanguage('ts', typescript)
hljs.registerLanguage('xml', xml)
hljs.registerLanguage('html', xml)

const renderer = new marked.Renderer()
renderer.code = ({ text, lang }) => {
  const blockLanguage = String(lang || '').trim().toLowerCase()
  if (blockLanguage === 'mermaid') {
    return `<div class="mermaid" data-testid="mermaid-diagram">${escapeHtml(text)}</div>`
  }
  const language = hljs.getLanguage(blockLanguage) ? blockLanguage : ''
  const highlighted = language ? hljs.highlight(text, { language }).value : escapeHtml(text)
  const className = language || 'plaintext'
  return `<pre><code class="hljs language-${className}">${highlighted}</code></pre>`
}

function escapeHtml(value) {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;')
}
marked.use({ renderer })

const renderedReport = computed(() => marked(report.value || placeholderReport()))
const renderedAnswer = computed(() => marked(answer.value || ''))
const canAnalyze = computed(() => repoUrl.value.trim().startsWith('http') && status.value !== 'running')
const canExportReport = computed(() => status.value === 'done' && Boolean(report.value))

watch([report, activeTab], async () => {
  if (activeTab.value === 'report') {
    await renderMermaidDiagrams()
  }
})

async function renderMermaidDiagrams() {
  await nextTick()
  const hasMermaid = document.querySelector('.markdown-body .mermaid')
  if (!hasMermaid) return
  const mermaid = await getMermaid()
  await mermaid.run({
    querySelector: '.markdown-body .mermaid',
    suppressErrors: true
  })
}

async function getMermaid() {
  if (!mermaidApi) {
    const module = await import('mermaid')
    mermaidApi = module.default
    mermaidApi.initialize({
      startOnLoad: false,
      theme: 'dark',
      securityLevel: 'strict',
      flowchart: {
        htmlLabels: true,
        curve: 'basis'
      }
    })
  }
  return mermaidApi
}

function placeholderReport() {
  return `# 等待分析

输入 GitHub 仓库地址后，系统会克隆项目、扫描源码、生成完整学习报告。

报告会覆盖：

- 项目概述
- 技术栈
- 目录结构
- 核心模块
- 数据流
- 设计模式
- 阅读建议`
}

async function analyze() {
  if (!canAnalyze.value) return
  status.value = 'running'
  error.value = ''
  report.value = ''
  answer.value = ''
  progress.value = [{ step: 'submit', message: '已提交分析任务' }]
  traceItems.value = []
  appendTrace('trace', {
    kind: 'analysis',
    phase: 'submit',
    title: '提交分析任务',
    detail: repoUrl.value.trim()
  })

  try {
    const response = await fetch(`${API_BASE}/api/analyze`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ repo_url: repoUrl.value.trim(), force: force.value })
    })
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}))
      throw new Error(payload.detail || '提交分析失败')
    }
    const payload = await response.json()
    projectId.value = payload.project_id
    connectProgress(payload.project_id)
  } catch (cause) {
    status.value = 'failed'
    error.value = cause instanceof Error ? cause.message : '提交分析失败'
  }
}

function connectProgress(id) {
  const source = new EventSource(`${API_BASE}/api/projects/${id}/events`)
  const stopPolling = startProjectPolling(id, () => source.close())
  source.addEventListener('progress', event => {
    const data = JSON.parse(event.data)
    progress.value.push(data)
  })
  source.addEventListener('trace', event => {
    appendTrace('trace', JSON.parse(event.data))
  })
  source.addEventListener('done', event => {
    const data = JSON.parse(event.data)
    finishAnalysis(data.report)
    stopPolling()
    source.close()
  })
  source.addEventListener('error', async event => {
    if (event.data) {
      const data = JSON.parse(event.data)
      error.value = data.message
      status.value = 'failed'
      stopPolling()
      source.close()
    } else {
      await syncProjectStatus(id, true)
    }
  })
}

function startProjectPolling(id, closeSource) {
  const interval = window.setInterval(async () => {
    const finished = await syncProjectStatus(id, false)
    if (finished) {
      window.clearInterval(interval)
      closeSource()
    }
  }, 2000)
  return () => window.clearInterval(interval)
}

async function syncProjectStatus(id, quiet) {
  try {
    const response = await fetch(`${API_BASE}/api/projects/${id}`)
    if (!response.ok) return false
    const project = await response.json()
    if (project.status === 'done' && project.report_markdown) {
      finishAnalysis(project.report_markdown)
      return true
    }
    if (project.status === 'failed') {
      status.value = 'failed'
      error.value = project.report_markdown || '分析失败'
      return true
    }
  } catch (cause) {
    if (!quiet) return false
    error.value = cause instanceof Error ? cause.message : '进度连接中断'
  }
  return false
}

function finishAnalysis(markdown) {
  report.value = markdown
  status.value = 'done'
  activeTab.value = 'report'
  if (!progress.value.some(item => item.step === 'done')) {
    progress.value.push({ step: 'done', message: '分析完成，报告已缓存' })
  }
  appendTrace('trace', {
    kind: 'analysis',
    phase: 'done',
    title: '分析流程结束',
    detail: '报告已进入阅读区，可继续进行源码问答或导出 Markdown。'
  })
}

function exportReport() {
  if (!canExportReport.value) return
  const fileName = `${reportFileBaseName()}.md`
  const blob = new Blob([report.value], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = fileName
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

function reportFileBaseName() {
  try {
    const path = new URL(repoUrl.value).pathname.replace(/\.git$/, '')
    const parts = path.split('/').filter(Boolean)
    if (parts.length >= 2) return `${parts[0]}-${parts[1]}-source-report`
  } catch {
    // Fall through to generic file name.
  }
  return 'project-helper-report'
}

async function askQuestion() {
  if (!projectId.value || !question.value.trim() || asking.value) return
  asking.value = true
  answer.value = ''
  activeTab.value = 'chat'
  appendTrace('trace', {
    kind: 'qa',
    phase: 'question',
    title: '提交源码问答',
    detail: question.value.trim()
  })
  try {
    const response = await fetch(`${API_BASE}/api/projects/${projectId.value}/ask`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: question.value.trim() })
    })
    if (!response.ok || !response.body) {
      throw new Error('问答请求失败。')
    }
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const events = buffer.split('\n\n')
      buffer = events.pop() || ''
      for (const block of events) {
        const parsed = parseSseBlock(block)
        if (!parsed) continue
        const { event, data } = parsed
        if (data.chunk) {
          answer.value += data.chunk
          await nextTick()
          continue
        }
        if (['trace', 'tool_call', 'tool_result'].includes(event)) {
          appendTrace(event, data)
        }
      }
    }
  } catch (cause) {
    answer.value = cause instanceof Error ? cause.message : '问答请求失败。'
  } finally {
    asking.value = false
  }
}

function resetWorkspace() {
  status.value = 'idle'
  projectId.value = null
  report.value = ''
  answer.value = ''
  progress.value = []
  traceItems.value = []
  error.value = ''
}

function parseSseBlock(block) {
  let event = 'message'
  const dataLines = []
  for (const line of block.split('\n')) {
    if (line.startsWith('event: ')) event = line.slice(7).trim()
    if (line.startsWith('data: ')) dataLines.push(line.slice(6))
  }
  if (!dataLines.length) return null
  return { event, data: JSON.parse(dataLines.join('\n')) }
}

function appendTrace(event, data) {
  traceItems.value.push({
    event,
    kind: data.kind || 'analysis',
    phase: data.phase || event,
    title: traceTitle(event, data),
    detail: traceDetail(event, data),
    meta: data.meta || {},
    args: data.args || {},
    preview: data.preview || '',
    time: new Date().toLocaleTimeString('zh-CN', { hour12: false })
  })
}

function traceTitle(event, data) {
  if (event === 'tool_call') return `调用工具：${data.tool}`
  if (event === 'tool_result') return `工具返回：${data.tool}`
  return data.title || data.phase || '执行步骤'
}

function traceDetail(event, data) {
  if (event === 'tool_call') return JSON.stringify(data.args || {}, null, 2)
  if (event === 'tool_result') return data.summary || data.preview || ''
  return data.detail || ''
}

function traceMetaText(item) {
  const metaText = Object.keys(item.meta || {}).length ? JSON.stringify(item.meta, null, 2) : ''
  return [metaText, item.preview].filter(Boolean).join('\n\n')
}
</script>

<template>
  <main class="app-shell">
    <aside class="sidebar">
      <div class="brand-row">
        <div class="brand-mark"><BrainCircuit :size="24" /></div>
        <div>
          <p class="eyebrow">Project Helper</p>
          <h1>项目学习助手</h1>
        </div>
      </div>

      <section class="control-panel">
        <label for="repo">GitHub 仓库地址</label>
        <div class="input-wrap">
          <GitBranch :size="18" />
          <input id="repo" v-model="repoUrl" data-testid="repo-input" placeholder="https://github.com/owner/repo" @keyup.enter="analyze" />
        </div>
        <label class="check-row">
          <input v-model="force" type="checkbox" />
          <span>忽略缓存，重新分析</span>
        </label>
        <div class="button-row">
          <button class="primary" data-testid="analyze-button" :disabled="!canAnalyze" @click="analyze">
            <Loader2 v-if="status === 'running'" class="spin" :size="18" />
            <Play v-else :size="18" />
            <span>{{ status === 'running' ? '分析中' : '开始分析' }}</span>
          </button>
          <button class="icon-button" data-testid="reset-button" title="重置工作台" @click="resetWorkspace"><RefreshCw :size="18" /></button>
        </div>
      </section>

      <section class="progress-panel">
        <div class="panel-title">
          <Sparkles :size="17" />
          <span>实时进度</span>
        </div>
        <div class="timeline">
          <div v-for="(item, index) in progress" :key="`${item.step}-${index}`" class="timeline-item">
            <CheckCircle2 :size="16" />
            <span>{{ item.message }}</span>
          </div>
          <div v-if="!progress.length" class="timeline-empty">等待任务开始</div>
          <div v-if="error" class="error">{{ error }}</div>
        </div>
      </section>
    </aside>

    <section class="workspace">
      <header class="topbar">
        <div>
          <p class="eyebrow">Readable source intelligence</p>
          <h2>把陌生源码拆成看得懂的路线图</h2>
        </div>
        <div class="status-pill" data-testid="status-pill" :class="status">
          <span></span>
          {{ status === 'done' ? '已缓存' : status === 'running' ? '分析中' : status === 'failed' ? '失败' : '待开始' }}
        </div>
      </header>

      <div class="action-row">
        <div class="tab-row">
          <button data-testid="report-tab" :class="{ active: activeTab === 'report' }" @click="activeTab = 'report'"><Code2 :size="16" /> 分析报告</button>
          <button data-testid="chat-tab" :class="{ active: activeTab === 'chat' }" @click="activeTab = 'chat'"><Bot :size="16" /> 源码问答</button>
          <button data-testid="trace-tab" :class="{ active: activeTab === 'trace' }" @click="activeTab = 'trace'"><Activity :size="16" /> 分析轨迹</button>
        </div>
        <button class="export-button" data-testid="export-report-button" :disabled="!canExportReport" @click="exportReport">
          <FileDown :size="16" />
          <span>导出 Markdown</span>
        </button>
      </div>

      <div v-show="activeTab === 'report'" data-testid="report-reader" class="reader markdown-body" v-html="renderedReport"></div>

      <div v-show="activeTab === 'chat'" class="chat-layout">
        <div data-testid="answer-reader" class="answer markdown-body" v-html="renderedAnswer || '<p>分析完成后，在下方输入问题。Agent 会读取文件、搜索代码并流式回答。</p>'"></div>
        <form class="ask-box" @submit.prevent="askQuestion">
          <Search :size="18" />
          <input v-model="question" data-testid="question-input" :disabled="!projectId || asking" placeholder="例如：这个项目的请求从哪里进入？核心模块怎么读？" />
          <button type="submit" data-testid="ask-button" :disabled="!projectId || asking || !question.trim()">
            <Loader2 v-if="asking" class="spin" :size="18" />
            <Send v-else :size="18" />
          </button>
        </form>
      </div>

      <div v-show="activeTab === 'trace'" data-testid="trace-panel" class="trace-layout">
        <div class="trace-header">
          <div>
            <p class="eyebrow">Execution trace</p>
            <h3>报告生成与源码问答轨迹</h3>
          </div>
          <span>{{ traceItems.length }} steps</span>
        </div>
        <div class="trace-stream">
          <div v-if="!traceItems.length" class="trace-empty">开始分析或提问后，这里会展示克隆、扫描、Prompt 构建、模型调用和工具读取过程。</div>
          <article v-for="(item, index) in traceItems" :key="`${item.time}-${index}`" class="trace-item" :class="[item.kind, item.event]">
            <div class="trace-icon">
              <Wrench v-if="item.event.startsWith('tool')" :size="17" />
              <TerminalSquare v-else :size="17" />
            </div>
            <div class="trace-body">
              <div class="trace-line">
                <strong>{{ item.title }}</strong>
                <span>{{ item.time }}</span>
              </div>
              <p v-if="item.detail">{{ item.detail }}</p>
              <pre v-if="traceMetaText(item)"><code>{{ traceMetaText(item) }}</code></pre>
            </div>
          </article>
        </div>
      </div>
    </section>
  </main>
</template>
