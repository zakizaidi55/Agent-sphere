import { defineConfig, devices } from '@playwright/test'

/**
 * Local E2E config. Requires both the backend (FastAPI, with Postgres
 * seeded via `python -m app.db.seed`) and the frontend dev server
 * running -- see `e2e/README.md`. Not run as part of `npm test`
 * (vitest); invoke explicitly with `npm run test:e2e`.
 */
export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5173',
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  // Assumes `npm run dev` (frontend) and the backend are already running
  // locally -- does not attempt to start the backend/Postgres/Redis
  // stack itself (see docs/LOCAL_SETUP.md for Podman startup commands).
  webServer: {
    command: 'npm run dev',
    url: 'http://localhost:5173',
    reuseExistingServer: true,
    timeout: 30_000,
  },
})
