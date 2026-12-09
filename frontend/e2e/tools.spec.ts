import { expect, test } from '@playwright/test'

/**
 * Milestone 12: Tools & integrations UI against the real backend.
 * Catalog comes from the registry; a web-search connection is created with a
 * masked secret, never shown again, rotated, and disconnected. A fake key is
 * used on purpose: no provider is contacted unless "Test connection" is pressed.
 */
test('tools: catalog, connect (masked), rotate, disconnect, agent tool config', async ({ page }) => {
  const stamp = Date.now()
  const connName = `E2E search ${stamp}`
  const secret = `BSA-e2e-secret-${stamp}`

  await page.goto('/tools')
  await expect(page.getByRole('heading', { name: 'Tools & integrations' })).toBeVisible()
  await expect(page.getByText('List repositories', { exact: true })).toBeVisible()
  await expect(page.getByText('Send Slack message', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Details' }).first().click()
  await expect(page.getByText('Input schema')).toBeVisible()
  await page.getByRole('button', { name: 'Close' }).click()

  await page.getByRole('tab', { name: 'Connections' }).click()
  await page.getByRole('button', { name: /Connect integration/ }).click()
  await page.getByLabel('Provider').selectOption('brave_search')
  await page.getByLabel('Connection name').fill(connName)
  const key = page.getByLabel('API key')
  await expect(key).toHaveAttribute('type', 'password')
  await key.fill(secret)
  await page.getByRole('button', { name: 'Connect', exact: true }).click()

  await expect(page.getByText(connName, { exact: true })).toBeVisible()
  await expect(page.getByText(/secret …/).first()).toBeVisible()
  expect(await page.content()).not.toContain(secret)

  await page.getByRole('button', { name: 'Rotate credentials' }).first().click()
  await page.getByLabel('API key').fill(`${secret}-rotated`)
  await page.getByRole('button', { name: 'Rotate', exact: true }).click()
  await expect(page.getByText(/rotated/).first()).toBeVisible()
  expect(await page.content()).not.toContain(secret)

  // Agent form lists the tool catalog and offers the new connection.
  await page.goto('/agents/new')
  await page.getByLabel('Enable Web search').check()
  await expect(page.getByLabel('Connection').first()).toContainText(connName)

  // Disconnect (confirmation) removes it from the list.
  await page.goto('/tools')
  await page.getByRole('tab', { name: 'Connections' }).click()
  const row = page.locator('div.p-4', { hasText: connName }).first()
  await row.getByRole('button', { name: 'Disconnect' }).click()
  await page.getByRole('button', { name: 'Disconnect' }).last().click()
  await expect(page.getByText(connName, { exact: true })).toHaveCount(0)
})
