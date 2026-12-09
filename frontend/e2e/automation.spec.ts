import { expect, test } from '@playwright/test'

/**
 * Milestone 10: the Automation UI manages triggers using real backend
 * data. Creates a published workflow through the API, then drives the UI:
 * create a webhook trigger (secret revealed once), create a recurring
 * schedule (server-computed preview), pause/resume it, and verify the
 * secret is never shown again.
 */
test('automation: create webhook + schedule, secret shown once, pause/resume', async ({
  page,
  request,
}) => {
  const token = (await (await request.post('/api/v1/auth/dev-token', { data: {} })).json())
    .access_token as string
  const headers = { Authorization: `Bearer ${token}` }
  const stamp = Date.now()
  const name = `e2e-automation-${stamp}`
  const hookName = `E2E hook ${stamp}`
  const schedName = `E2E schedule ${stamp}`

  const wf = await (await request.post('/api/v1/workflows', { headers, data: { name } })).json()
  const definition = {
    schemaVersion: 1,
    nodes: [
      { id: 't', type: 'manual_trigger', name: 'Start', position: { x: 0, y: 0 }, config: {} },
      {
        id: 'o',
        type: 'output',
        name: 'Out',
        position: { x: 1, y: 0 },
        config: { output_key: 'result', value: 'ok' },
      },
    ],
    edges: [{ id: 'e', source: 't', target: 'o' }],
    variables: {},
  }
  await request.put(`/api/v1/workflows/${wf.id}/definition`, { headers, data: { definition } })
  expect((await request.post(`/api/v1/workflows/${wf.id}/publish`, { headers })).ok()).toBeTruthy()

  await page.addInitScript((t) => localStorage.setItem('agentsphere_dev_token_v2', t), token)
  await page.goto('/automation')
  await expect(page.getByRole('heading', { name: 'Automation' })).toBeVisible()

  // --- webhook ---
  await page.getByRole('button', { name: 'New trigger' }).click()
  await page.getByPlaceholder('Nightly report').fill(hookName)
  await page.getByRole('dialog').locator('select').first().selectOption({ label: name })
  await page.getByRole('dialog').locator('select').nth(1).selectOption('webhook')
  await page.getByRole('button', { name: 'Create trigger' }).click()
  const secret = page.getByTestId('revealed-secret')
  await expect(secret).toContainText('whsec_')
  const secretValue = (await secret.textContent()) ?? ''
  await page.getByRole('button', { name: 'I have saved it' }).click()
  const hookRow = page.locator(`[data-trigger-name="${hookName}"]`)
  await expect(hookRow).toBeVisible()
  await expect(hookRow.getByText(/\/api\/v1\/hooks\/wh_/)).toBeVisible()
  expect(await page.content()).not.toContain(secretValue)

  // --- schedule ---
  await page.getByRole('button', { name: 'New trigger' }).click()
  await page.getByPlaceholder('Nightly report').fill(schedName)
  await page.getByRole('dialog').locator('select').first().selectOption({ label: name })
  await page.getByRole('dialog').getByText('Next runs').waitFor()
  await expect(page.getByRole('dialog').locator('li').first()).toContainText('(UTC', {
    timeout: 10_000,
  })
  await page.getByRole('button', { name: 'Create trigger' }).click()
  const row = page.locator(`[data-trigger-name="${schedName}"]`)
  await expect(row).toContainText('active')

  await row.getByRole('button', { name: 'Pause' }).click()
  await expect(row.getByText('paused')).toBeVisible()
  await row.getByRole('button', { name: 'Resume' }).click()
  await expect(row.getByText('active')).toBeVisible()

  // Detail page: real history/deliveries sections render for the webhook.
  await hookRow.getByRole('link', { name: hookName }).click()
  await expect(page.getByRole('heading', { name: new RegExp(hookName) })).toBeVisible()
  await expect(page.getByText('Recent webhook deliveries')).toBeVisible()
  await expect(page.getByText('configured (hidden)')).toBeVisible()
  expect(await page.content()).not.toContain(secretValue)

  // cleanup
  await request.delete(`/api/v1/workflows/${wf.id}`, { headers }).catch(() => undefined)
})
