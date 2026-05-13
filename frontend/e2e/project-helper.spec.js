import { expect, test } from '@playwright/test'

test('analyzes a GitHub repo, renders report, streams QA, handles cache and errors', async ({ page }) => {
  await page.goto('/')

  await expect(page.getByRole('heading', { name: '项目学习助手' })).toBeVisible()
  await expect(page.getByTestId('report-reader')).toContainText('等待分析')

  await page.getByTestId('repo-input').fill('https://github.com/octocat/Hello-World')
  await page.locator('input[type="checkbox"]').check()
  await page.getByTestId('analyze-button').click()

  await expect(page.getByTestId('status-pill')).toContainText('已缓存', { timeout: 90_000 })
  await expect(page.getByTestId('report-reader')).toContainText('源码学习报告')
  await expect(page.getByTestId('report-reader')).toContainText('README')
  await expect(page.locator('.mermaid svg')).toBeVisible()
  await page.getByTestId('trace-tab').click()
  await expect(page.getByTestId('trace-panel')).toContainText('源码画像完成')
  await expect(page.getByTestId('trace-panel')).toContainText('报告已写入缓存')

  const downloadPromise = page.waitForEvent('download')
  await page.getByTestId('export-report-button').click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toBe('octocat-Hello-World-source-report.md')

  await page.getByTestId('chat-tab').click()
  await page.getByTestId('question-input').fill('这个项目有哪些文件？')
  await page.getByTestId('ask-button').click()
  await expect(page.getByTestId('answer-reader')).toContainText('README', { timeout: 30_000 })
  await page.getByTestId('trace-tab').click()
  await expect(page.getByTestId('trace-panel')).toContainText('调用工具：list_files')
  await expect(page.getByTestId('trace-panel')).toContainText('工具返回：list_files')

  await page.getByTestId('reset-button').click()
  await expect(page.getByTestId('report-reader')).toContainText('等待分析')
  await expect(page.getByTestId('export-report-button')).toBeDisabled()

  await page.getByTestId('repo-input').fill('https://example.com/not-github')
  await page.getByTestId('analyze-button').click()
  await expect(page.getByText('只支持 github.com 仓库地址')).toBeVisible()

  await page.getByTestId('repo-input').fill('https://github.com/octocat/Hello-World')
  await page.getByTestId('analyze-button').click()
  await expect(page.getByTestId('status-pill')).toContainText('已缓存', { timeout: 20_000 })
})
