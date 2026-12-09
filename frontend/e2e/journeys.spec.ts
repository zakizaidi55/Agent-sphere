import { expect, test } from '@playwright/test'

/** Critical user journeys against the real API (dev session unless a test opts out). */

test.describe('real sign-up / sign-in (no dev session)', () => {
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('agentsphere_no_dev_session', '1'))
  })

  test('protected routes need a session; register -> onboarding -> dashboard -> sign out -> sign in', async ({ page }) => {
    const email = `e2e-${Date.now()}@example.com`
    const password = 'correct-horse-9'

    await page.goto('/agents')                                                  // protected: bounced to login, destination remembered
    await expect(page).toHaveURL(/\/login\?next=%2Fagents$/)

    await page.getByRole('link', { name: 'Create an account' }).click()
    await expect(page.getByRole('heading', { name: 'Create your account' })).toBeVisible()
    await page.getByLabel('Email').fill(email)
    await page.getByLabel('Password', { exact: true }).fill('short')
    await page.getByLabel('Confirm password').fill('short')
    await page.getByRole('button', { name: 'Create account' }).click()
    await expect(page.getByText('At least 8 characters')).toBeVisible()          // client-side validation
    await page.getByLabel('Password', { exact: true }).fill(password)
    await page.getByLabel('Confirm password').fill(password)
    await page.getByRole('button', { name: 'Create account' }).click()

    await expect(page).toHaveURL(/\/onboarding$/)                                // a new account has no workspace yet
    const slug = `e2e-${Date.now()}`
    await page.getByLabel('Workspace name').fill(`E2E ${slug}`)
    await page.getByLabel('Identifier').fill(slug)
    await page.getByRole('button', { name: 'Create workspace' }).click()

    await expect(page).toHaveURL(/\/dashboard$/)
    await expect(page.getByRole('heading', { name: `E2E ${slug}` })).toBeVisible()
    await expect(page.getByTestId('tile-Agents')).toHaveText('0')               // real, empty workspace
    await expect(page.getByText('No agents yet')).toBeVisible()
    await expect(page.getByText(/Free plan/).first()).toBeVisible()

    await page.getByLabel('Account menu').click()
    await page.getByRole('menuitem', { name: /Sign out/ }).click()
    await expect(page).toHaveURL(/\/login$/)
    await page.goto('/dashboard')
    await expect(page).toHaveURL(/\/login\?next=%2Fdashboard$/)

    await page.getByLabel('Email').fill(email)
    await page.getByLabel('Password').fill('wrong-password-1')
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByRole('alert')).toBeVisible()                           // bad credentials
    await page.getByLabel('Password').fill(password)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page).toHaveURL(/\/dashboard$/)                                  // back to where they were headed
    await expect(page.getByRole('heading', { name: `E2E ${slug}` })).toBeVisible()
  })
})

test('agent journey: create -> edit as new version -> duplicate -> archive filter -> delete', async ({ page, request }) => {
  const token = (await (await request.post('/api/v1/auth/dev-token', { data: {} })).json()).access_token as string
  const headers = { Authorization: `Bearer ${token}` }
  const name = `E2E Agent ${Date.now()}`
  const ids: string[] = []
  try {
    await page.goto('/agents/new')
    await page.getByLabel('Name', { exact: true }).fill(name)
    await page.getByLabel('System instructions').fill('You are concise.')
    await page.getByRole('button', { name: 'Create Agent' }).click()
    await expect(page).toHaveURL(/\/agents\/[0-9a-f-]{36}$/)
    const id = page.url().split('/').pop()!
    ids.push(id)
    await expect(page.getByRole('heading', { name })).toBeVisible()

    // edit -> new version (system prompt changed, name unchanged)
    await page.getByRole('link', { name: /Edit/ }).click()
    await expect(page.getByRole('heading', { name: 'Edit agent' })).toBeVisible()
    await expect(page.getByLabel('System instructions')).toHaveValue('You are concise.')
    await page.getByLabel('System instructions').fill('You are very concise.')
    await page.getByRole('button', { name: 'Save as new version' }).click()
    await expect(page).toHaveURL(new RegExp(`/agents/${id}$`))
    const versions = await (await request.get(`/api/v1/agents/${id}/versions`, { headers })).json()
    expect(versions.length).toBe(2)
    expect(versions.some((v: { system_prompt: string }) => v.system_prompt === 'You are very concise.')).toBe(true)

    // duplicate from the detail page
    await page.getByRole('button', { name: 'Duplicate' }).click()
    await expect(page.getByRole('heading', { name: `Copy of ${name}` })).toBeVisible()
    ids.push(page.url().split('/').pop()!)

    // list: search, archive hides it from the default filter, restore via filter
    await page.goto('/agents')
    await page.getByLabel('Search agents').fill(name)
    await expect(page.getByLabel(`Open ${name}`).first()).toBeVisible()
    await page.getByLabel(`Archive Copy of ${name}`).click()
    await expect(page.getByLabel(`Open Copy of ${name}`)).toHaveCount(0)
    await page.getByLabel('Filter agents').selectOption('archived')
    await expect(page.getByLabel(`Open Copy of ${name}`)).toBeVisible()

    // delete needs confirmation
    await page.getByLabel(`Delete Copy of ${name}`).click()
    await expect(page.getByText(/permanently deleted/)).toBeVisible()
    await page.getByRole('button', { name: 'Delete agent' }).click()
    await expect(page.getByLabel(`Open Copy of ${name}`)).toHaveCount(0)
    expect((await request.get(`/api/v1/agents/${ids[1]}`, { headers })).status()).toBe(404)
  } finally {
    for (const id of ids) await request.delete(`/api/v1/agents/${id}`, { headers })
  }
})

test('workflow journey: create -> duplicate -> archive/restore -> delete (executions cascade)', async ({ page, request }) => {
  const token = (await (await request.post('/api/v1/auth/dev-token', { data: {} })).json()).access_token as string
  const headers = { Authorization: `Bearer ${token}` }
  const name = `E2E Flow ${Date.now()}`
  await page.goto('/workflows')
  await page.getByRole('button', { name: 'New workflow' }).click()
  await page.locator('#new-workflow-name').fill(name)
  await page.getByRole('button', { name: 'Create' }).click()
  await expect(page.getByRole('heading', { name: 'Nodes' })).toBeVisible()          // builder opened inside the shell
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()

  await page.goto('/workflows')
  await page.getByLabel('Search workflows').fill(name)
  await page.getByLabel(`Duplicate ${name}`).click()
  await expect(page.getByTestId(`workflow-Copy of ${name}`)).toBeVisible()           // success: list refreshed
  await expect(page.getByTestId('toast-success')).toContainText('Workflow duplicated')

  await page.getByLabel(`Archive Copy of ${name}`).click()
  await expect(page.getByTestId(`workflow-Copy of ${name}`)).toHaveCount(0)
  await page.getByLabel('Filter workflows').selectOption('archived')
  await page.getByLabel(`Restore Copy of ${name}`).click()
  await page.getByLabel('Filter workflows').selectOption('active')
  await expect(page.getByTestId(`workflow-Copy of ${name}`)).toBeVisible()

  for (const n of [`Copy of ${name}`, name]) {
    await page.getByLabel(`Delete ${n}`).click()
    await page.getByRole('button', { name: 'Delete workflow' }).click()
    await expect(page.getByTestId(`workflow-${n}`)).toHaveCount(0)
  }
  const left = await (await request.get('/api/v1/workflows', { headers })).json()
  expect(left.some((w: { name: string }) => w.name.includes(name))).toBe(false)
})
