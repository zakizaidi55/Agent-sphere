from app.workers.queue import redis_settings_from_url
from app.workers.workflow_jobs import WorkerSettings as WorkflowWorkerSettings
from app.core.config import get_settings


class WorkerSettings(WorkflowWorkerSettings):
    redis_settings = redis_settings_from_url(get_settings().redis_url)
