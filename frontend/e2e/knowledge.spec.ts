import { expect, test } from '@playwright/test'

/**
 * Milestone 13: knowledge-base UI against the real API + worker + pgvector.
 * Requires the ARQ worker (with working embeddings) to be running.
 */
test('knowledge: create, upload, async processing, chunks, failure, reprocess, delete', async ({ page }) => {
  const stamp = Date.now()
  const name = `E2E KB ${stamp}`

  await page.goto('/knowledge')
  await expect(page.getByRole('heading', { name: 'Knowledge bases' })).toBeVisible()
  await page.getByRole('button', { name: /New knowledge base/ }).click()
  await page.getByLabel('Name').fill(name)
  await page.getByRole('button', { name: 'Create' }).click()
  await expect(page.getByRole('heading', { name })).toBeVisible()
  await expect(page.getByText('No documents yet.')).toBeVisible()

  await page.getByLabel('Upload files').setInputFiles([
    { name: 'refunds.txt', mimeType: 'text/plain', buffer: Buffer.from('Refund policy. Customers may request a refund within 30 days of purchase.') },
    { name: 'empty.txt', mimeType: 'text/plain', buffer: Buffer.from('   \n  ') },
    { name: 'malware.exe', mimeType: 'application/octet-stream', buffer: Buffer.from('MZ') },
  ])
  await expect(page.getByText(/malware.exe: Unsupported file type/)).toBeVisible()

  const ok = page.locator('tr', { hasText: 'refunds.txt' })
  await expect(ok.getByText('ready')).toBeVisible({ timeout: 60_000 }) // processed asynchronously by the worker
  const bad = page.locator('tr', { hasText: 'empty.txt' })
  await expect(bad.getByText('failed')).toBeVisible({ timeout: 60_000 })
  await expect(bad.getByTestId('doc-error')).toContainText('empty_document')

  await ok.getByRole('button', { name: 'Chunks' }).click()
  await expect(page.getByText(/Refund policy\. Customers may request/)).toBeVisible()
  await page.getByRole('button', { name: 'Close' }).click()

  await page.getByRole('button', { name: 'Reprocess refunds.txt' }).click()
  await expect(ok.getByText('ready')).toBeVisible({ timeout: 60_000 })

  await page.getByRole('tab', { name: 'Usage' }).click()
  await expect(page.getByText('No agent has this knowledge base assigned.')).toBeVisible()

  await page.getByRole('tab', { name: 'Documents' }).click()
  await page.getByRole('button', { name: 'Delete empty.txt' }).click()
  await page.getByRole('button', { name: 'Delete document' }).click()
  await expect(page.locator('tr', { hasText: 'empty.txt' })).toHaveCount(0)

  await page.getByRole('button', { name: 'Delete', exact: true }).click()
  await page.getByRole('button', { name: 'Delete knowledge base' }).click()
  await expect(page).toHaveURL(/\/knowledge$/)
  await expect(page.getByLabel(`Open ${name}`)).toHaveCount(0)
})

test('agent form lists knowledge bases and sends the assignment', async ({ page, request }) => {
  const token = (await (await request.post('/api/v1/auth/dev-token', { data: {} })).json()).access_token as string
  const headers = { Authorization: `Bearer ${token}` }
  const name = `E2E agent KB ${Date.now()}`
  const kb = await (await request.post('/api/v1/knowledge-bases', { headers, data: { name } })).json()

  await page.goto('/agents/new')
  await page.getByLabel('Name', { exact: true }).fill(`Agent ${Date.now()}`)
  await page.getByLabel('Use ' + name).check()
  await expect(page.getByText(/Always search before answering/)).toBeVisible()
  await page.getByLabel('Top-K (override)').fill('3')
  await page.getByRole('button', { name: 'Create Agent' }).click()
  await expect(page).toHaveURL(/\/agents\/[0-9a-f-]+$/)
  await expect(page.getByRole('link', { name })).toBeVisible()
  await expect(page.getByText('topK: 3')).toBeVisible()

  const detail = await (await request.get(`/api/v1/knowledge-bases/${kb.id}`, { headers })).json()
  expect(detail.assignedAgents.length).toBe(1)
  await request.delete(`/api/v1/knowledge-bases/${kb.id}`, { headers })
})
