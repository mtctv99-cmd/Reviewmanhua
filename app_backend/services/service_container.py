from __future__ import annotations

from app_backend.events.hub import EventHub
from app_backend.jobs.manager import JobManager
from app_backend.services.download_crop_service import DownloadCropService
from app_backend.services.pipeline_service import PipelineService
from app_backend.services.project_service import ProjectService


class ServiceContainer:
    _instance: ServiceContainer | None = None

    def __init__(self) -> None:
        self.event_hub = EventHub()
        self.project_service = ProjectService()
        self.pipeline_service = PipelineService(project_service=self.project_service)
        self.download_crop_service = DownloadCropService(project_service=self.project_service)
        self.job_manager = JobManager(
            event_hub=self.event_hub,
            project_service=self.project_service,
            pipeline_service=self.pipeline_service,
        )

    @classmethod
    def get_instance(cls) -> ServiceContainer:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance
