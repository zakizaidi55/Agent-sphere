import { expect, test } from '@playwright/test'

/**
 * Milestone 11: a workflow pauses at a Human Approval node, the request shows
 * up in the approval inbox (real backend data), a human approves it in the UI
 * with a confirmation step, and the workflow resumes along the approved path.
 * Requires the API, the ARQ worker (`arq app.worker.WorkerSettings`) and Vite.
 */
test('approval inbox: pause -> review -> confirm approve -> workflow resumes', async ({
  page,
  request,
}) => {
  const token = (await (await request.post('/api/v1/auth/dev-token', { data: {} })).json())
    .access_token as string
  const headers = { Authorization: `Bearer ${token}` }
  const stamp = Date.now()
  const name = `e2e-approval-${stamp}`
  const item = `invoice-${stamp}`

  const wf = await (await request.post('/api/v1/workflows', { headers, data: { name } })).json()
  const node = (id: string, type: string, config: object, y = 0) => ({
    id, type, name: id, position: { x: 0, y }, config,
  })
  const definition = {
    schemaVersion: 1,
    nodes: [
      node('t', 'manual_trigger', {}),
      node('appr', 'human_approval', {
        title: 'Approve {{ input.item }}',
        instructions: 'Check the amount before approving.',
        approverRoles: [],
        contextFields: ['input.item', 'input.api_key'],
      }),
      node('ok', 'output', { output_key: 'result', value: 'went-approved' }),
      node('no', 'output', { output_key: 'result', value: 'went-rejected' }, 1),
    ],
    edges: [
      { id: 'e1', source: 't', target: 'appr' },
      { id: 'e2', source: 'appr', sourceHandle: 'approved', target: 'ok' },
      { id: 'e3', source: 'appr', sourceHandle: 'rejected', target: 'no' },
    ],
    variables: {},
  }
  await request.put(`/api/v1/workflows/${wf.id}/definition`, { headers, data: { definition } })
  expect((await request.post(`/api/v1/workflows/${wf.id}/publish`, { headers })).ok()).toBeTruthy()
  const ex = await (
    await request.post(`/api/v1/workflows/${wf.id}/execute`, {
      headers,
      data: { input_data: { item, api_key: 'sk-e2e-secret' } },
    })
  ).json()

  const status = async () =>
    (await (await request.get(`/api/v1/executions/${ex.id}`, { headers })).json()).status as string
  await expect.poll(status, { timeout: 30_000 }).toBe('waiting_approval')

  await page.addInitScript((t) => localStorage.setItem('agentsphere_dev_token_v2', t), token)
  await page.goto('/approvals')
  const card = page.locator(`[data-approval-title="Approve ${item}"]`)
  await expect(card).toBeVisible()
  await expect(card.getByText('pending')).toBeVisible()
  await card.getByRole('link', { name: `Approve ${item}` }).click()

  await expect(page.getByRole('heading', { name: new RegExp(`Approve ${item}`) })).toBeVisible()
  await expect(page.getByText('Check the amount before approving.')).toBeVisible()
  await expect(page.getByText(item, { exact: true }).first()).toBeVisible()
  await expect(page.getByText('***')).toBeVisible() // secret masked, never shown
  expect(await page.content()).not.toContain('sk-e2e-secret')

  await page.getByRole('button', { name: 'Approve', exact: true }).click()
  await expect(page.getByText('Approve this request?')).toBeVisible() // confirmation required
  await page.getByLabel('Decision comment').fill('e2e says yes')
  await page.getByRole('button', { name: 'Confirm approval' }).click()
  await expect(page.getByText('approved').first()).toBeVisible()
  await expect(page.getByText('e2e says yes').first()).toBeVisible()

  await expect.poll(status, { timeout: 30_000 }).toBe('completed')
  const done = await (await request.get(`/api/v1/executions/${ex.id}`, { headers })).json()
  expect(done.outputData).toEqual({ result: 'went-approved' })

  // History tab shows the decided request.
  await page.goto('/approvals')
  await page.getByRole('tab', { name: 'History' }).click()
  await expect(page.locator(`[data-approval-title="Approve ${item}"]`).getByText('approved')).toBeVisible()
})
