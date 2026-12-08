from fastapi import APIRouter

from app.api.v1 import agents, auth, executions, memberships, organizations, workflows

api_router = APIRouter()
api_router.include_router(agents.router)
api_router.include_router(workflows.router)
api_router.include_router(executions.router)
api_router.include_router(auth.router)
api_router.include_router(organizations.router)
api_router.include_router(memberships.router)
api_router.include_router(memberships.invitations_router)
