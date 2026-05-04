from app_backend.jobs.manager import JobManager
from app_backend.services.service_container import ServiceContainer


def get_container() -> ServiceContainer:
    return ServiceContainer.get_instance()


def get_job_manager() -> JobManager:
    return ServiceContainer.get_instance().job_manager
