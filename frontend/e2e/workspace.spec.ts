import { expect, test } from '@playwright/test'

/**
 * Milestone 14 against the real API: usage dashboard values come from the backend, plan comparison
 * states that no payment processing exists, a downgrade that would exceed limits is refused (and
 * nothing changes), and workspace settings round-trip.
 */
test('usage dashboard shows real plan and meters', async ({ page }) => {
  await page.goto('/usage')
  await expect(page.getByRole('heading', { name: 'Usage', exact: true })).toBeVisible()
  await expect(page.getByText(/plan · monthly allowances reset/)).toBeVisible()
  await expect(page.getByRole('progressbar').first()).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Workspace resources' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Monthly allowance' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Concurrency' })).toBeVisible()
  await expect(page.getByText(/never guessed|Estimated AI cost this month/).first()).toBeVisible()
})

test('plans: comparison, no fake billing, blocked downgrade changes nothing', async ({ page, request }) => {
  const token = (await (await request.post('/api/v1/auth/dev-token', { data: {} })).json()).access_token as string
  const headers = { Authorization: `Bearer ${token}` }
  const before = (await (await request.get('/api/v1/workspace', { headers })).json()).plan.key as string

  await page.goto('/plans')
  await expect(page.getByTestId('billing-notice')).toContainText('Payment processing is not enabled')
  await expect(page.getByRole('columnheader', { name: /Free/ })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: /Enterprise/ })).toBeVisible()
  await expect(page.locator('th').getByText('current', { exact: true })).toBeVisible()
  expect(await page.content()).not.toMatch(/card ending|invoice #/i)

  if (before !== 'free') {
    await page.getByRole('button', { name: 'Switch to Free' }).click()
    await page.getByRole('button', { name: 'Confirm change' }).click()
    await expect(page.getByRole('dialog').getByRole('alert')).toContainText('uses more than the target plan allows')
    await page.getByRole('button', { name: 'Cancel' }).click()
    const after = (await (await request.get('/api/v1/workspace', { headers })).json()).plan.key as string
    expect(after).toBe(before)
  }
})

test('workspace settings round-trip; team and audit pages are real', async ({ page }) => {
  const note = `e2e note ${Date.now()}`
  await page.goto('/settings')
  await expect(page.getByRole('heading', { name: 'Settings', exact: true })).toBeVisible()
  const desc = page.locator('#ws-desc')
  const original = await desc.inputValue()
  await desc.fill(note)
  await page.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Saved.' })).toBeVisible()
  await page.reload()
  await expect(page.locator('#ws-desc')).toHaveValue(note)

  await page.goto('/team')
  await expect(page.getByRole('heading', { name: 'Team Members' })).toBeVisible()
  await expect(page.locator('tbody tr').first()).toBeVisible()

  await page.goto('/audit-logs')
  await expect(page.getByText('workspace.updated').first()).toBeVisible()

  await page.goto('/settings')
  await page.locator('#ws-desc').fill(original)
  await page.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Saved.' })).toBeVisible()
})
