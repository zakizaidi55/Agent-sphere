from fastapi import APIRouter

from app.api.v1 import (
    agents,
    approvals,
    auth,
    billing,
    executions,
    integrations,
    knowledge,
    memberships,
    organizations,
    tools,
    triggers,
    usage,
    webhooks,
    workflows,
    workspace,
)

api_router = APIRouter()
api_router.include_router(agents.router)
api_router.include_router(workflows.router)
api_router.include_router(executions.router)
api_router.include_router(triggers.router)
api_router.include_router(approvals.router)
api_router.include_router(approvals.notifications_router)
api_router.include_router(webhooks.router)
api_router.include_router(workspace.router)
api_router.include_router(usage.router)
api_router.include_router(billing.router)
api_router.include_router(knowledge.router)
api_router.include_router(tools.router)
api_router.include_router(tools.executions_router)
api_router.include_router(integrations.router)
api_router.include_router(auth.router)
api_router.include_router(organizations.router)
api_router.include_router(memberships.router)
api_router.include_router(memberships.invitations_router)
