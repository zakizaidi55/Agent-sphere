import { expect, test } from '@playwright/test'

/** The application shell against the real API: navigation reaches every module, the dashboard shows
 *  real numbers, breadcrumbs follow the route, unknown routes are handled, and the mobile menu works. */
test.describe('desktop shell', () => {
  test('dashboard shows live data and the sidebar reaches every module', async ({ page, request }) => {
    const token = (await (await request.post('/api/v1/auth/dev-token', { data: {} })).json()).access_token as string
    const agents = await (await request.get('/api/v1/agents', { headers: { Authorization: `Bearer ${token}` } })).json()

    await page.goto('/')
    await expect(page).toHaveURL(/\/dashboard$/)
    await expect(page.getByTestId('tile-Agents')).toHaveText(String(agents.length))   // real count, not a placeholder
    await expect(page.getByTestId('tile-Executions')).toBeVisible()

    const nav = page.getByRole('navigation', { name: 'Main' })
    for (const section of ['Overview', 'AI Workforce', 'Automation', 'Knowledge & Tools', 'Workspace']) {
      await expect(nav.getByText(section, { exact: true })).toBeVisible()
    }
    const journey: [string, RegExp, string][] = [
      ['Agents', /\/agents$/, 'Agents'],
      ['Workflows', /\/workflows$/, 'Workflows'],
      ['Executions', /\/executions$/, 'Executions'],
      ['Triggers & Schedules', /\/automation$/, 'Triggers & Schedules'],
      ['Approvals', /\/approvals$/, 'Approvals'],
      ['Knowledge Bases', /\/knowledge$/, 'Knowledge Bases'],
      ['Integrations', /\/integrations$/, 'Integrations'],
      ['Tool Registry', /\/tools$/, 'Tool Registry'],
      ['Team Members', /\/team$/, 'Team Members'],
      ['Usage & Billing', /\/usage$/, 'Usage & Billing'],
      ['Audit Logs', /\/audit-logs$/, 'Audit Logs'],
      ['Settings', /\/settings$/, 'Settings'],
    ]
    for (const [label, url, crumb] of journey) {
      await nav.getByRole('link', { name: label, exact: true }).click()
      await expect(page).toHaveURL(url)
      await expect(page.getByRole('navigation', { name: 'Breadcrumb' }).getByText(crumb, { exact: true })).toBeVisible()
      await expect(nav.getByRole('link', { name: label, exact: true })).toHaveAttribute('aria-current', 'page')
    }
    await nav.getByRole('link', { name: 'Workflow Builder' }).click()
    await expect(page.getByRole('heading', { name: 'Create workflow' })).toBeVisible()   // sidebar deep link opens the dialog
  })

  test('dashboard tiles link into their modules; unknown routes are handled', async ({ page }) => {
    await page.goto('/dashboard')
    await page.getByLabel('Agents: open').click()
    await expect(page).toHaveURL(/\/agents$/)
    await page.goto('/dashboard')
    await page.getByLabel('Failed: open').click()
    await expect(page).toHaveURL(/\/executions\?status=failed$/)
    await page.goto('/no-such-page')
    await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible()
  })

  test('account menu, workspace switcher and notifications are present', async ({ page }) => {
    await page.goto('/dashboard')
    await expect(page.getByLabel('Workspace', { exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: /Notifications/ })).toBeVisible()
    await page.getByLabel('Account menu').click()
    await expect(page.getByRole('menuitem', { name: /Sign out/ })).toBeVisible()
    await expect(page.getByRole('menuitem', { name: 'Workspace settings' })).toBeVisible()
  })
})

test.describe('mobile shell', () => {
  test.use({ viewport: { width: 390, height: 800 } })

  test('sidebar is replaced by a drawer; no horizontal overflow', async ({ page }) => {
    await page.goto('/dashboard')
    await expect(page.getByRole('complementary', { name: 'Sidebar' })).toBeHidden()
    await expect(page.getByTestId('tile-Agents')).toBeVisible()
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    expect(overflow).toBeLessThanOrEqual(1)

    await page.getByLabel('Open menu').click()
    const drawer = page.getByRole('dialog', { name: 'Navigation menu' })
    await expect(drawer).toBeVisible()
    await drawer.getByRole('link', { name: 'Agents', exact: true }).click()
    await expect(page).toHaveURL(/\/agents$/)
    await expect(drawer).toBeHidden()                                   // closes after navigating
    const overflow2 = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    expect(overflow2).toBeLessThanOrEqual(1)
  })
})
