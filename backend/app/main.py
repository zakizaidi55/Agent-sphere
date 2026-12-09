from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.billing.errors import QuotaError
from app.core.config import get_settings
from app.core.request_logging import request_logging_middleware

settings = get_settings()

app = FastAPI(title=settings.app_name)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.middleware("http")(request_logging_middleware)


@app.exception_handler(QuotaError)
async def quota_error_handler(_: Request, exc: QuotaError) -> JSONResponse:
    """Quota/plan rejections are policy outcomes, not technical failures: structured body, 402/423."""
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail()})

app.include_router(api_router, prefix="/api/v1")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
