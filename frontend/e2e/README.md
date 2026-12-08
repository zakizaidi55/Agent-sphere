# End-to-end tests (Playwright)

Exercises the real browser + Vite dev server + FastAPI backend + Postgres
stack together -- not mocked. Requires, already running locally:

```bash
# Postgres + Redis (see podman-compose.yml)
podman ps  # agentsphere-postgres, agentsphere-redis should be "healthy"

# Backend
cd backend && source .venv/bin/activate && python -m app.db.seed
uvicorn app.main:app --port 8000

# Frontend
cd frontend && npm run dev
```

Then, from `frontend/`:

```bash
npx playwright test
```

These are **not** run as part of `npm test` (that's the Vitest unit suite)
since they need the full stack up; run them explicitly, locally, when
verifying an end-to-end user journey.
