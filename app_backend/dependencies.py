"""
FastAPI dependency injection functions.

Provides common dependencies for route handlers.
"""
from app_backend.jobs.manager import JobManager
from app_backend.services.service_container import ServiceContainer


def get_job_manager() -> JobManager:
    """
    Get the JobManager instance from the service container.

    Returns:
        JobManager: The singleton JobManager instance
    """
    container = ServiceContainer.get_instance()
    return container.job_manager
