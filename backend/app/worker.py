from app.core.config import get_settings
from app.workers.queue import redis_settings_from_url
from app.workers.workflow_jobs import WorkerSettings as WorkflowWorkerSettings


class WorkerSettings:
    """ARQ entrypoint (`arq app.worker.WorkerSettings`).

    ARQ reads the settings class's own ``__dict__`` (inherited attributes
    are ignored), so every attribute is declared explicitly here instead
    of relying on subclassing.
    """

    functions = WorkflowWorkerSettings.functions
    cron_jobs = WorkflowWorkerSettings.cron_jobs
    on_startup = WorkflowWorkerSettings.on_startup
    on_shutdown = WorkflowWorkerSettings.on_shutdown
    max_jobs = WorkflowWorkerSettings.max_jobs
    queue_name = WorkflowWorkerSettings.queue_name
    redis_settings = redis_settings_from_url(get_settings().redis_url)
